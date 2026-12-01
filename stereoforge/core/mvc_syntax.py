"""H.264 MVC (Annex H) Bitstream Syntax Definitions.

Implements:
- NAL Unit Types (NAL 14 Prefix, NAL 15 Subset SPS, NAL 20 Coded Slice Extension)
- BitstreamWriter & BitstreamReader with Exp-Golomb ue(v), se(v), and raw bit operations
- Annex H Subset Sequence Parameter Set (Subset SPS) generator
- Annex H Prefix NAL (NAL 14) generator
- MVC extension headers and view identifiers
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Optional


# Standard H.264 NAL Unit Types
NAL_NON_IDR_SLICE = 1
NAL_DPA = 2
NAL_DPB = 3
NAL_DPC = 4
NAL_IDR_SLICE = 5
NAL_SEI = 6
NAL_SPS = 7
NAL_PPS = 8
NAL_AUD = 9
NAL_FILLER = 12

# Annex H MVC NAL Unit Types
NAL_PREFIX = 14          # Prefix NAL unit before base view slices
NAL_SUBSET_SPS = 15      # Subset Sequence Parameter Set
NAL_SLICE_EXT = 20       # Coded slice extension (Dependent View slices)


class BitstreamWriter:
    """Bit-level writer supporting Exp-Golomb ue(v), se(v), and raw bits u(n)."""

    def __init__(self):
        self._bytes = bytearray()
        self._current_byte = 0
        self._bit_pos = 0

    def write_bit(self, bit: int) -> None:
        self._current_byte = (self._current_byte << 1) | (1 if bit else 0)
        self._bit_pos += 1
        if self._bit_pos == 8:
            self._bytes.append(self._current_byte)
            self._current_byte = 0
            self._bit_pos = 0

    def write_bits(self, val: int, num_bits: int) -> None:
        for i in range(num_bits - 1, -1, -1):
            self.write_bit((val >> i) & 1)

    def write_ue(self, val: int) -> None:
        """Writes unsigned Exp-Golomb integer ue(v)."""
        x = val + 1
        leading_zeros = x.bit_length() - 1
        for _ in range(leading_zeros):
            self.write_bit(0)
        self.write_bits(x, leading_zeros + 1)

    def write_se(self, val: int) -> None:
        """Writes signed Exp-Golomb integer se(v)."""
        if val <= 0:
            self.write_ue(-2 * val)
        else:
            self.write_ue(2 * val - 1)

    def write_trailing_bits(self) -> None:
        """Writes rbsp_trailing_bits (1 bit followed by 0-pad to byte boundary)."""
        self.write_bit(1)
        while self._bit_pos != 0:
            self.write_bit(0)

    def get_rbsp(self) -> bytes:
        data = bytearray(self._bytes)
        if self._bit_pos > 0:
            data.append(self._current_byte << (8 - self._bit_pos))
        return bytes(data)

    def get_ebsp(self) -> bytes:
        """Applies Annex B emulation prevention bytes (0x03)."""
        rbsp = self.get_rbsp()
        ebsp = bytearray()
        zeros = 0
        for b in rbsp:
            if zeros == 2 and b in (0x00, 0x01, 0x02, 0x03):
                ebsp.append(0x03)
                zeros = 0
            ebsp.append(b)
            if b == 0x00:
                zeros += 1
            else:
                zeros = 0
        return bytes(ebsp)


class BitstreamReader:
    """Bit-level reader supporting Exp-Golomb ue(v), se(v), and raw bits u(n)."""

    def __init__(self, data: bytes):
        # Remove emulation prevention bytes
        rbsp = bytearray()
        i = 0
        n = len(data)
        while i < n:
            if i + 2 < n and data[i] == 0 and data[i + 1] == 0 and data[i + 2] == 3:
                rbsp.append(data[i])
                rbsp.append(data[i + 1])
                i += 3
            else:
                rbsp.append(data[i])
                i += 1
        self._data = bytes(rbsp)
        self._byte_pos = 0
        self._bit_pos = 0

    def read_bit(self) -> int:
        if self._byte_pos >= len(self._data):
            return 0
        byte = self._data[self._byte_pos]
        bit = (byte >> (7 - self._bit_pos)) & 1
        self._bit_pos += 1
        if self._bit_pos == 8:
            self._byte_pos += 1
            self._bit_pos = 0
        return bit

    def read_bits(self, num_bits: int) -> int:
        val = 0
        for _ in range(num_bits):
            val = (val << 1) | self.read_bit()
        return val

    def read_ue(self) -> int:
        leading_zeros = 0
        while self.read_bit() == 0 and leading_zeros < 32:
            leading_zeros += 1
        if leading_zeros == 0:
            return 0
        info = self.read_bits(leading_zeros)
        return (1 << leading_zeros) - 1 + info

    def read_se(self) -> int:
        code_num = self.read_ue()
        val = (code_num + 1) // 2
        return val if (code_num % 2 == 1) else -val


@dataclass
class MVCViewInfo:
    view_id: int               # 0 = Base view (Left), 1 = Dependent view (Right)
    is_base_view: bool = False
    inter_view_flag: bool = True
    anchor_pic_flag: bool = False  # True for IDR/Anchor frames
    priority_id: int = 0
    temporal_id: int = 0


class MVCBitstreamHeader:
    """Helper for generating 3-byte MVC NAL Unit Header Extensions (Annex H.7.3.1.1)."""

    @staticmethod
    def pack_nal_header_extension(
        view: MVCViewInfo,
        non_idr_flag: bool = True
    ) -> bytes:
        """Packs the 3-byte nal_unit_header_mvc_extension()."""
        # Byte 0: [svc_ext: 0][non_idr: 1][priority_id: 6 bits]
        b0 = ((1 if non_idr_flag else 0) << 6) | (view.priority_id & 0x3F)

        # Byte 1: view_id high 8 bits
        b1 = (view.view_id >> 2) & 0xFF

        # Byte 2: [view_id low 2 bits][temporal_id: 3 bits][anchor: 1 bit][inter_view: 1 bit][reserved: 1 bit]
        b2 = (
            ((view.view_id & 0x03) << 6)
            | ((view.temporal_id & 0x07) << 3)
            | ((1 if view.anchor_pic_flag else 0) << 2)
            | ((1 if view.inter_view_flag else 0) << 1)
            | 0x01
        )

        return bytes([b0, b1, b2])

    @staticmethod
    def unpack_nal_header_extension(data: bytes) -> MVCViewInfo:
        """Parses a 3-byte MVC NAL header extension."""
        if len(data) < 3:
            raise ValueError("MVC header extension requires 3 bytes")

        b0, b1, b2 = data[0], data[1], data[2]
        priority_id = b0 & 0x3F
        view_id = ((b1 & 0xFF) << 2) | ((b2 >> 6) & 0x03)
        temporal_id = (b2 >> 3) & 0x07
        anchor_pic_flag = bool((b2 >> 2) & 0x01)
        inter_view_flag = bool((b2 >> 1) & 0x01)

        return MVCViewInfo(
            view_id=view_id,
            is_base_view=(view_id == 0),
            inter_view_flag=inter_view_flag,
            anchor_pic_flag=anchor_pic_flag,
            priority_id=priority_id,
            temporal_id=temporal_id
        )


class MVCSubsetSPS:
    """Annex H.7.3.2.1.4: Subset Sequence Parameter Set (NAL Unit Type 15).

    Generates the compliant Subset SPS declaring stereoscopic view dependency
    (View 1 referencing View 0) for hardware 3D Blu-ray decoders and tsMuxeR.
    """

    @staticmethod
    def generate(
        width: int = 1920,
        height: int = 1080,
        sps_id: int = 0,
        level_idc: int = 41,  # Level 4.1 (Blu-ray 3D standard)
        view_id_base: int = 0,
        view_id_dep: int = 1
    ) -> bytes:
        """Synthesizes a complete Annex B Subset SPS NAL unit (including 4-byte start code)."""
        width_mbs = (width + 15) // 16
        height_mbs = (height + 15) // 16
        crop_bottom = (height_mbs * 16 - height) // 2

        w = BitstreamWriter()

        # profile_idc: Stereo High Profile (128)
        w.write_bits(128, 8)
        # constraint_set flags: constraint_set1_flag = 1
        w.write_bit(0)
        w.write_bit(1)
        w.write_bit(0)
        w.write_bit(0)
        w.write_bit(0)
        w.write_bit(0)
        w.write_bits(0, 2)    # reserved_zero_2bits
        w.write_bits(level_idc, 8)
        w.write_ue(sps_id)

        # High profile fields
        w.write_ue(1)         # chroma_format_idc (1 = 4:2:0)
        w.write_ue(0)         # bit_depth_luma_minus8 (8-bit)
        w.write_ue(0)         # bit_depth_chroma_minus8 (8-bit)
        w.write_bit(0)        # qpprime_y_zero_transform_bypass_flag
        w.write_bit(0)        # seq_scaling_matrix_present_flag

        w.write_ue(0)         # log2_max_frame_num_minus4
        w.write_ue(0)         # pic_order_cnt_type
        w.write_ue(2)         # log2_max_pic_order_cnt_lsb_minus4
        w.write_ue(4)         # max_num_ref_frames
        w.write_bit(0)        # gaps_in_frame_num_value_allowed_flag
        w.write_ue(width_mbs - 1)
        w.write_ue(height_mbs - 1)
        w.write_bit(1)        # frame_mbs_only_flag (progressive)
        w.write_bit(1)        # direct_8x8_inference_flag

        if crop_bottom > 0:
            w.write_bit(1)    # frame_cropping_flag
            w.write_ue(0)     # crop left
            w.write_ue(0)     # crop right
            w.write_ue(0)     # crop top
            w.write_ue(crop_bottom)
        else:
            w.write_bit(0)

        w.write_bit(0)        # vui_parameters_present_flag

        # seq_parameter_set_mvc_extension()
        w.write_bit(1)        # bit_equal_to_one
        w.write_ue(1)         # num_views_minus1 = 1 (2 views)
        w.write_ue(view_id_base)  # view_id[0]
        w.write_ue(view_id_dep)   # view_id[1]

        # Anchor references for view 1: references view 0
        w.write_ue(1)         # num_anchor_refs_l0[1] = 1
        w.write_ue(view_id_base)  # anchor_ref_l0[1][0] = view 0
        w.write_ue(0)         # num_anchor_refs_l1[1] = 0

        # Non-anchor references for view 1: references view 0
        w.write_ue(1)         # num_non_anchor_refs_l0[1] = 1
        w.write_ue(view_id_base)  # non_anchor_ref_l0[1][0] = view 0
        w.write_ue(0)         # num_non_anchor_refs_l1[1] = 0

        # Level values
        w.write_ue(0)         # num_level_values_signalled_minus1 = 0
        w.write_bits(level_idc, 8)
        w.write_ue(0)         # num_applicable_ops_minus1 = 0
        w.write_bits(0, 3)    # applicable_op_temporal_id = 0
        w.write_ue(1)         # applicable_op_num_target_views_minus1 = 1
        w.write_ue(view_id_base)
        w.write_ue(view_id_dep)
        w.write_ue(1)         # applicable_op_num_views_minus1 = 1

        w.write_bit(0)        # mvc_vui_parameters_present_flag
        w.write_bit(0)        # additional_extension2_flag
        w.write_trailing_bits()

        nal_header = bytes([(3 << 5) | NAL_SUBSET_SPS])  # nal_ref_idc = 3, nal_type = 15
        return b"\x00\x00\x00\x01" + nal_header + w.get_ebsp()

    @staticmethod
    def from_base_sps(
        sps_nal: bytes,
        view_id_base: int = 0,
        view_id_dep: int = 1,
        inter_view_refs: bool = False,
        include_start_code: bool = True
    ) -> bytes:
        """Derives a bit-matched Annex H Subset SPS (NAL 15) directly from a High-profile SPS (NAL 7).

        Copies every seq_parameter_set_data() field verbatim from the encoder's actual SPS
        (level_idc, sps_id, log2_max_frame_num, pic_order_cnt_type, log2_max_pic_order_cnt_lsb,
        max_num_ref_frames, resolution, cropping, VUI) while changing profile_idc to 128
        (Stereo High Profile) and appending seq_parameter_set_mvc_extension().
        """
        if sps_nal.startswith(b"\x00\x00\x00\x01"):
            raw = sps_nal[4:]
        elif sps_nal.startswith(b"\x00\x00\x01"):
            raw = sps_nal[3:]
        else:
            raw = sps_nal

        if len(raw) < 4:
            return MVCSubsetSPS.generate()

        # Strip emulation prevention bytes (0x03 after 0x00 0x00) to obtain pure RBSP
        ebsp = raw[1:]
        rbsp = bytearray()
        i = 0
        n = len(ebsp)
        while i < n:
            if i + 2 < n and ebsp[i] == 0 and ebsp[i + 1] == 0 and ebsp[i + 2] == 3:
                rbsp.append(0)
                rbsp.append(0)
                i += 3
            else:
                rbsp.append(ebsp[i])
                i += 1

        if len(rbsp) < 4:
            return MVCSubsetSPS.generate()

        # Only High-profile-compatible SPS (100, 110, 118, 122, 128, 244) shares identical
        # syntax layout with Stereo High Profile (128).
        src_profile = rbsp[0]
        if src_profile not in (100, 110, 118, 122, 128, 244):
            level_idc = rbsp[2] if len(rbsp) >= 3 else 41
            res = MVCSubsetSPS.generate(level_idc=level_idc, view_id_base=view_id_base, view_id_dep=view_id_dep)
            return res if include_start_code else res[4:]

        # Locate rbsp_stop_one_bit (the last set bit in rbsp)
        last_nz = len(rbsp) - 1
        while last_nz >= 0 and rbsp[last_nz] == 0:
            last_nz -= 1
        if last_nz < 3:
            return MVCSubsetSPS.generate()

        last_byte = rbsp[last_nz]
        lsb = (last_byte & -last_byte).bit_length() - 1
        total_payload_bits = last_nz * 8 + (7 - lsb)

        level_idc = rbsp[2]

        w = BitstreamWriter()
        # profile_idc = 128 (Stereo High Profile)
        w.write_bits(128, 8)
        # Copy all remaining seq_parameter_set_data() bits verbatim (constraint flags,
        # level_idc, sps_id, chroma_format_idc, log2_max_frame_num, poc, max_ref, VUI...)
        for bit_idx in range(8, total_payload_bits):
            byte_i = bit_idx >> 3
            bit_in_byte = 7 - (bit_idx & 7)
            w.write_bit((rbsp[byte_i] >> bit_in_byte) & 1)

        # seq_parameter_set_mvc_extension()
        w.write_bit(1)            # bit_equal_to_one
        w.write_ue(1)             # num_views_minus1 = 1 (2 views)
        w.write_ue(view_id_base)  # view_id[0]
        w.write_ue(view_id_dep)   # view_id[1]

        if inter_view_refs:
            w.write_ue(1)
            w.write_ue(view_id_base)
            w.write_ue(0)
            w.write_ue(1)
            w.write_ue(view_id_base)
            w.write_ue(0)
        else:
            w.write_ue(0)         # num_anchor_refs_l0[1]
            w.write_ue(0)         # num_anchor_refs_l1[1]
            w.write_ue(0)         # num_non_anchor_refs_l0[1]
            w.write_ue(0)         # num_non_anchor_refs_l1[1]

        # Level values signalled (strictly matching base SPS level_idc)
        w.write_ue(0)             # num_level_values_signalled_minus1 = 0
        w.write_bits(level_idc, 8)
        w.write_ue(0)             # num_applicable_ops_minus1 = 0
        w.write_bits(0, 3)        # applicable_op_temporal_id = 0
        w.write_ue(1)             # applicable_op_num_target_views_minus1 = 1
        w.write_ue(view_id_base)
        w.write_ue(view_id_dep)
        w.write_ue(1)             # applicable_op_num_views_minus1 = 1

        w.write_bit(0)            # mvc_vui_parameters_present_flag
        w.write_bit(0)            # additional_extension2_flag
        w.write_trailing_bits()

        nal_header = bytes([(3 << 5) | NAL_SUBSET_SPS])
        out = nal_header + w.get_ebsp()
        return (b"\x00\x00\x00\x01" + out) if include_start_code else out


def parse_sps_params(sps_nal: bytes) -> Optional[Dict[str, Any]]:
    """Parses core syntax fields from an H.264 SPS (NAL 7) or Subset SPS (NAL 15)."""
    if sps_nal.startswith(b"\x00\x00\x00\x01"):
        raw = sps_nal[4:]
    elif sps_nal.startswith(b"\x00\x00\x01"):
        raw = sps_nal[3:]
    else:
        raw = sps_nal
    if len(raw) < 4:
        return None
    r = BitstreamReader(raw[1:])
    profile_idc = r.read_bits(8)
    constraint_flags = r.read_bits(8)
    level_idc = r.read_bits(8)
    sps_id = r.read_ue()
    if profile_idc in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma_format_idc = r.read_ue()
        if chroma_format_idc == 3:
            r.read_bit()
        r.read_ue()  # bit_depth_luma_minus8
        r.read_ue()  # bit_depth_chroma_minus8
        r.read_bit()  # qpprime_y_zero_transform_bypass_flag
        seq_scaling_matrix_present_flag = r.read_bit()
        if seq_scaling_matrix_present_flag:
            count = 8 if chroma_format_idc != 3 else 12
            for idx in range(count):
                if r.read_bit():
                    size = 16 if idx < 6 else 64
                    last_scale = 8
                    next_scale = 8
                    for _ in range(size):
                        if next_scale != 0:
                            delta = r.read_se()
                            next_scale = (last_scale + delta + 256) % 256
                        last_scale = last_scale if next_scale == 0 else next_scale
    log2_max_frame_num = r.read_ue() + 4
    poc_type = r.read_ue()
    log2_max_poc_lsb = 0
    if poc_type == 0:
        log2_max_poc_lsb = r.read_ue() + 4
    elif poc_type == 1:
        r.read_bit()
        r.read_se()
        r.read_se()
        num_ref_in_cycle = r.read_ue()
        for _ in range(num_ref_in_cycle):
            r.read_se()
    max_num_ref_frames = r.read_ue()
    r.read_bit()  # gaps_in_frame_num_value_allowed_flag
    width_mbs = r.read_ue() + 1
    height_map_mbs = r.read_ue() + 1
    frame_mbs_only = r.read_bit()
    if not frame_mbs_only:
        r.read_bit()
    r.read_bit()  # direct_8x8_inference_flag
    crop_l = crop_r = crop_t = crop_b = 0
    if r.read_bit():
        crop_l = r.read_ue()
        crop_r = r.read_ue()
        crop_t = r.read_ue()
        crop_b = r.read_ue()
    width = width_mbs * 16 - (crop_l + crop_r) * 2
    height = (2 - frame_mbs_only) * height_map_mbs * 16 - (crop_t + crop_b) * 2
    return {
        "profile_idc": profile_idc,
        "constraint_flags": constraint_flags,
        "level_idc": level_idc,
        "sps_id": sps_id,
        "log2_max_frame_num": log2_max_frame_num,
        "poc_type": poc_type,
        "log2_max_poc_lsb": log2_max_poc_lsb,
        "max_num_ref_frames": max_num_ref_frames,
        "frame_mbs_only": frame_mbs_only,
        "width": width,
        "height": height,
    }


def parse_slice_header_info(slice_nal: bytes, sps_info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Parses slice_type, frame_num, poc_lsb, and idr_pic_id from an AVC (1/5) or MVC (20) slice."""
    if slice_nal.startswith(b"\x00\x00\x00\x01"):
        raw = slice_nal[4:]
    elif slice_nal.startswith(b"\x00\x00\x01"):
        raw = slice_nal[3:]
    else:
        raw = slice_nal
    if not raw:
        return None
    nal_type = raw[0] & 0x1F
    nal_ref_idc = (raw[0] >> 5) & 0x03
    if nal_type == NAL_SLICE_EXT:
        if len(raw) < 5:
            return None
        is_idr = ((raw[1] >> 6) & 1) == 0
        off = 4
    elif nal_type in (NAL_NON_IDR_SLICE, NAL_IDR_SLICE):
        if len(raw) < 2:
            return None
        is_idr = (nal_type == NAL_IDR_SLICE)
        off = 1
    else:
        return None
    r = BitstreamReader(raw[off:])
    first_mb = r.read_ue()
    slice_type = r.read_ue()
    pps_id = r.read_ue()
    frame_num = r.read_bits(sps_info["log2_max_frame_num"])
    if not sps_info.get("frame_mbs_only", 1):
        field_pic = r.read_bit()
        if field_pic:
            r.read_bit()
    idr_pic_id = r.read_ue() if is_idr else None
    poc_lsb = r.read_bits(sps_info["log2_max_poc_lsb"]) if sps_info["poc_type"] == 0 else None
    return {
        "nal_type": nal_type,
        "nal_ref_idc": nal_ref_idc,
        "is_idr": is_idr,
        "first_mb": first_mb,
        "slice_type": slice_type % 5,
        "pps_id": pps_id,
        "frame_num": frame_num,
        "idr_pic_id": idr_pic_id,
        "poc_lsb": poc_lsb,
    }


class PrefixNAL:
    """Annex H.7.3.2.12: Prefix NAL Unit (NAL Unit Type 14).

    Precedes base view slices in an MVC bitstream to signal view metadata
    (view_id = 0) to MVC-aware players. Per ITU-T H.264 Annex H.7.3.2.12.1,
    when svc_extension_flag == 0 (MVC), prefix_nal_unit_rbsp() is empty
    (4 bytes total after the start code: 1-byte NAL header + 3-byte MVC ext).
    """

    @staticmethod
    def generate(
        priority_id: int = 0,
        temporal_id: int = 0,
        nal_ref_idc: int = 2,
        non_idr_flag: bool = True,
        anchor_pic_flag: bool = False,
        inter_view_flag: bool = False,
        include_start_code: bool = True
    ) -> bytes:
        view_info = MVCViewInfo(
            view_id=0,
            is_base_view=True,
            inter_view_flag=inter_view_flag,
            anchor_pic_flag=anchor_pic_flag,
            priority_id=priority_id,
            temporal_id=temporal_id
        )
        nal_header_ext = MVCBitstreamHeader.pack_nal_header_extension(view_info, non_idr_flag=non_idr_flag)
        nal_byte = ((nal_ref_idc & 0x03) << 5) | NAL_PREFIX
        raw = bytes([nal_byte]) + nal_header_ext
        return (b"\x00\x00\x00\x01" + raw) if include_start_code else raw
