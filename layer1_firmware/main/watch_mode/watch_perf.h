#pragma once

#include <lvgl.h>
#include <atomic>
#include <cstdint>
#include <functional>

namespace baize_watch {

struct WatchPerfWaypoint {
    int16_t x;
    int16_t y;
    uint16_t dt_ms;
    bool pressed;
};

struct LockFreeImuSample {
    float ax_g = 0.0f;
    float ay_g = 0.0f;
    float az_g = 1.0f;
    uint32_t seq = 0;
};

struct LockFreeTouchState {
    bool pressed = false;
    uint16_t x = 0;
    uint16_t y = 0;
    int64_t ts_us = 0;
    uint32_t seq = 0;
};

enum class LockFreeTouchPhase : uint8_t {
    Down = 0,
    Move = 1,
    Up = 2,
    Cancel = 3,
};

struct LockFreeTouchEvent {
    LockFreeTouchPhase phase = LockFreeTouchPhase::Move;
    bool desktop_eligible = false;
    uint16_t x = 0;
    uint16_t y = 0;
    uint16_t start_x = 0;
    uint16_t start_y = 0;
    int16_t max_abs_dx = 0;
    int16_t max_abs_dy = 0;
    int16_t max_dist = 0;
    int32_t dur_ms = 1;
    int64_t ts_ms = 0;
};

class WatchPerf {
public:
    static WatchPerf& Get();

    void AttachDisplay(lv_display_t* disp);
    void SetSceneTag(const char* tag);

    void RecordUiInputFetchUs(uint32_t us);
    void RecordCpuComposeUs(uint32_t us);
    void RecordInputChainUs(uint32_t i2c_us, uint32_t lock_wait_us);
    void RecordBgAsyncI2cUs(uint32_t i2c_us);

    void MaybeReport(int64_t now_us, bool watch_active);

    // Task 1.1: Core 0 50Hz QMI8658 low-pass pre-filtered gravity -> <1us portMUX_TYPE lock-free snapshot
    void PublishImuGravity(float raw_ax_g, float raw_ay_g, float raw_az_g, float dt_sec);
    bool ReadLatestImuGravity(LockFreeImuSample& out) const;

    // Task 1.2: Core 0 async FT6206 @ 400kHz touch -> <1us portMUX_TYPE lock-free state & coalescing event queue
    void PublishTouchState(bool pressed, uint16_t x, uint16_t y, int64_t ts_us);
    LockFreeTouchState ReadLatestTouchState() const;
    void PushTouchEvent(const LockFreeTouchEvent& ev);
    size_t DrainTouchEvents(LockFreeTouchEvent* out_buf, size_t max_count);

    // Optional TP_INT (XL9555 IO1_1 active-low) hint from Bus 2 key poller
    void SetTpIntHint(bool active_low) { tp_int_active_.store(active_low, std::memory_order_relaxed); }
    bool GetTpIntHint() const { return tp_int_active_.load(std::memory_order_relaxed); }

    // Deterministic HIL touch trajectory generator
    void StartTrajectory(const WatchPerfWaypoint* pts, size_t count, const char* scene_tag);
    bool SampleSimTouch(int64_t now_ms, bool& out_pressed, uint16_t& out_x, uint16_t& out_y);
    bool IsTrajectoryActive() const { return traj_active_.load(std::memory_order_acquire); }

private:
    WatchPerf() = default;

    static void OnRenderStart(lv_event_t* e);
    static void OnFlushStart(lv_event_t* e);
    static void OnFlushWaitStart(lv_event_t* e);
    static void OnFlushWaitFinish(lv_event_t* e);
    static void OnRenderReady(lv_event_t* e);

    bool attached_ = false;
    int64_t render_start_us_ = 0;
    int64_t wait_start_us_ = 0;
    int64_t window_start_us_ = 0;

    char scene_tag_[24] = "live";

    std::atomic<uint32_t> frames_flushed_{0};
    std::atomic<uint32_t> composed_frames_{0};
    std::atomic<uint32_t> ui_in_us_sum_{0};
    std::atomic<uint32_t> cpu_compose_us_sum_{0};
    std::atomic<uint32_t> lvgl_flush_us_sum_{0};
    std::atomic<uint32_t> dma_wait_us_sum_{0};
    std::atomic<uint32_t> flushed_bytes_sum_{0};

    std::atomic<uint32_t> input_samples_{0};
    std::atomic<uint32_t> input_i2c_us_sum_{0};
    std::atomic<uint32_t> input_lock_us_sum_{0};
    std::atomic<uint32_t> bg_i2c_samples_{0};
    std::atomic<uint32_t> bg_i2c_us_sum_{0};

    // Lock-free IMU snapshot (<1us critical section)
    LockFreeImuSample imu_snap_{};
    bool imu_filter_inited_ = false;

    // Lock-free Touch state & 12-slot coalescing event ring (<1us critical section)
    static constexpr size_t kTouchQueueCap = 12;
    LockFreeTouchState touch_state_{};
    LockFreeTouchEvent touch_ring_[kTouchQueueCap]{};
    size_t touch_head_ = 0;
    size_t touch_count_ = 0;
    std::atomic<bool> tp_int_active_{false};

    static constexpr size_t kMaxWaypoints = 24;
    WatchPerfWaypoint traj_[kMaxWaypoints]{};
    size_t traj_count_ = 0;
    int64_t traj_start_ms_ = 0;
    int64_t traj_total_ms_ = 0;
    std::atomic<bool> traj_active_{false};
    bool traj_sent_final_release_ = false;
};

}  // namespace baize_watch
