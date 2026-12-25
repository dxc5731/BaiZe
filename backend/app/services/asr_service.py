"""本地离线中文语音识别服务（sherpa-onnx SenseVoiceSmall int8）。

特点：
- 零外部 API Key、零系统依赖，专为 Android AudioRecord + VAD 上传的 16kHz WAV 设计；
- 自动支持任意声道/采样率 PCM WAV 解码与 16kHz 重采样；
- 在 Windows 中文路径下优先使用相对 ASCII 路径避免 C++ ifstream 编码问题；
- 内置线程锁保证单实例模型在并发请求下安全复用。
"""

from __future__ import annotations

import io
import logging
import os
import re
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)

_TAG_PATTERN = re.compile(r"<\|([^|]+)\|>")
_BACKEND_DIR = Path(__file__).resolve().parents[2]
_DEFAULT_MODEL_DIR = _BACKEND_DIR / "asr_models" / "sense-voice"


@dataclass(frozen=True)
class AsrResult:
    text: str
    emotion: str | None
    duration_ms: int
    engine: str = "sherpa-sense-voice"


class LocalAsrService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._recognizer = None
        self._init_error: str | None = None

    @staticmethod
    def _resolve_model_paths() -> tuple[Path, Path]:
        override_dir = (os.environ.get("BAIZE_ASR_MODEL_DIR") or "").strip()
        base = Path(override_dir) if override_dir else _DEFAULT_MODEL_DIR
        model_path = base / "model.int8.onnx"
        if not model_path.is_file():
            alt = base / "model.onnx"
            if alt.is_file():
                model_path = alt
        tokens_path = base / "tokens.txt"
        return model_path, tokens_path

    @staticmethod
    def _to_safe_cpp_path(path: Path) -> str:
        """在 Windows 下尽量转为相对当前工作目录的纯 ASCII 路径，规避 C++ ANSI fopen 编码问题。"""
        try:
            rel = path.resolve().relative_to(Path.cwd().resolve())
            rel_str = rel.as_posix()
            if rel_str.isascii():
                return rel_str
        except Exception:
            pass
        return str(path.resolve())

    def is_model_present(self) -> bool:
        model_path, tokens_path = self._resolve_model_paths()
        return model_path.is_file() and tokens_path.is_file()

    def ensure_loaded(self) -> bool:
        if self._recognizer is not None:
            return True
        with self._lock:
            if self._recognizer is not None:
                return True
            model_path, tokens_path = self._resolve_model_paths()
            if not model_path.is_file() or not tokens_path.is_file():
                self._init_error = f"ASR 模型文件缺失：{model_path}"
                logger.warning(self._init_error)
                return False
            try:
                import sherpa_onnx  # noqa: PLC0415

                threads = min(4, max(1, (os.cpu_count() or 4) // 2))
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=self._to_safe_cpp_path(model_path),
                    tokens=self._to_safe_cpp_path(tokens_path),
                    num_threads=threads,
                    sample_rate=16000,
                    language="zh",
                    use_itn=True,
                    provider="cpu",
                )
                self._init_error = None
                logger.info("SenseVoice 本地中文 ASR 引擎加载完成（threads=%s）", threads)
                return True
            except Exception as exc:
                self._init_error = f"加载 SenseVoice ASR 失败: {exc}"
                logger.exception(self._init_error)
                return False

    @property
    def status(self) -> dict[str, object]:
        return {
            "ready": self._recognizer is not None,
            "model_present": self.is_model_present(),
            "engine": "sherpa-sense-voice",
            "error": self._init_error,
        }

    @staticmethod
    def _decode_wav_to_16k_float32(wav_bytes: bytes) -> tuple[np.ndarray, int]:
        try:
            import numpy as np  # noqa: PLC0415
        except ImportError as exc:
            raise RuntimeError("本地语音识别缺少依赖 numpy，请先安装后再使用") from exc

        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frame_count = wf.getnframes()
            raw = wf.readframes(frame_count)

        if frame_count <= 0 or sample_rate <= 0:
            return np.zeros(0, dtype=np.float32), 0

        if sample_width == 2:
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif sample_width == 1:
            audio = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif sample_width == 4:
            audio = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"不支持的 WAV 位深: {sample_width * 8}bit")

        if channels > 1:
            audio = audio.reshape(-1, channels).mean(axis=1)

        duration_ms = int(round(len(audio) * 1000.0 / sample_rate))

        if sample_rate != 16000:
            try:
                from math import gcd  # noqa: PLC0415
                from scipy.signal import resample_poly  # noqa: PLC0415

                g = gcd(16000, sample_rate)
                audio = resample_poly(audio, 16000 // g, sample_rate // g).astype(np.float32)
            except ImportError:
                target_len = max(1, int(round(len(audio) * 16000.0 / sample_rate)))
                x_old = np.linspace(0.0, 1.0, num=len(audio), endpoint=False)
                x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
                audio = np.interp(x_new, x_old, audio).astype(np.float32)

        return np.ascontiguousarray(audio, dtype=np.float32), duration_ms

    @staticmethod
    def _clean_text_and_emotion(raw_text: str, raw_emotion: str | None) -> tuple[str, str | None]:
        emotion = (raw_emotion or "").strip().strip("<|>").upper() or None
        tags = _TAG_PATTERN.findall(raw_text or "")
        if not emotion:
            for tag in tags:
                up = tag.strip().upper()
                if up in {"HAPPY", "SAD", "ANGRY", "NEUTRAL", "FEARFUL", "DISGUSTED", "SURPRISED"}:
                    emotion = up
                    break
        cleaned = _TAG_PATTERN.sub("", raw_text or "").strip()
        # 过滤仅含单个标点或空白的无效识别结果
        if cleaned and all(ch in "，。！？、,.!?~～…· " for ch in cleaned):
            cleaned = ""
        return cleaned, emotion

    def transcribe_samples_16k(
        self,
        samples: np.ndarray,
        duration_ms: int,
        language: str = "zh",
    ) -> AsrResult:
        if samples.size < 1600:  # < 100ms
            return AsrResult(text="", emotion=None, duration_ms=duration_ms)
        if not self.ensure_loaded() or self._recognizer is None:
            raise RuntimeError(self._init_error or "本地语音识别引擎未就绪")

        with self._lock:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(16000, samples)
            self._recognizer.decode_stream(stream)
            res = stream.result
            raw_text = getattr(res, "text", "") or ""
            raw_emotion = getattr(res, "emotion", None)

        text, emotion = self._clean_text_and_emotion(raw_text, raw_emotion)
        return AsrResult(text=text, emotion=emotion, duration_ms=duration_ms)

    def transcribe_wav_bytes(self, wav_bytes: bytes, language: str = "zh") -> AsrResult:
        if not wav_bytes:
            return AsrResult(text="", emotion=None, duration_ms=0)
        if not self.ensure_loaded() or self._recognizer is None:
            raise RuntimeError(self._init_error or "本地语音识别引擎未就绪")

        samples, duration_ms = self._decode_wav_to_16k_float32(wav_bytes)
        return self.transcribe_samples_16k(samples, duration_ms, language=language)


asr_service = LocalAsrService()
