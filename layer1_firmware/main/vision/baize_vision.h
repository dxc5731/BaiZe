#ifndef BAIZE_VISION_H
#define BAIZE_VISION_H

#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <esp_camera.h>

#include <atomic>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>
#include <string>

enum BaizeVisionAnchorCode : uint8_t {
    kVisionAnchorT0Init     = 0,
    kVisionAnchorT1Peak     = 1,
    kVisionAnchorT2End      = 2,
    kVisionAnchorT3Empathy  = 3,
    kVisionAnchorTouch      = 4,
    kVisionAnchorHd         = 5,
    kVisionAnchorProactive  = 6,
};

struct VisionPsramFrame {
    uint16_t frame_id = 0;
    uint32_t turn_seq = 0;
    std::string anchor;
    uint8_t anchor_code = 0;
    uint16_t width = 0;
    uint16_t height = 0;
    uint32_t ts_ms = 0;
    uint8_t* jpeg_buf = nullptr; // Allocated in 8MB PSRAM (MALLOC_CAP_SPIRAM)
    size_t jpeg_len = 0;
    size_t tx_offset = 0;
    uint8_t tx_chunk_idx = 0;
    bool meta_start_sent = false;

    void Release();
};

class BaizeVision {
public:
    static constexpr size_t kRingSlotCount = 4;
    static constexpr size_t kQvgaMaxJpegBytes = 16 * 1024;
    static constexpr size_t kHdMaxJpegBytes = 64 * 1024;
    static constexpr size_t kUploadChunkBytes = 4096;

    BaizeVision();
    ~BaizeVision();

    bool Initialize(bool initial_vision_privacy,
                    std::function<void()> ensure_led_off_cb,
                    std::function<uint32_t()> get_mic_rms_cb,
                    std::function<bool()> get_vad_speaking_cb,
                    std::function<void()> on_upload_ready_cb,
                    std::function<void(uint32_t, bool)> on_hd_done_cb = nullptr);

    bool IsReady() const { return camera_ready_.load(); }
    bool GetVisionPrivacy() const { return vision_privacy_.load(); }

    // Driver-level privacy switch ("灵眸开合"): false disables GC2145 DVP pads, clears PSRAM buffers & halts capture
    void SetVisionPrivacy(bool enabled);

    // Orientation control (persisted by caller in NVS "baize")
    bool SetOrientation(bool hmirror, bool vflip);
    bool GetHMirror() const { return hmirror_.load(); }
    bool GetVFlip() const { return vflip_.load(); }

    // Four-anchor dialogue lifecycle hooks
    void OnTurnStart(uint32_t turn_seq);
    void OnListenStop(uint32_t turn_seq);
    void OnSpeakingStart(uint32_t turn_seq);
    void OnTurnIdle();
    void NotifyVoiceActivity(bool speaking, uint32_t mic_rms);

    // High-definition 640x480 un-downsampled re-capture (quality=86)
    bool RequestHdCapture(uint32_t turn_seq, int delay_ms = 1200);

    // Diagnostic one-shot capture for orientation & hardware verification
    bool RequestTestCapture(uint32_t turn_seq, bool hd = false);

    // Round 6: Silent 320x240 QVGA capture (anchor="silent", CAMERA_LED=0) for silent_comfort / hug_rock
    bool RequestSilentCapture(uint32_t turn_seq,
                              std::function<void(bool ok, uint16_t frame_id)> on_queued_cb = nullptr);

    // Called solely from Application::MainEventLoop to stream 4KB chunks without blocking Opus audio
    bool PeekActiveUpload(VisionPsramFrame*& out_frame);
    void PopCompletedUpload();
    void ClearPendingUploads();
    bool HasPendingUploads() const;

private:
    struct RingSlot {
        uint8_t* jpeg_buf = nullptr;
        size_t jpeg_len = 0;
        uint32_t ts_ms = 0;
        uint32_t mic_rms = 0;
        uint32_t turn_seq = 0;
        bool valid = false;
    };

    struct T1Candidate {
        uint8_t* jpeg_buf = nullptr;
        size_t jpeg_len = 0;
        uint32_t ts_ms = 0;
        uint32_t score = 0;
        uint32_t turn_seq = 0;
        bool valid = false;
        bool uploaded = false;
    };

    std::atomic<bool> camera_ready_{false};
    std::atomic<bool> vision_privacy_{true};
    std::atomic<bool> sensor_pads_enabled_{true};
    std::atomic<bool> hmirror_{false};
    std::atomic<bool> vflip_{false};

    std::atomic<bool> listening_active_{false};
    std::atomic<bool> speaking_active_{false};
    std::atomic<uint32_t> active_turn_seq_{0};
    std::atomic<uint32_t> pending_t0_turn_{0};
    std::atomic<uint32_t> pending_t2_fallback_turn_{0};
    std::atomic<uint32_t> speaking_turn_seq_{0};
    std::atomic<int64_t> turn_start_ms_{0};
    std::atomic<int64_t> speaking_start_ms_{0};
    std::atomic<int64_t> last_voice_active_ms_{0};
    std::atomic<int64_t> last_voice_pause_start_ms_{0};
    std::atomic<bool> t3_pending_{false};

    std::atomic<bool> hd_pending_{false};
    std::atomic<uint32_t> hd_turn_seq_{0};
    std::atomic<int64_t> hd_due_ms_{0};

    std::atomic<bool> test_pending_{false};
    std::atomic<bool> test_is_hd_{false};
    std::atomic<uint32_t> test_turn_seq_{0};

    std::atomic<bool> silent_pending_{false};
    std::atomic<uint32_t> silent_turn_seq_{0};
    std::function<void(bool, uint16_t)> on_silent_queued_cb_;

    std::atomic<uint16_t> next_frame_id_{1};

    TaskHandle_t task_handle_ = nullptr;
    mutable std::mutex ring_mutex_;
    mutable std::mutex upload_mutex_;
    mutable std::mutex sensor_mutex_;

    uint8_t* qvga_rgb565_buf_ = nullptr; // 320x240x2 PSRAM scratch
    uint8_t* jpeg_encode_buf_ = nullptr; // 96KB PSRAM JPEG encode target
    RingSlot ring_slots_[kRingSlotCount];
    size_t ring_head_ = 0;
    T1Candidate t1_candidate_;

    std::deque<VisionPsramFrame> upload_queue_;

    std::function<void()> ensure_led_off_cb_;
    std::function<uint32_t()> get_mic_rms_cb_;
    std::function<bool()> get_vad_speaking_cb_;
    std::function<void()> on_upload_ready_cb_;
    std::function<void(uint32_t, bool)> on_hd_done_cb_;

    static int64_t NowMs();
    void EnsureLedOff();
    void ApplySensorStandbyLocked(bool sleep_mode);
    void WipeRingAndCandidateLocked();

    bool CaptureQvgaJpegToBuffer(uint8_t quality, uint8_t* out_psram_buf, size_t max_out,
                                 size_t& out_len, uint32_t& out_ts_ms, bool flush_stale = false);
    bool CaptureHdVgaJpegToPsram(uint8_t quality, uint8_t*& out_psram_buf,
                                 size_t& out_len, uint32_t& out_ts_ms);
    uint16_t EnqueueJpegCopy(uint32_t turn_seq, const char* anchor, uint8_t anchor_code,
                             uint16_t width, uint16_t height, uint32_t ts_ms,
                             const uint8_t* jpeg_data, size_t jpeg_len);
    uint16_t EnqueueOwnedPsramJpeg(uint32_t turn_seq, const char* anchor, uint8_t anchor_code,
                                   uint16_t width, uint16_t height, uint32_t ts_ms,
                                   uint8_t* owned_psram_buf, size_t jpeg_len);

    void VisionTaskLoop();
};

#endif // BAIZE_VISION_H
