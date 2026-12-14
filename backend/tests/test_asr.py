"""本地中文 ASR 服务单元测试（WAV 解码 / 重采样 / 标签清洗 / 空音频安全处理）。"""

import io
import wave

import numpy as np

from app.services.asr_service import LocalAsrService


def _make_sine_wav(sample_rate: int = 16000, channels: int = 1, duration_sec: float = 0.5) -> bytes:
    t = np.linspace(0, duration_sec, int(sample_rate * duration_sec), endpoint=False)
    samples = (np.sin(2 * np.pi * 440.0 * t) * 10000.0).astype(np.int16)
    if channels == 2:
        samples = np.column_stack([samples, samples]).reshape(-1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def test_decode_wav_mono_16k_and_stereo_48k_resample():
    wav16 = _make_sine_wav(sample_rate=16000, channels=1, duration_sec=0.5)
    pcm16, dur16 = LocalAsrService._decode_wav_to_16k_float32(wav16)
    assert pcm16.dtype == np.float32
    assert len(pcm16) == 8000
    assert dur16 == 500

    wav48 = _make_sine_wav(sample_rate=48000, channels=2, duration_sec=0.5)
    pcm48, dur48 = LocalAsrService._decode_wav_to_16k_float32(wav48)
    assert pcm48.dtype == np.float32
    assert abs(len(pcm48) - 8000) <= 4
    assert dur48 == 500


def test_clean_sense_voice_tags_and_punctuation_only():
    txt, emo = LocalAsrService._clean_text_and_emotion(
        "<|zh|><|HAPPY|><|Speech|><|withitn|>今天答辩通过了好开心！",
        None,
    )
    assert txt == "今天答辩通过了好开心！"
    assert emo == "HAPPY"

    empty_txt, _ = LocalAsrService._clean_text_and_emotion("<|zh|><|NEUTRAL|> 。， ", None)
    assert empty_txt == ""
