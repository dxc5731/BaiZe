#include "baize_watch_mode.h"
#include "application.h"
#include "board.h"
#include "display.h"

#include <esp_log.h>
#include <nvs.h>


using baize_watch::BaizeWatchMode;

namespace {
void PersistWatchFace(int face) {
    nvs_handle_t handle;
    esp_err_t err = nvs_open("baize", NVS_READWRITE, &handle);
    if (err == ESP_OK) {
        int32_t existing = -1;
        if (nvs_get_i32(handle, "watch_face", &existing) == ESP_OK && existing == face) {
            nvs_close(handle);
            return;
        }
        err = nvs_set_i32(handle, "watch_face", face);
        if (err == ESP_OK) err = nvs_commit(handle);
        nvs_close(handle);
    }
    if (err != ESP_OK) ESP_LOGW("BaizeWatch", "Cannot save watch face: %s", esp_err_to_name(err));
}
}  // namespace

void Application::SendWatchModeState() {
    auto& watch = BaizeWatchMode::Get();
    if (!protocol_ || !protocol_->IsAudioChannelOpened()) {
        watch.SetConnected(false);
        return;
    }
    const char* mode = watch.Active()
        ? watch.IsLocked() ? R"({"type":"baize.watch_mode","active":true,"locked":true})"
                           : R"({"type":"baize.watch_mode","active":true,"locked":false})"
        : R"({"type":"baize.watch_mode","active":false})";
    protocol_->SendJsonText(mode);
}

void Application::OnKey4ShortPressWatch() {
    if (IsWatchModeActive()) Schedule([this]() { ExitWatchMode("key4"); });
    else EnterWatchMode("key4");
}

void Application::EnterWatchMode(const char* source) {
    const std::string trigger = source ? source : "watch";
    Schedule([this, trigger]() {
        auto& watch = BaizeWatchMode::Get();
        if (IsWatchModeActive() || device_state_ != kDeviceStateIdle || is_thinking_.load() || breathing_active_.load()) {
            if (trigger == "swipe_transition") watch.SetActive(IsWatchModeActive());
            return;
        }
        auto* display = Board::GetInstance().GetDisplay();
        if (!display || display->IsBaizePairingCardVisible() || display->IsBaizeFortuneCardVisible() ||
            display->IsBaizeAcupointCardVisible()) {
            if (trigger == "swipe_transition") watch.SetActive(false);
            return;
        }
        if ((trigger == "key4" || trigger == "swipe_up") && watch.BeginModeMotion(true)) return;
        if (!watch.SetActive(true)) return;
        watch_active_.store(true);
        idle_double_tap_armed_.store(false);
        if (idle_tap_pending_.exchange(false) && idle_tap_timer_handle_ != nullptr) {
            esp_timer_stop(idle_tap_timer_handle_);
        }
        WakeScreenFromDarkSleep("watch_enter");
        TouchUserActivity();
        RefreshSensorBar();
        SendWatchModeState();
        ESP_LOGI("BaizeWatch", "Watch entered via %s", trigger.c_str());
    });
}

void Application::ExitWatchMode(const char* source) {
    auto& watch = BaizeWatchMode::Get();
    if (source && std::string_view(source) == "key4" && watch.BeginModeMotion(false)) return;
    if (!watch_active_.exchange(false)) return;
    watch.SetActive(false);
    TouchUserActivity();
    RefreshSensorBar();
    SendWatchModeState();
    ESP_LOGI("BaizeWatch", "Desktop restored via %s", source ? source : "watch");
}

void Application::OnWatchNavigation(unsigned action) {
    Schedule([this, action]() {
        switch (static_cast<BaizeWatchMode::GestureResult>(action)) {
            case BaizeWatchMode::GestureResult::EnterMode: EnterWatchMode("swipe_transition"); break;
            case BaizeWatchMode::GestureResult::ExitMode: ExitWatchMode("swipe_transition"); break;
            case BaizeWatchMode::GestureResult::StopListening: CancelWatchListening(); break;
            case BaizeWatchMode::GestureResult::FaceChanged:
                PersistWatchFace(BaizeWatchMode::Get().FacePreference());
                break;
            case BaizeWatchMode::GestureResult::Refresh:
                if (protocol_ && protocol_->IsAudioChannelOpened()) protocol_->SendJsonText(R"({"type":"baize.watch_sync"})");
                break;
            default: break;
        }
    });
}

bool Application::IsDesktopSwipeToWatchEligible() const {
    auto* disp = Board::GetInstance().GetDisplay();
    if (!disp || disp->IsBaizePairingCardVisible()) return false;
    return device_state_ == kDeviceStateIdle && !is_thinking_.load() &&
        !breathing_active_.load() && !disp->IsBaizeFortuneCardVisible() && !disp->IsBaizeAcupointCardVisible();
}

void Application::OnWatchPointerDown(int x, int y, int64_t now) {
    auto* disp = Board::GetInstance().GetDisplay();
    if (!disp || disp->IsBaizePairingCardVisible()) return;
    const bool standby = IsDesktopSwipeToWatchEligible();
    BaizeWatchMode::Get().PointerDown(x, y, now, standby);
}

void Application::OnWatchPointerMove(int x, int y, int64_t now) {
    BaizeWatchMode::Get().PointerMove(x, y, now);
}

bool Application::OnWatchPointerUp(int x, int y, int64_t now) {
    TouchUserActivity();
    return BaizeWatchMode::Get().PointerUp(x, y, now);
}

void Application::OnWatchPointerCancel() { BaizeWatchMode::Get().CancelPointer(); }

void Application::CancelWatchListening() {
    is_thinking_.store(false);
    accepting_tts_audio_.store(false);
    tts_stream_finished_.store(false);
    audio_service_.EnableVoiceProcessing(false);
    audio_service_.ResetUplinkQueues();
    baize_vision_.OnTurnIdle();
    AbortSpeaking(kAbortReasonTouchInterrupt);
    BaizeWatchMode::Get().CancelVoice();
    SetDeviceState(kDeviceStateIdle);
}

void Application::DispatchWatchRelease(int x, int y, int dx, int dy, int max_distance, int duration_ms) {
    TouchUserActivity();
    auto& watch = BaizeWatchMode::Get();
    const auto action = watch.Gesture(x,y,dx,dy,max_distance,duration_ms);
    ESP_LOGI("BaizeWatch", "Touch release x=%d y=%d dx=%d dy=%d dist=%d ms=%d action=%u",
             x,y,dx,dy,max_distance,duration_ms,unsigned(action));
    switch (action) {
        case BaizeWatchMode::GestureResult::Desktop:
            Schedule([this]() { ExitWatchMode("watch_corner"); });
            break;
        case BaizeWatchMode::GestureResult::Speak:
            // Existing fast path mutes PA and flushes playback before its scheduled abort/listen pair.
            OnManualTrigger("watch_talk");
            break;
        case BaizeWatchMode::GestureResult::StopListening:
            Schedule([this]() { CancelWatchListening(); });
            break;
        case BaizeWatchMode::GestureResult::Refresh:
            Schedule([this]() {
                if (protocol_ && protocol_->IsAudioChannelOpened()) {
                    protocol_->SendJsonText(R"({"type":"baize.watch_sync"})");
                }
            });
            break;
        case BaizeWatchMode::GestureResult::Action: {
            auto request = watch.TakeRequest();
            Schedule([this, request = std::move(request)]() {
                if (protocol_ && protocol_->IsAudioChannelOpened() && !request.empty()) {
                    protocol_->SendJsonText(request);
                }
            });
            break;
        }
        case BaizeWatchMode::GestureResult::FaceChanged: {
            const int face = watch.FacePreference();
            Schedule([face]() {
                PersistWatchFace(face);
            });
            break;
        }
        case BaizeWatchMode::GestureResult::EnterMode:
        case BaizeWatchMode::GestureResult::ExitMode:
        case BaizeWatchMode::GestureResult::None:
            break;
    }
}
