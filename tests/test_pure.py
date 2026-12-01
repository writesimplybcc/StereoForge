"""Unit tests for StereoForge pure python modules (Manifest, MVC Syntax, Ingestion)."""

import tempfile
from pathlib import Path

from stereoforge.core.manifest import FrameManifest, StreamMetadata, FrameEntry
from stereoforge.core.mvc_syntax import MVCViewInfo, MVCBitstreamHeader
from stereoforge.pipeline.ingest import MediaProfile, StereoFormat, IngestionEngine


def test_frame_manifest_serialization():
    meta = StreamMetadata(1920, 1080, 24000, 1001)
    manifest = FrameManifest(metadata=meta)

    manifest.add_frame(FrameEntry(index=0, slice_type="IDR", pts=0, dts=0, poc=0, is_keyframe=True))
    manifest.add_frame(FrameEntry(index=1, slice_type="B", pts=2, dts=1, poc=2))
    manifest.add_frame(FrameEntry(index=2, slice_type="P", pts=1, dts=2, poc=1))

    summary = manifest.summary()
    assert summary["total_frames"] == 3
    assert summary["idr_frames"] == 1
    assert summary["b_frames"] == 1
    assert summary["p_frames"] == 1

    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        manifest.save(tmp_path)
        loaded = FrameManifest.load(tmp_path)
        assert len(loaded.frames) == 3
        assert loaded.frames[0].slice_type == "IDR"
        assert loaded.frames[1].slice_type == "B"
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_mvc_nal_header_packing():
    # Test Dependent View (Right Eye, view_id = 1)
    view = MVCViewInfo(view_id=1, is_base_view=False, inter_view_flag=True, anchor_pic_flag=False)
    packed = MVCBitstreamHeader.pack_nal_header_extension(view, non_idr_flag=True)

    assert len(packed) == 3
    unpacked = MVCBitstreamHeader.unpack_nal_header_extension(packed)

    assert unpacked.view_id == 1
    assert not unpacked.is_base_view
    assert unpacked.inter_view_flag is True
    assert unpacked.anchor_pic_flag is False


def test_ingest_filter_generation():
    profile = MediaProfile(
        path=Path("dummy.mp4"),
        width=3840,
        height=1080,
        fps=23.976,
        fps_str="24000/1001",
        duration=100.0,
        codec="h264",
        pix_fmt="yuv420p",
        is_10bit=False,
        is_hdr=False,
        stereo_format=StereoFormat.FULL_SBS,
        audio_tracks=1,
        subtitle_tracks=0
    )

    l_chain, r_chain = IngestionEngine.get_filter_chains(profile, swap_eyes=False)
    assert "crop=iw/2:ih:0:0" in l_chain
    assert "crop=iw/2:ih:iw/2:0" in r_chain

    # Test 4K SBS and 4K TAB scaling to 1080p
    profile_4k_sbs = MediaProfile(
        path=Path("movie_4k_sbs.mp4"),
        width=3840,
        height=2160,
        fps=23.976,
        fps_str="24000/1001",
        duration=100.0,
        codec="h264",
        pix_fmt="yuv420p",
        is_10bit=False,
        is_hdr=False,
        stereo_format=StereoFormat.HALF_SBS,
        audio_tracks=1,
        subtitle_tracks=0
    )
    l_4k_sbs, r_4k_sbs = IngestionEngine.get_filter_chains(profile_4k_sbs)
    assert "scale=1920:1080" in l_4k_sbs
    assert "scale=1920:1080" in r_4k_sbs

    profile_4k_tab = MediaProfile(
        path=Path("movie_4k_tab.mp4"),
        width=3840,
        height=2160,
        fps=23.976,
        fps_str="24000/1001",
        duration=100.0,
        codec="h264",
        pix_fmt="yuv420p",
        is_10bit=False,
        is_hdr=False,
        stereo_format=StereoFormat.HALF_TAB,
        audio_tracks=1,
        subtitle_tracks=0
    )
    l_4k_tab, r_4k_tab = IngestionEngine.get_filter_chains(profile_4k_tab)
    assert "crop=iw:ih/2:0:0" in l_4k_tab
    assert "crop=iw:ih/2:0:ih/2" in r_4k_tab
    assert "scale=1920:1080" in l_4k_tab
    assert "scale=1920:1080" in r_4k_tab


def test_interleave_mvc_streams():
    from stereoforge.pipeline.muxer import interleave_mvc_streams

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        base = tmp_path / "base.264"
        dep = tmp_path / "dep.264"
        out = tmp_path / "out.264"

        # Construct dummy Annex B NALs
        # Base: SPS (7), PPS (8), Slice (1)
        base.write_bytes(
            b"\x00\x00\x00\x01\x67\x42\x00\x1e"  # SPS
            b"\x00\x00\x00\x01\x68\xce\x3c\x80"  # PPS
            b"\x00\x00\x00\x01\x21\x9a\x01"      # Slice 1
            b"\x00\x00\x00\x01\x21\x9a\x02"      # Slice 2
        )
        # Dep: Slice Ext (20)
        dep.write_bytes(
            b"\x00\x00\x00\x01\x34\x01\x02\x03\x9b\x01"  # MVC Slice 1
            b"\x00\x00\x00\x01\x34\x01\x02\x03\x9b\x02"  # MVC Slice 2
        )

        interleave_mvc_streams(base, dep, out)
        assert out.exists()
        out_bytes = out.read_bytes()
        # Verify SPS and PPS appear at the start, and slices are interleaved
        assert b"\x67\x42" in out_bytes
        assert b"\x68\xce" in out_bytes
        assert b"\x34\x01\x02\x03\x9b\x01" in out_bytes


def test_inject_mvcc_into_mkv():
    from stereoforge.pipeline.muxer import inject_mvcc_into_mkv, MuxerEngine
    import subprocess
    import json

    muxer = MuxerEngine()
    if not muxer.is_mkvmerge_available():
        return

    # Valid AVC frame with SPS (67), PPS (68), IDR (65)
    valid_avc_frame = bytes.fromhex(
        "000000016764000dacd94141fb011000000300100000030300f1429960"
        "0000000168ebe3cb22c0"
        "00000001658884002bfffef6737c0a6b6db095274d8013193096c805a1f9d747a3efaccc0410"
    )

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        base = td_path / "base.264"
        dep = td_path / "dep.mvc"
        out_mkv = td_path / "out_mvc.mkv"

        base.write_bytes(valid_avc_frame)
        # Construct dummy dependent Annex B: Subset SPS (15), MVC Slice (20)
        dep.write_bytes(
            b"\x00\x00\x00\x01\x6f\x80\x00\x29\x01\x02\x03\x04\x05"
            b"\x00\x00\x00\x01\x20\x80\x01\x02"
        )

        ok = muxer.mux_3d_mvc_mkv(base, dep, out_mkv, fps="24")
        assert ok is True
        assert out_mkv.exists()

        res = subprocess.run([muxer.mkvmerge_bin, "-J", str(out_mkv)], capture_output=True, text=True, check=True)
        data = json.loads(res.stdout)
        props = data["tracks"][0]["properties"]
        assert props.get("stereo_mode") == 13
        cp = props.get("codec_private_data", "")
        assert "6d766343" in cp  # mvcC box injected


def test_encode_job_title_optional():
    from stereoforge.pipeline.orchestrator import EncodeJob
    job_default = EncodeJob(input_file=Path("in.mp4"), output_file=Path("out.mkv"))
    assert job_default.title is None

    job_custom = EncodeJob(input_file=Path("in.mp4"), output_file=Path("out.mkv"), title="My Custom 3D Feature")
    assert job_custom.title == "My Custom 3D Feature"


def test_dual_files_matching():
    from stereoforge.pipeline.ingest import find_matching_eye_file

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        left = tmp_path / "MyFeature_Left.mp4"
        right = tmp_path / "MyFeature_Right.mp4"
        left.write_text("left")
        right.write_text("right")

        matched = find_matching_eye_file(left)
        assert matched is not None
        assert matched.name == "MyFeature_Right.mp4"


def test_anaglyph_filter_generation():
    from stereoforge.ui.preview import get_anaglyph_filter_config
    from stereoforge.pipeline.ingest import StereoFormat

    f_sbs, is_c = get_anaglyph_filter_config(StereoFormat.HALF_SBS, swap_eyes=False)
    assert not is_c
    assert "stereo3d=sbs2l:arcd" in f_sbs

    f_sbs_swap, _ = get_anaglyph_filter_config(StereoFormat.HALF_SBS, swap_eyes=True)
    assert "stereo3d=sbs2r:arcd" in f_sbs_swap

    f_tab, _ = get_anaglyph_filter_config(StereoFormat.HALF_TAB, swap_eyes=False)
    assert "stereo3d=ab2l:arcd" in f_tab

    f_dual, is_c2 = get_anaglyph_filter_config(StereoFormat.DUAL_FILES, swap_eyes=False, is_dual=True)
    assert is_c2
    assert "hstack" in f_dual

    # Test Full-SBS (sbsl) and Full-TAB (abl)
    f_fsbs, _ = get_anaglyph_filter_config(StereoFormat.FULL_SBS, swap_eyes=False)
    assert "stereo3d=sbsl:arcd" in f_fsbs
    assert "setsar=1" in f_fsbs

    f_ftab, _ = get_anaglyph_filter_config(StereoFormat.FULL_TAB, swap_eyes=False)
    assert "stereo3d=abl:arcd" in f_ftab
    assert "setsar=1" in f_ftab

    # Test standard Red/Cyan full color (arcc)
    f_arcc, _ = get_anaglyph_filter_config(StereoFormat.HALF_SBS, swap_eyes=False, mode="arcc")
    assert "stereo3d=sbs2l:arcc" in f_arcc

    # Test Trioscopic Green/Magenta (agmd)
    f_agmd, _ = get_anaglyph_filter_config(StereoFormat.HALF_SBS, swap_eyes=False, mode="agmd")
    assert "stereo3d=sbs2l:agmd" in f_agmd

    # Test Amber/Blue (aybd)
    f_aybd, _ = get_anaglyph_filter_config(StereoFormat.HALF_SBS, swap_eyes=False, mode="aybd")
    assert "stereo3d=sbs2l:aybd" in f_aybd


def test_h264_encoder_options_tuning():
    from stereoforge.pipeline.pass1_base import get_h264_encoder_options

    nvenc_args = get_h264_encoder_options("h264_nvenc", 20000, strict_bluray=True, fps=24.0)
    assert "-c:v" in nvenc_args
    assert "h264_nvenc" in nvenc_args
    assert "-b:v" in nvenc_args
    assert "20000k" in nvenc_args
    assert "-preset" in nvenc_args
    assert "p4" in nvenc_args
    assert "-profile:v" in nvenc_args and "high" in nvenc_args
    assert "-level:v" in nvenc_args and "4.1" in nvenc_args
    assert "-maxrate" in nvenc_args
    assert "-strict_gop" in nvenc_args

    # 60fps HFR must always select Level 4.2 even when strict_bluray=False
    nvenc_60 = get_h264_encoder_options("h264_nvenc", 20000, strict_bluray=False, fps=60.0)
    assert "-profile:v" in nvenc_60 and "high" in nvenc_60
    assert "-level:v" in nvenc_60 and "4.2" in nvenc_60
    assert "-maxrate" not in nvenc_60

    x264_args = get_h264_encoder_options("libx264", 15000, strict_bluray=False, fps=24.0)
    assert "-c:v" in x264_args
    assert "libx264" in x264_args
    assert "-preset" in x264_args
    assert "fast" in x264_args
    assert "-profile:v" in x264_args and "high" in x264_args
    assert "-level:v" in x264_args and "4.1" in x264_args
    assert "-maxrate" not in x264_args
    assert any("b-adapt=0:scenecut=0" in a for a in x264_args)


def test_wrap_mvc_stream_chunked():
    from stereoforge.pipeline.pass2_dependent import DependentViewEncoder
    from stereoforge.core.manifest import FrameManifest, StreamMetadata

    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        in_264 = p / "input.264"
        out_mvc = p / "output.mvc"

        # Create sample NAL sequence: SPS (7), PPS (8), IDR (5), Slice (1)
        test_stream = (
            b"\x00\x00\x00\x01\x67\x42\x00\x1e"          # SPS
            b"\x00\x00\x01\x68\xce\x3c\x80"              # PPS
            b"\x00\x00\x00\x01\x65\x88\x80\x01\x02\x03"  # IDR
            b"\x00\x00\x01\x21\x9a\x01\x04\x05\x06"      # Non-IDR Slice
        )
        in_264.write_bytes(test_stream)

        encoder = DependentViewEncoder()
        # Test with tiny chunk_size to rigorously test boundary conditions
        success = encoder._wrap_mvc_stream(in_264, out_mvc, chunk_size=8)
        assert success
        assert out_mvc.exists()

        data = out_mvc.read_bytes()
        # Verify SPS and PPS were written unmodified
        assert b"\x67\x42\x00\x1e" in data
        assert b"\x68\xce\x3c\x80" in data
        # Check that NAL 20 (Coded Slice Extension) is present in data
        # For non-anchor (Type 1 with ref_idc=1): (1 << 5) | 20 = 0x34
        # For anchor (Type 5 with ref_idc=3): (3 << 5) | 20 = 0x74
        assert b"\x74" in data
        assert b"\x34" in data


def test_dependent_view_encoder_gpu():
    from stereoforge.pipeline.pass2_dependent import DependentViewEncoder

    encoder = DependentViewEncoder(encoder="h264_nvenc")
    assert encoder.encoder == "h264_nvenc"


def test_bitstream_reader_writer_roundtrip():
    from stereoforge.core.mvc_syntax import BitstreamWriter, BitstreamReader

    w = BitstreamWriter()
    w.write_bits(0b1011, 4)
    w.write_ue(0)
    w.write_ue(1)
    w.write_ue(15)
    w.write_se(0)
    w.write_se(-3)
    w.write_se(4)
    w.write_trailing_bits()

    rbsp = w.get_rbsp()
    r = BitstreamReader(rbsp)

    assert r.read_bits(4) == 0b1011
    assert r.read_ue() == 0
    assert r.read_ue() == 1
    assert r.read_ue() == 15
    assert r.read_se() == 0
    assert r.read_se() == -3
    assert r.read_se() == 4


def test_subset_sps_generation():
    from stereoforge.core.mvc_syntax import MVCSubsetSPS

    subset_sps = MVCSubsetSPS.generate(width=1920, height=1080, sps_id=0, level_idc=41)
    assert subset_sps.startswith(b"\x00\x00\x00\x01")
    nal_header = subset_sps[4]
    nal_type = nal_header & 0x1F
    nal_ref = (nal_header >> 5) & 0x03
    assert nal_type == 15  # NAL_SUBSET_SPS
    assert nal_ref == 3    # Highest priority parameter set
    assert len(subset_sps) > 10


def test_prefix_nal_generation():
    from stereoforge.core.mvc_syntax import PrefixNAL

    prefix = PrefixNAL.generate(priority_id=0, temporal_id=0)
    assert prefix.startswith(b"\x00\x00\x00\x01")
    # Per ITU-T H.264 Annex H.7.3.2.12.1 (MVC), Prefix NAL is 4 bytes after start code (total 8 bytes)
    assert len(prefix) == 8
    nal_header = prefix[4]
    nal_type = nal_header & 0x1F
    assert nal_type == 14  # NAL_PREFIX


def test_subset_sps_from_base_sps_parity():
    from stereoforge.core.mvc_syntax import MVCSubsetSPS, parse_sps_params

    # Real High-profile Level 4.2 (0x2a) SPS with log2_max_fn=8, log2_max_poc_lsb=8, max_ref=4
    base_sps_42 = bytes.fromhex(
        "000000016764002aac2ca501e0089f97016a020202800001f480005dc07000000302dc6c00000f42405de511f1c29960"
    )
    base_info = parse_sps_params(base_sps_42)
    assert base_info is not None
    assert base_info["profile_idc"] == 100
    assert base_info["level_idc"] == 42

    sub_sps = MVCSubsetSPS.from_base_sps(base_sps_42)
    assert sub_sps.startswith(b"\x00\x00\x00\x01\x6f")
    sub_info = parse_sps_params(sub_sps)
    assert sub_info is not None
    assert sub_info["profile_idc"] == 128
    assert sub_info["level_idc"] == base_info["level_idc"] == 42
    assert sub_info["log2_max_frame_num"] == base_info["log2_max_frame_num"]
    assert sub_info["log2_max_poc_lsb"] == base_info["log2_max_poc_lsb"]
    assert sub_info["max_num_ref_frames"] == base_info["max_num_ref_frames"]
    assert sub_info["width"] == base_info["width"] == 1920
    assert sub_info["height"] == base_info["height"] == 1080


def test_inter_view_disparity_analysis():
    import numpy as np
    from stereoforge.core.inter_view import InterViewDisparityAnalyzer

    # Generate synthetic stereoscopic test pattern (H=120, W=160)
    # Left eye: circle at center (x=80)
    # Right eye: circle shifted horizontally by 10 pixels (x=70)
    left = np.zeros((120, 160, 3), dtype=np.uint8)
    right = np.zeros((120, 160, 3), dtype=np.uint8)

    y, x = np.ogrid[:120, :160]
    mask_left = (x - 80) ** 2 + (y - 60) ** 2 < 25 ** 2
    mask_right = (x - 70) ** 2 + (y - 60) ** 2 < 25 ** 2

    left[mask_left] = [200, 200, 200]
    right[mask_right] = [200, 200, 200]

    metrics = InterViewDisparityAnalyzer.analyze_pair(left, right)
    assert metrics.is_valid_3d is True
    assert metrics.mean_disparity >= 0.0
    assert metrics.estimated_bitrate_saving_pct >= 15.0


def test_pseudoscopic_inverted_eyes_detection():
    """Verify that detect_inverted_eyes reliably differentiates standard, inverted, and dark frames."""
    import numpy as np
    from stereoforge.core.disparity import detect_inverted_eyes

    # 1. Dark / transition frame test -> Indeterminate (confidence 0.0)
    dark_l = np.full((120, 160, 3), 10, dtype=np.uint8)
    dark_r = np.full((120, 160, 3), 10, dtype=np.uint8)
    res_dark = detect_inverted_eyes(dark_l, dark_r)
    assert res_dark["confidence"] == 0.0
    assert res_dark["is_inverted"] is False

    # 2. Standard stereoscopic pattern (background in top 40% has positive parallax x_R > x_L)
    left = np.zeros((200, 300, 3), dtype=np.uint8)
    right = np.zeros((200, 300, 3), dtype=np.uint8)
    y, x = np.ogrid[:80, :300]
    pattern_l = ((x // 10) % 2 == 0) & ((y // 10) % 2 == 0)
    left[:80, :][pattern_l] = 220
    pattern_r = (((x - 6) // 10) % 2 == 0) & ((y // 10) % 2 == 0)
    right[:80, :][pattern_r] = 220

    res_std = detect_inverted_eyes(left, right)
    assert res_std["is_inverted"] is False

    # 3. Inverted pattern (swapped channels produce negative parallax in upper background)
    res_inv = detect_inverted_eyes(right, left)
    assert res_inv["is_inverted"] is True


def test_cross_platform_assets_and_scripts():
    """Verify that all platform launchers, scripts, and encoders comply with OS requirements."""
    repo_root = Path(__file__).resolve().parents[1]

    # 1. Enforce pure LF (no CRLF) on Unix shell scripts (prevents \r errors on macOS & Linux)
    unix_scripts = [
        repo_root / "run_stereoforge.sh",
        repo_root / "scripts" / "package_macos.sh",
        repo_root / "scripts" / "package_linux.sh",
    ]
    for script in unix_scripts:
        if script.exists():
            content = script.read_bytes()
            assert b"\r\n" not in content, f"Script {script.name} must have LF line endings for macOS/Linux compatibility!"
            assert content.startswith(b"#!/usr/bin/env bash"), f"Script {script.name} must have a valid bash shebang!"

    # 2. Verify Windows launchers exist and are syntax-safe
    win_bat = repo_root / "run_stereoforge.bat"
    assert win_bat.exists()
    bat_text = win_bat.read_text(encoding="utf-8", errors="ignore")
    # Verify no unescaped parens in echo blocks that break cmd.exe parser
    for line in bat_text.splitlines():
        if "echo" in line.lower() and "(" in line and ")" in line:
            # If inside an if ( block, literal parens must be escaped as ^( or ^)
            assert "^(" in line or not line.strip().startswith("echo ("), f"Unescaped parenthesis in batch line: {line}"

    # 3. Verify hardware encoder configurations across all major OSes
    from stereoforge.pipeline.pass1_base import get_h264_encoder_options

    # macOS VideoToolbox
    mac_opts = get_h264_encoder_options("h264_videotoolbox", bitrate_kbps=28000, strict_bluray=True)
    assert "-c:v" in mac_opts and "h264_videotoolbox" in mac_opts
    assert "-b:v" in mac_opts and "28000k" in mac_opts

    # Linux / Windows NVENC
    nvenc_opts = get_h264_encoder_options("h264_nvenc", bitrate_kbps=28000, strict_bluray=True)
    assert "h264_nvenc" in nvenc_opts and "-preset" in nvenc_opts

    # Linux VAAPI
    vaapi_opts = get_h264_encoder_options("h264_vaapi", bitrate_kbps=28000, strict_bluray=True)
    assert "h264_vaapi" in vaapi_opts

    # Universal CPU libx264
    x264_opts = get_h264_encoder_options("libx264", bitrate_kbps=28000, strict_bluray=True)
    assert "libx264" in x264_opts and "-level:v" in x264_opts and "4.1" in x264_opts

    # 4. Verify GPU encoder detection excludes h264_mf software wrapper
    from stereoforge.pipeline.pass1_base import detect_best_h264_encoder, get_available_h264_encoders
    best_enc = detect_best_h264_encoder()
    assert best_enc != "h264_mf", "h264_mf is a Windows CPU software MFT and must never be chosen as GPU hardware encoder!"
    all_encs = get_available_h264_encoders()
    assert not any(enc == "h264_mf" for enc, _ in all_encs)


def test_mvcc_dual_pps_and_interview_prefix():
    """Verify mvcC carries both PPS[0] and PPS[1] and AU composer sets inter_view_flag on Base Prefix NAL 14."""
    from stereoforge.pipeline.muxer import _build_avcc_mvcc_codec_private, _compose_au_nals
    from stereoforge.core.mvc_syntax import (
        MVCSubsetSPS,
        MVCBitstreamHeader,
        MVCViewInfo,
        NAL_SUBSET_SPS,
        NAL_SLICE_EXT,
        NAL_PREFIX,
    )

    base_sps = bytes([0x67, 0x64, 0x00, 0x29, 0xAC, 0xD9, 0x40, 0x78, 0x02, 0x27, 0xE5, 0xC0, 0x44, 0x00, 0x00, 0x03, 0x00, 0x04, 0x00, 0x00, 0x03, 0x00, 0xF0, 0x3C, 0x60, 0xC6, 0x58])
    base_pps = bytes([0x68, 0xEB, 0xE3, 0xCB, 0x22, 0xC0])
    dep_pps = bytes([0x68, 0xCE, 0x38, 0x80])  # Distinct PPS (e.g. pps_id=1 from x264-mvc)
    subset_sps = MVCSubsetSPS.generate(1920, 1080, level_idc=41)[4:]

    cp = _build_avcc_mvcc_codec_private(base_sps, base_pps, subset_sps, dep_pps=dep_pps)
    mvcc_idx = cp.find(b"mvcC")
    assert mvcc_idx != -1, "mvcC box missing in CodecPrivate"
    mvcc_body = cp[mvcc_idx + 4:]
    # Walk mvcC body: 5 header bytes + numSPS(1) + 2*(2+len) -> numPPS
    p = 5
    num_sps = mvcc_body[p]
    assert num_sps == 2
    p += 1
    for _ in range(num_sps):
        slen = int.from_bytes(mvcc_body[p:p + 2], "big")
        p += 2 + slen
    num_pps = mvcc_body[p]
    assert num_pps == 2, f"Expected 2 PPS entries in mvcC (PPS[0] + PPS[1]), got {num_pps}"

    # Verify _compose_au_nals emits PPS[1] after Subset SPS and sets inter_view_flag=1 on Prefix NAL 14
    base_idr = bytes([0x65, 0x88, 0x84, 0x00, 0x10])
    mvc_ext_iv = MVCBitstreamHeader.pack_nal_header_extension(
        MVCViewInfo(view_id=1, is_base_view=False, inter_view_flag=True, anchor_pic_flag=True),
        non_idr_flag=False,
    )
    dep_anchor = bytes([(3 << 5) | NAL_SLICE_EXT]) + mvc_ext_iv + bytes([0x88, 0x84, 0x00, 0x10])

    nals = _compose_au_nals(
        [base_sps, base_pps, base_idr],
        [subset_sps, dep_pps, dep_anchor],
        subset_sps,
        is_first_au=True,
        dep_pps=dep_pps,
    )
    types = [n[0] & 0x1F for n in nals]
    assert types == [7, 8, NAL_SUBSET_SPS, 8, NAL_PREFIX, 5, NAL_SLICE_EXT], f"Unexpected AU NAL order: {types}"
    assert nals[3] == dep_pps
    prefix_nal = nals[4]
    assert len(prefix_nal) == 4
    assert ((prefix_nal[3] >> 1) & 1) == 1, "Prefix NAL 14 must set inter_view_flag=1 when View 1 uses inter-view ref"


def test_native_x264_mvc_encode():
    """Verify native stereoforge-core x264-mvc encodes Annex H Stereo High (128) inter-view frames."""
    from stereoforge_core.python.native_bridge import NativeMVCEngine, SLICE_IDR, SLICE_P, SLICE_B
    from stereoforge.core.mvc_syntax import (
        NAL_SUBSET_SPS,
        NAL_SLICE_EXT,
        parse_sps_params,
        parse_slice_header_info,
    )

    if not (NativeMVCEngine.is_available() and NativeMVCEngine.is_x264_mvc()):
        return

    w, h = 256, 144
    luma_sz = w * h
    uv_sz = (w // 2) * (h // 2)
    u_plane = bytes([128] * uv_sz)
    v_plane = bytes([128] * uv_sz)

    # Display-order plan for 12 frames with bframes=2: IDR(0), B(2), B(4), P(6), B(8), B(10), P(12), B(14), B(16), P(18), B(20), P(22)
    plan = [
        (SLICE_IDR, 0, 0),
        (SLICE_B, 2, None),
        (SLICE_B, 4, None),
        (SLICE_P, 6, None),
        (SLICE_B, 8, None),
        (SLICE_B, 10, None),
        (SLICE_P, 12, None),
        (SLICE_B, 14, None),
        (SLICE_B, 16, None),
        (SLICE_P, 18, None),
        (SLICE_B, 20, None),
        (SLICE_P, 22, None),
    ]

    eng = NativeMVCEngine(
        width=w, height=h, bitrate_kbps=2000, fps_num=24000, fps_den=1001,
        strict_bluray=True, gop_size=24, level_idc=41, log2_max_frame_num=4,
        log2_max_poc_lsb=5, poc_type=0, bframes=2, pps_id=1, ref_frames=3,
    )
    chunks = []
    try:
        for i, (hint, poc, idr_id) in enumerate(plan):
            left_y = bytes(((x + y * 2 + i * 5) & 0xFF) for y in range(h) for x in range(w))
            right_y = bytes((((x + 6) + y * 2 + i * 5) & 0xFF) for y in range(h) for x in range(w))
            pkt = eng.encode_dependent_frame(
                right_y=right_y, right_u=u_plane, right_v=v_plane,
                left_y=left_y, left_u=u_plane, left_v=v_plane,
                is_keyframe=(hint == SLICE_IDR), pts=i, dts=i,
                slice_type_hint=hint, poc=poc, idr_pic_id=idr_id,
            )
            if pkt:
                chunks.append(pkt)
        while True:
            pkt = eng.flush()
            if pkt is None:
                break
            chunks.append(pkt)
    finally:
        eng.close()

    assert len(chunks) == len(plan), f"Expected {len(plan)} encoded frames, got {len(chunks)}"

    stream = b"".join(chunks)
    # Split Annex B NALs (both 3-byte 00 00 01 and 4-byte 00 00 00 01 start codes)
    sc_list = []
    pos = 0
    while True:
        idx = stream.find(b"\x00\x00\x01", pos)
        if idx == -1:
            break
        if idx > 0 and stream[idx - 1] == 0:
            sc_list.append((idx - 1, 4))
        else:
            sc_list.append((idx, 3))
        pos = idx + 3
    nals = []
    for k, (sp, sl) in enumerate(sc_list):
        ep = sc_list[k + 1][0] if k + 1 < len(sc_list) else len(stream)
        nal = stream[sp + sl:ep]
        if nal:
            nals.append(nal)

    sub_sps = next((n for n in nals if (n[0] & 0x1F) == NAL_SUBSET_SPS), None)
    pps = next((n for n in nals if (n[0] & 0x1F) == 8), None)
    slices = [n for n in nals if (n[0] & 0x1F) == NAL_SLICE_EXT]

    assert sub_sps is not None, "Subset SPS (NAL 15) missing from x264-mvc output"
    assert pps is not None, "PPS (NAL 8) missing from x264-mvc output"
    assert len(slices) == len(plan), f"Expected {len(plan)} NAL 20 slices, got {len(slices)}"

    sps_info = parse_sps_params(sub_sps)
    assert sps_info["profile_idc"] == 128, f"Expected Stereo High (128), got {sps_info['profile_idc']}"
    assert sps_info["level_idc"] == 41

    # Frame 0 must be an Anchor P-slice with non_idr_flag=0, anchor_pic_flag=1, inter_view_flag=1, pps_id=1
    s0 = slices[0]
    sh0 = parse_slice_header_info(s0, sps_info)
    assert sh0["is_idr"] is True
    assert sh0["slice_type"] == 0, f"Expected Anchor P-slice (0), got {sh0['slice_type']}"
    assert sh0["pps_id"] == 1
    assert ((s0[3] >> 2) & 1) == 1, "anchor_pic_flag must be 1 on Anchor AU"
    assert ((s0[3] >> 1) & 1) == 1, "inter_view_flag must be 1 on x264-mvc slice"


if __name__ == "__main__":
    test_frame_manifest_serialization()
    test_mvc_nal_header_packing()
    test_ingest_filter_generation()
    test_interleave_mvc_streams()
    test_inject_mvcc_into_mkv()
    test_encode_job_title_optional()
    test_dual_files_matching()
    test_anaglyph_filter_generation()
    test_h264_encoder_options_tuning()
    test_wrap_mvc_stream_chunked()
    test_dependent_view_encoder_gpu()
    test_bitstream_reader_writer_roundtrip()
    test_subset_sps_generation()
    test_prefix_nal_generation()
    test_inter_view_disparity_analysis()
    test_cross_platform_assets_and_scripts()
    test_mvcc_dual_pps_and_interview_prefix()
    test_native_x264_mvc_encode()
    print("ALL PURE PYTHON TESTS PASSED!")
