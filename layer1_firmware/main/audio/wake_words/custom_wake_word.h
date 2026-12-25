#ifndef CUSTOM_WAKE_WORD_H
#define CUSTOM_WAKE_WORD_H

#include <esp_attr.h>
#include <esp_afe_sr_models.h>
#include <esp_mn_iface.h>
#include <esp_mn_models.h>
#include <model_path.h>
#include <freertos/FreeRTOS.h>
#include <freertos/event_groups.h>
#include <freertos/task.h>

#include <array>
#include <deque>
#include <string>
#include <vector>
#include <functional>
#include <mutex>
#include <condition_variable>
#include <atomic>

#include "audio_codec.h"
#include "wake_word.h"

class CustomWakeWord : public WakeWord {
public:
    CustomWakeWord();
    ~CustomWakeWord();

    bool Initialize(AudioCodec* codec) override;
    void Feed(const std::vector<int16_t>& data) override;
    void OnWakeWordDetected(std::function<void(const std::string& wake_word)> callback) override;
    void Start() override;
    void Stop() override;
    size_t GetFeedSize() override;
    void EncodeWakeWordData() override;
    bool GetWakeWordOpus(std::vector<uint8_t>& opus) override;
    const std::string& GetLastDetectedWakeWord() const override { return last_detected_wake_word_; }

    void SetBargeInMode(bool speaking_mode) override;
    bool WasNaturalBargeIn() const override { return last_natural_barge_in_.load(); }
    std::vector<int16_t> ConsumeBargeInPreRollPcm() override;

    bool UpdateWakeWord(const std::string& pinyin, const std::string& display_cn) override;
    bool ResetWakeWordToDefault() override;
    std::string GetWakeWordDisplay() const override;
    std::string GetWakeWordPinyin() const override;

private:
    const esp_afe_sr_iface_t* afe_iface_ = nullptr;
    esp_afe_sr_data_t* afe_data_ = nullptr;
    EventGroupHandle_t event_group_ = nullptr;

    esp_mn_iface_t* multinet_ = nullptr;
    model_iface_data_t* multinet_model_data_ = nullptr;
    srmodel_list_t* models_ = nullptr;
    char* mn_name_ = nullptr;
    mutable std::mutex mn_mutex_;
    std::vector<int16_t> mn_accum_buffer_;
    bool mn_in_speech_ = false;
    int mn_silence_frames_ = 0;

    std::string wake_word_pinyin_;
    std::string wake_word_display_;

    std::function<void(const std::string& wake_word)> wake_word_detected_callback_;
    AudioCodec* codec_ = nullptr;
    std::string last_detected_wake_word_;
    std::atomic<bool> running_{false};
    std::atomic<bool> barge_in_mode_{false};
    std::atomic<int64_t> barge_in_start_us_{0};
    std::atomic<bool> last_natural_barge_in_{false};

    // Speaker DAC reference & raw Mic envelope trackers (covering AFE + room reverb delay)
    std::array<float, 6> ref_peak_ring_{};
    std::array<float, 6> mic_rms_ring_{};
    size_t ref_ring_idx_ = 0;
    float decayed_ref_rms_ = 0.0f;
    std::atomic<float> active_ref_rms_{0.0f};
    std::atomic<float> active_mic_rms_{0.0f};
    float echo_residual_env_ = 55.0f;
    int aec_converged_frames_ = 0;

    // Natural speech barge-in state & pre-roll capture
    int barge_speech_frames_ = 0;
    int barge_silence_gap_ = 0;
    mutable std::mutex preroll_mutex_;
    std::vector<int16_t> barge_in_preroll_pcm_;

    TaskHandle_t wake_word_encode_task_ = nullptr;
    StaticTask_t* wake_word_encode_task_buffer_ = nullptr;
    StackType_t* wake_word_encode_task_stack_ = nullptr;
    std::deque<std::vector<int16_t>> wake_word_pcm_;
    std::deque<std::vector<uint8_t>> wake_word_opus_;
    std::mutex wake_word_mutex_;
    std::condition_variable wake_word_cv_;

    bool ReloadMultiNetCommandsLocked();
    void DetectionTask();
    void StoreWakeWordData(const int16_t* data, size_t samples);
};

#endif
