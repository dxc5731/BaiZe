#ifndef AUDIO_SERVICE_H
#define AUDIO_SERVICE_H

#include <memory>
#include <deque>
#include <condition_variable>
#include <chrono>
#include <mutex>
#include <atomic>

#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/event_groups.h>
#include <esp_timer.h>

#include <opus_encoder.h>
#include <opus_decoder.h>
#include <opus_resampler.h>

#include "audio_codec.h"
#include "audio_processor.h"
#include "processors/audio_debugger.h"
#include "wake_word.h"
#include "protocol.h"


/*
 * There are two types of audio data flow:
 * 1. (MIC) -> [Processors] -> {Encode Queue} -> [Opus Encoder] -> {Send Queue} -> (Server)
 * 2. (Server) -> {Decode Queue} -> [Opus Decoder] -> {Playback Queue} -> (Speaker)
 *
 * We use one task for MIC / Speaker / Processors, and one task for Opus Encoder / Opus Decoder.
 * 
 * Decode Queue and Send Queue are the main queues, because Opus packets are quite smaller than PCM packets.
 * 
 */

#define OPUS_FRAME_DURATION_MS 60
#define MAX_ENCODE_TASKS_IN_QUEUE 16
#define MAX_PLAYBACK_TASKS_IN_QUEUE 2
#define MAX_DECODE_PACKETS_IN_QUEUE (2400 / OPUS_FRAME_DURATION_MS)
#define MAX_SEND_PACKETS_IN_QUEUE (2400 / OPUS_FRAME_DURATION_MS)
#define AUDIO_TESTING_MAX_DURATION_MS 10000
#define MAX_TIMESTAMPS_IN_QUEUE 3

#define AUDIO_POWER_TIMEOUT_MS 15000
#define AUDIO_POWER_CHECK_INTERVAL_MS 1000


#define AS_EVENT_AUDIO_TESTING_RUNNING      (1 << 0)
#define AS_EVENT_WAKE_WORD_RUNNING          (1 << 1)
#define AS_EVENT_AUDIO_PROCESSOR_RUNNING    (1 << 2)
#define AS_EVENT_PLAYBACK_NOT_EMPTY         (1 << 3)

struct AudioServiceCallbacks {
    std::function<void(void)> on_send_queue_available;
    std::function<void(const std::string&)> on_wake_word_detected;
    std::function<void(bool)> on_vad_change;
    std::function<void(void)> on_audio_testing_queue_full;
    // Round 7: Fired when looped local WAV (e.g. Wuyin sleep companion) naturally completes timed fade-out
    std::function<void(const std::string& wav_path, bool faded_to_zero)> on_local_wav_finished;
};


enum AudioTaskType {
    kAudioTaskTypeEncodeToSendQueue,
    kAudioTaskTypeEncodeToTestingQueue,
    kAudioTaskTypeDecodeToPlaybackQueue,
};

struct AudioTask {
    AudioTaskType type;
    std::vector<int16_t> pcm;
    uint32_t timestamp = 0;
    bool is_local_wav = false;
    bool is_wake_chime = false;
    bool is_last_chime_chunk = false;
};

struct DebugStatistics {
    uint32_t input_count = 0;
    uint32_t decode_count = 0;
    uint32_t encode_count = 0;
    uint32_t playback_count = 0;
};

class AudioService {
public:
    AudioService();
    ~AudioService();

    void Initialize(AudioCodec* codec);
    void Start();
    void Stop();
    void EncodeWakeWord();
    std::unique_ptr<AudioStreamPacket> PopWakeWordPacket();
    const std::string& GetLastWakeWord() const;
    bool IsVoiceDetected() const { return voice_detected_; }
    uint32_t GetLatestMicRms() const { return latest_mic_rms_.load(std::memory_order_relaxed); }
    uint32_t GetCurrentTtsSpeakerRms() const;
    // UI Remake Task 3: <3ms PSRAM non-vocal wake confirmation chime (200ms D5->A5) + 24dB AEC & uplink anti-pollution shield
    bool TriggerWakeChime(const char* trigger_reason = "wake");
    bool IsWakeChimeGuardActive() const;
    bool IsIdle();
    bool IsPlaybackIdle();
    // Round 7 Task 0 Fix 2B: Strict cloud-TTS-only playback check (decoupled from background Wuyin WAV!)
    bool IsTtsPlaybackIdle();
    int64_t GetMsSinceLastOutput() const;
    void ResetUplinkQueues();
    bool IsWakeWordRunning() const { return xEventGroupGetBits(event_group_) & AS_EVENT_WAKE_WORD_RUNNING; }
    bool IsAudioProcessorRunning() const { return xEventGroupGetBits(event_group_) & AS_EVENT_AUDIO_PROCESSOR_RUNNING; }

    void EnableWakeWordDetection(bool enable);
    void SetWakeWordBargeInMode(bool speaking_mode);
    void FlushBargeInPreRollIfAny();
    bool UpdateWakeWord(const std::string& pinyin, const std::string& display_cn);
    bool ResetWakeWordToDefault();
    std::string GetWakeWordDisplay() const;
    std::string GetWakeWordPinyin() const;
    void PrepareVoiceProcessing();
    void EnableVoiceProcessing(bool enable);
    void EnableAudioTesting(bool enable);
    void EnableDeviceAec(bool enable);

    void SetCallbacks(AudioServiceCallbacks& callbacks);

    bool PushPacketToDecodeQueue(std::unique_ptr<AudioStreamPacket> packet, bool wait = false);
    std::unique_ptr<AudioStreamPacket> PopPacketFromSendQueue();
    void PlaySound(const std::string_view& sound);
    // Round 6/7: Stream 16kHz 16-bit Mono PCM WAV directly from /sdcard/baize/audio/... into ES8311 playback queue
    // (zero sample-rate switch, 24dB hardware-referenced AEC compatible, <30ms first chunk, smooth PCM fade-out)
    bool PlayLocalWavFile(const std::string& wav_path, bool loop = false,
                          int total_play_sec = 0, int fade_out_sec = 0);
    void StopLocalWavPlayback();
    bool IsLocalWavPlaying() const { return local_wav_playing_.load(std::memory_order_relaxed); }
    int GetLocalWavFadeEnvelopePct() const { return local_wav_env_pct_.load(std::memory_order_relaxed); }
    int GetLocalWavRemainingSec() const { return local_wav_rem_sec_.load(std::memory_order_relaxed); }
    bool IsSpeakerRecentlyActive(int64_t within_ms = 280);
    bool ReadAudioData(std::vector<int16_t>& data, int sample_rate, int samples);
    void ResetDecoder(bool preserve_wake_chime = false);
    void StopPlaybackImmediately();

private:
    AudioCodec* codec_ = nullptr;
    AudioServiceCallbacks callbacks_;
    std::unique_ptr<AudioProcessor> audio_processor_;
    std::unique_ptr<WakeWord> wake_word_;
    std::unique_ptr<AudioDebugger> audio_debugger_;
    std::unique_ptr<OpusEncoderWrapper> opus_encoder_;
    std::unique_ptr<OpusDecoderWrapper> opus_decoder_;
    OpusResampler input_resampler_;
    OpusResampler reference_resampler_;
    OpusResampler output_resampler_;
    DebugStatistics debug_statistics_;

    EventGroupHandle_t event_group_;

    // Audio encode / decode / local SD WAV streaming
    TaskHandle_t audio_input_task_handle_ = nullptr;
    TaskHandle_t audio_output_task_handle_ = nullptr;
    TaskHandle_t opus_codec_task_handle_ = nullptr;
    TaskHandle_t local_wav_task_handle_ = nullptr;
    std::mutex audio_queue_mutex_;
    std::condition_variable audio_queue_cv_;
    std::mutex local_wav_mutex_;
    std::string pending_wav_path_;
    bool pending_wav_loop_ = false;
    int pending_wav_total_sec_ = 0;
    int pending_wav_fade_sec_ = 0;
    bool pending_wav_valid_ = false;
    int64_t pending_wav_req_us_ = 0;
    std::atomic<uint32_t> local_wav_gen_{0};
    std::atomic<bool> local_wav_playing_{false};
    std::atomic<bool> tts_frame_inflight_{false};
    std::atomic<int> local_wav_env_pct_{100};
    std::atomic<int> local_wav_rem_sec_{0};
    std::atomic<bool> barge_in_mode_active_{false};
    std::deque<std::unique_ptr<AudioStreamPacket>> audio_decode_queue_;
    std::deque<std::unique_ptr<AudioStreamPacket>> audio_send_queue_;
    std::deque<std::unique_ptr<AudioStreamPacket>> audio_testing_queue_;
    std::deque<std::unique_ptr<AudioTask>> audio_encode_queue_;
    std::deque<std::unique_ptr<AudioTask>> audio_playback_queue_;
    // For server AEC
    std::deque<uint32_t> timestamp_queue_;

    bool wake_word_initialized_ = false;
    bool audio_processor_initialized_ = false;
    bool voice_detected_ = false;
    std::atomic<uint32_t> latest_mic_rms_{0};
    std::atomic<uint32_t> latest_tts_speaker_rms_{0};
    std::atomic<int64_t> last_tts_chunk_us_{0};
    std::atomic<int64_t> wake_chime_guard_until_us_{0};
    std::atomic<bool> wake_chime_post_ramp_pending_{false};
    esp_timer_handle_t wake_chime_gain_timer_ = nullptr;
    bool service_stopped_ = true;
    bool audio_input_need_warmup_ = false;

    esp_timer_handle_t audio_power_timer_ = nullptr;
    std::chrono::steady_clock::time_point last_input_time_;
    std::chrono::steady_clock::time_point last_output_time_;

    void AudioInputTask();
    void AudioOutputTask();
    void OpusCodecTask();
    void LocalWavFeederTask();
    void PushTaskToEncodeQueue(AudioTaskType type, std::vector<int16_t>&& pcm);
    void SetDecodeSampleRate(int sample_rate, int frame_duration);
    void CheckAndUpdateAudioPowerState();
};

#endif