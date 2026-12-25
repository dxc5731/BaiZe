#ifndef DISPLAY_H
#define DISPLAY_H

#include <lvgl.h>
#include <esp_timer.h>
#include <esp_log.h>
#include <esp_pm.h>

#include <string>
#include <chrono>
#include <functional>
#include <vector>

struct DisplayFonts {
    const lv_font_t* text_font = nullptr;
    const lv_font_t* icon_font = nullptr;
    const lv_font_t* emoji_font = nullptr;
};

// Demo Round: one five-emotion six-color memory star bead on the "腕上星晷" watch face
struct BaizeWatchStarSpec {
    uint8_t color_idx = 5;   // 0=danzhu 1=hupo 2=shuangyue 3=cangdai 4=xuanming 5=wenyu
    uint8_t radius = 6;      // 5..7 px (memory weight)
    bool demo = false;       // true = preset demo filler star (real L3 stars always first)
    std::string label;       // e.g. "温玉 · 室宿 | 秋夜答辩终落定"
};

class Display {
public:
    Display();
    virtual ~Display();

    virtual void SetStatus(const char* status);
    virtual void ShowNotification(const char* notification, int duration_ms = 3000);
    virtual void ShowNotification(const std::string &notification, int duration_ms = 3000);
    virtual void SetEmotion(const char* emotion);
    virtual void SetChatMessage(const char* role, const char* content);
    virtual void SetIcon(const char* icon);
    virtual void SetPreviewImage(const lv_img_dsc_t* image);
    virtual void SetTheme(const std::string& theme_name);
    virtual std::string GetTheme() { return current_theme_name_; }
    virtual void UpdateStatusBar(bool update_all = false);
    virtual void SetPowerSaveMode(bool on);
    virtual void SetBaizeTopBar(const char* wifi_text, bool gw_connected,
                                const char* wake_word_cn = nullptr,
                                bool vision_privacy = true,
                                const char* identity_badge = nullptr) {
        (void)wifi_text;
        (void)gw_connected;
        (void)wake_word_cn;
        (void)vision_privacy;
        (void)identity_badge;
    }
    virtual void SetBaizeStatePanel(const char* state_text, uint32_t accent_rgb = 0x7FC7A6) {
        SetStatus(state_text);
        (void)accent_rgb;
    }
    virtual void SetBaizeMoodAndBadge(const char* expression_code,
                                      const char* action_card_code = nullptr,
                                      const char* wuyin_track = nullptr) {
        (void)expression_code;
        (void)action_card_code;
        (void)wuyin_track;
    }
    virtual void SetBaizeDialogueTurn(const char* user_line, const char* assistant_line) {
        if (assistant_line && assistant_line[0] != '\0') {
            SetChatMessage("assistant", assistant_line);
        } else if (user_line && user_line[0] != '\0') {
            SetChatMessage("user", user_line);
        }
    }
    // Round 5: Micro-environment bar + "祥云探脉" capsule (pulse_mode: 0=idle, 1=measuring, 2=locked, -1=offline)
    virtual void SetBaizeSensorBar(const char* env_line, bool is_dark,
                                   const char* pulse_line, int pulse_mode, bool beat_toggle) {
        (void)env_line;
        (void)is_dark;
        (void)pulse_line;
        (void)pulse_mode;
        (void)beat_toggle;
    }
    // Round 5: Top-layer pure-black opacity curtain (0..255) for smooth night screen dimming before XL9555 IO1_6=0
    virtual void SetDarkCurtainOpacity(uint8_t opa) { (void)opa; }
    virtual uint8_t GetDarkCurtainOpacity() const { return 0; }

    // Round 6: Data-driven 3-Skin x 24-Solar-Term x 6-Expression Stage & Daily BaiZe Fortune Card Overlay
    virtual void SetBaizeSkinAndSolarTerm(const char* skin_id, const char* solar_term, bool solar_term_auto) {
        (void)skin_id;
        (void)solar_term;
        (void)solar_term_auto;
    }
    virtual void ShowBaizeFortuneShaking() {}
    virtual void ShowBaizeFortuneCard(const char* sign_no,
                                      const char* sign_title,
                                      const char* sign_poem,
                                      const char* yi,
                                      const char* ji,
                                      const char* date_str = nullptr) {
        (void)sign_no;
        (void)sign_title;
        (void)sign_poem;
        (void)yi;
        (void)ji;
        (void)date_str;
    }
    virtual void HideBaizeFortuneCard() {}
    virtual bool IsBaizeFortuneCardVisible() const { return false; }

    // Round 7: 4-7-8 Breathing Nebula Ring, Offline Wuyin Touch Pill, Acupoint Dynamic Card & 6-Color Flying Star
    virtual void SetBaizeWuyinPillState(const char* track_code, int fade_minutes, int env_pct = 100) {
        (void)track_code;
        (void)fade_minutes;
        (void)env_pct;
    }
    virtual void ShowBaizeBreathingFrame(int cycle_idx, int total_cycles,
                                         const char* phase_code, float phase_progress,
                                         int phase_rem_sec, int live_bpm) {
        (void)cycle_idx;
        (void)total_cycles;
        (void)phase_code;
        (void)phase_progress;
        (void)phase_rem_sec;
        (void)live_bpm;
    }
    virtual void ShowBaizeBreathingSummary(int cycles, int duration_sec,
                                           int before_bpm, int after_bpm, int spo2_pct) {
        (void)cycles;
        (void)duration_sec;
        (void)before_bpm;
        (void)after_bpm;
        (void)spo2_pct;
    }
    virtual void HideBaizeBreathingOverlay() {}
    virtual bool IsBaizeBreathingOverlayVisible() const { return false; }

    virtual void ShowBaizeAcupointCard(const char* code, const char* name_cn,
                                       const char* body_part_cn, const char* state_label,
                                       const char* location_tip,
                                       uint8_t rel_x_pct = 50, uint8_t rel_y_pct = 50) {
        (void)code;
        (void)name_cn;
        (void)body_part_cn;
        (void)state_label;
        (void)location_tip;
        (void)rel_x_pct;
        (void)rel_y_pct;
    }
    virtual void HideBaizeAcupointCard() {}
    virtual bool IsBaizeAcupointCardVisible() const { return false; }

    virtual void PlayBaizeFlyingStar(const char* four_symbol, const char* star_host,
                                     const char* color_code, const char* title) {
        (void)four_symbol;
        (void)star_host;
        (void)color_code;
        (void)title;
    }
    virtual void SetBaizeIdleStarBadge(const char* four_symbol, const char* star_host,
                                       const char* color_code, const char* title,
                                       int badge_idx, int badge_total) {
        (void)four_symbol;
        (void)star_host;
        (void)color_code;
        (void)title;
        (void)badge_idx;
        (void)badge_total;
    }

    // Round 8: High-contrast 6-Digit Pairing Card (【瑞兽结契 · 6位配对码】)
    virtual void ShowBaizePairingCard(const char* pair_code, int expires_sec = 600) {
        (void)pair_code;
        (void)expires_sec;
    }
    virtual void ShowBaizePairingSuccess(const char* status_hint = nullptr) {
        (void)status_hint;
    }
    virtual void HideBaizePairingCard() {}
    virtual bool IsBaizePairingCardVisible() const { return false; }

    // UI Remake: Real-time audio-driven animation phase & energy callbacks + non-obstructive HD viewfinder corners
    // phase: 0=idle, 1=listening, 2=thinking, 3=speaking
    virtual void SetBaizeDialoguePhase(int phase) { (void)phase; }
    virtual void SetBaizeAudioEnergyCallbacks(std::function<uint32_t()> get_mic_rms,
                                              std::function<uint32_t()> get_tts_spk_rms) {
        (void)get_mic_rms;
        (void)get_tts_spk_rms;
    }
    virtual void ShowBaizeWuyinTransientToast(const char* track_code, bool stopped = false) {
        (void)track_code;
        (void)stopped;
    }
    virtual void ShowBaizeHdViewfinder(bool visible) { (void)visible; }
    virtual void SetBaizeSensorReadings(bool env_valid, float temp_c, float hum_rh,
                                        bool finger_on, bool bio_locked, int bpm, int spo2) {
        (void)env_valid;
        (void)temp_c;
        (void)hum_rh;
        (void)finger_on;
        (void)bio_locked;
        (void)bpm;
        (void)spo2;
    }

    // Demo Round: Key-triggered PC screen mirror indicator / transient hint capsule
    virtual void SetBaizeMirrorIndicator(bool on) { (void)on; }
    virtual void ShowBaizeHintToast(const char* text, int duration_ms = 1200, bool bottom = false) {
        (void)text;
        (void)duration_ms;
        (void)bottom;
    }
    virtual void RequestBaizeFullRedraw() {}

    // Demo Round: "腕上星晷" QMI8658 gravity five-emotion star watch face
    virtual bool EnterBaizeWatchMode() { return false; }
    virtual void ExitBaizeWatchMode(bool animate = true) { (void)animate; }
    virtual bool IsBaizeWatchModeActive() const { return false; }
    virtual void SetBaizeWatchStars(const std::vector<BaizeWatchStarSpec>& stars, int spawn_new_from = -1) {
        (void)stars;
        (void)spawn_new_from;
    }
    virtual void SetBaizeWatchClock(int hh, int mm, bool valid) {
        (void)hh;
        (void)mm;
        (void)valid;
    }
    virtual void SetBaizeWatchHeart(int bpm, bool live) {
        (void)bpm;
        (void)live;
    }
    // Returns 0 = nothing, 1 = star bead hit (capsule shown), 2 = outer dark corner (exit request)
    virtual int HandleBaizeWatchTap(int x, int y) {
        (void)x;
        (void)y;
        return 0;
    }
    virtual void ShowBaizeWatchCapsule(const char* text, int duration_ms = 2500) {
        (void)text;
        (void)duration_ms;
    }
    virtual void SetBaizeWatchImuSource(std::function<bool(float&, float&, float&)> screen_reading_cb) {
        (void)screen_reading_cb;
    }
    virtual int FormatBaizeWatchStatsJson(char* buf, size_t cap) {
        if (cap > 0) buf[0] = '\0';
        return 0;
    }
    virtual bool GetBaizeWatchBeadPos(int idx, int& x, int& y) {
        (void)idx;
        x = 0;
        y = 0;
        return false;
    }

    inline int width() const { return width_; }
    inline int height() const { return height_; }

protected:
    int width_ = 0;
    int height_ = 0;
    
    esp_pm_lock_handle_t pm_lock_ = nullptr;
    lv_display_t *display_ = nullptr;

    lv_obj_t *emotion_label_ = nullptr;
    lv_obj_t *network_label_ = nullptr;
    lv_obj_t *status_label_ = nullptr;
    lv_obj_t *notification_label_ = nullptr;
    lv_obj_t *mute_label_ = nullptr;
    lv_obj_t *battery_label_ = nullptr;
    lv_obj_t* chat_message_label_ = nullptr;
    lv_obj_t* low_battery_popup_ = nullptr;
    lv_obj_t* low_battery_label_ = nullptr;
    
    const char* battery_icon_ = nullptr;
    const char* network_icon_ = nullptr;
    bool muted_ = false;
    std::string current_theme_name_;

    std::chrono::system_clock::time_point last_status_update_time_;
    esp_timer_handle_t notification_timer_ = nullptr;

    friend class DisplayLockGuard;
    virtual bool Lock(int timeout_ms = 0) = 0;
    virtual void Unlock() = 0;
};


class DisplayLockGuard {
public:
    DisplayLockGuard(Display *display) : display_(display) {
        if (!display_->Lock(30000)) {
            ESP_LOGE("Display", "Failed to lock display");
        }
    }
    ~DisplayLockGuard() {
        display_->Unlock();
    }

private:
    Display *display_;
};

class NoDisplay : public Display {
private:
    virtual bool Lock(int timeout_ms = 0) override {
        return true;
    }
    virtual void Unlock() override {}
};

#endif
