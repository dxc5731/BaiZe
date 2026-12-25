// BaiZe Watch Mode wiring v1
#ifndef BAIZE_UI_H
#define BAIZE_UI_H

#include "lcd_display.h"
#include "baize_sdcard.h"
#include "baize_pixel_assets.h"

#include <atomic>
#include <cstdint>
#include <functional>
#include <string>

// Commercial-Grade Zero-Text-Clutter Guofeng Pixel BaiZe Companion Stage (320x240 LVGL v9):
// - 150 KB PSRAM pre-rendered 320x240 ordered-dithered Guofeng gradient background (#CBE9EE -> #ECF4F0 -> #F7EFE0)
// - Bounded PSRAM cache for the 92x92 RGB565A8 sprite frames and separate lip-sync patches.
// - 99 KB PSRAM 184x184 RGB565A8 1:1 active display frame buffer (C++ 2x integer nearest-neighbor blit @ 11 FPS, 0 SPI/decode lag)
// - 4-Corner Minimalist Micro-HUD (18x12 cloud signal + guest pill, 16x12 eyelash eye + ♪ note, 26.0℃ · 59%, 12x12 seasonal icon + 2 chars)
// - On-Demand Xuan-Paper Transient Overlays (#FAF3E6 + #DFB3AE + #5A4A48, 0 B LVGL leak) & 100% Silent Star Memory Archiving
class BaizeStageDisplay : public SpiLcdDisplay {
public:
    BaizeStageDisplay(esp_lcd_panel_io_handle_t panel_io, esp_lcd_panel_handle_t panel,
                      int width, int height, int offset_x, int offset_y,
                      bool mirror_x, bool mirror_y, bool swap_xy, DisplayFonts fonts);
    ~BaizeStageDisplay() override;

    void SetBaizeTopBar(const char* wifi_text, bool gw_connected,
                        const char* wake_word_cn = nullptr,
                        bool vision_privacy = true,
                        const char* identity_badge = nullptr) override;

    void SetBaizeStatePanel(const char* state_text, uint32_t accent_rgb = 0x7FC7A6) override;

    void SetBaizeMoodAndBadge(const char* expression_code,
                              const char* action_card_code = nullptr,
                              const char* wuyin_track = nullptr) override;

    void SetBaizeDialogueTurn(const char* user_line, const char* assistant_line) override;
    void SetChatMessage(const char* role, const char* content) override;
    void UpdateStatusBar(bool update_all = false) override;

    void SetBaizeSensorBar(const char* env_line, bool is_dark,
                           const char* pulse_line, int pulse_mode, bool beat_toggle) override;
    void SetBaizeSensorReadings(bool env_valid, float temp_c, float hum_rh,
                                bool finger_on, bool bio_locked, int bpm, int spo2) override;

    void SetDarkCurtainOpacity(uint8_t opa) override;
    uint8_t GetDarkCurtainOpacity() const override { return curtain_opa_.load(); }

    void SetBaizeSkinAndSolarTerm(const char* skin_id,
                                  const char* solar_term,
                                  bool solar_term_auto) override;

    void SetBaizeDialoguePhase(int phase) override;
    void SetBaizeAudioEnergyCallbacks(std::function<uint32_t()> get_mic_rms,
                                      std::function<uint32_t()> get_tts_spk_rms) override;
    void ShowBaizeWuyinTransientToast(const char* track_code, bool stopped = false) override;
    void ShowBaizeHdViewfinder(bool visible) override;

    void ShowBaizeFortuneShaking() override;
    void ShowBaizeFortuneCard(const char* sign_no,
                              const char* sign_title,
                              const char* sign_poem,
                              const char* yi,
                              const char* ji,
                              const char* date_str = nullptr) override;
    void HideBaizeFortuneCard() override;
    bool IsBaizeFortuneCardVisible() const override { return fortune_visible_.load(); }

    void SetBaizeWuyinPillState(const char* track_code, int fade_minutes, int env_pct = 100) override;

    void ShowBaizeBreathingFrame(int cycle_idx, int total_cycles,
                                 const char* phase_code, float phase_progress,
                                 int phase_rem_sec, int live_bpm) override;
    void ShowBaizeBreathingSummary(int cycles, int duration_sec,
                                   int before_bpm, int after_bpm, int spo2_pct) override;
    void HideBaizeBreathingOverlay() override;
    bool IsBaizeBreathingOverlayVisible() const override { return breath_visible_.load(); }

    void ShowBaizeAcupointCard(const char* code, const char* name_cn,
                               const char* body_part_cn, const char* state_label,
                               const char* location_tip,
                               uint8_t rel_x_pct = 50, uint8_t rel_y_pct = 50) override;
    void HideBaizeAcupointCard() override;
    bool IsBaizeAcupointCardVisible() const override { return acupoint_visible_.load(); }

    // 100% Silent Star Memory Archiving on embedded screen (synced strictly to App in background!)
    void PlayBaizeFlyingStar(const char* four_symbol, const char* star_host,
                             const char* color_code, const char* title) override;
    void SetBaizeIdleStarBadge(const char* four_symbol, const char* star_host,
                               const char* color_code, const char* title,
                               int badge_idx, int badge_total) override;

    void ShowBaizePairingCard(const char* pair_code, int expires_sec = 600) override;
    void ShowBaizePairingSuccess(const char* status_hint = nullptr) override;
    void HideBaizePairingCard() override;
    bool IsBaizePairingCardVisible() const override { return pair_visible_.load(); }

    // Demo Round: PC screen mirror indicator dot + transient Xuan-paper hint capsule
    void SetBaizeMirrorIndicator(bool on) override;
    void ShowBaizeHintToast(const char* text, int duration_ms = 1200, bool bottom = false) override;
    void RequestBaizeFullRedraw() override;

    int FormatBaizeWatchStatsJson(char* buf, size_t cap) override;

private:
    void DestroyHintToastLocked();

    // Mirror indicator + hint toast
    lv_obj_t* mirror_dot_ = nullptr;
    bool mirror_on_ = false;
    lv_obj_t* hint_toast_ = nullptr;
    lv_obj_t* hint_toast_lbl_ = nullptr;
    int64_t hint_toast_hide_at_ms_ = 0;
    bool hint_toast_fading_ = false;

    struct HudIconRuntime {
        lv_image_dsc_t dsc = {};
        uint8_t* data = nullptr;
    };

    struct MouthPatchRuntime {
        bool valid = false;
        uint8_t x = 0;
        uint8_t y = 0;
        uint8_t* mid_buf = nullptr;  // 16x12x3 RGB565A8 in PSRAM
        uint8_t* open_buf = nullptr; // 16x12x3 RGB565A8 in PSRAM
    };

    void AllocateAndPreloadPsramAssets();
    void RenderDitheredBackgroundLocked();
    void BlitSprite2xToActiveBufferLocked(BaizePixelAssets::PoseId pose,
                                          uint8_t frame_idx,
                                          uint8_t mouth_level);
    void BuildStageUi();
    void RefreshCornerHudLocked();
    void OnAnimTimerLocked(); // Runs inside esp_lvgl_port lock (90ms = 11.1 FPS)
    void EnforceOverlayZOrderLocked();

    void UpdateOrCreatePulsePillLocked();
    void DestroyPulsePillLocked();
    void DestroyWuyinToastLocked();
    void DestroyHdViewfinderLocked();
    void EnsureBreathingOverlayLocked();
    void DestroyBreathingOverlayLocked();
    void DestroyFortuneOverlayLocked();
    void DestroyAcupointOverlayLocked();
    void DestroyPairingOverlayLocked();

    // PSRAM zero-stutter buffers (0 B internal DMA SRAM!)
    uint16_t* psram_bg_rgb565_ = nullptr;      // 320x240x2 = 153,600 B
    static constexpr size_t kSpriteCacheSlots = 4;
    uint8_t* psram_sprite_pool_ = nullptr;
    int sprite_cache_ids_[kSpriteCacheSlots] = {-1, -1, -1, -1};
    uint8_t* psram_active_frame_ = nullptr;    // 184x184x3 = 101,568 B
    lv_image_dsc_t bg_img_dsc_ = {};
    lv_image_dsc_t active_sprite_dsc_ = {};
    MouthPatchRuntime mouth_patches_[BaizePixelAssets::kPoseCount];
    HudIconRuntime icon_net_online_;
    HudIconRuntime icon_net_reconn_;
    HudIconRuntime icon_net_offline_;
    HudIconRuntime icon_eye_open_;
    HudIconRuntime icon_eye_closed_;
    HudIconRuntime icon_wuyin_note_;
    HudIconRuntime icon_solar_[4]; // 0=winter, 1=spring, 2=summer, 3=autumn

    // Permanent Minimalist Stage Widgets (only 8 lightweight widgets total!)
    lv_obj_t* bg_img_ = nullptr;
    lv_obj_t* sprite_img_ = nullptr;
    lv_obj_t* net_icon_img_ = nullptr;
    lv_obj_t* guest_pill_lbl_ = nullptr;
    lv_obj_t* wake_word_lbl_ = nullptr;
    lv_obj_t* wuyin_note_img_ = nullptr;
    lv_obj_t* eye_icon_img_ = nullptr;
    lv_obj_t* env_corner_lbl_ = nullptr;
    lv_obj_t* solar_box_ = nullptr;
    lv_obj_t* solar_icon_img_ = nullptr;
    lv_obj_t* solar_corner_lbl_ = nullptr;

    // On-Demand Xuan-Paper Transient Overlays (#FAF3E6 bg + #DFB3AE border + #5A4A48 ink, 0 leak)
    lv_obj_t* pulse_pill_ = nullptr;
    lv_obj_t* pulse_pill_lbl_ = nullptr;
    lv_obj_t* wuyin_toast_ = nullptr;
    lv_obj_t* wuyin_toast_lbl_ = nullptr;
    lv_obj_t* hd_viewfinder_ = nullptr;

    lv_obj_t* breath_overlay_ = nullptr;
    lv_obj_t* breath_ring_outer_ = nullptr;
    lv_obj_t* breath_ring_mid_ = nullptr;
    lv_obj_t* breath_ring_core_ = nullptr;
    lv_obj_t* breath_pill_ = nullptr;
    lv_obj_t* breath_phase_label_ = nullptr;

    lv_obj_t* fortune_overlay_ = nullptr;
    lv_obj_t* fortune_title_label_ = nullptr;
    lv_obj_t* fortune_poem_label_ = nullptr;
    lv_obj_t* fortune_yi_label_ = nullptr;
    lv_obj_t* fortune_ji_label_ = nullptr;

    lv_obj_t* acupoint_overlay_ = nullptr;
    lv_obj_t* acupoint_pulse_ring_ = nullptr;
    lv_obj_t* acupoint_target_dot_ = nullptr;
    int acupoint_dot_cx_ = 40;
    int acupoint_dot_cy_ = 54;

    lv_obj_t* pair_overlay_ = nullptr;
    lv_obj_t* pair_code_label_ = nullptr;
    lv_obj_t* pair_sub_label_ = nullptr;
    lv_obj_t* pair_foot_label_ = nullptr;

    // Top-layer pure black dimming curtain (Round 5 night <=0.8 lux smooth sleep)
    lv_obj_t* dark_curtain_ = nullptr;
    lv_timer_t* anim_timer_ = nullptr;

    // Live animation & state tracking
    BaizeSdSkinTheme active_skin_;
    BaizeSdSolarTerm active_term_;
    bool solar_term_auto_ = true;
    int net_status_ = 0; // 0=offline, 1=wifi_only_reconn, 2=wifi_and_l2_online
    bool vision_privacy_ = true;
    bool is_guest_ = false;
    bool wuyin_active_ = false;
    std::string wake_word_cn_ = "白泽白泽";
    std::string active_expr_ = "calm";
    std::atomic<int> dialogue_phase_{0}; // 0=idle, 1=listening, 2=thinking, 3=speaking
    std::function<uint32_t()> get_mic_rms_cb_;
    std::function<uint32_t()> get_tts_spk_rms_cb_;

    // Last rendered sprite key (skips 2x blit & SPI DMA flush when unchanged!)
    int rendered_pose_ = -1;
    int rendered_frame_ = -1;
    int rendered_mouth_ = -1;
    std::string rendered_skin_id_;

    uint32_t anim_tick_ = 0;
    uint32_t next_blink_tick_ = 42;
    int blink_step_ = -1;
    float smoothed_mic_rms_ = 0.0f;
    float smoothed_spk_rms_ = 0.0f;

    // MAX30102 transient bottom-center capsule state (2s linger after finger leaves)
    bool pulse_finger_on_ = false;
    bool pulse_locked_ = false;
    int pulse_bpm_ = 0;
    int pulse_spo2_ = 0;
    int64_t pulse_hide_at_ms_ = 0;
    int64_t wuyin_toast_hide_at_ms_ = 0;

    std::string last_top_sig_;
    std::string last_env_text_;
    std::atomic<uint8_t> curtain_opa_{0};
    std::atomic<bool> fortune_visible_{false};
    std::atomic<bool> fortune_shaking_{false};
    std::atomic<bool> breath_visible_{false};
    std::atomic<bool> acupoint_visible_{false};
    std::atomic<bool> pair_visible_{false};
    std::atomic<bool> hd_viewfinder_visible_{false};
};

#endif // BAIZE_UI_H
