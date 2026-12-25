"""Wake-word Chinese->ESP-SR MultiNet7 Pinyin Conversion, Wuyin Track Normalization & Turn Deduplicator."""

from __future__ import annotations

import re
import time
from pypinyin import Style, lazy_pinyin

_CJK_OR_ALPHA_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z]+")
_NON_AZ_RE = re.compile(r"[^a-z]+")

_WUYIN_MAP: dict[str, str] = {
    "gong": "wu_gong",
    "wu-gong": "wu_gong",
    "wu_gong": "wu_gong",
    "shang": "wu_shang",
    "wu-shang": "wu_shang",
    "wu_shang": "wu_shang",
    "jue": "wu_jiao",
    "jiao": "wu_jiao",
    "wu-jiao": "wu_jiao",
    "wu_jiao": "wu_jiao",
    "zhi": "wu_zhi",
    "wu-zhi": "wu_zhi",
    "wu_zhi": "wu_zhi",
    "yu": "wu_yu",
    "wu-yu": "wu_yu",
    "wu_yu": "wu_yu",
    "white-noise": "white_noise",
    "white_noise": "white_noise",
    "stop": "stop",
}


def chinese_to_multinet_pinyin(wake_word_cn: str) -> str:
    """将中文唤醒词转换为 ESP-SR MultiNet7 标准无声调拼音（ü 强制转 v，单空格分隔）。

    示例：
    - "小团子" -> "xiao tuan zi"
    - "小绿宝" -> "xiao lv bao"
    - "女巫"   -> "nv wu"
    - "白泽白泽" -> "bai ze bai ze"
    """
    raw = (wake_word_cn or "").strip()
    if not raw:
        return ""

    syllables: list[str] = []
    for token in _CJK_OR_ALPHA_RE.findall(raw):
        if "\u4e00" <= token[0] <= "\u9fff":
            # v_to_u=False 让 pypinyin 在 Style.NORMAL 下直接将 ü 输出为 v（如 绿 -> lv, 女 -> nv）
            py_list = lazy_pinyin(token, style=Style.NORMAL, v_to_u=False, strict=False)
            for item in py_list:
                cleaned = (
                    item.lower()
                    .replace("ü", "v")
                    .replace("Ü", "v")
                    .replace("u:", "v")
                )
                cleaned = _NON_AZ_RE.sub("", cleaned)
                if cleaned:
                    syllables.append(cleaned)
        else:
            cleaned = (
                token.lower()
                .replace("ü", "v")
                .replace("Ü", "v")
                .replace("u:", "v")
            )
            cleaned = _NON_AZ_RE.sub("", cleaned)
            if cleaned:
                syllables.append(cleaned)

    return " ".join(syllables)


def normalize_wuyin_track(track_code: str | None) -> str | None:
    """按 CONTRACT_L1_L2_L3.md 2.4 节将短码/长码统一归一为下划线目录名（如 yu/wu-yu -> wu_yu）。"""
    if not track_code:
        return None
    key = track_code.strip().lower()
    return _WUYIN_MAP.get(key, key.replace("-", "_"))


_RENAME_NEGATION_RE = re.compile(r"(?:不要|别|不用|甭|无需|没让你|千万别|不想|不是).{0,6}$")
_RENAME_PAST_COMPLAINT_RE = re.compile(r"(?:(?:刚刚|刚才).{0,8}(?:叫你|喊你)|没反应|不理我|听不见|没听见)")
_RENAME_RESET_RE = re.compile(
    r"(?:(?:换回|切回|改回|恢复|用回)(?:默认|原来|原本|出厂)(?:的)?(?:唤醒词|名字|称呼)|"
    r"(?:把)?(?:你的)?(?:唤醒词|名字)(?:换回|切回|改回|恢复)(?:默认|原来|原本|出厂))"
)
_RENAME_MODAL_SUFFIX = (
    r"(?=(?:好不好|好吗|行不行|行吗|可以吗|可不可以|对不对|好啦|好吧|吧|吗|嘛|呢|呀|啊|哦|啦|呐|咯|噢)?"
    r"(?:[，。！？,.!?~\s”\"」』]|$))"
)
_RENAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:把)?(?:你的|白泽的)?唤醒词(?:改成|改为|换成|设为|设置成|变成|定成|定为|叫做?|是)"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:给你)?(?:改个?新?名字?|起个?新?名字?|取个?新?名字?|换个?新?名字?)(?:叫|叫做|为|成)"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:把你|将你)(?:的名字)?(?:改成|改为|换成|叫做?)"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:以后|今后|从现在起|从今天起|待会儿|接下来).{0,8}?(?:我|咱|我们)?(?:可以|能|能不能|想|要|就|都|改)?"
        r"(?:叫你|喊你|称呼你|管你叫)(?:为|做)?[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?"
        + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:我|咱|我们)(?:以后|今后)?(?:可以|能|能不能|可不可以|想|要|就)(?:叫你|喊你|称呼你|管你叫)(?:为|做)?"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:以后|今后)(?:你就叫|你叫做?|改叫)[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?"
        + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:以后|今后)?(?:我)?(?:叫你|喊你|称呼你)[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?"
        + _RENAME_MODAL_SUFFIX
    ),
)
_RENAME_INVALID_NAMES = frozenset(
    {
        "你",
        "我",
        "他",
        "她",
        "它",
        "什么",
        "啥",
        "谁",
        "哪个",
        "怎么",
        "干嘛",
        "干啥",
        "出来",
        "过来",
        "起来",
        "起床",
        "说话",
        "帮忙",
        "听听",
        "看看",
        "半天",
        "好久",
        "几声",
        "一声",
        "两声",
        "一下",
        "名字",
        "唤醒词",
    }
)
_RENAME_INVALID_PREFIXES = ("什么", "啥", "怎么", "干嘛", "干啥", "出来", "过来", "起来", "起床", "说话", "半天")
_HOMOPHONE_CLARIFY_RE = re.compile(r"[，,、\s]([\u4e00-\u9fff]{1,3})的([\u4e00-\u9fff])")
_ASSISTANT_REFUSAL_KEYWORDS = ("不能改", "改不了", "无法修改", "不可以叫")


def _apply_homophone_clarification(name: str, tail_text: str) -> str:
    if not tail_text or not name:
        return name
    m = _HOMOPHONE_CLARIFY_RE.search(tail_text)
    if not m:
        return name
    target_char = m.group(2)
    target_py = lazy_pinyin(target_char, style=Style.NORMAL, strict=False)[0].lower()
    chars = list(name)
    for idx in range(len(chars) - 1, -1, -1):
        ch_py = lazy_pinyin(chars[idx], style=Style.NORMAL, strict=False)[0].lower()
        if ch_py == target_py:
            chars[idx] = target_char
            return "".join(chars)
    return name


def detect_oral_wake_word_rename(user_text: str, assistant_text: str = "") -> str | None:
    """确定性口头改唤醒词提取（覆盖祈使句与礼貌问句如“我以后可以叫你小代吗？”，支持同音字纠偏）。"""
    clean = (user_text or "").strip()
    if not clean or _RENAME_PAST_COMPLAINT_RE.search(clean):
        return None
    if assistant_text and any(k in assistant_text for k in _ASSISTANT_REFUSAL_KEYWORDS):
        return None

    m_reset = _RENAME_RESET_RE.search(clean)
    if m_reset and not _RENAME_NEGATION_RE.search(clean[: m_reset.start()]):
        return "白泽白泽"

    for pat in _RENAME_PATTERNS:
        m = pat.search(clean)
        if not m:
            continue
        if _RENAME_NEGATION_RE.search(clean[: m.start()]):
            continue
        cand = m.group(1).strip()
        if not cand or cand in _RENAME_INVALID_NAMES:
            continue
        if any(cand.startswith(pfx) for pfx in _RENAME_INVALID_PREFIXES):
            continue
        if "什么" in cand or "怎么" in cand or "没反应" in cand:
            continue
        cand = _apply_homophone_clarification(cand, clean[m.end(1) :])
        if chinese_to_multinet_pinyin(cand):
            return cand
    return None


class TurnCommandDeduplicator:
    """按 turn_id（或 request_id）维护 5 秒滑动窗口幂等去重（落实契约定案 3）。"""

    def __init__(self, ttl_sec: float = 5.0) -> None:
        self.ttl_sec = ttl_sec
        self._seen: dict[str, float] = {}

    def _prune(self, now: float) -> None:
        expired = [k for k, exp in self._seen.items() if exp <= now]
        for k in expired:
            self._seen.pop(k, None)

    def should_accept(self, turn_id: str | None, channel_key: str = "ui_state") -> bool:
        """首次见到 (turn_id, channel_key) 返回 True 并记录；TTL 窗口内重复出现返回 False。"""
        if not turn_id:
            return True
        now = time.monotonic()
        self._prune(now)
        composite = f"{channel_key}:{turn_id}"
        if composite in self._seen:
            return False
        self._seen[composite] = now + self.ttl_sec
        return True
