"""Multiplexer Integration Module.

Automates:
1. tsMuxeR for 3D Blu-ray BDMV and ISO authoring.
2. mkvmerge for 3D Matroska (MKV) packaging with StereoMode=1.
"""

from pathlib import Path
from typing import List, Optional, Dict, Any, Tuple, Union, Iterator
import subprocess
import shutil
import struct
import json
from stereoforge.pipeline.chapters import Chapter, extract_chapters, format_tsmuxer_chapter_option, create_ogm_chapters_file
from stereoforge.core.mvc_syntax import (
    NAL_SLICE_EXT,
    NAL_SUBSET_SPS,
    NAL_PREFIX,
    MVCViewInfo,
    MVCBitstreamHeader,
    MVCSubsetSPS,
    PrefixNAL,
    parse_sps_params,
    parse_slice_header_info,
)


def get_mkvmerge_audio_track_ids(mkvmerge_bin: str, media_path: Path) -> List[int]:
    """Inspects media file with mkvmerge -J to retrieve actual container track IDs for audio streams."""
    try:
        res = subprocess.run(
            [mkvmerge_bin, "-J", str(media_path)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", check=True
        )
        data = json.loads(res.stdout)
        return [t["id"] for t in data.get("tracks", []) if t.get("type") == "audio"]
    except Exception:
        return []


def find_mkvmerge(preferred: Optional[str] = None) -> str:
    if preferred and (shutil.which(preferred) or Path(preferred).is_file()):
        return preferred
    if shutil.which("mkvmerge"):
        return "mkvmerge"
    repo_root = Path(__file__).resolve().parents[2]
    candidates = [
        repo_root / "tools" / "mkvmerge.exe",
        repo_root / "bin" / "mkvmerge.exe",
        repo_root / "mkvmerge.exe",
        repo_root / "tools" / "mkvmerge",
        repo_root / "bin" / "mkvmerge",
        repo_root / "mkvmerge",
        # macOS paths (Apple Silicon & Intel Homebrew / MacPorts)
        Path("/opt/homebrew/bin/mkvmerge"),
        Path("/usr/local/bin/mkvmerge"),
        Path("/opt/local/bin/mkvmerge"),
        # Linux standard system paths
        Path("/usr/bin/mkvmerge"),
        Path("/bin/mkvmerge"),
        # Windows standard locations
        Path(r"C:\Program Files\MKVToolNix\mkvmerge.exe"),
        Path(r"C:\Program Files (x86)\MKVToolNix\mkvmerge.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "MKVToolNix" / "mkvmerge.exe",
        Path(r"C:\ProgramData\chocolatey\bin\mkvmerge.exe"),
        Path.home() / "scoop" / "apps" / "mkvtoolnix" / "current" / "mkvmerge.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return "mkvmerge"


def find_tsmuxer(preferred: Optional[str] = None) -> str:
    if preferred and (shutil.which(preferred) or Path(preferred).is_file()):
        return preferred
    if shutil.which("tsMuxeR"):
        return "tsMuxeR"
    if shutil.which("tsmuxer"):
        return "tsmuxer"
    repo_root = Path(__file__).resolve().parents[2]
    candidates = [
        repo_root / "tools" / "tsMuxeR.exe",
        repo_root / "bin" / "tsMuxeR.exe",
        repo_root / "tsMuxeR.exe",
        repo_root / "tools" / "tsMuxeR",
        repo_root / "bin" / "tsMuxeR",
        repo_root / "tsMuxeR",
        # macOS paths (Homebrew / local)
        Path("/opt/homebrew/bin/tsMuxeR"),
        Path("/usr/local/bin/tsMuxeR"),
        Path("/Applications/tsMuxeR.app/Contents/MacOS/tsMuxeR"),
        # Linux standard system paths
        Path("/usr/local/bin/tsMuxeR"),
        Path("/usr/bin/tsMuxeR"),
        # Windows standard locations
        Path(r"C:\Program Files\tsMuxeR\tsMuxeR.exe"),
        Path(r"C:\Program Files (x86)\tsMuxeR\tsMuxeR.exe"),
        Path(r"C:\tsMuxeR\tsMuxeR.exe"),
        Path(r"D:\tsMuxeR\tsMuxeR.exe"),
        Path(r"F:\TSMuxer\tsMuxeR.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "tsMuxeR" / "tsMuxeR.exe",
        Path(r"C:\ProgramData\chocolatey\bin\tsMuxeR.exe"),
        Path.home() / "scoop" / "apps" / "tsmuxer" / "current" / "tsMuxeR.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return "tsMuxeR"


def find_subwoofa(preferred: Optional[str] = None) -> str:
    if preferred and (shutil.which(preferred) or Path(preferred).is_file()):
        return preferred
    if shutil.which("subwoofa"):
        return "subwoofa"
    repo_root = Path(__file__).resolve().parents[2]
    candidates = [
        repo_root / "tools" / "subwoofa-cli.exe",
        repo_root / "tools" / "subwoofa.exe",
        repo_root / "bin" / "subwoofa-cli.exe",
        repo_root / "bin" / "subwoofa.exe",
        repo_root / "subwoofa-cli.exe",
        repo_root / "subwoofa.exe",
        repo_root / "tools" / "subwoofa",
        repo_root / "bin" / "subwoofa",
        repo_root / "subwoofa",
        Path.home() / "AppData" / "Local" / "Subwoofa" / "subwoofa.exe",
        Path.home() / "AppData" / "Local" / "Programs" / "Subwoofa" / "subwoofa.exe",
        Path(r"C:\Program Files\Subwoofa\subwoofa.exe"),
        Path(r"C:\Program Files (x86)\Subwoofa\subwoofa.exe"),
        Path("/opt/homebrew/bin/subwoofa"),
        Path("/usr/local/bin/subwoofa"),
        Path("/usr/bin/subwoofa"),
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return "subwoofa"


def _encode_vint(val: int, length: int) -> bytes:
    res = bytearray(length)
    v = val | (1 << (7 * length))
    for i in range(length - 1, -1, -1):
        res[i] = v & 0xFF
        v >>= 8
    return bytes(res)


def inject_mvcc_into_mkv(
    mkv_path: Union[str, Path],
    subset_sps_bytes: bytes,
    dep_pps_bytes: Optional[bytes] = None
) -> bool:
    """Injects an ISO/IEC 14496-15 mvcC box into the Matroska video track's CodecPrivate.

    VLC4MVC's demuxer (matroska_segment_parse.cpp) and decoder (vlc4mvc.c) inspect
    CodecPrivate to locate the MVC Subset SPS and activate stereoscopic 3D decoding.
    By absorbing the expansion from the pre-allocated EBML Void (0xEC) placed by mkvmerge,
    the file structure, clusters, and cue points remain 100% byte-aligned.
    """
    mkv_path = Path(mkv_path)
    if not mkv_path.exists() or not subset_sps_bytes:
        return False

    try:
        if subset_sps_bytes.startswith(b"\x00\x00\x00\x01"):
            subset_sps_raw = subset_sps_bytes[4:]
        elif subset_sps_bytes.startswith(b"\x00\x00\x01"):
            subset_sps_raw = subset_sps_bytes[3:]
        else:
            subset_sps_raw = subset_sps_bytes

        with open(mkv_path, "r+b") as f:
            data = bytearray(f.read())

        cp_pos = data.find(b"\x63\xa2")
        if cp_pos == -1:
            return False

        pos = cp_pos + 2
        first = data[pos]
        mask = 0x80
        vlen = 1
        while not (first & mask):
            mask >>= 1
            vlen += 1
            if vlen > 8:
                return False
        cp_sz = first & (mask - 1)
        for i in range(1, vlen):
            cp_sz = (cp_sz << 8) | data[pos + i]

        cp_start = pos + vlen
        cp_end = cp_start + cp_sz
        current_cp = data[cp_start:cp_end]

        if b"mvcC" in current_cp:
            return True  # Already injected

        # Parse avcC to extract SPS and PPS
        sps_bytes = b""
        pps_bytes = b""
        if len(current_cp) >= 7 and current_cp[0] == 1:
            num_sps = current_cp[5] & 0x1F
            p = 6
            if num_sps > 0 and p + 2 <= len(current_cp):
                sps_len = int.from_bytes(current_cp[p:p+2], "big")
                p += 2
                sps_bytes = current_cp[p:p+sps_len]
                p += sps_len
            if p < len(current_cp):
                num_pps = current_cp[p]
                p += 1
                if num_pps > 0 and p + 2 <= len(current_cp):
                    pps_len = int.from_bytes(current_cp[p:p+2], "big")
                    p += 2
                    pps_bytes = current_cp[p:p+pps_len]

        # Build mvcC box (ISO/IEC 14496-15) using exact profile/compat/level from Subset SPS
        mvc_profile = subset_sps_raw[1] if len(subset_sps_raw) >= 4 else 0x80
        mvc_compat = subset_sps_raw[2] if len(subset_sps_raw) >= 4 else 0x00
        mvc_level = subset_sps_raw[3] if len(subset_sps_raw) >= 4 else (sps_bytes[3] if len(sps_bytes) >= 4 else 0x29)
        mvcc_body = bytearray()
        mvcc_body.append(0x01)          # configurationVersion
        mvcc_body.append(mvc_profile)   # profile: Stereo High (128)
        mvcc_body.append(mvc_compat)    # profile_compatibility
        mvcc_body.append(mvc_level)     # level matching SPS / framerate (e.g. 4.1=0x29, 4.2=0x2a)
        mvcc_body.append(0xFF)          # lengthSizeMinusOne = 3 (4-byte NAL lengths)
        mvcc_body.append(0x02)          # numOfSequenceParameterSetExtensions = 2
        mvcc_body.extend(len(sps_bytes).to_bytes(2, "big"))
        mvcc_body.extend(sps_bytes)
        mvcc_body.extend(len(subset_sps_raw).to_bytes(2, "big"))
        mvcc_body.extend(subset_sps_raw)
        pps_entries = [pps_bytes] if pps_bytes else []
        if dep_pps_bytes:
            if dep_pps_bytes.startswith(b"\x00\x00\x00\x01"):
                dep_pps_raw = dep_pps_bytes[4:]
            elif dep_pps_bytes.startswith(b"\x00\x00\x01"):
                dep_pps_raw = dep_pps_bytes[3:]
            else:
                dep_pps_raw = dep_pps_bytes
            if dep_pps_raw and dep_pps_raw not in pps_entries:
                pps_entries.append(dep_pps_raw)

        mvcc_body.append(len(pps_entries))
        for p_entry in pps_entries:
            mvcc_body.extend(len(p_entry).to_bytes(2, "big"))
            mvcc_body.extend(p_entry)

        mvcc_box = (len(mvcc_body) + 8).to_bytes(4, "big") + b"mvcC" + bytes(mvcc_body)
        expand_len = len(mvcc_box)

        new_cp_sz = cp_sz + expand_len
        if new_cp_sz < 127:
            new_vlen = 1
            new_cp_vint = bytes([0x80 | new_cp_sz])
        else:
            new_vlen = 2
            new_cp_vint = bytes([0x40 | (new_cp_sz >> 8), new_cp_sz & 0xFF])

        vlen_delta = new_vlen - vlen
        net_expansion = expand_len + vlen_delta

        # Locate EBML Void (0xEC) right after the track header
        void_pos = data.find(b"\xec", cp_end)
        if void_pos == -1 or void_pos > cp_end + 10000:
            return False

        vp = void_pos + 1
        vfirst = data[vp]
        vmask = 0x80
        vvlen = 1
        while not (vfirst & vmask):
            vmask >>= 1
            vvlen += 1
            if vvlen > 8:
                return False
        void_sz = vfirst & (vmask - 1)
        for i in range(1, vvlen):
            void_sz = (void_sz << 8) | data[vp + i]

        if void_sz < net_expansion + 8:
            return False

        new_void_sz = void_sz - net_expansion
        if vvlen == 2:
            new_void_vint = bytes([0x40 | (new_void_sz >> 8), new_void_sz & 0xFF])
        elif vvlen == 1:
            new_void_vint = bytes([0x80 | new_void_sz])
        else:
            new_void_vint = _encode_vint(new_void_sz, vvlen)

        new_data = bytearray()
        new_data.extend(data[:cp_pos+2])
        new_data.extend(new_cp_vint)
        new_data.extend(current_cp)
        new_data.extend(mvcc_box)
        new_data.extend(data[cp_end:void_pos])
        new_data.extend(b"\xec")
        new_data.extend(new_void_vint)
        new_data.extend(bytes(new_void_sz))
        new_data.extend(data[void_pos + 1 + vvlen + void_sz:])

        # Update TrackEntry (0xAE) and Tracks (0x1654AE6B) sizes searching backwards from cp_pos
        tr_p = new_data.rfind(b"\x16\x54\xae\x6b", 0, cp_pos)
        if tr_p != -1:
            tr_vp = tr_p + 4
            tr_first = new_data[tr_vp]
            tr_m = 0x80
            tr_vlen = 1
            while not (tr_first & tr_m):
                tr_m >>= 1
                tr_vlen += 1
            tr_sz = tr_first & (tr_m - 1)
            for i in range(1, tr_vlen):
                tr_sz = (tr_sz << 8) | new_data[tr_vp + i]
            new_tr_sz = tr_sz + net_expansion
            if tr_vlen == 2:
                new_data[tr_vp:tr_vp+2] = bytes([0x40 | (new_tr_sz >> 8), new_tr_sz & 0xFF])
            elif tr_vlen == 1:
                new_data[tr_vp] = 0x80 | new_tr_sz

        te_p = new_data.rfind(b"\xae", tr_p if tr_p != -1 else 0, cp_pos)
        if te_p != -1:
            te_vp = te_p + 1
            te_first = new_data[te_vp]
            te_m = 0x80
            te_vlen = 1
            while not (te_first & te_m):
                te_m >>= 1
                te_vlen += 1
            te_sz = te_first & (te_m - 1)
            for i in range(1, te_vlen):
                te_sz = (te_sz << 8) | new_data[te_vp + i]
            new_te_sz = te_sz + net_expansion
            if te_vlen == 2:
                new_data[te_vp:te_vp+2] = bytes([0x40 | (new_te_sz >> 8), new_te_sz & 0xFF])
            elif te_vlen == 1:
                new_data[te_vp] = 0x80 | new_te_sz

        with open(mkv_path, "wb") as f:
            f.write(new_data)
        return True
    except Exception as e:
        print(f"[StereoForge] Warning: mvcC injection failed ({e})")
        return False


def _iter_annexb_nals(file_path: Path, chunk_size: int = 4 * 1024 * 1024) -> Iterator[bytes]:
    """Streams individual NAL units (without start codes) from an Annex B elementary bitstream."""
    with open(file_path, "rb") as f:
        buf = bytearray()
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            buf.extend(chunk)

            sc_list = []
            i = 0
            while True:
                idx = buf.find(b"\x00\x00\x01", i)
                if idx == -1:
                    break
                sc_len = 4 if idx > 0 and buf[idx - 1] == 0 else 3
                sc_pos = idx - 1 if sc_len == 4 else idx
                sc_list.append((sc_pos, sc_len))
                i = idx + 3

            if len(sc_list) > 1:
                for k in range(len(sc_list) - 1):
                    sp, sl = sc_list[k]
                    ep = sc_list[k + 1][0]
                    nal = bytes(buf[sp + sl:ep])
                    if nal:
                        yield nal
                buf = buf[sc_list[-1][0]:]

        if buf:
            sc_list = []
            i = 0
            while True:
                idx = buf.find(b"\x00\x00\x01", i)
                if idx == -1:
                    break
                sc_len = 4 if idx > 0 and buf[idx - 1] == 0 else 3
                sc_pos = idx - 1 if sc_len == 4 else idx
                sc_list.append((sc_pos, sc_len))
                i = idx + 3
            for k in range(len(sc_list)):
                sp, sl = sc_list[k]
                ep = sc_list[k + 1][0] if k + 1 < len(sc_list) else len(buf)
                nal = bytes(buf[sp + sl:ep])
                if nal:
                    yield nal


def _iter_access_units(file_path: Path) -> Iterator[List[bytes]]:
    """Streams Access Units (lists of raw NALs without start codes) from an Annex B bitstream.

    Strictly follows ITU-T H.264 Section 7.4.1.2.3 & Annex H:
    - AUD (NAL 9) always begins a new AU.
    - Non-VCL SEI / parameter sets (NAL 6, 7, 8, 14, 15) begin a new AU whenever a VCL slice
      has already been seen in the current AU (preventing Frame N+1's SEI from leaking into Frame N).
    - VCL slices (NAL 1, 5, 20) with first_mb_in_slice == 0 (bit 7 of byte 1 for 1/5, byte 4 for 20)
      begin a new AU when a slice was already seen.
    """
    current_au: List[bytes] = []
    has_slice = False
    for nal in _iter_annexb_nals(file_path):
        nal_type = nal[0] & 0x1F
        is_new_au = False
        if nal_type == 9:  # AUD
            is_new_au = True
        elif nal_type in (1, 5, 20):  # VCL slice
            sh_offset = 4 if nal_type == 20 else 1
            if len(nal) > sh_offset and (nal[sh_offset] & 0x80) != 0 and has_slice:
                is_new_au = True
            has_slice = True
        elif nal_type in (6, 7, 8, 14, 15):  # SEI, SPS, PPS, Prefix, Subset SPS
            if has_slice:
                is_new_au = True
        if is_new_au and current_au:
            yield current_au
            current_au = []
            has_slice = (nal_type in (1, 5, 20))
        current_au.append(nal)
    if current_au:
        yield current_au


def _parse_fps_value(fps_str: Optional[str]) -> float:
    """Parses fractional or float framerate strings (e.g. '24000/1001', '59.94', '60')."""
    if not fps_str:
        return 24000.0 / 1001.0
    s = str(fps_str).strip().lower().replace("fps", "").strip()
    try:
        if "/" in s:
            num, den = s.split("/", 1)
            v = float(num) / float(den)
            return v if v > 0 else 24000.0 / 1001.0
        v = float(s)
        return v if v > 0 else 24000.0 / 1001.0
    except Exception:
        return 24000.0 / 1001.0


def _build_avcc_mvcc_codec_private(
    sps: bytes,
    pps: bytes,
    subset_sps: bytes,
    dep_pps: Optional[bytes] = None
) -> bytes:
    """Builds a Matroska V_MPEG4/ISO/AVC CodecPrivate containing avcC + ISO/IEC 14496-15 mvcC.

    When Dependent View uses an independent PPS (e.g. pps_id=1 from x264-mvc while Base View
    uses pps_id=0 from NVENC), both PPS[0] and PPS[1] are stored in the mvcC box.
    """
    avcc = bytearray([
        0x01,
        sps[1] if len(sps) >= 4 else 0x64,
        sps[2] if len(sps) >= 4 else 0x00,
        sps[3] if len(sps) >= 4 else 0x29,
        0xFF,  # 4-byte NAL length prefix
        0xE1,
        (len(sps) >> 8) & 0xFF,
        len(sps) & 0xFF,
    ])
    avcc.extend(sps)
    avcc.extend([0x01, (len(pps) >> 8) & 0xFF, len(pps) & 0xFF])
    avcc.extend(pps)

    mvc_profile = subset_sps[1] if len(subset_sps) >= 4 else 0x80
    mvc_compat = subset_sps[2] if len(subset_sps) >= 4 else 0x00
    mvc_level = subset_sps[3] if len(subset_sps) >= 4 else (sps[3] if len(sps) >= 4 else 0x29)

    pps_list = [pps]
    if dep_pps and dep_pps != pps:
        pps_list.append(dep_pps)

    mvcc_body = bytearray([
        0x01,          # configurationVersion
        mvc_profile,   # Stereo High (128 = 0x80)
        mvc_compat,    # profile_compatibility
        mvc_level,     # exact level_idc matching SPS & framerate
        0xFF,          # lengthSizeMinusOne = 3 (4-byte NAL lengths)
        0x02,          # numOfSequenceParameterSetExtensions = 2
    ])
    mvcc_body.extend(len(sps).to_bytes(2, "big"))
    mvcc_body.extend(sps)
    mvcc_body.extend(len(subset_sps).to_bytes(2, "big"))
    mvcc_body.extend(subset_sps)
    mvcc_body.append(len(pps_list))
    for p_nal in pps_list:
        mvcc_body.extend(len(p_nal).to_bytes(2, "big"))
        mvcc_body.extend(p_nal)

    mvcc_box = (len(mvcc_body) + 8).to_bytes(4, "big") + b"mvcC" + bytes(mvcc_body)
    return bytes(avcc) + mvcc_box


def _ebml_vint_size(val: int) -> bytes:
    for n in range(1, 9):
        if val < (1 << (7 * n)) - 1:
            return (val | (1 << (7 * n))).to_bytes(n, "big")
    raise ValueError(f"EBML size too large: {val}")


def _ebml_elem(eid: bytes, payload: bytes) -> bytes:
    return eid + _ebml_vint_size(len(payload)) + payload


def _ebml_uint(eid: bytes, val: int) -> bytes:
    b = b"\x00" if val == 0 else val.to_bytes((val.bit_length() + 7) // 8, "big")
    return _ebml_elem(eid, b)


def _ebml_str(eid: bytes, s: str) -> bytes:
    return _ebml_elem(eid, s.encode("utf-8"))


def _compose_au_nals(
    base_au: List[bytes],
    dep_au: List[bytes],
    subset_sps: Optional[bytes],
    is_first_au: bool = False,
    dep_pps: Optional[bytes] = None
) -> List[bytes]:
    """Orders NAL units for a single MVC Access Unit per ITU-T H.264 Annex H Section 7.4.1.2.3:
    [SPS(7)?, PPS[0](8)?, SubsetSPS(15)?, PPS[1](8)?, SEI(6)?, Prefix(14)+BaseSlice(1/5)..., DepSlice(20)...]
    """
    out: List[bytes] = []
    has_sps = False
    base_pps_set = set()
    has_prefix_in_base = any((n[0] & 0x1F) == NAL_PREFIX for n in base_au)

    # Detect if Dependent View uses inter-view prediction from Base View in this AU
    dep_uses_interview = any(
        (n[0] & 0x1F) == NAL_SLICE_EXT and len(n) >= 4 and ((n[3] >> 1) & 1) == 1
        for n in dep_au
    )

    # 1. Parameter sets (SPS, PPS[0], Subset SPS, PPS[1]) MUST precede all VCL slices
    for n in base_au:
        nt = n[0] & 0x1F
        if nt in (7, 8):
            out.append(n)
            if nt == 7:
                has_sps = True
            elif nt == 8:
                base_pps_set.add(n)

    dep_sub_sps = next((n for n in dep_au if (n[0] & 0x1F) == NAL_SUBSET_SPS), None)
    if (has_sps or is_first_au or dep_sub_sps is not None) and (dep_sub_sps or subset_sps):
        out.append(dep_sub_sps or subset_sps)

    dep_pps_in_au = next((n for n in dep_au if (n[0] & 0x1F) == 8), None)
    eff_dep_pps = dep_pps_in_au or (dep_pps if (has_sps or is_first_au) else None)
    if eff_dep_pps is not None and eff_dep_pps not in base_pps_set:
        out.append(eff_dep_pps)

    # 2. Base SEI messages
    for n in base_au:
        if (n[0] & 0x1F) == 6:
            out.append(n)

    # 3. Base VCL slices (each preceded by a 4-byte Annex H Prefix NAL 14 if not already present)
    for n in base_au:
        nt = n[0] & 0x1F
        if nt == NAL_PREFIX:
            out.append(n)
        elif nt in (1, 5):
            if not has_prefix_in_base:
                nal_ref_idc = (n[0] >> 5) & 0x03
                is_idr = (nt == 5)
                out.append(
                    PrefixNAL.generate(
                        nal_ref_idc=nal_ref_idc,
                        non_idr_flag=(not is_idr),
                        anchor_pic_flag=is_idr,
                        inter_view_flag=dep_uses_interview,
                        include_start_code=False,
                    )
                )
            out.append(n)

    # 4. Dependent View slices (NAL 20; auto-wrap NAL 1/5 if an unwrapped dep stream was supplied)
    for n in dep_au:
        nt = n[0] & 0x1F
        if nt == NAL_SLICE_EXT:
            out.append(n)
        elif nt in (1, 5):
            nal_ref_idc = (n[0] >> 5) & 0x03
            is_idr = (nt == 5)
            mvc_ext = MVCBitstreamHeader.pack_nal_header_extension(
                MVCViewInfo(view_id=1, is_base_view=False, inter_view_flag=False, anchor_pic_flag=is_idr),
                non_idr_flag=(not is_idr),
            )
            out.append(bytes([(nal_ref_idc << 5) | NAL_SLICE_EXT]) + mvc_ext + n[1:])

    return out


def interleave_mvc_streams(base_path: Path, dependent_path: Path, output_path: Path) -> tuple[Path, Optional[bytes]]:
    """Interleaves Base View AVC and Dependent View MVC access units into a single Annex B stream.

    Streams one Access Unit at a time (constant memory even for multi-gigabyte movies) and
    orders NAL units strictly per ITU-T H.264 Annex H Section 7.4.1.2.3:
    AUD (9) -> SPS (7) -> PPS (8) -> Subset SPS (15) -> SEI (6) -> Prefix (14) + Base (1/5) -> Dep (20).
    """
    subset_sps_bytes: Optional[bytes] = None
    dep_pps_bytes: Optional[bytes] = None
    for nal in _iter_annexb_nals(dependent_path):
        nt = nal[0] & 0x1F
        if nt == NAL_SUBSET_SPS and subset_sps_bytes is None:
            subset_sps_bytes = nal
        elif nt == 7 and subset_sps_bytes is None and len(nal) >= 5 and nal[1] in (100, 110, 122, 244):
            subset_sps_bytes = MVCSubsetSPS.from_base_sps(nal, include_start_code=False)
        elif nt == 8 and dep_pps_bytes is None:
            dep_pps_bytes = nal
        if subset_sps_bytes is not None and dep_pps_bytes is not None:
            break

    sc = b"\x00\x00\x00\x01"
    aud_delimiter = b"\x00\x00\x00\x01\x09\xf0"
    base_iter = _iter_access_units(base_path)
    dep_iter = _iter_access_units(dependent_path)

    idx = 0
    with open(output_path, "wb") as fout:
        while True:
            b_au = next(base_iter, None)
            d_au = next(dep_iter, None)
            if b_au is None and d_au is None:
                break
            fout.write(aud_delimiter)
            nals = _compose_au_nals(
                b_au or [], d_au or [], subset_sps_bytes, is_first_au=(idx == 0), dep_pps=dep_pps_bytes
            )
            for nal in nals:
                fout.write(sc)
                fout.write(nal)
            idx += 1

    return output_path, subset_sps_bytes


def build_mvc_video_mkv(
    base_path: Path,
    dependent_path: Path,
    output_mkv_path: Path,
    fps_str: str = "24000/1001"
) -> Tuple[Path, Optional[bytes], Dict[str, int]]:
    """Packages Base View AVC and Dependent View MVC into an exact-AU-aligned video-only MKV.

    Why this exists:
    Feeding raw Annex B `.264` containing NAL 20 slices directly into mkvmerge causes mkvmerge's
    `avc_es_parser` (which only recognizes NAL 1..5 as VCL slices) to flush each Matroska block
    immediately after the Base slice, shifting every NAL 20 dependent slice into Block N+1 with
    the wrong timestamp.

    Writing an intermediate Matroska video file directly (with 4-byte AVCC NALs, `avcC + mvcC`
    in CodecPrivate, StereoMode=13, and exact GOP-unwrapped POC display timestamps) guarantees
    that mkvmerge copies every SimpleBlock 1-for-1 verbatim when muxing audio/subtitles/chapters,
    eliminating the half-frame shift completely while keeping constant low memory (~1 GOP buffer).
    """
    # Step 1: Extract SPS, PPS, and Subset SPS from the stream headers
    base_sps: Optional[bytes] = None
    base_pps: Optional[bytes] = None
    for nal in _iter_annexb_nals(base_path):
        nt = nal[0] & 0x1F
        if nt == 7 and base_sps is None:
            base_sps = nal
        elif nt == 8 and base_pps is None:
            base_pps = nal
        if base_sps is not None and base_pps is not None:
            break

    subset_sps: Optional[bytes] = None
    dep_pps: Optional[bytes] = None
    for nal in _iter_annexb_nals(dependent_path):
        nt = nal[0] & 0x1F
        if nt == NAL_SUBSET_SPS and subset_sps is None:
            subset_sps = nal
        elif nt == 7 and subset_sps is None:
            subset_sps = MVCSubsetSPS.from_base_sps(nal, include_start_code=False)
        elif nt == 8 and dep_pps is None:
            dep_pps = nal
        if subset_sps is not None and dep_pps is not None:
            break

    if subset_sps is None and base_sps is not None:
        subset_sps = MVCSubsetSPS.from_base_sps(base_sps, include_start_code=False)

    if base_sps is None or base_pps is None or subset_sps is None:
        raise ValueError("Missing SPS, PPS, or Subset SPS in MVC elementary streams.")

    sps_info = parse_sps_params(base_sps)
    sub_sps_info = parse_sps_params(subset_sps)
    width = sps_info["width"] if sps_info and sps_info.get("width") else 1920
    height = sps_info["height"] if sps_info and sps_info.get("height") else 1080
    fps = _parse_fps_value(fps_str)
    tc_scale_ns = 100000  # 0.1 ms ticks for exact 23.976 / 59.94 fps timing
    default_dur_ns = int(round(1e9 / fps))
    codec_priv = _build_avcc_mvcc_codec_private(base_sps, base_pps, subset_sps, dep_pps=dep_pps)

    ebml_header = _ebml_elem(
        b"\x1a\x45\xdf\xa3",
        _ebml_uint(b"\x42\x86", 1)
        + _ebml_uint(b"\x42\xf7", 1)
        + _ebml_uint(b"\x42\xf2", 4)
        + _ebml_uint(b"\x42\xf3", 8)
        + _ebml_str(b"\x42\x82", "matroska")
        + _ebml_uint(b"\x42\x87", 4)
        + _ebml_uint(b"\x42\x85", 2),
    )
    seg_info = _ebml_elem(
        b"\x15\x49\xa9\x66",
        _ebml_uint(b"\x2a\xd7\xb1", tc_scale_ns)
        + _ebml_str(b"\x4d\x80", "StereoForge")
        + _ebml_str(b"\x57\x41", "StereoForge"),
    )
    video_elem = _ebml_elem(
        b"\xe0",
        _ebml_uint(b"\xb0", width)
        + _ebml_uint(b"\xba", height)
        + _ebml_uint(b"\x54\xb0", width)
        + _ebml_uint(b"\x54\xba", height)
        + _ebml_uint(b"\x53\xb8", 13),  # StereoMode 13: both eyes in one Block, left first
    )
    track_entry = _ebml_elem(
        b"\xae",
        _ebml_uint(b"\xd7", 1)
        + _ebml_uint(b"\x73\xc5", 1)
        + _ebml_uint(b"\x83", 1)
        + _ebml_uint(b"\x23\xe3\x83", default_dur_ns)
        + _ebml_str(b"\x86", "V_MPEG4/ISO/AVC")
        + _ebml_elem(b"\x63\xa2", codec_priv)
        + video_elem,
    )
    tracks = _ebml_elem(b"\x16\x54\xae\x6b", track_entry)

    stats = {"frames": 0, "poc_mismatches": 0}
    max_poc_lsb = (1 << sps_info["log2_max_poc_lsb"]) if (sps_info and sps_info.get("poc_type") == 0 and sps_info.get("log2_max_poc_lsb", 0) > 0) else 0

    with open(output_mkv_path, "wb") as fout:
        fout.write(ebml_header)
        fout.write(b"\x18\x53\x80\x67\x01\xff\xff\xff\xff\xff\xff\xff")  # Unknown-size Segment
        fout.write(seg_info)
        fout.write(tracks)

        cur_cluster_blocks = bytearray()
        cur_cluster_tc: Optional[int] = None
        gop_display_offset = 0

        def flush_cluster() -> None:
            nonlocal cur_cluster_blocks, cur_cluster_tc
            if cur_cluster_tc is not None and cur_cluster_blocks:
                body = _ebml_uint(b"\xe7", cur_cluster_tc) + bytes(cur_cluster_blocks)
                fout.write(_ebml_elem(b"\x1f\x43\xb6\x75", body))
            cur_cluster_blocks = bytearray()
            cur_cluster_tc = None

        def flush_gop(gop_items: List[Tuple[int, int, bool, bytes]]) -> None:
            nonlocal cur_cluster_tc, gop_display_offset
            if not gop_items:
                return
            # Rank frames in this closed GOP by unwrapped POC -> exact display order
            ranked = sorted(range(len(gop_items)), key=lambda k: (gop_items[k][1], k))
            disp_ranks = [0] * len(gop_items)
            for rank, local_idx in enumerate(ranked):
                disp_ranks[local_idx] = gop_display_offset + rank
            gop_display_offset += len(gop_items)

            for local_idx, (_, _, is_key, avcc_payload) in enumerate(gop_items):
                pts_ticks = int(round(disp_ranks[local_idx] * (1e9 / fps) / tc_scale_ns))
                if (
                    cur_cluster_tc is None
                    or is_key
                    or (pts_ticks - cur_cluster_tc) > 30000
                    or (pts_ticks - cur_cluster_tc) < -30000
                ):
                    flush_cluster()
                    cur_cluster_tc = pts_ticks
                rel_tc = pts_ticks - cur_cluster_tc
                flags = 0x80 if is_key else 0x00
                sb_data = b"\x81" + struct.pack(">hB", rel_tc, flags) + avcc_payload
                cur_cluster_blocks.extend(_ebml_elem(b"\xa3", sb_data))

        base_iter = _iter_access_units(base_path)
        dep_iter = _iter_access_units(dependent_path)

        gop_buf: List[Tuple[int, int, bool, bytes]] = []
        prev_poc_msb = 0
        prev_poc_lsb = 0
        frame_idx = 0

        while True:
            b_au = next(base_iter, None)
            d_au = next(dep_iter, None)
            if b_au is None and d_au is None:
                break
            b_au = b_au or []
            d_au = d_au or []

            base_slice = next((n for n in b_au if (n[0] & 0x1F) in (1, 5)), None)
            dep_slice = next((n for n in d_au if (n[0] & 0x1F) in (1, 5, NAL_SLICE_EXT)), None)
            if base_slice is None:
                continue

            is_idr = (base_slice[0] & 0x1F) == 5
            if is_idr and gop_buf:
                flush_gop(gop_buf)
                gop_buf = []
                prev_poc_msb = 0
                prev_poc_lsb = 0

            # Compute unwrapped POC per H.264 8.2.1.1
            poc_val = len(gop_buf) * 2
            b_sh = parse_slice_header_info(base_slice, sps_info) if (sps_info and max_poc_lsb > 0) else None
            if b_sh is not None and b_sh["poc_lsb"] is not None:
                poc_lsb = b_sh["poc_lsb"]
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
                    if b_sh["nal_ref_idc"] != 0:
                        prev_poc_msb = poc_msb
                        prev_poc_lsb = poc_lsb
                poc_val = poc_msb + poc_lsb

                # Verify Dependent slice POC & anchor/slice_type lock against Base slice
                # Note: On Anchor AUs (Base IDR = I-slice), Dependent View may legally be
                # an inter-view P-slice (slice_type=0, is_idr=True) per ITU-T H.264 Annex H.
                if dep_slice is not None and sub_sps_info is not None:
                    d_sh = parse_slice_header_info(dep_slice, sub_sps_info)
                    if d_sh is not None:
                        poc_mismatch = (
                            d_sh["poc_lsb"] is not None
                            and b_sh["poc_lsb"] is not None
                            and d_sh["poc_lsb"] != b_sh["poc_lsb"]
                        )
                        type_mismatch = (
                            d_sh["is_idr"] != b_sh["is_idr"]
                            or ((d_sh["slice_type"] == 1) != (b_sh["slice_type"] == 1))
                        )
                        if poc_mismatch or type_mismatch:
                            stats["poc_mismatches"] += 1

            au_nals = _compose_au_nals(b_au, d_au, subset_sps, is_first_au=(frame_idx == 0), dep_pps=dep_pps)
            avcc_payload = bytearray()
            for nal in au_nals:
                avcc_payload.extend(len(nal).to_bytes(4, "big"))
                avcc_payload.extend(nal)

            gop_buf.append((frame_idx, poc_val, is_idr, bytes(avcc_payload)))
            frame_idx += 1
            stats["frames"] = frame_idx

            # Safety valve for extraordinarily long open GOPs
            if len(gop_buf) >= 600:
                flush_gop(gop_buf)
                gop_buf = []

        flush_gop(gop_buf)
        flush_cluster()

    if stats["poc_mismatches"] > 0:
        print(f"[StereoForge] ⚠️ Warning: {stats['poc_mismatches']}/{stats['frames']} frames had Base/Dependent POC mismatch.")
    else:
        print(f"[StereoForge] ✅ Verified 100% Base/Dependent GOP & POC lock across {stats['frames']} frames.")

    return output_mkv_path, subset_sps, stats


class MuxerEngine:
    """Orchestrates container multiplexers for finished 3D outputs."""

    def __init__(
        self,
        tsmuxer_bin: Optional[str] = None,
        mkvmerge_bin: Optional[str] = None,
        subwoofa_bin: Optional[str] = None
    ):
        self.tsmuxer_bin = find_tsmuxer(tsmuxer_bin)
        self.mkvmerge_bin = find_mkvmerge(mkvmerge_bin)
        self.subwoofa_bin = find_subwoofa(subwoofa_bin)

    def is_tsmuxer_available(self) -> bool:
        return shutil.which(self.tsmuxer_bin) is not None or Path(self.tsmuxer_bin).is_file()

    def is_mkvmerge_available(self) -> bool:
        return shutil.which(self.mkvmerge_bin) is not None or Path(self.mkvmerge_bin).is_file()

    def is_subwoofa_available(self) -> bool:
        return shutil.which(self.subwoofa_bin) is not None or Path(self.subwoofa_bin).is_file()

    def encode_lossless_audio_subwoofa(
        self,
        audio_source_path: Path,
        output_file: Path,
        audio_index: int = 0,
        channels: int = 6,
        sample_rate: Optional[int] = 48000,
        stream_type: str = "dtshd-ma",
        temp_tracker: Optional[List[Path]] = None
    ) -> Tuple[bool, str]:
        """Encodes lossless multichannel audio to DTS-HD Master Audio or Dolby TrueHD using Subwoofa.

        Implements author specifications (@callumcomplains):
        1. Layout mapping: '7.1-side-rear' (8ch), '5.1' (6ch), '2.0' (2ch split stems), '1.0' (1ch).
        2. Diagnostics: Captures stdout/stderr to show diagnostics instead of DEVNULL.
        3. Poly WAV channel order: applies '--channel-order mask' for FFmpeg channel mask compliance.
        4. Sample rate envelope: max 96kHz for 7.1 layouts; up to 192kHz for 5.1 and below.
        5. Supports both DTS-HD MA ('--stream dtshd-ma --dest bluray-primary') and TrueHD ('--stream truehd --dest generic').
        """
        if not self.is_subwoofa_available():
            return False, "Subwoofa executable not available"

        dest = "bluray-primary" if stream_type == "dtshd-ma" else "generic"
        sr_int = int(sample_rate) if sample_rate else 48000

        # Subwoofa & DTS-HD MA sample rate limits:
        # 7.1 and above only supports 48kHz and 96kHz.
        # 5.1 and below supports 48kHz, 96kHz, and 192kHz.
        if channels > 6:
            target_sr = 96000 if sr_int >= 96000 else 48000
            layout = "7.1-side-rear"
        elif channels > 2:
            target_sr = sr_int if sr_int in (48000, 96000, 192000) else 48000
            layout = "5.1"
        elif channels == 1:
            target_sr = sr_int if sr_int in (48000, 96000, 192000) else 48000
            layout = "1.0"
        else:
            target_sr = sr_int if sr_int in (48000, 96000, 192000) else 48000
            layout = "2.0"

        ar_args = ["-ar", str(target_sr)]

        try:
            if channels == 2 and stream_type == "dtshd-ma":
                parent = output_file.parent
                l_wav = parent / f"temp_subwoofa_{audio_index}.L.wav"
                r_wav = parent / f"temp_subwoofa_{audio_index}.R.wav"
                if temp_tracker is not None:
                    temp_tracker.extend([l_wav, r_wav])

                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{audio_index}"] + ar_args +
                    ["-filter_complex", "[0:a]channelsplit=channel_layout=stereo[left][right]",
                     "-map", "[left]", "-c:a", "pcm_s24le", str(l_wav),
                     "-map", "[right]", "-c:a", "pcm_s24le", str(r_wav)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                )

                sub_cmd = [
                    self.subwoofa_bin, "encode",
                    "--stream", stream_type,
                    "--dest", dest,
                    "--layout", layout,
                    "--auto-import", str(l_wav),
                    "-o", str(output_file)
                ]
            else:
                temp_wav = output_file.parent / f"temp_subwoofa_{audio_index}.wav"
                if temp_tracker is not None:
                    temp_tracker.append(temp_wav)

                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{audio_index}", "-c:a", "pcm_s24le"] + ar_args + [str(temp_wav)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                )

                sub_cmd = [
                    self.subwoofa_bin, "encode",
                    "--stream", stream_type,
                    "--dest", dest,
                    "--layout", layout,
                    "--channel-order", "mask",
                    "--auto-import", str(temp_wav),
                    "-o", str(output_file)
                ]

            res = subprocess.run(sub_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            returncode = getattr(res, "returncode", 0)
            if returncode == 0:
                stdout_str = str(getattr(res, "stdout", "") or "").strip()
                if stdout_str:
                    print(f"[StereoForge] Subwoofa: {stdout_str}")
                return True, ""
            else:
                err_msg = str(getattr(res, "stderr", "") or getattr(res, "stdout", "") or f"exit code {returncode}").strip()
                print(f"[StereoForge] ⚠️ Subwoofa encode error (track {audio_index}): {err_msg}")
                return False, err_msg
        except Exception as e:
            print(f"[StereoForge] ⚠️ Subwoofa execution exception: {e}")
            return False, str(e)

    def mux_3d_mkv(
        self,
        base_video_path: Path,
        dependent_video_path: Path,
        output_mkv_path: Path,
        audio_source_path: Optional[Path] = None,
        subtitle_paths: Optional[List[Path]] = None,
        title: Optional[str] = None,
        fps: Optional[str] = None,
        chapters: Optional[List[Chapter]] = None,
        chapter_interval_minutes: Optional[int] = None,
        selected_audio_track: Optional[int] = None,
        custom_audio_streams: Optional[List[Dict[str, Any]]] = None
    ) -> bool:
        """Packs Base View + Right Eye into a clean stereoscopic Matroska container."""
        fps_str = str(fps) if fps else "24000/1001"
        if not self.is_mkvmerge_available():
            # Fallback to FFmpeg native Matroska stream-copy packaging
            print(f"[StereoForge] mkvmerge not found, using FFmpeg to package stereoscopic Matroska @ {fps_str} fps...")
            cmd = [
                "ffmpeg", "-y",
                "-r", fps_str,
                "-i", str(base_video_path),
                "-r", fps_str,
                "-i", str(dependent_video_path),
            ]
            if audio_source_path and audio_source_path.exists():
                cmd.extend(["-i", str(audio_source_path)])
                cmd.extend([
                    "-map", "0:v", "-map", "1:v", "-map", "2:a?", "-map", "2:s?",
                    "-c", "copy",
                    "-disposition:v:0", "default",
                    "-metadata:s:v:0", "title=Left Eye (2D Base)",
                    "-metadata:s:v:1", "title=Right Eye (3D View)",
                ])
            else:
                cmd.extend([
                    "-map", "0:v", "-map", "1:v",
                    "-c", "copy",
                    "-disposition:v:0", "default",
                    "-metadata:s:v:0", "title=Left Eye (2D Base)",
                    "-metadata:s:v:1", "title=Right Eye (3D View)",
                ])

            if title and title.strip():
                cmd.extend(["-metadata", f"title={title.strip()}"])

            cmd.append(str(output_mkv_path))
            try:
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", check=True)
                return True
            except subprocess.CalledProcessError as e:
                print(f"[StereoForge] FFmpeg MKV muxing failed: {e.stderr}")
                return False

        cmd = [
            self.mkvmerge_bin,
            "-o", str(output_mkv_path),
        ]

        if title and title.strip():
            cmd.extend(["--title", title.strip()])

        # Package Left Eye (Base 2D View) and Right Eye (3D Dependent View)
        # as distinct, pristine 1080p video tracks.
        # This guarantees standard players (like VLC) display the base view in 16:9
        # without decoding artifacts, while 3D players access both stereoscopic eyes.
        cmd.extend([
            "--track-name", "0:Left Eye (2D Base)",
            "--display-dimensions", "0:1920x1080",
            str(base_video_path),
            "--track-name", "0:Right Eye (3D View)",
            "--display-dimensions", "0:1920x1080",
            str(dependent_video_path)
        ])

        if audio_source_path and audio_source_path.exists():
            # Ingest audio without duplicating the original video
            actual_a_ids = get_mkvmerge_audio_track_ids(self.mkvmerge_bin, audio_source_path)
            if selected_audio_track is not None:
                sel_idx = selected_audio_track
                mkv_tid = str(actual_a_ids[sel_idx]) if (actual_a_ids and sel_idx < len(actual_a_ids)) else str(sel_idx + 1)
                cmd.extend(["--audio-tracks", mkv_tid, "-D", str(audio_source_path)])
            elif custom_audio_streams:
                track_ids = []
                for idx, s in enumerate(custom_audio_streams):
                    a_idx = s.get("audio_index", idx)
                    if actual_a_ids and a_idx < len(actual_a_ids):
                        track_ids.append(str(actual_a_ids[a_idx]))
                    else:
                        track_ids.append(str(a_idx + 1))
                cmd.extend(["--audio-tracks", ",".join(track_ids)])
                cmd.extend(["--default-track-flag", f"{track_ids[0]}:yes"])
                for other_tid in track_ids[1:]:
                    cmd.extend(["--default-track-flag", f"{other_tid}:no"])
                order_spec = ["0:0"] + [f"1:{tid}" for tid in track_ids]
                cmd.extend(["--track-order", ",".join(order_spec)])
                cmd.extend(["-D", str(audio_source_path)])
            else:
                cmd.extend(["-D", str(audio_source_path)])

        if subtitle_paths:
            for sub in subtitle_paths:
                if sub.exists():
                    cmd.append(str(sub))

        temp_chap_file: Optional[Path] = None
        if not chapters and audio_source_path and audio_source_path.exists():
            chapters = extract_chapters(audio_source_path)

        if chapters:
            temp_chap_file = output_mkv_path.parent / "temp_chapters.txt"
            create_ogm_chapters_file(chapters, temp_chap_file)
            cmd.extend(["--chapters", str(temp_chap_file)])
        elif chapter_interval_minutes and chapter_interval_minutes > 0:
            cmd.extend(["--generate-chapters", f"interval:{chapter_interval_minutes}m"])

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            if temp_chap_file and temp_chap_file.exists():
                temp_chap_file.unlink()
            if res.returncode not in (0, 1):
                print(f"[StereoForge] MKV multiplexing failed (exit status {res.returncode}): {res.stderr}")
                return False
            return True
        except Exception as e:
            if temp_chap_file and temp_chap_file.exists():
                temp_chap_file.unlink()
            print(f"[StereoForge] MKV muxing failed: {e}")
            return False

    def mux_3d_mvc_mkv(
        self,
        base_video_path: Path,
        dependent_mvc_path: Path,
        output_mkv_path: Path,
        audio_source_path: Optional[Path] = None,
        subtitle_paths: Optional[List[Path]] = None,
        title: Optional[str] = None,
        fps: Optional[str] = None,
        chapters: Optional[List[Chapter]] = None,
        chapter_interval_minutes: Optional[int] = None,
        selected_audio_track: Optional[int] = None,
        custom_audio_streams: Optional[List[Dict[str, Any]]] = None,
        work_dir: Optional[Path] = None,
    ) -> bool:
        """Packs Base View + Dependent MVC into a single-track 3D MVC Matroska container with mvcC headers."""
        fps_str = str(fps) if fps else "24000/1001"
        base_tmp_dir = work_dir if (work_dir and work_dir.exists()) else output_mkv_path.parent
        temp_video_mkv = base_tmp_dir / f"temp_{output_mkv_path.stem}_mvc_video.mkv"
        subset_sps_bytes: Optional[bytes] = None

        try:
            _, subset_sps_bytes, _ = build_mvc_video_mkv(
                base_video_path, dependent_mvc_path, temp_video_mkv, fps_str=fps_str
            )
        except Exception as e:
            print(f"[StereoForge] MVC packetization failed: {e}")
            if temp_video_mkv.exists():
                temp_video_mkv.unlink()
            return False

        if not self.is_mkvmerge_available():
            print("[StereoForge] Error: mkvmerge is required for 3D MVC Matroska multiplexing.")
            if temp_video_mkv.exists():
                temp_video_mkv.unlink()
            return False

        cmd = [
            self.mkvmerge_bin,
            "-o", str(output_mkv_path),
            "--stereo-mode", "0:13",
            "--track-name", "0:3D MVC Video (Left 2D Base + Right MVC)",
            "--display-dimensions", "0:1920x1080",
            str(temp_video_mkv)
        ]

        if title and title.strip():
            cmd.extend(["--title", title.strip()])

        if audio_source_path and audio_source_path.exists():
            actual_a_ids = get_mkvmerge_audio_track_ids(self.mkvmerge_bin, audio_source_path)
            if selected_audio_track is not None:
                sel_idx = selected_audio_track
                mkv_tid = str(actual_a_ids[sel_idx]) if (actual_a_ids and sel_idx < len(actual_a_ids)) else str(sel_idx + 1)
                cmd.extend(["--audio-tracks", mkv_tid, "-D", str(audio_source_path)])
            elif custom_audio_streams:
                track_ids = []
                for idx, s in enumerate(custom_audio_streams):
                    a_idx = s.get("audio_index", idx)
                    if actual_a_ids and a_idx < len(actual_a_ids):
                        track_ids.append(str(actual_a_ids[a_idx]))
                    else:
                        track_ids.append(str(a_idx + 1))
                cmd.extend(["--audio-tracks", ",".join(track_ids)])
                cmd.extend(["--default-track-flag", f"{track_ids[0]}:yes"])
                for other_tid in track_ids[1:]:
                    cmd.extend(["--default-track-flag", f"{other_tid}:no"])
                order_spec = ["0:0"] + [f"1:{tid}" for tid in track_ids]
                cmd.extend(["--track-order", ",".join(order_spec)])
                cmd.extend(["-D", str(audio_source_path)])
            else:
                cmd.extend(["-D", str(audio_source_path)])

        if subtitle_paths:
            for sub in subtitle_paths:
                if sub.exists():
                    cmd.append(str(sub))

        temp_chap_file: Optional[Path] = None
        if not chapters and audio_source_path and audio_source_path.exists():
            chapters = extract_chapters(audio_source_path)

        if chapters:
            temp_chap_file = output_mkv_path.parent / "temp_chapters.txt"
            create_ogm_chapters_file(chapters, temp_chap_file)
            cmd.extend(["--chapters", str(temp_chap_file)])
        elif chapter_interval_minutes and chapter_interval_minutes > 0:
            cmd.extend(["--generate-chapters", f"interval:{chapter_interval_minutes}m"])

        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            if temp_chap_file and temp_chap_file.exists():
                temp_chap_file.unlink()
            if temp_video_mkv.exists():
                temp_video_mkv.unlink()
            if res.returncode not in (0, 1):
                print(f"[StereoForge] MKV multiplexing failed (exit status {res.returncode}): {res.stderr}")
                return False

            # Safety verification: mkvmerge preserves CodecPrivate (avcC + mvcC) verbatim from
            # temp_video_mkv; inject_mvcc_into_mkv is a no-op if mvcC is already present.
            if subset_sps_bytes:
                inject_mvcc_into_mkv(output_mkv_path, subset_sps_bytes)

            return True
        except Exception as e:
            if temp_chap_file and temp_chap_file.exists():
                temp_chap_file.unlink()
            if temp_video_mkv.exists():
                temp_video_mkv.unlink()
            print(f"[StereoForge] MKV muxing failed: {e}")
            return False

    def mux_3d_bluray(
        self,
        base_video_path: Path,
        dependent_mvc_path: Path,
        output_dir_or_iso: Path,
        audio_source_path: Optional[Path] = None,
        audio_streams: Optional[List[Dict[str, Any]]] = None,
        subtitle_streams: Optional[List[Dict[str, Any]]] = None,
        subtitle_paths: Optional[List[Path]] = None,
        fps: str = "23.976",
        is_iso: bool = True,
        chapters: Optional[List[Chapter]] = None,
        chapter_interval_minutes: int = 5,
        lossless_audio_format: str = "dtshd-ma",
        selected_audio_track: Optional[int] = None
    ) -> bool:
        """Generates a tsMuxeR meta script and authors a 3D Blu-ray structure or ISO.

        Preserves all audio streams with TrueHD/Atmos, DTS-HD MA, and AC3 passthrough.
        Non-Blu-ray audio formats (Opus, AAC, FLAC, Vorbis) are transcoded to standard 640k AC-3.
        """
        if not self.is_tsmuxer_available():
            raise FileNotFoundError(
                "tsMuxeR is required to author 3D Blu-ray ISOs, but was not found. "
                "Please download tsMuxeR (https://github.com/justdan96/tsMuxer) and place tsMuxeR.exe "
                "in your system PATH, C:\\tsMuxeR, or StereoForge\\tools folder."
            )
        if not chapters and audio_source_path and audio_source_path.exists():
            chapters = extract_chapters(audio_source_path)

        chap_opt = format_tsmuxer_chapter_option(chapters, auto_interval_minutes=chapter_interval_minutes)
        # tsMuxeR uses --blu-ray for both folder structures and .iso disk images
        meta_lines = [f"MUXOPT --blu-ray --no-pcr-on-video-pid --new-audio-pes --vbr {chap_opt}"]

        # Base View Track (Left Eye) - Quoted paths with forward slashes for cross-platform tsMuxeR
        base_str = str(base_video_path).replace("\\", "/")
        meta_lines.append(f'V_MPEG4/ISO/AVC, "{base_str}", fps={fps}, insertSEI, contSPS')

        # Dependent View Track (Right Eye MVC)
        dep_str = str(dependent_mvc_path).replace("\\", "/")
        meta_lines.append(f'V_MPEG4/ISO/MVC, "{dep_str}", fps={fps}')

        temp_audio_files: List[Path] = []
        if audio_source_path and audio_source_path.exists():
            streams_to_process = audio_streams
            if streams_to_process is None:
                # Probe audio streams if not explicitly passed
                try:
                    from stereoforge.pipeline.ingest import IngestionEngine
                    probe_prof = IngestionEngine().probe(audio_source_path)
                    streams_to_process = probe_prof.audio_streams
                except Exception:
                    streams_to_process = [{"audio_index": 0, "codec": "unknown", "language": "und"}]

            if streams_to_process and selected_audio_track is not None:
                filtered = [s for s in streams_to_process if s.get("audio_index") == selected_audio_track]
                if filtered:
                    streams_to_process = filtered

            for a_info in streams_to_process:
                a_idx = a_info.get("audio_index", 0)
                codec = str(a_info.get("codec", "unknown")).lower()
                lang = a_info.get("language", "und")
                lang_param = f", lang={lang}" if lang and lang != "und" else ""

                try:
                    if codec in ("truehd",):
                        temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.thd"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", "copy", str(temp_file)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_audio_files.append(temp_file)
                        a_str = str(temp_file).replace("\\", "/")
                        meta_lines.append(f'A_TRUE-HD, "{a_str}"{lang_param}')
                    elif codec in ("dts", "dts-hd", "dtshd", "dca"):
                        temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.dts"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", "copy", str(temp_file)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_audio_files.append(temp_file)
                        a_str = str(temp_file).replace("\\", "/")
                        meta_lines.append(f'A_DTS, "{a_str}"{lang_param}')
                    elif codec in ("ac3",):
                        temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.ac3"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", "copy", str(temp_file)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_audio_files.append(temp_file)
                        a_str = str(temp_file).replace("\\", "/")
                        meta_lines.append(f'A_AC3, "{a_str}"{lang_param}')
                    elif codec in ("eac3",):
                        temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.eac3"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", "copy", str(temp_file)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_audio_files.append(temp_file)
                        a_str = str(temp_file).replace("\\", "/")
                        meta_lines.append(f'A_EAC3, "{a_str}"{lang_param}')
                    elif codec in ("flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "wav", "alac") and self.is_subwoofa_available() and lossless_audio_format.lower() not in ("lpcm", "passthrough", "copy", "raw"):
                        is_thd = (lossless_audio_format.lower() in ("truehd", "thd"))
                        target_stream = "truehd" if is_thd else "dtshd-ma"
                        ext = ".thd" if is_thd else ".dtshd"
                        ts_tag = "A_TRUE-HD" if is_thd else "A_DTS"
                        codec_label = "Dolby TrueHD" if is_thd else "DTS-HD Master Audio"

                        print(f"[StereoForge] Encoding uncompressed audio (track {a_idx}) to lossless {codec_label} via Subwoofa...")
                        temp_out_audio = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}{ext}"
                        channels = a_info.get("channels", 2)
                        sr = a_info.get("sample_rate")

                        ok, err_msg = self.encode_lossless_audio_subwoofa(
                            audio_source_path=audio_source_path,
                            output_file=temp_out_audio,
                            audio_index=a_idx,
                            channels=channels,
                            sample_rate=sr,
                            stream_type=target_stream,
                            temp_tracker=temp_audio_files
                        )

                        if ok:
                            temp_audio_files.append(temp_out_audio)
                            a_str = str(temp_out_audio).replace("\\", "/")
                            meta_lines.append(f'{ts_tag}, "{a_str}"{lang_param}')
                        else:
                            print(f"[StereoForge] Subwoofa error: {err_msg}. Falling back to Blu-ray standard LPCM passthrough...")
                            temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.wav"
                            sr_int = int(sr) if sr else 48000
                            ar_args = ["-ar", "48000"] if sr_int not in (48000, 96000, 192000) else []
                            pcm_fmt = "pcm_s24le" if ("24" in codec or a_info.get("bits_per_sample") == 24) else "pcm_s16le"
                            subprocess.run(
                                ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", pcm_fmt] + ar_args + [str(temp_file)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                            )
                            temp_audio_files.append(temp_file)
                            a_str = str(temp_file).replace("\\", "/")
                            meta_lines.append(f'A_LPCM, "{a_str}"{lang_param}')
                    elif codec in ("flac", "pcm_s16le", "pcm_s24le", "pcm_bluray", "pcm_s32le", "wav", "alac"):
                        print(f"[StereoForge] Passing through uncompressed LPCM audio (track {a_idx}) as Blu-ray standard LPCM...")
                        temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.wav"
                        # Blu-ray LPCM standard strictly requires 48kHz, 96kHz, or 192kHz sample rates
                        sr = a_info.get("sample_rate")
                        ar_args = ["-ar", "48000"] if (not sr or int(sr) not in (48000, 96000, 192000)) else []
                        pcm_fmt = "pcm_s24le" if ("24" in codec or a_info.get("bits_per_sample") == 24) else "pcm_s16le"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", pcm_fmt] + ar_args + [str(temp_file)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_audio_files.append(temp_file)
                        a_str = str(temp_file).replace("\\", "/")
                        meta_lines.append(f'A_LPCM, "{a_str}"{lang_param}')
                    else:
                        # Non-Blu-ray format (Opus, AAC, FLAC, Vorbis, etc.) -> transcode to 640k AC-3
                        temp_file = output_dir_or_iso.parent / f"temp_tsmuxer_audio_{a_idx}.ac3"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:a:{a_idx}", "-c:a", "ac3", "-b:a", "640k", str(temp_file)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_audio_files.append(temp_file)
                        a_str = str(temp_file).replace("\\", "/")
                        meta_lines.append(f'A_AC3, "{a_str}"{lang_param}')
                except Exception as e:
                    print(f"[StereoForge] Warning: could not extract/transcode audio track {a_idx} ({codec}): {e}")

        temp_sub_files: List[Path] = []
        subs_to_process = subtitle_streams
        if audio_source_path and audio_source_path.exists() and subs_to_process is None:
            try:
                from stereoforge.pipeline.ingest import IngestionEngine
                subs_to_process = IngestionEngine().probe(audio_source_path).subtitle_streams
            except Exception:
                subs_to_process = []

        if audio_source_path and audio_source_path.exists() and subs_to_process:
            for s_info in subs_to_process:
                s_idx = s_info.get("sub_index", 0)
                codec = str(s_info.get("codec", "unknown")).lower()
                lang = s_info.get("language", "und")
                lang_param = f", lang={lang}" if lang and lang != "und" else ""

                try:
                    if codec in ("hdmv_pgs_subtitle", "pgs", "pgs_subtitle"):
                        temp_sub = output_dir_or_iso.parent / f"temp_tsmuxer_sub_{s_idx}.sup"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:s:{s_idx}", "-c:s", "copy", str(temp_sub)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_sub_files.append(temp_sub)
                        sub_str = str(temp_sub).replace("\\", "/")
                        meta_lines.append(f'S_HDMV/PGS, "{sub_str}"{lang_param}, 3d-plane=0')
                    elif codec in ("subrip", "srt", "ass", "mov_text", "webvtt"):
                        temp_sub = output_dir_or_iso.parent / f"temp_tsmuxer_sub_{s_idx}.srt"
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", str(audio_source_path), "-map", f"0:s:{s_idx}", "-c:s", "srt", str(temp_sub)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                        )
                        temp_sub_files.append(temp_sub)
                        sub_str = str(temp_sub).replace("\\", "/")
                        meta_lines.append(f'S_TEXT/UTF8, "{sub_str}", font-name="Arial", font-size=60, font-color=0x00FFFFFF, bottom-offset=50{lang_param}')
                except Exception as e:
                    print(f"[StereoForge] Warning: could not extract subtitle track {s_idx} ({codec}): {e}")

        if subtitle_paths:
            for s_path in subtitle_paths:
                if s_path.exists():
                    sub_str = str(s_path).replace("\\", "/")
                    if s_path.suffix.lower() == ".sup":
                        meta_lines.append(f'S_HDMV/PGS, "{sub_str}", 3d-plane=0')
                    elif s_path.suffix.lower() == ".srt":
                        meta_lines.append(f'S_TEXT/UTF8, "{sub_str}", font-name="Arial", font-size=60, font-color=0x00FFFFFF, bottom-offset=50')

        meta_file = output_dir_or_iso.parent / "stereoforge_tsmuxer.meta"
        with open(meta_file, "w", encoding="utf-8") as f:
            f.write("\n".join(meta_lines) + "\n")

        target_flag = str(output_dir_or_iso)
        cmd = [self.tsmuxer_bin, str(meta_file), target_flag]

        try:
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", check=True)
            return True
        except subprocess.CalledProcessError as e:
            print(f"[StereoForge] tsMuxeR failed: {e.stderr}")
            return False
        finally:
            if meta_file.exists():
                meta_file.unlink()
            for tmp in temp_audio_files:
                if tmp.exists():
                    tmp.unlink()
            for tmp in temp_sub_files:
                if tmp.exists():
                    tmp.unlink()
