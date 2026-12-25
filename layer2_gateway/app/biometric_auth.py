"""BaiZe Layer 2 Independent 1:N Dual-Modal Biometric Authentication Engine (3D-Speaker ERes2Net + InsightFace).

严格落实 Round 4 任务三第 2 项与 CONTRACT_L1_L2_L3.md 第 6 节定案 2 / 定案 4：
1. 100% 国内源本地缓存：所有 ONNX 权重均从 ModelScope（魔搭社区）拉取并缓存至 ``layer2_gateway/models/``，严禁访问 HuggingFace；
2. 线程隔离（契约定案 2）：ONNX 推理统一运行于 ``ThreadPoolExecutor(max_workers=2)``，显式设置 ``intra_op_num_threads=2``；
3. 模型组合：
   - 声纹（16kHz, 512-D）：``3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx``（80 维 Kaldi Povey Fbank + CMN）；
   - 人脸检测+关键点+特征（512-D）：InsightFace ``buffalo_s``（``det_500m.onnx`` SCRFD + ``w600k_mbf.onnx`` MobileFaceNet ArcFace）；
4. 冷启动保护：设备下所有绑定用户均未录入任何样本（底库向量数为 0）时，平滑回退默认主理人 ``default_user_id``；
   一旦任一绑定用户录入正脸或声纹样本，立即启用严格 1:N 生物特征认主；
5. 双模态自适应融合与 3 分钟非对称滞回防抖（契约定案 4）：
   - ① 清晰正脸 + 有效语音：人脸得分 + 声纹得分自适应加权融合；
   - ② 侧身/暗光未检出正脸或 ``vision_privacy=false`` 闭眼态：无缝降级为纯声纹判定；
   - ③ 无声触屏图像触发：自动采用纯人脸判定；
   - 3 分钟连续对话窗口内：短应答（``<1.2s``）默认延续当前主人；仅在检出另一绑定成员高置信特征（``>=0.70``）、
     清晰陌生正脸硬冲突（与当前主人相似度 ``<0.30``）或连续长句陌生声纹冲突时，才切换新 ``user_id`` 或置为 ``is_guest=True``。
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import io
import logging
from pathlib import Path
import threading
import time
from typing import Any, Callable

import av
import cv2
import httpx
import numpy as np
import onnxruntime as ort

from app.config import MODELS_DIR, settings
from app.layer3_client import SpeakerIdentity

logger = logging.getLogger("baize.l2.biometric")

ERES2NET_MODEL_DIR = MODELS_DIR / "3dspeaker-eres2net"
INSIGHTFACE_MODEL_DIR = MODELS_DIR / "insightface-buffalo-s"

ERES2NET_FILENAME = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
SCRFD_DET_FILENAME = "det_500m.onnx"
ARCFACE_REC_FILENAME = "w600k_mbf.onnx"

# ModelScope 国内直连下载地址（严禁使用 huggingface.co）
_ERES2NET_MODELSCOPE_URLS: tuple[str, ...] = (
    "https://modelscope.cn/models/manyeyes/speaker_recognition_task_models_onnx_collection/resolve/master/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
)
_SCRFD_MODELSCOPE_URLS: tuple[str, ...] = (
    "https://modelscope.cn/models/cix/ai_model_hub_25_Q3/resolve/master/models/ComputeVision/Face_Recognition/onnx_scrfd_arcface/model/det_500m.onnx",
)
_ARCFACE_MODELSCOPE_URLS: tuple[str, ...] = (
    "https://modelscope.cn/models/cix/ai_model_hub_25_Q3/resolve/master/models/ComputeVision/Face_Recognition/onnx_scrfd_arcface/model/w600k_mbf.onnx",
)

# InsightFace 标准 112x112 5 点对齐模板（左眼、右眼、鼻尖、左嘴角、右嘴角）
_ARCFACE_REF_KPS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


def l2_normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm < 1e-8:
        return arr
    return arr / norm


def cosine_similarity(vec_a: np.ndarray | None, vec_b: np.ndarray | None) -> float | None:
    if vec_a is None or vec_b is None:
        return None
    a = l2_normalize(vec_a)
    b = l2_normalize(vec_b)
    if a.size == 0 or a.size != b.size:
        return None
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def _download_from_modelscope(urls: tuple[str, ...], dest: Path, min_bytes: int) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size >= min_bytes:
        return dest

    last_err: Exception | None = None
    for url in urls:
        try:
            logger.info("Downloading biometric ONNX model from ModelScope: %s", url)
            tmp = dest.with_suffix(dest.suffix + ".part")
            with httpx.Client(follow_redirects=True, timeout=120.0, trust_env=False) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    with tmp.open("wb") as out:
                        for chunk in resp.iter_bytes(512 * 1024):
                            out.write(chunk)
            if tmp.stat().st_size < min_bytes:
                raise RuntimeError(f"Downloaded file too small: {tmp.stat().st_size} < {min_bytes}")
            tmp.replace(dest)
            return dest
        except Exception as exc:
            last_err = exc
            logger.warning("ModelScope download failed (%s): %s", url, exc)
    raise RuntimeError(f"无法从 ModelScope 获取模型 {dest.name}: {last_err}")


def ensure_biometric_models(
    *,
    eres2net_dir: Path | None = None,
    insightface_dir: Path | None = None,
) -> tuple[Path, Path, Path]:
    e_dir = eres2net_dir or ERES2NET_MODEL_DIR
    i_dir = insightface_dir or INSIGHTFACE_MODEL_DIR
    eres_path = _download_from_modelscope(_ERES2NET_MODELSCOPE_URLS, e_dir / ERES2NET_FILENAME, 20_000_000)
    det_path = _download_from_modelscope(_SCRFD_MODELSCOPE_URLS, i_dir / SCRFD_DET_FILENAME, 1_500_000)
    rec_path = _download_from_modelscope(_ARCFACE_MODELSCOPE_URLS, i_dir / ARCFACE_REC_FILENAME, 8_000_000)
    return eres_path, det_path, rec_path


# ============================================================================
# 1. 3D-Speaker ERes2Net 16kHz 80-dim Kaldi Fbank + Voiced Frame Extraction
# ============================================================================

def _hz_to_mel(hz: float | np.ndarray) -> float | np.ndarray:
    return 2595.0 * np.log10(1.0 + np.asarray(hz) / 700.0)


def _mel_to_hz(mel: float | np.ndarray) -> float | np.ndarray:
    return 700.0 * (10.0 ** (np.asarray(mel) / 2595.0) - 1.0)


def _build_mel_filterbank(
    sample_rate: int = 16000,
    n_fft: int = 512,
    n_mels: int = 80,
    low_freq: float = 20.0,
    high_freq: float = 8000.0,
) -> np.ndarray:
    """构建与 Kaldi MelBanks / 3D-Speaker 完全一致的连续 Mel 斜率滤波器组（消除低频整数 FFT bin 量化死区）。"""
    num_fft_bins = n_fft // 2
    fft_bin_width = float(sample_rate) / float(n_fft)
    mel_low = 1127.0 * np.log(1.0 + low_freq / 700.0)
    mel_high = 1127.0 * np.log(1.0 + high_freq / 700.0)
    mel_freq_delta = (mel_high - mel_low) / float(n_mels + 1)

    bins = np.arange(n_mels, dtype=np.float64)[:, None]
    left_mel = mel_low + bins * mel_freq_delta
    center_mel = mel_low + (bins + 1.0) * mel_freq_delta
    right_mel = mel_low + (bins + 2.0) * mel_freq_delta

    fft_freqs = fft_bin_width * np.arange(num_fft_bins, dtype=np.float64)[None, :]
    mel = 1127.0 * np.log(1.0 + fft_freqs / 700.0)

    up_slope = (mel - left_mel) / (center_mel - left_mel)
    down_slope = (right_mel - mel) / (right_mel - center_mel)
    fb_core = np.maximum(0.0, np.minimum(up_slope, down_slope)).astype(np.float32)

    fb = np.zeros((n_mels, num_fft_bins + 1), dtype=np.float32)
    fb[:, :num_fft_bins] = fb_core
    return fb


_MEL_FB_16K_80 = _build_mel_filterbank(16000, 512, 80, low_freq=20.0, high_freq=8000.0)
_POVEY_WIN_400 = (
    (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(400) / 399.0)) ** 0.85
).astype(np.float32)
_DILATE_KERNEL_11 = np.ones(11, dtype=np.int32)  # ±5 frames (±100ms) natural consonant/prosody pad


def extract_active_voiced_pcm(
    pcm16: np.ndarray,
    sample_rate: int = 16000,
) -> tuple[np.ndarray, float, float]:
    """剥离长静音段并保留语句内 ±100ms 辅音与共振峰连续过渡（避免 20ms 硬切产生相位跳变咔哒伪影），
    返回 ``(voiced_float32, voiced_duration_sec, active_rms)``。
    """
    arr = np.asarray(pcm16)
    if arr.size == 0:
        return np.empty(0, dtype=np.float32), 0.0, 0.0
    if np.issubdtype(arr.dtype, np.integer):
        wav_f32 = arr.reshape(-1).astype(np.float32) / 32768.0
    else:
        wav_f32 = np.clip(arr.reshape(-1).astype(np.float32), -1.0, 1.0)

    frame_len = max(1, int(sample_rate * 0.020))  # 20ms
    n_frames = wav_f32.size // frame_len
    if n_frames == 0:
        rms = float(np.sqrt(np.mean(wav_f32 * wav_f32))) * 32768.0
        return wav_f32, wav_f32.size / sample_rate, rms

    trimmed = wav_f32[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(trimmed * trimmed, axis=1)) * 32768.0
    peak_rms = float(frame_rms.max()) if frame_rms.size else 0.0
    if peak_rms < 160.0:
        return np.empty(0, dtype=np.float32), 0.0, peak_rms

    # 动态门限统计真实有效发声时长，同时对掩码做 ±100ms 形态学膨胀保护清辅音与句中自然连读
    noise_floor = float(np.percentile(frame_rms, 20))
    thresh = max(160.0, min(peak_rms * 0.30, noise_floor * 2.2 + 80.0))
    active_mask = frame_rms >= thresh
    if not np.any(active_mask):
        return np.empty(0, dtype=np.float32), 0.0, peak_rms

    dilated_mask = np.convolve(active_mask.astype(np.int32), _DILATE_KERNEL_11, mode="same") > 0
    voiced = trimmed[dilated_mask].reshape(-1)
    voiced_sec = float(np.sum(active_mask) * frame_len) / float(sample_rate)
    active_rms = float(np.mean(frame_rms[active_mask]))
    return voiced, round(voiced_sec, 3), round(active_rms, 1)


def compute_kaldi_fbank80(wav_f32: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """计算 3D-Speaker 标准 80 维 Povey log-Mel Fbank + 句级均值归一化（CMN），输出 [1, T, 80]。"""
    if sample_rate != 16000:
        raise ValueError(f"ERes2Net expects 16kHz audio, got {sample_rate}")
    win_len, hop_len, n_fft = 400, 160, 512
    x = np.asarray(wav_f32, dtype=np.float32).reshape(-1)
    if x.size < win_len:
        x = np.pad(x, (0, win_len - x.size))

    num_frames = 1 + (x.size - win_len) // hop_len
    strides = (x.strides[0] * hop_len, x.strides[0])
    frames = np.lib.stride_tricks.as_strided(
        x,
        shape=(num_frames, win_len),
        strides=strides,
    ).copy()

    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] = frames[:, 1:] - 0.97 * frames[:, :-1]
    frames[:, 0] *= 0.03
    frames *= _POVEY_WIN_400

    power_spec = np.abs(np.fft.rfft(frames, n=n_fft)) ** 2
    mel_energy = np.maximum(power_spec @ _MEL_FB_16K_80.T, 1e-10)
    feat = np.log(mel_energy)
    feat -= feat.mean(axis=0, keepdims=True)
    return feat[None, :, :].astype(np.float32)


def decode_audio_bytes_to_pcm16_16k(audio_bytes: bytes) -> np.ndarray:
    """使用 PyAV 将任意音频字节流（WAV/MP3/M4A/OGG/WebM）解码重采样为 16kHz 单声道 int16 PCM。"""
    if not audio_bytes:
        return np.empty(0, dtype=np.int16)
    with av.open(io.BytesIO(audio_bytes)) as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            return np.empty(0, dtype=np.int16)
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        chunks: list[np.ndarray] = []
        for frame in container.decode(audio_streams[0]):
            for rf in resampler.resample(frame):
                chunks.append(rf.to_ndarray().reshape(-1).astype(np.int16, copy=True))
        for rf in resampler.resample(None):
            chunks.append(rf.to_ndarray().reshape(-1).astype(np.int16, copy=True))
    return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.int16)


# ============================================================================
# 2. InsightFace SCRFD (det_500m) + MobileFaceNet ArcFace (w600k_mbf)
# ============================================================================

def _nms_boxes(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.4) -> list[int]:
    if boxes.size == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1 + 1.0) * np.maximum(0.0, y2 - y1 + 1.0)
    order = scores.argsort()[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        w = np.maximum(0.0, xx2 - xx1 + 1.0)
        h = np.maximum(0.0, yy2 - yy1 + 1.0)
        inter = w * h
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-6)
        inds = np.where(iou <= iou_thresh)[0]
        order = order[inds + 1]
    return keep


def _align_face_112(bgr_img: np.ndarray, kps5: np.ndarray) -> np.ndarray:
    """用 5 个面部关键点做相似变换对齐至标准 112x112 ArcFace 输入网格。"""
    src = np.asarray(kps5, dtype=np.float32).reshape(5, 2)
    mat, _ = cv2.estimateAffinePartial2D(src, _ARCFACE_REF_KPS, method=cv2.LMEDS)
    if mat is None:
        mat, _ = cv2.estimateAffine2D(src[:3], _ARCFACE_REF_KPS[:3])
    if mat is None:
        return cv2.resize(bgr_img, (112, 112), interpolation=cv2.INTER_LINEAR)
    return cv2.warpAffine(bgr_img, mat, (112, 112), borderValue=0.0)


@dataclass
class FaceObservation:
    detected: bool = False
    det_score: float = 0.0
    bbox: tuple[float, float, float, float] | None = None
    face_min_side_px: float = 0.0
    sharpness: float = 0.0
    is_frontal_pose: bool = False
    embedding: np.ndarray | None = None

    @property
    def is_clear_frontal(self) -> bool:
        return (
            self.detected
            and self.embedding is not None
            and self.det_score >= 0.52
            and self.face_min_side_px >= 34.0
            and self.sharpness >= 16.0
            and self.is_frontal_pose
        )


@dataclass
class VoiceObservation:
    valid: bool = False
    voiced_duration_sec: float = 0.0
    active_rms: float = 0.0
    embedding: np.ndarray | None = None

    @property
    def is_short_utterance(self) -> bool:
        return self.voiced_duration_sec < 1.20


@dataclass
class EnrolledUserTemplate:
    user_id: str
    nickname: str = ""
    is_primary: bool = False
    face_image_url: str | None = None
    voiceprint_url: str | None = None
    face_emb: np.ndarray | None = None
    voice_emb: np.ndarray | None = None
    adaptive_voice_emb: np.ndarray | None = None

    @property
    def has_any_vector(self) -> bool:
        return (
            self.face_emb is not None
            or self.voice_emb is not None
            or self.adaptive_voice_emb is not None
        )


@dataclass
class _DeviceAuthWindowState:
    active_user_id: str | None = None
    is_guest: bool = False
    last_confirmed_mono: float = 0.0
    stranger_voice_streak: int = 0


# ============================================================================
# 3. 双线程隔离推理与 1:N 自适应滞回认主引擎
# ============================================================================

MockFaceExtractorFn = Callable[[bytes], FaceObservation]
MockVoiceExtractorFn = Callable[[np.ndarray, int], VoiceObservation]


class BiometricAuthEngine:
    """结合 3D-Speaker ERes2Net + InsightFace buffalo_s 的 1:N 双模态互补认主引擎。"""

    ACTIVE_WINDOW_SEC: float = 180.0  # 3 分钟连续对话活跃期（契约定案 4）
    HIGH_CONF_MEMBER_SWITCH_THRESH: float = 0.70  # 切换至另一绑定成员的高置信阈值
    STRANGER_FACE_CONFLICT_THRESH: float = 0.28  # 清晰正脸陌生阈值（且声纹亦未命中主人时切访客）
    STRANGER_VOICE_CONFLICT_THRESH: float = 0.20  # 长句陌生声纹冲突阈值（ERes2Net 异人实测 ~0.00-0.17）

    FUSED_ACCEPT_THRESH: float = 0.30
    FACE_ONLY_ACCEPT_THRESH: float = 0.36
    VOICE_ONLY_ACCEPT_THRESH: float = 0.28  # >=1.6s 实板 ES8311+Opus 真人跨句实测 0.43+，异人 0.00~0.17
    VOICE_SHORT_ACCEPT_THRESH: float = 0.24  # <1.6s 短口令（如“白泽白泽”“把眼睛打开”）实测 0.31+

    def __init__(
        self,
        *,
        max_workers: int | None = None,
        intra_threads: int | None = None,
        eres2net_dir: Path | None = None,
        insightface_dir: Path | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_workers = max(1, min(2, max_workers or settings.onnx_max_workers))
        self._intra_threads = max(1, min(4, intra_threads or settings.onnx_intra_threads))
        self._eres2net_dir = eres2net_dir or ERES2NET_MODEL_DIR
        self._insightface_dir = insightface_dir or INSIGHTFACE_MODEL_DIR
        self._clock = clock_fn

        self._executor = ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="baize-biometric-onnx",
        )
        self._ort_opts = ort.SessionOptions()
        self._ort_opts.intra_op_num_threads = self._intra_threads
        self._ort_opts.inter_op_num_threads = 1

        self._model_lock = threading.Lock()
        self._eres_session: ort.InferenceSession | None = None
        self._det_session: ort.InferenceSession | None = None
        self._rec_session: ort.InferenceSession | None = None
        self._scrfd_anchor_cache: dict[tuple[int, int, int], np.ndarray] = {}

        # 按设备缓存底库模板与 T0 预提取人脸任务
        self._galleries: dict[str, list[EnrolledUserTemplate]] = {}
        self._device_primary_uid: dict[str, str] = {}
        self._window_states: dict[str, _DeviceAuthWindowState] = {}
        self._t0_face_tasks: dict[tuple[str, int], asyncio.Task[FaceObservation]] = {}
        self._manual_overrides: dict[str, SpeakerIdentity] = {}

        # 单测钩子
        self._mock_face_extractor: MockFaceExtractorFn | None = None
        self._mock_voice_extractor: MockVoiceExtractorFn | None = None

    @property
    def max_workers(self) -> int:
        return self._max_workers

    @property
    def intra_op_num_threads(self) -> int:
        return self._ort_opts.intra_op_num_threads

    @property
    def models_loaded(self) -> bool:
        return (
            self._eres_session is not None
            and self._det_session is not None
            and self._rec_session is not None
        )

    def set_mock_extractors(
        self,
        *,
        face_fn: MockFaceExtractorFn | None = None,
        voice_fn: MockVoiceExtractorFn | None = None,
    ) -> None:
        self._mock_face_extractor = face_fn
        self._mock_voice_extractor = voice_fn

    def set_device_override(
        self,
        device_id: str,
        *,
        user_id: str | None,
        is_guest: bool = False,
        source: str = "manual_override",
    ) -> SpeakerIdentity:
        ident = SpeakerIdentity(
            user_id=None if is_guest else user_id,
            is_guest=is_guest,
            confidence=1.0,
            source=source,
        )
        self._manual_overrides[device_id] = ident
        return ident

    def clear_device_override(self, device_id: str) -> None:
        self._manual_overrides.pop(device_id, None)

    def reset_device_window(self, device_id: str) -> None:
        self._window_states.pop(device_id, None)

    def set_gallery_templates(
        self,
        device_id: str,
        templates: list[EnrolledUserTemplate],
        *,
        primary_user_id: str | None = None,
    ) -> None:
        self._galleries[device_id] = list(templates)
        primary = primary_user_id or next(
            (t.user_id for t in templates if t.is_primary),
            settings.default_owner_user_id,
        )
        if primary:
            self._device_primary_uid[device_id] = primary

    def get_gallery_summary(self, device_id: str) -> dict[str, Any]:
        templates = self._galleries.get(device_id) or []
        vec_count = sum((1 if t.face_emb is not None else 0) + (1 if t.voice_emb is not None else 0) for t in templates)
        return {
            "device_id": device_id,
            "primary_user_id": self._device_primary_uid.get(device_id, settings.default_owner_user_id),
            "cold_start_mode": vec_count == 0,
            "total_vectors": vec_count,
            "members": [
                {
                    "user_id": t.user_id,
                    "nickname": t.nickname,
                    "is_primary": t.is_primary,
                    "has_face": t.face_emb is not None,
                    "has_voice": t.voice_emb is not None,
                }
                for t in templates
            ],
        }

    def _ensure_models_sync(self) -> None:
        if self.models_loaded:
            return
        with self._model_lock:
            if self.models_loaded:
                return
            t0 = time.perf_counter()
            eres_p, det_p, rec_p = ensure_biometric_models(
                eres2net_dir=self._eres2net_dir,
                insightface_dir=self._insightface_dir,
            )
            providers = ["CPUExecutionProvider"]
            self._eres_session = ort.InferenceSession(
                str(eres_p), sess_options=self._ort_opts, providers=providers
            )
            self._det_session = ort.InferenceSession(
                str(det_p), sess_options=self._ort_opts, providers=providers
            )
            self._rec_session = ort.InferenceSession(
                str(rec_p), sess_options=self._ort_opts, providers=providers
            )
            logger.info(
                "Loaded 3D-Speaker ERes2Net + InsightFace (det_500m + w600k_mbf) in %.1fms (workers=%d, intra_threads=%d)",
                (time.perf_counter() - t0) * 1000.0,
                self._max_workers,
                self._intra_threads,
            )

    async def warmup(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._executor, self._ensure_models_sync)

    def _scrfd_anchors(self, feat_h: int, feat_w: int, stride: int) -> np.ndarray:
        key = (feat_h, feat_w, stride)
        cached = self._scrfd_anchor_cache.get(key)
        if cached is not None:
            return cached
        centers = np.stack(np.mgrid[:feat_h, :feat_w][::-1], axis=-1).astype(np.float32)
        centers = (centers * stride).reshape((-1, 2))
        centers = np.stack([centers, centers], axis=1).reshape((-1, 2))
        self._scrfd_anchor_cache[key] = centers
        return centers

    def extract_face_sync(self, image_bytes: bytes) -> FaceObservation:
        if self._mock_face_extractor is not None:
            return self._mock_face_extractor(image_bytes)
        if not image_bytes:
            return FaceObservation(detected=False)

        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None or bgr.ndim != 3:
            return FaceObservation(detected=False)

        self._ensure_models_sync()
        assert self._det_session is not None and self._rec_session is not None

        orig_h, orig_w = bgr.shape[:2]
        input_size = 640
        im_ratio = float(orig_h) / float(orig_w)
        if im_ratio > 1.0:
            new_h = input_size
            new_w = max(1, int(round(new_h / im_ratio)))
        else:
            new_w = input_size
            new_h = max(1, int(round(new_w * im_ratio)))
        det_scale = float(new_h) / float(orig_h)

        resized = cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        det_canvas = np.zeros((input_size, input_size, 3), dtype=np.uint8)
        det_canvas[:new_h, :new_w, :] = resized

        det_blob = cv2.dnn.blobFromImage(
            det_canvas,
            1.0 / 128.0,
            (input_size, input_size),
            (127.5, 127.5, 127.5),
            swapRB=True,
        )
        outs = self._det_session.run(None, {self._det_session.get_inputs()[0].name: det_blob})

        strides = (8, 16, 32)
        score_thresh = 0.45
        all_boxes: list[np.ndarray] = []
        all_scores: list[np.ndarray] = []
        all_kps: list[np.ndarray] = []

        for idx, stride in enumerate(strides):
            scores = outs[idx].reshape(-1)
            bbox_preds = outs[idx + 3] * stride
            kps_preds = outs[idx + 6] * stride
            feat_h = input_size // stride
            feat_w = input_size // stride
            centers = self._scrfd_anchors(feat_h, feat_w, stride)

            pos = np.where(scores >= score_thresh)[0]
            if pos.size == 0:
                continue
            sc = scores[pos]
            c = centers[pos]
            d = bbox_preds[pos]
            kp = kps_preds[pos]

            x1 = c[:, 0] - d[:, 0]
            y1 = c[:, 1] - d[:, 1]
            x2 = c[:, 0] + d[:, 2]
            y2 = c[:, 1] + d[:, 3]
            boxes = np.stack([x1, y1, x2, y2], axis=-1) / det_scale

            pts = np.empty((pos.size, 5, 2), dtype=np.float32)
            for j in range(5):
                pts[:, j, 0] = (c[:, 0] + kp[:, 2 * j]) / det_scale
                pts[:, j, 1] = (c[:, 1] + kp[:, 2 * j + 1]) / det_scale

            all_boxes.append(boxes)
            all_scores.append(sc)
            all_kps.append(pts)

        if not all_scores:
            return FaceObservation(detected=False)

        boxes_cat = np.concatenate(all_boxes, axis=0)
        scores_cat = np.concatenate(all_scores, axis=0)
        kps_cat = np.concatenate(all_kps, axis=0)
        keep = _nms_boxes(boxes_cat, scores_cat, iou_thresh=0.4)
        if not keep:
            return FaceObservation(detected=False)

        # 优选画面中面积最大且置信度高的主说话人脸
        best_i = max(
            keep,
            key=lambda i: max(1.0, (boxes_cat[i, 2] - boxes_cat[i, 0]))
            * max(1.0, (boxes_cat[i, 3] - boxes_cat[i, 1]))
            * float(scores_cat[i]),
        )
        box = boxes_cat[best_i]
        det_score = float(scores_cat[best_i])
        kps5 = kps_cat[best_i]

        bx1 = max(0, int(round(box[0])))
        by1 = max(0, int(round(box[1])))
        bx2 = min(orig_w, int(round(box[2])))
        by2 = min(orig_h, int(round(box[3])))
        face_w = float(max(0, bx2 - bx1))
        face_h = float(max(0, by2 - by1))
        min_side = min(face_w, face_h)
        if min_side < 18.0:
            return FaceObservation(detected=False)

        roi = bgr[by1:by2, bx1:bx2]
        roi_gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        sharpness = float(cv2.Laplacian(roi_gray, cv2.CV_64F).var())

        # 正脸姿态对称性校验：鼻尖水平位置应位于两眼之间合理区间，且两眼间距显著
        left_eye, right_eye, nose = kps5[0], kps5[1], kps5[2]
        eye_dx = float(right_eye[0] - left_eye[0])
        is_frontal = False
        if eye_dx >= max(10.0, face_w * 0.18):
            nose_ratio = float(nose[0] - left_eye[0]) / eye_dx
            eye_tilt = abs(float(right_eye[1] - left_eye[1])) / eye_dx
            is_frontal = (0.18 <= nose_ratio <= 0.82) and (eye_tilt <= 0.48)

        aligned = _align_face_112(bgr, kps5)
        rec_blob = cv2.dnn.blobFromImage(
            aligned,
            1.0 / 127.5,
            (112, 112),
            (127.5, 127.5, 127.5),
            swapRB=True,
        )
        raw_emb = self._rec_session.run(
            None, {self._rec_session.get_inputs()[0].name: rec_blob}
        )[0][0]
        emb = l2_normalize(raw_emb)

        return FaceObservation(
            detected=True,
            det_score=round(det_score, 4),
            bbox=(float(bx1), float(by1), float(bx2), float(by2)),
            face_min_side_px=round(min_side, 1),
            sharpness=round(sharpness, 2),
            is_frontal_pose=is_frontal,
            embedding=emb,
        )

    def extract_voice_sync(self, pcm16: np.ndarray, sample_rate: int = 16000) -> VoiceObservation:
        if self._mock_voice_extractor is not None:
            return self._mock_voice_extractor(pcm16, sample_rate)

        voiced_f32, voiced_sec, active_rms = extract_active_voiced_pcm(pcm16, sample_rate)
        if voiced_sec < 0.45 or voiced_f32.size < int(sample_rate * 0.45):
            return VoiceObservation(
                valid=False,
                voiced_duration_sec=voiced_sec,
                active_rms=active_rms,
                embedding=None,
            )

        self._ensure_models_sync()
        assert self._eres_session is not None

        feats = compute_kaldi_fbank80(voiced_f32, sample_rate)
        raw_emb = self._eres_session.run(
            None, {self._eres_session.get_inputs()[0].name: feats}
        )[0][0]
        return VoiceObservation(
            valid=True,
            voiced_duration_sec=voiced_sec,
            active_rms=active_rms,
            embedding=l2_normalize(raw_emb),
        )

    async def extract_face(self, image_bytes: bytes) -> FaceObservation:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, self.extract_face_sync, image_bytes)

    async def extract_voice(self, pcm16: np.ndarray, sample_rate: int = 16000) -> VoiceObservation:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor, self.extract_voice_sync, pcm16, sample_rate
        )

    def schedule_t0_face_extraction(
        self,
        device_id: str,
        turn_seq: int,
        jpeg_bytes: bytes,
    ) -> asyncio.Task[FaceObservation]:
        """T0 帧一到达立即在后台线程池先行提取人脸向量（不阻塞上行 Opus 收音）。"""
        key = (device_id, turn_seq)
        old = self._t0_face_tasks.pop(key, None)
        if old is not None and not old.done():
            old.cancel()
        task = asyncio.create_task(self.extract_face(jpeg_bytes))
        self._t0_face_tasks[key] = task
        # 清理旧轮次任务句柄
        stale = [k for k in self._t0_face_tasks if k[0] == device_id and k[1] < turn_seq - 3]
        for k in stale:
            self._t0_face_tasks.pop(k, None)
        return task

    async def sync_device_gallery(
        self,
        device_id: str,
        *,
        l3_base_url: str | None = None,
        device_key: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """从 L3 ``GET /api/v1/devices/{id}/recognition-base?include_all=true`` 拉取样本并更新内存归一化向量库。"""
        from app.layer3_client import layer3_client

        base = (l3_base_url or settings.l3_base_url).rstrip("/")
        dkey = device_key or layer3_client.get_device_key(device_id)
        headers = {"X-Device-Id": device_id, "X-Device-Key": dkey}

        owns_client = http_client is None
        client = http_client or httpx.AsyncClient(timeout=15.0, trust_env=False)
        try:
            resp = await client.get(
                f"{base}/api/v1/devices/{device_id}/recognition-base",
                params={"include_all": "true"},
                headers=headers,
            )
            if resp.status_code != 200:
                logger.warning("[%s] sync_device_gallery HTTP %d: %s", device_id, resp.status_code, resp.text[:160])
                return self.get_gallery_summary(device_id)

            entries = (resp.json().get("data") or [])
            templates: list[EnrolledUserTemplate] = []
            primary_uid: str | None = None

            for item in entries:
                uid = str(item.get("user_id") or "").strip()
                if not uid:
                    continue
                is_primary = bool(item.get("is_primary"))
                if is_primary:
                    primary_uid = uid
                face_url = item.get("face_image_url")
                voice_url = item.get("voiceprint_url")

                face_emb: np.ndarray | None = None
                voice_emb: np.ndarray | None = None

                if isinstance(face_url, str) and face_url.strip():
                    full_f_url = face_url if face_url.startswith("http") else f"{base}{face_url}"
                    f_resp = await client.get(full_f_url, headers=headers)
                    if f_resp.status_code == 200 and f_resp.content:
                        f_obs = await self.extract_face(f_resp.content)
                        if f_obs.detected and f_obs.embedding is not None:
                            face_emb = f_obs.embedding
                        else:
                            logger.warning("[%s] Enrolled face sample for user=%s had no detectable face", device_id, uid)

                if isinstance(voice_url, str) and voice_url.strip():
                    full_v_url = voice_url if voice_url.startswith("http") else f"{base}{voice_url}"
                    v_resp = await client.get(full_v_url, headers=headers)
                    if v_resp.status_code == 200 and v_resp.content:
                        pcm = decode_audio_bytes_to_pcm16_16k(v_resp.content)
                        v_obs = await self.extract_voice(pcm, 16000)
                        if v_obs.valid and v_obs.embedding is not None:
                            voice_emb = v_obs.embedding
                        else:
                            logger.warning("[%s] Enrolled voice sample for user=%s too short/silent", device_id, uid)

                templates.append(
                    EnrolledUserTemplate(
                        user_id=uid,
                        nickname=str(item.get("nickname") or ""),
                        is_primary=is_primary,
                        face_image_url=face_url,
                        voiceprint_url=voice_url,
                        face_emb=face_emb,
                        voice_emb=voice_emb,
                    )
                )

            self.set_gallery_templates(device_id, templates, primary_user_id=primary_uid)
            summary = self.get_gallery_summary(device_id)
            if summary["cold_start_mode"]:
                logger.info(
                    "[%s] [COLD-START] 0 enrolled biometric vectors -> smooth fallback to default_user_id=%s",
                    device_id,
                    summary["primary_user_id"],
                )
            else:
                logger.info(
                    "[%s] Biometric 1:N gallery active: %d vectors across %d bound member(s)",
                    device_id,
                    summary["total_vectors"],
                    len(templates),
                )
            return summary
        finally:
            if owns_client:
                await client.aclose()

    def _maybe_adapt_voice_prototype(
        self,
        tmpl: EnrolledUserTemplate,
        face_obs: FaceObservation,
        voice_obs: VoiceObservation,
        face_sim: float | None,
        voice_sim: float | None,
    ) -> None:
        """当清晰正脸高置信命中主人 (>=0.48) 或长句声纹高置信命中 (>=0.45) 时，在线平滑校准房间声学声纹原型。"""
        if not voice_obs.valid or voice_obs.embedding is None or voice_obs.voiced_duration_sec < 1.20:
            return
        face_confirmed = (
            face_obs.is_clear_frontal
            and face_sim is not None
            and face_sim >= 0.48
        )
        voice_confirmed = voice_sim is not None and voice_sim >= 0.45
        if not (face_confirmed or voice_confirmed):
            return
        if tmpl.adaptive_voice_emb is None:
            base = tmpl.voice_emb if tmpl.voice_emb is not None else voice_obs.embedding
            tmpl.adaptive_voice_emb = l2_normalize(0.65 * base + 0.35 * voice_obs.embedding)
        else:
            tmpl.adaptive_voice_emb = l2_normalize(
                0.75 * tmpl.adaptive_voice_emb + 0.25 * voice_obs.embedding
            )

    def _score_candidate(
        self,
        tmpl: EnrolledUserTemplate,
        face_obs: FaceObservation,
        voice_obs: VoiceObservation,
        *,
        vision_privacy: bool,
    ) -> tuple[float | None, float | None, float | None, str]:
        """计算单个候选成员的 (fused_score, face_sim, voice_sim, modality_mode)。"""
        use_face = vision_privacy and face_obs.detected and face_obs.embedding is not None
        use_voice = voice_obs.valid and voice_obs.embedding is not None

        s_face = cosine_similarity(face_obs.embedding, tmpl.face_emb) if (use_face and tmpl.face_emb is not None) else None
        s_voice_raw = cosine_similarity(voice_obs.embedding, tmpl.voice_emb) if (use_voice and tmpl.voice_emb is not None) else None
        s_voice_adapt = (
            cosine_similarity(voice_obs.embedding, tmpl.adaptive_voice_emb)
            if (use_voice and tmpl.adaptive_voice_emb is not None)
            else None
        )
        if s_voice_raw is not None and s_voice_adapt is not None:
            s_voice = max(s_voice_raw, s_voice_adapt)
        else:
            s_voice = s_voice_raw if s_voice_raw is not None else s_voice_adapt

        # ① 双模态均可用：采用互补 OR 融合（max 主导 + 双命中微增益），绝不因偏头/逆光拉低清晰声纹，也不因短促发音拉低清晰正脸！
        if use_face and use_voice and s_face is not None and s_voice is not None:
            or_fused = min(1.0, max(s_face, s_voice) + 0.06 * max(0.0, min(s_face, s_voice)))
            return or_fused, s_face, s_voice, "dual_fused"

        # ② 仅声纹可比（未对准摄像头 / 平放桌面 / 暗光 / vision_privacy=false 闭眼态）：纯声纹独立认主
        if use_voice and s_voice is not None:
            return s_voice, s_face, s_voice, "voice_only"

        # ③ 仅人脸可比（无声静默触屏抚摸互动 / 极短叹气未达声纹帧长 / 仅录了人脸底库）：纯人脸独立认主
        if use_face and s_face is not None:
            return s_face, s_face, s_voice, "face_only"

        return None, s_face, s_voice, "insufficient_signal"

    async def resolve_turn_identity(
        self,
        device_id: str,
        *,
        turn_seq: int = 0,
        pcm16: np.ndarray | None = None,
        t0_jpeg: bytes | None = None,
        fallback_jpegs: list[bytes] | None = None,
        vision_privacy: bool = True,
        spoken_duration_sec: float | None = None,
    ) -> SpeakerIdentity:
        """执行单轮 1:N 双模态自适应认主与 3 分钟非对称滞回防抖。"""
        if device_id in self._manual_overrides:
            return self._manual_overrides[device_id]

        templates = self._galleries.get(device_id) or []
        primary_uid = self._device_primary_uid.get(device_id) or settings.default_owner_user_id
        enrolled = [t for t in templates if t.has_any_vector]

        # 1. 冷启动兼容保护：无任何已录入向量时平滑回退默认主理人
        if not enrolled:
            return SpeakerIdentity(
                user_id=primary_uid,
                is_guest=False,
                confidence=1.0,
                source="cold_start_default_owner",
            )

        # 2. 获取后台已先行计算的 T0 人脸特征 + 并行计算本轮上行声纹特征
        face_obs = FaceObservation(detected=False)
        t0_key = (device_id, turn_seq)
        t0_task = self._t0_face_tasks.pop(t0_key, None) if turn_seq > 0 else None

        voice_coro = (
            self.extract_voice(pcm16, settings.sample_rate)
            if (pcm16 is not None and pcm16.size > 0)
            else None
        )

        if not vision_privacy:
            if t0_task is not None and not t0_task.done():
                t0_task.cancel()
            voice_obs = await voice_coro if voice_coro is not None else VoiceObservation(valid=False)
        else:
            face_coro = None
            if t0_task is not None:
                face_coro = t0_task
            elif t0_jpeg:
                face_coro = self.extract_face(t0_jpeg)

            if face_coro is not None and voice_coro is not None:
                face_obs, voice_obs = await asyncio.gather(face_coro, voice_coro)
            elif face_coro is not None:
                face_obs = await face_coro
                voice_obs = VoiceObservation(valid=False)
            elif voice_coro is not None:
                voice_obs = await voice_coro
            else:
                voice_obs = VoiceObservation(valid=False)

            # 若唤醒瞬间 T0 正在拿起板子尚未拍进人脸，自动尝试本轮 T1/T2 句中帧补提人脸
            if not face_obs.detected and fallback_jpegs:
                for extra_jpg in fallback_jpegs:
                    if not extra_jpg:
                        continue
                    extra_obs = await self.extract_face(extra_jpg)
                    if extra_obs.detected and extra_obs.embedding is not None:
                        face_obs = extra_obs
                        break

        eff_spoken_sec = (
            spoken_duration_sec
            if (spoken_duration_sec is not None and spoken_duration_sec > 0)
            else voice_obs.voiced_duration_sec
        )
        is_short_reply = eff_spoken_sec < 1.20

        # 3. 对所有已录入绑定成员计算 1:N 相似度
        scored: list[tuple[EnrolledUserTemplate, float, float | None, float | None, str]] = []
        by_uid: dict[str, tuple[EnrolledUserTemplate, float | None, float | None, float | None, str]] = {}
        for tmpl in enrolled:
            fused, sf, sv, mode = self._score_candidate(
                tmpl, face_obs, voice_obs, vision_privacy=vision_privacy
            )
            by_uid[tmpl.user_id] = (tmpl, fused, sf, sv, mode)
            if fused is not None:
                scored.append((tmpl, fused, sf, sv, mode))

        scored.sort(key=lambda x: x[1], reverse=True)
        best_tmpl, best_score, best_sf, best_sv, best_mode = (
            scored[0] if scored else (None, -1.0, None, None, "no_signal")
        )

        now = self._clock()
        win = self._window_states.setdefault(device_id, _DeviceAuthWindowState())
        in_owner_window = (
            win.active_user_id is not None
            and not win.is_guest
            and win.last_confirmed_mono > 0.0
            and (now - win.last_confirmed_mono) <= self.ACTIVE_WINDOW_SEC
            and win.active_user_id in by_uid
        )

        # 4. 3 分钟活跃窗口非对称双阈值滞回状态机（契约定案 4）
        if in_owner_window:
            cur_uid = win.active_user_id
            assert cur_uid is not None
            cur_tmpl, cur_fused, cur_sf, cur_sv, cur_mode = by_uid[cur_uid]

            # (a) 明确检出另一位已绑定家庭成员高置信特征 (>= 0.70) -> 立即切换新成员
            for cand_tmpl, cand_score, _csf, _csv, cand_mode in scored:
                if cand_tmpl.user_id != cur_uid and cand_score >= self.HIGH_CONF_MEMBER_SWITCH_THRESH:
                    win.active_user_id = cand_tmpl.user_id
                    win.is_guest = False
                    win.last_confirmed_mono = now
                    win.stranger_voice_streak = 0
                    logger.info(
                        "[%s] Biometric switch within 3m window -> member=%s (score=%.3f, mode=%s)",
                        device_id,
                        cand_tmpl.user_id,
                        cand_score,
                        cand_mode,
                    )
                    return SpeakerIdentity(
                        user_id=cand_tmpl.user_id,
                        is_guest=False,
                        confidence=round(cand_score, 3),
                        source=f"biometric_switch:{cand_mode}",
                    )

            # (b) 德摩根互补冲突判定：检出清晰陌生人正脸（<0.28），且【声纹也没有命中当前主人】时，才切入访客态！
            #     （若主人自己拿着板子拍室友并开口提问，声纹仍命中主人 -> OR 逻辑保持主人身份不误切！）
            owner_voice_still_matches = (
                voice_obs.valid
                and cur_sv is not None
                and cur_sv >= self.VOICE_SHORT_ACCEPT_THRESH
            )
            if (
                vision_privacy
                and face_obs.is_clear_frontal
                and cur_tmpl.face_emb is not None
                and cur_sf is not None
                and cur_sf < self.STRANGER_FACE_CONFLICT_THRESH
                and not owner_voice_still_matches
            ):
                win.active_user_id = None
                win.is_guest = True
                win.stranger_voice_streak = 0
                logger.info(
                    "[%s] Clear stranger frontal face conflict (face_sim=%.3f < %.2f) -> switching to GUEST",
                    device_id,
                    cur_sf,
                    self.STRANGER_FACE_CONFLICT_THRESH,
                )
                return SpeakerIdentity(
                    user_id=None,
                    is_guest=True,
                    confidence=round(1.0 - max(0.0, cur_sf), 3),
                    source="biometric_guest_face_conflict",
                )

            # (c) 连续长句陌生声纹冲突（如闭眼态或镜头外陌生人连续说长句 >=1.5s 且声纹 < 0.28） -> 切访客态
            if (
                not is_short_reply
                and eff_spoken_sec >= 1.50
                and voice_obs.valid
                and cur_tmpl.voice_emb is not None
                and cur_sv is not None
                and cur_sv < self.STRANGER_VOICE_CONFLICT_THRESH
            ):
                win.stranger_voice_streak += 1
                if win.stranger_voice_streak >= 2:
                    win.active_user_id = None
                    win.is_guest = True
                    win.stranger_voice_streak = 0
                    logger.info(
                        "[%s] Consecutive long-sentence stranger voice conflict (voice_sim=%.3f) -> switching to GUEST",
                        device_id,
                        cur_sv,
                    )
                    return SpeakerIdentity(
                        user_id=None,
                        is_guest=True,
                        confidence=round(1.0 - max(0.0, cur_sv), 3),
                        source="biometric_guest_voice_conflict",
                    )
            elif cur_fused is not None and cur_fused >= 0.36:
                win.stranger_voice_streak = 0
                win.last_confirmed_mono = now
                self._maybe_adapt_voice_prototype(cur_tmpl, face_obs, voice_obs, cur_sf, cur_sv)

            # (d) 极短应答词 (<1.2s 如“嗯/好的/叹气”) 或无硬冲突时，平滑延续当前主人身份
            hold_conf = round(float(cur_fused if cur_fused is not None else 0.85), 3)
            return SpeakerIdentity(
                user_id=cur_uid,
                is_guest=False,
                confidence=hold_conf,
                source="hysteresis_hold_3min" if is_short_reply else f"biometric_hold:{cur_mode}",
            )

        # 5. 非活跃窗口（首轮唤醒 / 超出 3 分钟 / 从访客态自愈切回）：执行【人脸 OR 声纹】互补 1:N 判定
        if best_tmpl is not None:
            voice_thresh = (
                self.VOICE_SHORT_ACCEPT_THRESH
                if eff_spoken_sec < 1.60
                else self.VOICE_ONLY_ACCEPT_THRESH
            )
            face_matched = (
                vision_privacy
                and best_sf is not None
                and best_sf >= self.FACE_ONLY_ACCEPT_THRESH
            )
            voice_matched = best_sv is not None and best_sv >= voice_thresh

            if face_matched or voice_matched or best_score >= self.FUSED_ACCEPT_THRESH:
                win.active_user_id = best_tmpl.user_id
                win.is_guest = False
                win.last_confirmed_mono = now
                win.stranger_voice_streak = 0
                self._maybe_adapt_voice_prototype(best_tmpl, face_obs, voice_obs, best_sf, best_sv)
                logger.info(
                    "[%s] Biometric 1:N OR-matched owner=%s (score=%.3f, face=%s, voice=%s, mode=%s)",
                    device_id,
                    best_tmpl.user_id,
                    best_score,
                    f"{best_sf:.3f}" if best_sf is not None else "N/A",
                    f"{best_sv:.3f}" if best_sv is not None else "N/A",
                    best_mode,
                )
                return SpeakerIdentity(
                    user_id=best_tmpl.user_id,
                    is_guest=False,
                    confidence=round(best_score, 3),
                    source=f"biometric_match:{best_mode}",
                )

            # 极短唤醒应答防误判保护：开发板平放桌面（无人脸）且非访客态下，若用户仅说了 <0.75s 的极短词（如仅呼唤“白泽”），
            # 声纹帧数不足且未呈完全异人正交特征（>=0.15），保持默认主理人不误跳访客态
            if (
                not win.is_guest
                and best_mode == "voice_only"
                and eff_spoken_sec < 0.75
                and best_sv is not None
                and best_sv >= 0.15
            ):
                logger.info(
                    "[%s] Ultra-short flat-desk utterance (%.2fs, sv=%.3f) -> holding primary owner %s",
                    device_id,
                    eff_spoken_sec,
                    best_sv,
                    primary_uid,
                )
                return SpeakerIdentity(
                    user_id=primary_uid,
                    is_guest=False,
                    confidence=round(max(0.55, best_sv), 3),
                    source="ultra_short_wake_owner_hold",
                )

        # 单模态底库未重叠保护：若底库仅绑定了正脸（尚未录声纹）而当前开发板平放桌面未拍到任何人像，
        # 或底库仅绑定了声纹而当前无有效人声（best_tmpl is None，即不存在可比模态而非特征不匹配），
        # 平滑回退默认主理人，避免板子平放桌面聊天时误跳访客态；一旦镜头内出现陌生人脸则会正常计算 s_face 并拦截为访客！
        has_any_voice_tmpl = any(t.voice_emb is not None for t in enrolled)
        has_any_face_tmpl = any(t.face_emb is not None for t in enrolled)
        face_available = vision_privacy and face_obs.detected and face_obs.embedding is not None
        voice_available = voice_obs.valid and voice_obs.embedding is not None
        modality_uncomparable = (
            best_tmpl is None
            and not (face_available and has_any_face_tmpl)
            and not (voice_available and has_any_voice_tmpl)
        )
        if modality_uncomparable:
            return SpeakerIdentity(
                user_id=primary_uid,
                is_guest=False,
                confidence=0.75,
                source="partial_gallery_uncomparable_fallback",
            )

        # 未匹配任何已绑定成员 -> 判定为访客态（硬隔离不入星图）
        win.active_user_id = None
        win.is_guest = True
        win.stranger_voice_streak = 0
        logger.info(
            "[%s] Biometric 1:N unmatched (best_score=%.3f, mode=%s) -> GUEST mode",
            device_id,
            best_score,
            best_mode,
        )
        return SpeakerIdentity(
            user_id=None,
            is_guest=True,
            confidence=round(max(0.0, 1.0 - max(0.0, best_score)), 3),
            source=f"biometric_guest:{best_mode}",
        )

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


biometric_engine = BiometricAuthEngine()
