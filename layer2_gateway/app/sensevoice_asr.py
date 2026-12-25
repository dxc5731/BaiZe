"""SenseVoice-Small Local Offline ONNX Engine with 2-Worker Thread Isolation & Paralinguistic Fusion.

严格落实 CONTRACT_L1_L2_L3.md 第 6 节定案 2：
1. 国内源优先：仅从 ModelScope（魔搭社区）拉取并本地缓存 INT8 ONNX 权重，严禁访问 HuggingFace；
2. 双工作线程隔离：推理运行在独立 ``ThreadPoolExecutor(max_workers=2)``，且限制 ONNX ``intra_op_num_threads=2``，
   绝不阻塞 FastAPI WebSocket 60ms Opus 收发事件循环；
3. 标签彻底清洗 + 副语言情绪（normal/sigh/sob/laugh）与语速（slow/normal/fast）特征融合，拦截纯底噪幻觉空文本。
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
import threading
import time
from typing import Callable, Literal

import httpx
import numpy as np
import onnxruntime as ort
import sherpa_onnx

from app.config import settings
from app.vad_tracker import VadTurnStats

logger = logging.getLogger("baize.l2.sensevoice")

ParalinguisticEmotion = Literal["normal", "sigh", "sob", "laugh"]
SpeechPace = Literal["slow", "normal", "fast"]

_SPECIAL_TAG_RE = re.compile(r"<\|[^|>]*\|>")
_EFFECTIVE_CHAR_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z0-9]+")
_PUNCT_AND_SPACE_RE = re.compile(r"[\s，。！？、；：,.!?;:\"'“”‘’（）()\[\]【】…—\-~·]+")
_EMOJI_NOISE_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]+")

# 纯底噪常见单音节幻觉词（仅在 VAD 语音能量/时长不足或 EMO_UNKNOWN 短噪声时拦截）
_NOISE_HALLUCINATION_FILLERS = frozenset(
    {
        "嗯",
        "啊",
        "呃",
        "哦",
        "噢",
        "唔",
        "the",
        "a",
        "an",
        "oh",
        "uh",
        "um",
        "mm",
        "hmm",
        "yeah",
        "it",
    }
)

# 冷启动 < 0.55s 短碎环境底噪常被误识的 1~2 字无意义虚词残片
_COLD_SHORT_NOISE_FRAGMENTS = frozenset(
    {
        "这的",
        "那的",
        "可",
        "有",
        "这个",
        "那个",
        "这",
        "那",
        "的",
        "了",
        "着",
        "呢",
        "吧",
        "呀",
        "嘛",
        "啊",
        "哦",
        "呃",
        "噢",
        "唔",
        "嗯",
        "嗯这个",
        "在",
        "是",
        "就",
        "都",
        "也",
        "和",
        "把",
        "被",
        "给",
    }
)

# 上下文豁免锁（强提醒 15s 窗口或白泽刚说完话 < 45s 内 100% 放行的合法简短应答词）
_CONTEXT_EXEMPT_SHORT_REPLIES = frozenset(
    {
        "好",
        "好的",
        "好嘞",
        "好呀",
        "好吧",
        "行",
        "可以",
        "嗯",
        "嗯嗯",
        "不用",
        "不要",
        "不必",
        "算了",
        "吃了",
        "喝了",
        "吃过了",
        "喝过了",
        "冷",
        "热",
        "困",
        "累",
        "疼",
        "痛",
        "停",
        "别",
        "要",
        "对",
        "是的",
        "没",
        "没有",
        "知道了",
        "收到",
        "晚安",
        "早安",
    }
)


def should_discard_cold_short_noise_fragment(
    text: str,
    *,
    spoken_duration_sec: float,
    paralinguistic_emotion: str = "normal",
    in_strong_reminder_window: bool = False,
    since_last_assistant_reply_sec: float = 9999.0,
    last_assistant_asked_question: bool = False,
) -> bool:
    """带上下文豁免锁的短碎底噪拦截门限（Task 3-4）：

    - 若处于 strong 强提醒 15s 应答窗口，或上一轮白泽刚说完话 < 45s（尤其含问号/提议），
      主人回答的合法简短词（好/行/嗯/不用/吃了/喝了/冷/困/停 等）100% 放行；
    - 冷启动态下，对时长 < 0.55s 且仅含 1~2 个无意义虚词残片（如 "这的"、"可"、"有"、"这个"）的底噪误识直接静默丢弃回待机。
    """
    if paralinguistic_emotion in {"sigh", "sob", "laugh"}:
        return False
    bare = _PUNCT_AND_SPACE_RE.sub("", (text or "").strip()).lower()
    if not bare:
        return False

    has_active_context = bool(
        in_strong_reminder_window
        or (0.0 <= since_last_assistant_reply_sec < 45.0)
        or (last_assistant_asked_question and 0.0 <= since_last_assistant_reply_sec < 60.0)
    )
    if has_active_context and bare in _CONTEXT_EXEMPT_SHORT_REPLIES:
        return False

    # 独立有明确体感/控制/问候语义的单双字任何时候均不误杀
    if bare in {
        "冷", "热", "困", "累", "疼", "痛", "停", "别", "饿", "渴", "烦", "怕", "嗨",
        "不用", "不要", "吃了", "喝了", "晚安", "早安", "你好", "在吗",
    }:
        return False

    if spoken_duration_sec < 0.55 and len(bare) <= 2 and bare in _COLD_SHORT_NOISE_FRAGMENTS:
        return True
    if not has_active_context and spoken_duration_sec < 0.55 and (
        bare in _COLD_SHORT_NOISE_FRAGMENTS or len(bare) == 1
    ):
        return True
    return False

_PARALINGUISTIC_BADGE_CN: dict[str, str] = {
    "sigh": "[叹气] ",
    "sob": "[哽咽] ",
    "laugh": "[笑声] ",
    "normal": "",
}

# ModelScope 国内直连镜像列表（严禁使用 huggingface.co）
_MODELSCOPE_MIRRORS: tuple[tuple[str, str, str], ...] = (
    (
        "chriscrs/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
        "model.int8.onnx",
        "tokens.txt",
    ),
    (
        "xiaowangge/sherpa-onnx-sense-voice-small",
        "model_q8.onnx",
        "tokens.txt",
    ),
)


@dataclass
class SenseVoiceResult:
    text: str
    raw_text: str = ""
    raw_tags: list[str] = field(default_factory=list)
    paralinguistic_emotion: ParalinguisticEmotion = "normal"
    speech_pace: SpeechPace = "normal"
    chars_per_sec: float = 0.0
    pause_ratio: float = 0.0
    pause_count: int = 0
    spoken_duration_sec: float = 0.0
    is_hallucination: bool = False
    infer_ms: float = 0.0

    @property
    def has_meaningful_input(self) -> bool:
        return bool(self.text) or self.paralinguistic_emotion in {"sigh", "sob", "laugh"}


def format_user_subtitle(text: str, paralinguistic_emotion: str) -> str:
    prefix = _PARALINGUISTIC_BADGE_CN.get(paralinguistic_emotion, "")
    body = (text or "").strip()
    if not body and prefix:
        return f"{prefix.strip()}（无声情绪表达）"
    return f"{prefix}{body}"


def count_effective_units(text: str) -> int:
    """统计有效语速字数（每个汉字计 1，每个英文/数字词计 1，忽略标点空白）。"""
    return len(_EFFECTIVE_CHAR_RE.findall(text or ""))


def parse_sensevoice_and_paralinguistics(
    raw_text: str,
    *,
    raw_lang: str = "",
    raw_emotion: str = "",
    raw_event: str = "",
    extra_tokens: list[str] | None = None,
    spoken_duration_sec: float = 1.0,
    utterance_span_sec: float | None = None,
    pause_ratio: float = 0.0,
    pause_count: int = 0,
    peak_rms: float = 800.0,
) -> SenseVoiceResult:
    """剥离 SenseVoice 全部 ``<|...|>`` 原始标签，拦截底噪幻觉并融合计算副语言情绪与语速。"""
    combined_tag_sources = " ".join(
        part
        for part in [
            raw_text or "",
            raw_lang or "",
            raw_emotion or "",
            raw_event or "",
            " ".join(extra_tokens or []),
        ]
        if part
    )
    raw_tags = _SPECIAL_TAG_RE.findall(combined_tag_sources)
    upper_tags = {t.strip("<|>").upper() for t in raw_tags if t.strip("<|>")}

    # 1. 彻底剥离所有 <|...|> 特殊标记与表情噪点符号
    cleaned = _SPECIAL_TAG_RE.sub("", raw_text or "")
    cleaned = _EMOJI_NOISE_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    bare_lexical = _PUNCT_AND_SPACE_RE.sub("", cleaned).lower()

    # 2. 先识别显著副语言事件标签（叹气 / 哽咽哭泣 / 笑声）
    has_cry_tag = any(t in upper_tags for t in ("CRY", "SOB", "CRYING"))
    has_laugh_tag = any(t in upper_tags for t in ("LAUGHTER", "/LAUGHTER", "LAUGH", "GIGGLE", "CHUCKLE"))
    has_sigh_tag = any(t in upper_tags for t in ("SIGH", "BREATH", "/BREATH", "GASP", "PANT"))
    has_sad_tag = "SAD" in upper_tags
    has_happy_tag = "HAPPY" in upper_tags
    has_nospeech_tag = any(t in upper_tags for t in ("NOSPEECH", "BGM", "/BGM", "GBG", "SPEECH_NOISE"))
    has_emo_unknown = "EMO_UNKNOWN" in upper_tags

    # 3. 拦截纯底噪幻觉空文本
    is_hallucination = False
    if not bare_lexical:
        cleaned = ""
        if not (has_cry_tag or has_laugh_tag or has_sigh_tag):
            is_hallucination = True
    elif has_nospeech_tag and not (has_cry_tag or has_laugh_tag or has_sigh_tag):
        cleaned = ""
        is_hallucination = True
    elif spoken_duration_sec < 0.16 and peak_rms < 240.0 and not (has_cry_tag or has_laugh_tag or has_sigh_tag):
        cleaned = ""
        is_hallucination = True
    elif (
        bare_lexical in _NOISE_HALLUCINATION_FILLERS
        and (has_emo_unknown or spoken_duration_sec < 0.24 or peak_rms < 290.0)
        and not (has_cry_tag or has_laugh_tag or has_sigh_tag)
    ):
        cleaned = ""
        is_hallucination = True

    # 4. 计算有效语速（字/秒）与停顿特征
    eff_units = count_effective_units(cleaned)
    eff_spoken = max(spoken_duration_sec, 0.20)
    span_sec = utterance_span_sec if (utterance_span_sec and utterance_span_sec > 0) else eff_spoken
    eff_pause_ratio = float(min(1.0, max(0.0, pause_ratio)))

    # 结合净发声时长与整句跨度计算综合语速，兼顾拖长音与句中停顿
    cps_active = eff_units / eff_spoken if eff_units > 0 else 0.0
    cps_span = eff_units / max(span_sec, eff_spoken) if eff_units > 0 else 0.0
    blended_cps = 0.65 * cps_active + 0.35 * cps_span

    if eff_units == 0:
        speech_pace: SpeechPace = "slow" if (has_sigh_tag or has_cry_tag) else "normal"
    elif blended_cps < 2.6 or (eff_pause_ratio >= 0.35 and blended_cps < 3.4):
        speech_pace = "slow"
    elif blended_cps > 5.2 and eff_pause_ratio < 0.22:
        speech_pace = "fast"
    else:
        speech_pace = "normal"

    # 5. 融合事件标签 + 情绪标签 + 语速/停顿 + 词汇线索生成 paralinguistic_emotion
    emotion: ParalinguisticEmotion = "normal"
    if has_cry_tag or (
        has_sad_tag
        and (
            eff_pause_ratio >= 0.38
            or pause_count >= 2
            or any(k in cleaned for k in ("呜呜", "想哭", "哭了", "好委屈", "哽咽"))
        )
    ):
        emotion = "sob"
    elif has_laugh_tag or (
        has_happy_tag
        and (
            speech_pace == "fast"
            or any(k in cleaned for k in ("哈哈", "呵呵", "嘿嘿", "嘻嘻", "太好笑"))
        )
    ):
        emotion = "laugh"
    elif (
        has_sigh_tag
        or (has_sad_tag and (speech_pace == "slow" or eff_pause_ratio >= 0.22))
        or (
            cleaned.startswith(("唉", "哎，", "哎。", "嗨，"))
            and (speech_pace == "slow" or has_sad_tag or eff_pause_ratio >= 0.18)
        )
    ):
        emotion = "sigh"

    return SenseVoiceResult(
        text=cleaned,
        raw_text=raw_text or "",
        raw_tags=raw_tags,
        paralinguistic_emotion=emotion,
        speech_pace=speech_pace,
        chars_per_sec=round(blended_cps, 2),
        pause_ratio=round(eff_pause_ratio, 3),
        pause_count=pause_count,
        spoken_duration_sec=round(spoken_duration_sec, 3),
        is_hallucination=is_hallucination,
    )


def ensure_sensevoice_model(model_dir: Path | None = None) -> tuple[Path, Path]:
    """确保本地存在 SenseVoice-Small INT8 ONNX 模型；若缺失则从 ModelScope 国内源下载。"""
    target_dir = model_dir or settings.sensevoice_model_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    model_path = target_dir / "model.int8.onnx"
    tokens_path = target_dir / "tokens.txt"

    if (
        model_path.is_file()
        and model_path.stat().st_size >= 150_000_000
        and tokens_path.is_file()
        and tokens_path.stat().st_size >= 200_000
    ):
        return model_path, tokens_path

    last_err: Exception | None = None
    for repo_id, remote_model_name, remote_tokens_name in _MODELSCOPE_MIRRORS:
        try:
            base = f"https://modelscope.cn/models/{repo_id}/resolve/master"
            for local_dest, remote_name, min_bytes in (
                (tokens_path, remote_tokens_name, 200_000),
                (model_path, remote_model_name, 150_000_000),
            ):
                if local_dest.is_file() and local_dest.stat().st_size >= min_bytes:
                    continue
                url = f"{base}/{remote_name}"
                logger.info("Downloading SenseVoice asset from ModelScope: %s", url)
                tmp = local_dest.with_suffix(local_dest.suffix + ".part")
                with httpx.stream("GET", url, follow_redirects=True, timeout=90.0) as resp:
                    resp.raise_for_status()
                    with tmp.open("wb") as out:
                        for chunk in resp.iter_bytes(512 * 1024):
                            out.write(chunk)
                tmp.replace(local_dest)
            return model_path, tokens_path
        except Exception as exc:
            last_err = exc
            logger.warning("ModelScope mirror %s failed: %s", repo_id, exc)

    raise RuntimeError(f"无法从 ModelScope 获取 SenseVoice-Small ONNX 模型: {last_err}")


MockTranscriberFn = Callable[[np.ndarray, int, VadTurnStats], SenseVoiceResult]


class SenseVoiceEngine:
    """双工作线程隔离的 SenseVoice-Small 本地推理引擎（落实契约定案 2）。"""

    def __init__(
        self,
        *,
        model_dir: Path | None = None,
        max_workers: int | None = None,
        intra_threads: int | None = None,
    ) -> None:
        self._model_dir = model_dir or settings.sensevoice_model_dir
        self._max_workers = max(1, min(2, max_workers or settings.onnx_max_workers))
        self._intra_threads = max(1, min(4, intra_threads or settings.onnx_intra_threads))
        self._executor = ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="baize-sensevoice-onnx",
        )
        # 显式构建 ONNX Runtime SessionOptions 锁定线程数边界
        self._ort_session_options = ort.SessionOptions()
        self._ort_session_options.intra_op_num_threads = self._intra_threads
        self._ort_session_options.inter_op_num_threads = 1

        self._init_lock = threading.Lock()
        self._recognizer: sherpa_onnx.OfflineRecognizer | None = None
        self._mock_transcriber: MockTranscriberFn | None = None

    @property
    def max_workers(self) -> int:
        return self._max_workers

    @property
    def intra_op_num_threads(self) -> int:
        return self._ort_session_options.intra_op_num_threads

    @property
    def is_loaded(self) -> bool:
        return self._recognizer is not None

    def set_mock_transcriber(self, fn: MockTranscriberFn | None) -> None:
        """供单元测试注入确定性识别钩子。"""
        self._mock_transcriber = fn

    def _ensure_recognizer_sync(self) -> sherpa_onnx.OfflineRecognizer:
        if self._recognizer is not None:
            return self._recognizer
        with self._init_lock:
            if self._recognizer is not None:
                return self._recognizer
            t0 = time.perf_counter()
            model_path, tokens_path = ensure_sensevoice_model(self._model_dir)
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_path),
                tokens=str(tokens_path),
                num_threads=self._intra_threads,
                language="zh",
                use_itn=True,
                debug=False,
            )
            logger.info(
                "SenseVoice-Small INT8 ONNX loaded in %.1fms (workers=%d, intra_op_num_threads=%d)",
                (time.perf_counter() - t0) * 1000.0,
                self._max_workers,
                self._intra_threads,
            )
            return self._recognizer

    async def warmup(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._executor, self._ensure_recognizer_sync)

    def _transcribe_sync(
        self,
        pcm16: np.ndarray,
        sample_rate: int,
        stats: VadTurnStats,
    ) -> SenseVoiceResult:
        if self._mock_transcriber is not None:
            return self._mock_transcriber(pcm16, sample_rate, stats)

        if pcm16.size == 0 or (stats.spoken_duration_sec < 0.12 and stats.peak_rms < 220.0):
            return SenseVoiceResult(
                text="",
                is_hallucination=True,
                spoken_duration_sec=stats.spoken_duration_sec,
                pause_ratio=stats.pause_ratio,
                pause_count=stats.pause_count,
            )

        rec = self._ensure_recognizer_sync()
        t0 = time.perf_counter()
        samples_f32 = pcm16.astype(np.float32) / 32768.0
        stream = rec.create_stream()
        stream.accept_waveform(sample_rate, samples_f32)
        rec.decode_stream(stream)
        infer_ms = (time.perf_counter() - t0) * 1000.0

        r = stream.result
        parsed = parse_sensevoice_and_paralinguistics(
            getattr(r, "text", "") or "",
            raw_lang=getattr(r, "lang", "") or "",
            raw_emotion=getattr(r, "emotion", "") or "",
            raw_event=getattr(r, "event", "") or "",
            extra_tokens=list(getattr(r, "tokens", []) or []),
            spoken_duration_sec=stats.spoken_duration_sec,
            utterance_span_sec=stats.utterance_span_sec,
            pause_ratio=stats.pause_ratio,
            pause_count=stats.pause_count,
            peak_rms=stats.peak_rms,
        )
        parsed.infer_ms = round(infer_ms, 1)
        return parsed

    async def transcribe(
        self,
        pcm16: np.ndarray,
        sample_rate: int,
        stats: VadTurnStats,
    ) -> SenseVoiceResult:
        """在双工作线程池中异步执行 SenseVoice ONNX 推理，不阻塞事件循环。"""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor,
            self._transcribe_sync,
            pcm16,
            sample_rate,
            stats,
        )

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


sensevoice_engine = SenseVoiceEngine()
