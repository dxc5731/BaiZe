// BaiZe Watch Mode wiring v1
#ifndef _APPLICATION_H_
#define _APPLICATION_H_

#include <freertos/FreeRTOS.h>
#include <freertos/event_groups.h>
#include <freertos/task.h>
#include <esp_timer.h>
#include <cJSON.h>

#include <string>
#include <mutex>
#include <deque>
#include <vector>
#include <memory>
#include <atomic>

#include "protocol.h"
#include "ota.h"
#include "audio_service.h"
#include "device_state_event.h"
#include "baize_vision.h"
#include "baize_sensors.h"

#define MAIN_EVENT_SCHEDULE             (1 << 0)
#define MAIN_EVENT_SEND_AUDIO           (1 << 1)
#define MAIN_EVENT_WAKE_WORD_DETECTED   (1 << 2)
#define MAIN_EVENT_VAD_CHANGE           (1 << 3)
#define MAIN_EVENT_ERROR                (1 << 4)
#define MAIN_EVENT_CHECK_NEW_VERSION_DONE (1 << 5)
#define MAIN_EVENT_SEND_VISION          (1 << 6)

enum AecMode {
    kAecOff,
    kAecOnDeviceSide,
    kAecOnServerSide,
};

class Application {
public:
    static Application& GetInstance() {
        static Application instance;
        return instance;
    }
    Application(const Application&) = delete;
    Application& operator=(const Application&) = delete;

    void Start();
    void MainEventLoop();
    DeviceState GetDeviceState() const { return device_state_; }
    bool IsVoiceDetected() const { return audio_service_.IsVoiceDetected(); }
    void Schedule(std::function<void()> callback);
    void SetDeviceState(DeviceState state);
    void Alert(const char* status, const char* message, const char* emotion = "", const std::string_view& sound = "");
    void DismissAlert();
    void AbortSpeaking(AbortReason reason);
    void ToggleChatState();
    void StartListening();
    void StopListening();
    void Reboot();
    void WakeWordInvoke(const std::string& wake_word);
    bool CanEnterSleepMode();
    void SendMcpMessage(const std::string& payload);
    void SetAecMode(AecMode mode);
    AecMode GetAecMode() const { return aec_mode_; }
    void PlaySound(const std::string_view& sound);
    AudioService& GetAudioService() { return audio_service_; }

    // BaiZe Round 2/3/8 + UI Remake extensions: manual touch/KEY1 direct listen, KEY2 instant sleep/wake (long-press Wuyin), KEY3 3s wake-word reset & KEY4 3s pairing card
    void OnManualTrigger(const char* source);
    void OnKey2ShortPressSleep(const char* source = "key2");
    void OnKey2ShortPressWuyin();
    void OnKey3LongPressReset();
    void OnKey4LongPressPair();
    void OnKey4ShortPressWatch();
    void SendWatchModeState();
    void OnWatchNavigation(unsigned action);
    void CancelWatchListening();
    void DispatchWatchRelease(int x, int y, int dx, int dy, int max_distance, int duration_ms);
    bool UpdateDynamicWakeWord(const std::string& pinyin, const std::string& display_cn);

    // BaiZe Round 5/8 extensions: biometrics/environment getters, simulated dark override & <10ms unified sleep/wake fast path
    BaizeBiometricsSnapshot GetLatestBiometrics() const { return baize_sensors_.GetLatestBiometrics(); }
    BaizeEnvironmentSnapshot GetLatestEnvironment() const { return baize_sensors_.GetLatestEnvironment(); }
    bool IsDarkEnvironment() const { return baize_sensors_.IsDarkEnvironment(); }
    bool IsEffectiveDarkEnvironment() const;
    bool IsScreenSleeping() const;
    void EnterUnifiedSleep(const char* reason, bool instant);
    void WakeScreenFromDarkSleep(const char* reason);

    // BaiZe Round 6/7 extensions: FT6206 multi-gesture, QMI8658 IMU motion, local SD WAV,
    // 4-7-8 Breathing Nebula Ring, Offline Wuyin Player, Acupoint Card & 6-Color Flying Star
    bool OnTouchPressDown(uint16_t x, uint16_t y);
    bool IsDesktopSwipeToWatchEligible() const;
    void OnWatchPointerDown(int x, int y, int64_t now);
    void OnWatchPointerMove(int x, int y, int64_t now);
    bool OnWatchPointerUp(int x, int y, int64_t now);
    void OnWatchPointerCancel();
    void OnTouchReleaseIdle(uint16_t start_x, uint16_t start_y,
                            uint16_t end_x, uint16_t end_y,
                            int dx, int max_abs_dx, int max_dist, int duration_ms,
                            int dy = 0, int max_abs_dy = 0);
    void OnTouchIdlePoke(uint16_t x, uint16_t y, int duration_ms, bool injected = false);
    void OnTouchIdleStroke(int dx, int duration_ms, bool injected = false);
    void OnTouchLongPressBreath(bool injected = false);
    void StartBreathingGuide(int total_cycles = 2, int speed_scale = 1,
                             int sim_before_bpm = 0, int sim_after_bpm = 0, int sim_spo2 = 0);
    void StopBreathingGuide(const char* reason);
    bool StartWuyinPlayback(const std::string& track_code, int fade_minutes = 30,
                            int fade_seconds_override = 0, const char* source = "local");
    void StopWuyinPlayback(const char* reason);
    void CycleOfflineWuyinTouchPill();
    void ShowAcupointGuidanceCard(const std::string& code, const std::string& name_override,
                                  const std::string& tip_override, int duration_sec = 15);
    void DismissAcupointCard(const char* reason);
    void RecordAndPlayFlyingStar(const std::string& four_symbol, const std::string& star_host,
                                 const std::string& color_code, const std::string& title);
    void OnImuHugRockDetected(bool bypass_cooldown = false);
    void OnImuShakeFortuneDetected(bool bypass_cooldown = false);
    void DismissFortuneCard(const char* reason);
    void DismissPairingCard(const char* reason);
    bool PlayLocalSfx(const char* sfx_key);
    void ApplySkinAndSolarTerm(const std::string& skin_id,
                               const std::string& solar_term,
                               int solar_term_auto_opt,
                               bool persist_nvs);

    // Demo Round: KEY3 short-press PC screen mirror handshake + "腕上星晷" gravity star watch face
    void OnKey3ShortPressMirror(const char* source);
    void StopScreenMirror(const char* reason, bool notify_l2, bool show_toast);
    bool IsScreenMirrorActive() const { return mirror_state_.load() == 2; }
    void EnterWatchMode(const char* source);
    void ExitWatchMode(const char* source);
    bool IsWatchModeActive() const { return watch_active_.load(); }

private:
    // Demo Round internal helpers
    void HandleScreenMirrorAck(const cJSON* root);
    void HandleStarsSync(const cJSON* root, bool from_cache);
    void HandleTimeSync(const cJSON* root);
    void LoadWatchStarsCache();
    void PushWatchStarsToDisplay(bool titles_verified);
    bool ReadWatchScreenImu(float& sx, float& sy, float& sz);
    void CalibrateWatchGravity();
    void RefreshWatchClockAndHeart();
    std::string ResolveMirrorUdpHost() const;

    struct WatchStarEntry {
        std::string color;
        std::string four_symbol;
        std::string star_host;
        std::string title;
        int radius = 6;
        bool demo = false;
    };
    std::atomic<int> mirror_state_{0}; // 0=off, 1=requesting (awaiting L2 ack), 2=streaming
    int64_t mirror_request_ms_ = 0;
    uint32_t mirror_requests_ = 0;
    std::atomic<bool> watch_active_{false};
    int watch_axis_map_ = 1; // V1.1 default orientation, saved as NVS "watch_axis".
    std::vector<WatchStarEntry> watch_stars_;
    int watch_real_star_count_ = 0;
    std::string watch_stars_source_ = "builtin";

private:
    enum ScreenSleepState : uint8_t {
        kScreenAwake = 0,
        kScreenFadingToSleep = 1,
        kScreenAsleep = 2,
        kScreenWakingFadeIn = 3,
    };

    Application();
    ~Application();

    std::mutex mutex_;
    std::deque<std::function<void()>> main_tasks_;
    std::unique_ptr<Protocol> protocol_;
    EventGroupHandle_t event_group_ = nullptr;
    esp_timer_handle_t clock_timer_handle_ = nullptr;
    esp_timer_handle_t vad_silence_timer_handle_ = nullptr;
    esp_timer_handle_t dark_curtain_timer_handle_ = nullptr;
    esp_timer_handle_t breath_timer_handle_ = nullptr;
    esp_timer_handle_t idle_tap_timer_handle_ = nullptr;
    volatile DeviceState device_state_ = kDeviceStateUnknown;
    ListeningMode listening_mode_ = kListeningModeAutoStop;
    AecMode aec_mode_ = kAecOnDeviceSide;
    std::string last_error_message_;
    AudioService audio_service_;
    BaizeVision baize_vision_;
    BaizeSensors baize_sensors_;

    bool has_server_time_ = false;
    std::atomic<bool> aborted_{false};
    std::atomic<bool> accepting_tts_audio_{false};
    std::atomic<bool> tts_stream_finished_{false};
    std::atomic<bool> reconnecting_{false};
    std::atomic<bool> is_thinking_{false};
    std::atomic<bool> had_voice_in_turn_{false};
    std::atomic<bool> hd_capture_in_progress_{false};
    std::atomic<int64_t> last_manual_trigger_us_{0};
    std::atomic<int64_t> last_user_activity_ms_{0};
    std::atomic<uint8_t> screen_sleep_state_{kScreenAwake};
    int dark_fade_step_ = 0;
    uint8_t dark_curtain_opa_ = 0;
    int64_t greet_banner_until_ms_ = 0;
    int64_t interact_banner_until_ms_ = 0;
    int64_t fortune_dismiss_at_ms_ = 0;
    int64_t acupoint_dismiss_at_ms_ = 0;
    int64_t pair_dismiss_at_ms_ = 0;
    int64_t last_silent_comfort_ms_ = -180000;
    int64_t last_hug_rock_local_ms_ = -30000;
    int64_t last_shake_fortune_ms_ = -20000;
    bool poke_pose_toggle_ = false;
    std::deque<int64_t> silent_pet_timestamps_ms_;
    std::atomic<bool> fortune_tts_context_{false};

    // Round 8: Dual-mechanism proactive reminder & simulated dark/pulse HIL state
    std::atomic<int> sim_dark_override_{-1}; // -1=real LTR-578ALS-01, 1=sim pitch-dark, 0=sim bright
    std::atomic<bool> idle_tap_pending_{false};
    std::atomic<bool> idle_double_tap_armed_{false};
    int sim_pulse_mode_ = -1; // -1=real MAX30102, 0=sim finger off, 1=sim measuring, 2=sim locked
    int sim_pulse_bpm_ = 76;
    int sim_pulse_spo2_ = 98;
    std::atomic<bool> protected_reminder_playback_{false};
    std::atomic<bool> pending_strong_reminder_listen_{false};
    std::atomic<bool> reminder_reply_window_active_{false};
    int strong_reminder_reply_timeout_sec_ = 15;
    int64_t reminder_reply_deadline_ms_ = 0;
    std::string active_reminder_id_;
    std::string active_reminder_cmd_id_;

    // Round 8 Task 0 Fix 3: Resume looping Wuyin track seamlessly after one-shot poke/stroke SFX
    std::string resume_wuyin_after_sfx_track_;
    int resume_wuyin_after_sfx_min_ = 30;

    // Round 7.1: 4-7-8 Co-Frequency Breathing Guide state machine (100% offline-capable)
    std::atomic<bool> breathing_active_{false};
    struct BreathingGuideState {
        bool in_summary = false;
        int total_cycles = 2;
        int current_cycle = 1;
        int phase_idx = 0; // 0=inhale(4s), 1=hold(7s), 2=exhale(8s)
        int speed_scale = 1;
        int64_t started_at_ms = 0;
        int64_t phase_started_ms = 0;
        int64_t summary_until_ms = 0;
        int before_bpm = 0;
        int after_bpm = 0;
        int spo2_pct = 0;
        int sim_after_bpm = 0;
        int sim_spo2 = 0;
    } breath_state_;

    // Round 7.2: Offline Five-Tone (五音疗愈) Sleep Companion Player state
    std::atomic<bool> wuyin_playing_{false};
    int wuyin_fade_minutes_ = 30;
    int wuyin_touch_cycle_idx_ = -1;
    std::string deferred_wuyin_track_;
    int deferred_wuyin_fade_min_ = 30;
    int deferred_wuyin_fade_sec_ = 0;

    // Round 7.4: Persisted latest 5 lit Star Mansion Badges for 8s IDLE carousel
    struct StarBadgeEntry {
        std::string four_symbol;
        std::string star_host;
        std::string color;
        std::string title;
    };
    std::deque<StarBadgeEntry> recent_stars_;
    size_t star_carousel_idx_ = 0;
    std::string serial_cmd_accum_;
    bool serial_nonblock_inited_ = false;

    struct PendingSilentComfortEvent {
        bool active = false;
        std::string sub_type;
        int pet_count = 0;
        uint32_t turn_seq = 0;
        uint16_t frame_id = 0;
        int64_t armed_at_ms = 0;
    } pending_silent_ev_;

    bool pulse_beat_toggle_ = false;
    std::atomic<bool> sensor_ui_refresh_pending_{false};
    uint32_t current_turn_id_ = 0;
    int clock_ticks_ = 0;
    int total_ticks_ = 0;

    // Persisted NVS "baize" config & live L3 multimodal UI state (default volume=66 matches Round 2 linear speaker AEC baseline)
    int current_volume_ = 66;
    bool vision_privacy_ = true;
    bool dark_dnd_ = true;
    bool solar_term_auto_ = true;
    bool solar_term_manual_pin_ = false;
    bool device_paired_ = true;
    std::string paired_key_fp_ = "seed_dev";
    std::string skin_id_ = "pixel_classic";
    std::string solar_term_ = "daxue";
    std::string persisted_wake_cn_ = "白泽白泽";
    std::string current_identity_badge_ = "主人";
    std::string current_expression_ = "calm";
    std::string current_action_card_;
    std::string current_wuyin_track_;
    std::string current_user_subtitle_;
    std::string current_assistant_subtitle_;

    void LoadPersistedBaizeConfig();
    void SaveRecentStarsToNvs();
    void RefreshStarCarouselBadge(bool advance_next);
    void SendReminderAck(const std::string& reminder_id, const std::string& command_id,
                         const char* status, const char* reply_mode);
    void StartStrongReminderReplyWindow();
    void OnBreathingTimerTick();
    void HandleDebugInjectJson(const cJSON* root);
    void PollOfflineSerialDebugCmd();
    void ApplyVisionPrivacyState(bool enabled, bool persist_nvs);
    void PumpVisionUploadSlice();
    void RecordSilentPetAndCheckComfort(const char* action_name, bool injected);
    void TriggerSilentComfort(const std::string& sub_type, int pet_count, bool bypass_cooldown);
    void EmitSilentComfortJson(const std::string& sub_type, int pet_count, uint32_t turn_seq,
                               uint16_t frame_id, bool has_image);
    void TouchUserActivity();
    void StartDarkCompanionFadeOut();
    void OnDarkCurtainTimerTick();
    void OnProximityGreet(uint16_t ps_raw, uint16_t ps_baseline, float als_lux, bool is_dark);
    void RefreshSensorBar();
    void SendTelemetryNow(const char* trigger_reason);
    void LogSensorsAuditSummary();
    void OnWakeWordDetected();
    void BeginListeningTurn(const std::string& trigger_label);
    void EnterThinkingState(const char* subtitle_hint = nullptr);
    void RefreshTopBar();
    void RefreshIdlePrompt();
    void RefreshMoodBadges();
    void OnClockTimer();
    void OnLocalVadSilenceTimeout();
    void OnIdleSingleTapWakeTimer();
    void SetListeningMode(ListeningMode mode);
};

#endif // _APPLICATION_H_
