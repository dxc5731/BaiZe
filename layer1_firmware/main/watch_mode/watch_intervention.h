#pragma once

#include <array>
#include <atomic>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>

#include <cJSON.h>
#include "baize_watch_mode.h"
#include "esp32_intervention_config.h"

namespace baize_watch {

enum class IvState : uint8_t {
    IDLE_WATCHFACE = 0,
    POPUP_MAIN = 1,
    POPUP_DETAIL = 2,
    BREATHING_60S = 3,
    BREATHING_DONE = 4,
    CONFIRMED = 5,
};

const char* IvStateName(IvState s);

struct IvButton {
    std::string button_id;
    std::string label;   // display label (<= 6 chars)
    std::string role;    // "primary" | "secondary"
    std::string action;  // wire value sent in POST /action
};

struct IvBreathingGuide {
    bool present = false;
    int duration_sec = 60;
    int inhale_sec = 4;
    int hold_sec = 2;
    int exhale_sec = 4;
    int cycles = 6;
    std::array<std::string, 3> phase_texts{"吸气 4秒", "屏息 2秒", "慢呼 4秒"};
};

struct IvPopupEvent {
    std::string event_id;
    std::string popup_id;
    bool fullscreen = true;
    std::string priority = "normal";
    std::string vibrate_mode;
    std::string star_color_hex = "#D9822B";
    uint32_t mapped_accent_rgb = 0xFFD08B;
    std::string top_status_line;
    std::string title;
    std::string primary_text;
    std::string scroll_detail_text;
    std::vector<IvButton> buttons;
    IvBreathingGuide breathing_guide;
    bool is_demo = false;
};

struct IvNetConfig {
    std::string server_ip = BAIZE_IV_SERVER_IP;
    int port = BAIZE_IV_SERVER_PORT;
    std::string device_id = BAIZE_IV_DEVICE_ID;
    std::string device_key = BAIZE_IV_DEVICE_KEY;
    int poll_interval_ms = BAIZE_IV_POLL_INTERVAL_MS;
    bool enabled = true;
};

struct IvPendingAction {
    std::string event_id;
    std::string action;
    std::string body_json;
    int attempts = 0;
    int pre_hr_bpm = 0;
    int post_hr_bpm = 0;
    int duration_sec = 0;
};

struct IvButtonHitBox {
    int index = -1;
    int x = 0;
    int y = 0;
    int w = 0;
    int h = 0;
};

class WatchInterventionManager {
public:
    static WatchInterventionManager& Get();

    // Load config from esp32_intervention_config(.local).h + NVS `baize` overrides (masks secrets in logs)
    void Initialize(std::function<int()> read_real_hr_bpm,
                    std::function<void()> wake_and_enter_watch,
                    std::function<bool(const std::string&)> send_ws_json,
                    std::function<bool()> is_device_sleeping = nullptr);

    // Update HTTP server/device credentials at runtime (optionally persist to NVS `baize`)
    void Configure(const std::string& server_ip, int port,
                   const std::string& device_id, const std::string& device_key,
                   bool persist_nvs);

    // Offline self-test of Empty + 3 Scenes + Breathing Completion JSONs, UTF-8 decoding,
    // Slide-14 font glyph coverage (528 chars in glyphs.txt), and D=236px circular chord edge audit.
    bool RunOfflineSelfTest();

    // Start background PSRAM-stack non-blocking 1200ms HTTP poll & action worker
    void StartHttpWorker();
    void SetPollingEnabled(bool enabled);

    // UI queries & rendering (called under BaizeWatchMode render path on 320x240 canvas, D=236 circle)
    bool HasOverlay() const;
    bool HasIdleJoggingDemoBanner() const;
    void SetStandbyDialEnabled(bool enabled);
    bool IsStandbyDialEnabled() const;
    IvState GetState() const;
    std::string GetActiveEventId() const;
    std::string DebugJson() const;

    // Monotonic timer progression (returns true ONLY when visual state changes)
    bool Tick(int64_t now_ms);

    // Draw full Slide-14 circular dial for Standby/Jogging, Popup Main/Detail, 60s Breathing, Done & Confirmed
    void DrawOverlay(Painter& painter, int64_t now_ms);
    void DrawIdleJoggingBanner(Painter& painter);

    // Touch, hardware keys, and USB serial line input (`1`, `2`, `D`, `R`, `J 19:15 128`)
    bool OnTouchRelease(int start_x, int start_y, int end_x, int end_y,
                        int dx, int dy, int max_dist, int dur_ms, int64_t now_ms);
    bool OnHardwareKey(int key_index, bool long_press, int64_t now_ms);
    bool HandleUsbSerialCommand(std::string_view raw_line, int64_t now_ms);

    // Offline / HIL debug showcase entries (`iv_offline_scene`, `iv_demo_breathing`, `iv_flip_page`, `iv_button`)
    void TriggerOfflineScene(int scene_index, int64_t now_ms);
    void TriggerLocalBreathingDemo(int speed_scale, bool submit_demo_online, int64_t now_ms);
    void FlipPopupPage(int64_t now_ms);
    bool TriggerButtonByIndex(int btn_idx, int64_t now_ms, const char* input_source = "button");
    bool TriggerButtonByRole(std::string_view role, int64_t now_ms, const char* input_source = "usb_serial");

    // WebSocket optional channel (`command.watch_popup`, `command.light`, `watch.ack`, `watch.error`)
    bool IsWsInterventionType(std::string_view type) const;
    void HandleWsMessage(const cJSON* root);

    // Parse & validate full HTTP poll response JSON (exposed for self-test & live HTTP worker)
    static bool ParsePollResponseJson(std::string_view json_text, bool& out_has_event,
                                      IvPopupEvent& out_event, std::string& out_err);

private:
    WatchInterventionManager() = default;

    void UpdateOverlayFlagLocked();
    void IngestPollResult(bool has_event, const IvPopupEvent& ev, bool from_offline_test,
                          const char* transport, int64_t now_ms);
    void EnterPopupMainLocked(const IvPopupEvent& ev, bool from_offline_test,
                              const char* transport, int64_t now_ms);
    void EnterBreathingLocked(const std::string& event_id, bool local_demo_mode, int speed_scale,
                              bool submit_demo_online, int64_t accepted_at_ms);
    void EnterBreathingDoneLocked(std::string_view completion_text, int hr_pre, int hr_post, int64_t now_ms);
    void EnterConfirmedLocked(int64_t now_ms);
    void ReturnToIdleLocked(bool remember_shown_id, const char* reason);
    void RememberFinishedIdLocked(const std::string& event_id);
    bool IsFinishedIdLocked(const std::string& event_id) const;
    void QueueActionLocked(const IvPendingAction& item);
    bool IsDemoBreathingLocked() const;
    std::string FormatStandbyClockLocked(int64_t now_ms) const;

    static void HttpWorkerTaskEntry(void* arg);
    void HttpWorkerLoop();
    int PerformHttpRequest(const char* method, const std::string& host, int port,
                           const std::string& path, const std::string& dev_id,
                           const std::string& dev_key, const std::string& body,
                           std::string& out_response, std::string& out_err,
                           int64_t* out_http_epoch_sec = nullptr);

    mutable std::mutex mutex_;
    IvNetConfig cfg_;
    std::atomic<bool> has_overlay_{false};
    std::atomic<bool> standby_dial_enabled_{false};
    std::atomic<bool> worker_started_{false};
    std::atomic<bool> poll_enabled_{true};

    IvState state_ = IvState::IDLE_WATCHFACE;
    IvPopupEvent current_{};
    bool current_from_offline_ = false;
    bool action_in_flight_ = false;
    bool action_retrying_ = false;
    std::string locked_action_event_id_;
    int64_t state_entered_ms_ = 0;

    // Standby & Serial `J 19:15 128` Jogging demo state
    bool jog_serial_demo_active_ = false;
    std::string jog_time_str_ = "19:15";
    int jog_hr_bpm_ = 128;
    bool poll_http_ok_ = false;
    int64_t http_synced_epoch_sec_ = 0;
    int64_t http_synced_mono_ms_ = 0;
    std::string last_standby_clock_drawn_;
    int last_standby_hr_drawn_ = -1;
    bool last_standby_online_drawn_ = false;

    // Button hitboxes updated on Popup render
    std::array<IvButtonHitBox, 2> btn_hitboxes_{};
    size_t btn_hitbox_count_ = 0;

    // 60s 4/2/4 monotonic breathing state (started ONLY after `accepted` in online mode)
    std::string breath_event_id_;
    int64_t breath_accepted_ms_ = 0;
    int breath_speed_scale_ = 1;
    int breath_last_left_drawn_ = -1;
    int breath_last_phase_drawn_ = -1;
    int breath_last_cycle_logged_ = -1;
    int breath_last_phase_logged_ = -1;
    int breath_last_hr_drawn_ = -1;
    bool breath_completion_queued_ = false;
    bool breath_local_demo_ = false;
    bool breath_submit_demo_online_ = false;
    bool breath_awaiting_real_feedback_ = false;
    int64_t breath_feedback_deadline_ms_ = 0;
    int real_pre_hr_bpm_ = 0;
    int real_post_hr_bpm_ = 0;

    // Completion display state (stays until `R` or new event_id)
    std::string completion_text_;
    int done_pre_hr_ = 0;
    int done_post_hr_ = 0;

    // Deduplication & action queue
    std::deque<std::string> seen_finished_ids_;
    std::deque<std::string> seen_ws_cmd_ids_;
    std::deque<IvPendingAction> action_queue_;
    std::string last_logged_poll_key_;
    uint32_t same_id_poll_streak_ = 0;
    uint32_t ws_msg_seq_ = 0;

    // Callbacks
    std::function<int()> read_real_hr_bpm_;
    std::function<void()> wake_and_enter_watch_;
    std::function<bool(const std::string&)> send_ws_json_;
    std::function<bool()> is_device_sleeping_;
};

}  // namespace baize_watch
