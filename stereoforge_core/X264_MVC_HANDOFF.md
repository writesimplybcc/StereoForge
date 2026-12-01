# StereoForge Handoff: Building the Real `x264-mvc` Inter-View Engine

> **For the next Antigravity session on the build PC**  
> **Date:** 2026-12-01  
> **Repo State:** `main` @ `fb92e8e` (clean working tree, 43/43 unit tests passing, 100% `edge264mvc` decode verified)

---

## 1. Current State of the Codebase

As of commit `fb92e8e`, StereoForge produces **100% ITU-T H.264 Annex H compliant single-track 3D MVC MKV & 3D Blu-ray ISO files** that decode cleanly in `edge264mvc` / VLC4MVC at 24fps, 30fps, and 60fps:

- **Fixed Bug A (GOP/POC lock):** `stereoforge/pipeline/pass1_base.py` (`get_h264_encoder_options`) enforces deterministic locked GOP & B-frame cadence (`-bf 2`, `-b_ref_mode disabled`, `-rc-lookahead 0`, `-no-scenecut 1`, `-strict_gop 1`, `-forced-idr 1` on NVENC; `b-adapt=0:scenecut=0:bframes=2:b-pyramid=none:open-gop=0` on libx264) across both passes.
- **Fixed Bug B (MKV half-frame AU shift + Prefix NAL 14):** `stereoforge/pipeline/muxer.py` (`build_mvc_video_mkv`) streams Base + Dependent AUs into a temporary Matroska video-only `.mkv` (4-byte AVCC NALs, `avcC + mvcC`, exact closed-GOP unwrapped POC display timestamps, 4-byte Annex H `NAL 14` Prefix NALs) before handing it to `mkvmerge`. **Never revert to feeding raw Annex B `.264` containing `NAL 20` directly into `mkvmerge`**, because `mkvmerge`'s `avc_es_parser` does not recognize `NAL 20` as a VCL slice and will always flush Block `N` early, shifting `NAL 20` into Block `N+1`.
- **Fixed Bug C (SPS vs Subset SPS parity):** `MVCSubsetSPS.from_base_sps()` in `stereoforge/core/mvc_syntax.py` derives `NAL 15` (Stereo High `128`) directly from the encoder's actual High-profile `NAL 7`, preserving `log2_max_frame_num`, `log2_max_poc_lsb`, `max_num_ref_frames`, cropping, and VUI bit-for-bit plus `additional_extension2_flag = 0`.
- **Fixed Bug D (Dynamic Level 4.1 / 4.2 / 5.1):** Enforced everywhere (Base SPS, Subset SPS, `mvcC`, and `stereoforge_core/src/stereoforge_mvc.c`).

### Why `stereoforge_core` Is Currently Bypassed

The existing C code in `stereoforge_core/src/inter_view_encoder.c` (`0.1.0-alpha`) was only a **prototype stub** (written before `x264` was ever forked). It has **no DCT, no quantization, no pixel residuals (`cbp = 0`), no chroma planes, no CABAC, no B-frames, and an incomplete slice header**. Decoding its `NAL 20` output in `edge264mvc` resulted in **100% concealed Right Eye frames** (black screens or cloned Left Eye).

Because of this, `DependentViewEncoder.encode()` in `stereoforge/pipeline/pass2_dependent.py` currently encodes Pass 2 with the same real H.264 encoder as Pass 1 (`h264_nvenc` / `libx264`) and wraps it into Annex H `NAL 15` + `NAL 20`. That produces real, full-resolution 1080p 3D with 0% concealment, **but uses temporal prediction only (not inter-view prediction from the Left Eye)**.

---

## 2. Objective: Implement True Inter-View MVC via a Real `x264` Fork

The user explicitly requested **Option 2** (forking and patching upstream `x264`, avoiding Intel-only FRIM/Media SDK) to achieve **genuine H.264 Annex H inter-view prediction** (30–50% Dependent View bitrate savings with full 1080p CABAC/DCT/chroma visual quality).

### Target Architecture

Keep **Pass 1 (Base View / Left Eye)** fast on GPU (`h264_nvenc`, or `libx264` fallback), and run **Pass 2 (Dependent View / Right Eye)** through our patched **`libx264-mvc`** compiled into `stereoforge_core/bin/stereoforge_mvc.dll` (and `.so`/`.dylib` on Linux/macOS):

1. **Vendor Upstream `x264`:**
   - Clone/vendor upstream `https://code.videolan.org/videolan/x264.git` into `stereoforge_core/subprojects/x264` (keep our patches cleanly tracked as git commits or `.patch` files under `stereoforge_core/patches/`).
   - Build with full AVX2/SSE assembly (`nasm` + MSVC or `mingw-w64`, statically linked so `stereoforge_mvc.dll` has zero external runtime DLL dependencies).

2. **Required Surgical Patches in `x264` (Annex H Stereo High Profile):**
   - **Exact GOP / POC / SPS Parameter Lock to Pass 1:**
     - Parse Pass 1's Base SPS (`log2_max_frame_num`, `log2_max_poc_lsb`, `level_idc`, `width`, `height`, `fps`) and pass those exact values into `x264_param_t` so Subset SPS (`NAL 15`) matches Base SPS (`NAL 7`) bit-for-bit on `log2_max_frame_num`, `log2_max_poc_lsb`, and `level_idc` (`4.1` for ≤30fps, `4.2` for 50/60fps, `5.1` for >60fps).
     - Lock `b-adapt=0`, `scenecut=0`, `b-pyramid=none`, `open-gop=0`, `bframes=2`, `keyint=gop`, `min-keyint=gop` (matching Pass 1's exact `(slice_type, frame_num, poc, idr_pic_id)` on every frame!).
     - **CRITICAL:** Force `i_direct_mv_pred = X264_DIRECT_PRED_SPATIAL` (`direct=spatial`). Never allow `temporal` direct mode when an inter-view reference is present (same POC as current frame causes `td == 0` division-by-zero / invalid MV scaling under Annex H).
   - **Independent `pps_id = 1` for Dependent View (`encoder/set.c`):**
     - Pass 1 (e.g. `h264_nvenc`) emits `pps_id = 0` referencing Base SPS `sps_id = 0`.
     - Have `x264-mvc` emit `pps_id = 1` referencing Subset SPS `sps_id = 0` (in H.264 Annex H, `NAL 20` resolves `sps_id = 0` against the Subset SPS table while `NAL 1/5` resolves `sps_id = 0` against the Base SPS table).
     - This lets Pass 1 run on NVENC and Pass 2 run on `x264-mvc` with **zero PPS conflicts** (different CABAC init / `pic_init_qp_minus26` / `chroma_qp_index_offset` / `8x8dct` / `weighted_pred` all work cleanly!).
     - Update `_build_avcc_mvcc_codec_private()` and `_compose_au_nals()` in `stereoforge/pipeline/muxer.py` to carry both `PPS[0]` and `PPS[1]` in `mvcC` and emit `PPS[1]` (`NAL 8` with `pps_id=1`) alongside `Subset SPS (NAL 15)` before VCL slices on keyframes.
   - **Subset SPS (`NAL 15`) Emission (`encoder/set.c`):**
     - Emit `NAL 15` (`0x6F`) with `profile_idc = 128` (Stereo High), exact `level_idc`, and `seq_parameter_set_mvc_extension()`:
       - `bit_equal_to_one = 1`
       - `num_views_minus1 = 1`, `view_id[0] = 0`, `view_id[1] = 1`
       - `num_anchor_refs_l0[1] = 1` (`view 0`), `num_anchor_refs_l1[1] = 0`
       - `num_non_anchor_refs_l0[1] = 1` (`view 0`), `num_non_anchor_refs_l1[1] = 1` (`view 0`) (or `0` for L1 if only injected in L0)
       - `num_level_values_signalled_minus1 = 0`, `level_idc` = exact SPS `level_idc`, single op point targeting views `[0, 1]`
       - `mvc_vui_parameters_present_flag = 0`
       - **`additional_extension2_flag = 0`** (required for strict `rbsp_end(&gb, 1)` compliance!)
       - `rbsp_trailing_bits()`
   - **Reconstructed Left Eye Reference Injection (`encoder/encoder.c`):**
     - Pass 2 decodes `base_left.264` via FFmpeg to raw YUV420p (**display order**) so the encoder receives the **exact reconstructed pixels** that the decoder will hold in its DPB (avoiding drift!).
     - Store the matching-POC Left Eye YUV420p in a dedicated `x264_frame_t *fref_interview` (and run `x264_frame_expand_border()` + `x264_frame_filter()` to build the half-pel/quarter-pel luma planes + chroma borders!).
     - **Anchor / Keyframes (when Base View is IDR):** Code View 1 as an **inter-view P-slice** (`anchor_pic_flag = 1`, `non_idr_flag = 0`, `idr_pic_id` written in slice header!) with `RefPicList0 = [fref_interview]` and `RPLM` (`modification_of_pic_nums_idc = 4`, `abs_diff_view_idx_minus1 = 0`, end `3`). This cuts keyframe size by 50–70%!
     - **Non-Anchor P and B Slices:** Append `fref_interview` at the end of `h->fref[0]` (and `h->fref[1]` if enabled) — matching H.264 Annex H.8.2.1 initial reference list construction (where temporal short-term refs come first, and the inter-view ref from View 0 is appended after them). Verify `dec_ref_pic_marking()` does NOT count `fref_interview` as a temporal DPB slot!
     - Ensure `max_num_ref_frames` / `num_ref_idx_l0_active_minus1` accounts for the extra inter-view reference slot.
   - **NAL 20 Slice Header & Extension (`encoder/encoder.c` / `common/bitstream.c`):**
     - Emit `NAL 20` (`(nal_ref_idc << 5) | 20`) + 3-byte `nal_unit_header_mvc_extension()`:
       - `svc_extension_flag = 0`
       - `non_idr_flag = 0` for anchor (Base IDR), `1` otherwise
       - `priority_id = 0`
       - `view_id = 1`
       - `temporal_id = 0`
       - `anchor_pic_flag = 1` for anchor, `0` otherwise
       - `inter_view_flag = 1`
       - `reserved_one_bit = 1`
     - In `muxer.py` `_compose_au_nals()`, set `inter_view_flag = True` on Base View's 4-byte `NAL 14` Prefix NALs when View 1 uses inter-view prediction!

3. **C API & Python Integration:**
   - Update `stereoforge_core/include/stereoforge_mvc.h`, `stereoforge_core/src/stereoforge_mvc.c`, and `stereoforge_core/python/native_bridge.py` to accept full **YUV420p (`y_plane`, `u_plane`, `v_plane`)** for both `right_frame` and `left_recon_frame`, plus Base SPS parameters (`log2_max_frame_num`, `log2_max_poc_lsb`, `level_idc`, `gop_size`, `bframes`).
   - Re-enable `_encode_native_mvc()` inside `DependentViewEncoder.encode()` in `stereoforge/pipeline/pass2_dependent.py` when `use_native_mvc=True` and `NativeMVCEngine.is_available()`.

---

## 3. Mandatory Verification Checklist Before Committing

Do **NOT** consider the `x264-mvc` integration complete until ALL of the following pass:

1. **Unit Tests:** `python -m pytest tests/` — all tests green (add unit tests for `pps_id=1` in `mvcC` and native `x264-mvc` frame encode).
2. **`edge264mvc` Decode Verification (24fps NVENC+x264mvc AND 60fps NVENC+x264mvc):**
   - `paired == total` (**100.0%** stereoscopic pairing)
   - `concealed_v0 == 0` AND `concealed_v1 == 0` (**0%** concealment)
   - `backwards_pts == 0`, `view_pts_mismatch == 0`, `corrupt == 0`, `unsup == 0`
3. **Pixel Quality Verification (PSNR/SSIM):**
   - Compare `edge264mvc`-decoded View 1 YUV against the ground-truth Right Eye source YUV — verify **PSNR >= 38–42 dB** (proving genuine sharp stereoscopic pixels, no motion-vector drift, no chroma corruption, no color shift, and real 3D disparity vs View 0!).
4. **Compression Efficiency Verification:**
   - Verify Dependent View (`x264-mvc` with inter-view ref) achieves **25–50% smaller bitrate** than temporal-only `libx264` at the same CRF/PSNR on real 3D footage (e.g. *Big Buck Bunny*, *Elephant's Dream*, or *Illusion SBS*).
5. **Container & Blu-ray Verification:**
   - Confirm `mkvmerge -J` shows `stereo_mode: 13`, `avcC + mvcC` with matching Level (`4.1` at ≤30fps, `4.2` at 60fps), and zero half-frame shift in SimpleBlocks.
   - Test `tsMuxeR` 3D Blu-ray ISO authoring with `base_left.264` + `dependent_right.mvc` (23.976fps).
