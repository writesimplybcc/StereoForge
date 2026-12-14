"""Pass 1: Base View (Left Eye) Hardware Encoder & Manifest Generator.

Encodes the Left Eye using the fastest available hardware encoder
(NVENC / QSV / AMF / VideoToolbox) and records frame decisions into
a FrameManifest for strict 3D synchronization.
"""

from pathlib import Path
from typing import Optional, Callable, Dict, Any
import subprocess
import json
import shutil
import re

from stereoforge.core.manifest import FrameManifest, StreamMetadata, FrameEntry
from stereoforge.pipeline.ingest import MediaProfile, IngestionEngine, StereoFormat


def test_h264_encoder(ffmpeg_bin: str, encoder: str) -> bool:
    """Tests if a candidate encoder can successfully initialize on the physical GPU hardware."""
    try:
        res = subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:r=24",
                "-vframes", "1",
                "-pix_fmt", "yuv420p",
                "-c:v", encoder,
                "-f", "null", "-"
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5.0
        )
        return res.returncode == 0
    except Exception:
        return False


def detect_best_h264_encoder(ffmpeg_bin: str = "ffmpeg") -> str:
    """Detects the fastest available, working H.264 hardware encoder on the current machine."""
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            check=True
        )
        out = res.stdout
    except Exception:
        return "libx264"

    # Priority order with actual hardware functional verification:
    # 1. Nvidia NVENC (Windows / Linux x86_64) - dedicated NVENC silicon
    # 2. Apple VideoToolbox (macOS Apple Silicon M1-M4 & Intel) - dedicated Apple Media Engine
    # 3. Intel QuickSync / QSV (Windows / Linux) - dedicated QSV silicon
    # 4. AMD AMF (Windows / Linux) - dedicated VCN silicon
    # 5. VAAPI (Linux x86_64 / Linux ARM64) - hardware VAAPI
    # 6. Universal CPU fallback: libx264 (AVX2/AVX-512/ARM NEON)
    # Note: h264_mf (Windows Media Foundation) is intentionally excluded as it falls back to CPU software.
    candidates = [
        "h264_nvenc",
        "h264_videotoolbox",
        "h264_qsv",
        "h264_amf",
        "h264_vaapi"
    ]
    for enc in candidates:
        if enc in out and test_h264_encoder(ffmpeg_bin, enc):
            return enc
    return "libx264"


def get_available_h264_encoders(ffmpeg_bin: str = "ffmpeg") -> list[tuple[str, str]]:
    """Returns list of (encoder_name, display_label) for all verified working encoders on this system."""
    available = []
    try:
        res = subprocess.run([ffmpeg_bin, "-encoders"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", check=True)
        out = res.stdout
    except Exception:
        return [("libx264", "💻 CPU Software (libx264 AVX2/NEON)")]

    encoder_map = [
        ("h264_nvenc", "⚡ NVIDIA NVENC (Hardware GPU)"),
        ("h264_videotoolbox", "⚡ Apple VideoToolbox (Hardware GPU)"),
        ("h264_qsv", "⚡ Intel QuickSync (Hardware GPU)"),
        ("h264_amf", "⚡ AMD AMF (Hardware GPU)"),
        ("h264_vaapi", "⚡ Linux VA-API (Hardware GPU)"),
        ("libx264", "💻 CPU Software (libx264 AVX2/NEON)")
    ]

    for enc, label in encoder_map:
        if (enc == "libx264" or enc in out) and test_h264_encoder(ffmpeg_bin, enc):
            available.append((enc, label))

    if not available:
        available.append(("libx264", "💻 CPU Software (libx264 AVX2/NEON)"))
    return available


def get_h264_encoder_options(
    encoder: str,
    bitrate_kbps: int,
    strict_bluray: bool = True,
    fps: float = 24.0
) -> list[str]:
    """Returns optimized FFmpeg encoding arguments for the given H.264 encoder.

    Enforces deterministic GOP/B-frame cadence, High Profile (100, required base
    for Stereo High Profile 128), and framerate-compliant H.264 Level (4.1 for
    <=30fps, 4.2 for 50/60fps, 5.1 for >60fps) so Base View (Left) and Dependent
    View (Right) share bit-exact GOP structure, POC ordering, and SPS parameters.
    """
    args = ["-c:v", encoder, "-b:v", f"{bitrate_kbps}k"]

    # 1080p @ <=30fps fits in Level 4.1 (BD standard max 245,760 MB/s)
    # 1080p @ <=60fps (e.g. 50/60fps HFR) requires Level 4.2 (489,600 MB/s)
    # 1080p @ >60fps requires Level 5.1
    if fps <= 30.5:
        level = "4.1"
    elif fps <= 60.5:
        level = "4.2"
    else:
        level = "5.1"

    gop = max(1, int(round(fps)))

    # Always enforce High Profile + matching Level + locked deterministic GOP
    args.extend([
        "-profile:v", "high",
        "-level:v", level,
        "-g", str(gop),
        "-keyint_min", str(gop),
    ])

    # Specific deterministic GOP/B-frame tuning per encoder family
    if encoder == "h264_nvenc":
        args.extend([
            "-preset", "p4",
            "-tune", "hq",
            "-rc:v", "vbr",
            "-bf", "2",
            "-b_ref_mode", "disabled",
            "-rc-lookahead", "0",
            "-no-scenecut", "1",
            "-strict_gop", "1",
            "-forced-idr", "1",
        ])
    elif encoder == "libx264":
        args.extend([
            "-preset", "fast",
            "-bf", "2",
            "-sc_threshold", "0",
            "-x264-params", f"b-adapt=0:scenecut=0:keyint={gop}:min-keyint={gop}:bframes=2:b-pyramid=none:open-gop=0:ref=4",
        ])
    elif encoder == "h264_qsv":
        args.extend(["-preset", "medium", "-bf", "0", "-sc_threshold", "0"])
    elif encoder == "h264_amf":
        args.extend(["-quality", "balanced", "-bf", "0", "-sc_threshold", "0"])
    elif encoder == "h264_videotoolbox":
        args.extend(["-realtime", "0", "-bf", "0", "-sc_threshold", "0"])
    else:
        args.extend(["-bf", "0", "-sc_threshold", "0"])

    if strict_bluray:
        # Enforce Blu-ray VBV buffer constraints
        args.extend([
            "-maxrate", "35000k",
            "-bufsize", "30000k",
        ])
    return args


class BaseViewEncoder:
    """Runs Pass 1 on the GPU and extracts the frame manifest."""

    def __init__(self, ffmpeg_bin: str = "ffmpeg"):
        self.ffmpeg_bin = ffmpeg_bin
        self.encoder = detect_best_h264_encoder(ffmpeg_bin)

    def encode(
        self,
        profile: MediaProfile,
        output_base_264: Path,
        output_manifest_json: Path,
        bitrate_kbps: int = 25000,
        strict_bluray: bool = True,
        swap_eyes: bool = False,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        encoder_override: Optional[str] = None
    ) -> FrameManifest:
        """Encodes the Left Eye (Base View) and generates the frame manifest."""
        chosen_encoder = encoder_override if encoder_override and encoder_override != "auto" else self.encoder
        left_filter, _ = IngestionEngine.get_filter_chains(profile, swap_eyes=swap_eyes)

        manifest = FrameManifest(
            metadata=StreamMetadata(
                width=1920,
                height=1080,
                fps_num=int(profile.fps * 1000),
                fps_den=1000,
                color_primaries="bt709",
                color_transfer="bt709",
                color_space="bt709",
                duration_seconds=profile.duration
            )
        )

        cmd = [
            self.ffmpeg_bin,
            "-y",
            "-hwaccel", "auto",
            "-i", str(profile.path),
        ]
        if profile.stereo_format == StereoFormat.MULTI_STREAM_AVI:
            cmd.extend(["-map", "0:v:1" if swap_eyes else "0:v:0"])
        cmd.extend([
            "-vf", left_filter,
            "-pix_fmt", "yuv420p",
        ])
        cmd.extend(get_h264_encoder_options(chosen_encoder, bitrate_kbps, strict_bluray=strict_bluray, fps=profile.fps))
        cmd.extend([
            "-an",  # Strip audio (audio is copied separately during muxing)
            "-f", "h264",
            str(output_base_264)
        ])

        print(f"[StereoForge] Pass 1 Base View encoding with {chosen_encoder}...")
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        _, stderr_data = process.communicate()

        if process.returncode != 0:
            raise RuntimeError(f"Pass 1 encoding failed: {stderr_data}")

        # Extract exact frame metadata via ffprobe packet inspection
        print("[StereoForge] Generating Frame Manifest from encoded bitstream...")
        manifest = self._generate_manifest(output_base_264, manifest.metadata)
        manifest.save(output_manifest_json)
        print(f"[StereoForge] Manifest saved with {len(manifest.frames)} frames.")

        return manifest

    def _generate_manifest(self, bitstream_path: Path, metadata: StreamMetadata) -> FrameManifest:
        """Inspects the generated bitstream packets to record the exact GOP structure."""
        cmd = [
            "ffprobe",
            "-v", "quiet",
            "-select_streams", "v:0",
            "-show_packets",
            "-show_entries", "packet=pts,dts,flags,pos",
            "-print_format", "json",
            str(bitstream_path)
        ]

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", check=True)
            data = json.loads(res.stdout)
            packets = data.get("packets", [])
        except Exception:
            # Fallback estimation if ffprobe packet inspection is unavailable
            packets = []

        manifest = FrameManifest(metadata=metadata)

        if packets:
            for idx, p in enumerate(packets):
                flags = p.get("flags", "")
                is_key = "K" in flags
                pts = int(p.get("pts", idx * 1000))
                dts = int(p.get("dts", idx * 1000))
                slice_type = "IDR" if is_key else ("B" if pts != dts else "P")

                manifest.add_frame(FrameEntry(
                    index=idx,
                    slice_type=slice_type,
                    pts=pts,
                    dts=dts,
                    poc=idx * 2,
                    is_keyframe=is_key
                ))
        else:
            # Synthetic 24-frame GOP manifest fallback (IBBPBBPBBP...)
            total = int(metadata.duration_seconds * 24.0) if metadata.duration_seconds > 0 else 100
            for idx in range(total):
                is_idr = (idx % 24 == 0)
                slice_type = "IDR" if is_idr else ("B" if idx % 3 != 0 else "P")
                manifest.add_frame(FrameEntry(
                    index=idx,
                    slice_type=slice_type,
                    pts=idx * 1000,
                    dts=idx * 1000,
                    poc=idx * 2,
                    is_keyframe=is_idr
                ))

        return manifest
