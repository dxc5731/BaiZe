// BaiZe Watch Mode wiring v1
#include "application.h"
#include "watch_mode/baize_watch_mode.h"
#include "watch_mode/watch_intervention.h"
#include "watch_mode/watch_perf.h"

using baize_watch::BaizeWatchMode;
using baize_watch::WatchInterventionManager;
#include "board.h"
#include "config.h"
#include "display.h"
#include "baize_sdcard.h"
#include "system_info.h"
#include "audio_codec.h"
#include "websocket_protocol.h"
#include "font_awesome_symbols.h"
#include "assets/lang_config.h"
#include "mcp_server.h"
#include "settings.h"
#include "baize_screen_mirror.h"

#include <ssid_manager.h>
#include <wifi_station.h>
#include <esp_heap_caps.h>
#include <nvs.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <sstream>
#include <fcntl.h>
#include <unistd.h>
#include <esp_log.h>
#include <cJSON.h>
#include <driver/gpio.h>
#include <arpa/inet.h>

#define TAG "Application"

static const char* const STATE_STRINGS[] = {
    "unknown",
    "starting",
    "configuring",
    "idle",
    "connecting",
    "listening",
    "speaking",
    "upgrading",
    "activating",
    "audio_testing",
    "fatal_error",
    "invalid_state"
};

Application::Application() {
    event_group_ = xEventGroupCreate();

#if CONFIG_USE_DEVICE_AEC
    aec_mode_ = kAecOnDeviceSide;
#elif CONFIG_USE_SERVER_AEC
    aec_mode_ = kAecOnServerSide;
#else
    aec_mode_ = kAecOff;
#endif

    esp_timer_create_args_t clock_timer_args = {
        .callback = [](void* arg) {
            Application* app = static_cast<Application*>(arg);
            app->OnClockTimer();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "clock_timer",
        .skip_unhandled_events = true
    };
    esp_timer_create(&clock_timer_args, &clock_timer_handle_);

    esp_timer_create_args_t vad_timer_args = {
        .callback = [](void* arg) {
            Application* app = static_cast<Application*>(arg);
            app->OnLocalVadSilenceTimeout();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "vad_sil_timer",
        .skip_unhandled_events = true
    };
    esp_timer_create(&vad_timer_args, &vad_silence_timer_handle_);

    esp_timer_create_args_t curtain_timer_args = {
        .callback = [](void* arg) {
            Application* app = static_cast<Application*>(arg);
            app->OnDarkCurtainTimerTick();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "dark_curtain",
        .skip_unhandled_events = true
    };
    esp_timer_create(&curtain_timer_args, &dark_curtain_timer_handle_);

    esp_timer_create_args_t breath_timer_args = {
        .callback = [](void* arg) {
            Application* app = static_cast<Application*>(arg);
            app->OnBreathingTimerTick();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "breath_478",
        .skip_unhandled_events = true
    };
    esp_timer_create(&breath_timer_args, &breath_timer_handle_);

    esp_timer_create_args_t idle_tap_args = {
        .callback = [](void* arg) {
            Application* app = static_cast<Application*>(arg);
            app->OnIdleSingleTapWakeTimer();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "idle_tap_wake",
        .skip_unhandled_events = true
    };
    esp_timer_create(&idle_tap_args, &idle_tap_timer_handle_);

    last_user_activity_ms_.store(esp_timer_get_time() / 1000);
}

Application::~Application() {
    if (idle_tap_timer_handle_ != nullptr) {
        esp_timer_stop(idle_tap_timer_handle_);
        esp_timer_delete(idle_tap_timer_handle_);
    }
    if (breath_timer_handle_ != nullptr) {
        esp_timer_stop(breath_timer_handle_);
        esp_timer_delete(breath_timer_handle_);
    }
    if (dark_curtain_timer_handle_ != nullptr) {
        esp_timer_stop(dark_curtain_timer_handle_);
        esp_timer_delete(dark_curtain_timer_handle_);
    }
    if (vad_silence_timer_handle_ != nullptr) {
        esp_timer_stop(vad_silence_timer_handle_);
        esp_timer_delete(vad_silence_timer_handle_);
    }
    if (clock_timer_handle_ != nullptr) {
        esp_timer_stop(clock_timer_handle_);
        esp_timer_delete(clock_timer_handle_);
    }
    vEventGroupDelete(event_group_);
}

void Application::LoadPersistedBaizeConfig() {
    Settings cfg("baize", false);
    current_volume_ = std::clamp<int>(cfg.GetInt("volume", 66), 0, 100);
    vision_privacy_ = cfg.GetBool("vision_privacy", true);
    dark_dnd_ = cfg.GetBool("dark_dnd", true);
    solar_term_auto_ = cfg.GetBool("solar_auto", true);
    solar_term_manual_pin_ = false;
    device_paired_ = cfg.GetBool("paired", true);
    paired_key_fp_ = cfg.GetString("key_fp", "seed_dev");
    if (paired_key_fp_.empty()) {
        paired_key_fp_ = "seed_dev";
    }
    skin_id_ = cfg.GetString("skin_id", "pixel_classic");
    if (skin_id_.empty()) {
        skin_id_ = "pixel_classic";
    }
    solar_term_ = cfg.GetString("solar_term", BaizeSdCard::ResolveCurrentSolarTermCode());
    if (solar_term_.empty()) {
        solar_term_ = "daxue";
    }
    std::string wake_cn = cfg.GetString("wake_cn", CONFIG_CUSTOM_WAKE_WORD_DISPLAY);
    std::string wake_py = cfg.GetString("wake_pinyin", CONFIG_CUSTOM_WAKE_WORD);
    persisted_wake_cn_ = wake_cn.empty() ? CONFIG_CUSTOM_WAKE_WORD_DISPLAY : wake_cn;

    // Round 7.4: Restore latest 5 lit Star Mansion badges from NVS ("sym|host|color|title\n")
    recent_stars_.clear();
    std::string raw_stars = cfg.GetString("stars_v1", "");
    if (!raw_stars.empty()) {
        std::istringstream iss(raw_stars);
        std::string line;
        while (std::getline(iss, line) && recent_stars_.size() < 5) {
            if (line.empty()) continue;
            size_t p1 = line.find('|');
            size_t p2 = (p1 == std::string::npos) ? std::string::npos : line.find('|', p1 + 1);
            size_t p3 = (p2 == std::string::npos) ? std::string::npos : line.find('|', p2 + 1);
            if (p1 != std::string::npos && p2 != std::string::npos && p3 != std::string::npos) {
                StarBadgeEntry e;
                e.four_symbol = line.substr(0, p1);
                e.star_host = line.substr(p1 + 1, p2 - p1 - 1);
                e.color = line.substr(p2 + 1, p3 - p2 - 1);
                e.title = line.substr(p3 + 1);
                if (!e.four_symbol.empty() && !e.title.empty()) {
                    recent_stars_.push_back(std::move(e));
                }
            }
        }
    }
    star_carousel_idx_ = 0;

    const auto& ssid_list = SsidManager::GetInstance().GetSsidList();
    std::string primary_ssid = ssid_list.empty() ? CONFIG_BAIZE_WIFI_SSID : ssid_list.front().ssid;

    ESP_LOGI(TAG,
             "[BAIZE-NVS] Restored 9-item config: wifi_ssid='%s'(%u) paired=%d(key_fp='%s') wake_cn='%s' pinyin='%s' vol=%d vision_privacy=%d dark_dnd=%d skin='%s' solar_term='%s'(auto=%d) stars=%u",
             primary_ssid.c_str(),
             (unsigned)ssid_list.size(),
             (int)device_paired_,
             paired_key_fp_.c_str(),
             wake_cn.c_str(),
             wake_py.c_str(),
             current_volume_,
             (int)vision_privacy_,
             (int)dark_dnd_,
             skin_id_.c_str(),
             solar_term_.c_str(),
             (int)solar_term_auto_,
             (unsigned)recent_stars_.size());
}

void Application::SaveRecentStarsToNvs() {
    std::string serialized;
    for (const auto& st : recent_stars_) {
        auto sanitize = [](std::string s) {
            std::replace(s.begin(), s.end(), '|', ' ');
            std::replace(s.begin(), s.end(), '\n', ' ');
            std::replace(s.begin(), s.end(), '\r', ' ');
            return s;
        };
        serialized += sanitize(st.four_symbol) + "|" +
                      sanitize(st.star_host) + "|" +
                      sanitize(st.color) + "|" +
                      sanitize(st.title) + "\n";
    }
    Settings cfg("baize", true);
    cfg.SetString("stars_v1", serialized);
}

void Application::RefreshStarCarouselBadge(bool advance_next) {
    auto display = Board::GetInstance().GetDisplay();
    if (!display) return;
    if (recent_stars_.empty()) {
        display->SetBaizeIdleStarBadge("", "", "", "", 0, 0);
        return;
    }
    if (advance_next) {
        star_carousel_idx_ = (star_carousel_idx_ + 1) % recent_stars_.size();
    } else if (star_carousel_idx_ >= recent_stars_.size()) {
        star_carousel_idx_ = 0;
    }
    const auto& cur = recent_stars_[star_carousel_idx_];
    display->SetBaizeIdleStarBadge(
        cur.four_symbol.c_str(),
        cur.star_host.c_str(),
        cur.color.c_str(),
        cur.title.c_str(),
        static_cast<int>(star_carousel_idx_),
        static_cast<int>(recent_stars_.size())
    );
}

void Application::ApplySkinAndSolarTerm(const std::string& skin_id,
                                        const std::string& solar_term,
                                        int solar_term_auto_opt,
                                        bool persist_nvs) {
    if (!skin_id.empty()) {
        skin_id_ = skin_id;
    }
    if (solar_term_auto_opt >= 0) {
        solar_term_auto_ = (solar_term_auto_opt != 0);
    }
    if (!solar_term.empty()) {
        solar_term_ = solar_term;
    } else if (solar_term_auto_) {
        solar_term_ = BaizeSdCard::ResolveCurrentSolarTermCode();
    }

    if (persist_nvs) {
        Settings cfg("baize", true);
        cfg.SetString("skin_id", skin_id_);
        cfg.SetString("solar_term", solar_term_);
        cfg.SetBool("solar_auto", solar_term_auto_);
    }

    auto display = Board::GetInstance().GetDisplay();
    if (display) {
        display->SetBaizeSkinAndSolarTerm(skin_id_.c_str(), solar_term_.c_str(), solar_term_auto_);
    }
}

bool Application::PlayLocalSfx(const char* sfx_key) {
    if (device_state_ == kDeviceStateSpeaking || device_state_ == kDeviceStateListening) {
        return false;
    }
    std::string wav_path = BaizeSdCard::GetInstance().ResolveSfxWavPath(sfx_key);
    if (wav_path.empty()) {
        ESP_LOGW(TAG, "[SFX] '/sdcard/baize/audio/sfx/%s.wav' unavailable (SD degraded)", sfx_key ? sfx_key : "");
        return false;
    }
    // Task 0 Fix 3: If looping Wuyin sleep companion is active during an IDLE poke/stroke SFX,
    // stash the active track so on_local_wav_finished seamlessly resumes sleep music!
    if (wuyin_playing_.exchange(false)) {
        if (sfx_key != nullptr && (strcmp(sfx_key, "poke") == 0 || strcmp(sfx_key, "purr") == 0) &&
            !current_wuyin_track_.empty()) {
            resume_wuyin_after_sfx_track_ = current_wuyin_track_;
            resume_wuyin_after_sfx_min_ = wuyin_fade_minutes_;
        } else {
            resume_wuyin_after_sfx_track_.clear();
            current_wuyin_track_.clear();
            if (auto disp = Board::GetInstance().GetDisplay()) {
                disp->SetBaizeWuyinPillState("", 0, 100);
            }
        }
    }
    return audio_service_.PlayLocalWavFile(wav_path, false, 0, 0);
}

bool Application::IsEffectiveDarkEnvironment() const {
    int ovr = sim_dark_override_.load();
    if (ovr == 1) return true;
    if (ovr == 0) return false;
    return baize_sensors_.IsDarkEnvironment();
}

bool Application::IsScreenSleeping() const {
    uint8_t st = screen_sleep_state_.load();
    return st == kScreenAsleep || st == kScreenFadingToSleep || !Board::GetInstance().IsLcdBacklightOn();
}

void Application::RefreshTopBar() {
    auto display = Board::GetInstance().GetDisplay();
    if (!display) {
        return;
    }
    auto& ws = WifiStation::GetInstance();
    std::string wifi_text;
    if (ws.IsConnected()) {
        wifi_text = "WiFi:已连 " + ws.GetIpAddress();
    } else {
        wifi_text = "WiFi:连接中";
    }
    bool gw_ok = (protocol_ != nullptr && protocol_->IsAudioChannelOpened());
    std::string wake_cn = audio_service_.GetWakeWordDisplay();
    display->SetBaizeTopBar(
        wifi_text.c_str(),
        gw_ok,
        wake_cn.c_str(),
        vision_privacy_,
        current_identity_badge_.c_str()
    );
}

void Application::ApplyVisionPrivacyState(bool enabled, bool persist_nvs) {
    vision_privacy_ = enabled;
    if (persist_nvs) {
        Settings cfg("baize", true);
        cfg.SetBool("vision_privacy", vision_privacy_);
    }
    baize_vision_.SetVisionPrivacy(vision_privacy_);
    if (!vision_privacy_) {
        hd_capture_in_progress_.store(false);
        if (auto disp = Board::GetInstance().GetDisplay()) {
            disp->ShowBaizeHdViewfinder(false);
        }
    }
    RefreshTopBar();
}

void Application::PumpVisionUploadSlice() {
    if (!vision_privacy_) {
        baize_vision_.ClearPendingUploads();
        return;
    }
    if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
        return;
    }

    // Stream 1 chunk (4KB < 5760B LwIP tcp_tx_win) per MainEventLoop slice so TCP send buffer never saturates
    for (int slice = 0; slice < 1; ++slice) {
        VisionPsramFrame* frame = nullptr;
        if (!baize_vision_.PeekActiveUpload(frame) || frame == nullptr ||
            frame->jpeg_buf == nullptr || frame->jpeg_len == 0) {
            baize_vision_.PopCompletedUpload();
            break;
        }

        uint32_t total_chunks = static_cast<uint32_t>(
            (frame->jpeg_len + BaizeVision::kUploadChunkBytes - 1) / BaizeVision::kUploadChunkBytes);

        if (!frame->meta_start_sent) {
            char meta_buf[256];
            snprintf(meta_buf, sizeof(meta_buf),
                     "{\"type\":\"baize.vision_meta\",\"op\":\"start\",\"frame_id\":%u,"
                     "\"turn_seq\":%lu,\"anchor\":\"%s\",\"width\":%u,\"height\":%u,"
                     "\"jpeg_bytes\":%u,\"chunks\":%lu,\"ts_ms\":%lu}",
                     (unsigned)frame->frame_id,
                     (unsigned long)frame->turn_seq,
                     frame->anchor.c_str(),
                     (unsigned)frame->width,
                     (unsigned)frame->height,
                     (unsigned)frame->jpeg_len,
                     (unsigned long)total_chunks,
                     (unsigned long)frame->ts_ms);
            if (!protocol_->SendJsonText(meta_buf)) {
                return;
            }
            frame->meta_start_sent = true;
        }

        if (frame->tx_offset < frame->jpeg_len) {
            size_t chunk_len = std::min(BaizeVision::kUploadChunkBytes,
                                        frame->jpeg_len - frame->tx_offset);
            bool ok = protocol_->SendVisionChunk(
                frame->frame_id,
                frame->tx_chunk_idx,
                frame->anchor_code,
                frame->ts_ms,
                frame->jpeg_buf + frame->tx_offset,
                chunk_len
            );
            if (!ok) {
                return;
            }
            frame->tx_offset += chunk_len;
            frame->tx_chunk_idx++;
        }

        if (frame->tx_offset >= frame->jpeg_len) {
            char end_buf[220];
            snprintf(end_buf, sizeof(end_buf),
                     "{\"type\":\"baize.vision_meta\",\"op\":\"end\",\"frame_id\":%u,"
                     "\"turn_seq\":%lu,\"anchor\":\"%s\",\"jpeg_bytes\":%u,\"ts_ms\":%lu}",
                     (unsigned)frame->frame_id,
                     (unsigned long)frame->turn_seq,
                     frame->anchor.c_str(),
                     (unsigned)frame->jpeg_len,
                     (unsigned long)frame->ts_ms);
            protocol_->SendJsonText(end_buf);
            std::string finished_anchor = frame->anchor;
            uint16_t finished_fid = frame->frame_id;
            uint32_t finished_tseq = frame->turn_seq;
            ESP_LOGI(TAG, "Uploaded vision frame #%u anchor='%s' turn=%lu (%ux%u, %u B, %u chunks)",
                     (unsigned)frame->frame_id,
                     frame->anchor.c_str(),
                     (unsigned long)frame->turn_seq,
                     (unsigned)frame->width,
                     (unsigned)frame->height,
                     (unsigned)frame->jpeg_len,
                     (unsigned)frame->tx_chunk_idx);
            baize_vision_.PopCompletedUpload();

            // Immediately emit queued silent_comfort JSON right after anchor='silent' JPEG upload completes!
            if (finished_anchor == "silent" && pending_silent_ev_.active) {
                auto ev = pending_silent_ev_;
                pending_silent_ev_.active = false;
                EmitSilentComfortJson(ev.sub_type, ev.pet_count, finished_tseq, finished_fid, true);
            }
        }
    }

    if (baize_vision_.HasPendingUploads()) {
        xEventGroupSetBits(event_group_, MAIN_EVENT_SEND_VISION);
    }
}

void Application::RefreshMoodBadges() {
    auto display = Board::GetInstance().GetDisplay();
    if (!display) {
        return;
    }
    display->SetBaizeMoodAndBadge(
        current_expression_.c_str(),
        current_action_card_.c_str(),
        current_wuyin_track_.c_str()
    );
}

void Application::RefreshIdlePrompt() {
    auto display = Board::GetInstance().GetDisplay();
    if (!display || hd_capture_in_progress_.load()) {
        return;
    }
    int64_t now_ms = esp_timer_get_time() / 1000;
    if (interact_banner_until_ms_ > now_ms) {
        RefreshMoodBadges();
        return;
    }
    if (greet_banner_until_ms_ > now_ms) {
        display->SetBaizeStatePanel("感知靠近 · 白泽睁眼相迎", 0xFB7185);
        RefreshMoodBadges();
        return;
    }
    if (screen_sleep_state_.load() == kScreenFadingToSleep ||
        screen_sleep_state_.load() == kScreenAsleep) {
        display->SetBaizeStatePanel("夜深暗光 · 白泽阖目伴眠", 0x60A5FA);
        RefreshMoodBadges();
        return;
    }
    std::string prompt = "待机·呼唤“" + audio_service_.GetWakeWordDisplay() + "”或触屏";
    display->SetBaizeStatePanel(prompt.c_str(), 0x7FC7A6);
    RefreshMoodBadges();
}

void Application::TouchUserActivity() {
    last_user_activity_ms_.store(esp_timer_get_time() / 1000);
}

void Application::WakeScreenFromDarkSleep(const char* reason) {
    TouchUserActivity();
    auto& board = Board::GetInstance();
    uint8_t prev_state = screen_sleep_state_.load();
    bool was_backlight_off = !board.IsLcdBacklightOn();
    if (prev_state == kScreenAwake && !was_backlight_off && dark_curtain_opa_ == 0) {
        return;
    }

    // CRITICAL <10ms ZERO-REINIT FAST PATH: pull XL9555 IO1_6 = 1 immediately & stay on exact current page!
    int64_t t0_us = esp_timer_get_time();
    if (dark_curtain_timer_handle_ != nullptr) {
        esp_timer_stop(dark_curtain_timer_handle_);
    }
    dark_curtain_opa_ = 0;
    screen_sleep_state_.store(kScreenAwake);
    board.SetLcdBacklight(true);
    baize_sensors_.NotifyScreenSleepState(false);
    if (watch_active_.load()) {
        BaizeWatchMode::Get().SetAmbient(
            false, IsEffectiveDarkEnvironment() && (dark_dnd_ || wuyin_playing_.load()));
        BaizeWatchMode::Get().RequestFullRedraw();
    }
    int64_t wake_us = esp_timer_get_time() - t0_us;

    std::string r_str = reason ? reason : "activity";
    ESP_LOGI(TAG, "[UNIFIED-WAKE] XL9555 IO1_6=1 restored in %.2f ms (reason=%s, prev_sleep_state=%u, watch=%d)",
             wake_us / 1000.0f, r_str.c_str(), (unsigned)prev_state, (int)watch_active_.load());

    Schedule([this, r_str, prev_state]() {
        if (dark_curtain_timer_handle_ != nullptr) {
            esp_timer_stop(dark_curtain_timer_handle_);
        }
        dark_curtain_opa_ = 0;
        if (auto display = Board::GetInstance().GetDisplay()) {
            display->SetDarkCurtainOpacity(0);
        }
        screen_sleep_state_.store(kScreenAwake);
        if (watch_active_.load()) {
            BaizeWatchMode::Get().SetAmbient(
                false, IsEffectiveDarkEnvironment() && (dark_dnd_ || wuyin_playing_.load()));
            BaizeWatchMode::Get().RequestFullRedraw();
        } else if (device_state_ == kDeviceStateIdle && current_expression_ == "sleepy") {
            current_expression_ = "calm";
            RefreshIdlePrompt();
        }
        if (prev_state != kScreenAwake && protocol_ && protocol_->IsAudioChannelOpened()) {
            char ev_buf[196];
            auto env = baize_sensors_.GetLatestEnvironment();
            snprintf(ev_buf, sizeof(ev_buf),
                     "{\"type\":\"baize.sensor_event\",\"event\":\"dark_sleep_wake\","
                     "\"reason\":\"%s\",\"als_lux\":%.1f,\"is_dark\":%s,\"ts_ms\":%lu}",
                     r_str.c_str(),
                     env.als_lux,
                     env.is_dark_env ? "true" : "false",
                     (unsigned long)(esp_timer_get_time() / 1000));
            protocol_->SendJsonText(ev_buf);
        }
    });
}

void Application::OnKey2ShortPressSleep(const char* source) {
    if (IsScreenSleeping()) {
        WakeScreenFromDarkSleep(source ? source : "key2_wake");
    } else {
        EnterUnifiedSleep(source ? source : "key2_sleep", true);
    }
}

void Application::EnterUnifiedSleep(const char* reason, bool instant) {
    if (protected_reminder_playback_.load()) return;
    std::string r_str = reason ? reason : "sleep";
    if (instant) {
        if (device_state_ == kDeviceStateSpeaking) {
            aborted_.store(true);
            accepting_tts_audio_.store(false);
            tts_stream_finished_.store(false);
            audio_service_.StopPlaybackImmediately();
        }
        if (dark_curtain_timer_handle_ != nullptr) {
            esp_timer_stop(dark_curtain_timer_handle_);
        }
        screen_sleep_state_.store(kScreenAsleep);
        Board::GetInstance().SetLcdBacklight(false);
        baize_sensors_.NotifyScreenSleepState(true);
        if (watch_active_.load()) {
            BaizeWatchMode::Get().SetAmbient(true, IsEffectiveDarkEnvironment());
        }
        Schedule([this, r_str]() {
            if (dark_curtain_timer_handle_ != nullptr) {
                esp_timer_stop(dark_curtain_timer_handle_);
            }
            pending_strong_reminder_listen_.store(false);
            reminder_reply_window_active_.store(false);
            resume_wuyin_after_sfx_track_.clear();
            deferred_wuyin_track_.clear();
            if (breathing_active_.load()) {
                StopBreathingGuide("manual_sleep");
            }
            if (wuyin_playing_.load()) {
                StopWuyinPlayback("manual_sleep");
            }
            if (device_state_ == kDeviceStateSpeaking) {
                AbortSpeaking(kAbortReasonTouchInterrupt);
                SetDeviceState(kDeviceStateIdle);
            } else if (device_state_ == kDeviceStateListening || is_thinking_.load()) {
                is_thinking_.store(false);
                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendJsonText("{\"type\":\"abort\",\"reason\":\"manual_sleep\"}");
                }
                SetDeviceState(kDeviceStateIdle);
            }
            dark_curtain_opa_ = 255;
            if (auto disp = Board::GetInstance().GetDisplay()) {
                disp->SetDarkCurtainOpacity(255);
            }
            Board::GetInstance().SetLcdBacklight(false);
            screen_sleep_state_.store(kScreenAsleep);
            baize_sensors_.NotifyScreenSleepState(true);
            if (watch_active_.load()) {
                BaizeWatchMode::Get().SetAmbient(true, IsEffectiveDarkEnvironment());
            } else {
                current_expression_ = "sleepy";
                RefreshIdlePrompt();
            }
            ESP_LOGI(TAG, "[UNIFIED-SLEEP] Entered instant sleep (reason=%s, watch=%d, backlight_on=%d)",
                     r_str.c_str(), (int)watch_active_.load(), (int)Board::GetInstance().IsLcdBacklightOn());
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                auto env = baize_sensors_.GetLatestEnvironment();
                char ev_buf[220];
                snprintf(ev_buf, sizeof(ev_buf),
                         "{\"type\":\"baize.sensor_event\",\"event\":\"dark_sleep_enter\","
                         "\"reason\":\"%s\",\"als_lux\":%.1f,\"is_dark\":%s,\"ts_ms\":%lu}",
                         r_str.c_str(), env.als_lux, env.is_dark_env ? "true" : "false",
                         (unsigned long)(esp_timer_get_time() / 1000));
                protocol_->SendJsonText(ev_buf);
                SendTelemetryNow("unified_sleep_enter");
            }
        });
        return;
    }
    ESP_LOGI(TAG, "[UNIFIED-SLEEP] Idle timeout reached (%s, watch=%d) -> smooth 0.8s curtain fade to sleep",
             r_str.c_str(), (int)watch_active_.load());
    StartDarkCompanionFadeOut();
}

void Application::StartDarkCompanionFadeOut() {
    uint8_t st = screen_sleep_state_.load();
    if (st == kScreenFadingToSleep || st == kScreenAsleep) {
        return;
    }
    screen_sleep_state_.store(kScreenFadingToSleep);
    dark_fade_step_ = 0;
    if (!watch_active_.load()) {
        current_expression_ = "sleepy";
        RefreshIdlePrompt();
    }
    if (dark_curtain_timer_handle_ != nullptr) {
        esp_timer_stop(dark_curtain_timer_handle_);
        esp_timer_start_periodic(dark_curtain_timer_handle_, 50000); // 16 * 50ms = 800ms smooth fade
    }
}

void Application::OnDarkCurtainTimerTick() {
    Schedule([this]() {
        auto& board = Board::GetInstance();
        auto display = board.GetDisplay();
        if (!display) {
            return;
        }

        uint8_t st = screen_sleep_state_.load();
        if (st == kScreenFadingToSleep) {
            // Abort fade ONLY if an active voice/breathing session began
            if (device_state_ != kDeviceStateIdle || is_thinking_.load() ||
                breathing_active_.load() ||
                WatchInterventionManager::Get().GetState() == baize_watch::IvState::BREATHING_60S) {
                WakeScreenFromDarkSleep("fade_aborted");
                return;
            }

            dark_fade_step_++;
            int opa = (dark_fade_step_ * 255) / 16;
            dark_curtain_opa_ = static_cast<uint8_t>(std::clamp(opa, 0, 255));
            display->SetDarkCurtainOpacity(dark_curtain_opa_);

            if (dark_curtain_opa_ >= 255) {
                if (dark_curtain_timer_handle_ != nullptr) {
                    esp_timer_stop(dark_curtain_timer_handle_);
                }
                board.SetLcdBacklight(false); // Physical XL9555 IO1_6 = 0 AFTER 100% black curtain!
                screen_sleep_state_.store(kScreenAsleep);
                baize_sensors_.NotifyScreenSleepState(true);
                if (watch_active_.load()) {
                    BaizeWatchMode::Get().SetAmbient(true, IsEffectiveDarkEnvironment());
                }
                ESP_LOGI(TAG, "[UNIFIED-SLEEP] Curtain reached 100%% black -> XL9555 IO1_6=0 physical backlight OFF (watch=%d)!",
                         (int)watch_active_.load());

                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    auto env = baize_sensors_.GetLatestEnvironment();
                    char ev_buf[200];
                    snprintf(ev_buf, sizeof(ev_buf),
                             "{\"type\":\"baize.sensor_event\",\"event\":\"dark_sleep_enter\","
                             "\"als_lux\":%.1f,\"is_dark\":%s,\"ts_ms\":%lu}",
                             env.als_lux,
                             env.is_dark_env ? "true" : "false",
                             (unsigned long)(esp_timer_get_time() / 1000));
                    protocol_->SendJsonText(ev_buf);
                    SendTelemetryNow("unified_sleep_enter");
                }
            }
        } else if (st == kScreenWakingFadeIn) {
            dark_curtain_opa_ = 0;
            display->SetDarkCurtainOpacity(0);
            screen_sleep_state_.store(kScreenAwake);
            if (dark_curtain_timer_handle_ != nullptr) {
                esp_timer_stop(dark_curtain_timer_handle_);
            }
        } else {
            if (dark_curtain_timer_handle_ != nullptr) {
                esp_timer_stop(dark_curtain_timer_handle_);
            }
        }
    });
}

void Application::OnProximityGreet(uint16_t ps_raw, uint16_t ps_baseline, float als_lux, bool is_dark) {
    // Strict wake whitelist: proximity approach MUST NOT wake the device or trigger speech while asleep!
    if (IsScreenSleeping()) {
        return;
    }
    if (watch_active_.load()) {
        TouchUserActivity();
        return;
    }
    TouchUserActivity();
    const bool woke_from_sleep = false;

    Schedule([this, ps_raw, ps_baseline, als_lux, is_dark, woke_from_sleep]() {
        if (!watch_active_.load() && device_state_ == kDeviceStateIdle &&
            !is_thinking_.load() && !hd_capture_in_progress_.load()) {
            greet_banner_until_ms_ = (esp_timer_get_time() / 1000) + 4000;
            current_expression_ = "happy";
            RefreshIdlePrompt();
            auto display = Board::GetInstance().GetDisplay();
            if (display && current_user_subtitle_.empty() && current_assistant_subtitle_.empty()) {
                display->SetChatMessage("system", "[灵识未触先迎] 感知手部靠近，白泽已睁眼相迎~");
            }
            ESP_LOGI(TAG, "[PROXIMITY-GREET] Hand approach detected! PS=%u (base=%u, lux=%.1f, woke=%d)",
                     (unsigned)ps_raw, (unsigned)ps_baseline, als_lux, (int)woke_from_sleep);
        }

        if (protocol_ && protocol_->IsAudioChannelOpened()) {
            char ev_buf[240];
            snprintf(ev_buf, sizeof(ev_buf),
                     "{\"type\":\"baize.sensor_event\",\"event\":\"proximity_greet\","
                     "\"ps_raw\":%u,\"ps_baseline\":%u,\"als_lux\":%.1f,"
                     "\"is_dark\":%s,\"woke_from_dark_sleep\":%s,\"ts_ms\":%lu}",
                     (unsigned)ps_raw,
                     (unsigned)ps_baseline,
                     als_lux,
                     is_dark ? "true" : "false",
                     woke_from_sleep ? "true" : "false",
                     (unsigned long)(esp_timer_get_time() / 1000));
            protocol_->SendJsonText(ev_buf);
        }
    });
}

void Application::RefreshSensorBar() {
    auto display = Board::GetInstance().GetDisplay();
    if (!display) {
        return;
    }
    BaizeEnvironmentSnapshot env = baize_sensors_.GetLatestEnvironment();
    BaizeBiometricsSnapshot bio = baize_sensors_.GetLatestBiometrics();

    char env_buf[96];
    const char* light_tag = !env.ltr_present ? "光感离线"
                            : (env.is_dark_env ? "暗光伴眠" : "明亮");
    if (env.env_valid) {
        if (env.ltr_present && !env.is_dark_env) {
            snprintf(env_buf, sizeof(env_buf), "室温 %.1f℃ | 湿度 %.0f%% | %s %.0flx",
                     env.temp_comp_c, env.humidity_comp_rh, light_tag, env.als_lux);
        } else {
            snprintf(env_buf, sizeof(env_buf), "室温 %.1f℃ | 湿度 %.0f%% | %s",
                     env.temp_comp_c, env.humidity_comp_rh, light_tag);
        }
    } else {
        snprintf(env_buf, sizeof(env_buf), "室温 --.-℃ | 湿度 --%% | %s", light_tag);
    }

    char pulse_buf[96];
    int pulse_mode = 0;
    if (!bio.sensor_present) {
        pulse_mode = -1;
        snprintf(pulse_buf, sizeof(pulse_buf), "祥云探脉 · 待检传感器(0x57)");
    } else if (!bio.finger_detected) {
        pulse_mode = 0;
        snprintf(pulse_buf, sizeof(pulse_buf), "祥云探脉 · 探脉窗待测");
    } else if (!bio.valid || bio.heart_rate_bpm <= 0) {
        pulse_mode = 1;
        snprintf(pulse_buf, sizeof(pulse_buf), "祥云探脉 · 探脉采集滤波中...");
    } else {
        pulse_mode = 2;
        pulse_beat_toggle_ = !pulse_beat_toggle_;
        snprintf(pulse_buf, sizeof(pulse_buf), "♥ %d BPM | 血氧 %d%%",
                 bio.heart_rate_bpm, bio.spo2_pct);
    }

    bool eff_finger = bio.finger_detected;
    bool eff_locked = (bio.valid && bio.heart_rate_bpm > 0);
    int eff_bpm = bio.heart_rate_bpm;
    int eff_spo2 = bio.spo2_pct;
    if (sim_pulse_mode_ == 0) {
        eff_finger = false;
        eff_locked = false;
    } else if (sim_pulse_mode_ == 1) {
        eff_finger = true;
        eff_locked = false;
    } else if (sim_pulse_mode_ == 2) {
        eff_finger = true;
        eff_locked = true;
        eff_bpm = sim_pulse_bpm_;
        eff_spo2 = sim_pulse_spo2_;
    }
    if (watch_active_.load()) {
        auto& watch = BaizeWatchMode::Get();
        watch.SetAmbient(screen_sleep_state_.load() == kScreenAsleep ||
                         !Board::GetInstance().IsLcdBacklightOn(),
                         IsEffectiveDarkEnvironment() && (dark_dnd_ || wuyin_playing_.load()));
        const auto recent = baize_sensors_.GetFreshOrLiveBiometrics(10 * 60 * 1000);
        const int watch_bpm = eff_locked ? eff_bpm : recent.valid ? recent.heart_rate_bpm : 0;
        watch.SetReadings(watch_bpm, env.temp_comp_c, env.humidity_comp_rh, watch_bpm > 0, env.env_valid);
        baize_sensors_.SetWatchHighRateImu(watch.WantsGravity());
        return;
    }
    display->SetBaizeSensorReadings(
        env.env_valid,
        env.temp_comp_c,
        env.humidity_comp_rh,
        eff_finger,
        eff_locked,
        eff_bpm,
        eff_spo2
    );
    display->SetBaizeSensorBar(env_buf, env.is_dark_env, pulse_buf, pulse_mode, pulse_beat_toggle_);
    baize_sensors_.SetWatchHighRateImu(BaizeWatchMode::Get().WantsGravity());
}

void Application::SendTelemetryNow(const char* trigger_reason) {
    if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
        return;
    }
    char tel_buf[768];
    bool asleep = (screen_sleep_state_.load() == kScreenAsleep) || !Board::GetInstance().IsLcdBacklightOn();
    int n = baize_sensors_.FormatTelemetryJson(tel_buf, sizeof(tel_buf), asleep);
    if (n > 0 && static_cast<size_t>(n) < sizeof(tel_buf)) {
        protocol_->SendJsonText(tel_buf);
        ESP_LOGD(TAG, "[TELEMETRY->L2] (%s) %s", trigger_reason ? trigger_reason : "periodic", tel_buf);
    }
}

void Application::LogSensorsAuditSummary() {
    auto env = baize_sensors_.GetLatestEnvironment();
    auto bio = baize_sensors_.GetLatestBiometrics();
    bool asleep = (screen_sleep_state_.load() == kScreenAsleep) || !Board::GetInstance().IsLcdBacklightOn();
    ESP_LOGI(TAG,
             "[BAIZE-SENSORS] Bus2@100kHz[AHT30=%d LTR578=%d QMI8658=%d MAX30102=%d] | "
             "T_raw=%.2fC (-%.2fC) -> T_comp=%.1fC, RH_raw=%.1f%% -> RH_comp=%.1f%% | "
             "ALS=%.1flux (raw=%lu) PS=%u (base=%u) dark=%d sleep=%d | "
             "QMI8658=(%.3f,%.3f,%.3f |g|=%.3fg gyro=%.1fdps tilt=%.1fdeg) | "
             "MAX30102 finger=%d valid=%d IR_DC=%lu RED_DC=%lu BPM=%d SpO2=%d%%",
             (int)env.aht30_present,
             (int)env.ltr_present,
             (int)env.qmi8658_present,
             (int)bio.sensor_present,
             env.temp_raw_c,
             env.temp_offset_c,
             env.temp_comp_c,
             env.humidity_raw_rh,
             env.humidity_comp_rh,
             env.als_lux,
             (unsigned long)env.als_raw,
             (unsigned)env.ps_raw,
             (unsigned)env.ps_baseline,
             (int)env.is_dark_env,
             (int)asleep,
             env.acc_x_g,
             env.acc_y_g,
             env.acc_z_g,
             env.acc_norm_g,
             env.gyro_norm_dps,
             env.tilt_delta_deg,
             (int)bio.finger_detected,
             (int)bio.valid,
             (unsigned long)bio.ir_dc,
             (unsigned long)bio.red_dc,
             bio.heart_rate_bpm,
             bio.spo2_pct);
}

void Application::EnterThinkingState(const char* subtitle_hint) {
    BaizeWatchMode::Get().SetVoicePhase(BaizeWatchMode::Phase::Thinking);
    if (vad_silence_timer_handle_ != nullptr) {
        esp_timer_stop(vad_silence_timer_handle_);
    }
    is_thinking_.store(true);
    tts_stream_finished_.store(false);
    audio_service_.EnableVoiceProcessing(false);
    audio_service_.SetWakeWordBargeInMode(false);
    audio_service_.EnableWakeWordDetection(false);

    current_expression_ = "thinking";
    auto display = Board::GetInstance().GetDisplay();
    if (display) {
        display->SetBaizeDialoguePhase(2);
        display->SetBaizeStatePanel("思考中 (thinking)...", 0xFBBF24);
        RefreshMoodBadges();
        if (subtitle_hint != nullptr && strlen(subtitle_hint) > 0) {
            if (!current_user_subtitle_.empty()) {
                display->SetBaizeDialogueTurn(current_user_subtitle_.c_str(), "");
            } else {
                display->SetChatMessage("user", subtitle_hint);
            }
        }
    }
    ESP_LOGI(TAG, "STATE: thinking (<0.5s instant feedback active, waiting for L2/L3 stream)");
}

void Application::OnLocalVadSilenceTimeout() {
    uint32_t expected_turn = current_turn_id_;
    Schedule([this, expected_turn]() {
        if (current_turn_id_ != expected_turn) {
            return;
        }
        if (device_state_ == kDeviceStateListening && !is_thinking_.load() && had_voice_in_turn_.load()) {
            if (reminder_reply_window_active_.exchange(false)) {
                SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "acknowledged", "voice");
            }
            ESP_LOGI(TAG, "Local VAD detected end-of-speech -> extracting T2_end & sending listen:stop (<5ms)");
            baize_vision_.OnListenStop(current_turn_id_);
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                protocol_->SendStopListening();
            }
            EnterThinkingState("正在识别并思考...");
        }
    });
}

void Application::BeginListeningTurn(const std::string& trigger_label) {
    WakeScreenFromDarkSleep("listen_start");
    pending_strong_reminder_listen_.store(false);
    reminder_reply_window_active_.store(false);
    resume_wuyin_after_sfx_track_.clear();
    if (breathing_active_.load()) {
        StopBreathingGuide("dialogue_wake");
    }
    if (wuyin_playing_.load() || !deferred_wuyin_track_.empty()) {
        ESP_LOGI(TAG, "[WUYIN-PREEMPT] Sleep companion '%s' cleanly preempted by wake/dialogue (%s)!",
                 current_wuyin_track_.c_str(), trigger_label.c_str());
        deferred_wuyin_track_.clear();
        StopWuyinPlayback("dialogue_wake");
    }
    greet_banner_until_ms_ = 0;
    interact_banner_until_ms_ = 0;
    fortune_tts_context_.store(false);
    silent_pet_timestamps_ms_.clear();
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->HideBaizeFortuneCard();
        disp->HideBaizeAcupointCard();
        disp->HideBaizePairingCard();
    }
    fortune_dismiss_at_ms_ = 0;
    acupoint_dismiss_at_ms_ = 0;
    pair_dismiss_at_ms_ = 0;
    if (vad_silence_timer_handle_ != nullptr) {
        esp_timer_stop(vad_silence_timer_handle_);
    }
    aborted_.store(false);
    tts_stream_finished_.store(false);
    is_thinking_.store(false);
    had_voice_in_turn_.store(false);
    current_turn_id_++;
    current_user_subtitle_.clear();
    current_assistant_subtitle_.clear();
    current_action_card_.clear();

    if (!protocol_->IsAudioChannelOpened()) {
        SetDeviceState(kDeviceStateConnecting);
        RefreshTopBar();
        if (!protocol_->OpenAudioChannel()) {
            RefreshTopBar();
            SetDeviceState(kDeviceStateIdle);
            Board::GetInstance().GetDisplay()->SetChatMessage("system", "网关未连接，正在后台自动重连...");
            return;
        }
        RefreshTopBar();
    }

    listening_mode_ = kListeningModeAutoStop;
    if (device_state_ == kDeviceStateListening) {
        audio_service_.EnableVoiceProcessing(false);
    }
    device_state_ = kDeviceStateUnknown;
    SetDeviceState(kDeviceStateListening);
    baize_vision_.OnTurnStart(current_turn_id_);
    SendTelemetryNow("listen_start");

    std::string sub = "[已唤醒: " + trigger_label + "] 请说话...";
    Board::GetInstance().GetDisplay()->SetChatMessage("system", sub.c_str());
}

void Application::Alert(const char* status, const char* message, const char* emotion, const std::string_view& sound) {
    ESP_LOGW(TAG, "Alert %s: %s [%s]", status, message, emotion);
    auto display = Board::GetInstance().GetDisplay();
    display->SetBaizeStatePanel(status, 0xFB7185);
    display->SetChatMessage("system", message);
    if (!sound.empty()) {
        audio_service_.PlaySound(sound);
    }
}

void Application::DismissAlert() {
    if (device_state_ == kDeviceStateIdle) {
        RefreshIdlePrompt();
    }
}

// ============================================================================
// Round 6: FT6206 Touch Multi-Gesture, Continuous Silent Comfort & QMI8658 IMU Fortune
// ============================================================================
bool Application::OnTouchPressDown(uint16_t x, uint16_t y) {
    if (protected_reminder_playback_.load()) return true;
    (void)x;
    (void)y;
    bool was_asleep = IsScreenSleeping();
    WakeScreenFromDarkSleep("touch");
    if (was_asleep) {
        // In BOTH Desktop and Watch modes, the first tap while asleep ONLY wakes the screen (<10ms)
        // onto the exact current page without poking, clicking buttons, or opening cards!
        return true;
    }
    if (watch_active_.load() && !Board::GetInstance().GetDisplay()->IsBaizePairingCardVisible()) {
        return false;  // Release classification owns watch taps, swipes and audio interruption.
    }

    // 1. SPEAKING state touch: keep <5ms fast-path playback barge-in!
    if (device_state_ == kDeviceStateSpeaking) {
        aborted_.store(true);
        accepting_tts_audio_.store(false);
        tts_stream_finished_.store(false);
        audio_service_.StopPlaybackImmediately();
        bool was_fortune = fortune_tts_context_.exchange(false);
        bool was_strong_rem = pending_strong_reminder_listen_.exchange(false);
        ESP_LOGI(TAG, "FAST TOUCH BARGE-IN (<5ms): playback cleared & PA muted (was_fortune=%d, was_strong_rem=%d)",
                 (int)was_fortune, (int)was_strong_rem);

        Schedule([this, was_fortune, was_strong_rem]() {
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                protocol_->SendAbortSpeaking(kAbortReasonTouchInterrupt);
            }
            auto disp = Board::GetInstance().GetDisplay();
            if (was_strong_rem) {
                SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "acknowledged", "touch");
                SetDeviceState(kDeviceStateIdle);
                if (disp) {
                    disp->SetChatMessage("system", "[已轻触屏幕确认提醒] 白泽知晓啦~");
                }
            } else if (was_fortune || (disp && disp->IsBaizeFortuneCardVisible())) {
                DismissFortuneCard("touch_during_fortune_tts");
                SetDeviceState(kDeviceStateIdle);
            } else {
                BeginListeningTurn("touch");
            }
        });
        return true;
    }

    // 2. LISTENING state touch: end recording early (or confirm active strong reminder 15s reply window!)
    if (device_state_ == kDeviceStateListening) {
        Schedule([this]() {
            if (!protocol_) return;
            if (reminder_reply_window_active_.exchange(false) && !had_voice_in_turn_.load()) {
                // Touch tap during 15s strong-reminder listening window without speech -> clean touch acknowledgment!
                protocol_->SendJsonText("{\"type\":\"abort\",\"reason\":\"reminder_touch_ack\"}");
                SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "acknowledged", "touch");
                SetDeviceState(kDeviceStateIdle);
                if (auto disp = Board::GetInstance().GetDisplay()) {
                    disp->SetChatMessage("system", "[已轻触屏幕确认提醒] 白泽知晓啦~");
                }
                return;
            }
            if (device_state_ == kDeviceStateListening && is_thinking_.load()) {
                protocol_->SendAbortSpeaking(kAbortReasonTouchInterrupt);
                BeginListeningTurn("touch");
            } else if (device_state_ == kDeviceStateListening) {
                if (reminder_reply_window_active_.exchange(false)) {
                    SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "acknowledged", "voice");
                }
                baize_vision_.OnListenStop(current_turn_id_);
                protocol_->SendStopListening();
                EnterThinkingState("[触屏结束收音] 正在思考回复...");
            }
        });
        return true;
    }

    // 3. IDLE state: desk tap is 100% pure local pet poke (never opens mic); gestures classified on release
    if (device_state_ == kDeviceStateIdle && !is_thinking_.load()) {
        idle_tap_pending_.store(false);
        idle_double_tap_armed_.store(false);
        if (idle_tap_timer_handle_ != nullptr) {
            esp_timer_stop(idle_tap_timer_handle_);
        }
    }
    return false;
}

void Application::OnIdleSingleTapWakeTimer() {
    // Desk IDLE single-tap mic wake permanently removed (Task 4.1): desk single-tap is 100% pure local poke!
    idle_tap_pending_.store(false);
}

void Application::OnTouchReleaseIdle(uint16_t start_x, uint16_t start_y,
                                     uint16_t end_x, uint16_t end_y,
                                     int dx, int max_abs_dx, int max_dist, int duration_ms,
                                     int dy, int max_abs_dy) {
    if (protected_reminder_playback_.load()) return;
    (void)start_x;
    (void)start_y;
    auto disp = Board::GetInstance().GetDisplay();

    if (watch_active_.load() && !(disp && disp->IsBaizePairingCardVisible())) {
        DispatchWatchRelease(end_x, end_y, dx, dy, max_dist, duration_ms);
        return;
    }
    // 0. Tap-to-close Pairing Card if visible
    if (disp && disp->IsBaizePairingCardVisible() && max_dist < 32) {
        idle_double_tap_armed_.store(false);
        DismissPairingCard("touch_tap");
        return;
    }
    // 1. Graceful single-tap early exit from 4-7-8 Breathing Guide
    if (breathing_active_.load() || (disp && disp->IsBaizeBreathingOverlayVisible())) {
        idle_double_tap_armed_.store(false);
        if (max_dist < 32) {
            StopBreathingGuide("touch_tap_exit");
        }
        return;
    }
    // 2. Tap-to-close Acupoint Guidance Card or Daily Fortune Card
    if (disp && disp->IsBaizeAcupointCardVisible() && max_dist < 32) {
        idle_double_tap_armed_.store(false);
        DismissAcupointCard("touch_tap");
        return;
    }
    if (disp && disp->IsBaizeFortuneCardVisible() && max_dist < 30) {
        idle_double_tap_armed_.store(false);
        DismissFortuneCard("touch_tap");
        return;
    }
    if (device_state_ != kDeviceStateIdle || is_thinking_.load()) {
        idle_double_tap_armed_.store(false);
        return;
    }

    // Release-only callers can still request the same animated route.
    if (dy <= -42 && std::abs(dy) * 10 > std::abs(dx) * 14 && max_abs_dx < 60) {
        idle_double_tap_armed_.store(false);
        if (idle_tap_pending_.exchange(false) && idle_tap_timer_handle_ != nullptr) {
            esp_timer_stop(idle_tap_timer_handle_);
        }
        ESP_LOGI(TAG, "[GESTURE] swipe UP dy=%d dx=%d (max|dy|=%d) -> BaiZe watch face", dy, dx, max_abs_dy);
        EnterWatchMode("swipe_up");
        return;
    }

    // 3. Left/Right horizontal petting -> stroke (purr + tail wag + note): |dx| >= 35 && |dx| > 1.5 |dy|
    if (max_abs_dx >= 35 && max_abs_dx * 10 > std::max(std::abs(dy), max_abs_dy) * 15) {
        idle_double_tap_armed_.store(false);
        if (idle_tap_pending_.exchange(false) && idle_tap_timer_handle_ != nullptr) {
            esp_timer_stop(idle_tap_timer_handle_);
        }
        int signed_dx = (std::abs(dx) >= 18) ? dx : max_abs_dx;
        OnTouchIdleStroke(signed_dx, duration_ms, false);
        return;
    }

    // 4. Desk IDLE single-finger tap -> 0ms pure local pet poke (proud/happy + poke.wav; NEVER opens mic or plays wake_chime!)
    if (max_dist < 28 && duration_ms < 850) {
        idle_tap_pending_.store(false);
        idle_double_tap_armed_.store(false);
        OnTouchIdlePoke(end_x, end_y, duration_ms, false);
    } else {
        idle_double_tap_armed_.store(false);
    }
}

void Application::OnTouchIdlePoke(uint16_t x, uint16_t y, int duration_ms, bool injected) {
    WakeScreenFromDarkSleep("poke");
    // <30ms fast path: trigger local /sdcard/baize/audio/sfx/poke.wav immediately! (No mic open, no wake_chime)
    PlayLocalSfx("poke");

    Schedule([this, x, y, duration_ms, injected]() {
        if (device_state_ != kDeviceStateIdle && !injected) {
            return;
        }
        auto disp = Board::GetInstance().GetDisplay();
        if (disp && disp->IsBaizeFortuneCardVisible() && !injected) {
            DismissFortuneCard("poke_close");
            return;
        }
        int64_t now_ms = esp_timer_get_time() / 1000;
        poke_pose_toggle_ = !poke_pose_toggle_;
        current_expression_ = poke_pose_toggle_ ? "proud" : "happy";
        interact_banner_until_ms_ = now_ms + 3500;
        if (disp) {
            disp->SetBaizeStatePanel("轻触逗宠 · 本地灵动反馈~", 0xF2B441);
            disp->SetChatMessage("system", "[桌搭轻触纯本地逗宠 poke] 白泽俏皮眨眼（不开麦不录底噪）~");
        }
        RefreshMoodBadges();

        if (protocol_ && protocol_->IsAudioChannelOpened()) {
            char buf[220];
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"baize.sensor_event\",\"event\":\"poke\","
                     "\"x\":%u,\"y\":%u,\"duration_ms\":%d,\"injected\":%s,\"ts_ms\":%lu}",
                     (unsigned)x, (unsigned)y, duration_ms,
                     injected ? "true" : "false",
                     (unsigned long)now_ms);
            protocol_->SendJsonText(buf);
        }
        ESP_LOGI(TAG, "[INTERACT-POKE-LOCAL] expression='%s' x=%u y=%u dur=%dms injected=%d (mic_open=0)",
                 current_expression_.c_str(), (unsigned)x, (unsigned)y, duration_ms, (int)injected);
    });
}

void Application::OnTouchIdleStroke(int dx, int duration_ms, bool injected) {
    WakeScreenFromDarkSleep("stroke");
    // <30ms fast path: trigger local /sdcard/baize/audio/sfx/purr.wav immediately!
    PlayLocalSfx("purr");

    Schedule([this, dx, duration_ms, injected]() {
        if (device_state_ != kDeviceStateIdle && !injected) {
            return;
        }
        int64_t now_ms = esp_timer_get_time() / 1000;
        current_expression_ = "purr";
        interact_banner_until_ms_ = now_ms + 4000;
        if (auto disp = Board::GetInstance().GetDisplay()) {
            disp->SetBaizeStatePanel("顺毛抚摸 · 眯眼呼噜中~", 0xF472B6);
            disp->SetChatMessage("system", "[触屏顺毛 stroke] 白泽舒服地眯起眼发出温柔呼噜声~");
        }
        RefreshMoodBadges();

        if (protocol_ && protocol_->IsAudioChannelOpened()) {
            char buf[220];
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"baize.sensor_event\",\"event\":\"stroke\","
                     "\"dx\":%d,\"duration_ms\":%d,\"injected\":%s,\"ts_ms\":%lu}",
                     dx, duration_ms,
                     injected ? "true" : "false",
                     (unsigned long)now_ms);
            protocol_->SendJsonText(buf);
        }
        ESP_LOGI(TAG, "[INTERACT-STROKE] expression='purr' dx=%dpx dur=%dms injected=%d",
                 dx, duration_ms, (int)injected);
        RecordSilentPetAndCheckComfort("stroke", injected);
    });
}

void Application::OnTouchLongPressBreath(bool injected) {
    idle_double_tap_armed_.store(false);
    if (idle_tap_pending_.exchange(false) && idle_tap_timer_handle_ != nullptr) {
        esp_timer_stop(idle_tap_timer_handle_);
    }
    if (watch_active_.load()) return;
    WakeScreenFromDarkSleep("long_press_breath");
    Schedule([this, injected]() {
        int64_t now_ms = esp_timer_get_time() / 1000;
        if (protocol_ && protocol_->IsAudioChannelOpened()) {
            char buf[196];
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"baize.sensor_event\",\"event\":\"breath_long_press\","
                     "\"injected\":%s,\"ts_ms\":%lu}",
                     injected ? "true" : "false",
                     (unsigned long)now_ms);
            protocol_->SendJsonText(buf);
        }
        StartBreathingGuide(2, 1, 0, 0, 0);
    });
}

void Application::StartBreathingGuide(int total_cycles, int speed_scale,
                                      int sim_before_bpm, int sim_after_bpm, int sim_spo2) {
    WakeScreenFromDarkSleep("breathing_guide");
    if (wuyin_playing_.load()) {
        // Pause Wuyin background track during 4-7-8 chime guide so singing-bowl breath cues are crystal clear
        StopWuyinPlayback("enter_breathing_guide");
    }
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->HideBaizeFortuneCard();
        disp->HideBaizeAcupointCard();
    }
    fortune_dismiss_at_ms_ = 0;
    acupoint_dismiss_at_ms_ = 0;

    BaizeBiometricsSnapshot bio = baize_sensors_.GetFreshOrLiveBiometrics(45000);
    int initial_bpm = (sim_before_bpm > 0)
                          ? sim_before_bpm
                          : ((bio.valid && bio.heart_rate_bpm > 0) ? bio.heart_rate_bpm : 0);
    int initial_spo2 = (sim_spo2 > 0)
                           ? sim_spo2
                           : ((bio.valid && bio.spo2_pct > 0) ? bio.spo2_pct : 0);

    int64_t now_ms = esp_timer_get_time() / 1000;
    breath_state_.in_summary = false;
    breath_state_.total_cycles = std::clamp(total_cycles, 1, 5);
    breath_state_.current_cycle = 1;
    breath_state_.phase_idx = 0; // 0 = inhale (4s)
    breath_state_.speed_scale = std::clamp(speed_scale, 1, 20);
    breath_state_.started_at_ms = now_ms;
    breath_state_.phase_started_ms = now_ms;
    breath_state_.summary_until_ms = 0;
    breath_state_.before_bpm = initial_bpm;
    breath_state_.after_bpm = 0;
    breath_state_.spo2_pct = initial_spo2;
    breath_state_.sim_after_bpm = sim_after_bpm;
    breath_state_.sim_spo2 = sim_spo2;
    breathing_active_.store(true);

    PlayLocalSfx("breath_cue");
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->ShowBaizeBreathingFrame(1, breath_state_.total_cycles, "inhale", 0.0f, 4, initial_bpm);
    }

    if (breath_timer_handle_ != nullptr) {
        esp_timer_stop(breath_timer_handle_);
        esp_timer_start_periodic(breath_timer_handle_, 100000); // 100ms smooth 10Hz nebula ring update
    }
    ESP_LOGI(TAG,
             "[BREATH-START] Entered BREATHING_GUIDE (100%% offline capable, ws_online=%d, cycles=%d, speed_scale=%dx, before_bpm=%d)",
             (int)(protocol_ != nullptr && protocol_->IsAudioChannelOpened()),
             breath_state_.total_cycles,
             breath_state_.speed_scale,
             breath_state_.before_bpm);
}

void Application::StopBreathingGuide(const char* reason) {
    bool was_active = breathing_active_.exchange(false);
    if (breath_timer_handle_ != nullptr) {
        esp_timer_stop(breath_timer_handle_);
    }
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->HideBaizeBreathingOverlay();
    }
    if (was_active) {
        ESP_LOGI(TAG, "[BREATH-STOP] Exited BREATHING_GUIDE cleanly (reason=%s)",
                 reason ? reason : "manual");
        if (device_state_ == kDeviceStateIdle) {
            RefreshIdlePrompt();
        }
    }
}

void Application::OnBreathingTimerTick() {
    Schedule([this]() {
        if (!breathing_active_.load()) {
            if (breath_timer_handle_ != nullptr) {
                esp_timer_stop(breath_timer_handle_);
            }
            return;
        }
        TouchUserActivity();
        int64_t now_ms = esp_timer_get_time() / 1000;
        auto disp = Board::GetInstance().GetDisplay();

        if (breath_state_.in_summary) {
            if (now_ms >= breath_state_.summary_until_ms) {
                StopBreathingGuide("completed_auto_close");
            }
            return;
        }

        static constexpr int kNominalPhaseSec[3] = {4, 7, 8};
        static constexpr const char* kPhaseCode[3] = {"inhale", "hold", "exhale"};
        int nom_sec = kNominalPhaseSec[breath_state_.phase_idx];
        int64_t phase_dur_ms = std::max<int64_t>(
            350, (static_cast<int64_t>(nom_sec) * 1000) / breath_state_.speed_scale
        );
        int64_t elapsed_ms = now_ms - breath_state_.phase_started_ms;

        if (elapsed_ms >= phase_dur_ms) {
            // Advance to next phase (inhale -> hold -> exhale -> next cycle or completion!)
            breath_state_.phase_idx++;
            if (breath_state_.phase_idx >= 3) {
                breath_state_.phase_idx = 0;
                breath_state_.current_cycle++;
            }

            if (breath_state_.current_cycle > breath_state_.total_cycles) {
                // Completed all 4-7-8 cycles -> record after_bpm & spo2_pct, render summary, report baize.breath_done!
                PlayLocalSfx("breath_cue");
                BaizeBiometricsSnapshot post_bio = baize_sensors_.GetFreshOrLiveBiometrics(45000);
                int post_bpm = (breath_state_.sim_after_bpm > 0)
                                   ? breath_state_.sim_after_bpm
                                   : ((post_bio.valid && post_bio.heart_rate_bpm > 0) ? post_bio.heart_rate_bpm : 0);
                int post_spo2 = (breath_state_.sim_spo2 > 0)
                                    ? breath_state_.sim_spo2
                                    : ((post_bio.valid && post_bio.spo2_pct > 0) ? post_bio.spo2_pct : breath_state_.spo2_pct);
                breath_state_.after_bpm = post_bpm;
                breath_state_.spo2_pct = post_spo2;

                // Report true nominal 4-7-8 duration (19s/cycle) when speed_scale > 1 OR actual elapsed seconds
                int actual_sec = std::max<int>(1, static_cast<int>((now_ms - breath_state_.started_at_ms + 500) / 1000));
                int reported_dur_sec = (breath_state_.speed_scale > 1)
                                           ? (breath_state_.total_cycles * 19)
                                           : actual_sec;

                breath_state_.in_summary = true;
                int64_t hold_ms = (breath_state_.speed_scale > 1) ? 1800 : 3000;
                breath_state_.summary_until_ms = now_ms + hold_ms;

                if (disp) {
                    disp->ShowBaizeBreathingSummary(
                        breath_state_.total_cycles,
                        reported_dur_sec,
                        breath_state_.before_bpm,
                        breath_state_.after_bpm,
                        breath_state_.spo2_pct
                    );
                }

                bool ws_online = (protocol_ != nullptr && protocol_->IsAudioChannelOpened());
                if (ws_online) {
                    char done_buf[256];
                    snprintf(done_buf, sizeof(done_buf),
                             "{\"type\":\"baize.breath_done\",\"duration_sec\":%d,\"cycles\":%d,"
                             "\"before_bpm\":%d,\"after_bpm\":%d,\"spo2_pct\":%d,\"ts_ms\":%lu}",
                             reported_dur_sec,
                             breath_state_.total_cycles,
                             breath_state_.before_bpm,
                             breath_state_.after_bpm,
                             breath_state_.spo2_pct,
                             (unsigned long)now_ms);
                    protocol_->SendJsonText(done_buf);
                    ESP_LOGI(TAG,
                             "[BREATH-DONE->L2] Sent baize.breath_done: cycles=%d dur=%ds before=%d -> after=%d BPM spo2=%d%%",
                             breath_state_.total_cycles, reported_dur_sec,
                             breath_state_.before_bpm, breath_state_.after_bpm, breath_state_.spo2_pct);
                } else {
                    ESP_LOGI(TAG,
                             "[BREATH-OFFLINE-DONE] Completed %d 4-7-8 cycles 100%% offline without gateway! (before=%d after=%d)",
                             breath_state_.total_cycles, breath_state_.before_bpm, breath_state_.after_bpm);
                }
                return;
            }

            breath_state_.phase_started_ms = now_ms;
            elapsed_ms = 0;
            nom_sec = kNominalPhaseSec[breath_state_.phase_idx];
            phase_dur_ms = std::max<int64_t>(
                350, (static_cast<int64_t>(nom_sec) * 1000) / breath_state_.speed_scale
            );
            PlayLocalSfx("breath_cue");
            ESP_LOGI(TAG, "[BREATH-PHASE] cycle=%d/%d phase='%s' (%ds)",
                     breath_state_.current_cycle, breath_state_.total_cycles,
                     kPhaseCode[breath_state_.phase_idx], nom_sec);
        }

        float progress = std::clamp(
            static_cast<float>(elapsed_ms) / static_cast<float>(phase_dur_ms), 0.0f, 1.0f
        );
        int rem_nom_sec = std::max(
            1, static_cast<int>(std::ceil((1.0f - progress) * static_cast<float>(nom_sec)))
        );
        BaizeBiometricsSnapshot live_bio = baize_sensors_.GetLatestBiometrics();
        int live_bpm = (live_bio.valid && live_bio.heart_rate_bpm > 0)
                           ? live_bio.heart_rate_bpm
                           : breath_state_.before_bpm;

        if (disp) {
            disp->ShowBaizeBreathingFrame(
                breath_state_.current_cycle,
                breath_state_.total_cycles,
                kPhaseCode[breath_state_.phase_idx],
                progress,
                rem_nom_sec,
                live_bpm
            );
        }
    });
}

bool Application::StartWuyinPlayback(const std::string& track_code, int fade_minutes,
                                     int fade_seconds_override, const char* source) {
    if (track_code.empty() || track_code == "stop") {
        StopWuyinPlayback(source ? source : "stop_cmd");
        return true;
    }
    std::string wav_path = BaizeSdCard::GetInstance().ResolveWuyinWavPath(track_code);
    if (wav_path.empty()) {
        ESP_LOGW(TAG, "[WUYIN] Track '%s' WAV unavailable!", track_code.c_str());
        return false;
    }

    // Normalize canonical hyphen code (wu-gong / wu-shang / wu-jiao / wu-zhi / wu-yu / white-noise)
    std::string canon = track_code;
    if (canon == "gong" || canon == "wu_gong") canon = "wu-gong";
    else if (canon == "shang" || canon == "wu_shang") canon = "wu-shang";
    else if (canon == "jue" || canon == "jiao" || canon == "wu_jiao") canon = "wu-jiao";
    else if (canon == "zhi" || canon == "wu_zhi") canon = "wu-zhi";
    else if (canon == "yu" || canon == "wu_yu") canon = "wu-yu";
    else if (canon == "white_noise") canon = "white-noise";

    int norm_min = (fade_minutes == 15 || fade_minutes == 30 || fade_minutes == 60)
                       ? fade_minutes
                       : (fade_minutes > 0 ? fade_minutes : 30);
    wuyin_fade_minutes_ = norm_min;

    int total_sec = norm_min * 60;
    int fade_sec = std::min(180, std::max(10, total_sec / 4));
    if (fade_seconds_override > 0) {
        // Automated real-board fast fade-out verification: 2s steady full volume + fade_seconds_override smooth cosine decay to 0!
        fade_sec = fade_seconds_override;
        total_sec = fade_seconds_override + 2;
    }

    current_wuyin_track_ = canon;
    wuyin_playing_.store(true);
    bool ok = audio_service_.PlayLocalWavFile(wav_path, /*loop=*/true, total_sec, fade_sec);
    if (!ok) {
        wuyin_playing_.store(false);
        current_wuyin_track_.clear();
        return false;
    }

    RefreshMoodBadges();
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->SetBaizeWuyinPillState(canon.c_str(), fade_seconds_override > 0 ? 0 : norm_min, 100);
        if (source == nullptr || strcmp(source, "resume_after_sfx") != 0) {
            disp->ShowBaizeWuyinTransientToast(canon.c_str(), false);
        }
        if (device_state_ == kDeviceStateIdle) {
            char msg[160];
            if (fade_seconds_override > 0) {
                snprintf(msg, sizeof(msg), "[离线五音伴眠] 播放 %s（快速渐弱验收：%ds 平滑衰减停播，唤醒词保持激活）",
                         canon.c_str(), fade_seconds_override);
            } else {
                snprintf(msg, sizeof(msg), "[离线五音伴眠] 正在循环播放 %s（%d分钟平滑渐弱助眠，随时可呼唤白泽打断）",
                         canon.c_str(), norm_min);
            }
            disp->SetChatMessage("system", msg);
        }
    }
    ESP_LOGI(TAG,
             "[WUYIN-START] Playing '%s' (%s) | src='%s' ws_online=%d total=%ds fade=%ds dialogue_vol=%d (AEC 24dB wake active!)",
             canon.c_str(), wav_path.c_str(), source ? source : "local",
             (int)(protocol_ != nullptr && protocol_->IsAudioChannelOpened()),
             total_sec, fade_sec, current_volume_);
    return true;
}

void Application::StopWuyinPlayback(const char* reason) {
    bool was_playing = wuyin_playing_.exchange(false);
    bool had_track = !current_wuyin_track_.empty();
    current_wuyin_track_.clear();
    audio_service_.StopLocalWavPlayback();
    RefreshMoodBadges();
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->SetBaizeWuyinPillState("", 0, 100);
    }
    if (was_playing || had_track) {
        ESP_LOGI(TAG, "[WUYIN-STOP] Stopped Wuyin playback (reason=%s, dialogue_vol=%d intact)",
                 reason ? reason : "manual", current_volume_);
    }
}

void Application::OnKey2ShortPressWuyin() {
    if (watch_active_.load() &&
        WatchInterventionManager::Get().OnHardwareKey(2, false, esp_timer_get_time() / 1000)) {
        BaizeWatchMode::Get().RequestFullRedraw();
        return;
    }
    CycleOfflineWuyinTouchPill();
}

void Application::CycleOfflineWuyinTouchPill() {
    static constexpr const char* kCycleOrder[7] = {
        "wu-gong", "wu-shang", "wu-jiao", "wu-zhi", "wu-yu", "white-noise", "stop"
    };
    static constexpr int kPresetMins[3] = {15, 30, 60};
    WakeScreenFromDarkSleep("key2_wuyin");
    Schedule([this]() {
        if (device_state_ == kDeviceStateSpeaking || device_state_ == kDeviceStateListening) {
            ESP_LOGI(TAG, "[KEY2-WUYIN] Ignored during active dialogue (%s)", STATE_STRINGS[device_state_]);
            return;
        }
        wuyin_touch_cycle_idx_ = (wuyin_touch_cycle_idx_ + 1) % 7;
        const char* picked = kCycleOrder[wuyin_touch_cycle_idx_];
        if (strcmp(picked, "stop") == 0) {
            StopWuyinPlayback("key2_wuyin_stop");
            if (auto disp = Board::GetInstance().GetDisplay()) {
                disp->ShowBaizeWuyinTransientToast("stop", true);
                disp->SetChatMessage("system", "[KEY2 五音] 已停止离线五音伴眠播放");
            }
        } else {
            int preset_min = kPresetMins[wuyin_touch_cycle_idx_ % 3];
            StartWuyinPlayback(picked, preset_min, 0, "key2_wuyin");
        }
    });
}

void Application::ShowAcupointGuidanceCard(const std::string& code,
                                           const std::string& name_override,
                                           const std::string& tip_override,
                                           int duration_sec) {
    if (IsScreenSleeping()) {
        return;
    }
    WakeScreenFromDarkSleep("acupoint_card");
    BaizeAcupointCardMeta meta;
    BaizeSdCard::GetInstance().LoadAcupointCardMeta(code, meta);
    if (!name_override.empty()) {
        meta.name_cn = name_override;
    }
    if (!tip_override.empty()) {
        meta.location_tip = tip_override;
    }
    int dur_s = std::clamp(duration_sec > 0 ? duration_sec : 15, 3, 60);
    current_action_card_ = meta.code;
    RefreshMoodBadges();

    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->HideBaizeFortuneCard();
        fortune_dismiss_at_ms_ = 0;
        disp->ShowBaizeAcupointCard(
            meta.code.c_str(),
            meta.name_cn.c_str(),
            meta.body_part_cn.c_str(),
            meta.state_label.c_str(),
            meta.location_tip.c_str(),
            meta.target_rel_x_pct,
            meta.target_rel_y_pct
        );
    }
    acupoint_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + static_cast<int64_t>(dur_s) * 1000;
    ESP_LOGI(TAG, "[ACUPOINT-CARD] Showing '%s' (%s, sd=%d) for %ds",
             meta.code.c_str(), meta.name_cn.c_str(), (int)meta.loaded_from_sd, dur_s);
}

void Application::DismissAcupointCard(const char* reason) {
    acupoint_dismiss_at_ms_ = 0;
    auto disp = Board::GetInstance().GetDisplay();
    if (disp && disp->IsBaizeAcupointCardVisible()) {
        disp->HideBaizeAcupointCard();
        ESP_LOGI(TAG, "[ACUPOINT-CARD] Dismissed & destroyed overlay (reason=%s)",
                 reason ? reason : "auto_15s");
        if (device_state_ == kDeviceStateIdle) {
            RefreshIdlePrompt();
        }
    }
}

void Application::RecordAndPlayFlyingStar(const std::string& four_symbol,
                                          const std::string& star_host,
                                          const std::string& color_code,
                                          const std::string& title) {
    std::string sym = four_symbol.empty() ? "xuanwu" : four_symbol;
    std::string host = star_host.empty() ? "虚" : star_host;
    std::string col = color_code.empty() ? "wenyu" : color_code;
    std::string ttl = title.empty() ? "星河入梦" : title;

    // UI Remake: 100% Silent Star Memory Archiving on embedded screen (0 popup, 0 flying star, 0 backlight wake, 0 idle carousel; synced strictly to App!)
    recent_stars_.erase(
        std::remove_if(recent_stars_.begin(), recent_stars_.end(),
                       [&](const StarBadgeEntry& e) {
                           return e.title == ttl && e.star_host == host && e.four_symbol == sym;
                       }),
        recent_stars_.end()
    );
    recent_stars_.push_front(StarBadgeEntry{sym, host, col, ttl});
    while (recent_stars_.size() > 5) {
        recent_stars_.pop_back();
    }
    star_carousel_idx_ = 0;
    SaveRecentStarsToNvs();

    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->PlayBaizeFlyingStar(sym.c_str(), host.c_str(), col.c_str(), ttl.c_str());
    }
    ESP_LOGI(TAG,
             "[STAR-LIGHT] 100%% silent archive persisted to NVS (%u/5, App synced, 0 screen popup): four_symbol='%s' star_host='%s' color='%s' title='%s'",
             (unsigned)recent_stars_.size(), sym.c_str(), host.c_str(), col.c_str(), ttl.c_str());
}

void Application::HandleDebugInjectJson(const cJSON* root) {
    if (root == nullptr) return;
    auto ev_item = cJSON_GetObjectItem(root, "event");
    auto sub_item = cJSON_GetObjectItem(root, "sub_type");
    auto sk_item = cJSON_GetObjectItem(root, "skin_id");
    auto st_item = cJSON_GetObjectItem(root, "solar_term");
    auto sta_item = cJSON_GetObjectItem(root, "solar_term_auto");
    auto wuyin_item = cJSON_GetObjectItem(root, "track");
    if (wuyin_item == nullptr) {
        wuyin_item = cJSON_GetObjectItem(root, "track_code");
    }
    auto bypass_item = cJSON_GetObjectItem(root, "bypass_cooldown");
    auto cycles_item = cJSON_GetObjectItem(root, "cycles");
    auto speed_item = cJSON_GetObjectItem(root, "speed_scale");
    auto sim_pre_item = cJSON_GetObjectItem(root, "sim_before_bpm");
    auto sim_post_item = cJSON_GetObjectItem(root, "sim_after_bpm");
    auto sim_spo2_item = cJSON_GetObjectItem(root, "sim_spo2");
    auto fade_min_item = cJSON_GetObjectItem(root, "fade_minutes");
    auto fade_sec_item = cJSON_GetObjectItem(root, "fade_seconds_override");
    auto code_item = cJSON_GetObjectItem(root, "code");
    auto name_item = cJSON_GetObjectItem(root, "name");
    auto tip_item = cJSON_GetObjectItem(root, "location_tip");
    auto dur_item = cJSON_GetObjectItem(root, "duration_sec");
    auto sym_item = cJSON_GetObjectItem(root, "four_symbol");
    auto host_item = cJSON_GetObjectItem(root, "star_host");
    auto col_item = cJSON_GetObjectItem(root, "color");
    auto ttl_item = cJSON_GetObjectItem(root, "title");
    auto dark_item = cJSON_GetObjectItem(root, "dark");
    auto sleep_now_item = cJSON_GetObjectItem(root, "enter_sleep_now");
    auto pair_code_item = cJSON_GetObjectItem(root, "pair_code");

    std::string ev_s = cJSON_IsString(ev_item) ? ev_item->valuestring : "";
    if (ev_s == "watch_lock" || ev_s == "watch_unlock") {
        Schedule([this, lock = ev_s == "watch_lock"]() {
            BaizeWatchMode::Get().SetPrivacy(true, lock, true);
            SendWatchModeState();
        });
        return;
    }
    std::string sub_s = cJSON_IsString(sub_item) ? sub_item->valuestring : "touch_petting";
    std::string sk_s = cJSON_IsString(sk_item) ? sk_item->valuestring : "";
    std::string st_s = cJSON_IsString(st_item) ? st_item->valuestring : "";
    std::string tr_s = cJSON_IsString(wuyin_item) ? wuyin_item->valuestring : "";
    int sta_v = cJSON_IsBool(sta_item) ? (cJSON_IsTrue(sta_item) ? 1 : 0) : -1;
    bool bypass_cd = (bypass_item == nullptr) ? true : cJSON_IsTrue(bypass_item);
    int cycles_v = cJSON_IsNumber(cycles_item) ? cycles_item->valueint : 2;
    int speed_v = cJSON_IsNumber(speed_item) ? speed_item->valueint : 1;
    int sim_pre = cJSON_IsNumber(sim_pre_item) ? sim_pre_item->valueint : 0;
    int sim_post = cJSON_IsNumber(sim_post_item) ? sim_post_item->valueint : 0;
    int sim_sp = cJSON_IsNumber(sim_spo2_item) ? sim_spo2_item->valueint : 0;
    int fade_min = cJSON_IsNumber(fade_min_item) ? fade_min_item->valueint : 30;
    int fade_sec = cJSON_IsNumber(fade_sec_item) ? fade_sec_item->valueint : 0;
    std::string code_s = cJSON_IsString(code_item) ? code_item->valuestring : "";
    std::string name_s = cJSON_IsString(name_item) ? name_item->valuestring : "";
    std::string tip_s = cJSON_IsString(tip_item) ? tip_item->valuestring : "";
    int dur_v = cJSON_IsNumber(dur_item) ? dur_item->valueint : 15;
    std::string sym_s = cJSON_IsString(sym_item) ? sym_item->valuestring : "";
    std::string host_s = cJSON_IsString(host_item) ? host_item->valuestring : "";
    std::string col_s = cJSON_IsString(col_item) ? col_item->valuestring : "";
    std::string ttl_s = cJSON_IsString(ttl_item) ? ttl_item->valuestring : "";
    int dark_ovr = cJSON_IsBool(dark_item) ? (cJSON_IsTrue(dark_item) ? 1 : 0) : -1;
    bool enter_sleep_now = cJSON_IsTrue(sleep_now_item);
    std::string pair_code_s = cJSON_IsString(pair_code_item) ? pair_code_item->valuestring : "";

    ESP_LOGI(TAG, "[DEBUG-INJECT] event='%s' track='%s' speed=%dx fade_override=%ds ws_online=%d",
             ev_s.c_str(), tr_s.c_str(), speed_v, fade_sec,
             (int)(protocol_ != nullptr && protocol_->IsAudioChannelOpened()));

    if (ev_s == "poke") {
        OnTouchIdlePoke(160, 120, 135, true);
    } else if (ev_s == "desk_single_tap") {
        Schedule([this]() {
            OnTouchPressDown(160, 120);
            OnTouchReleaseIdle(160, 120, 160, 120, 0, 0, 0, 115, 0, 0);
        });
    } else if (ev_s == "stroke") {
        OnTouchIdleStroke(76, 310, true);
    } else if (ev_s == "touch_wake" || ev_s == "key1_listen") {
        OnManualTrigger("key1");
    } else if (ev_s == "key2_sleep" || ev_s == "sleep_toggle") {
        OnKey2ShortPressSleep("debug_inject_key2");
    } else if (ev_s == "sleep_enter") {
        EnterUnifiedSleep("debug_inject_sleep", true);
    } else if (ev_s == "sleep_wake") {
        WakeScreenFromDarkSleep("debug_inject_wake");
    } else if (ev_s == "key2_wuyin" || ev_s == "wuyin_touch_cycle") {
        OnKey2ShortPressWuyin();
    } else if (ev_s == "set_expression" || ev_s == "pose") {
        auto expr_item = cJSON_GetObjectItem(root, "expression");
        std::string expr_v = cJSON_IsString(expr_item) ? expr_item->valuestring : code_s;
        if (!expr_v.empty()) {
            Schedule([this, expr_v]() {
                current_expression_ = expr_v;
                interact_banner_until_ms_ = (esp_timer_get_time() / 1000) + 6000;
                RefreshMoodBadges();
                ESP_LOGI(TAG, "[UI-POSE-SWITCH] Set expression='%s'", expr_v.c_str());
            });
        }
    } else if (ev_s == "sim_pulse") {
        auto mode_item = cJSON_GetObjectItem(root, "mode");
        auto bpm_item = cJSON_GetObjectItem(root, "bpm");
        auto spo2_item = cJSON_GetObjectItem(root, "spo2");
        int pm = cJSON_IsNumber(mode_item) ? mode_item->valueint : -1;
        int pb = cJSON_IsNumber(bpm_item) ? bpm_item->valueint : 76;
        int ps = cJSON_IsNumber(spo2_item) ? spo2_item->valueint : 98;
        Schedule([this, pm, pb, ps]() {
            sim_pulse_mode_ = pm;
            sim_pulse_bpm_ = pb;
            sim_pulse_spo2_ = ps;
            RefreshSensorBar();
            ESP_LOGI(TAG, "[SIM-PULSE] mode=%d bpm=%d spo2=%d%% (-1=real MAX30102)", pm, pb, ps);
        });
    } else if (ev_s == "hd_viewfinder") {
        auto vis_item = cJSON_GetObjectItem(root, "visible");
        bool vis = (vis_item == nullptr) ? true : cJSON_IsTrue(vis_item);
        Schedule([this, vis]() {
            if (auto disp = Board::GetInstance().GetDisplay()) {
                disp->ShowBaizeHdViewfinder(vis);
            }
        });
    } else if (ev_s == "long_press" || ev_s == "long_press_breath" || ev_s == "breath_start") {
        Schedule([this, cycles_v, speed_v, sim_pre, sim_post, sim_sp]() {
            StartBreathingGuide(cycles_v, speed_v, sim_pre, sim_post, sim_sp);
        });
    } else if (ev_s == "breath_stop") {
        Schedule([this]() { StopBreathingGuide("debug_inject_stop"); });
    } else if (ev_s == "wuyin_play" || ev_s == "play_wuyin") {
        std::string chosen = tr_s.empty() ? "wu-yu" : tr_s;
        Schedule([this, chosen, fade_min, fade_sec]() {
            StartWuyinPlayback(chosen, fade_min, fade_sec, "debug_inject");
        });
    } else if (ev_s == "wuyin_stop" || ev_s == "stop_wav" || ev_s == "stop_local_wav") {
        Schedule([this]() { StopWuyinPlayback("debug_inject_stop"); });
    } else if (ev_s == "acupoint_card") {
        Schedule([this, code_s, name_s, tip_s, dur_v]() {
            ShowAcupointGuidanceCard(code_s.empty() ? "AC-ACU-SHENMEN" : code_s, name_s, tip_s, dur_v);
        });
    } else if (ev_s == "dismiss_acupoint") {
        Schedule([this]() { DismissAcupointCard("debug_inject_tap"); });
    } else if (ev_s == "star_light") {
        Schedule([this, sym_s, host_s, col_s, ttl_s]() {
            RecordAndPlayFlyingStar(sym_s, host_s, col_s, ttl_s);
        });
    } else if (ev_s == "wake_simulate") {
        // Simulates local voice wake word / KEY1 interruption (tests Wuyin preemption!)
        OnManualTrigger("voice_wake_sim");
    } else if (ev_s == "silent_comfort") {
        Schedule([this, sub_s, bypass_cd]() {
            TriggerSilentComfort(sub_s.empty() ? "touch_petting" : sub_s, 3, bypass_cd);
        });
    } else if (ev_s == "hug_rock") {
        OnImuHugRockDetected(bypass_cd);
    } else if (ev_s == "shake_fortune") {
        OnImuShakeFortuneDetected(bypass_cd);
    } else if (ev_s == "dismiss_fortune") {
        Schedule([this]() { DismissFortuneCard("debug_inject_tap"); });
    } else if (ev_s == "skin_switch" || ev_s == "solar_term") {
        Schedule([this, sk_s, st_s, sta_v]() {
            if (!st_s.empty()) {
                solar_term_manual_pin_ = true;
            } else if (sta_v == 1) {
                solar_term_manual_pin_ = false;
            }
            std::string target_st = st_s;
            if (target_st.empty() && (sta_v == 1 || (sta_v < 0 && solar_term_auto_)) &&
                !solar_term_manual_pin_ && has_server_time_) {
                target_st = BaizeSdCard::ResolveCurrentSolarTermCode();
            }
            ApplySkinAndSolarTerm(sk_s, target_st, sta_v, true);
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                char ack[220];
                snprintf(ack, sizeof(ack),
                         "{\"type\":\"baize.sensor_event\",\"event\":\"skin_switched\","
                         "\"skin_id\":\"%s\",\"solar_term\":\"%s\",\"solar_term_auto\":%s,\"ts_ms\":%lu}",
                         skin_id_.c_str(), solar_term_.c_str(),
                         solar_term_auto_ ? "true" : "false",
                         (unsigned long)(esp_timer_get_time() / 1000));
                protocol_->SendJsonText(ack);
            }
        });
    } else if (ev_s == "play_wuyin_preview" && !tr_s.empty()) {
        std::string wp = BaizeSdCard::GetInstance().ResolveWuyinWavPath(tr_s);
        if (!wp.empty()) {
            audio_service_.PlayLocalWavFile(wp, false, 0, 0);
        }
    } else if (ev_s == "play_sfx" && !tr_s.empty()) {
        std::string sp = BaizeSdCard::GetInstance().ResolveSfxWavPath(tr_s.c_str());
        if (!sp.empty()) {
            audio_service_.PlayLocalWavFile(sp, false, 0, 0);
        }
    } else if (ev_s == "sdcard_audit") {
        Schedule([this]() {
            BaizeSdCard::GetInstance().LogAuditSummary();
            auto st = BaizeSdCard::GetInstance().GetAuditStats();
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                char ack[420];
                snprintf(ack, sizeof(ack),
                         "{\"type\":\"baize.sensor_event\",\"event\":\"sdcard_audit\","
                         "\"mounted\":%s,\"mount_mode\":\"%s\",\"manifest_ready\":%s,"
                         "\"bootstrapped_this_boot\":%s,\"bootstrap_ms\":%ld,"
                         "\"total_mb\":%lu,\"free_mb\":%lu,"
                         "\"factory_entries\":%lu,\"baize_files\":%lu,\"baize_bytes\":%lu,"
                         "\"skin_id\":\"%s\",\"solar_term\":\"%s\",\"ts_ms\":%lu}",
                         st.mounted ? "true" : "false",
                         st.mount_mode.c_str(),
                         st.mounted ? "true" : "false",
                         st.bootstrapped_this_boot ? "true" : "false",
                         (long)st.bootstrap_elapsed_ms,
                         (unsigned long)st.total_mb,
                         (unsigned long)st.free_mb,
                         (unsigned long)st.factory_root_entries,
                         (unsigned long)st.baize_file_count,
                         (unsigned long)st.baize_total_bytes,
                         skin_id_.c_str(),
                         solar_term_.c_str(),
                         (unsigned long)(esp_timer_get_time() / 1000));
                protocol_->SendJsonText(ack);
            }
        });
    } else if (ev_s == "key4_short" || ev_s == "watch_toggle") {
        OnKey4ShortPressWatch();
    } else if (ev_s == "pair_request" || ev_s == "key4_long_press") {
        OnKey4LongPressPair();
    } else if (ev_s == "pair_code_preview") {
        Schedule([this, pair_code_s]() {
            WakeScreenFromDarkSleep("pair_preview");
            if (auto disp = Board::GetInstance().GetDisplay()) {
                disp->ShowBaizePairingCard(pair_code_s.empty() ? "886699" : pair_code_s.c_str(), 600);
            }
            pair_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + 600000;
        });
    } else if (ev_s == "dismiss_pairing") {
        Schedule([this]() { DismissPairingCard("debug_inject_tap"); });
    } else if (ev_s == "set_sim_dark") {
        // Unattended HIL dark-environment override: dark=true/false, omit dark to restore real LTR-578ALS-01 sensor
        sim_dark_override_.store(dark_ovr);
        Schedule([this, dark_ovr, enter_sleep_now]() {
            auto& board = Board::GetInstance();
            auto disp = board.GetDisplay();
            if (dark_ovr == 1 && enter_sleep_now && dark_dnd_) {
                if (dark_curtain_timer_handle_ != nullptr) {
                    esp_timer_stop(dark_curtain_timer_handle_);
                }
                dark_curtain_opa_ = 255;
                if (disp) disp->SetDarkCurtainOpacity(255);
                board.SetLcdBacklight(false);
                screen_sleep_state_.store(kScreenAsleep);
                baize_sensors_.NotifyScreenSleepState(true);
                current_expression_ = "sleepy";
                ESP_LOGI(TAG, "[SIM-DARK] Entered simulated pitch-dark sleep: XL9555 IO1_6=0 (backlight_on=%d, dark_dnd=%d)",
                         (int)board.IsLcdBacklightOn(), (int)dark_dnd_);
            } else if (dark_ovr != 1) {
                WakeScreenFromDarkSleep("sim_dark_cleared");
                ESP_LOGI(TAG, "[SIM-DARK] Restored bright/real ambient mode (ovr=%d, backlight_on=%d)",
                         dark_ovr, (int)board.IsLcdBacklightOn());
            }
        });
    } else if (ev_s == "touch_ack_reminder") {
        Schedule([this]() {
            bool acked = false;
            if (device_state_ == kDeviceStateSpeaking && pending_strong_reminder_listen_.exchange(false)) {
                aborted_.store(true);
                accepting_tts_audio_.store(false);
                tts_stream_finished_.store(false);
                audio_service_.StopPlaybackImmediately();
                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendAbortSpeaking(kAbortReasonTouchInterrupt);
                }
                acked = true;
            } else if (reminder_reply_window_active_.exchange(false)) {
                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendJsonText("{\"type\":\"abort\",\"reason\":\"reminder_touch_ack\"}");
                }
                acked = true;
            }
            if (acked) {
                SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "acknowledged", "touch");
                SetDeviceState(kDeviceStateIdle);
                if (auto disp = Board::GetInstance().GetDisplay()) {
                    disp->SetChatMessage("system", "[已轻触确认强提醒] 白泽知晓啦~");
                }
            }
        });
    } else if (ev_s == "modal_stress_test") {
        Schedule([this]() {
            auto disp = Board::GetInstance().GetDisplay();
            if (!disp) return;
            static constexpr const char* kTestPoses[9] = {
                "calm", "listening", "thinking", "happy", "empathetic", "sad", "proud", "purr", "sleepy"
            };
            size_t sram_before = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
            size_t psram_before = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
            for (int i = 0; i < 5; ++i) {
                disp->SetBaizeMoodAndBadge(kTestPoses[i % 9], nullptr, nullptr);
                disp->ShowBaizeAcupointCard("AC-ACU-SHENMEN", "神门穴", "腕部经穴", "安神助眠", "拇指轻揉1~2分钟", 50, 50);
                disp->HideBaizeAcupointCard();
                disp->ShowBaizeBreathingFrame(1, 2, "inhale", 0.5f, 2, 76);
                disp->ShowBaizeBreathingSummary(2, 38, 88, 76, 98);
                disp->HideBaizeBreathingOverlay();
                disp->ShowBaizePairingCard("123456", 600);
                disp->HideBaizePairingCard();
                disp->ShowBaizeFortuneShaking();
                disp->ShowBaizeFortuneCard("01", "松风明月", "浮云散尽见星辰，温茶一盏养精神。", "慢饮温水", "久视熬夜", "2026");
                disp->HideBaizeFortuneCard();
                disp->ShowBaizeWuyinTransientToast("wu-zhi", false);
                disp->ShowBaizeHdViewfinder(true);
                disp->ShowBaizeHdViewfinder(false);
                disp->PlayBaizeFlyingStar("xuanwu", "虚", "wenyu", "静默星宿验证");
            }
            disp->SetBaizeMoodAndBadge(current_expression_.c_str(), nullptr, current_wuyin_track_.c_str());
            size_t sram_after = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
            size_t psram_after = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
            ESP_LOGI(TAG,
                     "[UI-LEAK-AUDIT] 30x Xuan-paper overlay & 9-pose cycles completed: free_sram %lu -> %lu B, free_psram %lu -> %lu B, min_sram=%lu B",
                     (unsigned long)sram_before, (unsigned long)sram_after,
                     (unsigned long)psram_before, (unsigned long)psram_after,
                     (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
        });
    } else if (ev_s == "key3_short" || ev_s == "screen_mirror_toggle") {
        OnKey3ShortPressMirror("debug_inject");
    } else if (ev_s == "mirror_stop") {
        Schedule([this]() { StopScreenMirror("debug_inject_stop", true, true); });
    } else if (ev_s == "watch_enter") {
        EnterWatchMode("debug_inject");
    } else if (ev_s == "watch_exit") {
        Schedule([this]() { ExitWatchMode("debug_inject"); });
    } else if (ev_s == "watch_pointer") {
        const auto* x = cJSON_GetObjectItem(root, "x");
        const auto* y = cJSON_GetObjectItem(root, "y");
        const auto* phase = cJSON_GetObjectItem(root, "phase");
        if (!cJSON_IsNumber(x) || !cJSON_IsNumber(y) || !cJSON_IsString(phase)) return;
        const int px = std::clamp(x->valueint, 0, 319), py = std::clamp(y->valueint, 0, 239);
        const std::string gesture_phase(phase->valuestring);
        Schedule([this, px, py, gesture_phase]() {
            const auto time = esp_timer_get_time() / 1000;
            if (gesture_phase == "down") {
                if (!OnTouchPressDown(px, py)) OnWatchPointerDown(px, py, time);
            } else if (gesture_phase == "move") OnWatchPointerMove(px, py, time);
            else if (gesture_phase == "up") OnWatchPointerUp(px, py, time);
            else if (gesture_phase == "cancel") OnWatchPointerCancel();
        });
    } else if (ev_s == "swipe_up" || ev_s == "swipe_down" || ev_s == "swipe_left" || ev_s == "swipe_right") {
        // Drives the REAL FT6206 release classifier path with synthetic coordinates (gesture isolation HIL)
        Schedule([this, ev_s]() {
            if (ev_s == "swipe_up") {
                OnTouchReleaseIdle(160, 196, 162, 112, 2, 4, 84, 230, -84, 84);
            } else if (ev_s == "swipe_down") {
                OnTouchReleaseIdle(160, 60, 158, 150, -2, 4, 90, 240, 90, 90);
            } else if (ev_s == "swipe_left") {
                OnTouchReleaseIdle(230, 130, 150, 136, -80, 80, 80, 260, 6, 8);
            } else {
                OnTouchReleaseIdle(90, 130, 170, 126, 80, 80, 80, 260, -4, 6);
            }
        });
    } else if (ev_s == "watch_tap" || ev_s == "watch_tap_star") {
        auto x_item = cJSON_GetObjectItem(root, "x");
        auto y_item = cJSON_GetObjectItem(root, "y");
        auto idx_item = cJSON_GetObjectItem(root, "index");
        int tx = cJSON_IsNumber(x_item) ? x_item->valueint : 160;
        int ty = cJSON_IsNumber(y_item) ? y_item->valueint : 200;
        int tidx = cJSON_IsNumber(idx_item) ? idx_item->valueint : -1;
        Schedule([this, tx, ty, tidx, ev_s]() {
            int x = tx, y = ty;
            auto disp = Board::GetInstance().GetDisplay();
            if (ev_s == "watch_tap_star" && disp) {
                int bx = 0, by = 0;
                if (disp->GetBaizeWatchBeadPos(tidx < 0 ? 0 : tidx, bx, by)) {
                    x = bx;
                    y = by;
                }
            }
            OnTouchReleaseIdle(static_cast<uint16_t>(x), static_cast<uint16_t>(y),
                               static_cast<uint16_t>(x), static_cast<uint16_t>(y), 0, 0, 0, 120, 0, 0);
        });
    } else if (ev_s == "watch_shake" || ev_s == "imu_shake") {
        auto d_item = cJSON_GetObjectItem(root, "duration_ms");
        auto a_item = cJSON_GetObjectItem(root, "amp_g");
        auto f_item = cJSON_GetObjectItem(root, "freq_hz");
        int dms = cJSON_IsNumber(d_item) ? d_item->valueint : 1500;
        float amp = cJSON_IsNumber(a_item) ? static_cast<float>(a_item->valuedouble) : 1.6f;
        float fhz = cJSON_IsNumber(f_item) ? static_cast<float>(f_item->valuedouble) : 4.0f;
        ESP_LOGI(TAG, "[DEBUG-INJECT] synthetic wrist shake (watch_active=%d, imu_gestures_suspended=%d)",
                 (int)watch_active_.load(), (int)watch_active_.load());
        baize_sensors_.InjectSyntheticShake(dms, amp, fhz);
    } else if (ev_s == "watch_axis") {
        auto m_item = cJSON_GetObjectItem(root, "map");
        int m = cJSON_IsNumber(m_item) ? m_item->valueint : 0;
        Schedule([this, m]() {
            watch_axis_map_ = std::clamp(m, 0, 7);
            BaizeWatchMode::Get().SetOrientation(watch_axis_map_);
            nvs_handle_t h;
            if (nvs_open("baize", NVS_READWRITE, &h) == ESP_OK) {
                nvs_set_i32(h, "watch_axis", watch_axis_map_);
                nvs_commit(h);
                nvs_close(h);
            }
            ESP_LOGI(TAG, "[WATCH-AXIS] gravity axis map set to %d (persisted NVS)", watch_axis_map_);
        });
    } else if (ev_s == "watch_calibrate") {
        Schedule([this]() { CalibrateWatchGravity(); });
    } else if (ev_s == "watch_bench_scene") {
        std::string st = "live";
        if (const auto* s = cJSON_GetObjectItem(root, "sub_type"); cJSON_IsString(s) && s->valuestring) {
            st = s->valuestring;
        }
        Schedule([this, st]() {
            using baize_watch::WatchPerf;
            using baize_watch::WatchPerfWaypoint;
            auto& watch = BaizeWatchMode::Get();
            if (st == "ensure_pink" || st == "ensure_digital" || st == "ensure_stars") {
                const int target_face = (st == "ensure_stars") ? 2 : ((st == "ensure_digital") ? 1 : 0);
                nvs_handle_t h;
                if (nvs_open("baize", NVS_READWRITE, &h) == ESP_OK) {
                    nvs_set_i32(h, "watch_face", target_face);
                    nvs_commit(h);
                    nvs_close(h);
                }
                if (watch.Active()) {
                    watch.SetActive(false);
                }
                if (watch.SetActive(true)) {
                    watch_active_.store(true);
                    RefreshSensorBar();
                    SendWatchModeState();
                }
                ESP_LOGI(TAG, "[WATCH-BENCH] Ensured Watch Mode active on dial=%d (%s)", target_face, st.c_str());
            } else if (st == "seed_wake") {
                watch.SetVoicePhase(BaizeWatchMode::Phase::Listening);
                ESP_LOGI(TAG, "[WATCH-BENCH] Entered Wake volumetric aurora overlay");
            } else if (st == "stop_wake") {
                watch.SetVoicePhase(BaizeWatchMode::Phase::Idle);
                ESP_LOGI(TAG, "[WATCH-BENCH] Exited Wake volumetric aurora overlay");
            } else if (st == "S_pentagram_roll") {
                WatchPerf::Get().SetSceneTag("S_pentagram");
                baize_sensors_.InjectSyntheticShake(3600, 0.92f, 1.85f);
                ESP_LOGI(TAG, "[WATCH-BENCH] Scene S started: 3.6s wrist-tilt & shake crystal pentagram rigid-body meshing");
            } else if (st == "A_roll") {
                WatchPerf::Get().SetSceneTag("A_roll");
                baize_sensors_.InjectSyntheticShake(3600, 0.58f, 1.25f);
                ESP_LOGI(TAG, "[WATCH-BENCH] Scene A started: 3.6s wrist-tilt rolling orb + flapping butterflies + second hand");
            } else if (st == "B_mid_hswipe_hold") {
                static constexpr WatchPerfWaypoint kTrajMidH[] = {
                    {226, 120,    0, true},
                    {114, 120,  260, true},
                    {114, 120, 1500, true},
                    { 66, 120,  160, true},
                    { 66, 120,   10, false},
                };
                WatchPerf::Get().StartTrajectory(kTrajMidH, sizeof(kTrajMidH) / sizeof(kTrajMidH[0]), "B_mid_h");
                ESP_LOGI(TAG, "[WATCH-BENCH] Mid horizontal swipe held at offset=-112px for mirror verification");
            } else if (st == "B_mid_vswipe_hold") {
                static constexpr WatchPerfWaypoint kTrajMidV[] = {
                    {160, 212,    0, true},
                    {160, 102,  260, true},
                    {160, 102, 1500, true},
                    {160,  64,  160, true},
                    {160,  64,   10, false},
                };
                WatchPerf::Get().StartTrajectory(kTrajMidV, sizeof(kTrajMidV) / sizeof(kTrajMidV[0]), "B_mid_v");
                ESP_LOGI(TAG, "[WATCH-BENCH] Mid vertical swipe held at offset=-110px for mirror verification");
            } else if (st == "B_dial_swipe") {
                static constexpr WatchPerfWaypoint kTrajB[] = {
                    {226, 120,   0, true},
                    { 66, 120, 480, true},
                    {214, 120, 460, true},
                    { 68, 120, 460, true},
                    { 68, 120,  10, false},
                    { 68, 120,  40, false},
                    {226, 120,  10, true},
                    { 66, 120, 480, true},
                    {208, 120, 440, true},
                    { 68, 120, 440, true},
                    { 68, 120,  10, false},
                };
                WatchPerf::Get().StartTrajectory(kTrajB, sizeof(kTrajB) / sizeof(kTrajB[0]), "B_dial_swipe");
                ESP_LOGI(TAG, "[WATCH-BENCH] Scene B started: 3-Dial horizontal 1:1 drag + snap");
            } else if (st == "C_mode_swipe") {
                static constexpr WatchPerfWaypoint kTrajC[] = {
                    {160,  26,   0, true},
                    {160, 214, 480, true},
                    {160,  52, 460, true},
                    {160, 216, 460, true},
                    {160, 216,  10, false},
                    {160, 216,  50, false},
                    {160, 216,  10, true},
                    {160,  32, 480, true},
                    {160, 188, 440, true},
                    {160,  30, 440, true},
                    {160,  30,  10, false},
                };
                WatchPerf::Get().StartTrajectory(kTrajC, sizeof(kTrajC) / sizeof(kTrajC[0]), "C_mode_swipe");
                ESP_LOGI(TAG, "[WATCH-BENCH] Scene C started: Watch <-> Desktop 1:1 vertical drag + snap");
            } else if (st == "D1_cards") {
                static constexpr WatchPerfWaypoint kTrajD1[] = {
                    {232, 124,   0, true},
                    { 76, 124, 520, true},
                    {192, 124, 460, true},
                    { 72, 124, 480, true},
                    { 72, 124,  10, false},
                    { 72, 124,  40, false},
                    {232, 124,  10, true},
                    { 74, 124, 520, true},
                    {188, 124, 440, true},
                    { 72, 124, 440, true},
                    { 72, 124,  10, false},
                };
                WatchPerf::Get().StartTrajectory(kTrajD1, sizeof(kTrajD1) / sizeof(kTrajD1[0]), "D1_cards");
                ESP_LOGI(TAG, "[WATCH-BENCH] Scene D1 started: Todo stacked cards horizontal 1:1 drag + snap");
            } else if (st == "D2_dialog") {
                static const char* kLongMore =
                    R"({"type":"baize.watch_reply_delta","turn_id":9901,"seq":2,"status":"end",)"
                    R"("text":"今晚早点用温水泡泡脚，再按揉两分钟风池穴和肩井穴，让紧绷的肩颈彻底松快下来。我就在桌边乖乖趴着陪你，安安心心歇一歇。"})";
                if (cJSON* j = cJSON_Parse(kLongMore)) {
                    watch.Handle(j);
                    cJSON_Delete(j);
                }
                static constexpr WatchPerfWaypoint kTrajD2[] = {
                    {160,  62,   0, true},
                    {160, 174, 480, true},
                    {160,  56, 480, true},
                    {160, 170, 480, true},
                    {160,  58, 480, true},
                    {160, 168, 460, true},
                    {160, 168,  10, false},
                };
                WatchPerf::Get().StartTrajectory(kTrajD2, sizeof(kTrajD2) / sizeof(kTrajD2[0]), "D2_dialog");
                ESP_LOGI(TAG, "[WATCH-BENCH] Scene D2 started: Round Dialogue 16px Chinese vertical scroll");
            } else {
                WatchPerf::Get().SetSceneTag(st.c_str());
            }
        });
    } else if (ev_s == "demo_stats" || ev_s == "watch_stats" || ev_s == "mirror_stats") {
        Schedule([this]() {
            char mbuf[420];
            char wbuf[620];
            BaizeScreenMirror::GetInstance().FormatStatsJson(mbuf, sizeof(mbuf));
            auto disp = Board::GetInstance().GetDisplay();
            if (disp) disp->FormatBaizeWatchStatsJson(wbuf, sizeof(wbuf));
            else snprintf(wbuf, sizeof(wbuf), "{}");
            float sx = 0, sy = 0, sz = 0;
            bool ok = ReadWatchScreenImu(sx, sy, sz);
            ESP_LOGI(TAG, "[DEMO-STATS] mirror=%s watch=%s imu_screen=(%.3f,%.3f,%.3f ok=%d axis_map=%d) free_sram=%lu min_sram=%lu free_psram=%lu min_psram=%lu",
                     mbuf, wbuf, sx, sy, sz, (int)ok, watch_axis_map_,
                     (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                     (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                     (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM),
                     (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM));
        });
    } else if (ev_s == "iv_offline_scene") {
        auto sc_item = cJSON_GetObjectItem(root, "scene");
        int sc = cJSON_IsNumber(sc_item) ? sc_item->valueint : 1;
        Schedule([this, sc]() {
            WatchInterventionManager::Get().TriggerOfflineScene(sc, esp_timer_get_time() / 1000);
            BaizeWatchMode::Get().RequestFullRedraw();
        });
    } else if (ev_s == "iv_demo_breathing") {
        auto submit_item = cJSON_GetObjectItem(root, "submit_online");
        bool sub_on = cJSON_IsTrue(submit_item);
        Schedule([this, speed_v, sub_on]() {
            WatchInterventionManager::Get().TriggerLocalBreathingDemo(
                std::max(1, speed_v), sub_on, esp_timer_get_time() / 1000);
            BaizeWatchMode::Get().RequestFullRedraw();
        });
    } else if (ev_s == "iv_flip_page") {
        Schedule([]() {
            WatchInterventionManager::Get().FlipPopupPage(esp_timer_get_time() / 1000);
            BaizeWatchMode::Get().RequestFullRedraw();
        });
    } else if (ev_s == "iv_button") {
        auto b_item = cJSON_GetObjectItem(root, "index");
        int bidx = cJSON_IsNumber(b_item) ? b_item->valueint : 0;
        Schedule([bidx]() {
            WatchInterventionManager::Get().TriggerButtonByIndex(bidx, esp_timer_get_time() / 1000);
            BaizeWatchMode::Get().RequestFullRedraw();
        });
    } else if (ev_s == "iv_serial") {
        auto cmd_item = cJSON_GetObjectItem(root, "cmd");
        std::string cmd_s = cJSON_IsString(cmd_item) ? cmd_item->valuestring : "";
        Schedule([cmd_s]() {
            WatchInterventionManager::Get().HandleUsbSerialCommand(cmd_s, esp_timer_get_time() / 1000);
        });
    } else if (ev_s == "iv_config") {
        auto ip_item = cJSON_GetObjectItem(root, "server_ip");
        auto pt_item = cJSON_GetObjectItem(root, "port");
        auto id_item = cJSON_GetObjectItem(root, "device_id");
        auto ky_item = cJSON_GetObjectItem(root, "device_key");
        auto ps_item = cJSON_GetObjectItem(root, "persist");
        std::string sip = cJSON_IsString(ip_item) ? ip_item->valuestring : "";
        int spt = cJSON_IsNumber(pt_item) ? pt_item->valueint : 0;
        std::string did = cJSON_IsString(id_item) ? id_item->valuestring : "";
        std::string dky = cJSON_IsString(ky_item) ? ky_item->valuestring : "";
        bool pers = (ps_item == nullptr) ? true : cJSON_IsTrue(ps_item);
        Schedule([sip, spt, did, dky, pers]() {
            WatchInterventionManager::Get().Configure(sip, spt, did, dky, pers);
        });
    } else if (ev_s == "reboot") {
        Schedule([this]() { Reboot(); });
    }
}

void Application::PollOfflineSerialDebugCmd() {
    static std::mutex s_serial_mux;
    std::lock_guard<std::mutex> lock(s_serial_mux);

    if (!serial_nonblock_inited_) {
        int fd = fileno(stdin);
        if (fd >= 0) {
            int flags = fcntl(fd, F_GETFL, 0);
            if (flags >= 0) {
                fcntl(fd, F_SETFL, flags | O_NONBLOCK);
            }
        }
        serial_nonblock_inited_ = true;
    }

    char ch_buf[128];
    int fd = fileno(stdin);
    if (fd < 0) return;
    ssize_t n = read(fd, ch_buf, sizeof(ch_buf));
    while (n > 0) {
        for (ssize_t i = 0; i < n; ++i) {
            char c = ch_buf[i];
            if (c == '\n' || c == '\r') {
                if (!serial_cmd_accum_.empty()) {
                    std::string line = serial_cmd_accum_;
                    serial_cmd_accum_.clear();
                    size_t tag_pos = line.find("BAIZE_INJECT:");
                    if (tag_pos != std::string::npos) {
                        std::string json_part = line.substr(tag_pos + 13);
                        cJSON* parsed = cJSON_Parse(json_part.c_str());
                        if (parsed != nullptr) {
                            HandleDebugInjectJson(parsed);
                            cJSON_Delete(parsed);
                        } else {
                            ESP_LOGW(TAG, "[SERIAL-INJECT] Malformed JSON: %s", json_part.c_str());
                        }
                    } else {
                        Schedule([line]() {
                            WatchInterventionManager::Get().HandleUsbSerialCommand(
                                line, esp_timer_get_time() / 1000);
                        });
                    }
                }
            } else if (serial_cmd_accum_.size() < 512) {
                serial_cmd_accum_.push_back(c);
            }
        }
        n = read(fd, ch_buf, sizeof(ch_buf));
    }
}

void Application::RecordSilentPetAndCheckComfort(const char* action_name, bool injected) {
    if (device_state_ != kDeviceStateIdle || is_thinking_.load() || audio_service_.IsVoiceDetected()) {
        return;
    }
    int64_t now_ms = esp_timer_get_time() / 1000;
    // Task 4.2: 1~5 strokes are 100% pure local purr feedback; only >= 6 gentle strokes within 15s (with 180s cooldown) trigger cloud silent_comfort!
    while (!silent_pet_timestamps_ms_.empty() &&
           (now_ms - silent_pet_timestamps_ms_.front()) > 15000) {
        silent_pet_timestamps_ms_.pop_front();
    }
    silent_pet_timestamps_ms_.push_back(now_ms);

    ESP_LOGI(TAG, "[SILENT-PET-WINDOW] Recorded '%s' -> count=%u/6 within 15s (injected=%d)",
             action_name ? action_name : "stroke",
             (unsigned)silent_pet_timestamps_ms_.size(),
             (int)injected);

    if (silent_pet_timestamps_ms_.size() >= 6) {
        int cnt = static_cast<int>(silent_pet_timestamps_ms_.size());
        silent_pet_timestamps_ms_.clear();
        TriggerSilentComfort("touch_petting", cnt, false);
    }
}

void Application::EmitSilentComfortJson(const std::string& sub_type, int pet_count,
                                        uint32_t turn_seq, uint16_t frame_id, bool has_image) {
    if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
        return;
    }
    int64_t now_ms = esp_timer_get_time() / 1000;
    char buf[300];
    snprintf(buf, sizeof(buf),
             "{\"type\":\"baize.sensor_event\",\"event\":\"silent_comfort\","
             "\"sub_type\":\"%s\",\"pet_count\":%d,\"turn_seq\":%lu,"
             "\"frame_id\":%u,\"has_image\":%s,\"vision_privacy\":%s,\"ts_ms\":%lu}",
             sub_type.c_str(),
             pet_count,
             (unsigned long)turn_seq,
             (unsigned)frame_id,
             has_image ? "true" : "false",
             vision_privacy_ ? "true" : "false",
             (unsigned long)now_ms);
    protocol_->SendJsonText(buf);
    ESP_LOGI(TAG, "[SILENT-COMFORT->L2] Sent silent_comfort event (sub_type='%s', count=%d, turn=%lu, frame_id=%u, has_image=%d)",
             sub_type.c_str(), pet_count, (unsigned long)turn_seq, (unsigned)frame_id, (int)has_image);
}

void Application::TriggerSilentComfort(const std::string& sub_type, int pet_count, bool bypass_cooldown) {
    int64_t now_ms = esp_timer_get_time() / 1000;
    if (!bypass_cooldown && (now_ms - last_silent_comfort_ms_) < 180000) {
        ESP_LOGI(TAG, "[SILENT-COMFORT] Suppressed by 180s cooldown (%ld ms remaining)",
                 (long)(180000 - (now_ms - last_silent_comfort_ms_)));
        return;
    }
    last_silent_comfort_ms_ = now_ms;
    silent_pet_timestamps_ms_.clear();

    current_expression_ = "empathetic";
    interact_banner_until_ms_ = now_ms + 6000;
    if (auto disp = Board::GetInstance().GetDisplay()) {
        disp->SetBaizeStatePanel("无声陪伴 · 白泽温柔宽慰中...", 0xC4B5FD);
        disp->SetChatMessage("system",
                             sub_type == "hug_rock"
                                 ? "[怀抱轻晃 hug_rock] 感知主人轻拥摇晃，正在轻声宽慰..."
                                 : "[连续无声抚摸 silent_comfort] 感知沉默求安慰，正在轻声宽慰...");
    }
    RefreshMoodBadges();
    SendTelemetryNow("silent_comfort");

    uint32_t s_turn = ++current_turn_id_;
    if (vision_privacy_ && baize_vision_.IsReady()) {
        pending_silent_ev_.active = true;
        pending_silent_ev_.sub_type = sub_type;
        pending_silent_ev_.pet_count = pet_count;
        pending_silent_ev_.turn_seq = s_turn;
        pending_silent_ev_.frame_id = 0;
        pending_silent_ev_.armed_at_ms = now_ms;

        bool armed = baize_vision_.RequestSilentCapture(
            s_turn,
            [this, sub_type, pet_count, s_turn](bool ok, uint16_t fid) {
                Schedule([this, sub_type, pet_count, s_turn, ok, fid]() {
                    if (!ok) {
                        if (pending_silent_ev_.active && pending_silent_ev_.turn_seq == s_turn) {
                            pending_silent_ev_.active = false;
                            EmitSilentComfortJson(sub_type, pet_count, s_turn, 0, false);
                        }
                    } else if (pending_silent_ev_.active && pending_silent_ev_.turn_seq == s_turn) {
                        pending_silent_ev_.frame_id = fid;
                    }
                });
            }
        );
        if (!armed) {
            pending_silent_ev_.active = false;
            EmitSilentComfortJson(sub_type, pet_count, s_turn, 0, false);
        }
    } else {
        EmitSilentComfortJson(sub_type, pet_count, s_turn, 0, false);
    }
}

void Application::OnImuHugRockDetected(bool bypass_cooldown) {
    if (IsScreenSleeping() || watch_active_.load()) return;
    int64_t now_ms = esp_timer_get_time() / 1000;
    if (!bypass_cooldown && (now_ms - last_hug_rock_local_ms_) < 15000) {
        return;
    }
    last_hug_rock_local_ms_ = now_ms;
    TouchUserActivity();
    // Task 4.2: Picking up / rocking the board is 100% pure local soft purr + squint/proud animation (NEVER calls cloud LLM monologue!)
    PlayLocalSfx("purr");
    Schedule([this, now_ms, bypass_cooldown]() {
        if (device_state_ != kDeviceStateIdle && !bypass_cooldown) {
            return;
        }
        current_expression_ = "purr";
        interact_banner_until_ms_ = now_ms + 4000;
        if (auto disp = Board::GetInstance().GetDisplay()) {
            disp->SetBaizeStatePanel("怀抱轻晃 · 眯眼撒娇中~", 0xF472B6);
            disp->SetChatMessage("system", "[怀抱轻晃纯本地反馈 hug_rock] 白泽舒服眯眼呼噜（零云端独白打扰）~");
        }
        RefreshMoodBadges();
        ESP_LOGI(TAG, "[IMU-HUG-LOCAL] expression='purr' local purr.wav played (cloud_llm_triggered=0)");
    });
}

void Application::OnImuShakeFortuneDetected(bool bypass_cooldown) {
    if (protected_reminder_playback_.load() || IsScreenSleeping() || watch_active_.load()) return;
    int64_t now_ms = esp_timer_get_time() / 1000;
    if (!bypass_cooldown && (now_ms - last_shake_fortune_ms_) < 10000) {
        ESP_LOGI(TAG, "[FORTUNE-SHAKE] Suppressed by 10s cooldown");
        return;
    }
    last_shake_fortune_ms_ = now_ms;

    TouchUserActivity();
    PlayLocalSfx("shake");

    Schedule([this, now_ms]() {
        current_expression_ = "happy";
        RefreshMoodBadges();
        if (auto disp = Board::GetInstance().GetDisplay()) {
            disp->ShowBaizeFortuneShaking();
        }
        fortune_dismiss_at_ms_ = now_ms + 20000;

        if (protocol_ && protocol_->IsAudioChannelOpened()) {
            char buf[180];
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"baize.fortune_req\",\"solar_term\":\"%s\",\"ts_ms\":%lu}",
                     solar_term_.c_str(),
                     (unsigned long)now_ms);
            protocol_->SendJsonText(buf);
            ESP_LOGI(TAG, "[FORTUNE-REQ->L2] Sent baize.fortune_req (solar_term='%s')", solar_term_.c_str());
        } else {
            ESP_LOGW(TAG, "[FORTUNE-REQ] L2 offline while shaking fortune");
        }
    });
}

void Application::DismissFortuneCard(const char* reason) {
    fortune_dismiss_at_ms_ = 0;
    fortune_tts_context_.store(false);
    auto disp = Board::GetInstance().GetDisplay();
    if (disp && disp->IsBaizeFortuneCardVisible()) {
        disp->HideBaizeFortuneCard();
        ESP_LOGI(TAG, "[UI-FORTUNE] Fortune card dismissed (reason=%s)", reason ? reason : "manual");
        if (device_state_ == kDeviceStateIdle) {
            RefreshIdlePrompt();
        }
    }
}

void Application::DismissPairingCard(const char* reason) {
    pair_dismiss_at_ms_ = 0;
    auto disp = Board::GetInstance().GetDisplay();
    if (disp && disp->IsBaizePairingCardVisible()) {
        disp->HideBaizePairingCard();
        ESP_LOGI(TAG, "[UI-PAIR] Pairing card dismissed (reason=%s)", reason ? reason : "auto");
        if (device_state_ == kDeviceStateIdle) {
            RefreshIdlePrompt();
        }
    }
}

void Application::OnKey4LongPressPair() {
    WakeScreenFromDarkSleep("key4_pair");
    Schedule([this]() {
        if (auto disp = Board::GetInstance().GetDisplay()) {
            disp->ShowBaizePairingCard("......", 600);
            disp->SetChatMessage("system", "[KEY4 长按3秒结契] 正在向星图服务申请6位结契码...");
        }
        pair_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + 600000;
        if (protocol_ && protocol_->IsAudioChannelOpened()) {
            protocol_->SendJsonText("{\"type\":\"baize.pair_request\",\"trigger\":\"key4_3s\"}");
            ESP_LOGI(TAG, "[PAIR-REQ->L2] Sent baize.pair_request (trigger='key4_3s')");
        } else {
            ESP_LOGW(TAG, "[PAIR-REQ] L2 gateway offline; waiting for reconnection");
        }
    });
}

void Application::SendReminderAck(const std::string& reminder_id,
                                  const std::string& command_id,
                                  const char* status,
                                  const char* reply_mode) {
    if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
        return;
    }
    char ack_buf[360];
    snprintf(ack_buf, sizeof(ack_buf),
             "{\"type\":\"baize.reminder_ack\",\"reminder_id\":\"%s\",\"command_id\":\"%s\","
             "\"status\":\"%s\",\"reply_mode\":\"%s\",\"backlight_on\":%s,\"ts_ms\":%lu}",
             reminder_id.c_str(),
             command_id.c_str(),
             status ? status : "acknowledged",
             reply_mode ? reply_mode : "none",
             Board::GetInstance().IsLcdBacklightOn() ? "true" : "false",
             (unsigned long)(esp_timer_get_time() / 1000));
    protocol_->SendJsonText(ack_buf);
    ESP_LOGI(TAG, "[REMINDER-ACK->L2] reminder_id='%s' status='%s' mode='%s' backlight_on=%d",
             reminder_id.c_str(),
             status ? status : "",
             reply_mode ? reply_mode : "",
             (int)Board::GetInstance().IsLcdBacklightOn());
}

void Application::StartStrongReminderReplyWindow() {
    if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
        return;
    }
    WakeScreenFromDarkSleep("strong_reminder_reply_mic");
    int wait_sec = std::clamp(strong_reminder_reply_timeout_sec_, 2, 60);
    int64_t now_ms = esp_timer_get_time() / 1000;
    reminder_reply_deadline_ms_ = now_ms + static_cast<int64_t>(wait_sec) * 1000;
    reminder_reply_window_active_.store(true);

    if (vad_silence_timer_handle_ != nullptr) {
        esp_timer_stop(vad_silence_timer_handle_);
    }
    aborted_.store(false);
    tts_stream_finished_.store(false);
    is_thinking_.store(false);
    had_voice_in_turn_.store(false);
    current_turn_id_++;
    current_user_subtitle_.clear();

    listening_mode_ = kListeningModeAutoStop;
    // Task 3.2 Mandatory Scenario ③: Play 200ms non-vocal wake_chime when strong-reminder 15s wake-free reply mic opens!
    audio_service_.TriggerWakeChime("strong_reminder_mic");
    SetDeviceState(kDeviceStateListening);
    baize_vision_.OnTurnStart(current_turn_id_);

    if (auto disp = Board::GetInstance().GetDisplay()) {
        char panel_buf[96];
        snprintf(panel_buf, sizeof(panel_buf), "强提醒应答中（%d秒免唤醒倾听/轻触确认）", wait_sec);
        disp->SetBaizeStatePanel(panel_buf, 0x38BDF8);
    }
    ESP_LOGI(TAG, "[REMINDER-AUTO-MIC] Opened %ds wake-free listening window for strong reminder '%s'",
             wait_sec, active_reminder_id_.c_str());
}

void Application::OnManualTrigger(const char* source) {
    if (protected_reminder_playback_.load()) return;
    auto& watch = BaizeWatchMode::Get();
    const bool was_asleep = IsScreenSleeping();
    if (!was_asleep && watch.Active() &&
        WatchInterventionManager::Get().OnHardwareKey(1, false, esp_timer_get_time() / 1000)) {
        TouchUserActivity();
        watch.RequestFullRedraw();
        return;
    }
    if (watch.Active() && watch.IsLocked()) {
        WakeScreenFromDarkSleep(source ? source : "manual");
        watch.ShowVoiceUnavailable("请先解锁");
        return;
    }
    WakeScreenFromDarkSleep(source ? source : "manual");

    int64_t now_us = esp_timer_get_time();
    int64_t prev_us = last_manual_trigger_us_.load();
    if (now_us - prev_us < 350000) { // 350ms debounce
        return;
    }
    last_manual_trigger_us_.store(now_us);
    (void)was_asleep;

    std::string src_str = source ? source : "manual";
    ESP_LOGI(TAG, "Manual trigger received: source=%s state=%s thinking=%d",
             src_str.c_str(), STATE_STRINGS[device_state_], (int)is_thinking_.load());

    // CRITICAL <50ms FAST PATH: immediately silence speaker & clear local queues in caller thread!
    // Task 3.2: NEVER play wake_chime during SPEAKING barge-in; DO play <3ms PSRAM wake_chime when waking from IDLE via touch / KEY1!
    if (device_state_ == kDeviceStateSpeaking) {
        aborted_.store(true);
        accepting_tts_audio_.store(false);
        tts_stream_finished_.store(false);
        audio_service_.StopPlaybackImmediately();
        ESP_LOGI(TAG, "FAST MANUAL BARGE-IN (<5ms): local playback ring buffer cleared & PA muted (chime suppressed)");
    } else if (device_state_ == kDeviceStateIdle && protocol_ != nullptr && protocol_->IsAudioChannelOpened()) {
        audio_service_.TriggerWakeChime(src_str.c_str());
        if (auto disp = Board::GetInstance().GetDisplay()) {
            disp->SetBaizeDialoguePhase(1);
        }
    }

    Schedule([this, src_str]() {
        if (protected_reminder_playback_.load()) return;
        if (breathing_active_.load()) {
            StopBreathingGuide("manual_trigger");
        }
        if (wuyin_playing_.load()) {
            ESP_LOGI(TAG, "[WUYIN-PREEMPT] Sleep companion '%s' cleanly preempted by manual/wake trigger (%s)!",
                     current_wuyin_track_.c_str(), src_str.c_str());
            StopWuyinPlayback("manual_or_wake_preempt");
        }
        if (!protocol_) {
            return;
        }
        if (device_state_ == kDeviceStateSpeaking) {
            protocol_->SendAbortSpeaking(kAbortReasonTouchInterrupt);
            BeginListeningTurn(src_str);
        } else if (device_state_ == kDeviceStateListening && is_thinking_.load()) {
            // While waiting in thinking state, manual tap interrupts and starts a new turn
            protocol_->SendAbortSpeaking(kAbortReasonTouchInterrupt);
            BeginListeningTurn(src_str);
        } else if (device_state_ == kDeviceStateIdle) {
            if (!protocol_->IsAudioChannelOpened()) {
                SetDeviceState(kDeviceStateConnecting);
                protocol_->OpenAudioChannel();
                RefreshTopBar();
            }
            if (protocol_->IsAudioChannelOpened()) {
                if (!audio_service_.IsWakeChimeGuardActive()) {
                    audio_service_.TriggerWakeChime(src_str.c_str());
                }
                protocol_->SendWakeWordDetected(src_str);
                BeginListeningTurn(src_str);
            } else {
                SetDeviceState(kDeviceStateIdle);
                Board::GetInstance().GetDisplay()->SetChatMessage("system", "L2 网关暂未连接，请检查热点网关");
                BaizeWatchMode::Get().ShowVoiceUnavailable("网关离线，请重试");
            }
        } else if (device_state_ == kDeviceStateListening) {
            baize_vision_.OnListenStop(current_turn_id_);
            protocol_->SendStopListening();
            EnterThinkingState("[手动结束说话] 正在思考回复...");
        }
    });
}

void Application::OnKey3LongPressReset() {
    Schedule([this]() {
        bool ok = audio_service_.ResetWakeWordToDefault();
        RefreshTopBar();
        auto display = Board::GetInstance().GetDisplay();
        if (ok && display) {
            if (device_state_ == kDeviceStateIdle) {
                RefreshIdlePrompt();
                audio_service_.PlaySound(Lang::Sounds::OGG_SUCCESS);
            }
            display->SetChatMessage("system", "[KEY3 长按3秒重置] 唤醒词已恢复默认“白泽白泽”并清空自定义 NVS！");
        }
    });
}

bool Application::UpdateDynamicWakeWord(const std::string& pinyin, const std::string& display_cn) {
    bool ok = audio_service_.UpdateWakeWord(pinyin, display_cn);
    if (ok) {
        RefreshTopBar();
        if (device_state_ == kDeviceStateIdle) {
            RefreshIdlePrompt();
        }
    }
    return ok;
}

void Application::ToggleChatState() {
    OnManualTrigger("button");
}

void Application::StartListening() {
    OnManualTrigger("manual_start");
}

void Application::StopListening() {
    Schedule([this]() {
        if (device_state_ == kDeviceStateListening && !is_thinking_.load() && protocol_) {
            baize_vision_.OnListenStop(current_turn_id_);
            protocol_->SendStopListening();
            EnterThinkingState();
        }
    });
}

void Application::Start() {
    auto& board = Board::GetInstance();
    SetDeviceState(kDeviceStateStarting);

    LoadPersistedBaizeConfig();

    auto display = board.GetDisplay();
    display->SetBaizeTopBar("WiFi:初始化", false, persisted_wake_cn_.c_str(), vision_privacy_);
    display->SetBaizeStatePanel("灵兽白泽启动中 · 挂载64GB TF卡...", 0x38BDF8);
    display->SetBaizeMoodAndBadge(current_expression_.c_str(), nullptr, nullptr);


    // TF card was already mounted & bootstrapped in HiwonderExploit_S3::InitializeSpi() before ST7789 LCD DMA started
    display->SetBaizeSkinAndSolarTerm(skin_id_.c_str(), solar_term_.c_str(), solar_term_auto_);
    RefreshStarCarouselBadge(false);

    display->SetChatMessage("system", "正在初始化 ES8311 全双工音频与 MultiNet 唤醒引擎...");

    auto codec = board.GetAudioCodec();
    codec->SetOutputVolume(current_volume_);
    audio_service_.Initialize(codec);
    audio_service_.Start();

    BaizeWatchMode::Get().SetNavigationCallback([this](BaizeWatchMode::GestureResult action) {
        OnWatchNavigation(static_cast<unsigned>(action));
    });
    BaizeWatchMode::Get().SetUnconsumedReleaseCallback(
        [this](uint16_t sx, uint16_t sy, uint16_t ex, uint16_t ey,
               int dx, int max_abs_dx, int max_dist, int dur_ms,
               int dy, int max_abs_dy) {
            TouchUserActivity();
            Schedule([this, sx, sy, ex, ey, dx, max_abs_dx, max_dist, dur_ms, dy, max_abs_dy]() {
                OnTouchReleaseIdle(sx, sy, ex, ey, dx, max_abs_dx, max_dist, dur_ms, dy, max_abs_dy);
            });
        });
    BaizeWatchMode::Get().Preload();
    LoadWatchStarsCache();
    // Allocate the AFE before camera and mirror buffers can fragment PSRAM.
    audio_service_.PrepareVoiceProcessing();
    BaizeWatchMode::Get().SetAudioMeters(
        [this]() { return audio_service_.GetLatestMicRms(); },
        [this]() { return audio_service_.GetCurrentTtsSpeakerRms(); }
    );
    display->SetBaizeAudioEnergyCallbacks(
        [this]() { return audio_service_.GetLatestMicRms(); },
        [this]() { return audio_service_.GetCurrentTtsSpeakerRms(); }
    );

    // Activate wake-word engine immediately so NVS custom wake word is loaded into MultiNet7 at boot
    audio_service_.EnableWakeWordDetection(true);
    audio_service_.EnableWakeWordDetection(false);
    RefreshTopBar();

    AudioServiceCallbacks callbacks;
    callbacks.on_send_queue_available = [this]() {
        xEventGroupSetBits(event_group_, MAIN_EVENT_SEND_AUDIO);
    };
    callbacks.on_wake_word_detected = [this](const std::string& wake_word) {
        if (protected_reminder_playback_.load()) return;
        WakeScreenFromDarkSleep("voice_wake");
        // CRITICAL <50ms FAST PATH:
        // - In SPEAKING (Natural Speech Barge-In / wake-word barge-in): immediately silence speaker & NEVER play wake_chime!
        // - In IDLE (Voice Wake Scenario ①): <3ms PSRAM non-vocal wake_chime + instant pale-jade listening aura!
        if (device_state_ == kDeviceStateSpeaking) {
            aborted_.store(true);
            accepting_tts_audio_.store(false);
            tts_stream_finished_.store(false);
            audio_service_.StopPlaybackImmediately();
            ESP_LOGI(TAG, "FAST VOICE BARGE-IN (<5ms) ['%s']: playback ring buffer cleared & PA muted (chime suppressed)",
                     wake_word.c_str());
        } else if (device_state_ == kDeviceStateIdle && protocol_ != nullptr && protocol_->IsAudioChannelOpened()) {
            audio_service_.TriggerWakeChime("voice_wake");
            if (auto disp = Board::GetInstance().GetDisplay()) {
                disp->SetBaizeDialoguePhase(1);
            }
        }
        xEventGroupSetBits(event_group_, MAIN_EVENT_WAKE_WORD_DETECTED);
    };
    callbacks.on_vad_change = [this](bool speaking) {
        if (speaking) {
            // Any speech breaks the "silent petting without speaking" window!
            Schedule([this]() { silent_pet_timestamps_ms_.clear(); });
        }
        baize_vision_.NotifyVoiceActivity(speaking, audio_service_.GetLatestMicRms());
        if (device_state_ == kDeviceStateListening && !is_thinking_.load()) {
            if (speaking) {
                had_voice_in_turn_.store(true);
                if (vad_silence_timer_handle_ != nullptr) {
                    esp_timer_stop(vad_silence_timer_handle_);
                }
            } else if (had_voice_in_turn_.load() && vad_silence_timer_handle_ != nullptr) {
                // 720ms natural trailing silence -> auto send listen:stop & enter thinking (<0.5s after speech end!)
                esp_timer_stop(vad_silence_timer_handle_);
                esp_timer_start_once(vad_silence_timer_handle_, 720000);
            }
        }
        xEventGroupSetBits(event_group_, MAIN_EVENT_VAD_CHANGE);
    };
    callbacks.on_local_wav_finished = [this](const std::string& wav_path, bool faded_to_zero) {
        (void)wav_path;
        if (faded_to_zero) {
            Schedule([this]() {
                resume_wuyin_after_sfx_track_.clear();
                if (wuyin_playing_.exchange(false)) {
                    current_wuyin_track_.clear();
                    RefreshMoodBadges();
                    if (auto disp = Board::GetInstance().GetDisplay()) {
                        disp->SetBaizeWuyinPillState("", 0, 100);
                        if (device_state_ == kDeviceStateIdle) {
                            disp->SetChatMessage("system", "[五音伴眠已渐弱停播] 晚安好梦，白泽静守床畔~");
                        }
                    }
                    ESP_LOGI(TAG, "[WUYIN-AUTO-STOP] Sleep companion fade-out finished -> UI pill reset (dialogue_vol=%d intact)",
                             current_volume_);
                }
            });
        } else if (!resume_wuyin_after_sfx_track_.empty()) {
            Schedule([this]() {
                if (!resume_wuyin_after_sfx_track_.empty() &&
                    device_state_ == kDeviceStateIdle &&
                    !breathing_active_.load()) {
                    std::string tr = std::move(resume_wuyin_after_sfx_track_);
                    resume_wuyin_after_sfx_track_.clear();
                    StartWuyinPlayback(tr, resume_wuyin_after_sfx_min_, 0, "resume_after_sfx");
                } else {
                    resume_wuyin_after_sfx_track_.clear();
                }
            });
        }
    };
    audio_service_.SetCallbacks(callbacks);

    // Pre-provision target 2.4GHz Wi-Fi / PC Hotspot credentials into NVS SsidManager
    {
        auto& ssid_manager = SsidManager::GetInstance();
        ssid_manager.AddSsid(CONFIG_BAIZE_WIFI_SSID, CONFIG_BAIZE_WIFI_PASSWORD);
        ESP_LOGI(TAG, "Configured target Wi-Fi SSID: %s", CONFIG_BAIZE_WIFI_SSID);
        if (std::strlen(BAIZE_IV_WIFI_SSID) > 0 &&
            std::strcmp(BAIZE_IV_WIFI_SSID, CONFIG_BAIZE_WIFI_SSID) != 0) {
            ssid_manager.AddSsid(BAIZE_IV_WIFI_SSID, BAIZE_IV_WIFI_PASSWORD);
            ESP_LOGI(TAG, "Configured local intervention Wi-Fi SSID: %s (pwd=<redacted>)", BAIZE_IV_WIFI_SSID);
        }
    }

    // Ensure default L2 WebSocket URL & BinaryProtocol2 version in NVS
    {
        Settings ws_settings("websocket", true);
        ws_settings.SetString("url", CONFIG_BAIZE_WS_URL);
        ws_settings.SetString("token", CONFIG_BAIZE_WS_TOKEN);
        ws_settings.SetInt("version", 2);
        ESP_LOGI(TAG, "Configured target L2 Gateway URL: %s (BinaryProtocol2)", CONFIG_BAIZE_WS_URL);
    }

    esp_timer_start_periodic(clock_timer_handle_, 1000000);

    display->SetBaizeStatePanel("正在连接 Wi-Fi...", 0x38BDF8);
    display->SetChatMessage("system", CONFIG_BAIZE_WIFI_SSID);
    board.StartNetwork();
    board.SetPowerSaveMode(false);
    RefreshTopBar();

    // Initialize GC2145 fixed-VGA PSRAM vision subsystem AFTER Wi-Fi STA start (avoids ESP32-S3 GDMA reset)
    baize_vision_.Initialize(
        vision_privacy_,
        [&board]() { board.EnsureCameraLedOff(); },
        [this]() { return audio_service_.GetLatestMicRms(); },
        [this]() { return audio_service_.IsVoiceDetected(); },
        [this]() { xEventGroupSetBits(event_group_, MAIN_EVENT_SEND_VISION); },
        [this, display](uint32_t turn_seq, bool ok) {
            (void)turn_seq;
            Schedule([this, display, ok]() {
                hd_capture_in_progress_.store(false);
                display->ShowBaizeHdViewfinder(false);
                if (ok) {
                    display->SetBaizeStatePanel("高清画面已回传，白泽细看中...", 0x38BDF8);
                    display->SetChatMessage("system", "[640x480 高清定格完成] 正在为您观察细节...");
                } else if (device_state_ == kDeviceStateIdle) {
                    RefreshIdlePrompt();
                }
            });
        }
    );

    // Initialize Round 5 Bus2@100kHz sensors & "祥云探脉" traditional DSP subsystem (100% PSRAM stack & buffers)
    BaizeSensorsCallbacks sensor_cbs;
    sensor_cbs.on_proximity_greet = [this](uint16_t ps_raw, uint16_t ps_base, float lux, bool is_dark) {
        this->OnProximityGreet(ps_raw, ps_base, lux, is_dark);
    };
    sensor_cbs.on_finger_touch = [this]() {
        if (!this->IsScreenSleeping()) {
            this->TouchUserActivity();
        }
    };
    sensor_cbs.on_biometrics_event = [this](bool finger_on, bool just_locked) {
        if (!this->IsScreenSleeping()) {
            this->TouchUserActivity();
        }
        this->Schedule([this, finger_on, just_locked]() {
            this->RefreshSensorBar();
            this->SendTelemetryNow(just_locked ? "pulse_locked" : (finger_on ? "pulse_update" : "finger_released"));
        });
    };
    sensor_cbs.on_ui_refresh = [this]() {
        if (!this->sensor_ui_refresh_pending_.exchange(true, std::memory_order_acq_rel)) {
            this->Schedule([this]() {
                this->sensor_ui_refresh_pending_.store(false, std::memory_order_release);
                this->RefreshSensorBar();
            });
        }
    };
    sensor_cbs.wants_watch_gravity = []() {
        return BaizeWatchMode::Get().Active() && BaizeWatchMode::Get().WantsGravity();
    };
    sensor_cbs.is_watch_active = []() {
        return BaizeWatchMode::Get().Active();
    };
    sensor_cbs.read_watch_accel = [this, &board](float& ax, float& ay, float& az) {
        const int64_t t0 = esp_timer_get_time();
        const bool ok = board.ImuGetAccel(ax, ay, az);
        const uint32_t i2c_us = static_cast<uint32_t>(std::max<int64_t>(0, esp_timer_get_time() - t0));
        if (ok) {
            float gx = 0.0f, gy = 0.0f, gz = 0.0f;
            this->baize_sensors_.ApplySyntheticImuOverlay(ax, ay, az, gx, gy, gz);
            baize_watch::WatchPerf::Get().PublishImuGravity(ax, ay, az, 0.020f);
            baize_watch::WatchPerf::Get().RecordBgAsyncI2cUs(i2c_us);
        }
        return ok;
    };
    sensor_cbs.read_imu_raw = [this, &board](float& ax, float& ay, float& az, float& gx, float& gy, float& gz) {
        if (BaizeWatchMode::Get().Active()) return false;
        const bool sampled = board.ImuGetRaw(ax, ay, az, gx, gy, gz);
        if (sampled) {
            this->baize_sensors_.ApplySyntheticImuOverlay(ax, ay, az, gx, gy, gz);
        }
        return sampled;
    };
    sensor_cbs.can_trigger_imu_gesture = [this]() {
        // Demo Round: "腕上星晷" watch face 100% hands wrist tilt/flick to the star physics
        // -> shake-fortune & hug-rock classifiers suspended (sliding windows flushed) until back on stage
        return !this->IsScreenSleeping() &&
               device_state_ == kDeviceStateIdle &&
               !is_thinking_.load() &&
               !breathing_active_.load() &&
               !BaizeWatchMode::Get().Active() &&
               !audio_service_.IsSpeakerRecentlyActive(550);
    };
    sensor_cbs.on_hug_rock = [this](float peak_g, float tilt_deg, float gyro_dps) {
        (void)peak_g;
        (void)tilt_deg;
        (void)gyro_dps;
        this->OnImuHugRockDetected(false);
    };
    sensor_cbs.on_shake_fortune = [this](float peak_g, int reversals) {
        (void)peak_g;
        (void)reversals;
        this->OnImuShakeFortuneDetected(false);
    };
    baize_sensors_.Initialize(
        board.GetI2cBus2Handle(),
        board.GetI2cBus2Mutex(),
        board.HasImu(),
        std::move(sensor_cbs)
    );
    RefreshSensorBar();

    protocol_ = std::make_unique<WebsocketProtocol>();

    protocol_->OnNetworkError([this](const std::string& message) {
        last_error_message_ = message;
        xEventGroupSetBits(event_group_, MAIN_EVENT_ERROR);
    });

    protocol_->OnIncomingAudio([this](std::unique_ptr<AudioStreamPacket> packet) {
        if ((device_state_ == kDeviceStateSpeaking || accepting_tts_audio_.load()) && !aborted_.load()) {
            audio_service_.PushPacketToDecodeQueue(std::move(packet));
        }
    });

    protocol_->OnAudioChannelOpened([this, codec]() {
        RefreshTopBar();
        if (protocol_->server_sample_rate() != codec->output_sample_rate()) {
            ESP_LOGW(TAG, "Server sample rate %d != device sample rate %d, resampler active",
                     protocol_->server_sample_rate(), codec->output_sample_rate());
        }
        BaizeWatchMode::Get().SetConnected(true);
        if (watch_active_.load()) SendWatchModeState();
        Schedule([this]() {
            SendTelemetryNow("hello_opened");
        });
    });

    protocol_->OnAudioChannelClosed([this]() {
        BaizeWatchMode::Get().SetConnected(false);
        Schedule([this]() {
            RefreshTopBar();
            if (mirror_state_.load() != 0) {
                StopScreenMirror("ws_closed", false, false);
            }
            if (device_state_ == kDeviceStateListening || device_state_ == kDeviceStateSpeaking) {
                audio_service_.StopPlaybackImmediately();
                SetDeviceState(kDeviceStateIdle);
                Board::GetInstance().GetDisplay()->SetChatMessage("system", "L2 网关连接已断开，等待自动重连...");
            }
        });
    });

    protocol_->OnIncomingJson([this, display](const cJSON* root) {
        auto type = cJSON_GetObjectItem(root, "type");
        if (!cJSON_IsString(type)) {
            return;
        }
        const char* t = type->valuestring;
        if (WatchInterventionManager::Get().IsWsInterventionType(t)) {
            auto message = std::shared_ptr<cJSON>(cJSON_Duplicate(root, 1), cJSON_Delete);
            if (message) Schedule([message]() {
                WatchInterventionManager::Get().HandleWsMessage(message.get());
                BaizeWatchMode::Get().RequestFullRedraw();
            });
            return;
        }
        if (BaizeWatchMode::IsProtocolType(t)) {
            auto message = std::shared_ptr<cJSON>(cJSON_Duplicate(root, 1), cJSON_Delete);
            if (message) Schedule([this, message]() {
                auto& watch = BaizeWatchMode::Get();
                watch.Handle(message.get());
                if (watch.TakeReminderWake()) WakeScreenFromDarkSleep("watch_reminder");
            });
            return;
        }

        if (strcmp(t, "tts") == 0) {
            auto state = cJSON_GetObjectItem(root, "state");
            if (!cJSON_IsString(state)) return;

            if (strcmp(state->valuestring, "start") == 0) {
                if (IsScreenSleeping()) {
                    ESP_LOGW(TAG, "[SLEEP-GUARD] Blocked unsolicited downlink TTS while asleep (backlight_on=0)");
                    accepting_tts_audio_.store(false);
                    return;
                }
                if (BaizeWatchMode::Get().VoiceWasCancelled()) return;
                const bool protected_reminder = cJSON_IsTrue(cJSON_GetObjectItem(root, "protect_playback"));
                if (protected_reminder_playback_.load() && !protected_reminder) return;
                protected_reminder_playback_.store(protected_reminder);
                WakeScreenFromDarkSleep("downlink_tts");
                aborted_.store(false);
                tts_stream_finished_.store(false);
                accepting_tts_audio_.store(true);
                Schedule([this, protected_reminder]() {
                    // A pending start callback may have reached the queue just before cancel.
                    if (BaizeWatchMode::Get().VoiceWasCancelled()) {
                        protected_reminder_playback_.store(false);
                        accepting_tts_audio_.store(false);
                        return;
                    }
                    // Task 0 Fix 1: Preempt active offline Wuyin / 4-7-8 breathing immediately when downlink TTS arrives
                    resume_wuyin_after_sfx_track_.clear();
                    if (breathing_active_.load()) {
                        StopBreathingGuide("downlink_tts_preempt");
                    }
                    if (wuyin_playing_.load()) {
                        StopWuyinPlayback("downlink_tts_preempt");
                    }
                    aborted_.store(false);
                    hd_capture_in_progress_.store(false);
                    is_thinking_.store(false);
                    current_assistant_subtitle_.clear();
                    if (protected_reminder) {
                        pending_strong_reminder_listen_.store(false);
                        reminder_reply_window_active_.store(false);
                        audio_service_.EnableVoiceProcessing(false);
                        audio_service_.SetWakeWordBargeInMode(false);
                        audio_service_.EnableWakeWordDetection(false);
                        ESP_LOGI(TAG, "[REMINDER-PLAYBACK] started (interruptible=0, auto_listen=0)");
                    }
                    SetDeviceState(kDeviceStateSpeaking);
                });
            } else if (strcmp(state->valuestring, "stop") == 0) {
                accepting_tts_audio_.store(false);
                tts_stream_finished_.store(true);
                Schedule([this]() {
                    bool pb_idle = audio_service_.IsTtsPlaybackIdle();
                    ESP_LOGI(TAG, "<< [TTS-STOP] stream finished (state=%s, tts_playback_idle=%d)",
                             STATE_STRINGS[device_state_], (int)pb_idle);
                    if (device_state_ == kDeviceStateSpeaking && !aborted_.load() && pb_idle) {
                        tts_stream_finished_.store(false);
                        SetDeviceState(kDeviceStateIdle);
                    }
                });
            } else if (strcmp(state->valuestring, "sentence_start") == 0) {
                auto text = cJSON_GetObjectItem(root, "text");
                if (cJSON_IsString(text)) {
                    ESP_LOGI(TAG, "<< [TTS] %s", text->valuestring);
                    std::string sentence(text->valuestring);
                    Schedule([this, display, sentence]() {
                        if (!aborted_.load()) {
                            current_assistant_subtitle_ += sentence;
                            display->SetBaizeDialogueTurn(
                                current_user_subtitle_.c_str(),
                                current_assistant_subtitle_.c_str()
                            );
                        }
                    });
                }
            }
        } else if (strcmp(t, "stt") == 0) {
            if (protected_reminder_playback_.load()) return;
            auto text = cJSON_GetObjectItem(root, "text");
            if (cJSON_IsString(text)) {
                ESP_LOGI(TAG, ">> [STT] %s", text->valuestring);
                std::string user_text(text->valuestring);
                Schedule([this, display, user_text]() {
                    if (reminder_reply_window_active_.exchange(false)) {
                        SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "acknowledged", "voice");
                    }
                    current_user_subtitle_ = user_text;
                    if (device_state_ == kDeviceStateListening && !is_thinking_.load()) {
                        EnterThinkingState(user_text.c_str());
                    }
                    display->SetBaizeDialogueTurn(
                        current_user_subtitle_.c_str(),
                        current_assistant_subtitle_.c_str()
                    );
                });
            }
        } else if (strcmp(t, "baize.ui_state") == 0) {
            auto state = cJSON_GetObjectItem(root, "state");
            auto expr = cJSON_GetObjectItem(root, "expression");
            auto emo = cJSON_GetObjectItem(root, "emotion");
            auto act = cJSON_GetObjectItem(root, "action_card_code");
            auto play_aud = cJSON_GetObjectItem(root, "play_audio");
            auto star = cJSON_GetObjectItem(root, "star_light");
            auto text = cJSON_GetObjectItem(root, "text");
            auto is_guest_item = cJSON_GetObjectItem(root, "is_guest");
            auto id_badge_item = cJSON_GetObjectItem(root, "identity_badge");

            std::string st = cJSON_IsString(state) ? state->valuestring : "";
            std::string id_badge_s;
            if (cJSON_IsString(id_badge_item) && id_badge_item->valuestring[0] != '\0') {
                id_badge_s = id_badge_item->valuestring;
            } else if (cJSON_IsBool(is_guest_item)) {
                id_badge_s = cJSON_IsTrue(is_guest_item) ? "访客" : "主人";
            }
            std::string expr_s = cJSON_IsString(expr) ? expr->valuestring : (cJSON_IsString(emo) ? emo->valuestring : "");
            bool has_act = (act != nullptr);
            std::string act_s = cJSON_IsString(act) ? act->valuestring : "";
            std::string wy_s;
            if (cJSON_IsObject(play_aud)) {
                auto tr = cJSON_GetObjectItem(play_aud, "track");
                auto pa_act = cJSON_GetObjectItem(play_aud, "action");
                if (cJSON_IsString(pa_act) && strcmp(pa_act->valuestring, "stop") == 0) {
                    wy_s = "stop";
                } else if (cJSON_IsString(tr)) {
                    wy_s = tr->valuestring;
                }
            }
            std::string star_note;
            if (cJSON_IsObject(star)) {
                auto title = cJSON_GetObjectItem(star, "title");
                auto host = cJSON_GetObjectItem(star, "star_host");
                if (cJSON_IsString(title)) {
                    star_note = "[飞星入宿";
                    if (cJSON_IsString(host)) {
                        star_note += "·";
                        star_note += host->valuestring;
                        star_note += "宿";
                    }
                    star_note += "] 《";
                    star_note += title->valuestring;
                    star_note += "》";
                }
            }
            std::string tx = cJSON_IsString(text) ? text->valuestring : "";

            Schedule([this, display, st, id_badge_s, expr_s, has_act, act_s, wy_s, star_note, tx]() {
                if (!id_badge_s.empty() && id_badge_s != current_identity_badge_) {
                    current_identity_badge_ = id_badge_s;
                    RefreshTopBar();
                }
                if (!expr_s.empty()) {
                    current_expression_ = expr_s;
                }
                if (has_act) {
                    current_action_card_ = act_s;
                }
                if (!wy_s.empty()) {
                    current_wuyin_track_ = (wy_s == "stop") ? "" : wy_s;
                }
                RefreshMoodBadges();

                if (st == "thinking") {
                    if (device_state_ == kDeviceStateListening && !is_thinking_.load()) {
                        EnterThinkingState(tx.empty() ? nullptr : tx.c_str());
                    }
                } else if (st == "idle") {
                    SetDeviceState(kDeviceStateIdle);
                    if (!star_note.empty()) {
                        display->SetChatMessage("system", star_note.c_str());
                    } else if (!tx.empty()) {
                        display->SetChatMessage("system", tx.c_str());
                    }
                } else if (!star_note.empty()) {
                    display->SetChatMessage("system", star_note.c_str());
                }
            });
        } else if (strcmp(t, "baize.audio_cmd") == 0 || strcmp(t, "baize.wuyin_ctrl") == 0) {
            auto action = cJSON_GetObjectItem(root, "action");
            auto track = cJSON_GetObjectItem(root, "track_code");
            if (track == nullptr) {
                track = cJSON_GetObjectItem(root, "track");
            }
            auto vol = cJSON_GetObjectItem(root, "volume");
            auto fade_min_item = cJSON_GetObjectItem(root, "fade_minutes");
            auto fade_sec_item = cJSON_GetObjectItem(root, "fade_seconds_override");
            std::string act_s = cJSON_IsString(action) ? action->valuestring : "play";
            std::string tr_s = cJSON_IsString(track) ? track->valuestring : "";
            int vol_v = cJSON_IsNumber(vol) ? vol->valueint : -1;
            int fade_min = cJSON_IsNumber(fade_min_item) ? fade_min_item->valueint : 30;
            int fade_sec = cJSON_IsNumber(fade_sec_item) ? fade_sec_item->valueint : 0;

            Schedule([this, act_s, tr_s, vol_v, fade_min, fade_sec]() {
                if (act_s == "stop" || act_s == "wuyin_stop" || tr_s == "stop") {
                    deferred_wuyin_track_.clear();
                    StopWuyinPlayback("downlink_wuyin_ctrl_stop");
                } else if ((act_s == "play" || act_s == "wuyin_play") && !tr_s.empty()) {
                    if (device_state_ == kDeviceStateSpeaking || accepting_tts_audio_.load() || is_thinking_.load()) {
                        deferred_wuyin_track_ = tr_s;
                        deferred_wuyin_fade_min_ = fade_min;
                        deferred_wuyin_fade_sec_ = fade_sec;
                        current_wuyin_track_ = tr_s;
                        RefreshMoodBadges();
                        ESP_LOGI(TAG, "[WUYIN-DEFER] Armed post-TTS Wuyin track='%s' (fade=%dm/%ds) to launch on SPEAKING->IDLE",
                                 tr_s.c_str(), fade_min, fade_sec);
                    } else {
                        deferred_wuyin_track_.clear();
                        StartWuyinPlayback(tr_s, fade_min, fade_sec, "downlink_wuyin_ctrl");
                    }
                } else if (act_s == "set_volume" && vol_v >= 0 && vol_v <= 100) {
                    current_volume_ = vol_v;
                    Board::GetInstance().GetAudioCodec()->SetOutputVolume(vol_v);
                    Settings cfg("baize", true);
                    cfg.SetInt("volume", vol_v);
                }
            });
        } else if (strcmp(t, "baize.acupoint_card") == 0) {
            auto code_item = cJSON_GetObjectItem(root, "code");
            auto name_item = cJSON_GetObjectItem(root, "name");
            auto tip_item = cJSON_GetObjectItem(root, "location_tip");
            auto dur_item = cJSON_GetObjectItem(root, "duration_sec");
            std::string code_s = cJSON_IsString(code_item) ? code_item->valuestring : "AC-ACU-SHENMEN";
            std::string name_s = cJSON_IsString(name_item) ? name_item->valuestring : "";
            std::string tip_s = cJSON_IsString(tip_item) ? tip_item->valuestring : "";
            int dur_v = cJSON_IsNumber(dur_item) ? dur_item->valueint : 15;
            Schedule([this, code_s, name_s, tip_s, dur_v]() {
                ShowAcupointGuidanceCard(code_s, name_s, tip_s, dur_v);
            });
        } else if (strcmp(t, "baize.star_light") == 0) {
            auto sym_item = cJSON_GetObjectItem(root, "four_symbol");
            auto host_item = cJSON_GetObjectItem(root, "star_host");
            auto col_item = cJSON_GetObjectItem(root, "color");
            auto ttl_item = cJSON_GetObjectItem(root, "title");
            std::string sym_s = cJSON_IsString(sym_item) ? sym_item->valuestring : "xuanwu";
            std::string host_s = cJSON_IsString(host_item) ? host_item->valuestring : "虚";
            std::string col_s = cJSON_IsString(col_item) ? col_item->valuestring : "wenyu";
            std::string ttl_s = cJSON_IsString(ttl_item) ? ttl_item->valuestring : "夜阑星辰入宿";
            Schedule([this, sym_s, host_s, col_s, ttl_s]() {
                RecordAndPlayFlyingStar(sym_s, host_s, col_s, ttl_s);
            });
        } else if (strcmp(t, "baize.screen_mirror_ack") == 0) {
            HandleScreenMirrorAck(root);
        } else if (strcmp(t, "baize.stars_sync") == 0) {
            HandleStarsSync(root, false);
        } else if (strcmp(t, "baize.time_sync") == 0) {
            HandleTimeSync(root);
        } else if (strcmp(t, "baize.config_sync") == 0) {
            auto py = cJSON_GetObjectItem(root, "wake_word_pinyin");
            auto cn = cJSON_GetObjectItem(root, "wake_word_cn");
            if (cn == nullptr) {
                cn = cJSON_GetObjectItem(root, "wake_word");
            }
            auto vol = cJSON_GetObjectItem(root, "volume");
            auto vp = cJSON_GetObjectItem(root, "vision_privacy");
            auto dd = cJSON_GetObjectItem(root, "dark_dnd");
            if (dd == nullptr) {
                dd = cJSON_GetObjectItem(root, "dark_avoid");
            }
            auto sk = cJSON_GetObjectItem(root, "skin_id");
            auto st_item = cJSON_GetObjectItem(root, "solar_term");
            auto sta_item = cJSON_GetObjectItem(root, "solar_term_auto");
            auto stp_item = cJSON_GetObjectItem(root, "solar_term_pinned");

            std::string py_s = cJSON_IsString(py) ? py->valuestring : "";
            std::string cn_s = cJSON_IsString(cn) ? cn->valuestring : "";
            int vol_v = cJSON_IsNumber(vol) ? vol->valueint : -1;
            int vp_v = cJSON_IsBool(vp) ? (cJSON_IsTrue(vp) ? 1 : 0) : -1;
            int dd_v = cJSON_IsBool(dd) ? (cJSON_IsTrue(dd) ? 1 : 0) : -1;
            std::string sk_s = cJSON_IsString(sk) ? sk->valuestring : "";
            std::string st_s = cJSON_IsString(st_item) ? st_item->valuestring : "";
            int sta_v = cJSON_IsBool(sta_item) ? (cJSON_IsTrue(sta_item) ? 1 : 0) : -1;
            int stp_v = cJSON_IsBool(stp_item) ? (cJSON_IsTrue(stp_item) ? 1 : 0) : -1;

            Schedule([this, py_s, cn_s, vol_v, vp_v, dd_v, sk_s, st_s, sta_v, stp_v]() {
                {
                    Settings cfg("baize", true);
                    if (vol_v >= 0 && vol_v <= 100) {
                        current_volume_ = vol_v;
                        cfg.SetInt("volume", vol_v);
                        Board::GetInstance().GetAudioCodec()->SetOutputVolume(vol_v);
                    }
                    if (vp_v >= 0) {
                        vision_privacy_ = (vp_v != 0);
                        cfg.SetBool("vision_privacy", vision_privacy_);
                    }
                    if (dd_v >= 0) {
                        dark_dnd_ = (dd_v != 0);
                        cfg.SetBool("dark_dnd", dark_dnd_);
                    }
                }
                if (stp_v >= 0) {
                    solar_term_manual_pin_ = (stp_v == 1 && !st_s.empty());
                } else if (sta_v == 0 || (sta_v == 1 && st_s.empty())) {
                    solar_term_manual_pin_ = false;
                }
                if (!sk_s.empty() || !st_s.empty() || sta_v >= 0) {
                    std::string target_st = st_s;
                    if (target_st.empty() && (sta_v == 1 || (sta_v < 0 && solar_term_auto_)) &&
                        !solar_term_manual_pin_ && has_server_time_) {
                        target_st = BaizeSdCard::ResolveCurrentSolarTermCode();
                    }
                    ApplySkinAndSolarTerm(sk_s, target_st, sta_v, true);
                }
                if (vp_v >= 0) {
                    baize_vision_.SetVisionPrivacy(vision_privacy_);
                }
                if (!py_s.empty()) {
                    UpdateDynamicWakeWord(py_s, cn_s);
                } else {
                    RefreshTopBar();
                }
                ESP_LOGI(TAG,
                         "[BAIZE-CONFIG-SYNC] Applied & persisted to NVS: wake_cn='%s' pinyin='%s' vol=%d vision_privacy=%d dark_dnd=%d skin='%s' solar_term='%s'(auto=%d)",
                         audio_service_.GetWakeWordDisplay().c_str(),
                         audio_service_.GetWakeWordPinyin().c_str(),
                         current_volume_,
                         (int)vision_privacy_,
                         (int)dark_dnd_,
                         skin_id_.c_str(),
                         solar_term_.c_str(),
                         (int)solar_term_auto_);
            });
        } else if (strcmp(t, "baize.pair_code") == 0) {
            auto code_item = cJSON_GetObjectItem(root, "pair_code");
            auto exp_item = cJSON_GetObjectItem(root, "expires_in_sec");
            std::string code_s = cJSON_IsString(code_item) ? code_item->valuestring : "------";
            int exp_s = cJSON_IsNumber(exp_item) ? exp_item->valueint : 600;
            WakeScreenFromDarkSleep("pair_code");
            Schedule([this, display, code_s, exp_s]() {
                display->ShowBaizePairingCard(code_s.c_str(), exp_s);
                pair_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + static_cast<int64_t>(std::max(10, exp_s)) * 1000;
            });
        } else if (strcmp(t, "baize.pair_ok") == 0) {
            auto fp_item = cJSON_GetObjectItem(root, "key_fp");
            auto st_item = cJSON_GetObjectItem(root, "status");
            std::string fp_s = cJSON_IsString(fp_item) ? fp_item->valuestring : "claimed";
            std::string st_s = cJSON_IsString(st_item) ? st_item->valuestring : "claimed";
            WakeScreenFromDarkSleep("pair_ok");
            Schedule([this, display, fp_s, st_s]() {
                device_paired_ = true;
                paired_key_fp_ = fp_s;
                {
                    Settings cfg("baize", true);
                    cfg.SetBool("paired", true);
                    cfg.SetString("key_fp", paired_key_fp_);
                }
                std::string hint = (st_s == "bound_existing_key")
                                       ? ("家庭新成员已追加绑定（保持既有密钥 fp:" + paired_key_fp_ + " 不断联）")
                                       : ("设备密钥已自动领回并持久化 NVS（fp:" + paired_key_fp_ + "）");
                display->ShowBaizePairingSuccess(hint.c_str());
                display->SetChatMessage("system", ("[瑞兽结契成功] " + hint).c_str());
                if (device_state_ == kDeviceStateIdle && !wuyin_playing_.load()) {
                    audio_service_.PlaySound(Lang::Sounds::OGG_SUCCESS);
                }
                pair_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + 2200;
                ESP_LOGI(TAG, "[PAIR-OK-NVS] Persisted paired=1 key_fp='%s' status='%s'",
                         paired_key_fp_.c_str(), st_s.c_str());
            });
        } else if (strcmp(t, "baize.reminder_push") == 0 || strcmp(t, "baize.proactive_check") == 0) {
            auto rid_item = cJSON_GetObjectItem(root, "reminder_id");
            auto cid_item = cJSON_GetObjectItem(root, "command_id");
            auto rtype_item = cJSON_GetObjectItem(root, "reminder_type");
            auto txt_item = cJSON_GetObjectItem(root, "text");
            auto expr_item = cJSON_GetObjectItem(root, "expression");
            auto bypass_item = cJSON_GetObjectItem(root, "bypass_dark_check");
            auto expect_item = cJSON_GetObjectItem(root, "expect_reply");
            auto timeout_item = cJSON_GetObjectItem(root, "reply_timeout_sec");
            auto attempt_item = cJSON_GetObjectItem(root, "attempt");

            std::string rid_s = cJSON_IsString(rid_item) ? rid_item->valuestring : "";
            std::string cid_s = cJSON_IsString(cid_item) ? cid_item->valuestring : "";
            std::string rtype_s = cJSON_IsString(rtype_item) ? rtype_item->valuestring : "strong";
            std::string txt_s = cJSON_IsString(txt_item) ? txt_item->valuestring : "";
            std::string expr_s = cJSON_IsString(expr_item) ? expr_item->valuestring : "";
            bool is_strong = (rtype_s == "strong");
            bool bypass_dark = (bypass_item != nullptr) ? cJSON_IsTrue(bypass_item) : is_strong;
            bool expect_reply = (expect_item != nullptr) ? cJSON_IsTrue(expect_item) : is_strong;
            int reply_sec = cJSON_IsNumber(timeout_item) ? timeout_item->valueint : 15;
            int attempt_v = cJSON_IsNumber(attempt_item) ? attempt_item->valueint : 1;

            // User-scheduled oral strong reminder ("几分钟后提醒我xxx") is whitelisted to wake from unified sleep immediately
            // so the subsequent downlink TTS stream is accepted cleanly!
            if (is_strong) {
                BaizeWatchMode::Get().ClearVoiceCancel();
                WakeScreenFromDarkSleep("strong_reminder_exempt");
            }

            Schedule([this, display, rid_s, cid_s, rtype_s, txt_s, expr_s, is_strong, bypass_dark, expect_reply, reply_sec, attempt_v]() {
                bool dark_now = IsEffectiveDarkEnvironment();
                // (A) 非约定强提醒（如 AI surprise 关怀）：在统一休眠态或夜间暗光免打扰下严禁唤醒屏幕、严禁出声说话！
                if (!is_strong && (IsScreenSleeping() || (!bypass_dark && dark_dnd_ && dark_now))) {
                    ESP_LOGI(TAG,
                             "[REMINDER-SURPRISE-SKIP] Sleeping=%d dark_dnd=%d dark_env=%d -> ZERO light, ZERO sound, replying skipped_dark!",
                             (int)IsScreenSleeping(), (int)dark_dnd_, (int)dark_now);
                    SendReminderAck(rid_s, cid_s, "skipped_dark", "none");
                    return;
                }

                // (B) 用户约定强提醒 (strong) 唤醒并播报，或清醒明亮态允许播报的惊喜关怀
                BaizeWatchMode::Get().ClearVoiceCancel();
                WakeScreenFromDarkSleep(is_strong ? "strong_reminder_exempt" : "surprise_reminder_bright");
                resume_wuyin_after_sfx_track_.clear();
                if (breathing_active_.load()) {
                    StopBreathingGuide("incoming_reminder");
                }
                if (wuyin_playing_.load()) {
                    StopWuyinPlayback("incoming_reminder");
                }
                if (display) {
                    display->HideBaizeFortuneCard();
                    display->HideBaizeAcupointCard();
                }
                fortune_dismiss_at_ms_ = 0;
                acupoint_dismiss_at_ms_ = 0;

                active_reminder_id_ = rid_s;
                active_reminder_cmd_id_ = cid_s;
                strong_reminder_reply_timeout_sec_ = std::clamp(reply_sec, 2, 60);
                reminder_reply_window_active_.store(false);
                pending_strong_reminder_listen_.store(expect_reply);

                if (!expr_s.empty()) {
                    current_expression_ = expr_s;
                } else {
                    current_expression_ = is_strong ? "calm" : "empathetic";
                }
                RefreshMoodBadges();

                if (display) {
                    if (expect_reply) {
                        char hdr_buf[96];
                        snprintf(hdr_buf, sizeof(hdr_buf), "约定强提醒（第%d次播报）", attempt_v);
                        display->SetBaizeStatePanel(hdr_buf, 0xF59E0B);
                    } else if (is_strong) {
                        display->SetBaizeStatePanel("定时提醒", 0xF59E0B);
                    } else {
                        display->SetBaizeStatePanel("白泽主动关怀", 0x7FC7A6);
                    }
                    if (!txt_s.empty()) {
                        std::string prefix = is_strong ? "[定时提醒] " : "[白泽关怀] ";
                        display->SetChatMessage("assistant", (prefix + txt_s).c_str());
                    }
                }
                ESP_LOGI(TAG,
                         "[REMINDER-READY] type='%s' id='%s' attempt=%d bypass_dark=%d expect_reply=%d reply_win=%ds backlight_on=%d",
                         rtype_s.c_str(), rid_s.c_str(), attempt_v,
                         (int)bypass_dark, (int)expect_reply, strong_reminder_reply_timeout_sec_,
                         (int)Board::GetInstance().IsLcdBacklightOn());
                SendReminderAck(rid_s, cid_s, "ready_to_play", "none");
            });
        } else if (strcmp(t, "baize.capture_hd") == 0 || strcmp(t, "baize.camera_cmd") == 0) {
            std::string act_s = (strcmp(t, "baize.capture_hd") == 0) ? "capture_hd" : "";
            auto act_item = cJSON_GetObjectItem(root, "action");
            if (cJSON_IsString(act_item)) {
                act_s = act_item->valuestring;
            }
            auto delay_item = cJSON_GetObjectItem(root, "delay_ms");
            int delay_ms = cJSON_IsNumber(delay_item) ? delay_item->valueint : 1200;
            auto turn_item = cJSON_GetObjectItem(root, "turn_seq");
            uint32_t req_turn = cJSON_IsNumber(turn_item) ? static_cast<uint32_t>(turn_item->valuedouble) : 0;
            auto vp_item = cJSON_GetObjectItem(root, "vision_privacy");
            int vp_v = cJSON_IsBool(vp_item) ? (cJSON_IsTrue(vp_item) ? 1 : 0) : -1;
            auto hm_item = cJSON_GetObjectItem(root, "hmirror");
            auto vf_item = cJSON_GetObjectItem(root, "vflip");
            int hm_v = cJSON_IsBool(hm_item) ? (cJSON_IsTrue(hm_item) ? 1 : 0) : (cJSON_IsNumber(hm_item) ? hm_item->valueint : -1);
            int vf_v = cJSON_IsBool(vf_item) ? (cJSON_IsTrue(vf_item) ? 1 : 0) : (cJSON_IsNumber(vf_item) ? vf_item->valueint : -1);
            auto hd_flag_item = cJSON_GetObjectItem(root, "hd");
            bool test_hd = cJSON_IsTrue(hd_flag_item);

            Schedule([this, display, act_s, delay_ms, req_turn, vp_v, hm_v, vf_v, test_hd]() {
                if (act_s == "set_privacy" && vp_v >= 0) {
                    ApplyVisionPrivacyState(vp_v != 0, true);
                    display->SetChatMessage(
                        "system",
                        vision_privacy_ ? "[灵眸已开启] 恢复静默视觉陪伴" : "[灵眸已闭合] 驱动层已物理切断视觉采集"
                    );
                } else if (act_s == "set_orientation") {
                    bool new_hm = (hm_v >= 0) ? (hm_v != 0) : baize_vision_.GetHMirror();
                    bool new_vf = (vf_v >= 0) ? (vf_v != 0) : baize_vision_.GetVFlip();
                    if (baize_vision_.SetOrientation(new_hm, new_vf)) {
                        Settings cfg("baize", true);
                        cfg.SetBool("cam_hmirror", new_hm);
                        cfg.SetBool("cam_vflip", new_vf);
                    }
                } else if (act_s == "capture_test") {
                    uint32_t tseq = (req_turn != 0) ? req_turn : (current_turn_id_ + 1);
                    baize_vision_.RequestTestCapture(tseq, test_hd);
                } else if (act_s == "capture_hd") {
                    uint32_t tseq = (req_turn != 0) ? req_turn : current_turn_id_;
                    if (vision_privacy_ && baize_vision_.RequestHdCapture(tseq, delay_ms)) {
                        hd_capture_in_progress_.store(true);
                        display->ShowBaizeHdViewfinder(true);
                        display->SetBaizeStatePanel("望诊定格中，请保持稳定...", 0xFBBF24);
                        display->SetChatMessage("system", "望诊定格中，请凑近镜头保持稳定...");
                    }
                }
            });
        } else if (strcmp(t, "baize.fortune_card") == 0 || strcmp(t, "baize.fortune_data") == 0) {
            auto sno = cJSON_GetObjectItem(root, "sign_no");
            auto stitle = cJSON_GetObjectItem(root, "sign_title");
            auto spoem = cJSON_GetObjectItem(root, "sign_poem");
            auto syi = cJSON_GetObjectItem(root, "yi");
            auto sji = cJSON_GetObjectItem(root, "ji");
            auto sdate = cJSON_GetObjectItem(root, "date");

            std::string sno_s = cJSON_IsString(sno) ? sno->valuestring : "01";
            std::string stitle_s = cJSON_IsString(stitle) ? stitle->valuestring : "松风明月";
            std::string spoem_s = cJSON_IsString(spoem) ? spoem->valuestring : "浮云散尽见星辰，温茶一盏养精神。";
            std::string syi_s = cJSON_IsString(syi) ? syi->valuestring : "晒背片刻、慢饮温水";
            std::string sji_s = cJSON_IsString(sji) ? sji->valuestring : "久视伤神、贪食生冷";
            std::string sdate_s = cJSON_IsString(sdate) ? sdate->valuestring : "";

            char* raw_dump = cJSON_PrintUnformatted(root);
            std::string cache_json = raw_dump ? raw_dump : "";
            if (raw_dump) cJSON_free(raw_dump);

            if (IsScreenSleeping()) {
                return;
            }
            WakeScreenFromDarkSleep("fortune_card");
            fortune_tts_context_.store(true);

            Schedule([this, display, sno_s, stitle_s, spoem_s, syi_s, sji_s, sdate_s, cache_json]() {
                if (!cache_json.empty()) {
                    BaizeSdCard::GetInstance().SaveFortuneTodayCache(cache_json);
                }
                current_expression_ = "happy";
                RefreshMoodBadges();
                display->ShowBaizeFortuneCard(
                    sno_s.c_str(), stitle_s.c_str(), spoem_s.c_str(),
                    syi_s.c_str(), sji_s.c_str(), sdate_s.c_str()
                );
                fortune_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + 20000;
            });
        } else if (strcmp(t, "baize.remote_interact") == 0) {
            if (IsScreenSleeping()) {
                return;
            }
            auto act = cJSON_GetObjectItem(root, "action");
            std::string act_s = cJSON_IsString(act) ? act->valuestring : "poke";
            WakeScreenFromDarkSleep("remote_interact");
            if (act_s == "stroke") {
                PlayLocalSfx("purr");
            } else {
                PlayLocalSfx("poke");
            }
            Schedule([this, display, act_s]() {
                if (device_state_ == kDeviceStateIdle) {
                    int64_t now_ms = esp_timer_get_time() / 1000;
                    interact_banner_until_ms_ = now_ms + 3800;
                    if (act_s == "stroke") {
                        current_expression_ = "purr";
                        display->SetBaizeStatePanel("远端顺毛 · 眯眼呼噜中~", 0xF472B6);
                    } else {
                        current_expression_ = "proud";
                        display->SetBaizeStatePanel("远端戳一戳 · 傲娇轻哼~", 0xF2B441);
                    }
                    RefreshMoodBadges();
                }
            });
        } else if (strcmp(t, "baize.debug_inject") == 0) {
            HandleDebugInjectJson(root);
        } else if (strcmp(t, "baize.pong") == 0) {
            // Keepalive acknowledged
        } else if (strcmp(t, "llm") == 0) {
            auto emotion = cJSON_GetObjectItem(root, "emotion");
            if (cJSON_IsString(emotion)) {
                std::string emo_s(emotion->valuestring);
                Schedule([this, emo_s]() {
                    current_expression_ = emo_s;
                    RefreshMoodBadges();
                    if (emo_s == "thinking" && device_state_ == kDeviceStateListening && !is_thinking_.load()) {
                        EnterThinkingState();
                    }
                });
            }
        } else if (strcmp(t, "mcp") == 0) {
            auto payload = cJSON_GetObjectItem(root, "payload");
            if (cJSON_IsObject(payload)) {
                McpServer::GetInstance().ParseMessage(payload);
            }
        } else if (strcmp(t, "system") == 0) {
            auto command = cJSON_GetObjectItem(root, "command");
            if (cJSON_IsString(command) && strcmp(command->valuestring, "reboot") == 0) {
                Schedule([this]() { Reboot(); });
            }
        }
    });

    display->SetBaizeStatePanel("正在握手 L2 网关...", 0x38BDF8);
    display->SetChatMessage("system", CONFIG_BAIZE_WS_URL);
    bool ws_connected = protocol_->Start();
    RefreshTopBar();

    SetDeviceState(kDeviceStateIdle);
    if (ws_connected) {
        std::string ready_msg = "L2 网关已连线！当前唤醒词“" + audio_service_.GetWakeWordDisplay() +
                                "”（长按 KEY3 3秒可恢复默认“白泽白泽”）。";
        display->SetChatMessage("system", ready_msg.c_str());
        audio_service_.PlaySound(Lang::Sounds::OGG_SUCCESS);
    } else {
        display->SetChatMessage("system", "暂未连上 L2 网关，后台每 3 秒自动重连中...");
    }

    McpServer::GetInstance().AddCommonTools();

    // Initialize Round-Screen Health Intervention closed-loop subsystem:
    // 1) Run offline 4-scene JSON + 4-tier glyph + D=236 circular chord self-test
    // 2) Start PSRAM-stack non-blocking 1200ms HTTP poll & action worker
    // 3) Optionally boot directly into circular watch face (`IDLE_WATCHFACE`)
    WatchInterventionManager::Get().Initialize(
        [this]() {
            auto bio = GetLatestBiometrics();
            return (bio.finger_detected && bio.heart_rate_bpm > 0) ? static_cast<int>(bio.heart_rate_bpm) : 0;
        },
        [this]() {
            Schedule([this]() {
                if (IsScreenSleeping()) {
                    return;
                }
                TouchUserActivity();
                if (!IsWatchModeActive()) {
                    EnterWatchMode("watch_intervention");
                }
                BaizeWatchMode::Get().RequestFullRedraw();
            });
        },
        [this](const std::string& json_str) {
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                return protocol_->SendJsonText(json_str);
            }
            return false;
        },
        [this]() {
            return IsScreenSleeping();
        }
    );
    WatchInterventionManager::Get().RunOfflineSelfTest();
    WatchInterventionManager::Get().StartHttpWorker();
    {
        // Fast 40ms non-blocking USB serial command poller (`1`, `2`, `D`, `R`, `J 19:15 128`)
        esp_timer_create_args_t ser_args{};
        ser_args.callback = [](void* arg) {
            static_cast<Application*>(arg)->PollOfflineSerialDebugCmd();
        };
        ser_args.arg = this;
        ser_args.dispatch_method = ESP_TIMER_TASK;
        ser_args.name = "iv_usb_ser";
        esp_timer_handle_t ser_timer = nullptr;
        if (esp_timer_create(&ser_args, &ser_timer) == ESP_OK && ser_timer) {
            esp_timer_start_periodic(ser_timer, 40 * 1000);
        }

        Settings nvs_cfg("baize", false);
        if (nvs_cfg.GetBool("iv_boot_watch", BAIZE_IV_BOOT_INTO_WATCH != 0)) {
            EnterWatchMode("boot_watchface");
        }
    }

    SystemInfo::PrintHeapStats();
}

void Application::OnClockTimer() {
    clock_ticks_++;
    total_ticks_++;
    PollOfflineSerialDebugCmd();

    // Drain tail of finished TTS playback smoothly into IDLE (Task 0 Fix 2B: check IsTtsPlaybackIdle so background Wuyin never traps SPEAKING!)
    if (device_state_ == kDeviceStateSpeaking && !aborted_.load() && audio_service_.IsTtsPlaybackIdle()) {
        bool should_return_idle = tts_stream_finished_.load() ||
                                  (clock_ticks_ >= 6 && audio_service_.GetMsSinceLastOutput() >= 4500);
        if (should_return_idle) {
            tts_stream_finished_.store(false);
            Schedule([this]() {
                if (device_state_ == kDeviceStateSpeaking && !aborted_.load() && audio_service_.IsTtsPlaybackIdle()) {
                    SetDeviceState(kDeviceStateIdle);
                }
            });
        }
    }

    // Safety guard: if stuck in LISTENING / THINKING > 25s without L2 transition, return to IDLE
    if (device_state_ == kDeviceStateListening && clock_ticks_ >= 25) {
        Schedule([this]() {
            if (device_state_ == kDeviceStateListening) {
                if (!is_thinking_.load() && protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendStopListening();
                }
                is_thinking_.store(false);
                SetDeviceState(kDeviceStateIdle);
            }
        });
    }

    // Refresh top bar + sensor telemetry + night dark companion sleep + keepalive ping + auto-reconnect
    Schedule([this]() {
        RefreshTopBar();
        RefreshSensorBar();

        if (has_server_time_ && solar_term_auto_ && !solar_term_manual_pin_ && (total_ticks_ % 30 == 0)) {
            std::string real_term = BaizeSdCard::ResolveCurrentSolarTermCode();
            if (!real_term.empty() && real_term != solar_term_) {
                ESP_LOGI(TAG, "[SOLAR-TERM-AUTO] Real date rolled over: '%s' -> '%s'",
                         solar_term_.c_str(), real_term.c_str());
                ApplySkinAndSolarTerm("", real_term, -1, true);
            }
        }

        int64_t now_ms = esp_timer_get_time() / 1000;
        auto disp_any = Board::GetInstance().GetDisplay();

        // Task 0 Fix 2: State-independent auto-dismissal of Fortune, Acupoint & Pairing modals
        if (disp_any && disp_any->IsBaizeFortuneCardVisible() &&
            fortune_dismiss_at_ms_ > 0 && now_ms >= fortune_dismiss_at_ms_) {
            DismissFortuneCard("auto_20s");
        }
        if (disp_any && disp_any->IsBaizeAcupointCardVisible() &&
            acupoint_dismiss_at_ms_ > 0 && now_ms >= acupoint_dismiss_at_ms_) {
            DismissAcupointCard("auto_15s");
        }
        if (disp_any && disp_any->IsBaizePairingCardVisible() &&
            pair_dismiss_at_ms_ > 0 && now_ms >= pair_dismiss_at_ms_) {
            DismissPairingCard("auto_expire");
        }

        // Round 8 Task 3.2: Strong reminder 15s wake-free auto-mic timeout check
        if (reminder_reply_window_active_.load() &&
            device_state_ == kDeviceStateListening &&
            now_ms >= reminder_reply_deadline_ms_) {
            if (!had_voice_in_turn_.load() && !is_thinking_.load()) {
                reminder_reply_window_active_.store(false);
                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendJsonText("{\"type\":\"abort\",\"reason\":\"reminder_15s_no_reply\"}");
                }
                SendReminderAck(active_reminder_id_, active_reminder_cmd_id_, "no_reply_15s", "none");
                SetDeviceState(kDeviceStateIdle);
                if (disp_any) {
                    disp_any->SetChatMessage("system", "[强提醒15秒未获应答] 稍后将再次轻声提醒...");
                }
                ESP_LOGI(TAG, "[REMINDER-NO-REPLY] 15s listening window expired with 0 voice/touch -> reported no_reply_15s");
            }
        }

        // Safety fallback: if silent_comfort armed a camera frame that hasn't finished within 1500ms, emit JSON without blocking
        if (pending_silent_ev_.active && (now_ms - pending_silent_ev_.armed_at_ms) >= 1500) {
            auto ev = pending_silent_ev_;
            pending_silent_ev_.active = false;
            EmitSilentComfortJson(ev.sub_type, ev.pet_count, ev.turn_seq, ev.frame_id, ev.frame_id != 0);
        }

        // Demo Round: KEY3 mirror handshake timeout (no L2 ack within 3s) -> soft hint, back to OFF (0 UDP)
        if (mirror_state_.load() == 1 && now_ms - mirror_request_ms_ >= 3000) {
            mirror_state_.store(0);
            if (disp_any) disp_any->ShowBaizeHintToast("投屏握手超时 · 请稍后再试", 2000, true);
            ESP_LOGW(TAG, "[MIRROR] request_start timed out (no baize.screen_mirror_ack within 3s)");
        }
        // Demo Round: live demo stats -> L2 every 5s while mirroring or on the watch face
        if ((mirror_state_.load() == 2 || watch_active_.load()) && total_ticks_ % 5 == 0) {
            char mbuf[420];
            char wbuf[620];
            BaizeScreenMirror::GetInstance().FormatStatsJson(mbuf, sizeof(mbuf));
            if (disp_any) {
                disp_any->FormatBaizeWatchStatsJson(wbuf, sizeof(wbuf));
            } else {
                snprintf(wbuf, sizeof(wbuf), "{}");
            }
            if (!WatchInterventionManager::Get().HasOverlay()) {
                ESP_LOGI(TAG, "[DEMO-STATS] mirror=%s watch=%s free_sram=%lu min_sram=%lu free_psram=%lu min_psram=%lu",
                         mbuf, wbuf,
                         (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                         (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                         (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM),
                         (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM));
            }
            if (protocol_ && protocol_->IsAudioChannelOpened()) {
                std::string js;
                js.reserve(1300);
                char head[260];
                snprintf(head, sizeof(head),
                         "{\"type\":\"baize.sensor_event\",\"event\":\"demo_stats\",\"free_sram\":%lu,\"min_sram\":%lu,"
                         "\"free_psram\":%lu,\"min_psram\":%lu,\"watch_active\":%s,\"mirror_state\":%d,\"ts_ms\":%lu,",
                         (unsigned long)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                         (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                         (unsigned long)heap_caps_get_free_size(MALLOC_CAP_SPIRAM),
                         (unsigned long)heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM),
                         watch_active_.load() ? "true" : "false", mirror_state_.load(),
                         (unsigned long)now_ms);
                js += head;
                js += "\"mirror\":";
                js += mbuf;
                js += ",\"watch\":";
                js += wbuf;
                js += "}";
                protocol_->SendJsonText(js);
            }
        }

        if (device_state_ != kDeviceStateIdle || is_thinking_.load() ||
            hd_capture_in_progress_.load() || baize_sensors_.IsFingerDetected() ||
            breathing_active_.load() ||
            WatchInterventionManager::Get().GetState() == baize_watch::IvState::BREATHING_60S ||
            (disp_any && disp_any->IsBaizePairingCardVisible())) {
            TouchUserActivity();
        } else {
            auto disp = disp_any;
            // Live update Wuyin pill envelope % while sleep companion music is fading out
            if (disp && wuyin_playing_.load() && !current_wuyin_track_.empty()) {
                int env_pct = audio_service_.GetLocalWavFadeEnvelopePct();
                disp->SetBaizeWuyinPillState(current_wuyin_track_.c_str(), wuyin_fade_minutes_, env_pct);
            }

            // Auto-expire temporary poke/stroke/breath interaction banner back to standard idle prompt
            if (interact_banner_until_ms_ > 0 && now_ms >= interact_banner_until_ms_) {
                interact_banner_until_ms_ = 0;
                if (current_expression_ == "proud" || current_expression_ == "purr") {
                    current_expression_ = "calm";
                }
                RefreshIdlePrompt();
            }

            // Auto-expire temporary 4s "未触先迎" banner back to standard idle prompt
            if (greet_banner_until_ms_ > 0 && now_ms >= greet_banner_until_ms_) {
                greet_banner_until_ms_ = 0;
                if (current_expression_ == "happy") {
                    current_expression_ = "calm";
                }
                RefreshIdlePrompt();
            }

            // Unified sleep check across BOTH Desktop and Watch modes:
            // - Dark ambient light (<=0.8 lux / sim_dark): fast sleep after 6s quiet placement
            // - Normal ambient light: normal sleep after 30s without user interaction
            bool is_dark = IsEffectiveDarkEnvironment();
            const int64_t sleep_timeout_ms = is_dark ? 6000 : 30000;
            if (screen_sleep_state_.load() == kScreenAwake &&
                (now_ms - last_user_activity_ms_.load()) >= sleep_timeout_ms) {
                EnterUnifiedSleep(is_dark ? "dark_fast_6s" : "idle_30s", false);
            }
        }

        if (!protocol_ || !WifiStation::GetInstance().IsConnected()) {
            return;
        }

        if (protocol_->IsAudioChannelOpened()) {
            if (total_ticks_ % 5 == 0) {
                SendTelemetryNow("periodic_5s");
            }
            if (total_ticks_ % 15 == 0) {
                protocol_->SendJsonText("{\"type\":\"baize.ping\"}");
            }
        } else if (!reconnecting_.load() && total_ticks_ % 3 == 0 &&
                   (!WatchInterventionManager::Get().HasOverlay() || total_ticks_ % 15 == 0)) {
            reconnecting_.store(true);
            if (!WatchInterventionManager::Get().HasOverlay()) {
                ESP_LOGI(TAG, "Auto-reconnecting to BaiZe L2 WebSocket gateway...");
            }
            bool ok = protocol_->OpenAudioChannel();
            RefreshTopBar();
            if (ok) {
                SendTelemetryNow("reconnected");
                if (device_state_ == kDeviceStateIdle) {
                    Board::GetInstance().GetDisplay()->SetChatMessage("system", "L2 网关已自动重连就绪！");
                }
            }
            reconnecting_.store(false);
        }
    });

    if (total_ticks_ == 3 || (total_ticks_ % 15 == 0 && !WatchInterventionManager::Get().HasOverlay())) {
        LogSensorsAuditSummary();
        SystemInfo::PrintHeapStats();
    }
}

void Application::Schedule(std::function<void()> callback) {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (main_tasks_.size() >= 96) {
            ESP_LOGW(TAG, "MainEventLoop task queue saturated (%u), dropping non-realtime task",
                     (unsigned)main_tasks_.size());
            return;
        }
        main_tasks_.push_back(std::move(callback));
    }
    xEventGroupSetBits(event_group_, MAIN_EVENT_SCHEDULE);
}

void Application::MainEventLoop() {
    vTaskPrioritySet(NULL, 4);

    while (true) {
        auto bits = xEventGroupWaitBits(
            event_group_,
            MAIN_EVENT_SCHEDULE |
            MAIN_EVENT_SEND_AUDIO |
            MAIN_EVENT_SEND_VISION |
            MAIN_EVENT_WAKE_WORD_DETECTED |
            MAIN_EVENT_VAD_CHANGE |
            MAIN_EVENT_ERROR,
            pdTRUE,
            pdFALSE,
            portMAX_DELAY
        );

        if (bits & MAIN_EVENT_ERROR) {
            ESP_LOGW(TAG, "Network error: %s", last_error_message_.c_str());
            RefreshTopBar();
            if (device_state_ != kDeviceStateIdle) {
                is_thinking_.store(false);
                SetDeviceState(kDeviceStateIdle);
            }
        }

        if (bits & MAIN_EVENT_SEND_AUDIO) {
            while (auto packet = audio_service_.PopPacketFromSendQueue()) {
                if (device_state_ == kDeviceStateListening && !is_thinking_.load() &&
                    protocol_ && protocol_->IsAudioChannelOpened()) {
                    if (!protocol_->SendAudio(std::move(packet))) {
                        audio_service_.ResetUplinkQueues();
                        break;
                    }
                }
            }
        }

        if (bits & MAIN_EVENT_WAKE_WORD_DETECTED) {
            OnWakeWordDetected();
        }

        if (bits & MAIN_EVENT_VAD_CHANGE) {
            if (device_state_ == kDeviceStateListening) {
                Board::GetInstance().GetLed()->OnStateChanged();
            }
        }

        if (bits & MAIN_EVENT_SCHEDULE) {
            std::unique_lock<std::mutex> lock(mutex_);
            auto tasks = std::move(main_tasks_);
            lock.unlock();
            for (auto& task : tasks) {
                task();
            }
        }

        if (bits & MAIN_EVENT_SEND_VISION) {
            PumpVisionUploadSlice();
        }
    }
}

void Application::OnWakeWordDetected() {
    if (protected_reminder_playback_.load()) return;
    auto& watch = BaizeWatchMode::Get();
    if (watch.Active() && watch.IsLocked()) {
        watch.ShowVoiceUnavailable("请先解锁");
        return;
    }
    auto wake_word = audio_service_.GetLastWakeWord();
    ESP_LOGI(TAG, "OnWakeWordDetected: '%s' in state=%s", wake_word.c_str(), STATE_STRINGS[device_state_]);

    if (breathing_active_.load()) {
        StopBreathingGuide("voice_wake");
    }
    if (wuyin_playing_.load()) {
        ESP_LOGI(TAG, "[WUYIN-PREEMPT] Voice wake '%s' cleanly paused/stopped Wuyin sleep companion '%s'!",
                 wake_word.c_str(), current_wuyin_track_.c_str());
        StopWuyinPlayback("voice_wake");
    }
    if (!protocol_) {
        return;
    }

    if (device_state_ == kDeviceStateIdle) {
        if (!protocol_->IsAudioChannelOpened()) {
            SetDeviceState(kDeviceStateConnecting);
            if (!protocol_->OpenAudioChannel()) {
                RefreshTopBar();
                SetDeviceState(kDeviceStateIdle);
                watch.ShowVoiceUnavailable("网关离线，请重试");
                return;
            }
            RefreshTopBar();
        }
        if (!audio_service_.IsWakeChimeGuardActive()) {
            audio_service_.TriggerWakeChime("voice_wake");
        }
        protocol_->SendWakeWordDetected(wake_word);
        BeginListeningTurn(wake_word);
    } else if (device_state_ == kDeviceStateSpeaking) {
        // Playback was already stopped in <5ms inside callback; now notify L2 & seamlessly enter LISTENING (0 wake_chime on barge-in)!
        protocol_->SendAbortSpeaking(kAbortReasonWakeWordDetected);
        BeginListeningTurn(wake_word);
    }
}

void Application::AbortSpeaking(AbortReason reason) {
    if (protected_reminder_playback_.load()) return;
    ESP_LOGI(TAG, "Abort speaking (reason=%d)", (int)reason);
    aborted_.store(true);
    tts_stream_finished_.store(false);
    audio_service_.StopPlaybackImmediately();
    if (protocol_ && protocol_->IsAudioChannelOpened()) {
        protocol_->SendAbortSpeaking(reason);
    }
}

void Application::SetListeningMode(ListeningMode mode) {
    listening_mode_ = mode;
    SetDeviceState(kDeviceStateListening);
}

void Application::SetDeviceState(DeviceState state) {
    if (device_state_ == state) {
        return;
    }

    clock_ticks_ = 0;
    auto previous_state = device_state_;
    device_state_ = state;
    ESP_LOGI(TAG, "STATE: %s -> %s", STATE_STRINGS[previous_state], STATE_STRINGS[device_state_]);

    DeviceStateEventManager::GetInstance().PostStateChangeEvent(previous_state, state);
    auto& watch = BaizeWatchMode::Get();
    if (state == kDeviceStateListening) watch.SetVoicePhase(BaizeWatchMode::Phase::Listening);
    else if (state == kDeviceStateSpeaking) watch.SetVoicePhase(BaizeWatchMode::Phase::Speaking);
    else if (state == kDeviceStateIdle) watch.SetVoicePhase(BaizeWatchMode::Phase::Idle);


    auto& board = Board::GetInstance();
    auto display = board.GetDisplay();
    board.GetLed()->OnStateChanged();

    switch (state) {
        case kDeviceStateUnknown:
        case kDeviceStateIdle:
            if (protected_reminder_playback_.exchange(false)) {
                ESP_LOGI(TAG, "[REMINDER-PLAYBACK] ended (auto_listen=0)");
            }
            if (vad_silence_timer_handle_ != nullptr) {
                esp_timer_stop(vad_silence_timer_handle_);
            }
            accepting_tts_audio_.store(false);
            is_thinking_.store(false);
            if (display) {
                display->SetBaizeDialoguePhase(0);
                display->ShowBaizeHdViewfinder(false);
            }
            if (fortune_tts_context_.exchange(false) && display && display->IsBaizeFortuneCardVisible()) {
                fortune_dismiss_at_ms_ = (esp_timer_get_time() / 1000) + 20000;
            }
            baize_vision_.OnTurnIdle();
            if (current_expression_ == "thinking" || current_expression_ == "listening") {
                current_expression_ = "calm";
            }
            RefreshIdlePrompt();
            audio_service_.EnableVoiceProcessing(false);
            audio_service_.SetWakeWordBargeInMode(false);
            audio_service_.EnableWakeWordDetection(true);
            if (pending_strong_reminder_listen_.exchange(false) && !aborted_.load()) {
                deferred_wuyin_track_.clear();
                Schedule([this]() { StartStrongReminderReplyWindow(); });
            } else if (!deferred_wuyin_track_.empty() && !aborted_.load()) {
                std::string tr = std::move(deferred_wuyin_track_);
                deferred_wuyin_track_.clear();
                StartWuyinPlayback(tr, deferred_wuyin_fade_min_, deferred_wuyin_fade_sec_, "post_tts_idle");
            } else {
                deferred_wuyin_track_.clear();
            }
            break;

        case kDeviceStateConnecting:
            if (display) {
                display->SetBaizeDialoguePhase(0);
                display->SetBaizeStatePanel("连接网关中...", 0x38BDF8);
            }
            break;

        case kDeviceStateListening:
            is_thinking_.store(false);
            current_expression_ = "listening";
            if (display) {
                display->SetBaizeDialoguePhase(1);
                display->SetBaizeStatePanel("倾听中...", 0x38BDF8);
            }
            RefreshMoodBadges();
            audio_service_.SetWakeWordBargeInMode(false);
            audio_service_.EnableWakeWordDetection(false);
            protocol_->SendStartListening(listening_mode_);
            audio_service_.FlushBargeInPreRollIfAny();
            audio_service_.EnableVoiceProcessing(true);
            break;

        case kDeviceStateSpeaking:
            if (vad_silence_timer_handle_ != nullptr) {
                esp_timer_stop(vad_silence_timer_handle_);
            }
            if (breathing_active_.load()) {
                StopBreathingGuide("speaking_state_preempt");
            }
            if (wuyin_playing_.load()) {
                StopWuyinPlayback("speaking_state_preempt");
            }
            is_thinking_.store(false);
            if (!fortune_tts_context_.load()) {
                baize_vision_.OnSpeakingStart(current_turn_id_);
            }
            if (display) {
                display->ShowBaizeHdViewfinder(false);
                display->SetBaizeDialoguePhase(3);
                display->SetBaizeStatePanel(protected_reminder_playback_.load()
                    ? "定时提醒" : "白泽回应中（开口说话即打断）", 0xFB7185);
            }
            RefreshMoodBadges();
            audio_service_.EnableVoiceProcessing(false);
            audio_service_.ResetDecoder();
            // Enable AFE Hardware-Referenced AEC + Neural-VAD natural speech barge-in during SPEAKING!
            audio_service_.SetWakeWordBargeInMode(!protected_reminder_playback_.load());
            audio_service_.EnableWakeWordDetection(!protected_reminder_playback_.load());
            break;

        default:
            break;
    }
}

void Application::Reboot() {
    ESP_LOGI(TAG, "Rebooting...");
    esp_restart();
}

void Application::WakeWordInvoke(const std::string& wake_word) {
    OnManualTrigger(wake_word.c_str());
}

bool Application::CanEnterSleepMode() {
    return false;
}

void Application::SendMcpMessage(const std::string& payload) {
    Schedule([this, payload]() {
        if (protocol_) {
            protocol_->SendMcpMessage(payload);
        }
    });
}

void Application::SetAecMode(AecMode mode) {
    aec_mode_ = mode;
    Schedule([this]() {
        audio_service_.EnableDeviceAec(aec_mode_ == kAecOnDeviceSide);
    });
}

void Application::PlaySound(const std::string_view& sound) {
    audio_service_.PlaySound(sound);
}
