"""Round 3 Sentence-Splitting Concurrent Streaming TTS Pipeline & Headroom-Normalized Offline Fallback.

声学护栏（严守 Round 2 实板验证结论）：
- 每一分句解码为 16kHz 16-bit 单声道 PCM 后，必须严格经过 ``_normalize_tts_headroom(target_rms=3600.0)``
  线性余量归一化，确保板端 3W 扬声器外放绝不引起 2.5cm 邻近麦克风削顶自激（稳态 ERLE > 30dB）。
- 首句满 6~10 字遇到中文标点即刻切出送入 TTS，极限压缩首字发声延迟（TTFA）；
  后续分句按 15~30 字切分并在后台并发预合成。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import io
import logging
from pathlib import Path
import re
import wave

import av
import edge_tts
import numpy as np

from app.config import settings
from app.vad_tracker import save_pcm16_wav

logger = logging.getLogger("baize.l2.tts")

FALLBACK_TEXT = (
    "灵兽白泽已收到呼唤。现在播报测试语音，"
    "你可保持安静测回声，或直接开口说话打断我。"
)
SHORT_FALLBACK_TEXT = "我在呢，先陪你慢慢缓一缓。"

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_MD_INLINE_MARKS_RE = re.compile(r"[`*_~#>]+")
_STAGE_ACTION_BRACKET_RE = re.compile(r"(?:（[^）]{1,10}）|\([^)]{1,10}\)|【[^】]{1,10}】)")
_STAGE_ACTION_SINGLE_STAR_RE = re.compile(r"(?<!\*)\*[\u4e00-\u9fff～~]{1,6}\*(?!\*)")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")

_ALL_SPLIT_PUNCT = frozenset({"，", "。", "！", "？", "；", "…", "\n", ",", "!", "?", ";"})
_HARD_SPLIT_PUNCT = frozenset({"。", "！", "？", "；", "\n", "!", "?", ";"})
_COUNTABLE_CHAR_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

DEFAULT_BAIZE_EDGE_VOICE = "zh-CN-XiaoyiNeural"


@dataclass(frozen=True)
class VoiceProfile:
    canonical_id: str
    edge_voice: str
    pitch: str
    base_rate: str
    empathetic_rate: str
    sleepy_rate: str
    label: str


_CUB_PROFILE = VoiceProfile(
    canonical_id="cub",
    edge_voice="zh-CN-YunxiaNeural",
    pitch="+0Hz",
    base_rate="+4%",
    empathetic_rate="-2%",
    sleepy_rate="-10%",
    label="灵动少年瑞兽音",
)
_LOLI_PROFILE = VoiceProfile(
    canonical_id="loli",
    edge_voice="zh-CN-XiaoyiNeural",
    pitch="+0Hz",
    base_rate="+4%",
    empathetic_rate="-2%",
    sleepy_rate="-10%",
    label="元气软萌少女音",
)
_GENTLE_PROFILE = VoiceProfile(
    canonical_id="gentle",
    edge_voice="zh-CN-XiaoxiaoNeural",
    pitch="+0Hz",
    base_rate="+2%",
    empathetic_rate="-3%",
    sleepy_rate="-10%",
    label="温润知性姐姐音",
)
_YOUTH_PROFILE = VoiceProfile(
    canonical_id="youth",
    edge_voice="zh-CN-YunxiNeural",
    pitch="+0Hz",
    base_rate="+3%",
    empathetic_rate="-2%",
    sleepy_rate="-10%",
    label="清朗阳光青年音",
)

# 完备无死角语义音色映射表（100% 覆盖 Android App ApiModels.kt / BaizeVoiceEngine.kt 与后端 UserConfig 全部枚举）
VOICE_ID_MAP: dict[str, VoiceProfile] = {
    # 1. 默认出厂声线：元气软萌少女音（zh-CN-XiaoyiNeural，锁死 +0Hz 防 2W 喇叭刺耳夹子音）
    "": _LOLI_PROFILE,
    "default": _LOLI_PROFILE,
    "baize": _LOLI_PROFILE,
    "loli": _LOLI_PROFILE,
    "soft_loli": _LOLI_PROFILE,
    "cute": _LOLI_PROFILE,
    "girl": _LOLI_PROFILE,
    "xiaoyi": _LOLI_PROFILE,
    "zh-cn-xiaoyineural": _LOLI_PROFILE,
    # 2. 灵动少年瑞兽音（zh-CN-YunxiaNeural）
    "cub": _CUB_PROFILE,
    "shota": _CUB_PROFILE,
    "yunxia": _CUB_PROFILE,
    "zh-cn-yunxianeural": _CUB_PROFILE,
    # 3. 温润知性姐姐音（zh-CN-XiaoxiaoNeural）
    "gentle": _GENTLE_PROFILE,
    "warm": _GENTLE_PROFILE,
    "warm_jade": _GENTLE_PROFILE,
    "female": _GENTLE_PROFILE,
    "xiaoxiao": _GENTLE_PROFILE,
    "zh-cn-xiaoxiaoneural": _GENTLE_PROFILE,
    # 4. 清朗阳光青年音（zh-CN-YunxiNeural）
    "youth": _YOUTH_PROFILE,
    "male": _YOUTH_PROFILE,
    "yunxi": _YOUTH_PROFILE,
    "warm_shota": _YOUTH_PROFILE,
    "boy": _YOUTH_PROFILE,
    "zh-cn-yunxineural": _YOUTH_PROFILE,
}

# 允许直接透传的微软合法中文 Neural 原始音色白名单（未知非法字符串一律回退默认 zh-CN-YunxiaNeural）
_VALID_RAW_ZH_NEURAL_MAP: dict[str, str] = {
    "zh-cn-yunxianeural": "zh-CN-YunxiaNeural",
    "zh-cn-xiaoyineural": "zh-CN-XiaoyiNeural",
    "zh-cn-xiaoxiaoneural": "zh-CN-XiaoxiaoNeural",
    "zh-cn-yunxineural": "zh-CN-YunxiNeural",
    "zh-cn-yunjianneural": "zh-CN-YunjianNeural",
    "zh-cn-yunyangneural": "zh-CN-YunyangNeural",
    "zh-cn-xiaohanneural": "zh-CN-XiaohanNeural",
    "zh-cn-xiaomoneural": "zh-CN-XiaomoNeural",
    "zh-cn-xiaoxuanneural": "zh-CN-XiaoxuanNeural",
    "zh-cn-xiaoruineural": "zh-CN-XiaoruiNeural",
    "zh-cn-xiaoshuangneural": "zh-CN-XiaoshuangNeural",
    "zh-cn-liaoning-xiaobeineural": "zh-CN-liaoning-XiaobeiNeural",
    "zh-cn-shaanxi-xiaonineural": "zh-CN-shaanxi-XiaoniNeural",
}


def resolve_voice_profile(voice_id: str | None) -> VoiceProfile:
    """将任意语义代号或原始 Neural 名称安全解析为合法 VoiceProfile；任何未知值 100% 安全回退默认少女音 zh-CN-XiaoyiNeural。"""
    if voice_id is None:
        return _LOLI_PROFILE
    key = str(voice_id).strip().lower()
    if key in VOICE_ID_MAP:
        return VOICE_ID_MAP[key]
    if key in _VALID_RAW_ZH_NEURAL_MAP:
        exact_name = _VALID_RAW_ZH_NEURAL_MAP[key]
        return VoiceProfile(
            canonical_id=exact_name,
            edge_voice=exact_name,
            pitch="+0Hz",
            base_rate="+3%",
            empathetic_rate="-2%",
            sleepy_rate="-10%",
            label=exact_name,
        )
    return _LOLI_PROFILE


_VOICE_ACTION_RE = re.compile(
    r"换回|切回|改回|恢复|用回|变回|切换|更换|换成|换到|换为|换上|换一下|换一?[个种]|"
    r"切到|改成|改为|改用|来一?[个种]|使用|用|变成|想听|要听|听听"
)
_VOICE_NEGATION_RE = re.compile(r"(?:不要|别|不用|甭|无需|没让你|不想|不需要|不希望).{0,4}$|不(?:再|太)?$")
_VOICE_TARGETS = (
    (
        _CUB_PROFILE,
        re.compile(r"小瑞兽|瑞兽音|少年(?:小兽|瑞兽|音|男声|声线|的?(?:声音|音色))|小兽(?:音|的?声音)|正太音|小少年|幼崽音|云夏"),
    ),
    (
        _LOLI_PROFILE,
        re.compile(r"软萌少女|软萌音|少女(?:音|声线|的?声音)|萝莉音|萝莉的?声音|小萝莉|萌妹音|可爱女声|甜妹音|小女孩的?声音|晓伊"),
    ),
    (
        _GENTLE_PROFILE,
        re.compile(r"温柔姐姐|知性姐姐|姐姐的?声音|姐姐音|御姐音|成熟女声|温柔女声|知性女声|温润女声|女声|晓晓"),
    ),
    (
        _YOUTH_PROFILE,
        re.compile(r"青年男声|阳光青年|青年音|青年的?声音|男生的?声音|男声|大哥哥的?声音|云希"),
    ),
    (_LOLI_PROFILE, re.compile(r"默认音色|默认的?声音|出厂音色")),
)


def detect_oral_voice_switch_intent(user_text: str) -> tuple[str, str] | None:
    """按分句识别最后一次明确的换声请求，否定只约束当前请求。"""
    clean = re.sub(r"\s+", "", user_text or "")
    clean = re.sub(r"[，,]?[呃嗯]+[，,]?", "", clean)
    clean = re.sub(r"(换一?[个种](?:音色|声线|声音)?|换成|切换到|改成)[，,]", r"\1", clean)
    for clause in reversed(re.split(r"[，,。！？!?；;、…]+", clean)):
        end = len(clause)
        for action in reversed(list(_VOICE_ACTION_RE.finditer(clause))):
            target = clause[action.end():end]
            end = action.start()
            # “不想听少女音换个少年音”中，前一个“听”的否定不约束后面的“换”。
            prefix = clause[:end]
            if prefix.endswith(("音", "男声", "女声")):
                prefix = prefix.rsplit("听", 1)[-1]
            if _VOICE_NEGATION_RE.search(prefix):
                continue
            for profile, pattern in _VOICE_TARGETS:
                match = pattern.search(target)
                if match and match.start() <= 10:
                    return profile.canonical_id, profile.label
            if action.group() in {"换回", "切回", "改回", "恢复", "用回", "变回"}:
                if re.match(r".{0,10}(?:少年|正太)", target):
                    return _CUB_PROFILE.canonical_id, _CUB_PROFILE.label
                if re.match(r".{0,10}(?:默认|原来|原本|出厂|少女|萝莉)", target):
                    return _LOLI_PROFILE.canonical_id, _LOLI_PROFILE.label
    return None


def strip_markdown_for_tts(text: str) -> str:
    """剥离 LLM 可能残留的 Markdown 标记与舞台动作括号，保留自然中文标点供分句与语音合成。"""
    if not text:
        return ""
    s = _MD_CODE_FENCE_RE.sub("", text)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _STAGE_ACTION_BRACKET_RE.sub("", s)
    s = _STAGE_ACTION_SINGLE_STAR_RE.sub("", s)
    s = _MD_INLINE_MARKS_RE.sub("", s)
    s = _MULTI_SPACE_RE.sub(" ", s)
    return s


def _effective_len(text: str) -> int:
    return len(_COUNTABLE_CHAR_RE.findall(text))


class StreamingSentenceSplitter:
    """流式中文短句切分器：首句 6~10 字遇标点即刻切出，后续分句按 15~30 字切分。"""

    def __init__(
        self,
        *,
        first_min_chars: int = 6,
        first_hard_chars: int = 16,
        next_min_chars: int = 15,
        next_hard_chars: int = 30,
    ) -> None:
        self.first_min_chars = first_min_chars
        self.first_hard_chars = first_hard_chars
        self.next_min_chars = next_min_chars
        self.next_hard_chars = next_hard_chars
        self._buf: str = ""
        self.emitted_count: int = 0

    def feed(self, delta: str) -> list[str]:
        cleaned = strip_markdown_for_tts(delta)
        if not cleaned:
            return []
        self._buf += cleaned

        sentences: list[str] = []
        while self._buf:
            is_first = self.emitted_count == 0
            min_target = self.first_min_chars if is_first else self.next_min_chars
            hard_target = self.first_hard_chars if is_first else self.next_hard_chars

            cut_idx = -1
            eff_count = 0
            for idx, ch in enumerate(self._buf):
                if _COUNTABLE_CHAR_RE.match(ch):
                    eff_count += 1

                if ch in _ALL_SPLIT_PUNCT:
                    # 包含连续省略号或引号尾巴
                    end_idx = idx + 1
                    while end_idx < len(self._buf) and self._buf[end_idx] in {"…", "”", "’", "\"", "'", "！", "？", "。"}:
                        end_idx += 1

                    if eff_count >= min_target:
                        cut_idx = end_idx
                        break
                    if not is_first and ch in _HARD_SPLIT_PUNCT and eff_count >= 10:
                        cut_idx = end_idx
                        break
                    if is_first and ch in _HARD_SPLIT_PUNCT and eff_count >= 4:
                        cut_idx = end_idx
                        break

                if eff_count >= hard_target and ch in (_ALL_SPLIT_PUNCT | {"、", "：", ":", " "}):
                    cut_idx = idx + 1
                    break

            # 超长无标点兜底切分，防止单句无限积压阻塞首包
            if cut_idx < 0 and eff_count >= hard_target + 10:
                cut_idx = len(self._buf)

            if cut_idx < 0:
                break

            piece = self._buf[:cut_idx].strip()
            self._buf = self._buf[cut_idx:].lstrip()
            if piece and _effective_len(piece) > 0:
                sentences.append(piece)
                self.emitted_count += 1

        return sentences

    def flush(self) -> list[str]:
        tail = self._buf.strip()
        self._buf = ""
        if tail and _effective_len(tail) > 0:
            self.emitted_count += 1
            return [tail]
        return []


def build_round2_greeting_text(spoken_sec: float, total_sec: float) -> str:
    eff_sec = spoken_sec if spoken_sec >= 0.25 else total_sec
    return (
        f"灵兽白泽已听清，你刚说了约 {eff_sec:.1f} 秒。"
        "现在播报测试语音，你可保持安静测回声，或直接说话打断我。"
    )


def _normalize_tts_headroom(
    pcm: np.ndarray,
    target_rms: float = 3600.0,
    peak_limit: float = 19000.0,
) -> np.ndarray:
    """Keep downlink TTS in linear cone headroom of the 3W onboard speaker for optimal AEC ERLE."""
    if pcm.size == 0:
        return pcm
    arr = pcm.astype(np.float32)
    rms = float(np.sqrt(np.mean(arr * arr)))
    scale = 1.0
    if rms > target_rms:
        scale = min(scale, target_rms / rms)
    peak = float(np.max(np.abs(arr)))
    if peak * scale > peak_limit and peak > 0:
        scale = peak_limit / peak
    if scale < 0.999:
        arr = arr * scale
    return np.clip(arr, -32767.0, 32767.0).astype(np.int16)


def decode_audio_bytes_to_pcm16(
    audio_bytes: bytes,
    target_rate: int = 16000,
    target_rms: float = 3600.0,
) -> np.ndarray:
    """Decode MP3/WAV/OGG bytes in memory into 16kHz 16-bit mono numpy array via PyAV."""
    buf = io.BytesIO(audio_bytes)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=target_rate)
    chunks: list[np.ndarray] = []
    with av.open(buf, mode="r") as container:
        for frame in container.decode(audio=0):
            for rframe in resampler.resample(frame):
                arr = rframe.to_ndarray().reshape(-1).astype(np.int16, copy=False)
                chunks.append(arr.copy())
        for rframe in resampler.resample(None):
            arr = rframe.to_ndarray().reshape(-1).astype(np.int16, copy=False)
            chunks.append(arr.copy())
    if not chunks:
        return np.empty(0, dtype=np.int16)
    return _normalize_tts_headroom(np.concatenate(chunks), target_rms=target_rms)


def load_wav_pcm16(path: Path, target_rms: float = 3600.0) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        return _normalize_tts_headroom(
            np.frombuffer(raw, dtype=np.int16).copy(),
            target_rms=target_rms,
        )


def _generate_synthetic_guqin_fallback_pcm(
    duration_sec: float = 9.0,
    sample_rate: int = 16000,
) -> np.ndarray:
    """Pure-NumPy pentatonic (宫商角徵羽) chime fallback if generated completely offline."""
    t_total = int(duration_sec * sample_rate)
    pcm = np.zeros(t_total, dtype=np.float32)
    notes_hz = [261.63, 293.66, 329.63, 392.00, 440.00, 523.25, 392.00, 329.63, 261.63]
    seg_len = max(1, int(sample_rate * min(1.0, duration_sec / max(1, len(notes_hz)))))
    for idx, freq in enumerate(notes_hz):
        start = idx * seg_len
        end = min(t_total, start + seg_len)
        n = end - start
        if n <= 0:
            break
        t = np.arange(n, dtype=np.float32) / sample_rate
        env = np.minimum(1.0, t / 0.04) * np.exp(-2.2 * t)
        wave_seg = 0.42 * env * (
            np.sin(2 * np.pi * freq * t)
            + 0.35 * np.sin(2 * np.pi * 2 * freq * t)
            + 0.15 * np.sin(2 * np.pi * 3 * freq * t)
        )
        pcm[start:end] += wave_seg
    return _normalize_tts_headroom(
        np.clip(pcm * 32767.0, -30000, 30000).astype(np.int16),
        target_rms=3600.0,
    )


async def ensure_fallback_greeting_wav(
    path: Path | None = None,
    voice: str | None = None,
) -> Path:
    """Ensure an 8~10s 16kHz Chinese fallback WAV exists on disk."""
    target = path or settings.fallback_greeting_wav
    if target.exists() and target.stat().st_size > 16000 * 2 * 6:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    tts_voice = resolve_voice_profile(voice or settings.tts_voice).edge_voice
    try:
        mp3_chunks = bytearray()
        comm = edge_tts.Communicate(FALLBACK_TEXT, voice=tts_voice)
        async with asyncio.timeout(8.0):
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    mp3_chunks.extend(chunk["data"])
        if mp3_chunks:
            pcm = decode_audio_bytes_to_pcm16(bytes(mp3_chunks), settings.sample_rate)
            if pcm.size >= settings.sample_rate * 6:
                save_pcm16_wav(target, pcm, settings.sample_rate)
                logger.info(
                    "Pre-synthesized offline Chinese fallback WAV: %s (%.2fs)",
                    target,
                    pcm.size / settings.sample_rate,
                )
                return target
    except Exception as exc:
        logger.warning("Could not pre-synthesize edge-tts fallback (%s); generating pentatonic fallback", exc)

    pcm = _generate_synthetic_guqin_fallback_pcm(9.0, settings.sample_rate)
    save_pcm16_wav(target, pcm, settings.sample_rate)
    logger.info("Generated 9.0s synthetic pentatonic fallback WAV at %s", target)
    return target


async def ensure_fallback_short_wav(
    path: Path | None = None,
    voice: str | None = None,
) -> Path:
    """预生成短句离线语音兜底包（约 2.2s），供无外网时低延迟短句降级播报。"""
    target = path or settings.fallback_short_wav
    if target.exists() and target.stat().st_size > 16000 * 2 * 1:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    tts_voice = resolve_voice_profile(voice or settings.tts_voice).edge_voice
    try:
        mp3_chunks = bytearray()
        comm = edge_tts.Communicate(SHORT_FALLBACK_TEXT, voice=tts_voice, rate="-6%")
        async with asyncio.timeout(6.0):
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    mp3_chunks.extend(chunk["data"])
        if mp3_chunks:
            pcm = decode_audio_bytes_to_pcm16(bytes(mp3_chunks), settings.sample_rate)
            if pcm.size >= settings.sample_rate:
                save_pcm16_wav(target, pcm, settings.sample_rate)
                return target
    except Exception as exc:
        logger.warning("Could not pre-synthesize short offline fallback (%s)", exc)

    pcm = _generate_synthetic_guqin_fallback_pcm(2.2, settings.sample_rate)
    save_pcm16_wav(target, pcm, settings.sample_rate)
    return target


def tts_rate_for_expression(
    expression: str | None,
    suggested_rate: str | None = None,
    voice_id: str | None = None,
) -> str:
    """按音色韵律档位与实时神态计算轻快自然语速（告别 -10% 慢速播音腔）。"""
    profile = resolve_voice_profile(voice_id)
    expr = (expression or "").strip().lower()
    if expr == "sleepy":
        return profile.sleepy_rate
    if expr in {"empathetic", "sad"}:
        return profile.empathetic_rate
    if suggested_rate and re.fullmatch(r"[+-]\d{1,2}%", suggested_rate.strip()):
        sr = suggested_rate.strip()
        if sr not in {"+0%", "-0%", "-10%"}:
            return sr
    return profile.base_rate


async def synthesize_sentence_pcm16(
    sentence_text: str,
    *,
    voice: str | None = None,
    rate: str | None = None,
    pitch: str | None = None,
    allow_offline_fallback: bool = True,
    fallback_budget: dict[str, bool] | None = None,
) -> tuple[str, np.ndarray, str]:
    """合成分句文本为 16kHz 16-bit 单声道 PCM（严格执行 VOICE_ID_MAP 安全映射、target_rms=3600 护栏与单轮至多 1 次降级兜底）。"""
    clean_text = strip_markdown_for_tts(sentence_text).strip()
    if not clean_text:
        return "", np.empty(0, dtype=np.int16), "empty"

    profile = resolve_voice_profile(voice if (voice is not None and str(voice).strip()) else settings.tts_voice)
    eff_rate = rate if (rate and re.fullmatch(r"[+-]\d{1,2}%", rate.strip())) else profile.base_rate
    eff_pitch = pitch if (pitch and re.fullmatch(r"[+-]\d{1,2}Hz", pitch.strip())) else profile.pitch

    try:
        mp3_chunks = bytearray()
        comm = edge_tts.Communicate(
            clean_text,
            voice=profile.edge_voice,
            rate=eff_rate,
            pitch=eff_pitch,
        )
        async with asyncio.timeout(settings.edge_tts_timeout_sec):
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    mp3_chunks.extend(chunk["data"])
        if mp3_chunks:
            pcm = decode_audio_bytes_to_pcm16(
                bytes(mp3_chunks),
                target_rate=settings.sample_rate,
                target_rms=3600.0,
            )
            if pcm.size > 0:
                return clean_text, pcm, "edge-tts"
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning(
            "edge-tts sentence synthesis failed (%s); voice=%s sentence=%r",
            exc,
            profile.edge_voice,
            clean_text[:30],
        )

    if not allow_offline_fallback:
        return clean_text, np.empty(0, dtype=np.int16), "failed"

    # 单轮防复读原子门闩：同一轮对话若已播放过 1 次离线兜底短音频，后续失败分句直接跳过音频仅保留状态收尾！
    if fallback_budget is not None:
        if fallback_budget.get("used"):
            return clean_text, np.empty(0, dtype=np.int16), "skipped-after-fallback"
        fallback_budget["used"] = True

    fb_short = await ensure_fallback_short_wav()
    pcm = load_wav_pcm16(fb_short, target_rms=3600.0)
    return clean_text, pcm, "local-fallback-short"


async def synthesize_greeting_pcm16(spoken_sec: float, total_sec: float) -> tuple[str, np.ndarray, str]:
    """Diagnostic 8~10s greeting -> (subtitle_text, pcm16_16khz, source_tag)."""
    text = build_round2_greeting_text(spoken_sec, total_sec)
    profile = resolve_voice_profile(settings.tts_voice)
    try:
        mp3_chunks = bytearray()
        comm = edge_tts.Communicate(
            text,
            voice=profile.edge_voice,
            rate=profile.base_rate,
            pitch=profile.pitch,
        )
        async with asyncio.timeout(settings.edge_tts_timeout_sec):
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    mp3_chunks.extend(chunk["data"])
        if mp3_chunks:
            pcm = decode_audio_bytes_to_pcm16(
                bytes(mp3_chunks),
                target_rate=settings.sample_rate,
                target_rms=3600.0,
            )
            if pcm.size >= settings.sample_rate * 5:
                return text, pcm, "edge-tts"
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("edge-tts live synthesis unavailable (%s), switching to local 9s fallback WAV", exc)

    fb_path = await ensure_fallback_greeting_wav()
    pcm = load_wav_pcm16(fb_path, target_rms=3600.0)
    fb_subtitle = f"[离线兜底播报｜刚收到约 {max(spoken_sec, total_sec):.1f}s 语音] {FALLBACK_TEXT}"
    return fb_subtitle, pcm, "local-fallback-wav"
