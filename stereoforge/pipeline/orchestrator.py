"""End-to-End Pipeline Orchestrator for StereoForge.

Executes the full pipeline:
1. Probe & normalize input media (SBS, TAB, 3D-AVI, Dual files).
2. Pass 1: Encode Base View (Left Eye) on GPU + generate Frame Manifest.
3. Pass 2: Encode Dependent View (Right Eye MVC) on CPU slaved to Manifest.
4. Tier 4: Multiplex with audio & subtitles into 3D MKV or 3D Blu-ray ISO.
5. Clean up temporary elementary streams.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Callable, List, Dict, Any
import tempfile
import time

from stereoforge.pipeline.ingest import IngestionEngine, MediaProfile, StereoFormat
from stereoforge.pipeline.pass1_base import BaseViewEncoder
from stereoforge.pipeline.pass2_dependent import DependentViewEncoder
from stereoforge.pipeline.muxer import MuxerEngine, get_mkvmerge_audio_track_ids


@dataclass
class EncodeJob:
    input_file: Path
    output_file: Path
    right_file: Optional[Path] = None
    target_bitrate_mbps: int = 35
    split_ratio_base: float = 0.70  # 70% Base, 30% Dependent
    strict_bluray: bool = True
    swap_eyes: bool = False
    title: Optional[str] = None
    layout_override: Optional[StereoFormat] = None
    auto_detect_inverted_eyes: bool = False
    engine_mode: str = "native_mvc"  # "native_mvc" (default) or "gpu_turbo"
    chapter_interval_minutes: Optional[int] = 5
    lossless_audio_format: str = "dtshd-ma"  # "passthrough", "dtshd-ma", or "truehd"
    selected_audio_track: Optional[int] = None  # None = all tracks, int = specific track index
    custom_audio_streams: Optional[List[Dict[str, Any]]] = None  # Reordered / filtered audio tracks
    hardware_encoder: Optional[str] = None  # "h264_nvenc", "h264_qsv", "h264_amf", "h264_videotoolbox", "libx264"


@dataclass
class JobResult:
    job: EncodeJob
    success: bool
    error: Optional[str] = None
    elapsed_seconds: float = 0.0
    output_size_bytes: int = 0


@dataclass
class BatchProgress:
    current_job_index: int  # 0-based index of current job
    total_jobs: int
    current_job: EncodeJob
    completed_jobs: int
    failed_jobs: int
    overall_progress: float  # 0.0 to 1.0 across the entire batch
    job_results: List[JobResult]


class StereoForgePipeline:
    """The master pipeline runner for StereoForge."""

    def __init__(self, ffmpeg_bin: str = "ffmpeg"):
        self.ingest = IngestionEngine(ffmpeg_bin)
        self.base_encoder = BaseViewEncoder(ffmpeg_bin)
        self.dep_encoder = DependentViewEncoder(ffmpeg_bin)
        self.muxer = MuxerEngine()

    def run(
        self,
        job: EncodeJob,
        progress_cb: Optional[Callable[[str, float], None]] = None
    ) -> bool:
        """Executes the complete encode job from start to finish."""
        start_time = time.time()

        def report(msg: str, pct: float):
            print(f"[StereoForge] {pct*100:5.1f}% - {msg}")
            if progress_cb:
                progress_cb(msg, pct)

        report("Probing input media...", 0.05)
        profile = self.ingest.probe(job.input_file)
        if job.layout_override and job.layout_override != StereoFormat.UNKNOWN:
            profile.stereo_format = job.layout_override
            report(f"Using 3D layout override: {job.layout_override.value}", 0.06)

        if job.auto_detect_inverted_eyes:
            report("Analyzing stereoscopic orientation across video...", 0.065)
            dur = profile.duration if profile.duration > 0 else 60.0
            test_points = [dur * 0.15, dur * 0.25, dur * 0.35, dur * 0.50, dur * 0.65, dur * 0.75, dur * 0.85]
            inverted_votes = 0
            valid_samples = 0
            for tp in test_points:
                l_img, r_img = self.ingest.extract_stereo_pair(
                    profile=profile,
                    timestamp_sec=tp,
                    target_w=640,
                    target_h=360,
                    swap_eyes=job.swap_eyes,
                    right_file=job.right_file
                )
                if l_img is not None and r_img is not None:
                    from stereoforge.core.disparity import detect_inverted_eyes
                    res = detect_inverted_eyes(l_img, r_img)
                    if res.get("confidence", 0.0) >= 0.60:
                        valid_samples += 1
                        if res.get("is_inverted", False):
                            inverted_votes += 1

            if valid_samples >= 3 and inverted_votes >= int(valid_samples * 0.75):
                report(f"⚠️ Pseudoscopic (inverted eyes) detected ({inverted_votes}/{valid_samples} samples)! Auto-correcting Left/Right channels.", 0.07)
                job.swap_eyes = not job.swap_eyes
            else:
                report(f"Stereoscopic eye orientation verified: Standard Left/Right ({valid_samples} valid frames analyzed).", 0.07)

        # Allocate bitrates
        total_kbps = job.target_bitrate_mbps * 1000
        base_kbps = int(total_kbps * job.split_ratio_base)
        dep_kbps = total_kbps - base_kbps

        # Work in a clean temp directory
        temp_dir = Path(tempfile.mkdtemp(prefix="stereoforge_work_"))
        base_264 = temp_dir / "base_left.264"
        manifest_json = temp_dir / "frame_manifest.json"
        dep_264 = temp_dir / "dependent_right.264"
        is_iso = job.output_file.suffix.lower() in (".iso", ".m2ts") or job.output_file.is_dir() or not job.output_file.suffix
        dep_mvc = (temp_dir / "dependent_right.mvc") if (is_iso or job.engine_mode == "native_mvc") else None

        if is_iso and not (23.97 <= profile.fps <= 24.01):
            report(
                f"ℹ️ Reminder: Source is {profile.fps:.2f} fps. Physical 3D Blu-ray video discs for standalone consumer players strictly require 1080p @ 23.976 fps. For VLC4MVC, Android players, or network streaming, {profile.fps:.2f} fps will play normally.",
                0.07
            )

        # Write job configuration sidecar metadata
        try:
            if not job.output_file.parent.exists():
                job.output_file.parent.mkdir(parents=True, exist_ok=True)
            sidecar_path = job.output_file.with_name(f"{job.output_file.stem}_stereoforge.json")
            sidecar_data = {
                "input_file": str(job.input_file),
                "right_file": str(job.right_file) if job.right_file else None,
                "output_file": str(job.output_file),
                "target_bitrate_mbps": job.target_bitrate_mbps,
                "engine_mode": job.engine_mode,
                "lossless_audio_format": job.lossless_audio_format,
                "strict_bluray": job.strict_bluray,
                "auto_detect_inverted_eyes": job.auto_detect_inverted_eyes,
                "custom_audio_streams": job.custom_audio_streams,
                "customized": getattr(job, "_customized", False),
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S")
            }
            with open(sidecar_path, "w", encoding="utf-8") as sc_f:
                json.dump(sidecar_data, sc_f, indent=2)
            report(f"📄 Recorded job configuration sidecar: {sidecar_path.name}", 0.08)
        except Exception:
            pass

        try:
            # Stage 1: Pass 1 Base View (GPU)
            active_enc = job.hardware_encoder if (job.hardware_encoder and job.hardware_encoder != "auto") else self.base_encoder.encoder
            report(f"Pass 1: Encoding Left Eye ({base_kbps} kbps on {active_enc})...", 0.10)
            manifest = self.base_encoder.encode(
                profile=profile,
                output_base_264=base_264,
                output_manifest_json=manifest_json,
                bitrate_kbps=base_kbps,
                strict_bluray=job.strict_bluray,
                swap_eyes=job.swap_eyes,
                encoder_override=active_enc
            )

            # Stage 2: Pass 2 Dependent View
            enc_desc = "native stereoforge-core (True MVC)" if job.engine_mode == "native_mvc" else self.dep_encoder.encoder
            report(f"Pass 2: Encoding Right Eye ({dep_kbps} kbps on {enc_desc})...", 0.50)
            success = self.dep_encoder.encode(
                profile=profile,
                base_bitstream_path=base_264,
                manifest=manifest,
                output_dependent_264=dep_264,
                output_dependent_mvc=dep_mvc,
                bitrate_kbps=dep_kbps,
                strict_bluray=job.strict_bluray,
                swap_eyes=job.swap_eyes,
                right_file=job.right_file,
                use_native_mvc=(job.engine_mode == "native_mvc")
            )

            if not success:
                report("Error: Pass 2 encoding failed.", 0.75)
                return False

            # Stage 3: Multiplexing
            if is_iso:
                report("Muxing: Generating 3D Blu-ray structure / ISO with tsMuxeR...", 0.85)
                mux_success = self.muxer.mux_3d_bluray(
                    base_video_path=base_264,
                    dependent_mvc_path=dep_mvc,
                    output_dir_or_iso=job.output_file,
                    audio_source_path=job.input_file,
                    audio_streams=job.custom_audio_streams or profile.audio_streams,
                    subtitle_streams=profile.subtitle_streams,
                    fps=str(round(profile.fps, 3)),
                    chapter_interval_minutes=job.chapter_interval_minutes if job.chapter_interval_minutes is not None else 5,
                    lossless_audio_format=job.lossless_audio_format,
                    selected_audio_track=job.selected_audio_track
                )
            else:
                report("Muxing: Packaging 3D stereoscopic Matroska (.mkv) with mkvmerge...", 0.85)
                if job.engine_mode == "native_mvc" and dep_mvc and dep_mvc.exists():
                    from stereoforge.pipeline.muxer import interleave_mvc_streams, find_mkvmerge
                    from stereoforge.pipeline.chapters import extract_chapters, create_ogm_chapters_file
                    interleaved_264 = temp_dir / "interleaved_mvc.264"
                    interleave_mvc_streams(base_264, dep_mvc, interleaved_264)
                    mkvmerge_bin = find_mkvmerge()
                    cmd_mkv = [mkvmerge_bin, "-o", str(job.output_file)]
                    if job.title:
                        cmd_mkv.extend(["--title", job.title])
                    fps_str = str(round(profile.fps, 3))
                    cmd_mkv.extend([
                        "--default-duration", f"0:{fps_str}fps",
                        "--track-name", "0:3D MVC Video (Left 2D Base + Right MVC)",
                        "--display-dimensions", "0:1920x1080",
                        str(interleaved_264)
                    ])
                    if job.input_file and job.input_file.exists():
                        streams = job.custom_audio_streams if job.custom_audio_streams is not None else profile.audio_streams
                        actual_a_ids = get_mkvmerge_audio_track_ids(mkvmerge_bin, job.input_file)
                        if job.selected_audio_track is not None:
                            sel_idx = job.selected_audio_track
                            mkv_tid = str(actual_a_ids[sel_idx]) if (actual_a_ids and sel_idx < len(actual_a_ids)) else str(sel_idx + 1)
                            cmd_mkv.extend(["--audio-tracks", mkv_tid, "-D", str(job.input_file)])
                        elif streams:
                            track_ids = []
                            for idx, s in enumerate(streams):
                                a_idx = s.get("audio_index", idx)
                                if actual_a_ids and a_idx < len(actual_a_ids):
                                    track_ids.append(str(actual_a_ids[a_idx]))
                                else:
                                    track_ids.append(str(a_idx + 1))
                            cmd_mkv.extend(["--audio-tracks", ",".join(track_ids)])
                            cmd_mkv.extend(["--default-track-flag", f"{track_ids[0]}:yes"])
                            for other_tid in track_ids[1:]:
                                cmd_mkv.extend(["--default-track-flag", f"{other_tid}:no"])
                            order_spec = ["0:0"] + [f"1:{tid}" for tid in track_ids]
                            cmd_mkv.extend(["--track-order", ",".join(order_spec)])
                            cmd_mkv.extend(["-D", str(job.input_file)])
                        else:
                            cmd_mkv.extend(["-D", str(job.input_file)])

                    # Add chapters to mkvmerge command
                    chapters = extract_chapters(job.input_file) if job.input_file else []
                    temp_chap = temp_dir / "temp_chapters.txt"
                    if chapters:
                        create_ogm_chapters_file(chapters, temp_chap)
                        cmd_mkv.extend(["--chapters", str(temp_chap)])
                    elif job.chapter_interval_minutes and job.chapter_interval_minutes > 0:
                        cmd_mkv.extend(["--generate-chapters", f"interval:{job.chapter_interval_minutes}m"])

                    try:
                        import subprocess
                        res = subprocess.run(cmd_mkv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                        if res.returncode not in (0, 1):
                            raise RuntimeError(f"mkvmerge exited with status {res.returncode}: {res.stderr}")
                        mux_success = True
                    except Exception as e:
                        print(f"[StereoForge] Interleaved MKV muxing failed ({e}), falling back to standard dual-track...")
                        mux_success = self.muxer.mux_3d_mkv(
                            base_video_path=base_264,
                            dependent_video_path=dep_264 if dep_264.exists() else dep_mvc,
                            output_mkv_path=job.output_file,
                            audio_source_path=job.input_file,
                            title=job.title,
                            fps=str(round(profile.fps, 3)),
                            chapter_interval_minutes=job.chapter_interval_minutes,
                            selected_audio_track=job.selected_audio_track,
                            custom_audio_streams=job.custom_audio_streams
                        )
                else:
                    mux_success = self.muxer.mux_3d_mkv(
                        base_video_path=base_264,
                        dependent_video_path=dep_264,
                        output_mkv_path=job.output_file,
                        audio_source_path=job.input_file,
                        title=job.title,
                        fps=str(round(profile.fps, 3)),
                        chapter_interval_minutes=job.chapter_interval_minutes,
                        selected_audio_track=job.selected_audio_track,
                        custom_audio_streams=job.custom_audio_streams
                    )

            elapsed = time.time() - start_time
            if mux_success:
                base_sz = base_264.stat().st_size if base_264.exists() else 0
                dep_sz = 0
                if dep_mvc and dep_mvc.exists():
                    dep_sz = dep_mvc.stat().st_size
                elif dep_264 and dep_264.exists():
                    dep_sz = dep_264.stat().st_size
                out_sz = job.output_file.stat().st_size if job.output_file.exists() else 0

                dur = profile.duration if profile.duration > 0 else 1.0
                base_mb = base_sz / (1024 * 1024)
                dep_mb = dep_sz / (1024 * 1024)
                out_mb = out_sz / (1024 * 1024)
                base_mbps = (base_sz * 8) / (dur * 1000 * 1000)
                dep_mbps = (dep_sz * 8) / (dur * 1000 * 1000)
                dep_ratio = (dep_sz / base_sz * 100.0) if base_sz > 0 else 0.0

                report("------------------- 📊 STEREOFORGE DATA BREAKDOWN -------------------", 0.98)
                report(f"  👁️  Left Eye  (Base 2D View):     {base_mb:6.2f} MB  ({base_mbps:5.2f} Mbps)", 0.985)
                report(f"  👁️  Right Eye (Dependent MVC):    {dep_mb:6.2f} MB  ({dep_mbps:5.2f} Mbps | {dep_ratio:.1f}% of base)", 0.99)
                if dep_ratio < 70.0:
                    savings = (1.0 - dep_sz / base_sz) * 100.0
                    report(f"  ✨ True MVC Inter-View Savings:   {savings:.1f}% space saved on Dependent View!", 0.995)
                report(f"  📦 Finished Output ({job.output_file.suffix}):   {out_mb:6.2f} MB", 0.998)
                report("---------------------------------------------------------------------", 0.999)
                report(f"Finished successfully in {elapsed:.1f} seconds! Output: {job.output_file}", 1.0)
                return True
            else:
                report("Multiplexing stage failed.", 0.95)
                return False

        except Exception as e:
            report(f"Encode failed: {e}", 0.0)
            return False
        finally:
            # Cleanup temp files
            if temp_dir.exists():
                import shutil
                shutil.rmtree(temp_dir, ignore_errors=True)

    def run_batch(
        self,
        jobs: List[EncodeJob],
        batch_progress_cb: Optional[Callable[[BatchProgress], None]] = None,
        job_progress_cb: Optional[Callable[[str, float], None]] = None,
        stop_on_error: bool = False
    ) -> List[JobResult]:
        """Executes a list of EncodeJobs sequentially as an unattended batch queue."""
        results: List[JobResult] = []
        total = len(jobs)
        if total == 0:
            return results

        completed = 0
        failed = 0

        for idx, job in enumerate(jobs):
            base_overall = idx / total
            job_weight = 1.0 / total

            def wrapped_job_progress(msg: str, job_pct: float):
                overall = base_overall + (job_pct * job_weight)
                if job_progress_cb:
                    job_progress_cb(f"[{idx+1}/{total}] {msg}", overall)
                if batch_progress_cb:
                    batch_progress_cb(BatchProgress(
                        current_job_index=idx,
                        total_jobs=total,
                        current_job=job,
                        completed_jobs=completed,
                        failed_jobs=failed,
                        overall_progress=overall,
                        job_results=results
                    ))

            job_start = time.time()
            try:
                success = self.run(job, progress_cb=wrapped_job_progress)
                elapsed = time.time() - job_start
                out_sz = job.output_file.stat().st_size if job.output_file.exists() else 0
                if success:
                    completed += 1
                    results.append(JobResult(
                        job=job,
                        success=True,
                        elapsed_seconds=elapsed,
                        output_size_bytes=out_sz
                    ))
                else:
                    failed += 1
                    results.append(JobResult(
                        job=job,
                        success=False,
                        error="Pipeline execution returned failure",
                        elapsed_seconds=elapsed,
                        output_size_bytes=out_sz
                    ))
                    if stop_on_error:
                        break
            except Exception as e:
                elapsed = time.time() - job_start
                failed += 1
                results.append(JobResult(
                    job=job,
                    success=False,
                    error=str(e),
                    elapsed_seconds=elapsed,
                    output_size_bytes=0
                ))
                if stop_on_error:
                    break

        if batch_progress_cb:
            batch_progress_cb(BatchProgress(
                current_job_index=total - 1,
                total_jobs=total,
                current_job=jobs[-1],
                completed_jobs=completed,
                failed_jobs=failed,
                overall_progress=1.0,
                job_results=results
            ))

        return results
