"""本地离线中文声纹识别服务（sherpa-onnx 3D-Speaker CAM++ 16kHz）。

设计目标（主人 + 陌生访客场景）：
1. 复用 LocalAsrService._decode_wav_to_16k_float32，与 SenseVoice ASR 共享同一份 16kHz WAV，
   单句 CPU 推理 ~50-80ms，零外部 API Key、零额外依赖；
2. 隐私红线：只计算并落库不可逆的 192 维 L2 归一化特征向量（Embedding），不保留原始音频；
3. 防误判机制：
   - 能量 VAD 自动剔除首尾静音并统计真实有效发声时长（voiced_ms）；
   - 有效语音 < 1100ms（如“嗯”“好的”）返回 role='too_short'，由调用方维持会话粘性，不误踢主人；
   - 三段相似度判定：sim >= owner_threshold -> owner；guest_threshold <= sim < owner_threshold -> uncertain；
     sim < guest_threshold -> guest（陌生访客硬隔离）；
   - 多模板融合（质心 0.65 + 最近注册样本最大相似度 0.35），兼容语速与轻微嗓音波动。
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from app.services.asr_service import LocalAsrService

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_DEFAULT_SPEAKER_MODEL = (
    _BACKEND_DIR / "asr_models" / "speaker" / "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
)

SpeakerRole = Literal[
    "owner",
    "uncertain",
    "guest",
    "unenrolled",
    "disabled",
    "too_short",
    "unavailable",
]

DEFAULT_OWNER_THRESHOLD = 0.60
DEFAULT_GUEST_THRESHOLD = 0.42
MIN_VERIFY_VOICED_MS = 1100
MIN_ENROLL_VOICED_MS = 1000
MAX_STORED_TEMPLATES = 5


@dataclass(frozen=True)
class VoiceprintExtractResult:
    embeddings: list[list[float]]  # 若录入长音频（>=6s）会自动切分为多段模板
    voiced_ms: int
    duration_ms: int
    model_name: str = "3dspeaker_campplus_zh_16k"


@dataclass(frozen=True)
class VoiceprintMatchResult:
    role: SpeakerRole
    verified_owner: bool
    is_guest: bool
    confidence: float | None
    owner_name: str | None
    duration_ms: int
    voiced_ms: int
    reason: str


class LocalVoiceprintService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._extractor = None
        self._init_error: str | None = None
        self._model_name = "3dspeaker_campplus_zh_16k"

    @staticmethod
    def _resolve_model_path() -> Path:
        override = (os.environ.get("BAIZE_SPEAKER_MODEL_PATH") or "").strip()
        if override:
            return Path(override)
        return _DEFAULT_SPEAKER_MODEL

    @staticmethod
    def _to_safe_cpp_path(path: Path) -> str:
        """在 Windows 中文路径下优先转相对 ASCII 路径或 8.3 短路径，避免 C++ fopen 编码问题。"""
        resolved = path.resolve()
        try:
            rel = resolved.relative_to(Path.cwd().resolve())
            rel_str = rel.as_posix()
            if rel_str.isascii():
                return rel_str
        except Exception:
            pass
        if os.name == "nt":
            try:
                import ctypes  # noqa: PLC0415

                buf = ctypes.create_unicode_buffer(1024)
                ret = ctypes.windll.kernel32.GetShortPathNameW(str(resolved), buf, len(buf))
                if ret > 0 and buf.value.isascii():
                    return buf.value
            except Exception:
                pass
        return str(resolved)

    def is_model_present(self) -> bool:
        return self._resolve_model_path().is_file()

    def ensure_loaded(self) -> bool:
        if self._extractor is not None:
            return True
        with self._lock:
            if self._extractor is not None:
                return True
            model_path = self._resolve_model_path()
            if not model_path.is_file():
                self._init_error = f"声纹模型文件缺失：{model_path}"
                logger.warning(self._init_error)
                return False
            try:
                import sherpa_onnx  # noqa: PLC0415

                threads = min(4, max(1, (os.cpu_count() or 4) // 2))
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=self._to_safe_cpp_path(model_path),
                    num_threads=threads,
                    debug=False,
                    provider="cpu",
                )
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                self._model_name = model_path.stem
                self._init_error = None
                logger.info(
                    "3D-Speaker CAM++ 本地中文声纹引擎加载完成（dim=%s, threads=%s）",
                    self._extractor.dim,
                    threads,
                )
                return True
            except Exception as exc:
                self._init_error = f"加载声纹识别模型失败: {exc}"
                logger.exception(self._init_error)
                return False

    @property
    def status(self) -> dict[str, object]:
        return {
            "ready": self._extractor is not None,
            "model_present": self.is_model_present(),
            "model_name": self._model_name,
            "engine": "sherpa-3dspeaker-campplus",
            "error": self._init_error,
        }

    @staticmethod
    def _extract_voiced_samples(samples: np.ndarray, sample_rate: int = 16000) -> tuple[np.ndarray, int]:
        """基于自适应帧能量剔除首尾静音与纯空白段，返回有效人声波形及毫秒时长。"""
        import numpy as np  # noqa: PLC0415

        if samples.size == 0:
            return samples, 0

        frame_len = max(1, int(sample_rate * 0.02))  # 20ms
        num_frames = samples.size // frame_len
        if num_frames <= 0:
            return samples, int(round(samples.size * 1000.0 / sample_rate))

        trimmed = samples[: num_frames * frame_len].reshape(num_frames, frame_len)
        rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
        peak_rms = float(np.max(rms)) if rms.size else 0.0
        if peak_rms < 0.004:
            # 几乎为纯静音底噪
            return np.zeros(0, dtype=np.float32), 0

        # 动态阈值：取峰值 10% 与绝对底噪门限 0.008 的较大值
        thr = max(0.008, peak_rms * 0.10)
        active = rms >= thr
        voiced_frames = int(np.sum(active))
        voiced_ms = voiced_frames * 20

        # 保留连续发声起止范围（两端各留 100ms 上下文防切词尾）
        indices = np.where(active)[0]
        if indices.size == 0:
            return np.zeros(0, dtype=np.float32), 0
        start_f = max(0, int(indices[0]) - 5)
        end_f = min(num_frames, int(indices[-1]) + 6)
        clipped = np.ascontiguousarray(samples[start_f * frame_len : end_f * frame_len], dtype=np.float32)
        return clipped, voiced_ms

    @staticmethod
    def _l2_normalize(vec: list[float] | np.ndarray) -> list[float]:
        import numpy as np  # noqa: PLC0415

        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(arr))
        if norm <= 1e-8:
            raise ValueError("声纹特征向量范数为零，请靠近麦克风重新录制")
        return [round(float(x), 6) for x in (arr / norm)]

    @staticmethod
    def compute_centroid(templates: list[list[float]]) -> list[float]:
        import numpy as np  # noqa: PLC0415

        if not templates:
            raise ValueError("声纹模板为空")
        mat = np.asarray(templates, dtype=np.float32)
        mean_vec = np.mean(mat, axis=0)
        return LocalVoiceprintService._l2_normalize(mean_vec)

    @staticmethod
    def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
        import numpy as np  # noqa: PLC0415

        a = np.asarray(vec_a, dtype=np.float32).reshape(-1)
        b = np.asarray(vec_b, dtype=np.float32).reshape(-1)
        if a.size == 0 or a.size != b.size:
            return 0.0
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom <= 1e-8:
            return 0.0
        sim = float(np.dot(a, b) / denom)
        return max(-1.0, min(1.0, sim))

    def _compute_embedding_from_samples(self, samples: np.ndarray) -> list[float]:
        if not self.ensure_loaded() or self._extractor is None:
            raise RuntimeError(self._init_error or "声纹识别引擎未就绪")
        with self._lock:
            stream = self._extractor.create_stream()
            stream.accept_waveform(16000, samples)
            stream.input_finished()
            if not self._extractor.is_ready(stream):
                raise ValueError("有效人声过短，无法提取声纹特征")
            raw_emb = self._extractor.compute(stream)
        return self._l2_normalize(raw_emb)

    def extract_for_enrollment(self, wav_bytes: bytes) -> VoiceprintExtractResult:
        """提取用于主人声纹注册的 L2 归一化特征向量；若为 6~12s 长音频自动切分多模板增强稳健性。"""
        if not wav_bytes:
            raise ValueError("上传音频为空")
        samples, duration_ms = LocalAsrService._decode_wav_to_16k_float32(wav_bytes)
        voiced, voiced_ms = self._extract_voiced_samples(samples, 16000)
        if voiced_ms < MIN_ENROLL_VOICED_MS:
            raise ValueError(
                f"有效人声仅 {voiced_ms / 1000.0:.1f} 秒，请自然清晰朗读完整一句（建议 2~5 秒）"
            )

        embeddings: list[list[float]] = []
        # 若用户一次上传较长录音（如老版认主向导 8~10 秒），切分为至多 3 段形成多模板
        if voiced.size >= 16000 * 6:
            seg_count = min(3, max(2, int(voiced.size // (16000 * 3))))
            seg_len = voiced.size // seg_count
            for idx in range(seg_count):
                seg = voiced[idx * seg_len : (idx + 1) * seg_len]
                if seg.size >= 16000:
                    embeddings.append(self._compute_embedding_from_samples(seg))
        if not embeddings:
            embeddings.append(self._compute_embedding_from_samples(voiced))

        return VoiceprintExtractResult(
            embeddings=embeddings,
            voiced_ms=voiced_ms,
            duration_ms=duration_ms,
            model_name=self._model_name,
        )

    def verify_against_owner(
        self,
        wav_bytes: bytes,
        *,
        owner_embedding: list[float] | None,
        sample_embeddings: list[list[float]] | None = None,
        owner_name: str | None = None,
        enabled: bool = True,
        owner_threshold: float = DEFAULT_OWNER_THRESHOLD,
        guest_threshold: float = DEFAULT_GUEST_THRESHOLD,
        samples_16k: np.ndarray | None = None,
        duration_ms: int | None = None,
    ) -> VoiceprintMatchResult:
        """将当前音频与已注册主人声纹进行三段式比对（owner / uncertain / guest）。"""
        if not enabled:
            return VoiceprintMatchResult(
                role="disabled",
                verified_owner=False,
                is_guest=False,
                confidence=None,
                owner_name=owner_name,
                duration_ms=duration_ms or 0,
                voiced_ms=0,
                reason="访客声纹保护已关闭",
            )
        if not owner_embedding:
            return VoiceprintMatchResult(
                role="unenrolled",
                verified_owner=False,
                is_guest=False,
                confidence=None,
                owner_name=owner_name,
                duration_ms=duration_ms or 0,
                voiced_ms=0,
                reason="尚未录入主人声纹",
            )
        if not self.ensure_loaded():
            return VoiceprintMatchResult(
                role="unavailable",
                verified_owner=False,
                is_guest=False,
                confidence=None,
                owner_name=owner_name,
                duration_ms=duration_ms or 0,
                voiced_ms=0,
                reason=self._init_error or "声纹识别引擎未就绪",
            )

        if samples_16k is None:
            samples_16k, duration_ms = LocalAsrService._decode_wav_to_16k_float32(wav_bytes)
        dur = duration_ms or int(round(samples_16k.size * 1000.0 / 16000.0))
        voiced, voiced_ms = self._extract_voiced_samples(samples_16k, 16000)

        # 短句保护（<1.1s 如“嗯”“好的”）：跳过重判，通知调用方沿用会话粘性
        if voiced_ms < MIN_VERIFY_VOICED_MS:
            return VoiceprintMatchResult(
                role="too_short",
                verified_owner=False,
                is_guest=False,
                confidence=None,
                owner_name=owner_name,
                duration_ms=dur,
                voiced_ms=voiced_ms,
                reason=f"有效人声较短（{voiced_ms}ms），沿用当前对话身份",
            )

        probe_emb = self._compute_embedding_from_samples(voiced)
        centroid_sim = self.cosine_similarity(probe_emb, owner_embedding)

        valid_templates = [t for t in (sample_embeddings or []) if isinstance(t, list) and len(t) == len(probe_emb)]
        if valid_templates:
            max_tpl_sim = max(self.cosine_similarity(probe_emb, t) for t in valid_templates)
            fused_sim = 0.65 * centroid_sim + 0.35 * max_tpl_sim
        else:
            fused_sim = centroid_sim

        score = round(max(0.0, min(1.0, fused_sim)), 4)

        if score >= owner_threshold:
            return VoiceprintMatchResult(
                role="owner",
                verified_owner=True,
                is_guest=False,
                confidence=score,
                owner_name=owner_name,
                duration_ms=dur,
                voiced_ms=voiced_ms,
                reason=f"声纹匹配为主人本人（相似度 {int(round(score * 100))}%）",
            )
        if score >= guest_threshold:
            return VoiceprintMatchResult(
                role="uncertain",
                verified_owner=False,
                is_guest=False,
                confidence=score,
                owner_name=owner_name,
                duration_ms=dur,
                voiced_ms=voiced_ms,
                reason=f"声音特征处于灰区（相似度 {int(round(score * 100))}%），暂不透露私密记忆并温和核实",
            )
        return VoiceprintMatchResult(
            role="guest",
            verified_owner=False,
            is_guest=True,
            confidence=score,
            owner_name=owner_name,
            duration_ms=dur,
            voiced_ms=voiced_ms,
            reason=f"声纹与主人不匹配（相似度 {int(round(score * 100))}%），已自动切换访客隐私隔离模式",
        )


voiceprint_service = LocalVoiceprintService()
