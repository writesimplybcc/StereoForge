"""Pass 2: Dependent View (Right Eye) MVC Stream Pipeline.

Slaves to the FrameManifest generated in Pass 1, ingests reconstructed
Left Eye frames as inter-view references, and emits an Annex H-compliant
elementary MVC stream (`.mvc`) with NAL Unit Type 20 slices.
"""

from pathlib import Path
from typing import Optional, Callable, List, Tuple, Dict, Any
import subprocess
import shutil
import time

from stereoforge.core.manifest import FrameManifest
from stereoforge.core.mvc_syntax import (
    NAL_SLICE_EXT,
    NAL_SUBSET_SPS,
    MVCViewInfo,
    MVCBitstreamHeader,
    MVCSubsetSPS,
    parse_sps_params,
    parse_slice_header_info,
)
from stereoforge.pipeline.ingest import MediaProfile, IngestionEngine, StereoFormat
from stereoforge.pipeline.pass1_base import detect_best_h264_encoder, get_h264_encoder_options
from stereoforge.pipeline.muxer import _iter_annexb_nals, _iter_access_units


def _read_exact(stream, size: int) -> bytes:
    """Reads exactly `size` bytes from a pipe stream, or fewer at EOF."""
    chunks = []
    remaining = size
    while remaining > 0:
        data = stream.read(remaining)
        if not data:
            break
        chunks.append(data)
        remaining -= len(data)
    return b"".join(chunks) if len(chunks) != 1 else chunks[0]


def _parse_fps_fraction(fps_str: Optional[str], fps_float: float) -> Tuple[int, int]:
    """Converts fps_str (e.g. '24000/1001', '60') or float into an exact integer fraction."""
    if fps_str:
        s = str(fps_str).strip()
        if "/" in s:
            try:
                num_s, den_s = s.split("/", 1)
                num, den = int(num_s), int(den_s)
                if num > 0 and den > 0:
                    return num, den
            except Exception:
                pass
    fps_val = fps_float if fps_float > 0 else 24000.0 / 1001.0
    if abs(fps_val - 24000.0 / 1001.0) < 0.01:
        return 24000, 1001
    if abs(fps_val - 30000.0 / 1001.0) < 0.01:
        return 30000, 1001
    if abs(fps_val - 60000.0 / 1001.0) < 0.01:
        return 60000, 1001
    if abs(fps_val - round(fps_val)) < 0.005:
        return int(round(fps_val)), 1
    return int(round(fps_val * 1000)), 1000


def _format_eta(seconds: float) -> str:
    """Formats remaining seconds cleanly as MM:SS or H:MM:SS."""
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _analyze_base_bitstream(
    base_bitstream_path: Path,
    expected_frames: int = 0,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> Optional[Dict[str, Any]]:
    """Inspects Pass 1 Base View H.264 bitstream to extract exact SPS, GOP, B-frame,
    and per-display-frame (slice_type_hint, exact_poc, idr_pic_id) synchronization plan.

    Works universally for ANY Pass 1 encoder (NVENC, QSV, AMF, VideoToolbox, libx264),
    including poc_type=0 (step-1 or step-2 POC) and poc_type=2, with bf=0 or bf>0.
    """
    from stereoforge_core.python.native_bridge import SLICE_IDR, SLICE_P, SLICE_B

    base_sps: Optional[bytes] = None
    for nal in _iter_annexb_nals(base_bitstream_path):
        if (nal[0] & 0x1F) == 7:
            base_sps = nal
            break
    if base_sps is None:
        return None

    sps_info = parse_sps_params(base_sps)
    if not sps_info:
        return None

    poc_type = sps_info.get("poc_type", 0)
    log2_max_poc_lsb = sps_info.get("log2_max_poc_lsb", 0)
    max_poc_lsb = (1 << log2_max_poc_lsb) if (poc_type == 0 and log2_max_poc_lsb > 0) else 0

    display_plan: List[Tuple[int, Optional[int], Optional[int]]] = []
    gop_lengths: List[int] = []
    max_consec_b = 0
    cur_consec_b = 0

    gop_buf: List[Tuple[int, int, bool, int, Optional[int]]] = []
    prev_poc_msb = 0
    prev_poc_lsb = 0

    def flush_gop() -> None:
        if not gop_buf:
            return
        gop_lengths.append(len(gop_buf))
        # Sort closed GOP by unwrapped POC -> exact display order
        ordered = sorted(gop_buf, key=lambda item: (item[1], item[0]))
        for _, poc_val, is_idr, slice_type, idr_pic_id in ordered:
            if is_idr:
                hint = SLICE_IDR
            elif slice_type == 1:
                hint = SLICE_B
            else:
                hint = SLICE_P
            poc_arg = poc_val if poc_type == 0 else None
            idr_arg = idr_pic_id if is_idr else None
            display_plan.append((hint, poc_arg, idr_arg))

    scanned_frames = 0
    last_report_time = time.monotonic()
    last_report_pct = -1.0

    for au in _iter_access_units(base_bitstream_path):
        base_slice = next((n for n in au if (n[0] & 0x1F) in (1, 5)), None)
        if base_slice is None:
            continue
        sh = parse_slice_header_info(base_slice, sps_info)
        if sh is None:
            continue

        is_idr = bool(sh["is_idr"])
        slice_type = int(sh["slice_type"])
        if slice_type == 1:
            cur_consec_b += 1
            if cur_consec_b > max_consec_b:
                max_consec_b = cur_consec_b
        else:
            cur_consec_b = 0

        if is_idr and gop_buf:
            flush_gop()
            gop_buf = []
            prev_poc_msb = 0
            prev_poc_lsb = 0

        if poc_type == 0 and max_poc_lsb > 0 and sh["poc_lsb"] is not None:
            poc_lsb = int(sh["poc_lsb"])
            if is_idr:
                poc_msb = 0
                prev_poc_msb = 0
                prev_poc_lsb = 0
            else:
                if poc_lsb < prev_poc_lsb and (prev_poc_lsb - poc_lsb) >= (max_poc_lsb // 2):
                    poc_msb = prev_poc_msb + max_poc_lsb
                elif poc_lsb > prev_poc_lsb and (poc_lsb - prev_poc_lsb) > (max_poc_lsb // 2):
                    poc_msb = prev_poc_msb - max_poc_lsb
                else:
                    poc_msb = prev_poc_msb
                if sh["nal_ref_idc"] != 0:
                    prev_poc_msb = poc_msb
                    prev_poc_lsb = poc_lsb
            poc_val = poc_msb + poc_lsb
        else:
            poc_val = len(gop_buf) * 2

        gop_buf.append((len(gop_buf), poc_val, is_idr, slice_type, sh["idr_pic_id"]))
        scanned_frames += 1

        if progress_cb and (scanned_frames % 250 == 0):
            now = time.monotonic()
            if expected_frames > 0:
                pct = min(99.9, (scanned_frames / expected_frames) * 100.0)
                if (pct - last_report_pct >= 5.0 and now - last_report_time >= 0.5) or (now - last_report_time >= 2.0):
                    progress_cb(min(scanned_frames, expected_frames), expected_frames)
                    last_report_pct = pct
                    last_report_time = now
            elif now - last_report_time >= 2.0:
                progress_cb(scanned_frames, 0)
                last_report_time = now

    flush_gop()
    if not display_plan:
        return None

    if progress_cb:
        final_total = expected_frames if expected_frames > 0 else len(display_plan)
        progress_cb(final_total, final_total)

    max_gop = max(gop_lengths) if gop_lengths else len(display_plan)
    return {
        "sps": sps_info,
        "gop_size": max(max_gop, 24),
        "bframes": max_consec_b,
        "display_plan": display_plan,
    }


class DependentViewEncoder:
    """Manages Pass 2 MVC encoding slaved to the base view manifest."""

    def __init__(self, ffmpeg_bin: str = "ffmpeg", encoder: Optional[str] = None):
        self.ffmpeg_bin = ffmpeg_bin
        self.encoder = encoder or detect_best_h264_encoder(ffmpeg_bin)

    def encode(
        self,
        profile: MediaProfile,
        base_bitstream_path: Path,
        manifest: FrameManifest,
        output_dependent_264: Path,
        output_dependent_mvc: Optional[Path] = None,
        bitrate_kbps: int = 12000,
        strict_bluray: bool = True,
        swap_eyes: bool = False,
        right_file: Optional[Path] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        use_native_mvc: bool = False,
        encoder_override: Optional[str] = None,
        status_cb: Optional[Callable[[str, float], None]] = None,
    ) -> bool:
        """Encodes the Dependent View (Right Eye) with exact GOP/POC/SPS parity to Pass 1.

        Uses the exact same H.264 encoder and deterministic locked-GOP parameters as Pass 1
        so Base View (Left) and Dependent View (Right) share bit-exact GOP structure,
        B-frame reordering, POCs, Profile/Level, and PPS, then packages into Annex H MVC
        (Subset SPS NAL 15 derived directly from the encoder's SPS + NAL 20 slices).
        """
        chosen_encoder = encoder_override if (encoder_override and encoder_override != "auto") else self.encoder
        input_media = right_file if (right_file and right_file.exists()) else profile.path
        _, right_filter = IngestionEngine.get_filter_chains(profile, swap_eyes=swap_eyes)

        if use_native_mvc and output_dependent_mvc is not None:
            try:
                from stereoforge_core.python.native_bridge import NativeMVCEngine
                if NativeMVCEngine.is_available() and NativeMVCEngine.is_x264_mvc():
                    print(
                        f"[StereoForge] Pass 2 Dependent View encoding with native x264-mvc "
                        f"({NativeMVCEngine.version()}, Target: {bitrate_kbps} kbps, True Inter-View Prediction)..."
                    )
                    print(f"             Input: {input_media.name}")
                    if self._encode_native_mvc(
                        profile=profile,
                        base_bitstream_path=base_bitstream_path,
                        manifest=manifest,
                        output_dependent_mvc=output_dependent_mvc,
                        bitrate_kbps=bitrate_kbps,
                        strict_bluray=strict_bluray,
                        swap_eyes=swap_eyes,
                        right_file=right_file,
                        progress_cb=progress_cb,
                        status_cb=status_cb,
                    ):
                        return True
                    print("[StereoForge] ⚠️ Native x264-mvc encode failed; falling back to temporal MVC wrapper...")
            except Exception as e:
                print(f"[StereoForge] ⚠️ Native x264-mvc unavailable ({e}); falling back to temporal MVC wrapper...")

        print(f"[StereoForge] Pass 2 Dependent View encoding with {chosen_encoder} (Target: {bitrate_kbps} kbps)...")
        print(f"             Input: {input_media.name}")
        print(f"             Synchronizing across {len(manifest.frames)} frames from manifest...")

        # Pass 2 Video Encoding with exact GOP/B-frame/SPS locking matching Pass 1
        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-hwaccel", "auto",
            "-i", str(input_media),
        ]
        if profile.stereo_format == StereoFormat.MULTI_STREAM_AVI:
            cmd.extend(["-map", "0:v:0" if swap_eyes else "0:v:1"])
        cmd.extend([
            "-vf", right_filter,
            "-pix_fmt", "yuv420p",
        ])
        cmd.extend(get_h264_encoder_options(chosen_encoder, bitrate_kbps, strict_bluray=strict_bluray, fps=profile.fps))
        cmd.extend([
            "-an",
            "-f", "h264",
            str(output_dependent_264)
        ])

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", check=True)
        except subprocess.CalledProcessError as e:
            print(f"[StereoForge] Pass 2 failed: {e.stderr}")
            return False

        if output_dependent_mvc:
            # Convert raw H.264 SPS (NAL 7) -> Subset SPS (NAL 15) and slice NAL units (1/5) -> NAL 20
            print("[StereoForge] Packaging Annex H MVC Subset SPS (NAL 15) and NAL Unit Type 20 slices...")
            return self._wrap_mvc_stream(output_dependent_264, output_dependent_mvc, manifest)

        return True

    def _encode_native_mvc(
        self,
        profile: MediaProfile,
        base_bitstream_path: Path,
        manifest: FrameManifest,
        output_dependent_mvc: Path,
        bitrate_kbps: int,
        strict_bluray: bool = True,
        swap_eyes: bool = False,
        right_file: Optional[Path] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        status_cb: Optional[Callable[[str, float], None]] = None,
    ) -> bool:
        """Encodes Dependent View via native x264-mvc (ITU-T H.264 Annex H Stereo High 128)
        with real inter-view prediction from reconstructed Pass 1 Left Eye frames and
        exact Base View SPS/GOP/POC/B-frame lock."""
        try:
            from stereoforge_core.python.native_bridge import NativeMVCEngine, SLICE_IDR
            if not (NativeMVCEngine.is_available() and NativeMVCEngine.is_x264_mvc()):
                return False
        except Exception:
            return False

        def emit_status(msg: str, pass2_frac: float) -> None:
            if status_cb:
                status_cb(msg, max(0.0, min(1.0, pass2_frac)))
            else:
                print(f"[StereoForge] {msg}", flush=True)

        expected_frames = len(manifest.frames) if (manifest and getattr(manifest, "frames", None)) else 0
        emit_status(
            f"Pass 2a: Analyzing Base View GOP/POC layout... 0.0% (0 / {expected_frames:,} frames)"
            if expected_frames > 0
            else "Pass 2a: Analyzing Base View GOP/POC layout...",
            0.0,
        )

        def on_analyze_progress(done: int, total: int) -> None:
            if total > 0:
                pct = (done / total) * 100.0
                emit_status(
                    f"Pass 2a: Analyzing Base View GOP/POC layout... {pct:5.1f}% ({done:,} / {total:,} frames)",
                    0.15 * (done / total),
                )
            else:
                emit_status(
                    f"Pass 2a: Analyzing Base View GOP/POC layout... ({done:,} frames scanned)",
                    0.075,
                )

        plan = _analyze_base_bitstream(
            base_bitstream_path,
            expected_frames=expected_frames,
            progress_cb=on_analyze_progress,
        )
        if not plan:
            print("[StereoForge] ⚠️ Failed to parse Pass 1 Base bitstream for x264-mvc sync.")
            return False

        sps_info = plan["sps"]
        display_plan = plan["display_plan"]
        w = int(sps_info.get("width") or 1920)
        h = int(sps_info.get("height") or 1080)
        fps_num, fps_den = _parse_fps_fraction(getattr(profile, "fps_str", None), profile.fps)

        print(
            f"             Syncing to Base View: {w}x{h} @ {fps_num}/{fps_den} fps, "
            f"Level {sps_info['level_idc'] / 10:.1f}, poc_type={sps_info['poc_type']}, "
            f"bframes={plan['bframes']}, frames={len(display_plan)}",
            flush=True,
        )

        native = NativeMVCEngine(
            width=w,
            height=h,
            bitrate_kbps=bitrate_kbps,
            fps_num=fps_num,
            fps_den=fps_den,
            strict_bluray=strict_bluray,
            gop_size=plan["gop_size"],
            level_idc=int(sps_info["level_idc"]),
            log2_max_frame_num=int(sps_info["log2_max_frame_num"]),
            log2_max_poc_lsb=int(sps_info["log2_max_poc_lsb"]),
            poc_type=int(sps_info["poc_type"]),
            bframes=int(plan["bframes"]),
            pps_id=1,
            ref_frames=3,
        )

        input_media = right_file if (right_file and right_file.exists()) else profile.path
        _, right_filter = IngestionEngine.get_filter_chains(profile, target_w=w, target_h=h, swap_eyes=swap_eyes)

        # Pipe 1: Reconstructed Left Eye decoded in software from base_bitstream_path.
        # For non-mod16 resolutions (e.g. 1920x1080 -> 1920x1088 coded macroblocks), decode
        # uncropped (-apply_cropping 0) so x264-mvc sees Pass 1's exact hidden DPB rows
        # (e.g. NVENC's Y=0 rows 1080-1087) instead of synthetic edge replication, preventing
        # encoder-decoder reference drift ("black teeth") along the bottom edge during vertical pans.
        coded_w = ((w + 15) // 16) * 16
        coded_h = ((h + 15) // 16) * 16
        use_uncropped_left = (coded_w != w) or (coded_h != h)
        cmd_l = [self.ffmpeg_bin, "-y"]
        if use_uncropped_left:
            cmd_l.extend(["-apply_cropping", "0"])
        cmd_l.extend([
            "-i", str(base_bitstream_path),
            "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"
        ])
        # Pipe 2: Right Eye raw YUV420p
        cmd_r = [
            self.ffmpeg_bin, "-y",
            "-hwaccel", "auto",
            "-i", str(input_media),
        ]
        if profile.stereo_format == StereoFormat.MULTI_STREAM_AVI:
            cmd_r.extend(["-map", "0:v:0" if swap_eyes else "0:v:1"])
        cmd_r.extend([
            "-vf", right_filter,
            "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"
        ])

        proc_l = subprocess.Popen(cmd_l, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        proc_r = subprocess.Popen(cmd_r, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

        luma_sz = w * h
        uv_sz = (w // 2) * (h // 2)
        frame_sz = luma_sz + 2 * uv_sz
        left_w = coded_w if use_uncropped_left else w
        left_h = coded_h if use_uncropped_left else h
        left_luma_sz = left_w * left_h
        left_uv_sz = (left_w // 2) * (left_h // 2)
        left_frame_sz = left_luma_sz + 2 * left_uv_sz
        total_frames = len(display_plan)
        emitted_frames = 0
        enc_start = time.monotonic()
        last_enc_log_time = enc_start
        last_enc_log_pct = -1.0

        emit_status(
            f"Pass 2b: Encoding Right Eye (x264-mvc)...   0.0% (0 / {total_frames:,} frames)",
            0.15,
        )

        try:
            with open(output_dependent_mvc, "wb") as fout:
                f_idx = 0
                while f_idx < total_frames:
                    raw_l = _read_exact(proc_l.stdout, left_frame_sz)
                    raw_r = _read_exact(proc_r.stdout, frame_sz)
                    if len(raw_l) < left_frame_sz or len(raw_r) < frame_sz:
                        break

                    hint, poc_val, idr_id = display_plan[f_idx]
                    chunk = native.encode_dependent_frame(
                        right_y=raw_r[:luma_sz],
                        right_u=raw_r[luma_sz:luma_sz + uv_sz],
                        right_v=raw_r[luma_sz + uv_sz:frame_sz],
                        left_y=raw_l[:left_luma_sz],
                        left_u=raw_l[left_luma_sz:left_luma_sz + left_uv_sz],
                        left_v=raw_l[left_luma_sz + left_uv_sz:left_frame_sz],
                        is_keyframe=(hint == SLICE_IDR),
                        pts=f_idx,
                        dts=f_idx,
                        slice_type_hint=hint,
                        poc=poc_val,
                        idr_pic_id=idr_id,
                        left_uncropped_mod16=use_uncropped_left,
                    )
                    if chunk:
                        fout.write(chunk)
                        emitted_frames += 1

                    f_idx += 1
                    if total_frames > 0 and (f_idx % 10 == 0 or f_idx == total_frames):
                        if progress_cb:
                            progress_cb(f_idx, total_frames)
                        now = time.monotonic()
                        pct = (f_idx / total_frames) * 100.0
                        elapsed_enc = max(now - enc_start, 1e-6)
                        should_log = (
                            f_idx == total_frames
                            or ((pct - last_enc_log_pct >= 2.0) and (now - last_enc_log_time >= 1.0))
                            or (now - last_enc_log_time >= 3.0)
                        )
                        if should_log:
                            cur_fps = f_idx / elapsed_enc
                            rem_frames = total_frames - f_idx
                            if rem_frames > 0 and cur_fps > 0:
                                eta_str = f" | ETA {_format_eta(rem_frames / cur_fps)}"
                            else:
                                eta_str = ""
                            emit_status(
                                f"Pass 2b: Encoding Right Eye (x264-mvc)... {pct:5.1f}% "
                                f"({f_idx:,} / {total_frames:,} frames | {cur_fps:.1f} fps{eta_str})",
                                0.15 + 0.85 * (f_idx / total_frames),
                            )
                            last_enc_log_pct = pct
                            last_enc_log_time = now

                # Drain all delayed frames from lookahead / frame-threading / B-frame reorder buffer
                while True:
                    chunk = native.flush()
                    if chunk is None:
                        break
                    if chunk:
                        fout.write(chunk)
                        emitted_frames += 1

            if emitted_frames == 0 or not output_dependent_mvc.exists() or output_dependent_mvc.stat().st_size == 0:
                print(f"[StereoForge] ⚠️ Native x264-mvc emitted 0 frames (fed={f_idx}/{total_frames}).")
                return False

            if emitted_frames != total_frames:
                print(f"[StereoForge] ⚠️ Native x264-mvc frame count mismatch: emitted={emitted_frames}, base={total_frames}.")
                return False

            print(f"[StereoForge] ✅ Native x264-mvc encoded {emitted_frames} inter-view frames.")
            return True
        except Exception as e:
            print(f"[StereoForge] Native MVC encode error: {e}")
            return False
        finally:
            for p in (proc_l, proc_r):
                try:
                    if p.stdout:
                        p.stdout.close()
                except Exception:
                    pass
                try:
                    p.kill()
                    p.wait(timeout=3)
                except Exception:
                    pass
            native.close()

    def _wrap_mvc_stream(
        self,
        input_264: Path,
        output_mvc: Path,
        manifest: Optional[FrameManifest] = None,
        chunk_size: int = 1024 * 1024
    ) -> bool:
        """Wraps standard H.264 NAL units into an Annex H MVC elementary stream.

        - Converts High-profile SPS (NAL 7) into a bit-matched Subset SPS (NAL 15)
          with Stereo High Profile (128), exact level_idc, and seq_parameter_set_mvc_extension().
        - Wraps slice NAL units (Type 1 and 5) into MVC Type 20 extension slices
          with matching nal_ref_idc, non_idr_flag, anchor_pic_flag, and view_id=1.
        - Uses chunked streaming buffers (1MB default) to process multi-gigabyte bitstreams
          without loading the entire file into memory.
        """
        view_info = MVCViewInfo(
            view_id=1,  # Right Eye
            is_base_view=False,
            inter_view_flag=False,
            anchor_pic_flag=False,
            priority_id=0,
            temporal_id=0
        )

        mvc_ext_header = MVCBitstreamHeader.pack_nal_header_extension(view_info, non_idr_flag=True)
        mvc_ext_anchor = MVCBitstreamHeader.pack_nal_header_extension(
            MVCViewInfo(view_id=1, is_base_view=False, inter_view_flag=False, anchor_pic_flag=True),
            non_idr_flag=False
        )

        def write_nal(fout, nal_with_sc: bytes, sc_len: int) -> None:
            if len(nal_with_sc) <= sc_len:
                fout.write(nal_with_sc)
                return
            nal_byte = nal_with_sc[sc_len]
            nal_ref = (nal_byte >> 5) & 0x03
            nal_type = nal_byte & 0x1F
            if nal_type in (1, 5):
                fout.write(nal_with_sc[:sc_len])
                fout.write(bytes([(nal_ref << 5) | NAL_SLICE_EXT]))
                fout.write(mvc_ext_anchor if nal_type == 5 else mvc_ext_header)
                fout.write(nal_with_sc[sc_len + 1:])
            elif nal_type == 7 and len(nal_with_sc) >= sc_len + 5 and nal_with_sc[sc_len + 1] in (100, 110, 122, 244):
                # Derive bit-exact Stereo High (128) Subset SPS (NAL 15) from encoder's High SPS
                subset_sps = MVCSubsetSPS.from_base_sps(nal_with_sc[sc_len:], inter_view_refs=False, include_start_code=True)
                fout.write(subset_sps)
            else:
                fout.write(nal_with_sc)

        try:
            with open(input_264, "rb") as fin, open(output_mvc, "wb") as fout:
                buf = bytearray()
                while True:
                    chunk = fin.read(chunk_size)
                    if not chunk:
                        break
                    buf.extend(chunk)

                    # Find all start codes in buf
                    sc_list = []
                    i = 0
                    while True:
                        idx = buf.find(b"\x00\x00\x01", i)
                        if idx == -1:
                            break
                        if idx > 0 and buf[idx - 1] == 0:
                            sc_list.append((idx - 1, 4))
                        else:
                            sc_list.append((idx, 3))
                        i = idx + 3

                    # Process all complete NAL units except the last (which may be incomplete across chunks)
                    if len(sc_list) > 1:
                        if sc_list[0][0] > 0:
                            fout.write(buf[:sc_list[0][0]])

                        for k in range(len(sc_list) - 1):
                            sc_pos, sc_len = sc_list[k]
                            next_sc_pos = sc_list[k + 1][0]
                            write_nal(fout, bytes(buf[sc_pos:next_sc_pos]), sc_len)

                        buf = buf[sc_list[-1][0]:]

                # Process final remaining NAL units in buffer at EOF
                if buf:
                    sc_list = []
                    i = 0
                    while True:
                        idx = buf.find(b"\x00\x00\x01", i)
                        if idx == -1:
                            break
                        if idx > 0 and buf[idx - 1] == 0:
                            sc_list.append((idx - 1, 4))
                        else:
                            sc_list.append((idx, 3))
                        i = idx + 3

                    if sc_list:
                        if sc_list[0][0] > 0:
                            fout.write(buf[:sc_list[0][0]])
                        for k in range(len(sc_list)):
                            sc_pos, sc_len = sc_list[k]
                            next_sc_pos = sc_list[k + 1][0] if k + 1 < len(sc_list) else len(buf)
                            write_nal(fout, bytes(buf[sc_pos:next_sc_pos]), sc_len)
                    else:
                        fout.write(buf)

            return True
        except Exception as e:
            print(f"[StereoForge] MVC packaging error: {e}")
            return False
