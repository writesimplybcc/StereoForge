/**
 * @file stereoforge_mvc.h
 * @brief Public C API for StereoForge True Inter-View MVC Core Engine (x264-mvc).
 *
 * Implements genuine ITU-T H.264 Annex H Multiview Video Coding (Stereo High Profile 128):
 * - Full CABAC/DCT/8x8-transform/deblocking/chroma encoding via patched libx264-mvc.
 * - Reconstructed Base View (Left Eye) YUV420p inter-view reference injection into RefPicList0.
 * - Anchor Inter-View P-slices (non_idr_flag=0, anchor_pic_flag=1) & Non-Anchor P/B slices.
 * - Independent pps_id=1 referencing Subset SPS (NAL 15) for seamless NVENC+x264-mvc pairing.
 */

#ifndef STEREOFORGE_MVC_H
#define STEREOFORGE_MVC_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32) || defined(__CYGWIN__)
    #if defined(STEREOFORGE_EXPORTS)
        #define STEREOFORGE_API __declspec(dllexport)
    #else
        #define STEREOFORGE_API __declspec(dllimport)
    #endif
#else
    #if defined(__GNUC__) && __GNUC__ >= 4
        #define STEREOFORGE_API __attribute__((visibility("default")))
    #else
        #define STEREOFORGE_API
    #endif
#endif

/** NAL Unit Types */
#define STEREOFORGE_NAL_SLICE_NON_IDR  1
#define STEREOFORGE_NAL_SLICE_IDR      5
#define STEREOFORGE_NAL_SEI            6
#define STEREOFORGE_NAL_SPS            7
#define STEREOFORGE_NAL_PPS            8
#define STEREOFORGE_NAL_PREFIX        14
#define STEREOFORGE_NAL_SUBSET_SPS    15
#define STEREOFORGE_NAL_SLICE_EXT     20

/** Slice type hints for stereoforge_frame_t.slice_type_hint */
#define STEREOFORGE_SLICE_AUTO         0
#define STEREOFORGE_SLICE_IDR          1
#define STEREOFORGE_SLICE_P            2
#define STEREOFORGE_SLICE_B            3

/** Configuration for MVC encoder instance (zero-initialized fields use safe defaults) */
typedef struct {
    int width;
    int height;
    int fps_num;
    int fps_den;
    int bitrate_kbps;
    int gop_size;
    int strict_bluray;     /**< 1 = Enforce Blu-ray VBV buffer limits */
    int view_id_base;      /**< Default: 0 (Left Eye) */
    int view_id_dep;       /**< Default: 1 (Right Eye) */

    /* x264-mvc Annex H synchronization parameters (0 = safe default/auto) */
    int level_idc;          /**< Exact H.264 level_idc (41, 42, 51; 0 = auto from fps) */
    int log2_max_frame_num; /**< Base SPS log2_max_frame_num (4..16; 0 = auto) */
    int log2_max_poc_lsb;   /**< Base SPS log2_max_poc_lsb (4..16; 0 = auto) */
    int poc_type_mode;      /**< 0 = auto, 1 = force poc_type 0, 2 = force poc_type 2 */
    int bframes;            /**< B-frame count matching Pass 1 (0, 1, 2...) */
    int pps_id;             /**< Independent PPS ID for Dependent View (0 -> defaults to 1; -1 -> force 0) */
    int ref_frames;         /**< Temporal reference frames in View 1 DPB (0 -> default 3) */
    float crf;              /**< If > 0.0, use CRF mode instead of ABR bitrate_kbps */
    int preset_idx;         /**< 0=default(fast), 1=ultrafast, 2=superfast, 3=veryfast, 4=faster, 5=fast, 6=medium, 7=slow */
    int threads;            /**< 0 = auto, >0 = explicit thread count (1 = zero-latency single thread) */
} stereoforge_mvc_config_t;

/** Frame input container (YUV420p) */
typedef struct {
    const uint8_t* y_plane;
    const uint8_t* u_plane;
    const uint8_t* v_plane;
    int stride_y;
    int stride_uv;
    int64_t pts;
    int64_t dts;
    int is_keyframe;       /**< 1 if IDR/anchor frame, 0 otherwise */

    /* Exact frame synchronization to Pass 1 Base View */
    int slice_type_hint;   /**< STEREOFORGE_SLICE_AUTO / IDR / P / B */
    int b_poc_override;    /**< 1 = use exact poc value below */
    int poc;               /**< Exact unwrapped TopFieldOrderCnt matching Base View */
    int idr_pic_id;        /**< Optional exact idr_pic_id (0 = auto unless b_idr_pic_id_override=1) */
    int b_idr_pic_id_override; /**< 1 = use exact idr_pic_id above */
    int b_uncropped_mod16; /**< 1 = planes contain full uncropped mod16 coded dimensions (e.g. 1920x1088) */
} stereoforge_frame_t;

/** Output packet container */
typedef struct {
    uint8_t* data;
    size_t size;
    size_t capacity;
    int64_t pts;
    int64_t dts;
    int is_keyframe;
} stereoforge_packet_t;

/** Disparity vector */
typedef struct {
    int16_t dx;            /**< Horizontal disparity offset in pixels */
    int16_t dy;            /**< Vertical residual offset (typically ~0) */
    uint32_t sad;          /**< Sum of Absolute Differences error metric */
} stereoforge_disparity_t;

/** Opaque encoder context */
typedef struct stereoforge_mvc_ctx stereoforge_mvc_ctx_t;

/**
 * @brief Initializes the native x264-mvc encoder instance.
 */
STEREOFORGE_API stereoforge_mvc_ctx_t* stereoforge_mvc_init(const stereoforge_mvc_config_t* cfg);

/**
 * @brief Generates Annex H Subset SPS (NAL Unit Type 15) bitstream header.
 */
STEREOFORGE_API int stereoforge_mvc_get_subset_sps(
    stereoforge_mvc_ctx_t* ctx,
    uint8_t* out_buf,
    size_t max_len
);

/**
 * @brief Generates full Dependent View headers: Subset SPS (NAL 15) + PPS (NAL 8, pps_id=1).
 */
STEREOFORGE_API int stereoforge_mvc_get_headers(
    stereoforge_mvc_ctx_t* ctx,
    uint8_t* out_buf,
    size_t max_len
);

/**
 * @brief Encodes a Dependent View (Right Eye) frame using the Left Eye as inter-view reference.
 *
 * Note: Because x264-mvc may buffer frames for B-frame reordering or frame-threading,
 * a return value of 0 with out_packet->size == 0 indicates the frame was buffered cleanly
 * and no output AU is ready yet. Always call stereoforge_mvc_flush() at EOF to drain remaining AUs.
 */
STEREOFORGE_API int stereoforge_mvc_encode_frame(
    stereoforge_mvc_ctx_t* ctx,
    const stereoforge_frame_t* right_frame,
    const stereoforge_frame_t* left_recon_frame,
    stereoforge_packet_t* out_packet
);

/**
 * @brief Flushes one delayed frame from x264-mvc at end-of-stream.
 * @return 1 if an encoded frame was written to out_packet, 0 when flushing is complete, <0 on error.
 */
STEREOFORGE_API int stereoforge_mvc_flush(
    stereoforge_mvc_ctx_t* ctx,
    stereoforge_packet_t* out_packet
);

/**
 * @brief Computes fast block-based horizontal disparity between Left and Right frames.
 */
STEREOFORGE_API int stereoforge_mvc_estimate_disparity(
    stereoforge_mvc_ctx_t* ctx,
    const uint8_t* right_y,
    const uint8_t* left_y,
    stereoforge_disparity_t* out_disparity
);

/**
 * @brief Closes and frees the encoder context.
 */
STEREOFORGE_API void stereoforge_mvc_close(stereoforge_mvc_ctx_t* ctx);

/**
 * @brief Returns the version string of the stereoforge-core library.
 */
STEREOFORGE_API const char* stereoforge_mvc_version(void);

#ifdef __cplusplus
}
#endif

#endif /* STEREOFORGE_MVC_H */
