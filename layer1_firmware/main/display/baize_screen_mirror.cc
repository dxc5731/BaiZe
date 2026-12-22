#include "baize_screen_mirror.h"

#include <esp_heap_caps.h>
#include <esp_memory_utils.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/idf_additions.h>
#include <lwip/sockets.h>
#include <lwip/inet.h>
#include <errno.h>

#include <algorithm>
#include <cstdio>
#include <cstring>

#define TAG "BaizeMirror"

namespace {
constexpr size_t kMaxDatagram = 1400;
constexpr size_t kHeaderSize = 16;
constexpr size_t kMaxPayload = kMaxDatagram - kHeaderSize; // 1384
constexpr size_t kPktCntPrefix = 2;
constexpr size_t kMaxBodyWithCnt = kMaxPayload - kPktCntPrefix; // 1382

constexpr uint8_t kFlagKey = 0x01;
constexpr uint8_t kFlagEof = 0x02;
constexpr uint8_t kFlagRle = 0x04;
constexpr uint8_t kFlagFirst = 0x08;
constexpr uint8_t kFlagDeflate = 0x10;
constexpr uint8_t kFlagPktCnt = 0x20;

constexpr int kMinFramePeriodMs = 36;     // ~27.7 FPS ceiling on VSync-triggered updates
constexpr int kKeyRefreshPeriodMs = 2000; // periodic safety net (L2 NACK also triggers <40ms instant heal)
constexpr int kBurstPacketsPerTick = 6;   // <=37% of 16 static Wi-Fi TX buffers -> eliminates MAC burst drops
constexpr size_t kSpoolCap = 57344;       // 56 KB PSRAM spool (~40 packets, fits full-screen frame in 1 pass)
constexpr size_t kWinBufCap = 16384;      // 16 KB staging buffer for sub-width rectangles
constexpr int kLzHashBits = 11;
constexpr int kLzHashSize = 1 << kLzHashBits; // 2048 entries (4 KB)
constexpr size_t kDeflateMaxWin = 32000;      // <= 32768 RFC 1951 sliding window

inline void PutU16(uint8_t* p, uint16_t v) {
    p[0] = static_cast<uint8_t>(v & 0xFFu);
    p[1] = static_cast<uint8_t>(v >> 8);
}

inline uint16_t GetU16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0]) | static_cast<uint16_t>(static_cast<uint16_t>(p[1]) << 8);
}

inline uint32_t LoadU32Unaligned(const uint8_t* p) {
    uint32_t v;
    std::memcpy(&v, p, sizeof(v));
    return v;
}

// ---------------------------------------------------------------------------
// RFC 1951 Fixed-Huffman Deflate fast single-pass encoder (100% compatible with zlib -15)
// ---------------------------------------------------------------------------
constexpr uint16_t kLenBase[29] = {
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
    35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258
};
constexpr uint8_t kLenExtra[29] = {
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
    3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0
};
constexpr uint16_t kDistBase[30] = {
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
    257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577
};
constexpr uint8_t kDistExtra[30] = {
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
    7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13
};

uint16_t s_lit_code[288];
uint8_t s_lit_len[288];
uint8_t s_dist_code[32];
uint8_t s_len_slot[259];
uint8_t s_dist_lo[256];
uint8_t s_dist_hi[256];
bool s_deflate_ready = false;

uint16_t RevBits(uint16_t v, int n) {
    uint16_t r = 0;
    for (int i = 0; i < n; ++i) {
        r = static_cast<uint16_t>((r << 1) | (v & 1u));
        v >>= 1;
    }
    return r;
}

void EnsureDeflateTables() {
    if (s_deflate_ready) {
        return;
    }
    for (int s = 0; s < 288; ++s) {
        uint16_t c = 0;
        int n = 8;
        if (s <= 143) {
            c = static_cast<uint16_t>(0x30 + s);
            n = 8;
        } else if (s <= 255) {
            c = static_cast<uint16_t>(0x190 + (s - 144));
            n = 9;
        } else if (s <= 279) {
            c = static_cast<uint16_t>(s - 256);
            n = 7;
        } else {
            c = static_cast<uint16_t>(0xC0 + (s - 280));
            n = 8;
        }
        s_lit_code[s] = RevBits(c, n);
        s_lit_len[s] = static_cast<uint8_t>(n);
    }
    for (int d = 0; d < 32; ++d) {
        s_dist_code[d] = static_cast<uint8_t>(RevBits(static_cast<uint16_t>(d), 5));
    }
    for (int l = 3; l <= 258; ++l) {
        uint8_t li = 0;
        while (li + 1 < 29 && kLenBase[li + 1] <= l) {
            ++li;
        }
        s_len_slot[l] = li;
    }
    for (int d = 1; d <= 256; ++d) {
        uint8_t di = 0;
        while (di + 1 < 30 && kDistBase[di + 1] <= d) {
            ++di;
        }
        s_dist_lo[d - 1] = di;
    }
    for (int hi = 0; hi < 256; ++hi) {
        int d = (hi << 7) + 1;
        uint8_t di = 16;
        while (di + 1 < 30 && kDistBase[di + 1] <= d) {
            ++di;
        }
        s_dist_hi[hi] = di;
    }
    s_deflate_ready = true;
}

struct BitWriter {
    uint8_t* buf;
    size_t cap;
    size_t pos;
    uint32_t bits;
    int nbits;
    bool overflow;

    inline void Put(uint32_t v, int k) {
        bits |= (v << nbits);
        nbits += k;
        while (nbits >= 8) {
            if (pos >= cap) {
                overflow = true;
                bits = 0;
                nbits = 0;
                return;
            }
            buf[pos++] = static_cast<uint8_t>(bits & 0xFFu);
            bits >>= 8;
            nbits -= 8;
        }
    }
};

// Packs 1..avail_rows rows from contiguous `raw` (each row `row_bytes` B) into `out` (`<= max_body` B).
// Sets `*out_rows` to actual rows packed and `*out_flag` to either `kFlagDeflate` or `0` (raw RGB565).
size_t PackRowsAutoCodec(const uint8_t* raw, int avail_rows, size_t row_bytes,
                         uint8_t* out, size_t max_body, int16_t* ht,
                         int* out_rows, uint8_t* out_flag) {
    std::memset(ht, 0xFF, kLzHashSize * sizeof(int16_t));
    BitWriter bw{out, max_body, 0, 0, 0, false};
    bw.Put(0x03u, 3); // BFINAL=1, BTYPE=01 (fixed Huffman)

    size_t ck_pos = bw.pos;
    uint32_t ck_bits = bw.bits;
    int ck_nbits = bw.nbits;
    int packed = 0;

    for (int r = 0; r < avail_rows; ++r) {
        const size_t row_start = static_cast<size_t>(r) * row_bytes;
        const size_t row_end = row_start + row_bytes;
        size_t i = row_start;
        while (i < row_end && !bw.overflow) {
            size_t best_l = 0;
            size_t best_d = 0;
            if (i + 4 <= row_end) {
                const uint32_t v = LoadU32Unaligned(raw + i);
                const uint32_t h = (v * 0x1E35A7BDu) >> (32 - kLzHashBits);
                const int16_t prev = ht[h];
                ht[h] = static_cast<int16_t>(i);
                if (prev >= 0) {
                    const size_t p = static_cast<size_t>(prev);
                    const size_t d = i - p;
                    if (d > 0 && d <= 32768 && LoadU32Unaligned(raw + p) == v) {
                        const size_t max_l = std::min<size_t>(258, row_end - i);
                        size_t l = 4;
                        while (l < max_l && raw[p + l] == raw[i + l]) {
                            ++l;
                        }
                        best_l = l;
                        best_d = d;
                    }
                }
            }
            if (best_l >= 4) {
                const uint8_t li = s_len_slot[best_l];
                const uint16_t sym = static_cast<uint16_t>(257 + li);
                bw.Put(s_lit_code[sym], s_lit_len[sym]);
                if (kLenExtra[li]) {
                    bw.Put(static_cast<uint32_t>(best_l - kLenBase[li]), kLenExtra[li]);
                }
                const uint8_t di = (best_d <= 256)
                                       ? s_dist_lo[best_d - 1]
                                       : s_dist_hi[(best_d - 1) >> 7];
                bw.Put(s_dist_code[di], 5);
                if (kDistExtra[di]) {
                    bw.Put(static_cast<uint32_t>(best_d - kDistBase[di]), kDistExtra[di]);
                }
                // Populate intermediate hash slots for dense Bayer/dither pattern lock
                const size_t step = (best_l > 24) ? 2 : 1;
                for (size_t s = step; s < best_l; s += step) {
                    const size_t pos = i + s;
                    if (pos + 4 <= row_end) {
                        const uint32_t vv = LoadU32Unaligned(raw + pos);
                        ht[(vv * 0x1E35A7BDu) >> (32 - kLzHashBits)] = static_cast<int16_t>(pos);
                    }
                }
                i += best_l;
            } else {
                const uint8_t b = raw[i];
                bw.Put(s_lit_code[b], s_lit_len[b]);
                ++i;
            }
        }

        // Leave 2 bytes headroom for 7-bit EOB symbol + partial byte flush
        if (!bw.overflow && bw.pos + 2 <= max_body) {
            ck_pos = bw.pos;
            ck_bits = bw.bits;
            ck_nbits = bw.nbits;
            packed = r + 1;
        } else {
            bw.pos = ck_pos;
            bw.bits = ck_bits;
            bw.nbits = ck_nbits;
            bw.overflow = false;
            break;
        }
    }

    if (packed > 0) {
        bw.Put(s_lit_code[256], s_lit_len[256]);
        if (bw.nbits > 0) {
            out[bw.pos++] = static_cast<uint8_t>(bw.bits & 0xFFu);
        }
        const size_t raw_bytes = static_cast<size_t>(packed) * row_bytes;
        if (raw_bytes <= max_body && raw_bytes <= bw.pos) {
            std::memcpy(out, raw, raw_bytes);
            *out_rows = packed;
            *out_flag = 0;
            return raw_bytes;
        }
        *out_rows = packed;
        *out_flag = kFlagDeflate;
        return bw.pos;
    }

    // Raw uncompressed fallback (for <=320px width, >=2 rows = 1280B always fit <=1382B)
    const int raw_rows = std::max(1, std::min(avail_rows, static_cast<int>(max_body / row_bytes)));
    const size_t raw_bytes = static_cast<size_t>(raw_rows) * row_bytes;
    std::memcpy(out, raw, raw_bytes);
    *out_rows = raw_rows;
    *out_flag = 0;
    return raw_bytes;
}

} // namespace

void BaizeScreenMirror::AttachDisplay(lv_display_t* disp, int width, int height,
                                      std::function<void()> request_full_redraw) {
    if (disp == nullptr || hook_attached_) {
        return;
    }
    EnsureDeflateTables();
    disp_ = disp;
    width_ = width;
    height_ = std::min(height, kMaxRows);
    request_full_redraw_ = std::move(request_full_redraw);
    lv_display_add_event_cb(disp_, &BaizeScreenMirror::FlushStartEventCb, LV_EVENT_FLUSH_START, this);
    hook_attached_ = true;
    ESP_LOGI(TAG, "[MIRROR-HOOK] LV_EVENT_FLUSH_START pixel-diff + VSync hook attached (%dx%d, RGB565 LE)", width_, height_);
}

void BaizeScreenMirror::RequestKeyFrame() {
    if (!active_.load(std::memory_order_relaxed)) {
        return;
    }
    force_key_.store(true, std::memory_order_release);
    TaskHandle_t th = notify_task_.load(std::memory_order_acquire);
    if (th != nullptr) {
        xTaskNotifyGive(th);
    }
}

void BaizeScreenMirror::FlushStartEventCb(lv_event_t* e) {
    auto* self = static_cast<BaizeScreenMirror*>(lv_event_get_user_data(e));
    if (self == nullptr || !self->active_.load(std::memory_order_relaxed)) {
        return; // Zero overhead when mirror_active == false!
    }
    const lv_area_t* area = static_cast<const lv_area_t*>(lv_event_get_param(e));
    if (area != nullptr) {
        self->OnFlushStart(area);
    }
}

void BaizeScreenMirror::OnFlushStart(const lv_area_t* area) {
    uint16_t* sh = shadow_;
    if (sh == nullptr || !active_.load(std::memory_order_acquire)) {
        return;
    }
    lv_draw_buf_t* db = lv_display_get_buf_active(disp_);
    if (db == nullptr || db->data == nullptr) {
        return;
    }
    const int64_t t0 = esp_timer_get_time();
    const int ax1 = area->x1, ay1 = area->y1;
    const int aw = area->x2 - area->x1 + 1;
    const int x1 = std::max(0, static_cast<int>(area->x1));
    const int x2 = std::min(width_ - 1, static_cast<int>(area->x2));
    const int y1 = std::max(0, static_cast<int>(area->y1));
    const int y2 = std::min(height_ - 1, static_cast<int>(area->y2));
    if (x1 > x2 || y1 > y2) {
        return;
    }
    uint32_t stride = db->header.stride;
    if (stride == 0) {
        stride = static_cast<uint32_t>(aw) * 2u;
    }
    const int span = x2 - x1 + 1;
    const bool is_last = lv_display_flush_is_last(disp_);

    // Trim each scanline to actual differing pixel bounds so unchanged backgrounds produce 0 dirty rows!
    const bool force_initial = first_flush_pending_;
    bool notify_vsync = false;
    for (int y_base = y1; y_base <= y2; y_base += 32) {
        const int y_end = std::min(y2, y_base + 31);
        int16_t chunk_x0[32];
        int16_t chunk_x1[32];
        bool chunk_any = false;
        for (int y = y_base; y <= y_end; ++y) {
            const int idx = y - y_base;
            const uint16_t* src_row = reinterpret_cast<const uint16_t*>(
                db->data + static_cast<size_t>(y - ay1) * stride) + (x1 - ax1);
            uint16_t* dst_row = sh + static_cast<size_t>(y) * width_ + x1;

            if (force_initial) {
                std::memcpy(dst_row, src_row, static_cast<size_t>(span) * sizeof(uint16_t));
                chunk_x0[idx] = static_cast<int16_t>(x1);
                chunk_x1[idx] = static_cast<int16_t>(x2);
                chunk_any = true;
                continue;
            }

            int left = 0;
            if (((reinterpret_cast<uintptr_t>(src_row) | reinterpret_cast<uintptr_t>(dst_row)) & 3u) == 0u) {
                const uint32_t* s32 = reinterpret_cast<const uint32_t*>(src_row);
                const uint32_t* d32 = reinterpret_cast<const uint32_t*>(dst_row);
                const int pairs = span >> 1;
                int p = 0;
                while (p < pairs && s32[p] == d32[p]) {
                    ++p;
                }
                left = p << 1;
            }
            while (left < span && src_row[left] == dst_row[left]) {
                ++left;
            }
            if (left >= span) {
                chunk_x0[idx] = INT16_MAX;
                chunk_x1[idx] = -1;
                continue;
            }
            int right = span - 1;
            while (right > left && src_row[right] == dst_row[right]) {
                --right;
            }
            std::memcpy(dst_row + left, src_row + left, static_cast<size_t>(right - left + 1) * sizeof(uint16_t));
            chunk_x0[idx] = static_cast<int16_t>(x1 + left);
            chunk_x1[idx] = static_cast<int16_t>(x1 + right);
            chunk_any = true;
        }

        const bool final_chunk = (y_end == y2);
        if (chunk_any || final_chunk) {
            portENTER_CRITICAL(&dirty_mux_);
            if (chunk_any) {
                frame_has_diff_ = true;
                for (int y = y_base; y <= y_end; ++y) {
                    const int idx = y - y_base;
                    if (chunk_x0[idx] <= chunk_x1[idx]) {
                        if (chunk_x0[idx] < dirty_x0_[y]) dirty_x0_[y] = chunk_x0[idx];
                        if (chunk_x1[idx] > dirty_x1_[y]) dirty_x1_[y] = chunk_x1[idx];
                    }
                }
            }
            if (final_chunk) {
                refresh_open_ = !is_last;
                if (is_last) {
                    first_flush_pending_ = false;
                    if (frame_has_diff_) {
                        notify_vsync = true;
                        frame_has_diff_ = false;
                    }
                }
            }
            portEXIT_CRITICAL(&dirty_mux_);
        }
    }

    if (notify_vsync) {
        TaskHandle_t th = notify_task_.load(std::memory_order_acquire);
        if (th != nullptr) {
            xTaskNotifyGive(th);
        }
    }

    const uint32_t dt = static_cast<uint32_t>(esp_timer_get_time() - t0);
    last_copy_us_.store(dt, std::memory_order_relaxed);
    uint32_t prev_max = max_copy_us_.load(std::memory_order_relaxed);
    if (dt > prev_max) {
        max_copy_us_.store(dt, std::memory_order_relaxed);
    }
    copy_us_sum_lo_.fetch_add(dt, std::memory_order_relaxed);
    copy_count_.fetch_add(1, std::memory_order_relaxed);
    flush_hooks_.fetch_add(1, std::memory_order_relaxed);
}

bool BaizeScreenMirror::Start(const std::string& host, uint16_t port) {
    if (!hook_attached_) {
        ESP_LOGW(TAG, "[MIRROR] Start rejected: display hook not attached");
        return false;
    }
    EnsureDeflateTables();
    if (active_.load()) {
        return true;
    }
    for (int i = 0; i < 40 && task_ != nullptr; ++i) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    if (task_ != nullptr) {
        ESP_LOGW(TAG, "[MIRROR] Previous sender task still exiting, start deferred");
        return false;
    }

    const size_t shadow_bytes = static_cast<size_t>(width_) * height_ * sizeof(uint16_t);
    uint16_t* sh = static_cast<uint16_t*>(heap_caps_calloc(1, shadow_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (sh == nullptr) {
        ESP_LOGE(TAG, "[MIRROR] PSRAM shadow allocation failed (%u B)", (unsigned)shadow_bytes);
        return false;
    }

    {
        std::lock_guard<std::mutex> lk(lifecycle_mtx_);
        portENTER_CRITICAL(&dirty_mux_);
        for (int y = 0; y < height_; ++y) {
            dirty_x0_[y] = INT16_MAX;
            dirty_x1_[y] = -1;
        }
        refresh_open_ = true;
        frame_has_diff_ = false;
        first_flush_pending_ = true;
        portEXIT_CRITICAL(&dirty_mux_);
        shadow_ = sh;
        send_frame_ = nullptr;
    }

    host_ = host;
    port_ = port;
    frames_ = 0;
    packets_ = 0;
    bytes_ = 0;
    key_frames_ = 0;
    send_errors_ = 0;
    enomem_retries_ = 0;
    max_datagram_ = 0;
    flush_hooks_ = 0;
    last_copy_us_ = 0;
    max_copy_us_ = 0;
    copy_us_sum_lo_ = 0;
    copy_count_ = 0;
    fps_x10_ = 0;
    force_key_.store(false, std::memory_order_release);
    notify_task_.store(nullptr, std::memory_order_release);

    active_.store(true, std::memory_order_release);
    run_.store(true, std::memory_order_release);

    if (request_full_redraw_) {
        request_full_redraw_();
    }

    // Priority 2 + tskNO_AFFINITY prevents Core 0 starvation during heavy LVGL/Watch redraws while staying < LVGL(3)/Audio(3,8)
    BaseType_t ok = xTaskCreatePinnedToCoreWithCaps([](void* arg) {
        static_cast<BaizeScreenMirror*>(arg)->SenderTaskLoop();
    }, "baize_mirror", 6144, this, 2, &task_, tskNO_AFFINITY, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (ok != pdPASS) {
        ESP_LOGE(TAG, "[MIRROR] Failed to create PSRAM-stack UDP sender task");
        active_.store(false);
        run_.store(false);
        std::lock_guard<std::mutex> lk(lifecycle_mtx_);
        heap_caps_free(shadow_);
        heap_caps_free(send_frame_);
        shadow_ = nullptr;
        send_frame_ = nullptr;
        task_ = nullptr;
        return false;
    }
    notify_task_.store(task_, std::memory_order_release);
    ESP_LOGI(TAG,
             "[MIRROR-START] UDP Deflate+Spool -> %s:%u | PSRAM shadow %ux%u RGB565 = %u B (in_psram=%d) | prio2 SMP (~27FPS) | free_sram=%lu min_sram=%lu free_psram=%lu",
             host_.c_str(), (unsigned)port_, (unsigned)width_, (unsigned)height_, (unsigned)shadow_bytes,
             (int)esp_ptr_external_ram(sh),
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    return true;
}

void BaizeScreenMirror::Stop(const char* reason) {
    notify_task_.store(nullptr, std::memory_order_release);
    bool was_active = active_.exchange(false, std::memory_order_acq_rel);
    run_.store(false);
    TaskHandle_t th = task_;
    if (th != nullptr) {
        xTaskNotifyGive(th);
    }
    if (!was_active && task_ == nullptr) {
        return;
    }
    for (int i = 0; i < 40 && task_ != nullptr; ++i) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    const uint32_t cnt = copy_count_.load(std::memory_order_relaxed);
    ESP_LOGI(TAG, "[MIRROR-STOP] reason=%s | frames=%lu packets=%lu bytes=%lu key=%lu errors=%lu retries=%lu max_dgram=%lu B | copy_us(last/avg/max)=%lu/%lu/%lu | free_psram=%lu",
             reason ? reason : "-",
             (unsigned long)frames_.load(), (unsigned long)packets_.load(), (unsigned long)bytes_.load(),
             (unsigned long)key_frames_.load(), (unsigned long)send_errors_.load(), (unsigned long)enomem_retries_.load(),
             (unsigned long)max_datagram_.load(),
             (unsigned long)last_copy_us_.load(),
             (unsigned long)(cnt ? (copy_us_sum_lo_.load(std::memory_order_relaxed) / cnt) : 0),
             (unsigned long)max_copy_us_.load(),
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
}

size_t BaizeScreenMirror::EncodeRowRle(const uint16_t* px, int count, uint8_t* out, size_t cap) {
    size_t o = 0;
    int i = 0;
    while (i < count) {
        int run = 1;
        while (i + run < count && run < 128 && px[i + run] == px[i]) ++run;
        if (run >= 2) {
            if (o + 3 > cap) return 0;
            out[o++] = static_cast<uint8_t>(0x80 | (run - 1));
            PutU16(out + o, px[i]);
            o += 2;
            i += run;
            continue;
        }
        int lit_start = i;
        int lit = 0;
        while (i < count && lit < 128) {
            if (i + 1 < count && px[i + 1] == px[i]) break;
            ++lit;
            ++i;
        }
        if (o + 1 + static_cast<size_t>(lit) * 2 > cap) return 0;
        out[o++] = static_cast<uint8_t>(lit - 1);
        for (int k = 0; k < lit; ++k) {
            PutU16(out + o, px[lit_start + k]);
            o += 2;
        }
    }
    return o;
}

void BaizeScreenMirror::SenderTaskLoop() {
    int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    sockaddr_in dst = {};
    dst.sin_family = AF_INET;
    dst.sin_port = htons(port_);
    inet_pton(AF_INET, host_.c_str(), &dst.sin_addr);

    uint8_t* spool = static_cast<uint8_t*>(heap_caps_malloc(kSpoolCap, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    uint8_t* win_buf = static_cast<uint8_t*>(heap_caps_malloc(kWinBufCap, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    int16_t* ht = static_cast<int16_t*>(heap_caps_malloc(kLzHashSize * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    int16_t* snap0 = static_cast<int16_t*>(heap_caps_malloc(height_ * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    int16_t* snap1 = static_cast<int16_t*>(heap_caps_malloc(height_ * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));

    if (sock < 0 || spool == nullptr || win_buf == nullptr || ht == nullptr || snap0 == nullptr || snap1 == nullptr) {
        ESP_LOGE(TAG, "[MIRROR] sender init failed (sock=%d spool=%p win=%p ht=%p)", sock, spool, win_buf, ht);
        run_.store(false);
        active_.store(false);
    } else {
        ESP_LOGI(TAG, "[MIRROR-TX] UDP Deflate+Spool ready -> %s:%u (spool=%u B, stack_in_psram=%d, free_psram=%lu)",
                 host_.c_str(), (unsigned)port_, (unsigned)kSpoolCap, (int)esp_ptr_external_ram(&sock),
                 (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    }

    int64_t last_send_ms = 0;
    int64_t next_key_ms = esp_timer_get_time() / 1000 + 200;
    bool need_initial_key = true;
    bool activity_since_key = false;
    uint16_t seq = 0;
    int64_t fps_win_start_ms = esp_timer_get_time() / 1000;
    uint32_t fps_win_frames = 0;

    auto transmit_datagram = [&](const uint8_t* dgram, size_t total, int* burst_counter) {
        int attempts = 0;
        while (run_.load(std::memory_order_relaxed)) {
            int r = sendto(sock, dgram, total, 0, reinterpret_cast<sockaddr*>(&dst), sizeof(dst));
            if (r == static_cast<int>(total)) {
                packets_.fetch_add(1, std::memory_order_relaxed);
                bytes_.fetch_add(static_cast<uint32_t>(total), std::memory_order_relaxed);
                if (total > max_datagram_.load(std::memory_order_relaxed)) {
                    max_datagram_.store(static_cast<uint32_t>(total), std::memory_order_relaxed);
                }
                break;
            }
            if ((errno == ENOMEM || errno == ENOBUFS || errno == EAGAIN) && attempts < 5) {
                ++attempts;
                enomem_retries_.fetch_add(1, std::memory_order_relaxed);
                vTaskDelay(std::max<TickType_t>(1, pdMS_TO_TICKS(2)));
                continue;
            }
            send_errors_.fetch_add(1, std::memory_order_relaxed);
            break;
        }
        if (++(*burst_counter) >= kBurstPacketsPerTick) {
            *burst_counter = 0;
            vTaskDelay(std::max<TickType_t>(1, pdMS_TO_TICKS(2)));
        }
    };

    while (run_.load(std::memory_order_relaxed)) {
        const int64_t now_before_wait = esp_timer_get_time() / 1000;
        const int64_t since_last = now_before_wait - last_send_ms;
        if (since_last < kMinFramePeriodMs) {
            vTaskDelay(std::max<TickType_t>(1, pdMS_TO_TICKS(static_cast<int>(kMinFramePeriodMs - since_last))));
        } else {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(24));
        }
        if (!run_.load(std::memory_order_relaxed)) {
            break;
        }

        // Wait briefly (up to 12 ms) if LVGL is mid-flush so we snapshot cleanly right at end-of-frame (!refresh_open_)
        bool any_marked = false;
        bool captured = false;
        for (int attempt = 0; attempt < 4 && run_.load(std::memory_order_relaxed); ++attempt) {
            int16_t tmp0[kMaxRows];
            int16_t tmp1[kMaxRows];
            portENTER_CRITICAL(&dirty_mux_);
            if (!first_flush_pending_ && (!refresh_open_ || attempt == 3)) {
                for (int y = 0; y < height_; ++y) {
                    tmp0[y] = dirty_x0_[y];
                    tmp1[y] = dirty_x1_[y];
                    dirty_x0_[y] = INT16_MAX;
                    dirty_x1_[y] = -1;
                }
                captured = true;
            }
            portEXIT_CRITICAL(&dirty_mux_);
            if (captured) {
                for (int y = 0; y < height_; ++y) {
                    snap0[y] = tmp0[y];
                    snap1[y] = tmp1[y];
                    if (tmp0[y] <= tmp1[y]) {
                        any_marked = true;
                    }
                }
                break;
            }
            ulTaskNotifyTake(pdTRUE, std::max<TickType_t>(1, pdMS_TO_TICKS(4)));
        }
        if (!captured) {
            continue;
        }

        const int64_t now_ms = esp_timer_get_time() / 1000;
        const bool forced_key = force_key_.exchange(false, std::memory_order_acq_rel);
        const bool key_due = now_ms >= next_key_ms;
        const bool key = forced_key || (need_initial_key && any_marked) || (key_due && (activity_since_key || any_marked));
        bool any = false;

        if (key) {
            for (int y = 0; y < height_; ++y) {
                snap0[y] = 0;
                snap1[y] = static_cast<int16_t>(width_ - 1);
            }
            any = true;
            need_initial_key = false;
            activity_since_key = false;
            next_key_ms = now_ms + kKeyRefreshPeriodMs;
            key_frames_.fetch_add(1, std::memory_order_relaxed);
        } else if (any_marked) {
            any = true;
            activity_since_key = true;
            if (key_due) {
                next_key_ms = now_ms + kKeyRefreshPeriodMs;
            }
        } else if (key_due) {
            next_key_ms = now_ms + kKeyRefreshPeriodMs;
        }

        if (fps_win_start_ms + 1000 <= now_ms) {
            uint32_t elapsed = static_cast<uint32_t>(now_ms - fps_win_start_ms);
            fps_x10_.store(elapsed > 0 ? (fps_win_frames * 10000u) / elapsed : 0u);
            fps_win_start_ms = now_ms;
            fps_win_frames = 0;
        }
        if (!any) {
            continue;
        }

        ++seq;
        last_send_ms = now_ms;

        // -------------------------------------------------------------------
        // Phase A: Pure-RAM Spool Encode (zero socket waits, ~2 ms full screen -> zero tearing!)
        // Spool entry layout: [u16 dgram_len][16B BM header][2B pkt_cnt slot][body_len B]
        // -------------------------------------------------------------------
        size_t spool_used = 0;
        int spooled_pkts = 0;
        bool spool_flushed_early = false;
        int burst = 0;

        auto drain_spool_early = [&]() {
            size_t off = 0;
            int idx = 0;
            while (off + 2 <= spool_used) {
                const uint16_t dlen = GetU16(spool + off);
                uint8_t* dg = spool + off + 2;
                const uint16_t body_len = static_cast<uint16_t>(dlen - kHeaderSize - kPktCntPrefix);
                // Strip the 2-byte pkt_cnt reservation when falling back to streaming drain (>56KB extreme noise)
                std::memmove(dg + kHeaderSize, dg + kHeaderSize + kPktCntPrefix, body_len);
                if (!spool_flushed_early && idx == 0) {
                    dg[3] |= kFlagFirst;
                }
                PutU16(dg + 14, body_len);
                transmit_datagram(dg, kHeaderSize + body_len, &burst);
                off += 2 + dlen;
                ++idx;
            }
            spool_used = 0;
            spooled_pkts = 0;
            spool_flushed_early = true;
        };

        int y = 0;
        while (y < height_ && run_.load(std::memory_order_relaxed)) {
            if (snap0[y] > snap1[y]) {
                ++y;
                continue;
            }
            int ya = y;
            int gx0 = snap0[y], gx1 = snap1[y];
            // Group contiguous dirty rows (allow <=2 clean bridge rows if span stays coherent to slash packet headers)
            while (y + 1 < height_) {
                if (snap0[y + 1] <= snap1[y + 1]) {
                    ++y;
                    gx0 = std::min<int>(gx0, snap0[y]);
                    gx1 = std::max<int>(gx1, snap1[y]);
                } else if (y + 2 < height_ && snap0[y + 2] <= snap1[y + 2]) {
                    y += 2;
                    gx0 = std::min<int>(gx0, snap0[y]);
                    gx1 = std::max<int>(gx1, snap1[y]);
                } else {
                    break;
                }
            }
            int yb = y;
            ++y;

            // Align full/near-full width spans (>= 264 px) to full width so encoder reads shadow_ zero-copy
            if (gx1 - gx0 + 1 >= (width_ - 56)) {
                gx0 = 0;
                gx1 = width_ - 1;
            }
            const int gw = gx1 - gx0 + 1;
            const size_t row_bytes = static_cast<size_t>(gw) * sizeof(uint16_t);
            const bool zero_copy_full = (gx0 == 0 && gw == width_);
            const int max_win_rows = zero_copy_full
                                         ? std::min<int>(255, static_cast<int>(kDeflateMaxWin / row_bytes))
                                         : std::max<int>(1, std::min<int>(255, static_cast<int>(kWinBufCap / row_bytes)));

            int ry = ya;
            while (ry <= yb && run_.load(std::memory_order_relaxed)) {
                const int avail_rows = std::min<int>(max_win_rows, yb - ry + 1);
                const uint8_t* raw_src = nullptr;
                if (zero_copy_full) {
                    raw_src = reinterpret_cast<const uint8_t*>(shadow_ + static_cast<size_t>(ry) * width_);
                } else {
                    for (int r = 0; r < avail_rows; ++r) {
                        const uint16_t* srow = shadow_ + static_cast<size_t>(ry + r) * width_ + gx0;
                        std::memcpy(win_buf + static_cast<size_t>(r) * row_bytes, srow, row_bytes);
                    }
                    raw_src = win_buf;
                }

                if (spool_used + 2 + kMaxDatagram > kSpoolCap || spooled_pkts >= 254) {
                    drain_spool_early();
                }

                uint8_t* dg = spool + spool_used + 2;
                uint8_t* body_dst = dg + kHeaderSize + kPktCntPrefix;
                int packed_rows = 0;
                uint8_t codec_flag = 0;
                const size_t body_len = PackRowsAutoCodec(
                    raw_src, avail_rows, row_bytes, body_dst, kMaxBodyWithCnt, ht, &packed_rows, &codec_flag);

                uint8_t flags = codec_flag;
                if (key) {
                    flags |= kFlagKey;
                }
                dg[0] = 'B';
                dg[1] = 'M';
                dg[2] = 1;
                dg[3] = flags;
                PutU16(dg + 4, seq);
                PutU16(dg + 6, static_cast<uint16_t>(ry));
                PutU16(dg + 8, static_cast<uint16_t>(packed_rows));
                PutU16(dg + 10, static_cast<uint16_t>(gx0));
                PutU16(dg + 12, static_cast<uint16_t>(gw));
                PutU16(dg + 14, static_cast<uint16_t>(kPktCntPrefix + body_len));
                dg[16] = 0;
                dg[17] = 0;

                const uint16_t dgram_len = static_cast<uint16_t>(kHeaderSize + kPktCntPrefix + body_len);
                PutU16(spool + spool_used, dgram_len);
                spool_used += 2 + dgram_len;
                ++spooled_pkts;
                ry += packed_rows;
            }
        }

        // -------------------------------------------------------------------
        // Phase B: Stamp exact (pkt_idx, pkt_total) + FIRST/EOF and drain to UDP
        // -------------------------------------------------------------------
        if (!spool_flushed_early && spooled_pkts > 0 && spooled_pkts <= 255) {
            size_t off = 0;
            int idx = 0;
            while (off + 2 <= spool_used) {
                const uint16_t dlen = GetU16(spool + off);
                uint8_t* dg = spool + off + 2;
                dg[3] |= kFlagPktCnt;
                if (idx == 0) {
                    dg[3] |= kFlagFirst;
                }
                if (idx == spooled_pkts - 1) {
                    dg[3] |= kFlagEof;
                }
                dg[kHeaderSize] = static_cast<uint8_t>(idx);
                dg[kHeaderSize + 1] = static_cast<uint8_t>(spooled_pkts);
                transmit_datagram(dg, dlen, &burst);
                off += 2 + dlen;
                ++idx;
            }
        } else if (spooled_pkts > 0) {
            size_t off = 0;
            int idx = 0;
            while (off + 2 <= spool_used) {
                const uint16_t dlen = GetU16(spool + off);
                uint8_t* dg = spool + off + 2;
                const uint16_t body_len = static_cast<uint16_t>(dlen - kHeaderSize - kPktCntPrefix);
                std::memmove(dg + kHeaderSize, dg + kHeaderSize + kPktCntPrefix, body_len);
                if (idx == spooled_pkts - 1) {
                    dg[3] |= kFlagEof;
                }
                PutU16(dg + 14, body_len);
                transmit_datagram(dg, kHeaderSize + body_len, &burst);
                off += 2 + dlen;
                ++idx;
            }
        }

        frames_.fetch_add(1, std::memory_order_relaxed);
        ++fps_win_frames;
    }

    notify_task_.store(nullptr, std::memory_order_release);
    if (sock >= 0) close(sock);
    if (spool) heap_caps_free(spool);
    if (win_buf) heap_caps_free(win_buf);
    if (ht) heap_caps_free(ht);
    if (snap0) heap_caps_free(snap0);
    if (snap1) heap_caps_free(snap1);
    active_.store(false, std::memory_order_release);
    // Small grace delay so any in-flight OnFlushStart completes before freeing PSRAM shadow_
    vTaskDelay(pdMS_TO_TICKS(10));
    {
        std::lock_guard<std::mutex> lk(lifecycle_mtx_);
        if (shadow_) heap_caps_free(shadow_);
        if (send_frame_) heap_caps_free(send_frame_);
        shadow_ = nullptr;
        send_frame_ = nullptr;
    }
    ESP_LOGI(TAG, "[MIRROR-TX] sender exited, PSRAM shadow+spool released (free_psram=%lu)",
             (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    task_ = nullptr;
    vTaskDeleteWithCaps(NULL);
}

BaizeMirrorStats BaizeScreenMirror::GetStats() const {
    BaizeMirrorStats s;
    s.active = active_.load(std::memory_order_relaxed);
    s.frames = frames_.load(std::memory_order_relaxed);
    s.packets = packets_.load(std::memory_order_relaxed);
    s.bytes = bytes_.load(std::memory_order_relaxed);
    s.key_frames = key_frames_.load(std::memory_order_relaxed);
    s.send_errors = send_errors_.load(std::memory_order_relaxed);
    s.enomem_retries = enomem_retries_.load(std::memory_order_relaxed);
    s.max_datagram = max_datagram_.load(std::memory_order_relaxed);
    s.flush_hooks = flush_hooks_.load(std::memory_order_relaxed);
    s.last_copy_us = last_copy_us_.load(std::memory_order_relaxed);
    s.max_copy_us = max_copy_us_.load(std::memory_order_relaxed);
    const uint32_t cnt = copy_count_.load(std::memory_order_relaxed);
    s.avg_copy_us = cnt ? (copy_us_sum_lo_.load(std::memory_order_relaxed) / cnt) : 0;
    s.fps = fps_x10_.load(std::memory_order_relaxed) / 10.0f;
    s.shadow_bytes = s.active ? static_cast<uint32_t>(width_ * height_ * 2) : 0;
    s.shadow_in_psram = s.active && shadow_ != nullptr && esp_ptr_external_ram(shadow_);
    return s;
}

int BaizeScreenMirror::FormatStatsJson(char* buf, size_t cap) const {
    BaizeMirrorStats s = GetStats();
    return snprintf(buf, cap,
                    "{\"active\":%s,\"fps\":%.1f,\"frames\":%lu,\"packets\":%lu,\"bytes\":%lu,\"key_frames\":%lu,"
                    "\"send_errors\":%lu,\"enomem_retries\":%lu,\"max_datagram\":%lu,\"flush_hooks\":%lu,"
                    "\"copy_us_last\":%lu,\"copy_us_avg\":%lu,\"copy_us_max\":%lu,\"shadow_bytes\":%lu,\"shadow_in_psram\":%s}",
                    s.active ? "true" : "false", s.fps,
                    (unsigned long)s.frames, (unsigned long)s.packets, (unsigned long)s.bytes, (unsigned long)s.key_frames,
                    (unsigned long)s.send_errors, (unsigned long)s.enomem_retries, (unsigned long)s.max_datagram,
                    (unsigned long)s.flush_hooks, (unsigned long)s.last_copy_us, (unsigned long)s.avg_copy_us,
                    (unsigned long)s.max_copy_us, (unsigned long)s.shadow_bytes, s.shadow_in_psram ? "true" : "false");
}
