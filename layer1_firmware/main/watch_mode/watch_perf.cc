#include "watch_perf.h"

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/portmacro.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace baize_watch {
namespace {
constexpr char kPerfTag[] = "WatchPerf";
portMUX_TYPE g_perf_mux = portMUX_INITIALIZER_UNLOCKED;
portMUX_TYPE g_imu_mux = portMUX_INITIALIZER_UNLOCKED;
portMUX_TYPE g_touch_mux = portMUX_INITIALIZER_UNLOCKED;
}  // namespace

WatchPerf& WatchPerf::Get() {
    static WatchPerf inst;
    return inst;
}

void WatchPerf::AttachDisplay(lv_display_t* disp) {
    if (!disp || attached_) return;
    attached_ = true;
    window_start_us_ = esp_timer_get_time();
    lv_display_add_event_cb(disp, &WatchPerf::OnRenderStart, LV_EVENT_RENDER_START, this);
    lv_display_add_event_cb(disp, &WatchPerf::OnFlushStart, LV_EVENT_FLUSH_START, this);
    lv_display_add_event_cb(disp, &WatchPerf::OnFlushWaitStart, LV_EVENT_FLUSH_WAIT_START, this);
    lv_display_add_event_cb(disp, &WatchPerf::OnFlushWaitFinish, LV_EVENT_FLUSH_WAIT_FINISH, this);
    lv_display_add_event_cb(disp, &WatchPerf::OnRenderReady, LV_EVENT_RENDER_READY, this);
}

void WatchPerf::SetSceneTag(const char* tag) {
    portENTER_CRITICAL(&g_perf_mux);
    if (tag && *tag) {
        std::snprintf(scene_tag_, sizeof(scene_tag_), "%s", tag);
    } else {
        std::snprintf(scene_tag_, sizeof(scene_tag_), "live");
    }
    portEXIT_CRITICAL(&g_perf_mux);

    // Reset 1-second telemetry window so prior idle sleep does not pollute the new scene's first window
    window_start_us_ = esp_timer_get_time();
    frames_flushed_.store(0, std::memory_order_relaxed);
    composed_frames_.store(0, std::memory_order_relaxed);
    ui_in_us_sum_.store(0, std::memory_order_relaxed);
    cpu_compose_us_sum_.store(0, std::memory_order_relaxed);
    lvgl_flush_us_sum_.store(0, std::memory_order_relaxed);
    dma_wait_us_sum_.store(0, std::memory_order_relaxed);
    flushed_bytes_sum_.store(0, std::memory_order_relaxed);
    input_samples_.store(0, std::memory_order_relaxed);
    input_i2c_us_sum_.store(0, std::memory_order_relaxed);
    input_lock_us_sum_.store(0, std::memory_order_relaxed);
    bg_i2c_samples_.store(0, std::memory_order_relaxed);
    bg_i2c_us_sum_.store(0, std::memory_order_relaxed);
}

void WatchPerf::RecordUiInputFetchUs(uint32_t us) {
    ui_in_us_sum_.fetch_add(us, std::memory_order_relaxed);
}

void WatchPerf::RecordCpuComposeUs(uint32_t us) {
    cpu_compose_us_sum_.fetch_add(us, std::memory_order_relaxed);
    composed_frames_.fetch_add(1, std::memory_order_relaxed);
}

void WatchPerf::RecordInputChainUs(uint32_t i2c_us, uint32_t lock_wait_us) {
    input_i2c_us_sum_.fetch_add(i2c_us, std::memory_order_relaxed);
    input_lock_us_sum_.fetch_add(lock_wait_us, std::memory_order_relaxed);
    input_samples_.fetch_add(1, std::memory_order_relaxed);
}

void WatchPerf::RecordBgAsyncI2cUs(uint32_t i2c_us) {
    bg_i2c_us_sum_.fetch_add(i2c_us, std::memory_order_relaxed);
    bg_i2c_samples_.fetch_add(1, std::memory_order_relaxed);
}

void WatchPerf::PublishImuGravity(float raw_ax_g, float raw_ay_g, float raw_az_g, float dt_sec) {
    const float len2 = raw_ax_g * raw_ax_g + raw_ay_g * raw_ay_g + raw_az_g * raw_az_g;
    if (!std::isfinite(len2) || len2 < 0.09f || len2 > 4.84f) return;
    const float alpha = std::clamp(dt_sec / (0.045f + dt_sec), 0.18f, 0.65f);

    portENTER_CRITICAL(&g_imu_mux);
    if (!imu_filter_inited_) {
        imu_snap_.ax_g = raw_ax_g;
        imu_snap_.ay_g = raw_ay_g;
        imu_snap_.az_g = raw_az_g;
        imu_filter_inited_ = true;
    } else {
        imu_snap_.ax_g += alpha * (raw_ax_g - imu_snap_.ax_g);
        imu_snap_.ay_g += alpha * (raw_ay_g - imu_snap_.ay_g);
        imu_snap_.az_g += alpha * (raw_az_g - imu_snap_.az_g);
    }
    imu_snap_.seq++;
    portEXIT_CRITICAL(&g_imu_mux);
}

bool WatchPerf::ReadLatestImuGravity(LockFreeImuSample& out) const {
    portENTER_CRITICAL(&g_imu_mux);
    out = imu_snap_;
    portEXIT_CRITICAL(&g_imu_mux);
    return out.seq > 0;
}

void WatchPerf::PublishTouchState(bool pressed, uint16_t x, uint16_t y, int64_t ts_us) {
    portENTER_CRITICAL(&g_touch_mux);
    touch_state_.pressed = pressed;
    touch_state_.x = x;
    touch_state_.y = y;
    touch_state_.ts_us = ts_us;
    touch_state_.seq++;
    portEXIT_CRITICAL(&g_touch_mux);
}

LockFreeTouchState WatchPerf::ReadLatestTouchState() const {
    LockFreeTouchState snap;
    portENTER_CRITICAL(&g_touch_mux);
    snap = touch_state_;
    portEXIT_CRITICAL(&g_touch_mux);
    return snap;
}

void WatchPerf::PushTouchEvent(const LockFreeTouchEvent& ev) {
    portENTER_CRITICAL(&g_touch_mux);
    // Coalesce consecutive Move events so UI always jumps straight to the newest finger position (zero lag)
    if (ev.phase == LockFreeTouchPhase::Move && touch_count_ > 0) {
        const size_t last_idx = (touch_head_ + touch_count_ - 1) % kTouchQueueCap;
        if (touch_ring_[last_idx].phase == LockFreeTouchPhase::Move) {
            touch_ring_[last_idx] = ev;
            portEXIT_CRITICAL(&g_touch_mux);
            return;
        }
    }
    if (touch_count_ < kTouchQueueCap) {
        const size_t tail = (touch_head_ + touch_count_) % kTouchQueueCap;
        touch_ring_[tail] = ev;
        touch_count_++;
    } else {
        // Drop oldest only if ring is completely full
        touch_ring_[touch_head_] = ev;
        touch_head_ = (touch_head_ + 1) % kTouchQueueCap;
    }
    portEXIT_CRITICAL(&g_touch_mux);
}

size_t WatchPerf::DrainTouchEvents(LockFreeTouchEvent* out_buf, size_t max_count) {
    if (!out_buf || max_count == 0) return 0;
    size_t n = 0;
    portENTER_CRITICAL(&g_touch_mux);
    while (touch_count_ > 0 && n < max_count) {
        out_buf[n++] = touch_ring_[touch_head_];
        touch_head_ = (touch_head_ + 1) % kTouchQueueCap;
        touch_count_--;
    }
    portEXIT_CRITICAL(&g_touch_mux);
    return n;
}

void WatchPerf::OnRenderStart(lv_event_t* e) {
    auto* self = static_cast<WatchPerf*>(lv_event_get_user_data(e));
    self->render_start_us_ = esp_timer_get_time();
}

void WatchPerf::OnFlushStart(lv_event_t* e) {
    auto* self = static_cast<WatchPerf*>(lv_event_get_user_data(e));
    const auto* area = static_cast<const lv_area_t*>(lv_event_get_param(e));
    if (!area) return;
    const int32_t w = area->x2 - area->x1 + 1;
    const int32_t h = area->y2 - area->y1 + 1;
    if (w > 0 && h > 0) {
        self->flushed_bytes_sum_.fetch_add(static_cast<uint32_t>(w * h * 2), std::memory_order_relaxed);
    }
}

void WatchPerf::OnFlushWaitStart(lv_event_t* e) {
    auto* self = static_cast<WatchPerf*>(lv_event_get_user_data(e));
    self->wait_start_us_ = esp_timer_get_time();
}

void WatchPerf::OnFlushWaitFinish(lv_event_t* e) {
    auto* self = static_cast<WatchPerf*>(lv_event_get_user_data(e));
    if (self->wait_start_us_ > 0) {
        const int64_t dt = esp_timer_get_time() - self->wait_start_us_;
        if (dt > 0) self->dma_wait_us_sum_.fetch_add(static_cast<uint32_t>(dt), std::memory_order_relaxed);
        self->wait_start_us_ = 0;
    }
}

void WatchPerf::OnRenderReady(lv_event_t* e) {
    auto* self = static_cast<WatchPerf*>(lv_event_get_user_data(e));
    const int64_t now_us = esp_timer_get_time();
    if (self->render_start_us_ > 0 && now_us >= self->render_start_us_) {
        self->lvgl_flush_us_sum_.fetch_add(static_cast<uint32_t>(now_us - self->render_start_us_),
                                           std::memory_order_relaxed);
    }
    self->render_start_us_ = 0;
    self->frames_flushed_.fetch_add(1, std::memory_order_relaxed);
}

void WatchPerf::MaybeReport(int64_t now_us, bool watch_active) {
    if (window_start_us_ == 0) {
        window_start_us_ = now_us;
        return;
    }
    const int64_t elapsed_us = now_us - window_start_us_;
    if (elapsed_us < 1000000) return;

    const uint32_t frames = frames_flushed_.exchange(0, std::memory_order_relaxed);
    const uint32_t composed = composed_frames_.exchange(0, std::memory_order_relaxed);
    const uint32_t ui_in_sum = ui_in_us_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t cpu_sum = cpu_compose_us_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t flush_sum = lvgl_flush_us_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t dma_wait_sum = dma_wait_us_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t bytes_sum = flushed_bytes_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t in_cnt = input_samples_.exchange(0, std::memory_order_relaxed);
    const uint32_t in_i2c_sum = input_i2c_us_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t in_lock_sum = input_lock_us_sum_.exchange(0, std::memory_order_relaxed);
    const uint32_t bg_cnt = bg_i2c_samples_.exchange(0, std::memory_order_relaxed);
    const uint32_t bg_sum = bg_i2c_us_sum_.exchange(0, std::memory_order_relaxed);
    window_start_us_ = now_us;

    if (frames == 0 && composed == 0 && !IsTrajectoryActive()) {
        return;
    }
    if (!watch_active && !IsTrajectoryActive()) {
        return;
    }

    char tag_copy[24];
    portENTER_CRITICAL(&g_perf_mux);
    std::memcpy(tag_copy, scene_tag_, sizeof(tag_copy));
    portEXIT_CRITICAL(&g_perf_mux);

    const uint32_t denom_f = std::max<uint32_t>(1, frames);
    const uint32_t denom_c = std::max<uint32_t>(1, composed ? composed : frames);
    const float fps = (static_cast<float>(frames) * 1000000.0f) / static_cast<float>(elapsed_us);
    const uint32_t ui_in_avg = ui_in_sum / denom_c;
    const uint32_t in_i2c_avg = in_cnt ? (in_i2c_sum / in_cnt) : (bg_cnt ? (bg_sum / bg_cnt) : 0);
    const uint32_t in_lock_avg = in_cnt ? (in_lock_sum / in_cnt) : 0;
    const uint32_t sample_cnt = in_cnt ? in_cnt : bg_cnt;
    const uint32_t t_i2c_input_us = ui_in_avg + in_lock_avg + (in_lock_avg > 10 ? in_i2c_avg : 0);
    const uint32_t t_cpu_compose_us = cpu_sum / denom_c;
    const uint32_t t_lvgl_spi_flush_us = flush_sum / denom_f;
    const uint32_t dma_wait_avg = dma_wait_sum / denom_f;
    const float flush_kb = (static_cast<float>(bytes_sum) / 1024.0f) / static_cast<float>(denom_f);
    const unsigned long min_sram = static_cast<unsigned long>(heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    const unsigned long free_sram = static_cast<unsigned long>(heap_caps_get_free_size(MALLOC_CAP_INTERNAL));

    ESP_LOGI(kPerfTag,
             "[WATCH-PERF] scene=%s fps=%.1f frames=%lu/%lu | t_i2c_input_us=%lu (ui_fetch=%lu bus_i2c=%lu lock_wait=%lu n=%lu) | "
             "t_cpu_compose_us=%lu | t_lvgl_spi_flush_us=%lu (dma_wait=%lu) | flush_kb=%.1f sram=%lu/%lu",
             tag_copy,
             fps,
             static_cast<unsigned long>(frames),
             static_cast<unsigned long>(composed),
             static_cast<unsigned long>(t_i2c_input_us),
             static_cast<unsigned long>(ui_in_avg),
             static_cast<unsigned long>(in_i2c_avg),
             static_cast<unsigned long>(in_lock_avg),
             static_cast<unsigned long>(sample_cnt),
             static_cast<unsigned long>(t_cpu_compose_us),
             static_cast<unsigned long>(t_lvgl_spi_flush_us),
             static_cast<unsigned long>(dma_wait_avg),
             flush_kb,
             free_sram,
             min_sram);
}

void WatchPerf::StartTrajectory(const WatchPerfWaypoint* pts, size_t count, const char* scene_tag) {
    if (!pts || count < 2) return;
    SetSceneTag(scene_tag);
    portENTER_CRITICAL(&g_perf_mux);
    traj_count_ = std::min(count, kMaxWaypoints);
    int64_t total = 0;
    for (size_t i = 0; i < traj_count_; ++i) {
        traj_[i] = pts[i];
        if (i > 0) total += pts[i].dt_ms;
    }
    traj_start_ms_ = esp_timer_get_time() / 1000;
    traj_total_ms_ = total;
    traj_sent_final_release_ = false;
    traj_active_.store(true, std::memory_order_release);
    portEXIT_CRITICAL(&g_perf_mux);
}

bool WatchPerf::SampleSimTouch(int64_t now_ms, bool& out_pressed, uint16_t& out_x, uint16_t& out_y) {
    if (!traj_active_.load(std::memory_order_acquire)) return false;
    bool active_ret = true;
    portENTER_CRITICAL(&g_perf_mux);
    if (!traj_active_.load(std::memory_order_relaxed) || traj_count_ < 2) {
        active_ret = false;
    } else {
        const int64_t elapsed = now_ms - traj_start_ms_;
        if (elapsed > traj_total_ms_) {
            const auto& last = traj_[traj_count_ - 1];
            out_x = static_cast<uint16_t>(std::clamp<int>(last.x, 0, 319));
            out_y = static_cast<uint16_t>(std::clamp<int>(last.y, 0, 239));
            out_pressed = false;
            if (traj_sent_final_release_) {
                traj_active_.store(false, std::memory_order_release);
                active_ret = false;
            } else {
                traj_sent_final_release_ = true;
            }
        } else {
            int64_t acc = 0;
            size_t seg = 0;
            for (size_t i = 1; i < traj_count_; ++i) {
                const int64_t next_acc = acc + traj_[i].dt_ms;
                if (elapsed <= next_acc || i + 1 == traj_count_) {
                    seg = i - 1;
                    const auto& a = traj_[seg];
                    const auto& b = traj_[i];
                    const float dur = static_cast<float>(std::max<uint16_t>(1, b.dt_ms));
                    const float t = std::clamp(static_cast<float>(elapsed - acc) / dur, 0.0f, 1.0f);
                    if (!a.pressed && !b.pressed) {
                        out_pressed = false;
                        out_x = static_cast<uint16_t>(std::clamp<int>(b.x, 0, 319));
                        out_y = static_cast<uint16_t>(std::clamp<int>(b.y, 0, 239));
                    } else if (!a.pressed && b.pressed) {
                        out_pressed = true;
                        out_x = static_cast<uint16_t>(std::clamp<int>(b.x, 0, 319));
                        out_y = static_cast<uint16_t>(std::clamp<int>(b.y, 0, 239));
                    } else if (a.pressed && !b.pressed) {
                        out_pressed = false;
                        out_x = static_cast<uint16_t>(std::clamp<int>(a.x, 0, 319));
                        out_y = static_cast<uint16_t>(std::clamp<int>(a.y, 0, 239));
                    } else {
                        const int ix = static_cast<int>(a.x + (b.x - a.x) * t + 0.5f);
                        const int iy = static_cast<int>(a.y + (b.y - a.y) * t + 0.5f);
                        out_pressed = true;
                        out_x = static_cast<uint16_t>(std::clamp(ix, 0, 319));
                        out_y = static_cast<uint16_t>(std::clamp(iy, 0, 239));
                    }
                    break;
                }
                acc = next_acc;
            }
        }
    }
    portEXIT_CRITICAL(&g_perf_mux);
    return active_ret;
}

}  // namespace baize_watch
