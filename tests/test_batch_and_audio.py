"""Unit tests for Multi-Track Audio Preservation & Batch Queue System."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from stereoforge.pipeline.ingest import MediaProfile, StereoFormat
from stereoforge.pipeline.orchestrator import EncodeJob, JobResult, BatchProgress, StereoForgePipeline
from stereoforge.cli import scan_batch_jobs
from stereoforge.pipeline.muxer import MuxerEngine


def test_batch_progress_and_job_result():
    job1 = EncodeJob(input_file=Path("movie1.mp4"), output_file=Path("movie1_3D.mkv"))
    job2 = EncodeJob(input_file=Path("movie2.mp4"), output_file=Path("movie2_3D.mkv"))

    res1 = JobResult(job=job1, success=True, elapsed_seconds=12.5, output_size_bytes=1024000)
    assert res1.success is True
    assert res1.elapsed_seconds == 12.5
    assert res1.error is None

    res2 = JobResult(job=job2, success=False, error="Simulated codec error", elapsed_seconds=1.2)
    assert res2.success is False
    assert "Simulated codec error" in res2.error

    batch = BatchProgress(
        current_job_index=1,
        total_jobs=2,
        current_job=job2,
        completed_jobs=1,
        failed_jobs=0,
        overall_progress=0.75,
        job_results=[res1]
    )
    assert batch.current_job_index == 1
    assert batch.total_jobs == 2
    assert batch.completed_jobs == 1
    assert batch.overall_progress == 0.75


def test_scan_batch_jobs_dual_files_and_singles():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        out_dir = tmp_path / "Output"
        out_dir.mkdir()

        # Create mock video files
        (tmp_path / "Avatar_left.mp4").write_text("dummy")
        (tmp_path / "Avatar_right.mp4").write_text("dummy")
        (tmp_path / "Hugo_SBS.mkv").write_text("dummy")
        (tmp_path / "AlreadyEncoded_3D.mkv").write_text("dummy")  # Should be skipped

        jobs = scan_batch_jobs(
            batch_dir=tmp_path,
            output_dir=out_dir,
            output_format="mkv",
            bitrate=30,
            engine_mode="native_mvc"
        )

        assert len(jobs) == 2  # Avatar pair (1 job) + Hugo_SBS (1 job)

        # Check Avatar pair
        avatar_job = next(j for j in jobs if "Avatar" in j.input_file.name)
        assert avatar_job.right_file is not None
        assert "right" in avatar_job.right_file.name.lower()
        assert avatar_job.layout_override == StereoFormat.DUAL_FILES

        # Check Hugo single file
        hugo_job = next(j for j in jobs if "Hugo" in j.input_file.name)
        assert hugo_job.right_file is None
        assert hugo_job.output_file.name == "Hugo_SBS_3D.mkv"


def test_pipeline_run_batch_execution():
    pipeline = StereoForgePipeline()

    job1 = EncodeJob(input_file=Path("mock1.mp4"), output_file=Path("mock1_3D.mkv"))
    job2 = EncodeJob(input_file=Path("mock2.mp4"), output_file=Path("mock2_3D.mkv"))

    progress_events = []
    def on_batch_prog(bp: BatchProgress):
        progress_events.append(bp.overall_progress)

    # Mock pipeline.run to succeed on job1 and fail on job2
    def mock_run(job, progress_cb=None):
        if "mock1" in job.input_file.name:
            if progress_cb:
                progress_cb("Pass 1", 0.5)
                progress_cb("Pass 2", 1.0)
            return True
        else:
            raise RuntimeError("Corrupted audio track")

    with patch.object(pipeline, "run", side_effect=mock_run):
        results = pipeline.run_batch(
            jobs=[job1, job2],
            batch_progress_cb=on_batch_prog,
            stop_on_error=False
        )

    assert len(results) == 2
    assert results[0].success is True
    assert results[1].success is False
    assert "Corrupted audio track" in results[1].error
    assert len(progress_events) > 0
    assert progress_events[-1] == 1.0


def test_tsmuxer_multi_track_meta_generation():
    muxer = MuxerEngine()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        base_video = tmp_path / "base.264"
        dep_mvc = tmp_path / "dep.mvc"
        out_iso = tmp_path / "output.iso"
        base_video.write_bytes(b"\x00\x00\x00\x01\x67")
        dep_mvc.write_bytes(b"\x00\x00\x00\x01\x20")

        audio_streams = [
            {"audio_index": 0, "codec": "truehd", "language": "eng"},
            {"audio_index": 1, "codec": "dts", "language": "spa"},
            {"audio_index": 2, "codec": "opus", "language": "fre"}
        ]

        # Intercept subprocess.run to verify the generated .meta file
        saved_meta_content = []
        def mock_subprocess_run(cmd, *args, **kwargs):
            if any(str(a).endswith(".meta") for a in cmd):
                meta_p = next(Path(a) for a in cmd if str(a).endswith(".meta"))
                saved_meta_content.append(meta_p.read_text(encoding="utf-8"))
            return MagicMock(returncode=0)

        with patch("subprocess.run", side_effect=mock_subprocess_run):
            with patch.object(muxer, "is_tsmuxer_available", return_value=True):
                success = muxer.mux_3d_bluray(
                    base_video_path=base_video,
                    dependent_mvc_path=dep_mvc,
                    output_dir_or_iso=out_iso,
                    audio_source_path=base_video,
                    audio_streams=audio_streams,
                    fps="23.976"
                )

        assert success is True
        assert len(saved_meta_content) == 1
        meta = saved_meta_content[0]

        # Verify TrueHD, DTS, and transcoded AC3 meta directives
        assert "V_MPEG4/ISO/AVC" in meta
        assert "V_MPEG4/ISO/MVC" in meta
        assert "A_TRUE-HD" in meta
        assert "lang=eng" in meta
        assert "A_DTS" in meta
        assert "lang=spa" in meta
        assert "A_AC3" in meta  # Opus transcoded to standard 640k AC-3
        assert "lang=fre" in meta


def test_subwoofa_dtshd_and_subtitle_meta():
    muxer = MuxerEngine()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        base_video = tmp_path / "base.264"
        dep_mvc = tmp_path / "dep.mvc"
        out_iso = tmp_path / "output.iso"
        base_video.write_bytes(b"\x00\x00\x00\x01\x67")
        dep_mvc.write_bytes(b"\x00\x00\x00\x01\x20")

        audio_streams = [
            {"audio_index": 0, "codec": "flac", "channels": 6, "sample_rate": 48000, "language": "eng"}
        ]
        subtitle_streams = [
            {"sub_index": 0, "codec": "hdmv_pgs_subtitle", "language": "eng"},
            {"sub_index": 1, "codec": "subrip", "language": "spa"}
        ]

        saved_meta_content = []
        def mock_subprocess_run(cmd, *args, **kwargs):
            if any(str(a).endswith(".meta") for a in cmd):
                meta_p = next(Path(a) for a in cmd if str(a).endswith(".meta"))
                saved_meta_content.append(meta_p.read_text(encoding="utf-8"))
            return MagicMock(returncode=0)

        with patch("subprocess.run", side_effect=mock_subprocess_run):
            with patch.object(muxer, "is_tsmuxer_available", return_value=True):
                with patch.object(muxer, "is_subwoofa_available", return_value=True):
                    success = muxer.mux_3d_bluray(
                        base_video_path=base_video,
                        dependent_mvc_path=dep_mvc,
                        output_dir_or_iso=out_iso,
                        audio_source_path=base_video,
                        audio_streams=audio_streams,
                        subtitle_streams=subtitle_streams,
                        fps="23.976"
                    )

        assert success is True
        assert len(saved_meta_content) == 1
        meta = saved_meta_content[0]

        # Verify Subwoofa DTS-HD MA output
        assert "A_DTS" in meta
        assert ".dtshd" in meta

        # Verify PGS subtitle with 3D plane offset and SRT subtitle
        assert "S_HDMV/PGS" in meta
        assert "3d-plane=0" in meta
        assert "S_TEXT/UTF8" in meta
        assert "font-name=" in meta


def test_lpcm_audio_passthrough_selection():
    """Verify that user-selected LPCM passthrough preserves raw Blu-ray LPCM without Subwoofa encoding."""
    from stereoforge.pipeline.muxer import MuxerEngine
    from unittest.mock import patch, MagicMock

    muxer = MuxerEngine()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        base_video = tmp_path / "base.264"
        dep_mvc = tmp_path / "dep.mvc"
        out_iso = tmp_path / "output.iso"
        base_video.write_bytes(b"\x00\x00\x00\x01\x67")
        dep_mvc.write_bytes(b"\x00\x00\x00\x01\x20")

        # Multichannel 5.1 24-bit LPCM source stream
        audio_streams = [
            {"audio_index": 0, "codec": "pcm_s24le", "channels": 6, "sample_rate": 48000, "language": "eng"}
        ]

        saved_meta_content = []
        captured_cmds = []

        def mock_subprocess_run(cmd, *args, **kwargs):
            captured_cmds.append(cmd)
            if any(str(a).endswith(".meta") for a in cmd):
                meta_p = next(Path(a) for a in cmd if str(a).endswith(".meta"))
                saved_meta_content.append(meta_p.read_text(encoding="utf-8"))
            return MagicMock(returncode=0)

        with patch("subprocess.run", side_effect=mock_subprocess_run):
            with patch.object(muxer, "is_tsmuxer_available", return_value=True):
                with patch.object(muxer, "is_subwoofa_available", return_value=True):
                    # Request pure LPCM passthrough
                    success = muxer.mux_3d_bluray(
                        base_video_path=base_video,
                        dependent_mvc_path=dep_mvc,
                        output_dir_or_iso=out_iso,
                        audio_source_path=base_video,
                        audio_streams=audio_streams,
                        subtitle_streams=[],
                        fps="23.976",
                        lossless_audio_format="lpcm"
                    )

        assert success is True
        assert len(saved_meta_content) == 1
        meta = saved_meta_content[0]

        # Must generate standard Blu-ray A_LPCM without Subwoofa DTS-HD MA encoding
        assert "A_LPCM" in meta
        assert ".wav" in meta
        assert "A_DTS" not in meta
        assert not any("subwoofa" in str(c[0]).lower() for c in captured_cmds)


def test_hdr_and_deinterlace_filter_chains():
    from stereoforge.pipeline.ingest import MediaProfile, StereoFormat, IngestionEngine

    profile_hdr = MediaProfile(
        path=Path("sample_hdr.mp4"),
        width=3840,
        height=1080,
        fps=23.976,
        fps_str="24000/1001",
        duration=10.0,
        codec="hevc",
        pix_fmt="yuv420p10le",
        is_10bit=True,
        is_hdr=True,
        is_interlaced=False,
        stereo_format=StereoFormat.FULL_SBS,
        audio_tracks=1,
        subtitle_tracks=0
    )
    l_hdr, r_hdr = IngestionEngine.get_filter_chains(profile_hdr)
    assert "tonemap=tonemap=mobius" in l_hdr
    assert "zscale=p=bt709" in l_hdr

    profile_interlaced = MediaProfile(
        path=Path("sony_td10_home_video.mts"),
        width=1920,
        height=1080,
        fps=29.97,
        fps_str="30000/1001",
        duration=10.0,
        codec="h264",
        pix_fmt="yuv420p",
        is_10bit=False,
        is_hdr=False,
        is_interlaced=True,
        stereo_format=StereoFormat.HALF_SBS,
        audio_tracks=1,
        subtitle_tracks=0
    )
    l_deint, r_deint = IngestionEngine.get_filter_chains(profile_interlaced)
    assert "bwdif=" in l_deint
    assert "crop=iw/2" in l_deint


def test_subwoofa_command_builder_71_and_51_and_20():
    """Validates Subwoofa command building according to author specifications."""
    muxer = MuxerEngine()

    captured_cmds = []
    def mock_sub_run(cmd, *args, **kwargs):
        captured_cmds.append(cmd)
        mock_res = MagicMock()
        mock_res.returncode = 0
        mock_res.stdout = "wrote stream successfully"
        mock_res.stderr = ""
        return mock_res

    with patch("subprocess.run", side_effect=mock_sub_run):
        with patch.object(muxer, "is_subwoofa_available", return_value=True):
            # 1. Test 7.1 DTS-HD MA (8 channels, 192kHz source -> capped to 96kHz, layout 7.1-side-rear)
            ok_71, err_71 = muxer.encode_lossless_audio_subwoofa(
                audio_source_path=Path("mock.mkv"),
                output_file=Path("out_71.dtshd"),
                audio_index=0,
                channels=8,
                sample_rate=192000,
                stream_type="dtshd-ma"
            )
            assert ok_71 is True
            # Find subwoofa invocation
            sub_71 = next(c for c in captured_cmds if "subwoofa" in str(c[0]).lower() and "out_71.dtshd" in c)
            assert "--layout" in sub_71
            assert "7.1-side-rear" in sub_71
            assert "--channel-order" in sub_71
            assert "mask" in sub_71
            assert "--dest" in sub_71
            assert "bluray-primary" in sub_71
            # Verify FFmpeg intermediate extraction capped at 96000
            ff_71 = next(c for c in captured_cmds if "ffmpeg" in str(c[0]).lower() and "-ar" in c)
            ar_idx = ff_71.index("-ar")
            assert ff_71[ar_idx + 1] == "96000"

            captured_cmds.clear()

            # 2. Test 5.1 DTS-HD MA (6 channels, 192kHz allowed, layout 5.1)
            ok_51, err_51 = muxer.encode_lossless_audio_subwoofa(
                audio_source_path=Path("mock.mkv"),
                output_file=Path("out_51.dtshd"),
                audio_index=1,
                channels=6,
                sample_rate=192000,
                stream_type="dtshd-ma"
            )
            assert ok_51 is True
            sub_51 = next(c for c in captured_cmds if "subwoofa" in str(c[0]).lower() and "out_51.dtshd" in c)
            assert "--layout" in sub_51
            assert "5.1" in sub_51
            assert "--channel-order" in sub_51
            assert "mask" in sub_51
            ff_51 = next(c for c in captured_cmds if "ffmpeg" in str(c[0]).lower() and "-ar" in c)
            ar_idx = ff_51.index("-ar")
            assert ff_51[ar_idx + 1] == "192000"

            captured_cmds.clear()

            # 3. Test 2.0 Stereo DTS-HD MA (2 channels, stereo split stems, layout 2.0)
            ok_20, err_20 = muxer.encode_lossless_audio_subwoofa(
                audio_source_path=Path("mock.mkv"),
                output_file=Path("out_20.dtshd"),
                audio_index=2,
                channels=2,
                sample_rate=48000,
                stream_type="dtshd-ma"
            )
            assert ok_20 is True
            sub_20 = next(c for c in captured_cmds if "subwoofa" in str(c[0]).lower() and "out_20.dtshd" in c)
            assert "--layout" in sub_20
            assert "2.0" in sub_20
            assert "--auto-import" in sub_20
            auto_imp_idx = sub_20.index("--auto-import") + 1
            assert ".L.wav" in sub_20[auto_imp_idx]

            captured_cmds.clear()

            # 4. Test TrueHD (stream_type="truehd", layout 7.1-side-rear, dest generic)
            ok_thd, err_thd = muxer.encode_lossless_audio_subwoofa(
                audio_source_path=Path("mock.mkv"),
                output_file=Path("out_71.thd"),
                audio_index=3,
                channels=8,
                sample_rate=48000,
                stream_type="truehd"
            )
            assert ok_thd is True
            sub_thd = next(c for c in captured_cmds if "subwoofa" in str(c[0]).lower() and "out_71.thd" in c)
            assert "--stream" in sub_thd
            assert "truehd" in sub_thd
            assert "--dest" in sub_thd
            assert "generic" in sub_thd


def test_subwoofa_stderr_reporting_on_failure():
    """Verifies that non-zero Subwoofa exits capture and return exact stderr diagnostics."""
    muxer = MuxerEngine()

    def mock_sub_fail(cmd, *args, **kwargs):
        mock_res = MagicMock()
        if "subwoofa" in str(cmd[0]).lower():
            mock_res.returncode = 1
            mock_res.stdout = ""
            mock_res.stderr = "error: channel count exceeds maximum allowed"
        else:
            mock_res.returncode = 0
        return mock_res

    with patch("subprocess.run", side_effect=mock_sub_fail):
        with patch.object(muxer, "is_subwoofa_available", return_value=True):
            ok, err = muxer.encode_lossless_audio_subwoofa(
                audio_source_path=Path("mock.mkv"),
                output_file=Path("out_fail.dtshd"),
                channels=8
            )
            assert ok is False
            assert "channel count exceeds maximum allowed" in err


def test_audio_input_and_output_ui_logic():
    """Verifies Audio Input single-vs-multiple display and Audio Output default selection logic."""
    import os
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from stereoforge.ui.app import StereoForgeWindow
    from stereoforge.pipeline.ingest import MediaProfile, StereoFormat

    app = QApplication.instance() or QApplication([])
    gui = StereoForgeWindow()

    # 1. Output Dropdown options verification
    out_items = [gui.audio_output_combo.itemText(i) for i in range(gui.audio_output_combo.count())]
    assert out_items == ["Passthrough", "DTS-HD MA", "Dolby TrueHD"]

    def make_prof(streams):
        return MediaProfile(
            path=Path("sample.mp4"),
            width=1920, height=1080, fps=24.0, fps_str="24", duration=100.0,
            codec="h264", pix_fmt="yuv420p", is_10bit=False, is_hdr=False,
            stereo_format=StereoFormat.HALF_SBS,
            audio_tracks=len(streams), subtitle_tracks=0,
            audio_streams=streams
        )

    # 2. Case: Single Non-LPCM audio input (e.g. AC-3 5.1)
    prof_single_ac3 = make_prof([
        {"audio_index": 0, "codec": "ac3", "channels": 6, "sample_rate": 48000, "language": "eng"}
    ])
    gui.update_audio_ui(prof_single_ac3)
    # Single audio track: NO dropdown menu (hidden), label is shown (not hidden)
    assert gui.audio_input_combo.isHidden() is True
    assert gui.audio_input_label.isHidden() is False
    assert "AC3" in gui.audio_input_label.text()
    # Output defaults to Passthrough for non-LPCM
    assert gui.audio_output_combo.currentIndex() == 0
    assert gui.audio_output_combo.currentText() == "Passthrough"

    # 3. Case: Single LPCM audio input (e.g. PCM_S24LE 5.1)
    prof_single_lpcm = make_prof([
        {"audio_index": 0, "codec": "pcm_s24le", "channels": 6, "sample_rate": 48000, "language": "eng"}
    ])
    gui.update_audio_ui(prof_single_lpcm)
    assert gui.audio_input_combo.isHidden() is True
    assert gui.audio_input_label.isHidden() is False
    # Output defaults to DTS-HD MA for LPCM
    assert gui.audio_output_combo.currentIndex() == 1
    assert gui.audio_output_combo.currentText() == "DTS-HD MA"
    assert "LPCM audio detected" in gui.audio_info_note.text()

    # 4. Case: Multiple audio tracks (e.g. MP3 stereo + AC-3 5.1)
    prof_multi = make_prof([
        {"audio_index": 0, "codec": "mp3", "channels": 2, "sample_rate": 48000, "language": "eng"},
        {"audio_index": 1, "codec": "ac3", "channels": 6, "sample_rate": 48000, "language": "eng"}
    ])
    gui.update_audio_ui(prof_multi)
    # Two or more tracks: Dropdown menu IS shown, label is hidden
    assert gui.audio_input_combo.isHidden() is False
    assert gui.audio_input_label.isHidden() is True
    assert gui.audio_input_combo.count() == 3  # All Tracks + Track 1 + Track 2
    # Non-LPCM -> Defaults to Passthrough
    assert gui.audio_output_combo.currentIndex() == 0
    assert gui.audio_output_combo.currentText() == "Passthrough"

    # 5. Case: Multiple audio tracks with LPCM present
    prof_multi_lpcm = make_prof([
        {"audio_index": 0, "codec": "pcm_s24le", "channels": 6, "sample_rate": 48000, "language": "eng"},
        {"audio_index": 1, "codec": "ac3", "channels": 2, "sample_rate": 48000, "language": "eng"}
    ])
    gui.update_audio_ui(prof_multi_lpcm)
    assert gui.audio_input_combo.isHidden() is False
    assert gui.audio_input_label.isHidden() is True
    assert gui.audio_output_combo.currentIndex() == 1
    assert gui.audio_output_combo.currentText() == "DTS-HD MA"
    assert "LPCM audio detected" in gui.audio_info_note.text()


def test_audio_track_reordering_and_deletion():
    """Verifies that Change Default Audio dialog can reorder 5.1 to primary default and delete tracks."""
    import os
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from stereoforge.ui.app import StereoForgeWindow, AudioTrackManagerDialog
    from stereoforge.pipeline.ingest import MediaProfile, StereoFormat
    from stereoforge.pipeline.muxer import MuxerEngine

    app = QApplication.instance() or QApplication([])
    gui = StereoForgeWindow()

    # Initial tracks: Track 0 is MP3 (2ch), Track 1 is AC-3 (6ch 5.1)
    tracks = [
        {"audio_index": 0, "codec": "mp3", "channels": 2, "sample_rate": 48000, "language": "eng"},
        {"audio_index": 1, "codec": "ac3", "channels": 6, "sample_rate": 48000, "language": "eng"}
    ]

    prof = MediaProfile(
        path=Path("sample.mp4"),
        width=1920, height=1080, fps=24.0, fps_str="24", duration=100.0,
        codec="h264", pix_fmt="yuv420p", is_10bit=False, is_hdr=False,
        stereo_format=StereoFormat.HALF_SBS,
        audio_tracks=2, subtitle_tracks=0,
        audio_streams=tracks
    )

    # 1. Verify button is shown when 2 tracks are present
    gui.update_audio_ui(prof)
    assert gui.change_default_audio_btn.isHidden() is False

    # 2. Test AudioTrackManagerDialog reordering
    dlg = AudioTrackManagerDialog(tracks, parent=gui)
    assert dlg.track_list.count() == 2

    # Select Track 2 (5.1 AC3) and set as Default
    dlg.track_list.setCurrentRow(1)
    dlg.set_selected_as_default()

    reordered = dlg.get_configured_tracks()
    assert len(reordered) == 2
    # First track must now be the 5.1 AC-3 track!
    assert reordered[0]["codec"] == "ac3" and reordered[0]["channels"] == 6
    assert reordered[1]["codec"] == "mp3" and reordered[1]["channels"] == 2

    # 3. Test Deleting the stereo MP3 track (so only 5.1 remains)
    dlg.track_list.setCurrentRow(1)
    dlg.delete_selected()
    filtered = dlg.get_configured_tracks()
    assert len(filtered) == 1
    assert filtered[0]["codec"] == "ac3" and filtered[0]["channels"] == 6

    # 4. Verify tsMuxeR Blu-ray meta generation respects custom stream order
    muxer = MuxerEngine()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        base_video = tmp_path / "base.264"
        dep_mvc = tmp_path / "dep.mvc"
        out_iso = tmp_path / "output.iso"
        base_video.write_bytes(b"\x00\x00\x00\x01\x67")
        dep_mvc.write_bytes(b"\x00\x00\x00\x01\x20")

        saved_meta = []
        def mock_run(cmd, *args, **kwargs):
            if any(str(a).endswith(".meta") for a in cmd):
                p = next(Path(a) for a in cmd if str(a).endswith(".meta"))
                saved_meta.append(p.read_text(encoding="utf-8"))
            return MagicMock(returncode=0)

        with patch("subprocess.run", side_effect=mock_run):
            with patch.object(muxer, "is_tsmuxer_available", return_value=True):
                success = muxer.mux_3d_bluray(
                    base_video_path=base_video,
                    dependent_mvc_path=dep_mvc,
                    output_dir_or_iso=out_iso,
                    audio_source_path=base_video,
                    audio_streams=reordered,  # 5.1 AC-3 first, 2.0 MP3 second
                    fps="23.976"
                )

        assert success is True
        assert len(saved_meta) == 1
        meta_text = saved_meta[0]

        # Verify A_AC3 comes BEFORE A_MP3 (meaning 5.1 is PID 0x1100 Default on Blu-ray)
        idx_ac3 = meta_text.find("A_AC3")
        idx_mp3 = meta_text.find("A_MP3") if "A_MP3" in meta_text else meta_text.find("temp_tsmuxer_audio_0")
        assert idx_ac3 != -1
        if idx_mp3 != -1:
            assert idx_ac3 < idx_mp3


def test_batch_queue_per_item_customization_and_selection():
    """Verifies batch queue row selection, default auto-fix setting, and per-item customizations."""
    import os
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from stereoforge.ui.app import StereoForgeWindow
    from stereoforge.pipeline.orchestrator import EncodeJob

    app = QApplication.instance() or QApplication([])
    gui = StereoForgeWindow()

    # 1. Verify batch toolbar is streamlined with Suffix control and no redundant menus
    assert gui.batch_suffix_edit.text() == "_3D"
    assert not hasattr(gui, "batch_fmt_combo")
    assert not hasattr(gui, "batch_eng_combo")
    assert not hasattr(gui, "batch_bitrate_combo")

    # 2. Add two jobs to batch queue
    job1 = EncodeJob(
        input_file=Path("clip1_sbs.mp4"),
        output_file=Path("Output/clip1_sbs_3D.mkv"),
        target_bitrate_mbps=35,
        engine_mode="native_mvc",
        auto_detect_inverted_eyes=False,
        lossless_audio_format="passthrough"
    )
    job2 = EncodeJob(
        input_file=Path("clip2_tab.mp4"),
        output_file=Path("Output/clip2_tab_3D.mkv"),
        target_bitrate_mbps=35,
        engine_mode="native_mvc",
        auto_detect_inverted_eyes=False,
        lossless_audio_format="passthrough"
    )
    gui.batch_jobs = [job1, job2]
    gui.refresh_batch_table()

    # Table should have 8 columns and 2 rows
    assert gui.batch_table.columnCount() == 8
    assert gui.batch_table.rowCount() == 2

    # 3. Initially Job 0 should be selected
    gui.batch_table.selectRow(0)
    assert gui.selected_job_box.isEnabled() is True
    assert "clip1_sbs.mp4" in gui.sel_file_lbl.text()

    # 4. Customize Job 0: Change bitrate to 20 Mbps and audio output to DTS-HD MA
    gui.sel_bitrate_combo.setCurrentIndex(0)  # 20 Mbps
    gui.sel_audio_combo.setCurrentIndex(1)    # DTS-HD MA
    assert job1.target_bitrate_mbps == 20
    assert job1.lossless_audio_format == "dtshd-ma"
    assert job1._customized is True
    assert gui.batch_table.item(0, 5).text() == "20 Mbps"
    assert "DTS-HD MA" in gui.batch_table.item(0, 4).text()

    # 5. Select Job 1: Customize to ISO output at 23 Mbps with TrueHD audio
    gui.batch_table.selectRow(1)
    assert gui.selected_job_box.isEnabled() is True
    assert "clip2_tab.mp4" in gui.sel_file_lbl.text()

    gui.sel_fmt_combo.setCurrentIndex(1)      # ISO
    gui.sel_bitrate_combo.setCurrentIndex(1)  # 23 Mbps
    gui.sel_audio_combo.setCurrentIndex(2)    # Dolby TrueHD

    assert job2.output_file.suffix.lower() == ".iso"
    assert job2.target_bitrate_mbps == 23
    assert job2.lossless_audio_format == "truehd"
    assert job2._customized is True
    assert gui.batch_table.item(1, 7).text().endswith(".iso")
    assert gui.batch_table.item(1, 5).text() == "23 Mbps"
    assert "TrueHD" in gui.batch_table.item(1, 4).text()

    # 6. Verify Job 0 and Job 1 have distinct heterogeneous configurations
    assert job1.output_file.suffix.lower() == ".mkv"
    assert job1.target_bitrate_mbps == 20
    assert job1.lossless_audio_format == "dtshd-ma"

    assert job2.output_file.suffix.lower() == ".iso"
    assert job2.target_bitrate_mbps == 23
    assert job2.lossless_audio_format == "truehd"

    # 7. Test backward compatibility of on_batch_settings_changed
    gui.on_batch_settings_changed()
    assert job1.target_bitrate_mbps == 20
    assert job2.target_bitrate_mbps == 23

    # 8. Test Interactive Bitrate Slider linked to the selected file
    gui.batch_table.selectRow(1)
    gui.sel_bitrate_slider.setValue(28)
    assert job2.target_bitrate_mbps == 28
    assert job2._customized is True
    assert gui.sel_bitrate_combo.currentIndex() == 4  # Custom
    assert "28 Mbps" in gui.sel_bitrate_val_lbl.text()
    assert gui.batch_table.item(1, 5).text() == "28 Mbps"
    assert "✏️" in gui.batch_table.item(1, 1).text()
    assert "Sidecar:" in gui.sel_note_lbl.text()

    # Selecting preset combo moves slider
    gui.sel_bitrate_combo.setCurrentIndex(1)  # 23 Mbps (BD-25)
    assert gui.sel_bitrate_slider.value() == 23
    assert job2.target_bitrate_mbps == 23

    # 9. Test Reset to Defaults
    gui.on_selected_job_reset_defaults()
    assert job2._customized is False
    assert job2.target_bitrate_mbps == 35  # Reverted to standard default (35 Mbps)
    assert gui.batch_table.item(1, 1).text() == "⏳ Pending"

    # 10. Test Custom Output Filename Editing
    gui.batch_table.selectRow(0)
    assert gui.sel_name_edit.text() == "clip1_sbs_3D.mkv"
    gui.sel_name_edit.setText("My_Custom_3D_Movie.mkv")
    gui.on_selected_job_name_edited("My_Custom_3D_Movie.mkv")
    assert job1.output_file.name == "My_Custom_3D_Movie.mkv"
    assert job1._customized is True
    assert gui.batch_table.item(0, 7).text() == "My_Custom_3D_Movie.mkv"
    assert gui.batch_table.item(0, 1).text() == "⏳ Pending ✏️"



