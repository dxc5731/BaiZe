#ifndef WAKE_WORD_H
#define WAKE_WORD_H

#include <string>
#include <vector>
#include <functional>

#include "audio_codec.h"

class WakeWord {
public:
    virtual ~WakeWord() = default;

    virtual bool Initialize(AudioCodec* codec) = 0;
    virtual void Feed(const std::vector<int16_t>& data) = 0;
    virtual void OnWakeWordDetected(std::function<void(const std::string& wake_word)> callback) = 0;
    virtual void Start() = 0;
    virtual void Stop() = 0;
    virtual size_t GetFeedSize() = 0;
    virtual void EncodeWakeWordData() = 0;
    virtual bool GetWakeWordOpus(std::vector<uint8_t>& opus) = 0;
    virtual const std::string& GetLastDetectedWakeWord() const = 0;

    virtual void SetBargeInMode(bool speaking_mode) { (void)speaking_mode; }
    virtual bool WasNaturalBargeIn() const { return false; }
    virtual std::vector<int16_t> ConsumeBargeInPreRollPcm() { return {}; }

    virtual bool UpdateWakeWord(const std::string& pinyin, const std::string& display_cn) {
        (void)pinyin;
        (void)display_cn;
        return false;
    }
    virtual bool ResetWakeWordToDefault() { return false; }
    virtual std::string GetWakeWordDisplay() const { return ""; }
    virtual std::string GetWakeWordPinyin() const { return ""; }
};

#endif
