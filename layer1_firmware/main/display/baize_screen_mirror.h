#ifndef BAIZE_SCREEN_MIRROR_H
#define BAIZE_SCREEN_MIRROR_H

#include <lvgl.h>
#include <freertos/FreeRTOS.h>
#include <freertos/portmacro.h>
#include <freertos/task.h>

#include <atomic>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>

struct BaizeMirrorStats {
    bool active = false;
    uint32_t frames = 0;
    uint32_t packets = 0;
    uint32_t bytes = 0;
    uint32_t key_frames = 0;
    uint32_t send_errors = 0;
    uint32_t enomem_retries = 0;
    uint32_t max_datagram = 0;
    uint32_t flush_hooks = 0;
    uint32_t last_copy_us = 0;
    uint32_t max_copy_us = 0;
    uint32_t avg_copy_us = 0;
    float fps = 0.0f;
    uint32_t shadow_bytes = 0;
    bool shadow_in_psram = false;
};

class BaizeScreenMirror {
public:
    static BaizeScreenMirror& GetInstance() {
        static BaizeScreenMirror inst;
        return inst;
    }

    void AttachDisplay(lv_display_t* disp, int width, int height,
                       std::function<void()> request_full_redraw);

    bool Start(const std::string& host, uint16_t port);
    void Stop(const char* reason);
    void RequestKeyFrame();

    bool IsActive() const { return active_.load(std::memory_order_relaxed); }
    BaizeMirrorStats GetStats() const;
    int FormatStatsJson(char* buf, size_t cap) const;

private:
    BaizeScreenMirror() = default;

    static void FlushStartEventCb(lv_event_t* e);
    void OnFlushStart(const lv_area_t* area);
    void SenderTaskLoop();
    static size_t EncodeRowRle(const uint16_t* px, int count, uint8_t* out, size_t cap);

    static constexpr int kMaxRows = 240;

    lv_display_t* disp_ = nullptr;
    int width_ = 320;
    int height_ = 240;
    std::function<void()> request_full_redraw_;
    bool hook_attached_ = false;

    std::mutex lifecycle_mtx_;             // Only used during Start/Stop teardown, NEVER in OnFlushStart!
    mutable portMUX_TYPE dirty_mux_ = portMUX_INITIALIZER_UNLOCKED;
    uint16_t* shadow_ = nullptr;           // PSRAM shadow framebuffer updated with pixel-diff trimming in OnFlushStart
    uint16_t* send_frame_ = nullptr;
    bool refresh_open_ = false;
    bool frame_has_diff_ = false;
    bool first_flush_pending_ = false;
    int16_t dirty_x0_[kMaxRows]{};         // Internal BSS (<1us spinlock update, zero heap/PSRAM access under critical)
    int16_t dirty_x1_[kMaxRows]{};

    std::atomic<bool> active_{false};
    std::atomic<bool> run_{false};
    std::atomic<bool> force_key_{false};
    std::atomic<TaskHandle_t> notify_task_{nullptr};
    TaskHandle_t task_ = nullptr;
    std::string host_;
    uint16_t port_ = 8766;

    // Stats
    std::atomic<uint32_t> frames_{0};
    std::atomic<uint32_t> packets_{0};
    std::atomic<uint32_t> bytes_{0};
    std::atomic<uint32_t> key_frames_{0};
    std::atomic<uint32_t> send_errors_{0};
    std::atomic<uint32_t> enomem_retries_{0};
    std::atomic<uint32_t> max_datagram_{0};
    std::atomic<uint32_t> flush_hooks_{0};
    std::atomic<uint32_t> last_copy_us_{0};
    std::atomic<uint32_t> max_copy_us_{0};
    std::atomic<uint32_t> copy_us_sum_lo_{0};
    std::atomic<uint32_t> copy_count_{0};
    std::atomic<uint32_t> fps_x10_{0};
};

#endif // BAIZE_SCREEN_MIRROR_H
