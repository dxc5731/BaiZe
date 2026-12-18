# -*- coding: utf-8 -*-
"""B 侧 #6 主动干预模式策略（三档闸门）—— 产品策略/护栏（确定性，非打分算法）。

用户设置里的「主动干预模式」：
- silent（勿扰）：不主动（唯一例外：critical 安全红旗穿透，走最私密通道）
- gentle（中档，默认）：弹卡片 + 轻微震动，不语音；所有内容类（含情绪）允许
- open（完全放开）：可主动说话（语音）+ 卡片/震动；高敏感内容仍不语音

管的是"主动干预"（手表/桌搭/App 主动提醒、卡片、语音），不管用户主动发起的对话回复。
夜间免打扰/冷却/24h 频次是放行之后的二道软门；critical 穿透绕过所有抑制。
"""
from __future__ import annotations

from enum import Enum
from typing import Dict, List, Optional, Tuple

from .models import StateSnapshot

MAX_INTERVENTIONS_24H = 3
DEFAULT_THRESHOLDS = {"high": 0.65, "mid": 0.45}  # 仅供可选的文案/强度参考


class InterventionMode(str, Enum):
    silent = "silent"   # 勿扰
    gentle = "gentle"   # 中档（默认）
    open = "open"       # 完全放开


class InterventionType(str, Enum):
    body = "body"                    # 久坐/喝水/吃药/到点休息
    emotion = "emotion"              # 情绪/心情
    care = "care"                    # 主动关怀/聊天
    safety_critical = "safety_critical"  # critical 安全红旗


class Channel(str, Enum):
    none = "none"                    # 不主动
    card_vibrate = "card_vibrate"    # 弹卡片 + 轻微震动（不语音）
    voice = "voice"                  # 可主动说话（语音/TTS）+ 卡片/震动
    private_push = "private_push"    # 仅 critical 穿透：静默 + 推手机（最私密）


DEFAULT_INTERVENTION_MODE = InterventionMode.gentle


def _val(x) -> str:
    return str(getattr(x, "value", x) or "")


def _rl(snapshot: Optional[StateSnapshot]) -> str:
    if snapshot is None:
        return "normal"
    return _val(snapshot.risk_level) or "normal"


def _conf(dim) -> float:
    if dim is None or dim.confidence is None:
        return 0.0
    return float(dim.confidence)


def score_state_need(snapshot: StateSnapshot) -> Tuple[float, List[str]]:
    """可选：状态强度参考（d2 压力 / d1 负效价 / d4 低精力 + warning）。

    仅作文案/档位强度参考，**不参与"能不能主动干预"的准入**（准入由模式策略决定）。
    """
    s = 0.0
    why: List[str] = []
    d2 = snapshot.d2
    if d2 is not None and d2.value is not None:
        s += 0.30 * max(0.0, min(1.0, float(d2.value))) * (_conf(d2) or 0.5)
        why.append("d2_load")
    d1 = snapshot.d1
    if d1 is not None and d1.value is not None:
        s += 0.25 * max(0.0, -float(d1.value)) * (_conf(d1) or 0.5)
        why.append("d1_negative")
    d4 = snapshot.d4
    if d4 is not None and d4.value is not None:
        s += 0.15 * (1.0 - max(0.0, min(1.0, float(d4.value)))) * (_conf(d4) or 0.5)
        why.append("d4_low_energy")
    if _rl(snapshot) == "warning":
        s += 0.25
        why.append("risk_warning")
    return min(1.0, s), why


def decide_intervention(
    mode: InterventionMode | str = DEFAULT_INTERVENTION_MODE,
    intervention_type: InterventionType | str = InterventionType.body,
    *,
    sensitive: bool = False,
    context: Optional[dict] = None,
    snapshot: Optional[StateSnapshot] = None,
) -> Dict[str, object]:
    """#6 主动干预的准入决策。

    返回 ``{allowed, channel, reason, mode, type, sensitive, bypass}``。
    优先级：critical 安全穿透 > 模式硬门（silent）> 二道软门（在场/冷却/免打扰/24h 频次）> 通道选择。
    context 可含：``presence``(默认 True)、``dnd``、``cooldown_remaining_s``、
    ``recent_interventions_24h``、``risk``("normal|warning|critical")。
    """
    m = _val(mode)
    t = _val(intervention_type)
    ctx = context or {}
    risk = _val(ctx.get("risk")) or _rl(snapshot)
    base: Dict[str, object] = {
        "mode": m, "type": t, "sensitive": bool(sensitive), "bypass": False,
    }

    # 安全优先：critical 无条件穿透一切抑制，走最私密通道
    if risk == "critical" or t == InterventionType.safety_critical.value:
        return {**base, "allowed": True, "channel": Channel.private_push.value,
                "bypass": True, "reason": "safety_critical_bypass"}

    # 模式硬门：勿扰什么都不主动
    if m == InterventionMode.silent.value:
        return {**base, "allowed": False, "channel": Channel.none.value, "reason": "mode_silent"}

    # 二道软门（放行之后再压一层）
    if not bool(ctx.get("presence", True)):
        return {**base, "allowed": False, "channel": Channel.none.value, "reason": "not_present"}
    if float(ctx.get("cooldown_remaining_s", 0) or 0) > 0:
        return {**base, "allowed": False, "channel": Channel.none.value, "reason": "cooldown"}
    if bool(ctx.get("dnd", False)):
        return {**base, "allowed": False, "channel": Channel.none.value, "reason": "dnd"}
    if int(ctx.get("recent_interventions_24h", 0) or 0) >= MAX_INTERVENTIONS_24H:
        return {**base, "allowed": False, "channel": Channel.none.value, "reason": "over_freq"}

    # 通道选择
    if m == InterventionMode.open.value:
        if sensitive:
            return {**base, "allowed": True, "channel": Channel.card_vibrate.value,
                    "reason": "mode_open_sensitive"}
        return {**base, "allowed": True, "channel": Channel.voice.value, "reason": "mode_open"}

    # gentle（默认）：卡片 + 轻震，不语音（情绪也允许，vevent 用轻通道）
    return {**base, "allowed": True, "channel": Channel.card_vibrate.value, "reason": "mode_gentle"}


def can_intervene(
    mode: InterventionMode | str = DEFAULT_INTERVENTION_MODE,
    intervention_type: InterventionType | str = InterventionType.body,
    *,
    sensitive: bool = False,
    context: Optional[dict] = None,
    snapshot: Optional[StateSnapshot] = None,
) -> bool:
    """便捷布尔入口：是否允许主动干预。"""
    return bool(decide_intervention(
        mode, intervention_type, sensitive=sensitive, context=context, snapshot=snapshot,
    )["allowed"])
