"""Python ctypes binding for stereoforge-core native C/C++ engine (x264-mvc)."""

import ctypes
import os
import sys
from pathlib import Path
from typing import Optional, Tuple, List
from dataclasses import dataclass

# Slice type hints matching stereoforge_mvc.h
SLICE_AUTO = 0
SLICE_IDR = 1
SLICE_P = 2
SLICE_B = 3

# Locate compiled shared library
_lib_names = [
    "stereoforge_mvc.dll",
    "libstereoforge_mvc.so",
    "libstereoforge_mvc.dylib",
]

_search_dirs = [
    Path(__file__).resolve().parent.parent / "bin",
    Path(__file__).resolve().parent.parent / "build" / "Release",
    Path(__file__).resolve().parent.parent / "build",
    Path(__file__).resolve().parent.parent / "build" / "Debug",
    Path(__file__).resolve().parents[2] / "build",
]

_native_lib = None
for d in _search_dirs:
    for name in _lib_names:
        candidate = d / name
        if candidate.exists():
            try:
                _native_lib = ctypes.CDLL(str(candidate))
                break
            except Exception:
                pass
    if _native_lib:
        break


def _attempt_auto_build() -> Optional[ctypes.CDLL]:
    """Attempts zero-configuration JIT compilation of stereoforge-core on Linux and macOS."""
    import shutil
    import subprocess
    import platform

    core_root = Path(__file__).resolve().parent.parent
    src_dir = core_root / "src"
    inc_dir = core_root / "include"
    bin_dir = core_root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    c_sources = [
        str(src_dir / "stereoforge_mvc.c"),
        str(src_dir / "annex_h_writer.c"),
        str(src_dir / "inter_view_encoder.c"),
    ]
    if not all(os.path.exists(s) for s in c_sources):
        return None

    system = platform.system().lower()
    compiler = shutil.which("clang") or shutil.which("gcc") or shutil.which("cc")
    if not compiler:
        return None

    if system == "darwin":
        out_lib = bin_dir / "libstereoforge_mvc.dylib"
        cmd = [
            compiler, "-shared", "-fPIC", "-O3",
            f"-I{inc_dir}",
            *c_sources,
            "-o", str(out_lib)
        ]
    elif system == "linux":
        out_lib = bin_dir / "libstereoforge_mvc.so"
        cmd = [
            compiler, "-shared", "-fPIC", "-O3",
            f"-I{inc_dir}",
            *c_sources,
            "-o", str(out_lib)
        ]
        if platform.machine().lower() in ("x86_64", "amd64"):
            cmd.insert(4, "-mavx2")
    elif system == "windows" and (compiler.endswith("gcc.exe") or compiler.endswith("clang.exe")):
        out_lib = bin_dir / "stereoforge_mvc.dll"
        cmd = [
            compiler, "-shared", "-O3",
            f"-I{inc_dir}",
            *c_sources,
            "-o", str(out_lib)
        ]
    else:
        return None

    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=15)
        if res.returncode == 0 and out_lib.exists():
            return ctypes.CDLL(str(out_lib))
    except Exception:
        pass
    return None


if not _native_lib:
    _native_lib = _attempt_auto_build()


class _ConfigStruct(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("fps_num", ctypes.c_int),
        ("fps_den", ctypes.c_int),
        ("bitrate_kbps", ctypes.c_int),
        ("gop_size", ctypes.c_int),
        ("strict_bluray", ctypes.c_int),
        ("view_id_base", ctypes.c_int),
        ("view_id_dep", ctypes.c_int),
        ("level_idc", ctypes.c_int),
        ("log2_max_frame_num", ctypes.c_int),
        ("log2_max_poc_lsb", ctypes.c_int),
        ("poc_type_mode", ctypes.c_int),
        ("bframes", ctypes.c_int),
        ("pps_id", ctypes.c_int),
        ("ref_frames", ctypes.c_int),
        ("crf", ctypes.c_float),
        ("preset_idx", ctypes.c_int),
        ("threads", ctypes.c_int),
    ]


class _FrameStruct(ctypes.Structure):
    _fields_ = [
        ("y_plane", ctypes.c_void_p),
        ("u_plane", ctypes.c_void_p),
        ("v_plane", ctypes.c_void_p),
        ("stride_y", ctypes.c_int),
        ("stride_uv", ctypes.c_int),
        ("pts", ctypes.c_int64),
        ("dts", ctypes.c_int64),
        ("is_keyframe", ctypes.c_int),
        ("slice_type_hint", ctypes.c_int),
        ("b_poc_override", ctypes.c_int),
        ("poc", ctypes.c_int),
        ("idr_pic_id", ctypes.c_int),
        ("b_idr_pic_id_override", ctypes.c_int),
        ("b_uncropped_mod16", ctypes.c_int),
    ]


class _PacketStruct(ctypes.Structure):
    _fields_ = [
        ("data", ctypes.c_void_p),
        ("size", ctypes.c_size_t),
        ("capacity", ctypes.c_size_t),
        ("pts", ctypes.c_int64),
        ("dts", ctypes.c_int64),
        ("is_keyframe", ctypes.c_int),
    ]


class _DisparityStruct(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int16),
        ("dy", ctypes.c_int16),
        ("sad", ctypes.c_uint32),
    ]


if _native_lib:
    _native_lib.stereoforge_mvc_init.restype = ctypes.c_void_p
    _native_lib.stereoforge_mvc_init.argtypes = [ctypes.POINTER(_ConfigStruct)]

    _native_lib.stereoforge_mvc_get_subset_sps.restype = ctypes.c_int
    _native_lib.stereoforge_mvc_get_subset_sps.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]

    if hasattr(_native_lib, "stereoforge_mvc_get_headers"):
        _native_lib.stereoforge_mvc_get_headers.restype = ctypes.c_int
        _native_lib.stereoforge_mvc_get_headers.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]

    _native_lib.stereoforge_mvc_encode_frame.restype = ctypes.c_int
    _native_lib.stereoforge_mvc_encode_frame.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_FrameStruct),
        ctypes.POINTER(_FrameStruct),
        ctypes.POINTER(_PacketStruct),
    ]

    if hasattr(_native_lib, "stereoforge_mvc_flush"):
        _native_lib.stereoforge_mvc_flush.restype = ctypes.c_int
        _native_lib.stereoforge_mvc_flush.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PacketStruct),
        ]

    _native_lib.stereoforge_mvc_estimate_disparity.restype = ctypes.c_int
    _native_lib.stereoforge_mvc_estimate_disparity.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.POINTER(_DisparityStruct),
    ]

    _native_lib.stereoforge_mvc_close.restype = None
    _native_lib.stereoforge_mvc_close.argtypes = [ctypes.c_void_p]

    _native_lib.stereoforge_mvc_version.restype = ctypes.c_char_p
    _native_lib.stereoforge_mvc_version.argtypes = []


def _bytes_ptr(buf: Optional[bytes]) -> Optional[ctypes.c_void_p]:
    if buf is None:
        return None
    return ctypes.cast(ctypes.c_char_p(buf), ctypes.c_void_p)


class NativeMVCEngine:
    """High-level Python wrapper around the native stereoforge-core x264-mvc C library."""

    @classmethod
    def is_available(cls) -> bool:
        """Returns True if the compiled native library is available on host."""
        return _native_lib is not None

    @classmethod
    def version(cls) -> str:
        """Returns the version string reported by stereoforge-core."""
        if not _native_lib:
            return ""
        try:
            return _native_lib.stereoforge_mvc_version().decode("utf-8", errors="ignore")
        except Exception:
            return ""

    @classmethod
    def is_x264_mvc(cls) -> bool:
        """Returns True when the loaded native library is backed by real libx264-mvc."""
        return "x264-mvc" in cls.version()

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        bitrate_kbps: int = 15000,
        fps_num: int = 24000,
        fps_den: int = 1001,
        strict_bluray: bool = True,
        gop_size: int = 24,
        level_idc: int = 0,
        log2_max_frame_num: int = 0,
        log2_max_poc_lsb: int = 0,
        poc_type: Optional[int] = None,
        bframes: int = 0,
        pps_id: int = 1,
        ref_frames: int = 3,
        crf: float = 0.0,
        preset_idx: int = 0,
        threads: int = 0,
    ):
        if not self.is_available():
            raise RuntimeError(
                "stereoforge-core native shared library (stereoforge_mvc.dll / .so) not found. "
                "Build stereoforge_core using CMake to enable native C acceleration."
            )

        poc_type_mode = 0
        if poc_type == 0:
            poc_type_mode = 1
        elif poc_type == 2:
            poc_type_mode = 2

        self.cfg = _ConfigStruct(
            width=width,
            height=height,
            fps_num=fps_num,
            fps_den=fps_den,
            bitrate_kbps=bitrate_kbps,
            gop_size=gop_size,
            strict_bluray=1 if strict_bluray else 0,
            view_id_base=0,
            view_id_dep=1,
            level_idc=level_idc,
            log2_max_frame_num=log2_max_frame_num,
            log2_max_poc_lsb=log2_max_poc_lsb,
            poc_type_mode=poc_type_mode,
            bframes=bframes,
            pps_id=pps_id if pps_id > 0 else (-1 if pps_id == 0 else 1),
            ref_frames=ref_frames,
            crf=float(crf),
            preset_idx=preset_idx,
            threads=threads,
        )
        self._ctx = _native_lib.stereoforge_mvc_init(ctypes.byref(self.cfg))
        if not self._ctx:
            raise RuntimeError("Failed to initialize stereoforge-core x264-mvc encoder context")
        self._pkt_buf = ctypes.create_string_buffer(4 * 1024 * 1024)

    def get_subset_sps(self) -> bytes:
        """Retrieves the Annex H Subset SPS (NAL Unit Type 15)."""
        buf = ctypes.create_string_buffer(1024)
        length = _native_lib.stereoforge_mvc_get_subset_sps(self._ctx, buf, len(buf))
        if length > 0:
            return buf.raw[:length]
        raise RuntimeError("Failed to generate Subset SPS from native core")

    def get_headers(self) -> bytes:
        """Retrieves Dependent View headers: Subset SPS (NAL 15) + PPS (NAL 8, pps_id=1)."""
        if not hasattr(_native_lib, "stereoforge_mvc_get_headers"):
            return self.get_subset_sps()
        buf = ctypes.create_string_buffer(2048)
        length = _native_lib.stereoforge_mvc_get_headers(self._ctx, buf, len(buf))
        if length > 0:
            return buf.raw[:length]
        raise RuntimeError("Failed to generate MVC headers from native core")

    def encode_dependent_frame(
        self,
        right_y: bytes,
        left_y: Optional[bytes] = None,
        is_keyframe: bool = False,
        pts: int = 0,
        dts: int = 0,
        max_packet_size: int = 4 * 1024 * 1024,
        right_u: Optional[bytes] = None,
        right_v: Optional[bytes] = None,
        left_u: Optional[bytes] = None,
        left_v: Optional[bytes] = None,
        slice_type_hint: int = SLICE_AUTO,
        poc: Optional[int] = None,
        idr_pic_id: Optional[int] = None,
        left_uncropped_mod16: bool = False,
    ) -> bytes:
        """Encodes one Right Eye YUV420p frame using reconstructed Left Eye as inter-view reference.

        Returns Annex B bytes for the emitted Access Unit, or b"" if x264-mvc buffered this frame
        (call flush() at end-of-stream to drain all delayed frames).
        """
        if max_packet_size > len(self._pkt_buf):
            self._pkt_buf = ctypes.create_string_buffer(max_packet_size)

        right_f = _FrameStruct(
            y_plane=_bytes_ptr(right_y),
            u_plane=_bytes_ptr(right_u),
            v_plane=_bytes_ptr(right_v),
            stride_y=self.cfg.width,
            stride_uv=self.cfg.width // 2,
            pts=pts,
            dts=dts,
            is_keyframe=1 if is_keyframe else 0,
            slice_type_hint=slice_type_hint,
            b_poc_override=1 if poc is not None else 0,
            poc=int(poc) if poc is not None else 0,
            idr_pic_id=int(idr_pic_id) if idr_pic_id is not None else 0,
            b_idr_pic_id_override=1 if idr_pic_id is not None else 0,
            b_uncropped_mod16=0,
        )

        left_f_ptr = None
        if left_y is not None:
            left_w = (((self.cfg.width + 15) // 16) * 16) if left_uncropped_mod16 else self.cfg.width
            left_f = _FrameStruct(
                y_plane=_bytes_ptr(left_y),
                u_plane=_bytes_ptr(left_u),
                v_plane=_bytes_ptr(left_v),
                stride_y=left_w,
                stride_uv=left_w // 2,
                pts=pts,
                dts=dts,
                is_keyframe=1 if is_keyframe else 0,
                slice_type_hint=0,
                b_poc_override=0,
                poc=0,
                idr_pic_id=0,
                b_idr_pic_id_override=0,
                b_uncropped_mod16=1 if left_uncropped_mod16 else 0,
            )
            left_f_ptr = ctypes.byref(left_f)

        pkt = _PacketStruct(
            data=ctypes.cast(self._pkt_buf, ctypes.c_void_p),
            size=0,
            capacity=len(self._pkt_buf),
            pts=pts,
            dts=dts,
            is_keyframe=1 if is_keyframe else 0,
        )

        ret = _native_lib.stereoforge_mvc_encode_frame(
            self._ctx,
            ctypes.byref(right_f),
            left_f_ptr,
            ctypes.byref(pkt),
        )
        if ret == 0:
            return self._pkt_buf.raw[:pkt.size] if pkt.size > 0 else b""
        raise RuntimeError(f"Native MVC encode failed with code: {ret}")

    def flush(self) -> Optional[bytes]:
        """Drains one delayed frame from x264-mvc at end-of-stream. Returns None when done."""
        if not self._ctx or not hasattr(_native_lib, "stereoforge_mvc_flush"):
            return None
        pkt = _PacketStruct(
            data=ctypes.cast(self._pkt_buf, ctypes.c_void_p),
            size=0,
            capacity=len(self._pkt_buf),
            pts=0,
            dts=0,
            is_keyframe=0,
        )
        ret = _native_lib.stereoforge_mvc_flush(self._ctx, ctypes.byref(pkt))
        if ret > 0 and pkt.size > 0:
            return self._pkt_buf.raw[:pkt.size]
        if ret == 0:
            return None
        raise RuntimeError(f"Native MVC flush failed with code: {ret}")

    def estimate_disparity(self, right_y: bytes, left_y: bytes) -> List[Tuple[int, int, int]]:
        """Calculates 16x16 macroblock disparity vectors against left eye."""
        mb_w = (self.cfg.width + 15) // 16
        mb_h = (self.cfg.height + 15) // 16
        total_mbs = mb_w * mb_h

        disp_arr = (_DisparityStruct * total_mbs)()
        ret = _native_lib.stereoforge_mvc_estimate_disparity(
            self._ctx,
            right_y,
            left_y,
            disp_arr
        )
        if ret != total_mbs:
            raise RuntimeError(f"Disparity estimation failed: returned {ret}, expected {total_mbs}")

        return [(disp_arr[i].dx, disp_arr[i].dy, disp_arr[i].sad) for i in range(total_mbs)]

    def close(self):
        if self._ctx:
            _native_lib.stereoforge_mvc_close(self._ctx)
            self._ctx = None

    def __del__(self):
        self.close()
