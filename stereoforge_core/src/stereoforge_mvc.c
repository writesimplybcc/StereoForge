#include "stereoforge_mvc.h"
#include "annex_h_writer.h"
#include "inter_view_encoder.h"

#ifdef STEREOFORGE_USE_X264
#include <stdint.h>
#include "x264.h"
#endif

#include <stdlib.h>
#include <string.h>

struct stereoforge_mvc_ctx {
    stereoforge_mvc_config_t cfg;
    int frame_count;
    uint8_t* neutral_uv;
    size_t uv_size;
#ifdef STEREOFORGE_USE_X264
    x264_t* x264;
    x264_param_t x264_param;
#endif
};

#ifdef STEREOFORGE_USE_X264
static int copy_nals_to_buffer(
    const x264_nal_t* nals,
    int i_nals,
    uint8_t* out_buf,
    size_t max_len,
    int subset_sps_only
) {
    size_t total = 0;
    for (int i = 0; i < i_nals; i++) {
        int nt = nals[i].i_type;
        if (subset_sps_only) {
            if (nt != NAL_SUBSET_SPS) continue;
        } else {
            /* Keep pure Annex H MVC stream: Subset SPS (15), PPS (8), Slice Ext (20).
             * Skip x264 user-data SEI (6) so tsMuxeR/mkvmerge receive clean elementary streams. */
            if (nt == NAL_SEI) continue;
        }
        if (total + (size_t)nals[i].i_payload > max_len) {
            return -3;
        }
        memcpy(out_buf + total, nals[i].p_payload, (size_t)nals[i].i_payload);
        total += (size_t)nals[i].i_payload;
    }
    return (int)total;
}
#endif

STEREOFORGE_API stereoforge_mvc_ctx_t* stereoforge_mvc_init(const stereoforge_mvc_config_t* cfg) {
    if (!cfg || cfg->width <= 0 || cfg->height <= 0) {
        return NULL;
    }

    stereoforge_mvc_ctx_t* ctx = (stereoforge_mvc_ctx_t*)calloc(1, sizeof(stereoforge_mvc_ctx_t));
    if (!ctx) return NULL;

    ctx->cfg = *cfg;
    if (ctx->cfg.view_id_dep <= 0) ctx->cfg.view_id_dep = 1;
    if (ctx->cfg.fps_num <= 0) ctx->cfg.fps_num = 24000;
    if (ctx->cfg.fps_den <= 0) ctx->cfg.fps_den = 1001;

    size_t coded_uv_w = (size_t)(((cfg->width + 15) / 16) * 8);
    size_t coded_uv_h = (size_t)(((cfg->height + 15) / 16) * 8);
    ctx->uv_size = coded_uv_w * coded_uv_h;
    ctx->neutral_uv = (uint8_t*)malloc(ctx->uv_size);
    if (!ctx->neutral_uv) {
        free(ctx);
        return NULL;
    }
    memset(ctx->neutral_uv, 128, ctx->uv_size);
    ctx->frame_count = 0;

#ifdef STEREOFORGE_USE_X264
    static const char* presets[] = {
        "fast", "ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"
    };
    const char* preset_name = (cfg->preset_idx >= 0 && cfg->preset_idx < 8)
        ? presets[cfg->preset_idx] : "fast";

    if (x264_param_default_preset(&ctx->x264_param, preset_name, NULL) < 0) {
        free(ctx->neutral_uv);
        free(ctx);
        return NULL;
    }

    double fps = (double)ctx->cfg.fps_num / (double)ctx->cfg.fps_den;
    int level_idc = (cfg->level_idc > 0)
        ? cfg->level_idc
        : ((fps <= 30.5) ? 41 : ((fps <= 60.5) ? 42 : 51));
    int gop = (cfg->gop_size > 0) ? cfg->gop_size : (int)(fps + 0.5);
    if (gop < 1) gop = 24;
    int bframes = (cfg->bframes > 0) ? cfg->bframes : 0;
    int ref_frames = (cfg->ref_frames > 0) ? cfg->ref_frames : 3;
    int pps_id = (cfg->pps_id > 0) ? cfg->pps_id : ((cfg->pps_id == -1) ? 0 : 1);

    x264_param_t* p = &ctx->x264_param;
    p->i_threads = (cfg->threads > 0) ? cfg->threads : X264_THREADS_AUTO;
    p->b_sliced_threads = 0;
    p->i_width = cfg->width;
    p->i_height = cfg->height;
    p->i_csp = X264_CSP_I420;
    p->i_bitdepth = 8;
    p->i_fps_num = (uint32_t)ctx->cfg.fps_num;
    p->i_fps_den = (uint32_t)ctx->cfg.fps_den;
    p->i_timebase_num = (uint32_t)ctx->cfg.fps_den;
    p->i_timebase_den = (uint32_t)ctx->cfg.fps_num;
    p->b_vfr_input = 0;
    p->i_level_idc = level_idc;

    /* Locked GOP / B-frame structure matching Pass 1 Base View */
    p->i_keyint_max = gop;
    p->i_keyint_min = gop;
    p->i_scenecut_threshold = 0;
    p->i_bframe = bframes;
    p->i_bframe_adaptive = X264_B_ADAPT_NONE;
    p->i_bframe_pyramid = X264_B_PYRAMID_NONE;
    p->b_open_gop = 0;
    p->i_frame_reference = ref_frames;

    /* High / Stereo High coding tools + Annex H inter-view safety */
    p->b_cabac = 1;
    p->analyse.b_transform_8x8 = 1;
    p->analyse.i_direct_mv_pred = X264_DIRECT_PRED_SPATIAL;
    p->analyse.i_weighted_pred = X264_WEIGHTP_NONE;
    p->analyse.b_weighted_bipred = 0;

    /* Bitstream encapsulation */
    p->b_annexb = 1;
    p->b_repeat_headers = 1;
    p->b_aud = 0;
    p->i_sps_id = 0;
    p->i_log_level = X264_LOG_ERROR;

    /* StereoForge MVC Annex H extensions */
    p->b_mvc = 1;
    p->i_view_id_base = ctx->cfg.view_id_base;
    p->i_view_id = ctx->cfg.view_id_dep;
    p->i_pps_id = pps_id;
    p->i_mvc_log2_max_frame_num = cfg->log2_max_frame_num;
    p->i_mvc_log2_max_poc_lsb = cfg->log2_max_poc_lsb;
    p->i_mvc_poc_type = (cfg->poc_type_mode == 1) ? 0 : ((cfg->poc_type_mode == 2) ? 2 : -1);

    /* Rate control */
    if (cfg->crf > 0.0f) {
        p->rc.i_rc_method = X264_RC_CRF;
        p->rc.f_rf_constant = cfg->crf;
    } else {
        p->rc.i_rc_method = X264_RC_ABR;
        p->rc.i_bitrate = (cfg->bitrate_kbps > 0) ? cfg->bitrate_kbps : 12000;
    }
    if (cfg->strict_bluray) {
        int maxrate = (p->rc.i_bitrate > 25000) ? p->rc.i_bitrate : 25000;
        p->rc.i_vbv_max_bitrate = maxrate;
        p->rc.i_vbv_buffer_size = 25000;
    }

    /* Keep lookahead modest so memory stays low (~10-20 frames of YUV420p) */
    if (cfg->threads == 1 && bframes == 0) {
        p->rc.i_lookahead = 0;
        p->rc.b_mb_tree = 0;
        p->i_sync_lookahead = 0;
    } else {
        p->rc.i_lookahead = 12;
        p->i_sync_lookahead = 0;
    }

    x264_param_apply_profile(p, "high");

    ctx->x264 = x264_encoder_open(p);
    if (!ctx->x264) {
        free(ctx->neutral_uv);
        free(ctx);
        return NULL;
    }
#endif

    return ctx;
}

STEREOFORGE_API int stereoforge_mvc_get_subset_sps(
    stereoforge_mvc_ctx_t* ctx,
    uint8_t* out_buf,
    size_t max_len
) {
    if (!ctx || !out_buf) return -1;
#ifdef STEREOFORGE_USE_X264
    if (ctx->x264) {
        x264_nal_t* nals = NULL;
        int i_nals = 0;
        if (x264_encoder_headers(ctx->x264, &nals, &i_nals) < 0) {
            return -2;
        }
        return copy_nals_to_buffer(nals, i_nals, out_buf, max_len, 1);
    }
#endif
    double fps = (ctx->cfg.fps_den > 0) ? ((double)ctx->cfg.fps_num / (double)ctx->cfg.fps_den) : 24.0;
    int level = (ctx->cfg.level_idc > 0) ? ctx->cfg.level_idc : ((fps <= 30.5) ? 41 : ((fps <= 60.5) ? 42 : 51));
    return annex_h_write_subset_sps(
        out_buf, max_len, ctx->cfg.width, ctx->cfg.height,
        level, ctx->cfg.view_id_base, ctx->cfg.view_id_dep
    );
}

STEREOFORGE_API int stereoforge_mvc_get_headers(
    stereoforge_mvc_ctx_t* ctx,
    uint8_t* out_buf,
    size_t max_len
) {
    if (!ctx || !out_buf) return -1;
#ifdef STEREOFORGE_USE_X264
    if (ctx->x264) {
        x264_nal_t* nals = NULL;
        int i_nals = 0;
        if (x264_encoder_headers(ctx->x264, &nals, &i_nals) < 0) {
            return -2;
        }
        return copy_nals_to_buffer(nals, i_nals, out_buf, max_len, 0);
    }
#endif
    return stereoforge_mvc_get_subset_sps(ctx, out_buf, max_len);
}

STEREOFORGE_API int stereoforge_mvc_encode_frame(
    stereoforge_mvc_ctx_t* ctx,
    const stereoforge_frame_t* right_frame,
    const stereoforge_frame_t* left_recon_frame,
    stereoforge_packet_t* out_packet
) {
    if (!ctx || !right_frame || !right_frame->y_plane || !out_packet || !out_packet->data) {
        return -1;
    }

#ifdef STEREOFORGE_USE_X264
    if (ctx->x264) {
        x264_picture_t pic_in, pic_iv, pic_out;
        x264_picture_init(&pic_in);

        int stride_y  = (right_frame->stride_y > 0) ? right_frame->stride_y : ctx->cfg.width;
        int stride_uv = (right_frame->stride_uv > 0) ? right_frame->stride_uv : ((ctx->cfg.width + 1) / 2);

        pic_in.img.i_csp = X264_CSP_I420;
        pic_in.img.i_plane = 3;
        pic_in.img.i_stride[0] = stride_y;
        pic_in.img.i_stride[1] = stride_uv;
        pic_in.img.i_stride[2] = stride_uv;
        pic_in.img.plane[0] = (uint8_t*)right_frame->y_plane;
        pic_in.img.plane[1] = right_frame->u_plane ? (uint8_t*)right_frame->u_plane : ctx->neutral_uv;
        pic_in.img.plane[2] = right_frame->v_plane ? (uint8_t*)right_frame->v_plane : ctx->neutral_uv;
        pic_in.i_pts = right_frame->pts;

        if (right_frame->slice_type_hint == STEREOFORGE_SLICE_IDR || right_frame->is_keyframe) {
            pic_in.i_type = X264_TYPE_IDR;
        } else if (right_frame->slice_type_hint == STEREOFORGE_SLICE_P) {
            pic_in.i_type = X264_TYPE_P;
        } else if (right_frame->slice_type_hint == STEREOFORGE_SLICE_B) {
            pic_in.i_type = X264_TYPE_B;
        } else {
            pic_in.i_type = X264_TYPE_AUTO;
        }

        pic_in.b_mvc_poc_override = right_frame->b_poc_override;
        pic_in.i_mvc_poc = right_frame->poc;
        pic_in.i_mvc_idr_pic_id = right_frame->b_idr_pic_id_override ? right_frame->idr_pic_id : -1;

        if (left_recon_frame && left_recon_frame->y_plane) {
            x264_picture_init(&pic_iv);
            int default_l_w = left_recon_frame->b_uncropped_mod16 ? (((ctx->cfg.width + 15) / 16) * 16) : ctx->cfg.width;
            int l_sy  = (left_recon_frame->stride_y > 0) ? left_recon_frame->stride_y : default_l_w;
            int l_suv = (left_recon_frame->stride_uv > 0) ? left_recon_frame->stride_uv : ((default_l_w + 1) / 2);
            pic_iv.img.i_csp = X264_CSP_I420;
            pic_iv.img.i_plane = 3;
            pic_iv.img.i_stride[0] = l_sy;
            pic_iv.img.i_stride[1] = l_suv;
            pic_iv.img.i_stride[2] = l_suv;
            pic_iv.img.plane[0] = (uint8_t*)left_recon_frame->y_plane;
            pic_iv.img.plane[1] = left_recon_frame->u_plane ? (uint8_t*)left_recon_frame->u_plane : ctx->neutral_uv;
            pic_iv.img.plane[2] = left_recon_frame->v_plane ? (uint8_t*)left_recon_frame->v_plane : ctx->neutral_uv;
            pic_iv.b_mvc_uncropped_ref = left_recon_frame->b_uncropped_mod16 ? 1 : 0;
            pic_in.p_interview_ref = &pic_iv;
        }

        x264_nal_t* nals = NULL;
        int i_nals = 0;
        int frame_size = x264_encoder_encode(ctx->x264, &nals, &i_nals, &pic_in, &pic_out);
        if (frame_size < 0) {
            return -2;
        }
        ctx->frame_count++;

        if (frame_size == 0 || i_nals == 0) {
            out_packet->size = 0;
            return 0;
        }

        int copied = copy_nals_to_buffer(nals, i_nals, out_packet->data, out_packet->capacity, 0);
        if (copied < 0) {
            return copied;
        }
        out_packet->size = (size_t)copied;
        out_packet->pts = pic_out.i_pts;
        out_packet->dts = pic_out.i_dts;
        out_packet->is_keyframe = pic_out.b_keyframe;
        return 0;
    }
#endif

    int bytes_written = ive_encode_dependent_slice(
        &ctx->cfg, right_frame, left_recon_frame,
        ctx->frame_count, out_packet->data, out_packet->capacity
    );
    if (bytes_written > 0) {
        out_packet->size = (size_t)bytes_written;
        out_packet->pts = right_frame->pts;
        out_packet->dts = right_frame->dts;
        out_packet->is_keyframe = right_frame->is_keyframe;
        ctx->frame_count++;
        return 0;
    }
    return -2;
}

STEREOFORGE_API int stereoforge_mvc_flush(
    stereoforge_mvc_ctx_t* ctx,
    stereoforge_packet_t* out_packet
) {
    if (!ctx || !out_packet || !out_packet->data) {
        return -1;
    }
#ifdef STEREOFORGE_USE_X264
    if (ctx->x264) {
        while (x264_encoder_delayed_frames(ctx->x264)) {
            x264_nal_t* nals = NULL;
            int i_nals = 0;
            x264_picture_t pic_out;
            int frame_size = x264_encoder_encode(ctx->x264, &nals, &i_nals, NULL, &pic_out);
            if (frame_size < 0) {
                return -2;
            }
            if (frame_size == 0 || i_nals == 0) {
                continue;
            }
            int copied = copy_nals_to_buffer(nals, i_nals, out_packet->data, out_packet->capacity, 0);
            if (copied < 0) {
                return copied;
            }
            out_packet->size = (size_t)copied;
            out_packet->pts = pic_out.i_pts;
            out_packet->dts = pic_out.i_dts;
            out_packet->is_keyframe = pic_out.b_keyframe;
            return 1;
        }
        out_packet->size = 0;
        return 0;
    }
#endif
    out_packet->size = 0;
    return 0;
}

STEREOFORGE_API int stereoforge_mvc_estimate_disparity(
    stereoforge_mvc_ctx_t* ctx,
    const uint8_t* right_y,
    const uint8_t* left_y,
    stereoforge_disparity_t* out_disparity
) {
    if (!ctx || !right_y || !left_y || !out_disparity) return -1;
    return ive_estimate_disparity_frame(&ctx->cfg, right_y, left_y, out_disparity);
}

STEREOFORGE_API void stereoforge_mvc_close(stereoforge_mvc_ctx_t* ctx) {
    if (ctx) {
#ifdef STEREOFORGE_USE_X264
        if (ctx->x264) {
            x264_encoder_close(ctx->x264);
            ctx->x264 = NULL;
        }
#endif
        if (ctx->neutral_uv) {
            free(ctx->neutral_uv);
            ctx->neutral_uv = NULL;
        }
        free(ctx);
    }
}

STEREOFORGE_API const char* stereoforge_mvc_version(void) {
#ifdef STEREOFORGE_USE_X264
    return "1.0.0-x264-mvc";
#else
    return "0.1.0-alpha";
#endif
}
