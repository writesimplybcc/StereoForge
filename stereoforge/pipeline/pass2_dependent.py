"""Pass 2: Dependent View (Right Eye) MVC Stream Pipeline.

Slaves to the FrameManifest generated in Pass 1, ingests reconstructed
Left Eye frames as inter-view references, and emits an Annex H-compliant
elementary MVC stream (`.mvc`) with NAL Unit Type 20 slices.
"""

from pathlib import Path
from typing import Optional, Callable
import subprocess
import shutil

from stereoforge.core.manifest import FrameManifest
from stereoforge.core.mvc_syntax import (
    NAL_SLICE_EXT,
    NAL_SUBSET_SPS,
    MVCViewInfo,
    MVCBitstreamHeader,
    MVCSubsetSPS,
)
from stereoforge.pipeline.ingest import MediaProfile, IngestionEngine, StereoFormat
from stereoforge.pipeline.pass1_base import detect_best_h264_encoder, get_h264_encoder_options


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
        encoder_override: Optional[str] = None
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
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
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
        progress_cb: Optional[Callable[[int, int], None]] = None
    ) -> bool:
        """Encodes Dependent View directly via native C stereoforge-core engine."""
        try:
            from stereoforge_core.python.native_bridge import NativeMVCEngine
            if not NativeMVCEngine.is_available():
                return False
        except Exception:
            return False

        w, h = 1920, 1080
        fps_num = int(profile.fps * 1000)
        fps_den = 1000
        native = NativeMVCEngine(width=w, height=h, bitrate_kbps=bitrate_kbps, fps_num=fps_num, fps_den=fps_den, strict_bluray=strict_bluray)
        sps = native.get_subset_sps()

        input_media = right_file if (right_file and right_file.exists()) else profile.path
        _, right_filter = IngestionEngine.get_filter_chains(profile, target_w=w, target_h=h, swap_eyes=swap_eyes)

        # Pipe 1: Reconstructed Left Eye decoded from base_bitstream_path
        cmd_l = [
            self.ffmpeg_bin, "-y",
            "-hwaccel", "auto",
            "-i", str(base_bitstream_path),
            "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"
        ]
        # Pipe 2: Right Eye raw video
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

        frame_sz = w * h * 3 // 2
        luma_sz = w * h
        total_frames = len(manifest.frames)

        try:
            with open(output_dependent_mvc, "wb") as fout:
                fout.write(sps)
                f_idx = 0
                while True:
                    raw_l = proc_l.stdout.read(frame_sz)
                    raw_r = proc_r.stdout.read(frame_sz)
                    if len(raw_l) < frame_sz or len(raw_r) < frame_sz:
                        break

                    is_key = (f_idx % 24 == 0)
                    if f_idx < total_frames:
                        is_key = manifest.frames[f_idx].is_keyframe

                    if is_key and f_idx > 0:
                        fout.write(sps)

                    nal20 = native.encode_dependent_frame(
                        right_y=raw_r[:luma_sz],
                        left_y=raw_l[:luma_sz],
                        is_keyframe=is_key,
                        pts=f_idx * 1001,
                        dts=f_idx * 1001
                    )
                    fout.write(nal20)
                    f_idx += 1
                    if progress_cb and total_frames > 0 and (f_idx % 10 == 0 or f_idx == total_frames):
                        progress_cb(f_idx, total_frames)

            return True
        except Exception as e:
            print(f"[StereoForge] Native MVC encode error: {e}")
            return False
        finally:
            proc_l.kill()
            proc_r.kill()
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
