#include "custom_wake_word.h"
#include "audio_service.h"
#include "system_info.h"
#include "settings.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <sstream>
#include <esp_log.h>
#include <esp_timer.h>
#include "esp_mn_iface.h"
#include "esp_mn_models.h"
#include "esp_mn_speech_commands.h"

#define TAG "CustomWakeWord"
#define CW_DETECTION_RUNNING_BIT (1 << 0)

namespace {

constexpr char kBaizePinyin[] = "bai ze bai ze";
constexpr float kBaseThreshold = CONFIG_CUSTOM_WAKE_WORD_THRESHOLD / 100.0f;

// MultiNet shares a threshold with the stop commands during playback.
float BaizeThreshold(bool speaking) {
    return speaking ? kBaseThreshold : std::min(kBaseThreshold, 0.08f);
}

float ComputePcmRms(const int16_t* samples, size_t count, size_t stride = 1) {
    if (samples == nullptr || count == 0) {
        return 0.0f;
    }
    double sum_sq = 0.0;
    for (size_t i = 0; i < count; ++i) {
        double v = static_cast<double>(samples[i * stride]);
        sum_sq += v * v;
    }
    return static_cast<float>(std::sqrt(sum_sq / static_cast<double>(count)));
}

std::vector<std::string> SplitPinyinSyllables(const std::string& raw) {
    std::vector<std::string> out;
    std::string cur;
    for (char ch : raw) {
        unsigned char uch = static_cast<unsigned char>(ch);
        if (std::isalpha(uch)) {
            cur.push_back(static_cast<char>(std::tolower(uch)));
        } else if (!cur.empty()) {
            out.push_back(cur);
            cur.clear();
        }
    }
    if (!cur.empty()) {
        out.push_back(cur);
    }
    return out;
}

std::string JoinSyllables(const std::vector<std::string>& syls) {
    std::string out;
    for (size_t i = 0; i < syls.size(); ++i) {
        if (i > 0) {
            out.push_back(' ');
        }
        out += syls[i];
    }
    return out;
}

std::string ToggleFlatRetroflexSyllable(const std::string& syl) {
    auto is_valid_toggled = [](const std::string& cand) -> bool {
        if (cand.empty()) return false;
        // Guard non-existent Mandarin syllables when toggling z/c/s <-> zh/ch/sh
        if (cand == "shong" || cand == "sua" || cand == "suai" || cand == "suang" ||
            cand == "cua" || cand == "cuai" || cand == "cuang" ||
            cand == "zua" || cand == "zuai" || cand == "zuang" ||
            cand == "cei" || cand == "chei" || cand == "sei") {
            return false;
        }
        return true;
    };

    std::string cand;
    if (syl.rfind("zh", 0) == 0 && syl.size() > 2) {
        cand = "z" + syl.substr(2);
    } else if (syl.rfind("ch", 0) == 0 && syl.size() > 2) {
        cand = "c" + syl.substr(2);
    } else if (syl.rfind("sh", 0) == 0 && syl.size() > 2) {
        cand = "s" + syl.substr(2);
    } else if (syl.rfind("z", 0) == 0 && syl.size() > 1) {
        cand = "zh" + syl.substr(1);
    } else if (syl.rfind("c", 0) == 0 && syl.size() > 1) {
        cand = "ch" + syl.substr(1);
    } else if (syl.rfind("s", 0) == 0 && syl.size() > 1) {
        cand = "sh" + syl.substr(1);
    }

    if (!cand.empty() && cand != syl && is_valid_toggled(cand)) {
        return cand;
    }
    return syl;
}

std::vector<std::string> BuildWakeWordCommandVariants(const std::string& normalized_pinyin) {
    std::vector<std::string> variants;
    auto add_unique = [&variants](const std::string& phrase) {
        if (phrase.empty() || variants.size() >= 14) {
            return;
        }
        if (std::find(variants.begin(), variants.end(), phrase) == variants.end()) {
            variants.push_back(phrase);
        }
    };

    if (normalized_pinyin == kBaizePinyin) {
        add_unique(kBaizePinyin);
        add_unique("bai zhe bai zhe");
        add_unique("bai ze bai zhe");
        add_unique("bai zhe bai ze");
        add_unique("ni hao bai ze");
        add_unique("ni hao bai zhe");
        add_unique("hai bai ze");
        add_unique("bai ze ni hao");
        return variants;
    }

    std::vector<std::string> syls = SplitPinyinSyllables(normalized_pinyin);
    if (syls.empty()) {
        return variants;
    }
    if (syls.size() == 1) {
        // MultiNet7 enforces ESP_MN_MIN_PHRASE_LEN >= 2 syllables
        syls.push_back(syls[0]);
    }

    std::string base = JoinSyllables(syls);
    add_unique(base);

    // 1. If custom wake word has only 2 syllables (e.g. "tuan zi"), auto-add reduplicated 4-syllable variant ("tuan zi tuan zi")
    if (syls.size() == 2) {
        add_unique(base + " " + base);
    }

    // 2. Auto-derive flat/retroflex (z/c/s <-> zh/ch/sh) full & single-syllable variants
    std::vector<std::string> all_toggled = syls;
    bool any_toggled = false;
    for (size_t i = 0; i < syls.size(); ++i) {
        std::string t = ToggleFlatRetroflexSyllable(syls[i]);
        if (t != syls[i]) {
            any_toggled = true;
            all_toggled[i] = t;
            std::vector<std::string> single_toggled = syls;
            single_toggled[i] = t;
            add_unique(JoinSyllables(single_toggled));
        }
    }
    std::string full_toggled_phrase;
    if (any_toggled) {
        full_toggled_phrase = JoinSyllables(all_toggled);
        add_unique(full_toggled_phrase);
        if (syls.size() == 2) {
            add_unique(full_toggled_phrase + " " + full_toggled_phrase);
        }
    }

    // 3. Auto-derive "ni hao <pinyin>" / "hai/hei <pinyin>" natural greeting variants (up to 6 syllables)
    if (syls.size() <= 4) {
        add_unique("ni hao " + base);
        if (!full_toggled_phrase.empty() && full_toggled_phrase != base) {
            add_unique("ni hao " + full_toggled_phrase);
        }
        add_unique("hai " + base);
        add_unique("hei " + base);
        if (syls.size() == 2) {
            add_unique(base + " ni hao");
        }
    }

    return variants;
}

}  // namespace

CustomWakeWord::CustomWakeWord()
    : wake_word_pcm_(), wake_word_opus_() {
    event_group_ = xEventGroupCreate();
    ref_peak_ring_.fill(0.0f);
    mic_rms_ring_.fill(0.0f);
}

CustomWakeWord::~CustomWakeWord() {
    if (afe_data_ != nullptr && afe_iface_ != nullptr) {
        afe_iface_->destroy(afe_data_);
        afe_data_ = nullptr;
    }
    if (multinet_model_data_ != nullptr && multinet_ != nullptr) {
        multinet_->destroy(multinet_model_data_);
        multinet_model_data_ = nullptr;
    }
    if (wake_word_encode_task_stack_ != nullptr) {
        heap_caps_free(wake_word_encode_task_stack_);
    }
    if (wake_word_encode_task_buffer_ != nullptr) {
        heap_caps_free(wake_word_encode_task_buffer_);
    }
    if (models_ != nullptr) {
        esp_srmodel_deinit(models_);
    }
    if (event_group_ != nullptr) {
        vEventGroupDelete(event_group_);
    }
}

bool CustomWakeWord::ReloadMultiNetCommandsLocked() {
    if (multinet_ == nullptr || multinet_model_data_ == nullptr || wake_word_pinyin_.empty()) {
        return false;
    }
    esp_mn_commands_clear();

    // Wake word IDs: 1..19 (primary + z/c/s<->zh/ch/sh + 2-syllable reduplication + "ni hao <pinyin>" variants)
    std::vector<std::string> variants = BuildWakeWordCommandVariants(wake_word_pinyin_);
    int next_id = 1;
    for (const auto& phrase : variants) {
        if (next_id >= 20) {
            break;
        }
        esp_mn_commands_add(next_id++, phrase.c_str());
    }

    // Optional explicit stop phrases (IDs >= 20), supplementing primary Natural Speech Barge-In
    esp_mn_commands_add(20, "ting yi xia");
    esp_mn_commands_add(21, "bie shuo le");
    esp_mn_commands_add(22, "zan ting");

    float effective_thresh = kBaseThreshold;
    if (wake_word_pinyin_ == kBaizePinyin) {
        effective_thresh = BaizeThreshold(barge_in_mode_.load());
    } else if (SplitPinyinSyllables(wake_word_pinyin_).size() <= 2) {
        effective_thresh = std::min(kBaseThreshold, 0.10f);
    }
    multinet_->set_det_threshold(multinet_model_data_, effective_thresh);

    esp_mn_error_t* err = esp_mn_commands_update();
    if (err != nullptr && err->num > 0) {
        ESP_LOGW(TAG, "MultiNet command update reported %d invalid phrase(s)", err->num);
    }
    multinet_->clean(multinet_model_data_);
    multinet_->print_active_speech_commands(multinet_model_data_);
    ESP_LOGI(TAG, "Active wake word loaded: pinyin='%s' display='%s' variants=%u (det_thresh=%.2f)",
             wake_word_pinyin_.c_str(), wake_word_display_.c_str(),
             (unsigned)variants.size(),
             effective_thresh);
    return true;
}

bool CustomWakeWord::Initialize(AudioCodec* codec) {
    codec_ = codec;

    {
        Settings settings("baize", false);
        wake_word_pinyin_ = settings.GetString("wake_pinyin", CONFIG_CUSTOM_WAKE_WORD);
        wake_word_display_ = settings.GetString("wake_cn", CONFIG_CUSTOM_WAKE_WORD_DISPLAY);
        if (wake_word_pinyin_.empty()) {
            wake_word_pinyin_ = CONFIG_CUSTOM_WAKE_WORD;
        }
        if (wake_word_display_.empty()) {
            wake_word_display_ = CONFIG_CUSTOM_WAKE_WORD_DISPLAY;
        }
    }

    models_ = esp_srmodel_init("model");
    if (models_ == nullptr || models_->num == -1) {
        ESP_LOGE(TAG, "Failed to initialize esp-sr model partition");
        return false;
    }

    // 1. Setup ESP-SR AFE in AFE_TYPE_SR mode (preserves crisp fricatives like 'z' in 'ze' for MultiNet!)
    //    with Hardware-Referenced AEC (SR_HIGH_PERF) + Neural VADNet1_Medium + 2.4x post-AEC linear gain
    int ref_num = codec_->input_reference() ? 1 : 0;
    std::string input_format;
    for (int i = 0; i < codec_->input_channels() - ref_num; i++) {
        input_format.push_back('M');
    }
    for (int i = 0; i < ref_num; i++) {
        input_format.push_back('R');
    }

    char* vad_model_name = esp_srmodel_filter(models_, ESP_VADN_PREFIX, NULL);

    afe_config_t* afe_config = afe_config_init(input_format.c_str(), models_, AFE_TYPE_SR, AFE_MODE_HIGH_PERF);
    afe_config->aec_init = codec_->input_reference();
    afe_config->aec_mode = AEC_MODE_SR_HIGH_PERF;
    afe_config->wakenet_init = false;
    afe_config->se_init = false;
    afe_config->ns_init = false;  // Exclude nonlinear NS in SR pipeline so consonants remain crisp
    afe_config->vad_init = true;
    afe_config->vad_mode = VAD_MODE_1;
    afe_config->vad_min_speech_ms = 96;
    afe_config->vad_min_noise_ms = 320;
    if (vad_model_name != nullptr) {
        afe_config->vad_model_name = vad_model_name;
    }
    afe_config->afe_perferred_core = 1;
    afe_config->afe_perferred_priority = 2;
    afe_config->agc_init = false;
    afe_config->afe_linear_gain = 2.4f;
    afe_config->memory_alloc_mode = AFE_MEMORY_ALLOC_MORE_PSRAM;
    afe_config = afe_config_check(afe_config);

    afe_iface_ = esp_afe_handle_from_config(afe_config);
    afe_data_ = afe_iface_->create_from_config(afe_config);
    if (afe_data_ == nullptr) {
        ESP_LOGE(TAG, "Failed to create AFE instance for CustomWakeWord");
        return false;
    }
    afe_iface_->print_pipeline(afe_data_);
    ESP_LOGI(TAG, "CustomWakeWord AFE_SR initialized (format=%s, aec=%d, vad=%s, linear_gain=%.1f)",
             input_format.c_str(),
             (int)afe_config->aec_init,
             vad_model_name ? vad_model_name : "webrtc",
             afe_config->afe_linear_gain);

    // 2. Setup Chinese MultiNet7 Pinyin Detector (5.5s window, VAD-gated so phrases never slice mid-word)
    mn_name_ = esp_srmodel_filter(models_, ESP_MN_PREFIX, ESP_MN_CHINESE);
    if (mn_name_ == nullptr) {
        ESP_LOGE(TAG, "Failed to find Chinese MultiNet model in partition");
        return false;
    }

    ESP_LOGI(TAG, "MultiNet model: %s", mn_name_);
    multinet_ = esp_mn_handle_from_name(mn_name_);
    multinet_model_data_ = multinet_->create(mn_name_, 5500);
    multinet_->set_det_threshold(multinet_model_data_, kBaseThreshold);

    {
        std::lock_guard<std::mutex> lock(mn_mutex_);
        ReloadMultiNetCommandsLocked();
    }

    xTaskCreatePinnedToCore([](void* arg) {
        static_cast<CustomWakeWord*>(arg)->DetectionTask();
        vTaskDelete(NULL);
    }, "baize_wake_det", 6144, this, 4, nullptr, 1);

    return true;
}

void CustomWakeWord::SetBargeInMode(bool speaking_mode) {
    {
        std::lock_guard<std::mutex> lock(mn_mutex_);
        if (speaking_mode) {
            barge_in_start_us_.store(esp_timer_get_time());
            barge_speech_frames_ = 0;
            barge_silence_gap_ = 0;
            aec_converged_frames_ = 0;
            echo_residual_env_ = 55.0f;
            mn_in_speech_ = false;
            mn_silence_frames_ = 0;
            mn_accum_buffer_.clear();
        }
        if (barge_in_mode_.load() != speaking_mode &&
            multinet_model_data_ != nullptr && wake_word_pinyin_ == kBaizePinyin) {
            multinet_->set_det_threshold(multinet_model_data_, BaizeThreshold(speaking_mode));
        }
        barge_in_mode_.store(speaking_mode);
    }
    if (codec_ != nullptr) {
        // Gain staging: 24dB during speaker playback prevents ADC clipping from adjacent 3W speaker;
        // 36dB in IDLE/LISTENING maximizes far-field sensitivity for "bai ze bai ze" & user queries!
        codec_->SetInputGain(speaking_mode ? 24.0f : AUDIO_CODEC_DEFAULT_MIC_GAIN);
    }
}

std::vector<int16_t> CustomWakeWord::ConsumeBargeInPreRollPcm() {
    std::lock_guard<std::mutex> lock(preroll_mutex_);
    std::vector<int16_t> out = std::move(barge_in_preroll_pcm_);
    barge_in_preroll_pcm_.clear();
    last_natural_barge_in_.store(false);
    return out;
}

bool CustomWakeWord::UpdateWakeWord(const std::string& pinyin, const std::string& display_cn) {
    std::string normalized = JoinSyllables(SplitPinyinSyllables(pinyin));
    if (normalized.empty()) {
        return false;
    }
    {
        std::lock_guard<std::mutex> lock(mn_mutex_);
        const std::string target_disp = display_cn.empty() ? normalized : display_cn;
        if (normalized == wake_word_pinyin_ && target_disp == wake_word_display_ &&
            multinet_model_data_ != nullptr) {
            return true;
        }
        wake_word_pinyin_ = normalized;
        wake_word_display_ = target_disp;
        if (multinet_ != nullptr && multinet_model_data_ != nullptr) {
            ReloadMultiNetCommandsLocked();
        }
    }
    Settings settings("baize", true);
    settings.SetString("wake_pinyin", wake_word_pinyin_);
    settings.SetString("wake_cn", wake_word_display_);
    ESP_LOGI(TAG, "Persisted updated wake word to NVS: pinyin='%s', cn='%s'",
             wake_word_pinyin_.c_str(), wake_word_display_.c_str());
    return true;
}

bool CustomWakeWord::ResetWakeWordToDefault() {
    {
        std::lock_guard<std::mutex> lock(mn_mutex_);
        wake_word_pinyin_ = CONFIG_CUSTOM_WAKE_WORD;
        wake_word_display_ = CONFIG_CUSTOM_WAKE_WORD_DISPLAY;
        if (multinet_ != nullptr && multinet_model_data_ != nullptr) {
            ReloadMultiNetCommandsLocked();
        }
    }
    Settings settings("baize", true);
    settings.EraseKey("wake_pinyin");
    settings.EraseKey("wake_cn");
    ESP_LOGW(TAG, "Reset wake word to factory default ('%s' / '%s') and cleared custom NVS keys",
             wake_word_pinyin_.c_str(), wake_word_display_.c_str());
    return true;
}

std::string CustomWakeWord::GetWakeWordDisplay() const {
    std::lock_guard<std::mutex> lock(mn_mutex_);
    return wake_word_display_;
}

std::string CustomWakeWord::GetWakeWordPinyin() const {
    std::lock_guard<std::mutex> lock(mn_mutex_);
    return wake_word_pinyin_;
}

void CustomWakeWord::OnWakeWordDetected(std::function<void(const std::string& wake_word)> callback) {
    wake_word_detected_callback_ = std::move(callback);
}

void CustomWakeWord::Start() {
    {
        std::lock_guard<std::mutex> lock(mn_mutex_);
        mn_accum_buffer_.clear();
        mn_in_speech_ = false;
        mn_silence_frames_ = 0;
        barge_speech_frames_ = 0;
        barge_silence_gap_ = 0;
        ref_peak_ring_.fill(0.0f);
        mic_rms_ring_.fill(0.0f);
        ref_ring_idx_ = 0;
        decayed_ref_rms_ = 0.0f;
        active_ref_rms_.store(0.0f);
        active_mic_rms_.store(0.0f);
        echo_residual_env_ = 55.0f;
        aec_converged_frames_ = 0;
        wake_word_pcm_.clear();
        if (multinet_ != nullptr && multinet_model_data_ != nullptr) {
            multinet_->clean(multinet_model_data_);
        }
    }
    bool speaking = barge_in_mode_.load();
    if (codec_ != nullptr) {
        codec_->SetInputGain(speaking ? 24.0f : AUDIO_CODEC_DEFAULT_MIC_GAIN);
    }
    if (speaking) {
        barge_in_start_us_.store(esp_timer_get_time());
    }
    running_ = true;
    xEventGroupSetBits(event_group_, CW_DETECTION_RUNNING_BIT);
}

void CustomWakeWord::Stop() {
    running_ = false;
    xEventGroupClearBits(event_group_, CW_DETECTION_RUNNING_BIT);
    if (codec_ != nullptr) {
        // Always restore full 36dB far-field mic sensitivity when exiting barge-in / entering LISTENING
        codec_->SetInputGain(AUDIO_CODEC_DEFAULT_MIC_GAIN);
    }
    if (afe_data_ != nullptr && afe_iface_ != nullptr) {
        afe_iface_->reset_buffer(afe_data_);
    }
}

void CustomWakeWord::Feed(const std::vector<int16_t>& data) {
    if (afe_data_ == nullptr || !running_) {
        return;
    }

    // Track real-time raw Mic RMS (Left: data[2*i]) & DAC Reference RMS (Right: data[2*i + 1])
    // over a 6-frame (~192ms) sliding window matching AFE fetch latency + room reverb tail
    if (codec_ != nullptr && codec_->input_reference() && codec_->input_channels() == 2 && data.size() >= 2) {
        size_t frames = data.size() / 2;
        float inst_mic = ComputePcmRms(data.data(), frames, 2);
        float inst_ref = ComputePcmRms(data.data() + 1, frames, 2);
        mic_rms_ring_[ref_ring_idx_] = inst_mic;
        ref_peak_ring_[ref_ring_idx_] = inst_ref;
        ref_ring_idx_ = (ref_ring_idx_ + 1) % ref_peak_ring_.size();

        float window_ref_peak = 0.0f;
        float window_mic_peak = 0.0f;
        for (size_t i = 0; i < ref_peak_ring_.size(); ++i) {
            if (ref_peak_ring_[i] > window_ref_peak) window_ref_peak = ref_peak_ring_[i];
            if (mic_rms_ring_[i] > window_mic_peak) window_mic_peak = mic_rms_ring_[i];
        }
        if (window_ref_peak > decayed_ref_rms_) {
            decayed_ref_rms_ = window_ref_peak;
        } else {
            decayed_ref_rms_ = 0.86f * decayed_ref_rms_ + 0.14f * window_ref_peak;
        }
        active_ref_rms_.store(decayed_ref_rms_);
        active_mic_rms_.store(window_mic_peak);
    }

    afe_iface_->feed(afe_data_, data.data());
}

size_t CustomWakeWord::GetFeedSize() {
    if (afe_data_ == nullptr) {
        return 0;
    }
    return afe_iface_->get_feed_chunksize(afe_data_);
}

void CustomWakeWord::DetectionTask() {
    size_t feed_size = afe_iface_->get_feed_chunksize(afe_data_);
    size_t fetch_size = afe_iface_->get_fetch_chunksize(afe_data_);
    size_t mn_chunk = multinet_->get_samp_chunksize(multinet_model_data_);
    ESP_LOGI(TAG, "DetectionTask started: afe_feed=%u afe_fetch=%u mn_chunk=%u",
             (unsigned)feed_size, (unsigned)fetch_size, (unsigned)mn_chunk);

    // 1-second diagnostic telemetry during SPEAKING barge-in monitoring
    int diag_frames = 0;
    float diag_max_ref = 0.0f;
    float diag_max_mic = 0.0f;
    float diag_max_aec_unscaled = 0.0f;
    float diag_max_ratio = 0.0f;
    int diag_vad_speech = 0;
    int diag_max_streak = 0;

    while (true) {
        xEventGroupWaitBits(event_group_, CW_DETECTION_RUNNING_BIT, pdFALSE, pdTRUE, portMAX_DELAY);

        auto res = afe_iface_->fetch_with_delay(afe_data_, pdMS_TO_TICKS(100));
        if (!running_ || res == nullptr || res->ret_value == ESP_FAIL) {
            continue;
        }

        size_t samples = res->data_size / sizeof(int16_t);
        StoreWakeWordData(res->data, samples);

        float aec_rms = ComputePcmRms(res->data, samples, 1);
        float aec_unscaled_rms = aec_rms / 2.4f;  // Undo afe_linear_gain=2.4 to match raw mic ADC scale
        float ref_rms = active_ref_rms_.load();
        float mic_rms = active_mic_rms_.load();
        float near_end_ratio = aec_unscaled_rms / std::max(mic_rms, 1.0f);
        bool is_barge_mode = barge_in_mode_.load();

        bool detected = false;
        bool natural_barge = false;
        std::string detected_text;

        // 1. ERLE / Near-End Ratio Double-Talk Natural Speech Barge-In during SPEAKING
        if (is_barge_mode) {
            int64_t elapsed_us = esp_timer_get_time() - barge_in_start_us_.load();
            if (ref_rms > 300.0f && aec_converged_frames_ < 100) {
                aec_converged_frames_++;
            }

            if (elapsed_us < 350000) {
                // First 350ms guard for touch/button mechanical decay
                barge_speech_frames_ = 0;
                barge_silence_gap_ = 0;
            } else {
                bool aec_converged = (aec_converged_frames_ >= 24);  // ~768ms of active speaker audio
                if (aec_converged && ref_rms > 300.0f && near_end_ratio < 0.09f) {
                    echo_residual_env_ = 0.90f * echo_residual_env_ + 0.10f * aec_unscaled_rms;
                    echo_residual_env_ = std::clamp(echo_residual_env_, 35.0f, 150.0f);
                }

                bool is_human_speech = false;
                if (res->vad_state == VAD_SPEECH) {
                    if (ref_rms < 260.0f) {
                        // Speaker is in an inter-word/clause pause: soft conversational voice (>=110) triggers easily
                        is_human_speech = (aec_unscaled_rms >= 110.0f);
                    } else if (!aec_converged) {
                        // During initial ~0.75s AEC filter convergence after 36dB->24dB PGA step (especially direct idle->speaking):
                        // reject unconverged speaker onset echo (~350..560, ratio ~0.45) while allowing loud close barge-in
                        is_human_speech = (aec_unscaled_rms >= 820.0f && near_end_ratio >= 0.58f);
                    } else {
                        // Steady converged AEC (accounts for slight near-field reflection from external MAX30102 DuPont cable at high ref_rms,
                        // while normal conversational speech at 35~60cm with aec_u >= 250..1200 & ratio >= 0.18 interrupts effortlessly!)
                        float dynamic_floor = std::max(165.0f, echo_residual_env_ * 2.55f + ref_rms * 0.018f);
                        is_human_speech = (near_end_ratio >= 0.18f && aec_unscaled_rms >= dynamic_floor);
                    }
                }

                if (is_human_speech) {
                    barge_speech_frames_++;
                    barge_silence_gap_ = 0;
                } else {
                    barge_silence_gap_++;
                    if (barge_silence_gap_ >= 2) {
                        barge_speech_frames_ = 0;
                    }
                }

                diag_frames++;
                if (ref_rms > diag_max_ref) diag_max_ref = ref_rms;
                if (mic_rms > diag_max_mic) diag_max_mic = mic_rms;
                if (aec_unscaled_rms > diag_max_aec_unscaled) diag_max_aec_unscaled = aec_unscaled_rms;
                if (aec_unscaled_rms >= 100.0f && near_end_ratio > diag_max_ratio) diag_max_ratio = near_end_ratio;
                if (res->vad_state == VAD_SPEECH) diag_vad_speech++;
                if (barge_speech_frames_ > diag_max_streak) diag_max_streak = barge_speech_frames_;

                if (diag_frames >= 32) {
                    ESP_LOGI(TAG,
                             "[AEC-BARGE-MON] ref=%.0f mic=%.0f aec_u=%.0f ratio=%.2f env=%.0f conv=%d vad=%d/32 streak=%d",
                             diag_max_ref, diag_max_mic, diag_max_aec_unscaled,
                             diag_max_ratio, echo_residual_env_, (int)aec_converged, diag_vad_speech, diag_max_streak);
                    diag_frames = 0;
                    diag_max_ref = 0.0f;
                    diag_max_mic = 0.0f;
                    diag_max_aec_unscaled = 0.0f;
                    diag_max_ratio = 0.0f;
                    diag_vad_speech = 0;
                    diag_max_streak = 0;
                }

                // 7 frames (~224ms) of verified near-end human speech -> instant barge-in!
                if (barge_speech_frames_ >= 7) {
                    detected = true;
                    natural_barge = true;
                    detected_text = "开口插话";
                    barge_speech_frames_ = 0;
                    barge_silence_gap_ = 0;
                    ESP_LOGI(TAG,
                             "Natural speech barge-in triggered! aec_u=%.0f mic=%.0f ref=%.0f ratio=%.2f env=%.0f",
                             aec_unscaled_rms, mic_rms, ref_rms, near_end_ratio, echo_residual_env_);
                }
            }
        } else {
            diag_frames = 0;
            diag_max_ref = 0.0f;
            diag_max_mic = 0.0f;
            diag_max_aec_unscaled = 0.0f;
            diag_max_ratio = 0.0f;
            diag_vad_speech = 0;
            diag_max_streak = 0;
        }

        // 2. VAD-Gated MultiNet7 Pinyin Wake Word Detection (never slices "bai ze bai ze" mid-phrase!)
        if (!detected) {
            std::lock_guard<std::mutex> lock(mn_mutex_);
            if (res->vad_state == VAD_SPEECH) {
                if (!mn_in_speech_) {
                    mn_in_speech_ = true;
                    mn_silence_frames_ = 0;
                    // Prepend AFE VAD lookback cache so leading consonant ('b' of "bai ze") is never clipped!
                    if (res->vad_cache_size > 0 && res->vad_cache != nullptr) {
                        size_t cache_samples = res->vad_cache_size / sizeof(int16_t);
                        mn_accum_buffer_.insert(mn_accum_buffer_.end(),
                                                res->vad_cache,
                                                res->vad_cache + cache_samples);
                    }
                }
                mn_silence_frames_ = 0;
                mn_accum_buffer_.insert(mn_accum_buffer_.end(), res->data, res->data + samples);
            } else if (mn_in_speech_) {
                mn_silence_frames_++;
                if (mn_silence_frames_ <= 18) {
                    // Feed ~576ms trailing silence so MultiNet CTC finalizes short 2-syllable wake words cleanly
                    mn_accum_buffer_.insert(mn_accum_buffer_.end(), res->data, res->data + samples);
                } else {
                    multinet_->clean(multinet_model_data_);
                    mn_accum_buffer_.clear();
                    mn_in_speech_ = false;
                    mn_silence_frames_ = 0;
                }
            }

            while (mn_accum_buffer_.size() >= mn_chunk) {
                esp_mn_state_t mn_state = multinet_->detect(multinet_model_data_, mn_accum_buffer_.data());
                mn_accum_buffer_.erase(mn_accum_buffer_.begin(), mn_accum_buffer_.begin() + mn_chunk);

                if (mn_state == ESP_MN_STATE_DETECTED) {
                    esp_mn_results_t* mn_result = multinet_->get_results(multinet_model_data_);
                    int cmd_id = mn_result->command_id[0];
                    float prob = mn_result->prob[0];
                    ESP_LOGI(TAG, "MultiNet detected: cmd_id=%d phrase='%s' prob=%.3f barge_in=%d",
                             cmd_id, mn_result->string, prob, (int)is_barge_mode);
                    multinet_->clean(multinet_model_data_);
                    mn_in_speech_ = false;
                    mn_silence_frames_ = 0;

                    if (cmd_id >= 1 && cmd_id < 20) {
                        detected = true;
                        natural_barge = is_barge_mode;
                        detected_text = wake_word_display_;
                        mn_accum_buffer_.clear();
                        break;
                    } else if (cmd_id >= 20 && is_barge_mode) {
                        detected = true;
                        natural_barge = true;
                        detected_text = mn_result->string;
                        mn_accum_buffer_.clear();
                        break;
                    }
                } else if (mn_state == ESP_MN_STATE_TIMEOUT) {
                    multinet_->clean(multinet_model_data_);
                    mn_in_speech_ = false;
                    mn_silence_frames_ = 0;
                }
            }
        }

        if (detected) {
            last_natural_barge_in_.store(natural_barge);
            {
                std::lock_guard<std::mutex> lock(preroll_mutex_);
                barge_in_preroll_pcm_.clear();
                if (natural_barge && !wake_word_pcm_.empty()) {
                    // Preserve last ~18 chunks (~576ms) of post-AEC human speech so syllable #1 streams to L2!
                    size_t keep_chunks = std::min<size_t>(18, wake_word_pcm_.size());
                    size_t start_idx = wake_word_pcm_.size() - keep_chunks;
                    barge_in_preroll_pcm_.reserve(keep_chunks * samples);
                    for (size_t idx = start_idx; idx < wake_word_pcm_.size(); ++idx) {
                        const auto& chunk = wake_word_pcm_[idx];
                        barge_in_preroll_pcm_.insert(barge_in_preroll_pcm_.end(), chunk.begin(), chunk.end());
                    }
                }
            }
            last_detected_wake_word_ = detected_text;
            Stop();
            if (wake_word_detected_callback_) {
                wake_word_detected_callback_(last_detected_wake_word_);
            }
        }
    }
}

void CustomWakeWord::StoreWakeWordData(const int16_t* data, size_t samples) {
    wake_word_pcm_.emplace_back(data, data + samples);
    while (wake_word_pcm_.size() > 36) {  // ~1.15s rolling post-AEC buffer
        wake_word_pcm_.pop_front();
    }
}

void CustomWakeWord::EncodeWakeWordData() {
    const size_t stack_size = 4096 * 7;
    wake_word_opus_.clear();
    if (wake_word_encode_task_stack_ == nullptr) {
        wake_word_encode_task_stack_ = (StackType_t*)heap_caps_malloc(stack_size, MALLOC_CAP_SPIRAM);
        assert(wake_word_encode_task_stack_ != nullptr);
    }
    if (wake_word_encode_task_buffer_ == nullptr) {
        wake_word_encode_task_buffer_ = (StaticTask_t*)heap_caps_malloc(sizeof(StaticTask_t), MALLOC_CAP_INTERNAL);
        assert(wake_word_encode_task_buffer_ != nullptr);
    }

    wake_word_encode_task_ = xTaskCreateStatic([](void* arg) {
        auto this_ = (CustomWakeWord*)arg;
        {
            auto start_time = esp_timer_get_time();
            auto encoder = std::make_unique<OpusEncoderWrapper>(16000, 1, OPUS_FRAME_DURATION_MS);
            encoder->SetComplexity(0);

            int packets = 0;
            for (auto& pcm : this_->wake_word_pcm_) {
                encoder->Encode(std::move(pcm), [this_](std::vector<uint8_t>&& opus) {
                    std::lock_guard<std::mutex> lock(this_->wake_word_mutex_);
                    this_->wake_word_opus_.emplace_back(std::move(opus));
                    this_->wake_word_cv_.notify_all();
                });
                packets++;
            }
            this_->wake_word_pcm_.clear();

            auto end_time = esp_timer_get_time();
            ESP_LOGI(TAG, "Encoded wake word opus %d packets in %ld ms",
                     packets, (long)((end_time - start_time) / 1000));

            std::lock_guard<std::mutex> lock(this_->wake_word_mutex_);
            this_->wake_word_opus_.push_back(std::vector<uint8_t>());
            this_->wake_word_cv_.notify_all();
        }
        vTaskDelete(NULL);
    }, "encode_wake_word", stack_size, this, 2, wake_word_encode_task_stack_, wake_word_encode_task_buffer_);
}

bool CustomWakeWord::GetWakeWordOpus(std::vector<uint8_t>& opus) {
    std::unique_lock<std::mutex> lock(wake_word_mutex_);
    wake_word_cv_.wait(lock, [this]() {
        return !wake_word_opus_.empty();
    });
    opus.swap(wake_word_opus_.front());
    wake_word_opus_.pop_front();
    return !opus.empty();
}
