#include "baize_vision.h"
#include "config.h"
#include "settings.h"

#include <freertos/idf_additions.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <img_converters.h>

#include <algorithm>
#include <cstring>

#define TAG "BaizeVision"

namespace {

struct PsramJpegSink {
    uint8_t* dst = nullptr;
    size_t capacity = 0;
    size_t written = 0;
    bool overflowed = false;
};

size_t WriteJpegToPsramCb(void* arg, size_t index, const void* data, size_t len) {
    auto* sink = static_cast<PsramJpegSink*>(arg);
    if (sink == nullptr || sink->dst == nullptr || data == nullptr || len == 0) {
        return 0;
    }
    if (index + len > sink->capacity) {
        sink->overflowed = true;
        if (index >= sink->capacity) {
            return 0;
        }
        len = sink->capacity - index;
    }
    memcpy(sink->dst + index, data, len);
    if (index + len > sink->written) {
        sink->written = index + len;
    }
    return len;
}

// Fast 2x2 anti-aliased box-filter downsampling: 640x480 Big-Endian RGB565 -> 320x240 Big-Endian RGB565
void DownsampleVgaToQvgaRgb565BE(const uint8_t* src, uint8_t* dst) {
    constexpr int kSrcW = 640;
    constexpr int kDstW = 320;
    constexpr int kDstH = 240;
    constexpr int kSrcStride = kSrcW * 2;

    for (int dy = 0; dy < kDstH; ++dy) {
        const uint8_t* row0 = src + (dy * 2) * kSrcStride;
        const uint8_t* row1 = row0 + kSrcStride;
        uint8_t* out = dst + dy * (kDstW * 2);

        for (int dx = 0; dx < kDstW; ++dx) {
            const uint8_t* p00 = row0 + dx * 4;
            const uint8_t* p01 = p00 + 2;
            const uint8_t* p10 = row1 + dx * 4;
            const uint8_t* p11 = p10 + 2;

            uint32_t r = (p00[0] & 0xF8) + (p01[0] & 0xF8) + (p10[0] & 0xF8) + (p11[0] & 0xF8);
            uint32_t g = (((p00[0] & 0x07) << 5) | ((p00[1] & 0xE0) >> 3)) +
                         (((p01[0] & 0x07) << 5) | ((p01[1] & 0xE0) >> 3)) +
                         (((p10[0] & 0x07) << 5) | ((p10[1] & 0xE0) >> 3)) +
                         (((p11[0] & 0x07) << 5) | ((p11[1] & 0xE0) >> 3));
            uint32_t b = ((p00[1] & 0x1F) << 3) + ((p01[1] & 0x1F) << 3) +
                         ((p10[1] & 0x1F) << 3) + ((p11[1] & 0x1F) << 3);

            r >>= 2;
            g >>= 2;
            b >>= 2;

            out[dx * 2]     = static_cast<uint8_t>((r & 0xF8) | (g >> 5));
            out[dx * 2 + 1] = static_cast<uint8_t>(((g & 0x1C) << 3) | (b >> 3));
        }
    }
}

} // namespace

void VisionPsramFrame::Release() {
    if (jpeg_buf != nullptr) {
        heap_caps_free(jpeg_buf);
        jpeg_buf = nullptr;
    }
    jpeg_len = 0;
}

BaizeVision::BaizeVision() = default;

BaizeVision::~BaizeVision() {
    if (task_handle_ != nullptr) {
        vTaskDeleteWithCaps(task_handle_);
        task_handle_ = nullptr;
    }
    ClearPendingUploads();
    if (qvga_rgb565_buf_ != nullptr) {
        heap_caps_free(qvga_rgb565_buf_);
        qvga_rgb565_buf_ = nullptr;
    }
    if (jpeg_encode_buf_ != nullptr) {
        heap_caps_free(jpeg_encode_buf_);
        jpeg_encode_buf_ = nullptr;
    }
    for (size_t i = 0; i < kRingSlotCount; ++i) {
        if (ring_slots_[i].jpeg_buf != nullptr) {
            heap_caps_free(ring_slots_[i].jpeg_buf);
            ring_slots_[i].jpeg_buf = nullptr;
        }
    }
    if (t1_candidate_.jpeg_buf != nullptr) {
        heap_caps_free(t1_candidate_.jpeg_buf);
        t1_candidate_.jpeg_buf = nullptr;
    }
}

int64_t BaizeVision::NowMs() {
    return esp_timer_get_time() / 1000;
}

void BaizeVision::EnsureLedOff() {
    if (ensure_led_off_cb_) {
        ensure_led_off_cb_();
    }
}

bool BaizeVision::Initialize(bool initial_vision_privacy,
                             std::function<void()> ensure_led_off_cb,
                             std::function<uint32_t()> get_mic_rms_cb,
                             std::function<bool()> get_vad_speaking_cb,
                             std::function<void()> on_upload_ready_cb,
                             std::function<void(uint32_t, bool)> on_hd_done_cb) {
    ensure_led_off_cb_ = std::move(ensure_led_off_cb);
    get_mic_rms_cb_ = std::move(get_mic_rms_cb);
    get_vad_speaking_cb_ = std::move(get_vad_speaking_cb);
    on_upload_ready_cb_ = std::move(on_upload_ready_cb);
    on_hd_done_cb_ = std::move(on_hd_done_cb);
    vision_privacy_.store(initial_vision_privacy);

    // 1. Strictly enforce XL9555 IO0_0 (CAMERA_LED) = 0 before touching DVP / SCCB
    EnsureLedOff();

    // 2. Allocate all ring & scratch buffers strictly in 8MB Octal PSRAM (0 bytes internal DMA SRAM)
    qvga_rgb565_buf_ = static_cast<uint8_t*>(
        heap_caps_malloc(320 * 240 * 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    jpeg_encode_buf_ = static_cast<uint8_t*>(
        heap_caps_malloc(kHdMaxJpegBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    t1_candidate_.jpeg_buf = static_cast<uint8_t*>(
        heap_caps_malloc(kQvgaMaxJpegBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));

    bool alloc_ok = (qvga_rgb565_buf_ != nullptr) &&
                    (jpeg_encode_buf_ != nullptr) &&
                    (t1_candidate_.jpeg_buf != nullptr);
    for (size_t i = 0; i < kRingSlotCount && alloc_ok; ++i) {
        ring_slots_[i].jpeg_buf = static_cast<uint8_t*>(
            heap_caps_malloc(kQvgaMaxJpegBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (ring_slots_[i].jpeg_buf == nullptr) {
            alloc_ok = false;
        }
    }
    if (!alloc_ok) {
        ESP_LOGE(TAG, "Failed to allocate PSRAM vision ring buffers");
        return false;
    }

    // 3. Fixed VGA (640x480) RGB565 configuration sharing existing I2C Bus 1 (I2C_NUM_1, GPIO4/5) via sccb-ng
    //    Contract Decision 1: NEVER call set_framesize dynamically at runtime!
    camera_config_t cam_cfg = {};
    cam_cfg.pin_d0 = BAIZE_CAMERA_D0;
    cam_cfg.pin_d1 = BAIZE_CAMERA_D1;
    cam_cfg.pin_d2 = BAIZE_CAMERA_D2;
    cam_cfg.pin_d3 = BAIZE_CAMERA_D3;
    cam_cfg.pin_d4 = BAIZE_CAMERA_D4;
    cam_cfg.pin_d5 = BAIZE_CAMERA_D5;
    cam_cfg.pin_d6 = BAIZE_CAMERA_D6;
    cam_cfg.pin_d7 = BAIZE_CAMERA_D7;
    cam_cfg.pin_xclk = BAIZE_CAMERA_XCLK;
    cam_cfg.pin_pclk = BAIZE_CAMERA_PCLK;
    cam_cfg.pin_vsync = BAIZE_CAMERA_VSYNC;
    cam_cfg.pin_href = BAIZE_CAMERA_HSYNC;
    cam_cfg.pin_pwdn = BAIZE_CAMERA_PWDN;
    cam_cfg.pin_reset = BAIZE_CAMERA_RESET;
    cam_cfg.pin_sccb_sda = -1; // Reuse existing i2c_master bus on I2C_MASTER_PORT (I2C_NUM_1)
    cam_cfg.pin_sccb_scl = -1;
    cam_cfg.sccb_i2c_port = I2C_MASTER_PORT;
    cam_cfg.xclk_freq_hz = BAIZE_CAMERA_XCLK_FREQ;
    cam_cfg.ledc_timer = LEDC_TIMER_0;
    cam_cfg.ledc_channel = LEDC_CHANNEL_0;
    cam_cfg.pixel_format = PIXFORMAT_RGB565;
    cam_cfg.frame_size = FRAMESIZE_VGA; // Fixed 640x480
    cam_cfg.jpeg_quality = 12;
    cam_cfg.fb_count = 2;
    cam_cfg.fb_location = CAMERA_FB_IN_PSRAM;
    cam_cfg.grab_mode = CAMERA_GRAB_LATEST;

    esp_err_t err = esp_camera_init(&cam_cfg);
    EnsureLedOff(); // Re-enforce IO0_0 = 0 right after camera init
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "GC2145 camera init failed (0x%x: %s), present=false (continuing audio boot)",
                 err, esp_err_to_name(err));
        camera_ready_.store(false);
        return false;
    }

    jpgSetRgb565BE(true);
    jpgSetChroma(CHROMA_420);

    sensor_t* s = esp_camera_sensor_get();
    if (s != nullptr) {
        Settings cfg("baize", false);
        bool hm = cfg.GetBool("cam_hmirror", false);
        bool vf = cfg.GetBool("cam_vflip", false);
        hmirror_.store(hm);
        vflip_.store(vf);
        s->set_hmirror(s, hm ? 1 : 0);
        s->set_vflip(s, vf ? 1 : 0);
        ESP_LOGI(TAG, "GC2145 ready on shared I2C1 (0x%02X, PID=0x%02X): fixed VGA 640x480 PSRAMx2, hmirror=%d vflip=%d, LED=OFF",
                 s->slv_addr, s->id.PID, (int)hm, (int)vf);
    }

    camera_ready_.store(true);
    sensor_pads_enabled_.store(true);

    if (!initial_vision_privacy) {
        std::lock_guard<std::mutex> lock(sensor_mutex_);
        ApplySensorStandbyLocked(true);
    } else {
        // Warm up 1 frame so AWB/AEC starts settling immediately
        camera_fb_t* warm = esp_camera_fb_get();
        if (warm != nullptr) {
            esp_camera_fb_return(warm);
        }
    }

    // Spawn low-priority background vision task on Core 0 at Priority 1 with stack in 8MB PSRAM
    // (Strictly below opus_codec=2, audio_output=3, audio_comm=3, MainEventLoop=4, audio_input=8@Core1)
    BaseType_t created = xTaskCreatePinnedToCoreWithCaps(
        [](void* arg) {
            static_cast<BaizeVision*>(arg)->VisionTaskLoop();
            vTaskDeleteWithCaps(nullptr);
        },
        "baize_vision",
        8192,
        this,
        1,
        &task_handle_,
        0,
        MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT
    );
    if (created != pdPASS) {
        ESP_LOGE(TAG, "Failed to spawn baize_vision background task");
        camera_ready_.store(false);
        return false;
    }

    ESP_LOGI(TAG, "BaizeVision started (Core0 Prio1, 8-slot PSRAM QVGA ring + 640x480 HD, vision_privacy=%d)",
             (int)initial_vision_privacy);
    return true;
}

void BaizeVision::ApplySensorStandbyLocked(bool sleep_mode) {
    if (!camera_ready_.load()) {
        return;
    }
    sensor_t* s = esp_camera_sensor_get();
    if (s == nullptr || s->set_reg == nullptr) {
        return;
    }
    EnsureLedOff();
    // GC2145 Page 0 Reg 0xF2 controls DVP Sync & Data output pad drivers:
    // 0x00 = physically tri-state / cut off DVP output signals (zero VSYNC interrupts / DMA traffic)
    // 0x0F = normal DVP output enabled
    s->set_reg(s, 0xFE, 0xFF, 0x00);
    s->set_reg(s, 0xF2, 0xFF, sleep_mode ? 0x00 : 0x0F);
    sensor_pads_enabled_.store(!sleep_mode);
    ESP_LOGI(TAG, "[VISION-PRIVACY] Driver-level GC2145 DVP pads %s (reg 0xF2=0x%02X, CAMERA_LED=0)",
             sleep_mode ? "CUT OFF (standby)" : "ENABLED (active)",
             sleep_mode ? 0x00 : 0x0F);
}

void BaizeVision::WipeRingAndCandidateLocked() {
    for (size_t i = 0; i < kRingSlotCount; ++i) {
        ring_slots_[i].valid = false;
        ring_slots_[i].jpeg_len = 0;
    }
    ring_head_ = 0;
    t1_candidate_.valid = false;
    t1_candidate_.uploaded = false;
    t1_candidate_.jpeg_len = 0;
    t1_candidate_.score = 0;
}

void BaizeVision::SetVisionPrivacy(bool enabled) {
    bool prev = vision_privacy_.exchange(enabled);
    if (!enabled) {
        pending_t0_turn_.store(0);
        pending_t2_fallback_turn_.store(0);
        t3_pending_.store(false);
        hd_pending_.store(false);
        test_pending_.store(false);
        {
            std::lock_guard<std::mutex> rlock(ring_mutex_);
            WipeRingAndCandidateLocked();
        }
        ClearPendingUploads();
        if (camera_ready_.load()) {
            std::lock_guard<std::mutex> slock(sensor_mutex_);
            ApplySensorStandbyLocked(true);
        }
    } else if (!prev && camera_ready_.load()) {
        {
            std::lock_guard<std::mutex> slock(sensor_mutex_);
            ApplySensorStandbyLocked(false);
        }
        if (task_handle_ != nullptr) {
            xTaskNotifyGive(task_handle_);
        }
    }
}

bool BaizeVision::SetOrientation(bool hmirror, bool vflip) {
    hmirror_.store(hmirror);
    vflip_.store(vflip);
    if (!camera_ready_.load()) {
        return false;
    }
    std::lock_guard<std::mutex> slock(sensor_mutex_);
    sensor_t* s = esp_camera_sensor_get();
    if (s == nullptr) {
        return false;
    }
    int r1 = s->set_hmirror(s, hmirror ? 1 : 0);
    int r2 = s->set_vflip(s, vflip ? 1 : 0);
    EnsureLedOff();
    ESP_LOGI(TAG, "Updated GC2145 orientation: hmirror=%d vflip=%d (rc=%d,%d)",
             (int)hmirror, (int)vflip, r1, r2);
    return (r1 == 0 && r2 == 0);
}

void BaizeVision::OnTurnStart(uint32_t turn_seq) {
    active_turn_seq_.store(turn_seq);
    speaking_active_.store(false);
    t3_pending_.store(false);
    pending_t2_fallback_turn_.store(0);
    int64_t now = NowMs();
    turn_start_ms_.store(now);
    last_voice_active_ms_.store(now);
    last_voice_pause_start_ms_.store(0);

    {
        std::lock_guard<std::mutex> rlock(ring_mutex_);
        t1_candidate_.valid = false;
        t1_candidate_.uploaded = false;
        t1_candidate_.score = 0;
        t1_candidate_.turn_seq = turn_seq;
    }

    if (!camera_ready_.load() || !vision_privacy_.load()) {
        listening_active_.store(false);
        return;
    }

    listening_active_.store(true);
    pending_t0_turn_.store(turn_seq);
    if (task_handle_ != nullptr) {
        xTaskNotifyGive(task_handle_);
    }
}

void BaizeVision::NotifyVoiceActivity(bool speaking, uint32_t mic_rms) {
    (void)mic_rms;
    int64_t now = NowMs();
    if (speaking) {
        last_voice_active_ms_.store(now);
        last_voice_pause_start_ms_.store(0);
    } else if (last_voice_pause_start_ms_.load() == 0) {
        last_voice_pause_start_ms_.store(now);
    }
}

void BaizeVision::OnListenStop(uint32_t turn_seq) {
    listening_active_.store(false);
    if (!camera_ready_.load() || !vision_privacy_.load()) {
        return;
    }

    int64_t now = NowMs();
    int64_t speech_end_ms = last_voice_active_ms_.load();
    if (speech_end_ms <= 0 || speech_end_ms > now || (now - speech_end_ms) > 2500) {
        speech_end_ms = now;
    }
    // Target lookback: ~200ms before speech ended
    uint32_t target_ts = static_cast<uint32_t>(std::max<int64_t>(0, speech_end_ms - 200));

    bool queued_t2_from_ring = false;
    {
        std::lock_guard<std::mutex> rlock(ring_mutex_);
        // 1. Flush T1_peak if captured during LISTENING and not yet uploaded
        if (t1_candidate_.valid && !t1_candidate_.uploaded &&
            t1_candidate_.turn_seq == turn_seq && t1_candidate_.jpeg_len > 0) {
            t1_candidate_.uploaded = true;
            EnqueueJpegCopy(turn_seq, "T1_peak", kVisionAnchorT1Peak,
                            320, 240, t1_candidate_.ts_ms,
                            t1_candidate_.jpeg_buf, t1_candidate_.jpeg_len);
        }

        // 2. Look back into 8-slot PSRAM circular buffer for the frame closest to (speech_end - 200ms)
        int best_idx = -1;
        uint32_t best_diff = UINT32_MAX;
        for (size_t i = 0; i < kRingSlotCount; ++i) {
            const auto& slot = ring_slots_[i];
            if (!slot.valid || slot.jpeg_len == 0 || slot.turn_seq != turn_seq) {
                continue;
            }
            uint32_t diff = (slot.ts_ms >= target_ts) ? (slot.ts_ms - target_ts) : (target_ts - slot.ts_ms);
            if (diff < best_diff) {
                best_diff = diff;
                best_idx = static_cast<int>(i);
            }
        }
        if (best_idx >= 0) {
            const auto& chosen = ring_slots_[best_idx];
            EnqueueJpegCopy(turn_seq, "T2_end", kVisionAnchorT2End,
                            320, 240, chosen.ts_ms,
                            chosen.jpeg_buf, chosen.jpeg_len);
            queued_t2_from_ring = true;
            ESP_LOGI(TAG, "T2_end extracted from PSRAM ring (turn=%lu, slot=%d, ts=%lu, target=%lu, bytes=%u)",
                     (unsigned long)turn_seq, best_idx, (unsigned long)chosen.ts_ms,
                     (unsigned long)target_ts, (unsigned)chosen.jpeg_len);
        }
    }

    if (!queued_t2_from_ring) {
        pending_t2_fallback_turn_.store(turn_seq);
        if (task_handle_ != nullptr) {
            xTaskNotifyGive(task_handle_);
        }
    }
}

void BaizeVision::OnSpeakingStart(uint32_t turn_seq) {
    listening_active_.store(false);
    if (!camera_ready_.load() || !vision_privacy_.load()) {
        speaking_active_.store(false);
        t3_pending_.store(false);
        return;
    }
    speaking_turn_seq_.store(turn_seq);
    speaking_start_ms_.store(NowMs());
    speaking_active_.store(true);
    t3_pending_.store(true);
    if (task_handle_ != nullptr) {
        xTaskNotifyGive(task_handle_);
    }
}

void BaizeVision::OnTurnIdle() {
    listening_active_.store(false);
    speaking_active_.store(false);
    t3_pending_.store(false);
}

bool BaizeVision::RequestHdCapture(uint32_t turn_seq, int delay_ms) {
    if (!camera_ready_.load() || !vision_privacy_.load()) {
        ESP_LOGW(TAG, "Rejected capture_hd (camera_ready=%d, vision_privacy=%d)",
                 (int)camera_ready_.load(), (int)vision_privacy_.load());
        return false;
    }
    int clamped_ms = std::clamp(delay_ms, 200, 4000);
    hd_turn_seq_.store(turn_seq);
    hd_due_ms_.store(NowMs() + clamped_ms);
    hd_pending_.store(true);
    if (task_handle_ != nullptr) {
        xTaskNotifyGive(task_handle_);
    }
    ESP_LOGI(TAG, "Armed 640x480 HD capture in %d ms (turn=%lu, CAMERA_LED=0)",
             clamped_ms, (unsigned long)turn_seq);
    return true;
}

bool BaizeVision::RequestTestCapture(uint32_t turn_seq, bool hd) {
    if (!camera_ready_.load() || !vision_privacy_.load()) {
        ESP_LOGW(TAG, "Rejected test capture (camera_ready=%d, vision_privacy=%d)",
                 (int)camera_ready_.load(), (int)vision_privacy_.load());
        return false;
    }
    test_turn_seq_.store(turn_seq);
    test_is_hd_.store(hd);
    test_pending_.store(true);
    if (task_handle_ != nullptr) {
        xTaskNotifyGive(task_handle_);
    }
    return true;
}

bool BaizeVision::RequestSilentCapture(uint32_t turn_seq,
                                       std::function<void(bool ok, uint16_t frame_id)> on_queued_cb) {
    if (!camera_ready_.load() || !vision_privacy_.load()) {
        ESP_LOGI(TAG, "Skipped silent capture (camera_ready=%d, vision_privacy=%d)",
                 (int)camera_ready_.load(), (int)vision_privacy_.load());
        return false;
    }
    {
        std::lock_guard<std::mutex> ulock(upload_mutex_);
        on_silent_queued_cb_ = std::move(on_queued_cb);
    }
    silent_turn_seq_.store(turn_seq);
    silent_pending_.store(true);
    if (task_handle_ != nullptr) {
        xTaskNotifyGive(task_handle_);
    }
    return true;
}

bool BaizeVision::CaptureQvgaJpegToBuffer(uint8_t quality, uint8_t* out_psram_buf, size_t max_out,
                                          size_t& out_len, uint32_t& out_ts_ms, bool flush_stale) {
    out_len = 0;
    if (!camera_ready_.load() || !vision_privacy_.load() || !sensor_pads_enabled_.load()) {
        return false;
    }

    camera_fb_t* fb = nullptr;
    {
        std::lock_guard<std::mutex> slock(sensor_mutex_);
        if (!vision_privacy_.load() || !sensor_pads_enabled_.load()) {
            return false;
        }
        EnsureLedOff();
        if (flush_stale && esp_camera_available_frames()) {
            camera_fb_t* stale = esp_camera_fb_get();
            if (stale != nullptr) {
                esp_camera_fb_return(stale);
            }
        }
        fb = esp_camera_fb_get();
        if (fb == nullptr) {
            ESP_LOGW(TAG, "esp_camera_fb_get returned nullptr");
            return false;
        }
        out_ts_ms = static_cast<uint32_t>(NowMs());
        if (fb->width == 640 && fb->height == 480 && fb->len >= 640 * 480 * 2) {
            DownsampleVgaToQvgaRgb565BE(fb->buf, qvga_rgb565_buf_);
            esp_camera_fb_return(fb); // Return DMA buffer immediately (<2ms hold!)
        } else {
            ESP_LOGW(TAG, "Unexpected fb geometry %ux%u len=%u",
                     (unsigned)fb->width, (unsigned)fb->height, (unsigned)fb->len);
            esp_camera_fb_return(fb);
            return false;
        }
    }

    PsramJpegSink sink{out_psram_buf, max_out, 0, false};
    bool ok = fmt2jpg_cb(qvga_rgb565_buf_, 320 * 240 * 2, 320, 240,
                         PIXFORMAT_RGB565, quality, WriteJpegToPsramCb, &sink);
    if (!ok || sink.overflowed || sink.written < 64) {
        ESP_LOGW(TAG, "QVGA fmt2jpg_cb failed (ok=%d overflow=%d bytes=%u)",
                 (int)ok, (int)sink.overflowed, (unsigned)sink.written);
        return false;
    }
    out_len = sink.written;
    return true;
}

bool BaizeVision::CaptureHdVgaJpegToPsram(uint8_t quality, uint8_t*& out_psram_buf,
                                          size_t& out_len, uint32_t& out_ts_ms) {
    out_psram_buf = nullptr;
    out_len = 0;
    if (!camera_ready_.load() || !vision_privacy_.load() || !sensor_pads_enabled_.load()) {
        return false;
    }

    constexpr size_t kVgaRgbBytes = 640 * 480 * 2;
    uint8_t* raw_copy = static_cast<uint8_t*>(
        heap_caps_malloc(kVgaRgbBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (raw_copy == nullptr) {
        ESP_LOGE(TAG, "Failed to alloc temporary 600KB PSRAM buffer for HD frame copy");
        return false;
    }

    {
        std::lock_guard<std::mutex> slock(sensor_mutex_);
        if (!vision_privacy_.load() || !sensor_pads_enabled_.load()) {
            heap_caps_free(raw_copy);
            return false;
        }
        EnsureLedOff();
        // Flush 1 stale frame so auto-exposure reflects the steady close-up subject
        camera_fb_t* stale = esp_camera_fb_get();
        if (stale != nullptr) {
            esp_camera_fb_return(stale);
        }
        vTaskDelay(pdMS_TO_TICKS(40));
        camera_fb_t* fb = esp_camera_fb_get();
        if (fb == nullptr || fb->width != 640 || fb->height != 480 || fb->len < kVgaRgbBytes) {
            if (fb != nullptr) {
                esp_camera_fb_return(fb);
            }
            heap_caps_free(raw_copy);
            ESP_LOGW(TAG, "HD 640x480 frame grab failed");
            return false;
        }
        out_ts_ms = static_cast<uint32_t>(NowMs());
        memcpy(raw_copy, fb->buf, kVgaRgbBytes);
        esp_camera_fb_return(fb); // Return DMA buffer immediately (<1.5ms hold!)
        EnsureLedOff();
    }

    PsramJpegSink sink{jpeg_encode_buf_, kHdMaxJpegBytes, 0, false};
    bool ok = fmt2jpg_cb(raw_copy, kVgaRgbBytes, 640, 480,
                         PIXFORMAT_RGB565, quality, WriteJpegToPsramCb, &sink);
    heap_caps_free(raw_copy);

    if (!ok || sink.overflowed || sink.written < 128) {
        ESP_LOGW(TAG, "HD 640x480 fmt2jpg_cb failed (ok=%d overflow=%d bytes=%u)",
                 (int)ok, (int)sink.overflowed, (unsigned)sink.written);
        return false;
    }

    uint8_t* exact_buf = static_cast<uint8_t*>(
        heap_caps_malloc(sink.written, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (exact_buf == nullptr) {
        return false;
    }
    memcpy(exact_buf, jpeg_encode_buf_, sink.written);
    out_psram_buf = exact_buf;
    out_len = sink.written;
    return true;
}

uint16_t BaizeVision::EnqueueJpegCopy(uint32_t turn_seq, const char* anchor, uint8_t anchor_code,
                                      uint16_t width, uint16_t height, uint32_t ts_ms,
                                      const uint8_t* jpeg_data, size_t jpeg_len) {
    if (!vision_privacy_.load() || jpeg_data == nullptr || jpeg_len == 0) {
        return 0;
    }
    uint8_t* copy = static_cast<uint8_t*>(
        heap_caps_malloc(jpeg_len, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (copy == nullptr) {
        ESP_LOGW(TAG, "PSRAM alloc failed for upload copy (%u B)", (unsigned)jpeg_len);
        return 0;
    }
    memcpy(copy, jpeg_data, jpeg_len);
    return EnqueueOwnedPsramJpeg(turn_seq, anchor, anchor_code, width, height, ts_ms, copy, jpeg_len);
}

uint16_t BaizeVision::EnqueueOwnedPsramJpeg(uint32_t turn_seq, const char* anchor, uint8_t anchor_code,
                                            uint16_t width, uint16_t height, uint32_t ts_ms,
                                            uint8_t* owned_psram_buf, size_t jpeg_len) {
    if (!vision_privacy_.load()) {
        if (owned_psram_buf != nullptr) {
            heap_caps_free(owned_psram_buf);
        }
        return 0;
    }

    uint16_t fid = next_frame_id_.fetch_add(1);
    if (fid == 0) {
        fid = next_frame_id_.fetch_add(1);
    }

    {
        std::lock_guard<std::mutex> ulock(upload_mutex_);
        // Bound queue to 6 frames; never evict an in-progress frame at front (tx_offset > 0 or meta_start_sent)
        while (upload_queue_.size() >= 6) {
            if (upload_queue_.size() > 1 &&
                (upload_queue_.front().meta_start_sent || upload_queue_.front().tx_offset > 0)) {
                upload_queue_[1].Release();
                upload_queue_.erase(upload_queue_.begin() + 1);
            } else if (!upload_queue_.front().meta_start_sent && upload_queue_.front().tx_offset == 0) {
                upload_queue_.front().Release();
                upload_queue_.pop_front();
            } else {
                break;
            }
        }
        VisionPsramFrame frame;
        frame.frame_id = fid;
        frame.turn_seq = turn_seq;
        frame.anchor = anchor ? anchor : "T0_init";
        frame.anchor_code = anchor_code;
        frame.width = width;
        frame.height = height;
        frame.ts_ms = ts_ms;
        frame.jpeg_buf = owned_psram_buf;
        frame.jpeg_len = jpeg_len;
        upload_queue_.push_back(std::move(frame));
    }

    if (on_upload_ready_cb_) {
        on_upload_ready_cb_();
    }
    return fid;
}

bool BaizeVision::PeekActiveUpload(VisionPsramFrame*& out_frame) {
    std::lock_guard<std::mutex> ulock(upload_mutex_);
    if (upload_queue_.empty()) {
        out_frame = nullptr;
        return false;
    }
    out_frame = &upload_queue_.front();
    return true;
}

void BaizeVision::PopCompletedUpload() {
    std::lock_guard<std::mutex> ulock(upload_mutex_);
    if (!upload_queue_.empty()) {
        upload_queue_.front().Release();
        upload_queue_.pop_front();
    }
}

void BaizeVision::ClearPendingUploads() {
    std::lock_guard<std::mutex> ulock(upload_mutex_);
    for (auto& item : upload_queue_) {
        item.Release();
    }
    upload_queue_.clear();
}

bool BaizeVision::HasPendingUploads() const {
    std::lock_guard<std::mutex> ulock(upload_mutex_);
    return !upload_queue_.empty();
}

void BaizeVision::VisionTaskLoop() {
    int64_t last_ring_sample_ms = 0;

    while (true) {
        if (!vision_privacy_.load()) {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(500));
            continue;
        }

        if (!sensor_pads_enabled_.load()) {
            std::lock_guard<std::mutex> slock(sensor_mutex_);
            if (vision_privacy_.load()) {
                ApplySensorStandbyLocked(false);
                vTaskDelay(pdMS_TO_TICKS(40));
                camera_fb_t* warm = esp_camera_fb_get();
                if (warm != nullptr) {
                    esp_camera_fb_return(warm);
                }
            }
        }

        int64_t now = NowMs();

        // 1. High-priority T0 initial anchor right after wake (<200ms)
        uint32_t t0_turn = pending_t0_turn_.exchange(0);
        if (t0_turn != 0 && vision_privacy_.load()) {
            size_t jpg_len = 0;
            uint32_t ts_ms = 0;
            if (CaptureQvgaJpegToBuffer(78, jpeg_encode_buf_, kQvgaMaxJpegBytes, jpg_len, ts_ms, true)) {
                {
                    std::lock_guard<std::mutex> rlock(ring_mutex_);
                    auto& slot = ring_slots_[ring_head_];
                    memcpy(slot.jpeg_buf, jpeg_encode_buf_, jpg_len);
                    slot.jpeg_len = jpg_len;
                    slot.ts_ms = ts_ms;
                    slot.mic_rms = get_mic_rms_cb_ ? get_mic_rms_cb_() : 0;
                    slot.turn_seq = t0_turn;
                    slot.valid = true;
                    ring_head_ = (ring_head_ + 1) % kRingSlotCount;
                }
                EnqueueJpegCopy(t0_turn, "T0_init", kVisionAnchorT0Init,
                                320, 240, ts_ms, jpeg_encode_buf_, jpg_len);
                last_ring_sample_ms = NowMs();
                ESP_LOGI(TAG, "Captured & queued T0_init (turn=%lu, 320x240, %u B)",
                         (unsigned long)t0_turn, (unsigned)jpg_len);
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // 2. Fallback T2 capture if ultra-short turn had no buffered ring slot yet
        uint32_t t2_fb_turn = pending_t2_fallback_turn_.exchange(0);
        if (t2_fb_turn != 0 && vision_privacy_.load()) {
            size_t jpg_len = 0;
            uint32_t ts_ms = 0;
            if (CaptureQvgaJpegToBuffer(78, jpeg_encode_buf_, kQvgaMaxJpegBytes, jpg_len, ts_ms, false)) {
                EnqueueJpegCopy(t2_fb_turn, "T2_end", kVisionAnchorT2End,
                                320, 240, ts_ms, jpeg_encode_buf_, jpg_len);
                ESP_LOGI(TAG, "Captured fallback T2_end (turn=%lu, 320x240, %u B)",
                         (unsigned long)t2_fb_turn, (unsigned)jpg_len);
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // 2.5 Round 6 silent comfort capture (320x240 QVGA, anchor="silent", CAMERA_LED=0)
        if (silent_pending_.exchange(false)) {
            uint32_t s_turn = silent_turn_seq_.load();
            uint16_t fid = 0;
            bool ok = false;
            if (vision_privacy_.load()) {
                size_t jpg_len = 0;
                uint32_t ts_ms = 0;
                if (CaptureQvgaJpegToBuffer(80, jpeg_encode_buf_, kQvgaMaxJpegBytes, jpg_len, ts_ms, true)) {
                    fid = EnqueueJpegCopy(s_turn, "silent", kVisionAnchorTouch,
                                          320, 240, ts_ms, jpeg_encode_buf_, jpg_len);
                    ok = (fid != 0);
                    ESP_LOGI(TAG, "Captured & queued silent comfort frame #%u (turn=%lu, 320x240, %u B, anchor='silent')",
                             (unsigned)fid, (unsigned long)s_turn, (unsigned)jpg_len);
                }
            }
            std::function<void(bool, uint16_t)> cb;
            {
                std::lock_guard<std::mutex> ulock(upload_mutex_);
                cb = std::move(on_silent_queued_cb_);
                on_silent_queued_cb_ = nullptr;
            }
            if (cb) {
                cb(ok, fid);
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // 3. Diagnostic test capture (320x240 or 640x480)
        if (test_pending_.exchange(false) && vision_privacy_.load()) {
            uint32_t t_turn = test_turn_seq_.load();
            if (test_is_hd_.load()) {
                uint8_t* hd_buf = nullptr;
                size_t hd_len = 0;
                uint32_t ts_ms = 0;
                if (CaptureHdVgaJpegToPsram(86, hd_buf, hd_len, ts_ms)) {
                    EnqueueOwnedPsramJpeg(t_turn, "hd", kVisionAnchorHd, 640, 480, ts_ms, hd_buf, hd_len);
                    ESP_LOGI(TAG, "Diagnostic HD 640x480 capture queued (%u B)", (unsigned)hd_len);
                }
            } else {
                size_t jpg_len = 0;
                uint32_t ts_ms = 0;
                if (CaptureQvgaJpegToBuffer(80, jpeg_encode_buf_, kQvgaMaxJpegBytes, jpg_len, ts_ms, true)) {
                    EnqueueJpegCopy(t_turn, "T0_init", kVisionAnchorT0Init,
                                    320, 240, ts_ms, jpeg_encode_buf_, jpg_len);
                    ESP_LOGI(TAG, "Diagnostic QVGA 320x240 capture queued (%u B)", (unsigned)jpg_len);
                }
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // 4. Scheduled 640x480 HD diagnosis re-capture (baize.capture_hd, quality=86)
        if (hd_pending_.load() && now >= hd_due_ms_.load()) {
            hd_pending_.store(false);
            uint32_t h_turn = hd_turn_seq_.load();
            uint8_t* hd_buf = nullptr;
            size_t hd_len = 0;
            uint32_t ts_ms = 0;
            bool ok = CaptureHdVgaJpegToPsram(86, hd_buf, hd_len, ts_ms);
            if (ok && hd_buf != nullptr) {
                EnqueueOwnedPsramJpeg(h_turn, "hd", kVisionAnchorHd, 640, 480, ts_ms, hd_buf, hd_len);
                ESP_LOGI(TAG, "Captured & queued 640x480 HD diagnosis frame (turn=%lu, %u B, q=86)",
                         (unsigned long)h_turn, (unsigned)hd_len);
            }
            if (on_hd_done_cb_) {
                on_hd_done_cb_(h_turn, ok);
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // 5. T3 empathy feedback capture (~2.5s after entering SPEAKING)
        if (t3_pending_.load() && speaking_active_.load() &&
            (now - speaking_start_ms_.load()) >= 2500) {
            t3_pending_.store(false);
            uint32_t s_turn = speaking_turn_seq_.load();
            size_t jpg_len = 0;
            uint32_t ts_ms = 0;
            if (CaptureQvgaJpegToBuffer(76, jpeg_encode_buf_, kQvgaMaxJpegBytes, jpg_len, ts_ms, true)) {
                EnqueueJpegCopy(s_turn, "T3_empathy", kVisionAnchorT3Empathy,
                                320, 240, ts_ms, jpeg_encode_buf_, jpg_len);
                ESP_LOGI(TAG, "Captured & queued T3_empathy (+2.5s speaking, turn=%lu, %u B)",
                         (unsigned long)s_turn, (unsigned)jpg_len);
            }
            vTaskDelay(pdMS_TO_TICKS(10));
            continue;
        }

        // 6. LISTENING 220ms PSRAM circular ring sampling + T1 mid-sentence peak/micro-pause rolling update
        if (listening_active_.load() && (now - last_ring_sample_ms) >= 220) {
            uint32_t cur_turn = active_turn_seq_.load();
            uint32_t mic_rms = get_mic_rms_cb_ ? get_mic_rms_cb_() : 0;
            bool speaking = get_vad_speaking_cb_ ? get_vad_speaking_cb_() : false;
            NotifyVoiceActivity(speaking, mic_rms);

            size_t jpg_len = 0;
            uint32_t ts_ms = 0;
            if (CaptureQvgaJpegToBuffer(76, jpeg_encode_buf_, kQvgaMaxJpegBytes, jpg_len, ts_ms, false)) {
                last_ring_sample_ms = NowMs();
                bool upload_t1_mid = false;
                uint32_t t1_ts = 0;
                size_t t1_len = 0;

                {
                    std::lock_guard<std::mutex> rlock(ring_mutex_);
                    auto& slot = ring_slots_[ring_head_];
                    memcpy(slot.jpeg_buf, jpeg_encode_buf_, jpg_len);
                    slot.jpeg_len = jpg_len;
                    slot.ts_ms = ts_ms;
                    slot.mic_rms = mic_rms;
                    slot.turn_seq = cur_turn;
                    slot.valid = true;
                    ring_head_ = (ring_head_ + 1) % kRingSlotCount;

                    // Update T1 mid-sentence peak / 300-500ms breath micro-pause candidate
                    int64_t elapsed_turn_ms = last_ring_sample_ms - turn_start_ms_.load();
                    if (elapsed_turn_ms >= 350 && t1_candidate_.turn_seq == cur_turn && !t1_candidate_.uploaded) {
                        uint32_t score = speaking ? (mic_rms + 200) : (mic_rms / 2);
                        int64_t pause_start = last_voice_pause_start_ms_.load();
                        int64_t last_voice = last_voice_active_ms_.load();
                        if (!speaking && pause_start > 0 && last_voice > turn_start_ms_.load()) {
                            int64_t pause_dur = last_ring_sample_ms - pause_start;
                            if (pause_dur >= 280 && pause_dur <= 550) {
                                // Breath micro-pause bonus right after active speech
                                score += 900;
                            }
                        }
                        if (score > t1_candidate_.score && score >= 250) {
                            memcpy(t1_candidate_.jpeg_buf, jpeg_encode_buf_, jpg_len);
                            t1_candidate_.jpeg_len = jpg_len;
                            t1_candidate_.ts_ms = ts_ms;
                            t1_candidate_.score = score;
                            t1_candidate_.valid = true;
                        }
                        if (elapsed_turn_ms >= 1500 && t1_candidate_.valid && !t1_candidate_.uploaded) {
                            t1_candidate_.uploaded = true;
                            upload_t1_mid = true;
                            t1_ts = t1_candidate_.ts_ms;
                            t1_len = t1_candidate_.jpeg_len;
                        }
                    }
                }

                if (upload_t1_mid) {
                    std::lock_guard<std::mutex> rlock(ring_mutex_);
                    EnqueueJpegCopy(cur_turn, "T1_peak", kVisionAnchorT1Peak,
                                    320, 240, t1_ts, t1_candidate_.jpeg_buf, t1_len);
                    ESP_LOGI(TAG, "Queued mid-sentence T1_peak (turn=%lu, score=%lu, %u B)",
                             (unsigned long)cur_turn, (unsigned long)t1_candidate_.score, (unsigned)t1_len);
                }
            }
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }

        // Compute adaptive sleep until next scheduled event
        uint32_t wait_ms = 120;
        if (listening_active_.load()) {
            int64_t rem = 220 - (NowMs() - last_ring_sample_ms);
            wait_ms = static_cast<uint32_t>(std::clamp<int64_t>(rem, 15, 220));
        } else if (hd_pending_.load()) {
            int64_t rem = hd_due_ms_.load() - NowMs();
            wait_ms = static_cast<uint32_t>(std::clamp<int64_t>(rem, 10, 200));
        } else if (t3_pending_.load() && speaking_active_.load()) {
            int64_t rem = 2500 - (NowMs() - speaking_start_ms_.load());
            wait_ms = static_cast<uint32_t>(std::clamp<int64_t>(rem, 20, 250));
        } else {
            wait_ms = 300;
        }
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(wait_ms));
    }
}
