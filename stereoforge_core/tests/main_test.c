#include "stereoforge_mvc.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>

static int has_nal_type(const uint8_t* data, size_t len, uint8_t target_type) {
    for (size_t i = 0; i + 4 < len; i++) {
        if (data[i] == 0x00 && data[i + 1] == 0x00) {
            if (data[i + 2] == 0x01 && (data[i + 3] & 0x1F) == target_type) return 1;
            if (data[i + 2] == 0x00 && data[i + 3] == 0x01 && i + 4 < len && (data[i + 4] & 0x1F) == target_type) return 1;
        }
    }
    return 0;
}

int main(void) {
    printf("=========================================\n");
    printf("StereoForge Core Native Engine Test\n");
    printf("   Version: %s\n", stereoforge_mvc_version());
    printf("=========================================\n");

    stereoforge_mvc_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.width = 640;
    cfg.height = 360;
    cfg.fps_num = 24000;
    cfg.fps_den = 1001;
    cfg.bitrate_kbps = 4000;
    cfg.gop_size = 24;
    cfg.strict_bluray = 1;
    cfg.view_id_base = 0;
    cfg.view_id_dep = 1;
    cfg.bframes = 2;
    cfg.pps_id = 1;
    cfg.log2_max_frame_num = 4;
    cfg.log2_max_poc_lsb = 5;
    cfg.poc_type_mode = 1; /* poc_type 0 */

    stereoforge_mvc_ctx_t* ctx = stereoforge_mvc_init(&cfg);
    assert(ctx != NULL);
    printf("OK: Initialized x264-mvc context (%dx%d @ 23.976 fps).\n", cfg.width, cfg.height);

    uint8_t hdr_buf[1024];
    int sps_len = stereoforge_mvc_get_subset_sps(ctx, hdr_buf, sizeof(hdr_buf));
    assert(sps_len > 10);
    assert(has_nal_type(hdr_buf, (size_t)sps_len, STEREOFORGE_NAL_SUBSET_SPS));
    printf("OK: Subset SPS (NAL 15): %d bytes.\n", sps_len);

    int all_hdr_len = stereoforge_mvc_get_headers(ctx, hdr_buf, sizeof(hdr_buf));
    assert(all_hdr_len > sps_len);
    assert(has_nal_type(hdr_buf, (size_t)all_hdr_len, STEREOFORGE_NAL_SUBSET_SPS));
    assert(has_nal_type(hdr_buf, (size_t)all_hdr_len, STEREOFORGE_NAL_PPS));
    printf("OK: Full headers (Subset SPS + PPS pps_id=1): %d bytes.\n", all_hdr_len);

    size_t luma_sz = (size_t)cfg.width * (size_t)cfg.height;
    size_t uv_sz = (size_t)(cfg.width / 2) * (size_t)(cfg.height / 2);
    uint8_t* right_y = (uint8_t*)malloc(luma_sz);
    uint8_t* right_u = (uint8_t*)malloc(uv_sz);
    uint8_t* right_v = (uint8_t*)malloc(uv_sz);
    uint8_t* left_y = (uint8_t*)malloc(luma_sz);
    uint8_t* left_u = (uint8_t*)malloc(uv_sz);
    uint8_t* left_v = (uint8_t*)malloc(uv_sz);

    for (int y = 0; y < cfg.height; y++) {
        for (int x = 0; x < cfg.width; x++) {
            left_y[y * cfg.width + x] = (uint8_t)((x * 3 + y * 2) & 0xFF);
            int rx = (x + 8) < cfg.width ? (x + 8) : (cfg.width - 1);
            right_y[y * cfg.width + x] = (uint8_t)((rx * 3 + y * 2) & 0xFF);
        }
    }
    memset(left_u, 110, uv_sz);
    memset(left_v, 145, uv_sz);
    memset(right_u, 110, uv_sz);
    memset(right_v, 145, uv_sz);

    uint8_t* pkt_buf = (uint8_t*)malloc(2 * 1024 * 1024);
    stereoforge_packet_t pkt;
    pkt.data = pkt_buf;
    pkt.capacity = 2 * 1024 * 1024;

    int frames_emitted = 0;
    size_t total_bytes = 0;
    for (int f = 0; f < 10; f++) {
        stereoforge_frame_t rf, lf;
        memset(&rf, 0, sizeof(rf));
        memset(&lf, 0, sizeof(lf));
        rf.y_plane = right_y; rf.u_plane = right_u; rf.v_plane = right_v;
        rf.stride_y = cfg.width; rf.stride_uv = cfg.width / 2;
        rf.pts = f * 1001; rf.dts = f * 1001;
        rf.is_keyframe = (f == 0);
        rf.slice_type_hint = (f == 0) ? STEREOFORGE_SLICE_IDR : ((f % 3 == 0 || f == 9) ? STEREOFORGE_SLICE_P : STEREOFORGE_SLICE_B);
        rf.b_poc_override = 1;
        rf.poc = f * 2;

        lf.y_plane = left_y; lf.u_plane = left_u; lf.v_plane = left_v;
        lf.stride_y = cfg.width; lf.stride_uv = cfg.width / 2;

        pkt.size = 0;
        int res = stereoforge_mvc_encode_frame(ctx, &rf, &lf, &pkt);
        assert(res == 0);
        if (pkt.size > 0) {
            assert(has_nal_type(pkt.data, pkt.size, STEREOFORGE_NAL_SLICE_EXT));
            frames_emitted++;
            total_bytes += pkt.size;
        }
    }

    int flush_res;
    while ((flush_res = stereoforge_mvc_flush(ctx, &pkt)) > 0) {
        assert(pkt.size > 0);
        assert(has_nal_type(pkt.data, pkt.size, STEREOFORGE_NAL_SLICE_EXT));
        frames_emitted++;
        total_bytes += pkt.size;
    }
    assert(flush_res == 0);
    assert(frames_emitted == 10);
    printf("OK: Encoded & flushed %d/10 MVC frames (%zu total bytes, all NAL 20).\n", frames_emitted, total_bytes);

    free(pkt_buf);
    free(right_y); free(right_u); free(right_v);
    free(left_y); free(left_u); free(left_v);
    stereoforge_mvc_close(ctx);

    printf("ALL NATIVE C X264-MVC TESTS PASSED!\n");
    return 0;
}
