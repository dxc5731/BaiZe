"""Deterministic oral scheduled reminder parser & fallback for BaiZe Layer 2 Gateway (Round 8 Task 2.3).

当用户口头向白泽表达明确的定时提醒诉求（如“五分钟后提醒我把养生壶的陈皮水喝了”、“晚上八点叫我背单词”、“10秒后提醒我活动肩颈”），
而云端大模型偶发在回复末尾漏吐 ``[[CMD]] create_reminder`` 时，本模块确定性解析相对时长或日历时刻并补写入 L3 ``Reminder(type="strong")``，
确保用户口头约定强提醒 100% 不漏单。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any

_CN_TZ = timezone(timedelta(hours=8))

_CN_DIGIT_MAP: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "俩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_REMINDER_TRIGGER_RE = re.compile(
    r"(?:提醒我|叫我|喊我|通知我|叮嘱我|叫醒我|记得提醒|帮我定个?.{0,4}闹钟)"
)

_CANCEL_GUARD_WORDS = ("取消提醒", "不要提醒", "不用提醒", "删掉提醒", "关闭提醒")

_REL_HALF_HOUR_RE = re.compile(r"半(?:个)?小时(?:以?后|之?后|后)?")
_REL_QUARTER_RE = re.compile(r"一刻钟(?:以?后|之?后|后)?")
_REL_NUM_UNIT_RE = re.compile(
    r"(?P<num>\d{1,3}|[零〇一二两俩三四五六七八九十百]+)\s*(?P<half>半)?\s*"
    r"(?P<unit>秒钟?|分钟?|分|小时|钟头|个小时)(?:以?后|之?后|后)"
)

_CLOCK_TIME_RE = re.compile(
    r"(?P<day>今天|今晚|今夜|明天|明早|明晚|后天)?"
    r"\s*(?P<period>凌晨|早上|早晨|上午|中午|午后|下午|傍晚|晚上|夜里|夜间)?"
    r"\s*(?P<hour>\d{1,2}|[零〇一二两三四五六七八九十]+)\s*(?:点|:|：)"
    r"(?:\s*(?P<minute>半|一刻|三刻|\d{1,2}|[零〇一二两三四五六七八九十]+)\s*分?)?"
)


def parse_chinese_int(token: str) -> int | None:
    """将阿拉伯数字或 0~999 中文数字解析为整数。"""
    s = token.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)

    total = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGIT_MAP:
            current = _CN_DIGIT_MAP[ch]
        elif ch == "十":
            total += (current if current > 0 else 1) * 10
            current = 0
        elif ch == "百":
            total += (current if current > 0 else 1) * 100
            current = 0
        else:
            return None
    return total + current


def _extract_reminder_matter(user_text: str) -> str:
    m = _REMINDER_TRIGGER_RE.search(user_text)
    tail = user_text[m.end() :] if m else user_text
    tail = re.sub(r"^[，,。！!？?\s去把记得要一下]+", lambda mo: "把" if "把" in mo.group(0) else "", tail)
    tail = re.sub(r"[，,。！!？?呀啊哦呢吧嘛~～\s]+$", "", tail).strip()
    if len(tail) >= 2:
        return tail[:120]
    cleaned = re.sub(r"[，,。！!？?\s]+$", "", user_text.strip())
    return cleaned[:120] if cleaned else "处理约定事项"


def has_create_reminder_effect(response_meta: dict[str, Any] | None) -> bool:
    if not isinstance(response_meta, dict):
        return False
    for item in response_meta.get("side_effects") or []:
        if isinstance(item, dict) and item.get("type") == "create_reminder":
            return True
    return False


def parse_oral_reminder_intent(
    user_text: str,
    assistant_text: str = "",
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """从用户口头话语解析定时强提醒意图，返回 ``{type, trigger_time, trigger_time_iso, text, delta_sec}``；非提醒话语返回 ``None``。"""
    u_txt = (user_text or "").strip()
    if not u_txt or any(w in u_txt for w in _CANCEL_GUARD_WORDS):
        return None
    if not _REMINDER_TRIGGER_RE.search(u_txt):
        return None

    base_now = (now or datetime.now(timezone.utc)).astimezone(_CN_TZ)
    trigger_cn: datetime | None = None

    # 1. 优先匹配相对时长（如“半小时后”、“一刻钟后”、“五分钟后”、“10秒后”）
    if _REL_HALF_HOUR_RE.search(u_txt):
        trigger_cn = base_now + timedelta(minutes=30)
    elif _REL_QUARTER_RE.search(u_txt):
        trigger_cn = base_now + timedelta(minutes=15)
    else:
        m_rel = _REL_NUM_UNIT_RE.search(u_txt)
        if m_rel:
            num = parse_chinese_int(m_rel.group("num"))
            if num is not None and num > 0:
                unit = m_rel.group("unit")
                has_half = bool(m_rel.group("half"))
                if unit.startswith("秒"):
                    sec = float(num)
                elif unit in {"分", "分钟"}:
                    sec = float(num) * 60.0 + (30.0 if has_half else 0.0)
                else:
                    sec = float(num) * 3600.0 + (1800.0 if has_half else 0.0)
                if 1.0 <= sec <= 7 * 86400.0:
                    trigger_cn = base_now + timedelta(seconds=sec)

    # 2. 匹配日历钟点（如“晚上八点叫我背单词”、“明天早上7点半提醒我吃早饭”）
    if trigger_cn is None:
        m_clk = _CLOCK_TIME_RE.search(u_txt)
        if m_clk:
            hour = parse_chinese_int(m_clk.group("hour"))
            raw_min = m_clk.group("minute")
            if raw_min == "半":
                minute = 30
            elif raw_min == "一刻":
                minute = 15
            elif raw_min == "三刻":
                minute = 45
            elif raw_min:
                parsed_m = parse_chinese_int(raw_min)
                minute = parsed_m if parsed_m is not None else 0
            else:
                minute = 0

            if hour is not None and 0 <= hour <= 23 and 0 <= minute <= 59:
                period = m_clk.group("period") or ""
                day_tok = m_clk.group("day") or ""
                if period in {"下午", "午后", "傍晚", "晚上", "夜里", "夜间"} or day_tok in {"今晚", "今夜", "明晚"}:
                    if 1 <= hour <= 11:
                        hour += 12
                elif period == "中午" and 1 <= hour <= 3:
                    hour += 12
                elif period == "凌晨" and hour == 12:
                    hour = 0

                day_offset = 0
                if day_tok in {"明天", "明早", "明晚"}:
                    day_offset = 1
                elif day_tok == "后天":
                    day_offset = 2

                candidate = (base_now + timedelta(days=day_offset)).replace(
                    hour=hour,
                    minute=minute,
                    second=0,
                    microsecond=0,
                )
                if candidate <= base_now and day_offset == 0:
                    # 若如“八点提醒我”当前已过上午 8 点但尚未到晚上 8 点且未指明早晚，优先取当天 20:00，否则顺延次日
                    if not period and not day_tok and candidate.hour < 12 and (candidate + timedelta(hours=12)) > base_now:
                        candidate = candidate + timedelta(hours=12)
                    else:
                        candidate = candidate + timedelta(days=1)
                trigger_cn = candidate

    if trigger_cn is None:
        return None

    # 若助手明确拒绝了创建提醒则不强插
    a_txt = (assistant_text or "").strip()
    if any(neg in a_txt for neg in ("无法设置提醒", "不能定闹钟", "访客模式下不能")):
        return None

    matter = _extract_reminder_matter(u_txt)
    trig_utc = trigger_cn.astimezone(timezone.utc)
    delta_sec = max(1, int(round((trig_utc - base_now.astimezone(timezone.utc)).total_seconds())))
    return {
        "type": "strong",
        "trigger_time": trig_utc,
        "trigger_time_iso": trig_utc.isoformat(),
        "text": matter,
        "delta_sec": delta_sec,
    }
