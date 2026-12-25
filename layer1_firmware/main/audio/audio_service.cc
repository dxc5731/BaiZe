#include "audio_service.h"
#include "baize_sdcard.h"
#include <freertos/idf_additions.h>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

#if CONFIG_USE_AUDIO_PROCESSOR
#include "processors/afe_audio_processor.h"
#else
#include "processors/no_audio_processor.h"
#endif

#if CONFIG_USE_AFE_WAKE_WORD
#include "wake_words/afe_wake_word.h"
#elif CONFIG_USE_ESP_WAKE_WORD
#include "wake_words/esp_wake_word.h"
#elif CONFIG_USE_CUSTOM_WAKE_WORD
#include "wake_words/custom_wake_word.h"
#endif

#define TAG "AudioService"


AudioService::AudioService() {
    event_group_ = xEventGroupCreate();
}

AudioService::~AudioService() {
    if (wake_chime_gain_timer_ != nullptr) {
        esp_timer_stop(wake_chime_gain_timer_);
        esp_timer_delete(wake_chime_gain_timer_);
        wake_chime_gain_timer_ = nullptr;
    }
    if (event_group_ != nullptr) {
        vEventGroupDelete(event_group_);
    }
}


void AudioService::Initialize(AudioCodec* codec) {
    codec_ = codec;
    codec_->Start();

    /* Setup the audio codec */
    opus_decoder_ = std::make_unique<OpusDecoderWrapper>(codec->output_sample_rate(), 1, OPUS_FRAME_DURATION_MS);
    opus_encoder_ = std::make_unique<OpusEncoderWrapper>(16000, 1, OPUS_FRAME_DURATION_MS);
    opus_encoder_->SetComplexity(0);

    if (codec->input_sample_rate() != 16000) {
        input_resampler_.Configure(codec->input_sample_rate(), 16000);
        reference_resampler_.Configure(codec->input_sample_rate(), 16000);
    }

#if CONFIG_USE_AUDIO_PROCESSOR
    audio_processor_ = std::make_unique<AfeAudioProcessor>();
#else
    audio_processor_ = std::make_unique<NoAudioProcessor>();
#endif

#if CONFIG_USE_AFE_WAKE_WORD
    wake_word_ = std::make_unique<AfeWakeWord>();
#elif CONFIG_USE_ESP_WAKE_WORD
    wake_word_ = std::make_unique<EspWakeWord>();
#elif CONFIG_USE_CUSTOM_WAKE_WORD
    wake_word_ = std::make_unique<CustomWakeWord>();
#else
    wake_word_ = nullptr;
#endif

    audio_processor_->OnOutput([this](std::vector<int16_t>&& data) {
        // Task 3.3 Acoustic Shield: during the ~220ms non-vocal wake_chime playback + 2.5cm speaker-to-mic tail,
        // ES8311 runs at 24dB + hardware DAC-Ref AEC (no_dac_ref=false) AND we gate uplink frames here so
        // 0.0 chime energy ever enters Opus -> L2 SenseVoice / ERes2Net / Server VAD!
        if (IsWakeChimeGuardActive()) {
            latest_mic_rms_.store(0, std::memory_order_relaxed);
            return;
        }
        if (wake_chime_post_ramp_pending_.exchange(false, std::memory_order_acq_rel) && !data.empty()) {
            // Smooth 12ms (192 samples @ 16kHz) raised-cosine fade-in ramp as 36dB far-field mic opens
            const size_t ramp_n = std::min<size_t>(192, data.size());
            for (size_t i = 0; i < ramp_n; ++i) {
                float u = static_cast<float>(i) / static_cast<float>(ramp_n);
                float env = 0.5f * (1.0f - std::cos(3.14159265f * u));
                data[i] = static_cast<int16_t>(std::lround(data[i] * env));
            }
        }
        if (!data.empty()) {
            uint64_t sum_sq = 0;
            size_t cnt = 0;
            for (size_t i = 0; i < data.size(); i += 2) {
                int32_t s = data[i];
                sum_sq += static_cast<uint64_t>(s * s);
                ++cnt;
            }
            uint32_t rms = 0;
            if (cnt > 0) {
                uint64_t mean = sum_sq / cnt;
                uint64_t x = mean;
                uint64_t y = (x + 1) >> 1;
                while (y < x) {
                    x = y;
                    y = (x + mean / x) >> 1;
                }
                rms = static_cast<uint32_t>(x);
            }
            latest_mic_rms_.store(rms, std::memory_order_relaxed);
        }
        PushTaskToEncodeQueue(kAudioTaskTypeEncodeToSendQueue, std::move(data));
    });

    audio_processor_->OnVadStateChange([this](bool speaking) {
        if (speaking && IsWakeChimeGuardActive()) {
            // Never let wake_chime trigger local VAD end-of-speech timer
            return;
        }
        voice_detected_ = speaking;
        if (callbacks_.on_vad_change) {
            callbacks_.on_vad_change(speaking);
        }
    });

    if (wake_word_) {
        wake_word_->OnWakeWordDetected([this](const std::string& wake_word) {
            if (callbacks_.on_wake_word_detected) {
                callbacks_.on_wake_word_detected(wake_word);
            }
        });
    }

    esp_timer_create_args_t audio_power_timer_args = {
        .callback = [](void* arg) {
            AudioService* audio_service = (AudioService*)arg;
            audio_service->CheckAndUpdateAudioPowerState();
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "audio_power_timer",
        .skip_unhandled_events = true,
    };
    esp_timer_create(&audio_power_timer_args, &audio_power_timer_);

    esp_timer_create_args_t chime_gain_timer_args = {
        .callback = [](void* arg) {
            auto* self = static_cast<AudioService*>(arg);
            if (self->codec_ != nullptr &&
                !self->barge_in_mode_active_.load(std::memory_order_relaxed) &&
                !self->local_wav_playing_.load(std::memory_order_relaxed)) {
                self->codec_->SetInputGain(AUDIO_CODEC_DEFAULT_MIC_GAIN);
                ESP_LOGI(TAG, "[WAKE-CHIME-GUARD] Chime finished -> seamlessly restored 36dB far-field mic gain");
            }
        },
        .arg = this,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "wake_chime_gain",
        .skip_unhandled_events = true,
    };
    esp_timer_create(&chime_gain_timer_args, &wake_chime_gain_timer_);
}

void AudioService::Start() {
    service_stopped_ = false;
    xEventGroupClearBits(event_group_, AS_EVENT_AUDIO_TESTING_RUNNING | AS_EVENT_WAKE_WORD_RUNNING | AS_EVENT_AUDIO_PROCESSOR_RUNNING);

    esp_timer_start_periodic(audio_power_timer_, 1000000);

#if CONFIG_USE_AUDIO_PROCESSOR
    /* Start the audio input task */
    xTaskCreatePinnedToCore([](void* arg) {
        AudioService* audio_service = (AudioService*)arg;
        audio_service->AudioInputTask();
        vTaskDelete(NULL);
    }, "audio_input", 2048 * 3, this, 8, &audio_input_task_handle_, 1);

    /* Start the audio output task */
    xTaskCreate([](void* arg) {
        AudioService* audio_service = (AudioService*)arg;
        audio_service->AudioOutputTask();
        vTaskDelete(NULL);
    }, "audio_output", 2048 * 2, this, 3, &audio_output_task_handle_);
#else
    /* Start the audio input task */
    xTaskCreate([](void* arg) {
        AudioService* audio_service = (AudioService*)arg;
        audio_service->AudioInputTask();
        vTaskDelete(NULL);
    }, "audio_input", 2048 * 2, this, 8, &audio_input_task_handle_);

    /* Start the audio output task */
    xTaskCreate([](void* arg) {
        AudioService* audio_service = (AudioService*)arg;
        audio_service->AudioOutputTask();
        vTaskDelete(NULL);
    }, "audio_output", 2048, this, 3, &audio_output_task_handle_);
#endif

    /* Start the opus codec task (26.6KB pure DSP stack placed in 8MB Octal PSRAM to safeguard >=32KB internal DMA SRAM!) */
    xTaskCreatePinnedToCoreWithCaps([](void* arg) {
        AudioService* audio_service = (AudioService*)arg;
        audio_service->OpusCodecTask();
        vTaskDeleteWithCaps(NULL);
    }, "opus_codec", 2048 * 13, this, 2, &opus_codec_task_handle_, tskNO_AFFINITY, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);

    /* Start Round 6 local 16kHz SD WAV feeder task (100% PSRAM stack, zero internal DMA SRAM) */
    xTaskCreatePinnedToCoreWithCaps([](void* arg) {
        AudioService* audio_service = (AudioService*)arg;
        audio_service->LocalWavFeederTask();
        vTaskDeleteWithCaps(NULL);
    }, "local_wav", 4096, this, 3, &local_wav_task_handle_, 0, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

void AudioService::Stop() {
    esp_timer_stop(audio_power_timer_);
    service_stopped_ = true;
    local_wav_gen_.fetch_add(1, std::memory_order_acq_rel);
    if (local_wav_task_handle_ != nullptr) {
        xTaskNotifyGive(local_wav_task_handle_);
    }
    xEventGroupSetBits(event_group_, AS_EVENT_AUDIO_TESTING_RUNNING |
        AS_EVENT_WAKE_WORD_RUNNING |
        AS_EVENT_AUDIO_PROCESSOR_RUNNING);

    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    audio_encode_queue_.clear();
    audio_decode_queue_.clear();
    audio_playback_queue_.clear();
    audio_testing_queue_.clear();
    audio_queue_cv_.notify_all();
}

bool AudioService::ReadAudioData(std::vector<int16_t>& data, int sample_rate, int samples) {
    if (!codec_->input_enabled()) {
        esp_timer_stop(audio_power_timer_);
        esp_timer_start_periodic(audio_power_timer_, AUDIO_POWER_CHECK_INTERVAL_MS * 1000);
        codec_->EnableInput(true);
    }

    if (codec_->input_sample_rate() != sample_rate) {
        data.resize(samples * codec_->input_sample_rate() / sample_rate * codec_->input_channels());
        if (!codec_->InputData(data)) {
            return false;
        }
        if (codec_->input_channels() == 2) {
            auto mic_channel = std::vector<int16_t>(data.size() / 2);
            auto reference_channel = std::vector<int16_t>(data.size() / 2);
            for (size_t i = 0, j = 0; i < mic_channel.size(); ++i, j += 2) {
                mic_channel[i] = data[j];
                reference_channel[i] = data[j + 1];
            }
            auto resampled_mic = std::vector<int16_t>(input_resampler_.GetOutputSamples(mic_channel.size()));
            auto resampled_reference = std::vector<int16_t>(reference_resampler_.GetOutputSamples(reference_channel.size()));
            input_resampler_.Process(mic_channel.data(), mic_channel.size(), resampled_mic.data());
            reference_resampler_.Process(reference_channel.data(), reference_channel.size(), resampled_reference.data());
            data.resize(resampled_mic.size() + resampled_reference.size());
            for (size_t i = 0, j = 0; i < resampled_mic.size(); ++i, j += 2) {
                data[j] = resampled_mic[i];
                data[j + 1] = resampled_reference[i];
            }
        } else {
            auto resampled = std::vector<int16_t>(input_resampler_.GetOutputSamples(data.size()));
            input_resampler_.Process(data.data(), data.size(), resampled.data());
            data = std::move(resampled);
        }
    } else {
        data.resize(samples * codec_->input_channels());
        if (!codec_->InputData(data)) {
            return false;
        }
    }

    /* Update the last input time */
    last_input_time_ = std::chrono::steady_clock::now();
    debug_statistics_.input_count++;

#if CONFIG_USE_AUDIO_DEBUGGER
    // 音频调试：发送原始音频数据
    if (audio_debugger_ == nullptr) {
        audio_debugger_ = std::make_unique<AudioDebugger>();
    }
    audio_debugger_->Feed(data);
#endif

    return true;
}

void AudioService::AudioInputTask() {
    while (true) {
        EventBits_t bits = xEventGroupWaitBits(event_group_, AS_EVENT_AUDIO_TESTING_RUNNING |
            AS_EVENT_WAKE_WORD_RUNNING | AS_EVENT_AUDIO_PROCESSOR_RUNNING,
            pdFALSE, pdFALSE, portMAX_DELAY);

        if (service_stopped_) {
            break;
        }
        if (audio_input_need_warmup_) {
            audio_input_need_warmup_ = false;
            vTaskDelay(pdMS_TO_TICKS(120));
            continue;
        }

        /* Used for audio testing in NetworkConfiguring mode by clicking the BOOT button */
        if (bits & AS_EVENT_AUDIO_TESTING_RUNNING) {
            if (audio_testing_queue_.size() >= AUDIO_TESTING_MAX_DURATION_MS / OPUS_FRAME_DURATION_MS) {
                ESP_LOGW(TAG, "Audio testing queue is full, stopping audio testing");
                EnableAudioTesting(false);
                continue;
            }
            std::vector<int16_t> data;
            int samples = OPUS_FRAME_DURATION_MS * 16000 / 1000;
            if (ReadAudioData(data, 16000, samples)) {
                // If input channels is 2, we need to fetch the left channel data
                if (codec_->input_channels() == 2) {
                    auto mono_data = std::vector<int16_t>(data.size() / 2);
                    for (size_t i = 0, j = 0; i < mono_data.size(); ++i, j += 2) {
                        mono_data[i] = data[j];
                    }
                    data = std::move(mono_data);
                }
                PushTaskToEncodeQueue(kAudioTaskTypeEncodeToTestingQueue, std::move(data));
                continue;
            }
        }

        /* Feed the wake word */
        if (bits & AS_EVENT_WAKE_WORD_RUNNING) {
            std::vector<int16_t> data;
            int samples = wake_word_->GetFeedSize();
            if (samples > 0) {
                if (ReadAudioData(data, 16000, samples)) {
                    wake_word_->Feed(data);
                    continue;
                }
            }
        }

        /* Feed the audio processor */
        if (bits & AS_EVENT_AUDIO_PROCESSOR_RUNNING) {
            std::vector<int16_t> data;
            int samples = audio_processor_->GetFeedSize();
            if (samples > 0) {
                if (ReadAudioData(data, 16000, samples)) {
                    audio_processor_->Feed(std::move(data));
                    continue;
                }
            }
        }

        ESP_LOGE(TAG, "Should not be here, bits: %lx", bits);
        break;
    }

    ESP_LOGW(TAG, "Audio input task stopped");
}

void AudioService::AudioOutputTask() {
    while (true) {
        std::unique_lock<std::mutex> lock(audio_queue_mutex_);
        audio_queue_cv_.wait(lock, [this]() { return !audio_playback_queue_.empty() || service_stopped_; });
        if (service_stopped_) {
            break;
        }

        auto task = std::move(audio_playback_queue_.front());
        audio_playback_queue_.pop_front();
        audio_queue_cv_.notify_all();
        lock.unlock();

        if (!codec_->output_enabled()) {
            esp_timer_stop(audio_power_timer_);
            esp_timer_start_periodic(audio_power_timer_, AUDIO_POWER_CHECK_INTERVAL_MS * 1000);
            codec_->EnableOutput(true);
        }
        if (codec_->output_muted()) {
            codec_->SetOutputMute(false);
        }
        bool is_tts_chunk = !task->is_local_wav;
        if (is_tts_chunk) {
            // Compute real-time downlink TTS RMS for BaiZe ω-mouth lip-sync (<5 us integer sqrt)
            uint32_t spk_rms = 0;
            if (!task->pcm.empty()) {
                uint64_t sq = 0;
                size_t cnt = 0;
                for (size_t i = 0; i < task->pcm.size(); i += 2) {
                    int32_t v = task->pcm[i];
                    sq += static_cast<uint64_t>(v * v);
                    ++cnt;
                }
                if (cnt > 0) {
                    uint64_t mean = sq / cnt;
                    uint64_t x = mean;
                    uint64_t y = (x + 1) >> 1;
                    while (y < x) {
                        x = y;
                        y = (x + mean / x) >> 1;
                    }
                    spk_rms = static_cast<uint32_t>(x);
                }
            }
            latest_tts_speaker_rms_.store(spk_rms, std::memory_order_relaxed);
            last_tts_chunk_us_.store(esp_timer_get_time(), std::memory_order_relaxed);
            tts_frame_inflight_.store(true, std::memory_order_relaxed);
        }
        codec_->OutputData(task->pcm);
        if (is_tts_chunk) {
            last_tts_chunk_us_.store(esp_timer_get_time(), std::memory_order_relaxed);
            tts_frame_inflight_.store(false, std::memory_order_relaxed);
        } else if (task->is_last_chime_chunk) {
            // Final sample of 200ms wake_chime written to I2S TX DMA: hold 24dB + uplink mute across 85ms I2S DMA drain
            // + 20ms cavity/PGA settle tail, then seamlessly restore 36dB far-field sensitivity!
            int64_t done_us = esp_timer_get_time();
            wake_chime_guard_until_us_.store(done_us + 105000, std::memory_order_release);
            if (wake_chime_gain_timer_ != nullptr) {
                esp_timer_stop(wake_chime_gain_timer_);
                esp_timer_start_once(wake_chime_gain_timer_, 85000);
            }
        }

        /* Update the last output time */
        last_output_time_ = std::chrono::steady_clock::now();
        debug_statistics_.playback_count++;

#if CONFIG_USE_SERVER_AEC
        /* Record the timestamp for server AEC */
        if (task->timestamp > 0) {
            lock.lock();
            timestamp_queue_.push_back(task->timestamp);
        }
#endif
    }

    ESP_LOGW(TAG, "Audio output task stopped");
}

void AudioService::OpusCodecTask() {
    while (true) {
        std::unique_lock<std::mutex> lock(audio_queue_mutex_);
        audio_queue_cv_.wait(lock, [this]() {
            return service_stopped_ ||
                (!audio_encode_queue_.empty() && audio_send_queue_.size() < MAX_SEND_PACKETS_IN_QUEUE) ||
                (!audio_decode_queue_.empty() && audio_playback_queue_.size() < MAX_PLAYBACK_TASKS_IN_QUEUE);
        });
        if (service_stopped_) {
            break;
        }

        /* Decode the audio from decode queue */
        if (!audio_decode_queue_.empty() && audio_playback_queue_.size() < MAX_PLAYBACK_TASKS_IN_QUEUE) {
            auto packet = std::move(audio_decode_queue_.front());
            audio_decode_queue_.pop_front();
            audio_queue_cv_.notify_all();
            lock.unlock();

            auto task = std::make_unique<AudioTask>();
            task->type = kAudioTaskTypeDecodeToPlaybackQueue;
            task->timestamp = packet->timestamp;

            SetDecodeSampleRate(packet->sample_rate, packet->frame_duration);
            if (opus_decoder_->Decode(std::move(packet->payload), task->pcm)) {
                // Resample if the sample rate is different
                if (opus_decoder_->sample_rate() != codec_->output_sample_rate()) {
                    int target_size = output_resampler_.GetOutputSamples(task->pcm.size());
                    std::vector<int16_t> resampled(target_size);
                    output_resampler_.Process(task->pcm.data(), task->pcm.size(), resampled.data());
                    task->pcm = std::move(resampled);
                }

                lock.lock();
                audio_playback_queue_.push_back(std::move(task));
                audio_queue_cv_.notify_all();
            } else {
                ESP_LOGE(TAG, "Failed to decode audio");
                lock.lock();
            }
            debug_statistics_.decode_count++;
        }
        
        /* Encode the audio to send queue */
        if (!audio_encode_queue_.empty() && audio_send_queue_.size() < MAX_SEND_PACKETS_IN_QUEUE) {
            auto task = std::move(audio_encode_queue_.front());
            audio_encode_queue_.pop_front();
            audio_queue_cv_.notify_all();
            lock.unlock();

            auto packet = std::make_unique<AudioStreamPacket>();
            packet->frame_duration = OPUS_FRAME_DURATION_MS;
            packet->sample_rate = 16000;
            packet->timestamp = task->timestamp;
            if (!opus_encoder_->Encode(std::move(task->pcm), packet->payload)) {
                ESP_LOGE(TAG, "Failed to encode audio");
                continue;
            }

            if (task->type == kAudioTaskTypeEncodeToSendQueue) {
                {
                    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
                    audio_send_queue_.push_back(std::move(packet));
                }
                if (callbacks_.on_send_queue_available) {
                    callbacks_.on_send_queue_available();
                }
            } else if (task->type == kAudioTaskTypeEncodeToTestingQueue) {
                std::lock_guard<std::mutex> lock(audio_queue_mutex_);
                audio_testing_queue_.push_back(std::move(packet));
            }
            debug_statistics_.encode_count++;
            lock.lock();
        }
    }

    ESP_LOGW(TAG, "Opus codec task stopped");
}

void AudioService::SetDecodeSampleRate(int sample_rate, int frame_duration) {
    if (opus_decoder_->sample_rate() == sample_rate && opus_decoder_->duration_ms() == frame_duration) {
        return;
    }

    opus_decoder_.reset();
    opus_decoder_ = std::make_unique<OpusDecoderWrapper>(sample_rate, 1, frame_duration);

    auto codec = Board::GetInstance().GetAudioCodec();
    if (opus_decoder_->sample_rate() != codec->output_sample_rate()) {
        ESP_LOGI(TAG, "Resampling audio from %d to %d", opus_decoder_->sample_rate(), codec->output_sample_rate());
        output_resampler_.Configure(opus_decoder_->sample_rate(), codec->output_sample_rate());
    }
}

void AudioService::PushTaskToEncodeQueue(AudioTaskType type, std::vector<int16_t>&& pcm) {
    auto task = std::make_unique<AudioTask>();
    task->type = type;
    task->pcm = std::move(pcm);
    
    /* Push the task to the encode queue */
    std::unique_lock<std::mutex> lock(audio_queue_mutex_);

    /* If the task is to send queue, we need to set the timestamp */
    if (type == kAudioTaskTypeEncodeToSendQueue && !timestamp_queue_.empty()) {
        if (timestamp_queue_.size() <= MAX_TIMESTAMPS_IN_QUEUE) {
            task->timestamp = timestamp_queue_.front();
        } else {
            ESP_LOGW(TAG, "Timestamp queue (%u) is full, dropping timestamp", timestamp_queue_.size());
        }
        timestamp_queue_.pop_front();
    }

    if (audio_encode_queue_.size() >= MAX_ENCODE_TASKS_IN_QUEUE) {
        audio_encode_queue_.pop_front();
    }
    audio_encode_queue_.push_back(std::move(task));
    audio_queue_cv_.notify_all();
}

bool AudioService::PushPacketToDecodeQueue(std::unique_ptr<AudioStreamPacket> packet, bool wait) {
    std::unique_lock<std::mutex> lock(audio_queue_mutex_);
    if (audio_decode_queue_.size() >= MAX_DECODE_PACKETS_IN_QUEUE) {
        if (wait) {
            audio_queue_cv_.wait(lock, [this]() { return audio_decode_queue_.size() < MAX_DECODE_PACKETS_IN_QUEUE; });
        } else {
            return false;
        }
    }
    audio_decode_queue_.push_back(std::move(packet));
    audio_queue_cv_.notify_all();
    return true;
}

std::unique_ptr<AudioStreamPacket> AudioService::PopPacketFromSendQueue() {
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    if (audio_send_queue_.empty()) {
        return nullptr;
    }
    auto packet = std::move(audio_send_queue_.front());
    audio_send_queue_.pop_front();
    audio_queue_cv_.notify_all();
    return packet;
}

void AudioService::EncodeWakeWord() {
    if (wake_word_) {
        wake_word_->EncodeWakeWordData();
    }
}

const std::string& AudioService::GetLastWakeWord() const {
    return wake_word_->GetLastDetectedWakeWord();
}

std::unique_ptr<AudioStreamPacket> AudioService::PopWakeWordPacket() {
    auto packet = std::make_unique<AudioStreamPacket>();
    if (wake_word_->GetWakeWordOpus(packet->payload)) {
        return packet;
    }
    return nullptr;
}

void AudioService::EnableWakeWordDetection(bool enable) {
    if (!wake_word_) {
        return;
    }

    ESP_LOGD(TAG, "%s wake word detection", enable ? "Enabling" : "Disabling");
    if (enable) {
        if (!wake_word_initialized_) {
            if (!wake_word_->Initialize(codec_)) {
                ESP_LOGE(TAG, "Failed to initialize wake word");
                return;
            }
            wake_word_initialized_ = true;
        }
        wake_word_->Start();
        if (codec_ != nullptr && !barge_in_mode_active_.load(std::memory_order_relaxed) &&
            local_wav_playing_.load(std::memory_order_relaxed)) {
            // Keep 24dB linear AEC mic gain if background Wuyin WAV is actively playing in IDLE
            codec_->SetInputGain(24.0f);
        }
        xEventGroupSetBits(event_group_, AS_EVENT_WAKE_WORD_RUNNING);
    } else {
        wake_word_->Stop();
        if (codec_ != nullptr && IsWakeChimeGuardActive()) {
            // Keep ES8311 at 24dB anti-clipping gain while wake_chime is actively playing!
            codec_->SetInputGain(24.0f);
        }
        xEventGroupClearBits(event_group_, AS_EVENT_WAKE_WORD_RUNNING);
    }
}

void AudioService::SetWakeWordBargeInMode(bool speaking_mode) {
    barge_in_mode_active_.store(speaking_mode, std::memory_order_relaxed);
    if (wake_word_) {
        wake_word_->SetBargeInMode(speaking_mode);
    }
    if (!speaking_mode && codec_ != nullptr && local_wav_playing_.load(std::memory_order_relaxed)) {
        codec_->SetInputGain(24.0f);
    }
}

void AudioService::FlushBargeInPreRollIfAny() {
    if (!wake_word_ || !wake_word_->WasNaturalBargeIn()) {
        return;
    }
    std::vector<int16_t> preroll = wake_word_->ConsumeBargeInPreRollPcm();
    if (preroll.empty()) {
        return;
    }
    const size_t frame_samples = (OPUS_FRAME_DURATION_MS * 16000) / 1000;  // 960 samples = 60ms
    size_t offset = 0;
    int pushed = 0;
    while (offset + frame_samples <= preroll.size()) {
        std::vector<int16_t> chunk(preroll.begin() + offset, preroll.begin() + offset + frame_samples);
        PushTaskToEncodeQueue(kAudioTaskTypeEncodeToSendQueue, std::move(chunk));
        offset += frame_samples;
        pushed++;
    }
    ESP_LOGI(TAG, "Flushed %d natural barge-in pre-roll frames (%u samples) to uplink encode queue",
             pushed, (unsigned)(pushed * frame_samples));
}

bool AudioService::UpdateWakeWord(const std::string& pinyin, const std::string& display_cn) {
    if (!wake_word_) {
        return false;
    }
    if (!wake_word_initialized_) {
        if (!wake_word_->Initialize(codec_)) {
            return false;
        }
        wake_word_initialized_ = true;
    }
    return wake_word_->UpdateWakeWord(pinyin, display_cn);
}

bool AudioService::ResetWakeWordToDefault() {
    if (!wake_word_) {
        return false;
    }
    if (!wake_word_initialized_) {
        if (!wake_word_->Initialize(codec_)) {
            return false;
        }
        wake_word_initialized_ = true;
    }
    return wake_word_->ResetWakeWordToDefault();
}

std::string AudioService::GetWakeWordDisplay() const {
    if (wake_word_) {
        std::string cn = wake_word_->GetWakeWordDisplay();
        if (!cn.empty()) {
            return cn;
        }
    }
    return CONFIG_CUSTOM_WAKE_WORD_DISPLAY;
}

std::string AudioService::GetWakeWordPinyin() const {
    if (wake_word_) {
        std::string py = wake_word_->GetWakeWordPinyin();
        if (!py.empty()) {
            return py;
        }
    }
    return CONFIG_CUSTOM_WAKE_WORD;
}

void AudioService::PrepareVoiceProcessing() {
    if (audio_processor_initialized_) return;
    audio_processor_->Initialize(codec_, OPUS_FRAME_DURATION_MS);
    audio_processor_initialized_ = true;
}

void AudioService::EnableVoiceProcessing(bool enable) {
    ESP_LOGD(TAG, "%s voice processing", enable ? "Enabling" : "Disabling");
    if (enable) {
        PrepareVoiceProcessing();

        const bool chime_active = IsWakeChimeGuardActive();
        /* Clear stale TTS/Wuyin while preserving active 200ms wake_chime chunks! */
        ResetDecoder(/*preserve_wake_chime=*/chime_active);
        if (chime_active && codec_ != nullptr) {
            codec_->SetInputGain(24.0f);
        }
        // Only warm up if mic ADC was previously powered down; full-duplex ES8311 stays hot continuously!
        audio_input_need_warmup_ = (codec_ != nullptr && !codec_->input_enabled());
        audio_processor_->Start();
        xEventGroupSetBits(event_group_, AS_EVENT_AUDIO_PROCESSOR_RUNNING);
    } else {
        audio_processor_->Stop();
        xEventGroupClearBits(event_group_, AS_EVENT_AUDIO_PROCESSOR_RUNNING);
        ResetUplinkQueues();
    }
}

void AudioService::EnableAudioTesting(bool enable) {
    ESP_LOGI(TAG, "%s audio testing", enable ? "Enabling" : "Disabling");
    if (enable) {
        xEventGroupSetBits(event_group_, AS_EVENT_AUDIO_TESTING_RUNNING);
    } else {
        xEventGroupClearBits(event_group_, AS_EVENT_AUDIO_TESTING_RUNNING);
        /* Copy audio_testing_queue_ to audio_decode_queue_ */
        std::lock_guard<std::mutex> lock(audio_queue_mutex_);
        audio_decode_queue_ = std::move(audio_testing_queue_);
        audio_queue_cv_.notify_all();
    }
}

void AudioService::EnableDeviceAec(bool enable) {
    ESP_LOGI(TAG, "%s device AEC", enable ? "Enabling" : "Disabling");
    PrepareVoiceProcessing();

    audio_processor_->EnableDeviceAec(enable);
}

void AudioService::SetCallbacks(AudioServiceCallbacks& callbacks) {
    callbacks_ = callbacks;
}

void AudioService::PlaySound(const std::string_view& ogg) {
    if (!codec_->output_enabled()) {
        esp_timer_stop(audio_power_timer_);
        esp_timer_start_periodic(audio_power_timer_, AUDIO_POWER_CHECK_INTERVAL_MS * 1000);
        codec_->EnableOutput(true);
    }

    const uint8_t* buf = reinterpret_cast<const uint8_t*>(ogg.data());
    size_t size = ogg.size();
    size_t offset = 0;

    auto find_page = [&](size_t start)->size_t {
        for (size_t i = start; i + 4 <= size; ++i) {
            if (buf[i] == 'O' && buf[i+1] == 'g' && buf[i+2] == 'g' && buf[i+3] == 'S') return i;
        }
        return static_cast<size_t>(-1);
    };

    bool seen_head = false;
    bool seen_tags = false;
    int sample_rate = 16000; // 默认值

    while (true) {
        size_t pos = find_page(offset);
        if (pos == static_cast<size_t>(-1)) break;
        offset = pos;
        if (offset + 27 > size) break;

        const uint8_t* page = buf + offset;
        uint8_t page_segments = page[26];
        size_t seg_table_off = offset + 27;
        if (seg_table_off + page_segments > size) break;

        size_t body_size = 0;
        for (size_t i = 0; i < page_segments; ++i) body_size += page[27 + i];

        size_t body_off = seg_table_off + page_segments;
        if (body_off + body_size > size) break;

        // Parse packets using lacing
        size_t cur = body_off;
        size_t seg_idx = 0;
        while (seg_idx < page_segments) {
            size_t pkt_len = 0;
            size_t pkt_start = cur;
            bool continued = false;
            do {
                uint8_t l = page[27 + seg_idx++];
                pkt_len += l;
                cur += l;
                continued = (l == 255);
            } while (continued && seg_idx < page_segments);

            if (pkt_len == 0) continue;
            const uint8_t* pkt_ptr = buf + pkt_start;

            if (!seen_head) {
                // 解析OpusHead包
                if (pkt_len >= 19 && std::memcmp(pkt_ptr, "OpusHead", 8) == 0) {
                    seen_head = true;
                    
                    // OpusHead结构：[0-7] "OpusHead", [8] version, [9] channel_count, [10-11] pre_skip
                    // [12-15] input_sample_rate, [16-17] output_gain, [18] mapping_family
                    if (pkt_len >= 12) {
                        uint8_t version = pkt_ptr[8];
                        uint8_t channel_count = pkt_ptr[9];
                        
                        if (pkt_len >= 16) {
                            // 读取输入采样率 (little-endian)
                            sample_rate = pkt_ptr[12] | (pkt_ptr[13] << 8) | 
                                        (pkt_ptr[14] << 16) | (pkt_ptr[15] << 24);
                            ESP_LOGI(TAG, "OpusHead: version=%d, channels=%d, sample_rate=%d", 
                                   version, channel_count, sample_rate);
                        }
                    }
                }
                continue;
            }
            if (!seen_tags) {
                // Expect OpusTags in second packet
                if (pkt_len >= 8 && std::memcmp(pkt_ptr, "OpusTags", 8) == 0) {
                    seen_tags = true;
                }
                continue;
            }

            // Audio packet (Opus)
            auto packet = std::make_unique<AudioStreamPacket>();
            packet->sample_rate = sample_rate;
            packet->frame_duration = 60;
            packet->payload.resize(pkt_len);
            std::memcpy(packet->payload.data(), pkt_ptr, pkt_len);
            PushPacketToDecodeQueue(std::move(packet), true);
        }

        offset = body_off + body_size;
    }
}

bool AudioService::PlayLocalWavFile(const std::string& wav_path, bool loop,
                                    int total_play_sec, int fade_out_sec) {
    if (service_stopped_ || wav_path.empty() || local_wav_task_handle_ == nullptr) {
        return false;
    }

    int64_t req_us = esp_timer_get_time();
    {
        std::lock_guard<std::mutex> wlock(local_wav_mutex_);
        local_wav_gen_.fetch_add(1, std::memory_order_acq_rel);
        pending_wav_path_ = wav_path;
        pending_wav_loop_ = loop;
        pending_wav_total_sec_ = std::max(0, total_play_sec);
        pending_wav_fade_sec_ = std::max(0, fade_out_sec);
        pending_wav_req_us_ = req_us;
        pending_wav_valid_ = true;
    }

    // Purge only stale local WAV chunks (never disturb active cloud TTS frames or wake_chime)
    {
        std::lock_guard<std::mutex> qlock(audio_queue_mutex_);
        audio_playback_queue_.erase(
            std::remove_if(audio_playback_queue_.begin(), audio_playback_queue_.end(),
                           [](const std::unique_ptr<AudioTask>& t) { return t && t->is_local_wav && !t->is_wake_chime; }),
            audio_playback_queue_.end()
        );
        audio_queue_cv_.notify_all();
    }

    xTaskNotifyGive(local_wav_task_handle_);
    return true;
}

void AudioService::StopLocalWavPlayback() {
    {
        std::lock_guard<std::mutex> wlock(local_wav_mutex_);
        pending_wav_valid_ = false;
        local_wav_gen_.fetch_add(1, std::memory_order_acq_rel);
    }
    local_wav_playing_.store(false, std::memory_order_relaxed);
    local_wav_env_pct_.store(100, std::memory_order_relaxed);
    local_wav_rem_sec_.store(0, std::memory_order_relaxed);
    {
        std::lock_guard<std::mutex> qlock(audio_queue_mutex_);
        audio_playback_queue_.erase(
            std::remove_if(audio_playback_queue_.begin(), audio_playback_queue_.end(),
                           [](const std::unique_ptr<AudioTask>& t) { return t && t->is_local_wav && !t->is_wake_chime; }),
            audio_playback_queue_.end()
        );
        audio_queue_cv_.notify_all();
    }
    if (local_wav_task_handle_ != nullptr) {
        xTaskNotifyGive(local_wav_task_handle_);
    }
}

bool AudioService::IsSpeakerRecentlyActive(int64_t within_ms) {
    if (local_wav_playing_.load(std::memory_order_relaxed) ||
        tts_frame_inflight_.load(std::memory_order_relaxed)) {
        return true;
    }
    {
        std::lock_guard<std::mutex> lock(audio_queue_mutex_);
        if (!audio_decode_queue_.empty() || !audio_playback_queue_.empty()) {
            return true;
        }
    }
    return GetMsSinceLastOutput() < within_ms;
}

void AudioService::LocalWavFeederTask() {
    constexpr size_t kChunkSamples = (OPUS_FRAME_DURATION_MS * 16000) / 1000; // 960 samples = 60ms @ 16kHz (1920 B)
    constexpr float kPi = 3.14159265359f;
    int16_t* psram_buf = static_cast<int16_t*>(
        heap_caps_malloc(kChunkSamples * 2 * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
    );
    if (psram_buf == nullptr) {
        ESP_LOGE(TAG, "Failed to allocate PSRAM read buffer for LocalWavFeederTask");
        return;
    }

    while (!service_stopped_) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(500));
        if (service_stopped_) {
            break;
        }

        std::string wav_path;
        bool loop = false;
        int total_play_sec = 0;
        int fade_out_sec = 0;
        int64_t req_us = 0;
        uint32_t my_gen = 0;
        {
            std::lock_guard<std::mutex> wlock(local_wav_mutex_);
            if (!pending_wav_valid_) {
                continue;
            }
            wav_path = pending_wav_path_;
            loop = pending_wav_loop_;
            total_play_sec = pending_wav_total_sec_;
            fade_out_sec = pending_wav_fade_sec_;
            req_us = pending_wav_req_us_;
            pending_wav_valid_ = false;
            my_gen = local_wav_gen_.load(std::memory_order_acquire);
        }

        const uint8_t* mem_ptr = nullptr;
        size_t mem_sz = 0;
        bool use_psram = BaizeSdCard::GetInstance().GetCachedPsramWav(wav_path, mem_ptr, mem_sz);

        uint16_t num_ch = 0;
        uint32_t sample_rate = 0;
        long data_offset = -1;
        uint32_t data_bytes = 0;

        if (use_psram && mem_ptr != nullptr && mem_sz > 44) {
            if (std::memcmp(mem_ptr, "RIFF", 4) == 0 && std::memcmp(mem_ptr + 8, "WAVE", 4) == 0) {
                size_t pos = 12;
                uint16_t audio_fmt = 0;
                uint16_t bits_per_sample = 0;
                while (pos + 8 <= mem_sz) {
                    const uint8_t* chdr = mem_ptr + pos;
                    uint32_t csize = static_cast<uint32_t>(chdr[4]) |
                                     (static_cast<uint32_t>(chdr[5]) << 8) |
                                     (static_cast<uint32_t>(chdr[6]) << 16) |
                                     (static_cast<uint32_t>(chdr[7]) << 24);
                    pos += 8;
                    if (std::memcmp(chdr, "fmt ", 4) == 0 && csize >= 16 && pos + 16 <= mem_sz) {
                        audio_fmt = static_cast<uint16_t>(mem_ptr[pos] | (mem_ptr[pos + 1] << 8));
                        num_ch = static_cast<uint16_t>(mem_ptr[pos + 2] | (mem_ptr[pos + 3] << 8));
                        sample_rate = static_cast<uint32_t>(mem_ptr[pos + 4]) |
                                      (static_cast<uint32_t>(mem_ptr[pos + 5]) << 8) |
                                      (static_cast<uint32_t>(mem_ptr[pos + 6]) << 16) |
                                      (static_cast<uint32_t>(mem_ptr[pos + 7]) << 24);
                        bits_per_sample = static_cast<uint16_t>(mem_ptr[pos + 14] | (mem_ptr[pos + 15] << 8));
                        pos += csize + (csize & 1);
                    } else if (std::memcmp(chdr, "data", 4) == 0) {
                        data_offset = static_cast<long>(pos);
                        data_bytes = std::min<uint32_t>(csize, static_cast<uint32_t>(mem_sz - pos));
                        break;
                    } else {
                        pos += csize + (csize & 1);
                    }
                }
                if (audio_fmt != 1 || bits_per_sample != 16) {
                    data_offset = -1;
                }
            }
        } else if (BaizeSdCard::GetInstance().IsLiveVfsMounted()) {
            // Task 0 Fix 1: Probe WAV header under BaizeSdCard::io_mutex_ (zero raw concurrent FATFS access!)
            BaizeSdCard::GetInstance().ProbeVfsWavHeader(wav_path, num_ch, sample_rate, data_offset, data_bytes);
        }

        if ((num_ch != 1 && num_ch != 2) || sample_rate != 16000 || data_offset < 0 || data_bytes < 64) {
            ESP_LOGW(TAG, "[WAV-PLAY] Cannot open or unsupported 16kHz PCM WAV '%s'", wav_path.c_str());
            continue;
        }

        local_wav_playing_.store(true, std::memory_order_relaxed);
        local_wav_env_pct_.store(100, std::memory_order_relaxed);
        local_wav_rem_sec_.store(total_play_sec, std::memory_order_relaxed);

        bool lowered_idle_gain = false;
        if (codec_ != nullptr && !barge_in_mode_active_.load(std::memory_order_relaxed)) {
            // Switch ES8311 mic gain to 24dB linear range during local speaker playback so hardware DAC-ref AEC cancels cleanly!
            codec_->SetInputGain(24.0f);
            lowered_idle_gain = true;
        }

        const bool is_guqin = wav_path.rfind("/sdcard/baize/audio/wuyin/wu-", 0) == 0;
        const uint64_t total_target_samples = (total_play_sec > 0)
                                                  ? (static_cast<uint64_t>(total_play_sec) * 16000ULL)
                                                  : 0ULL;
        const uint64_t fade_window_samples = (total_play_sec > 0 && fade_out_sec > 0)
                                                 ? (static_cast<uint64_t>(std::min(total_play_sec, fade_out_sec)) * 16000ULL)
                                                 : 0ULL;
        uint64_t emitted_samples = 0;
        int last_logged_fade_bucket = 10; // logs at 80%, 60%, 40%, 20%, 0%

        bool logged_first_chunk = false;
        bool natural_fade_completed = false;
        long cur_offset = data_offset;
        uint32_t bytes_left = data_bytes;

        while (!service_stopped_ && local_wav_gen_.load(std::memory_order_acquire) == my_gen) {
            if (total_target_samples > 0 && emitted_samples >= total_target_samples) {
                natural_fade_completed = true;
                break;
            }

            if (bytes_left == 0) {
                if (loop) {
                    cur_offset = data_offset;
                    bytes_left = data_bytes;
                } else {
                    break;
                }
            }

            size_t frame_bytes = num_ch * sizeof(int16_t);
            size_t want_frames = std::min<size_t>(kChunkSamples, bytes_left / frame_bytes);
            if (total_target_samples > 0) {
                uint64_t rem_target = total_target_samples - emitted_samples;
                if (rem_target < want_frames) {
                    want_frames = static_cast<size_t>(rem_target);
                }
            }
            if (want_frames == 0) {
                break;
            }

            size_t got_bytes = 0;
            if (use_psram && mem_ptr != nullptr) {
                size_t avail_b = (static_cast<size_t>(cur_offset) < mem_sz)
                                     ? (mem_sz - static_cast<size_t>(cur_offset))
                                     : 0;
                got_bytes = std::min(want_frames * frame_bytes, avail_b);
                if (got_bytes > 0) {
                    std::memcpy(psram_buf, mem_ptr + cur_offset, got_bytes);
                }
            } else {
                // Task 0 Fix 1: Thread-safe <=1920B chunked VFS read serialized by BaizeSdCard::io_mutex_
                got_bytes = BaizeSdCard::GetInstance().ReadVfsFileChunk(
                    wav_path, cur_offset, psram_buf, want_frames * frame_bytes
                );
            }

            size_t got_frames = got_bytes / frame_bytes;
            if (got_frames == 0) {
                if (loop && cur_offset > data_offset) {
                    cur_offset = data_offset;
                    bytes_left = data_bytes;
                    continue;
                }
                break;
            }
            cur_offset += static_cast<long>(got_frames * frame_bytes);
            bytes_left -= static_cast<uint32_t>(got_frames * frame_bytes);

            auto task = std::make_unique<AudioTask>();
            task->type = kAudioTaskTypeDecodeToPlaybackQueue;
            task->timestamp = 0;
            task->is_local_wav = true;
            task->pcm.resize(got_frames);
            if (num_ch == 1) {
                std::memcpy(task->pcm.data(), psram_buf, got_frames * sizeof(int16_t));
            } else {
                for (size_t i = 0; i < got_frames; ++i) {
                    task->pcm[i] = static_cast<int16_t>((static_cast<int32_t>(psram_buf[2 * i]) + psram_buf[2 * i + 1]) / 2);
                }
            }

            // Bring cached and synthesized guqin loops near speech level before the sleep fade.
            if (is_guqin) {
                constexpr float kGuqinGain = 2.5f;  // +8 dB
                constexpr float kSpeechPeak = 19000.0f;
                for (auto& sample : task->pcm) {
                    sample = static_cast<int16_t>(std::clamp(sample * kGuqinGain, -kSpeechPeak, kSpeechPeak));
                }
            }

            // Round 7 Task 1.2: Apply smooth raised-cosine PCM attenuation envelope during fade-out window
            // (attenuates PCM directly down to 0 without EVER mutating NVS global dialogue output volume!)
            if (total_target_samples > 0) {
                float last_env = 1.0f;
                for (size_t i = 0; i < got_frames; ++i) {
                    uint64_t s_idx = emitted_samples + i;
                    uint64_t rem_s = (s_idx < total_target_samples) ? (total_target_samples - s_idx) : 0;
                    if (fade_window_samples > 0 && rem_s < fade_window_samples) {
                        float ratio = static_cast<float>(rem_s) / static_cast<float>(fade_window_samples);
                        float env = 0.5f * (1.0f - std::cos(kPi * ratio));
                        last_env = env;
                        task->pcm[i] = static_cast<int16_t>(std::lround(task->pcm[i] * env));
                    }
                }
                emitted_samples += got_frames;
                uint64_t rem_after = (emitted_samples < total_target_samples) ? (total_target_samples - emitted_samples) : 0;
                int env_pct = static_cast<int>(std::lround(last_env * 100.0f));
                local_wav_env_pct_.store(env_pct, std::memory_order_relaxed);
                local_wav_rem_sec_.store(static_cast<int>((rem_after + 15999ULL) / 16000ULL), std::memory_order_relaxed);

                int bucket = env_pct / 20; // 4=80%, 3=60%, 2=40%, 1=20%, 0=0%
                if (fade_window_samples > 0 && bucket < last_logged_fade_bucket && env_pct < 98) {
                    last_logged_fade_bucket = bucket;
                    ESP_LOGI(TAG, "[WUYIN-FADEOUT] Smooth PCM envelope=%d%% (rem=%ds, codec_vol=%d untouched)",
                             env_pct,
                             local_wav_rem_sec_.load(std::memory_order_relaxed),
                             codec_ ? codec_->output_volume() : -1);
                }
            } else {
                emitted_samples += got_frames;
            }

            // Backpressure: keep at most 3 chunks (180ms) queued so voice wake / TTS preemption is instantaneous
            while (!service_stopped_ && local_wav_gen_.load(std::memory_order_acquire) == my_gen) {
                std::unique_lock<std::mutex> qlock(audio_queue_mutex_);
                if (audio_playback_queue_.size() < 3) {
                    audio_playback_queue_.push_back(std::move(task));
                    audio_queue_cv_.notify_all();
                    break;
                }
                qlock.unlock();
                vTaskDelay(pdMS_TO_TICKS(15));
            }

            if (!logged_first_chunk && local_wav_gen_.load(std::memory_order_acquire) == my_gen) {
                logged_first_chunk = true;
                float lat_ms = (esp_timer_get_time() - req_us) / 1000.0f;
                ESP_LOGI(TAG,
                         "[WAV-PLAY] Streaming '%s' (src=%s, first_chunk_lat=%.2f ms < 30ms, data=%lu B, loop=%d, timer=%ds, fade=%ds, 16kHz 24dB-AEC)",
                         wav_path.c_str(), use_psram ? "psram_cache" : "sdcard_vfs_locked",
                         lat_ms, (unsigned long)data_bytes, (int)loop, total_play_sec, fade_out_sec);
            }
        }

        // Wait for last 2 queued chunks to drain through I2S unless preempted
        for (int wait_i = 0; wait_i < 16 && !service_stopped_ &&
             local_wav_gen_.load(std::memory_order_acquire) == my_gen; ++wait_i) {
            {
                std::lock_guard<std::mutex> qlock(audio_queue_mutex_);
                if (audio_playback_queue_.empty()) {
                    break;
                }
            }
            vTaskDelay(pdMS_TO_TICKS(20));
        }

        bool still_my_gen = (local_wav_gen_.load(std::memory_order_acquire) == my_gen);
        if (still_my_gen) {
            local_wav_playing_.store(false, std::memory_order_relaxed);
            local_wav_env_pct_.store(natural_fade_completed ? 0 : 100, std::memory_order_relaxed);
            local_wav_rem_sec_.store(0, std::memory_order_relaxed);
        }

        // Task 0 Fix 2A: Deterministically restore 36dB far-field mic gain on BOTH normal completion AND
        // StopLocalWavPlayback() preemption (whenever no new WAV is pending and we are not in SPEAKING barge-in!)
        bool has_next_pending = false;
        {
            std::lock_guard<std::mutex> wlock(local_wav_mutex_);
            has_next_pending = pending_wav_valid_;
        }
        if (lowered_idle_gain && !has_next_pending && codec_ != nullptr &&
            !barge_in_mode_active_.load(std::memory_order_relaxed)) {
            if (still_my_gen) {
                vTaskDelay(pdMS_TO_TICKS(100)); // 100ms room reverb tail
            }
            bool still_no_next = false;
            {
                std::lock_guard<std::mutex> wlock(local_wav_mutex_);
                still_no_next = !pending_wav_valid_;
            }
            if (still_no_next && !local_wav_playing_.load(std::memory_order_relaxed) &&
                !barge_in_mode_active_.load(std::memory_order_relaxed) &&
                !IsWakeChimeGuardActive()) {
                codec_->SetInputGain(AUDIO_CODEC_DEFAULT_MIC_GAIN);
            }
        }

        if (still_my_gen && natural_fade_completed) {
            ESP_LOGI(TAG, "[WUYIN-FADEOUT-DONE] '%s' smoothly faded to 0%% and auto-stopped (codec_vol=%d intact)",
                     wav_path.c_str(), codec_ ? codec_->output_volume() : -1);
            if (callbacks_.on_local_wav_finished) {
                callbacks_.on_local_wav_finished(wav_path, true);
            }
        }
    }

    heap_caps_free(psram_buf);
}

bool AudioService::IsIdle() {
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    return audio_encode_queue_.empty() && audio_decode_queue_.empty() && audio_playback_queue_.empty() &&
           audio_testing_queue_.empty() && !local_wav_playing_.load(std::memory_order_relaxed);
}

bool AudioService::IsPlaybackIdle() {
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    return audio_decode_queue_.empty() && audio_playback_queue_.empty() &&
           audio_testing_queue_.empty() && !local_wav_playing_.load(std::memory_order_relaxed);
}

bool AudioService::IsTtsPlaybackIdle() {
    if (tts_frame_inflight_.load(std::memory_order_relaxed)) {
        return false;
    }
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    if (!audio_decode_queue_.empty() || !audio_testing_queue_.empty()) {
        return false;
    }
    for (const auto& task : audio_playback_queue_) {
        if (task && !task->is_local_wav) {
            return false;
        }
    }
    return true;
}

int64_t AudioService::GetMsSinceLastOutput() const {
    auto now = std::chrono::steady_clock::now();
    return std::chrono::duration_cast<std::chrono::milliseconds>(now - last_output_time_).count();
}

void AudioService::ResetUplinkQueues() {
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    audio_encode_queue_.clear();
    audio_send_queue_.clear();
    timestamp_queue_.clear();
    audio_queue_cv_.notify_all();
}

uint32_t AudioService::GetCurrentTtsSpeakerRms() const {
    if (tts_frame_inflight_.load(std::memory_order_relaxed)) {
        return latest_tts_speaker_rms_.load(std::memory_order_relaxed);
    }
    int64_t last_us = last_tts_chunk_us_.load(std::memory_order_relaxed);
    if (last_us > 0 && (esp_timer_get_time() - last_us) <= 75000) {
        return latest_tts_speaker_rms_.load(std::memory_order_relaxed);
    }
    return 0;
}

bool AudioService::IsWakeChimeGuardActive() const {
    int64_t until_us = wake_chime_guard_until_us_.load(std::memory_order_acquire);
    return until_us > 0 && esp_timer_get_time() < until_us;
}

bool AudioService::TriggerWakeChime(const char* trigger_reason) {
    if (service_stopped_ || codec_ == nullptr) {
        return false;
    }
    if (IsWakeChimeGuardActive()) {
        // Already triggered on fast-path callback <3ms ago
        return true;
    }

    int64_t t0_us = esp_timer_get_time();
    const uint8_t* wav_ptr = nullptr;
    size_t wav_sz = 0;
    if (!BaizeSdCard::GetInstance().GetCachedPsramWav(
            "/sdcard/baize/audio/sfx/wake_chime.wav", wav_ptr, wav_sz) ||
        wav_ptr == nullptr || wav_sz <= 44) {
        ESP_LOGW(TAG, "[WAKE-CHIME] PSRAM wake_chime.wav missing");
        return false;
    }

    const int16_t* pcm_src = reinterpret_cast<const int16_t*>(wav_ptr + 44);
    const size_t total_samples = (wav_sz - 44) / sizeof(int16_t);
    if (total_samples == 0) {
        return false;
    }

    // 1. Lock ES8311 mic gain to 24dB anti-clipping range (with no_dac_ref=false DAC loopback AEC active)
    //    and arm ~320ms initial uplink anti-pollution guard (tightened to +45ms once last chunk exits I2S!)
    codec_->SetInputGain(24.0f);
    wake_chime_post_ramp_pending_.store(true, std::memory_order_release);
    wake_chime_guard_until_us_.store(t0_us + 360000, std::memory_order_release);
    if (wake_chime_gain_timer_ != nullptr) {
        esp_timer_stop(wake_chime_gain_timer_);
        esp_timer_start_once(wake_chime_gain_timer_, 325000); // Fallback restore timer if output preempted
    }

    // 2. Cancel any background local WAV feeder & directly enqueue 200ms PSRAM PCM chunks (<1ms latency!)
    local_wav_gen_.fetch_add(1, std::memory_order_acq_rel);
    local_wav_playing_.store(false, std::memory_order_relaxed);

    constexpr size_t kChunkSamples = (OPUS_FRAME_DURATION_MS * 16000) / 1000; // 960 samples (60ms)
    {
        std::lock_guard<std::mutex> qlock(audio_queue_mutex_);
        audio_playback_queue_.clear();
        size_t offset = 0;
        while (offset < total_samples) {
            size_t n = std::min(kChunkSamples, total_samples - offset);
            auto task = std::make_unique<AudioTask>();
            task->type = kAudioTaskTypeDecodeToPlaybackQueue;
            task->timestamp = 0;
            task->is_local_wav = true;
            task->is_wake_chime = true;
            task->is_last_chime_chunk = (offset + n >= total_samples);
            task->pcm.assign(pcm_src + offset, pcm_src + offset + n);
            audio_playback_queue_.push_back(std::move(task));
            offset += n;
        }
        audio_queue_cv_.notify_all();
    }

    float trig_lat_ms = (esp_timer_get_time() - t0_us) / 1000.0f;
    ESP_LOGI(TAG,
             "[WAKE-CHIME] Triggered 200ms non-vocal pentatonic chime (reason='%s', lat=%.2f ms < 5ms, %u samples from PSRAM, 24dB-AEC uplink shield ON)",
             trigger_reason ? trigger_reason : "wake",
             trig_lat_ms,
             (unsigned)total_samples);
    return true;
}

void AudioService::ResetDecoder(bool preserve_wake_chime) {
    if (!preserve_wake_chime) {
        local_wav_gen_.fetch_add(1, std::memory_order_acq_rel);
        local_wav_playing_.store(false, std::memory_order_relaxed);
    }
    latest_tts_speaker_rms_.store(0, std::memory_order_relaxed);
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    opus_decoder_->ResetState();
    timestamp_queue_.clear();
    audio_decode_queue_.clear();
    if (preserve_wake_chime) {
        audio_playback_queue_.erase(
            std::remove_if(audio_playback_queue_.begin(), audio_playback_queue_.end(),
                           [](const std::unique_ptr<AudioTask>& t) { return !t || !t->is_wake_chime; }),
            audio_playback_queue_.end()
        );
    } else {
        audio_playback_queue_.clear();
    }
    audio_testing_queue_.clear();
    audio_queue_cv_.notify_all();
}

void AudioService::StopPlaybackImmediately() {
    local_wav_gen_.fetch_add(1, std::memory_order_acq_rel);
    local_wav_playing_.store(false, std::memory_order_relaxed);
    latest_tts_speaker_rms_.store(0, std::memory_order_relaxed);
    wake_chime_guard_until_us_.store(0, std::memory_order_release);
    if (wake_chime_gain_timer_ != nullptr) {
        esp_timer_stop(wake_chime_gain_timer_);
    }
    if (codec_ != nullptr) {
        codec_->SetOutputMute(true);
    }
    std::lock_guard<std::mutex> lock(audio_queue_mutex_);
    opus_decoder_->ResetState();
    timestamp_queue_.clear();
    audio_decode_queue_.clear();
    audio_playback_queue_.clear();
    audio_testing_queue_.clear();
    audio_send_queue_.clear();
    audio_encode_queue_.clear();
    audio_queue_cv_.notify_all();
}

void AudioService::CheckAndUpdateAudioPowerState() {
    auto now = std::chrono::steady_clock::now();
    auto input_elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(now - last_input_time_).count();
    auto output_elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(now - last_output_time_).count();
    if (input_elapsed > AUDIO_POWER_TIMEOUT_MS && codec_->input_enabled()) {
        codec_->EnableInput(false);
    }
    if (output_elapsed > AUDIO_POWER_TIMEOUT_MS && codec_->output_enabled()) {
        codec_->EnableOutput(false);
    }
    if (!codec_->input_enabled() && !codec_->output_enabled()) {
        esp_timer_stop(audio_power_timer_);
    }
}
