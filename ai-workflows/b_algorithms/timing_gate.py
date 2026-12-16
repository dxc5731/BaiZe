# -*- coding: utf-8 -*-
"""B 侧 #6 时机闸门打分（StateSnapshot + 情境 → 要不要开口/档位）。

与既有 `care_plan_workflow` 的"限频 + 夜间免打扰"互补：本模块是**通用打分闸门**，
输出 {open, level, score, reason}，可被任意主动关怀/动作卡调用。

硬门：不在场 / 冷却中 / 免打扰 / 24h 过于频繁 → 不开口；
风险 critical → 无条件开口（安全优先，绕过所有抑制）；
风险 warning → 允许绕过免打扰（仍守冷却/在场）。
"""
from __future__ import annotations
from typing import Dict, List, Optional, Tuple

from .models import StateSnapshot, RiskLevel

# 阈值（数据标定项），可按场景覆盖
DEFAULT_THRESHOLDS = {"high": 0.65, "mid": 0.45}
MAX_INTERVENTIONS_24H = 3


def _rl(snapshot: StateSnapshot) -> str:
    r = snapshot.risk_level
    return getattr(r, "value", r) or "normal"


def _conf(dim) -> float:
    if dim is None or dim.confidence is None:
        return 0.0
    return float(dim.confidence)


def score_state_need(snapshot: StateSnapshot) -> Tuple[float, List[str]]:
    """状态需求强度 0~1（越高越该关心）。d2=压力负荷(0..1)，d1=效价(-1..1)，d4=精力(0..1)。"""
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


def should_intervene(
    snapshot: StateSnapshot,
    context: Optional[dict] = None,
    *,
    thresholds: Optional[Dict[str, float]] = None,
) -> dict:
    """#6：时机闸门。context 可含：
    presence(bool,默认True)、dnd(bool)、cooldown_remaining_s(float)、
    last_intervention_min(float)、recent_interventions_24h(int)。
    """
    ctx = context or {}
    thr = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    risk = _rl(snapshot)
    presence = bool(ctx.get("presence", True))
    dnd = bool(ctx.get("dnd", False))
    cooldown = float(ctx.get("cooldown_remaining_s", 0) or 0)
    recent = int(ctx.get("recent_interventions_24h", 0) or 0)

    # 安全优先：critical 无条件开口
    if risk == "critical":
        return {"open": True, "level": "high", "score": 1.0, "reason": "risk_critical"}

    need, why = score_state_need(snapshot)

    if not presence:
        return {"open": False, "level": "low", "score": round(need, 3), "reason": "not_present"}
    if cooldown > 0:
        return {"open": False, "level": "low", "score": round(need, 3), "reason": "cooldown"}
    if dnd and risk != "warning":
        return {"open": False, "level": "low", "score": round(need, 3), "reason": "dnd"}
    if recent >= MAX_INTERVENTIONS_24H:
        return {"open": False, "level": "low", "score": round(need, 3), "reason": "over_freq"}

    if need >= thr["high"]:
        return {"open": True, "level": "high", "score": round(need, 3), "reason": "need_high"}
    if need >= thr["mid"]:
        return {"open": True, "level": "mid", "score": round(need, 3), "reason": "need_mid"}
    if risk == "warning":
        return {"open": True, "level": "mid", "score": round(max(need, thr["mid"]), 3), "reason": "risk_warning"}
    return {"open": False, "level": "low", "score": round(need, 3), "reason": "need_low"}
