# -*- coding: utf-8 -*-
"""
多源 Evidence 信号标准化抽取与契约版本/时间戳工具。

遵循冻结契约 v1.0（design/接口与数据/接口契约-冻结版.md）：
- A 只消费 shared.models.Evidence，不 import B 侧任何内部实现；
- 将不同 source/modality/type 的结构化 value 映射到统一物理/心理标尺：
  - d1 情绪感受：valence ∈ [-1, 1]，arousal ∈ [0, 1]（Russell 1980）
  - d2 压力负荷：load ∈ [0, 1]（Task Force 1996 HRV + 心率 + SDK 压力 + 主观压力）
  - d3 睡眠健康：quality ∈ [0, 1]（Buysse 2014 + Wittmann 2006 社会时差）
  - d4 精力水平：energy ∈ [0, 1]（SF-36 Vitality + 活动/久坐昼夜归一化代理）
  - d5 需求意图：离散枚举 {listen, advice, rest, connect, growth}
  - d6 兴趣投入：engagement ∈ [0, 1]（PERMA Engagement / Flow / 意象共鸣）
  - safety：normal / warning / critical
"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import Dim, Evidence, RiskLevel, SCHEMA_VERSION  # noqa: E402

from .config import FusionConfig  # noqa: E402

TZ_SHANGHAI = timezone(timedelta(hours=8))

# Russell 1980 效价-唤醒环形模型常用情绪标签先验映射：(valence, arousal)
EMOTION_LABEL_PRIORS: Dict[str, Tuple[float, float]] = {
    "happy": (0.75, 0.72),
    "joy": (0.78, 0.75),
    "excited": (0.70, 0.85),
    "content": (0.58, 0.45),
    "peaceful": (0.42, 0.25),
    "calm": (0.22, 0.25),
    "neutral": (0.00, 0.35),
    "uncertain": (0.05, 0.48),
    "alert": (0.00, 0.70),
    "fatigued": (-0.22, 0.28),
    "tired": (-0.25, 0.25),
    "bored": (-0.20, 0.20),
    "tense": (-0.22, 0.78),
    "anxious": (-0.30, 0.68),
    "worried": (-0.32, 0.60),
    "stressed": (-0.35, 0.76),
    "frustrated": (-0.48, 0.70),
    "angry": (-0.68, 0.85),
    "fearful": (-0.65, 0.80),
    "sad": (-0.62, 0.28),
    "low_mood": (-0.42, 0.32),
    "depressed": (-0.75, 0.22),
    "distressed": (-0.72, 0.75),
}

# B 侧观看姿态枚举（samples/samples_README.md）→ 弱情绪先验映射
POSTURE_PRIORS: Dict[str, Tuple[float, float]] = {
    "quiet": (0.12, 0.25),
    "focused": (0.05, 0.45),
    "open": (0.42, 0.55),
    "hurried": (-0.22, 0.74),
    "farewell": (-0.35, 0.30),
}

# 需求意图标准枚举与同义映射（含 Empathy v15 NEED_CODES）
INTENT_CANONICAL: Dict[str, str] = {
    "listen": "listen",
    "venting": "listen",
    "being_understood": "listen",
    "companion": "listen",
    "倾听": "listen",
    "advice": "advice",
    "problem_solving": "advice",
    "knowledge": "advice",
    "建议": "advice",
    "rest": "rest",
    "relax": "rest",
    "sleep": "rest",
    "休息": "rest",
    "connect": "connect",
    "share": "connect",
    "social": "connect",
    "联结": "connect",
    "growth": "growth",
    "reflect": "growth",
    "plan": "growth",
    "成长": "growth",
}

# 用于识别“口头说没事/还好”等掩饰性平静声明（供跨维身心冲突判定使用）
_CALM_OR_DENIAL_RE = re.compile(
    r"(?:我没事|没事的?|还好|挺好的?|不紧张|不累|没压力|不用担心|一切正常|我很好|没关系)"
)
_FATIGUE_CLAIM_RE = re.compile(
    r"(?:好累|很累|太累|累死|困死|很困|脑子转不动|没精力|没力气|筋疲力尽|撑不住|疲惫|头昏)"
)
_ENGAGEMENT_POSITIVE_RE = re.compile(
    r"(?:画了一|弹琴|写作|摄影|跑步|运动|做饭|看书|很投入|挺开心的|心流|专注|享受|有成就感)"
)


def clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(x)))


def parse_iso_ts(ts: Optional[str]) -> Optional[datetime]:
    """解析 ISO-8601 时间字符串，统一转换为东八区 aware datetime。"""
    if not ts or not isinstance(ts, str):
        return None
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ_SHANGHAI)
    return dt.astimezone(TZ_SHANGHAI)


def format_iso_ts(dt: datetime) -> str:
    """格式化为冻结契约要求的东八区 ISO-8601 字符串。"""
    return dt.astimezone(TZ_SHANGHAI).isoformat(timespec="seconds")


def parse_semver(version: str) -> Tuple[int, int]:
    """解析 schema_version（如 '1.0', '1.1', '2.0'）为 (major, minor)。"""
    parts = (version or "1.0").strip().lstrip("vV").split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
        return major, minor
    except (ValueError, IndexError):
        return 1, 0


def check_schema_compatibility(
    ev_version: str,
    expected_version: str = SCHEMA_VERSION,
    supported_major: int = 1,
) -> Tuple[bool, Optional[str]]:
    """
    契约五第 5 条：schema 版本兼容性检查。
    - 主版本相同：向后兼容（以较大版本为准，缺失字段按默认）；
    - 主版本不同：语义冲突，拒收并产出告警。
    返回 (is_compatible, warning_message)。
    """
    ev_maj, ev_min = parse_semver(ev_version)
    exp_maj, exp_min = parse_semver(expected_version)
    if ev_maj != supported_major or ev_maj != exp_maj:
        return (
            False,
            f"schema_version 语义冲突：收到 v{ev_version}，内核仅支持主版本 v{supported_major}.x，已拒收该证据",
        )
    if ev_min > exp_min:
        return (
            True,
            f"收到较新契约小版本 v{ev_version}（当前内核 v{expected_version}），按较大版本语义向下兼容",
        )
    return True, None


def _as_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


@dataclass
class ExtractedSignal:
    """从单条 Evidence 中提取的标准化维度信号。"""
    evidence: Evidence
    dimension: Dim
    scalar: Optional[float] = None           # d1: valence∈[-1,1]; d2/d3/d4/d6: [0,1]; d5: None
    secondary: Optional[float] = None        # d1: arousal∈[0,1]; d2: recovery_hint 等
    label: Optional[str] = None              # 离散标签（情绪词、意图枚举等）
    components: Dict[str, float] = field(default_factory=dict)
    is_calm_or_denial: bool = False          # 是否属于“口头说没事/还好”的平静宣称
    safety_risk: RiskLevel = RiskLevel.normal
    safety_reason: Optional[str] = None
    has_structured_signal: bool = False


def _extract_d1(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    sig = ExtractedSignal(evidence=ev, dimension=Dim.d1)
    claim = ev.claim or ""
    sig.is_calm_or_denial = bool(_CALM_OR_DENIAL_RE.search(claim))

    valence = _as_float(val.get("valence"))
    arousal = _as_float(val.get("arousal"))
    raw_label = val.get("label") or val.get("emotion")
    posture = val.get("posture")

    if valence is not None:
        sig.scalar = clip(valence, -1.0, 1.0)
        sig.has_structured_signal = True
    if arousal is not None:
        sig.secondary = clip(arousal, 0.0, 1.0)

    if isinstance(raw_label, str) and raw_label.strip():
        lbl = raw_label.strip().lower()
        sig.label = lbl
        if sig.scalar is None and lbl in EMOTION_LABEL_PRIORS:
            sig.scalar, prior_arousal = EMOTION_LABEL_PRIORS[lbl]
            if sig.secondary is None:
                sig.secondary = prior_arousal
            sig.has_structured_signal = True
        elif sig.secondary is None and lbl in EMOTION_LABEL_PRIORS:
            sig.secondary = EMOTION_LABEL_PRIORS[lbl][1]

    # B 侧观看姿态（gaze_posture）按契约三归入 d1 作为弱情绪线索
    if sig.scalar is None and isinstance(posture, str) and posture.strip():
        p_key = posture.strip().lower()
        if p_key in POSTURE_PRIORS:
            sig.scalar, sig.secondary = POSTURE_PRIORS[p_key]
            sig.label = p_key
            sig.has_structured_signal = True

    # 原九维内核桥接（severity ∈ [0, 1]，越高越低落）
    if sig.scalar is None and "severity" in val:
        sev = _as_float(val.get("severity"))
        if sev is not None:
            sig.scalar = clip(-0.85 * clip(sev, 0.0, 1.0), -1.0, 0.0)
            sig.secondary = 0.30
            sig.label = "low_mood" if sev < 0.65 else "depressed"
            sig.has_structured_signal = True

    if sig.scalar is not None and sig.secondary is None:
        sig.secondary = 0.50

    if sig.scalar is not None:
        sig.components["valence"] = sig.scalar
    if sig.secondary is not None:
        sig.components["arousal"] = sig.secondary
    return sig


def _extract_d2(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    p = cfg.d2
    sig = ExtractedSignal(evidence=ev, dimension=Dim.d2)
    claim = ev.claim or ""
    sig.is_calm_or_denial = bool(_CALM_OR_DENIAL_RE.search(claim))

    weighted_sum = 0.0
    weight_total = 0.0

    # 1. 心率负荷（兼容 hr / heart_rate）
    hr = _as_float(val.get("hr") if "hr" in val else val.get("heart_rate"))
    if hr is not None:
        rest = _as_float(val.get("personal_hr_rest")) or p.hr_rest
        high = _as_float(val.get("personal_hr_high")) or p.hr_high
        if not (0 < rest < high and math.isfinite(high)):
            rest, high = p.hr_rest, p.hr_high
        s_hr = clip((hr - rest) / max(1.0, high - rest), 0.0, 1.0)
        sig.components["hr_load"] = s_hr
        weighted_sum += p.w_hr * s_hr
        weight_total += p.w_hr
        # 同步检查生理极值安全守门
        if hr >= cfg.safety.critical_hr_high or hr <= cfg.safety.critical_hr_low:
            sig.safety_risk = RiskLevel.critical
            sig.safety_reason = f"实时心率出现极端异常（{int(hr)} bpm），需优先确认身体安全"
        elif hr >= cfg.safety.warning_hr_high or hr <= cfg.safety.warning_hr_low:
            sig.safety_risk = RiskLevel.warning
            sig.safety_reason = f"实时心率显著偏离静息常模（{int(hr)} bpm）"

    # 2. HRV 负荷（RMSSD 对数反比映射，Task Force 1996）
    rmssd = _as_float(val.get("rmssd"))
    if rmssd is not None and rmssd > 0:
        ln_hi = math.log(max(p.rmssd_high, p.rmssd_low + 1.0))
        ln_lo = math.log(max(5.0, p.rmssd_low))
        s_hrv = clip((ln_hi - math.log(max(5.0, rmssd))) / max(0.01, ln_hi - ln_lo), 0.0, 1.0)
        sig.components["hrv_load"] = s_hrv
        weighted_sum += p.w_hrv * s_hrv
        weight_total += p.w_hrv

    # 3. 手表 SDK 压力值（0-100）
    stress = _as_float(val.get("stress"))
    if stress is not None:
        s_sdk = clip(stress / 100.0 if stress > 1.0 else stress, 0.0, 1.0)
        sig.components["sdk_stress"] = s_sdk
        weighted_sum += p.w_stress * s_sdk
        weight_total += p.w_stress

    # 4. 主观压力自述（1-10 分或 0-1 浮点）
    subj = _as_float(
        val.get("subjective_stress")
        if "subjective_stress" in val
        else val.get("stress_score")
    )
    if subj is not None:
        s_subj = clip((subj - 1.0) / 9.0, 0.0, 1.0) if subj > 1.0 else clip(subj, 0.0, 1.0)
        sig.components["subjective_stress"] = s_subj
        weighted_sum += p.w_subjective * s_subj
        weight_total += p.w_subjective

    # 5. 直接给定的 load 标量
    direct_load = _as_float(val.get("load"))
    if direct_load is not None and weight_total == 0.0:
        sig.components["load"] = clip(direct_load, 0.0, 1.0)
        weighted_sum = sig.components["load"]
        weight_total = 1.0

    # 6. 血氧安全守门（若附带在体征包中）
    spo2 = _as_float(val.get("spo2"))
    if spo2 is not None:
        if spo2 < cfg.safety.critical_spo2_low:
            sig.safety_risk = RiskLevel.critical
            sig.safety_reason = f"血氧饱和度极低（{spo2:.1f}%），需立即关注身体状况"
        elif spo2 < cfg.safety.warning_spo2_low and sig.safety_risk == RiskLevel.normal:
            sig.safety_risk = RiskLevel.warning
            sig.safety_reason = f"血氧饱和度偏低（{spo2:.1f}%）"

    if weight_total > 0.0:
        sig.scalar = clip(weighted_sum / weight_total, 0.0, 1.0)
        sig.has_structured_signal = True
    return sig


def _extract_d3(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    p = cfg.d3
    sig = ExtractedSignal(evidence=ev, dimension=Dim.d3)

    weighted_sum = 0.0
    weight_total = 0.0

    # 1. 睡眠时长 & 睡眠债（Buysse 2014）
    sleep_min = _as_float(val.get("sleep_min"))
    if sleep_min is not None:
        debt = max(0.0, p.sleep_need_min - sleep_min)
        q_dur = clip(1.0 - debt / max(1.0, p.sleep_need_min - p.sleep_min_floor), 0.0, 1.0)
        if sleep_min > 600.0:
            # 过度嗜睡（>10h）轻微折减节律健康度
            q_dur = max(0.65, q_dur - (sleep_min - 600.0) / 600.0)
        sig.components["duration_score"] = q_dur
        sig.components["sleep_debt_min"] = debt
        weighted_sum += p.w_duration * q_dur
        weight_total += p.w_duration

    # 2. 睡眠效率（%）
    eff = _as_float(val.get("efficiency") if "efficiency" in val else val.get("sleep_efficiency"))
    if eff is not None:
        q_eff = clip((eff - p.efficiency_floor) / max(1.0, p.efficiency_ceil - p.efficiency_floor), 0.0, 1.0)
        sig.components["efficiency_score"] = q_eff
        weighted_sum += p.w_efficiency * q_eff
        weight_total += p.w_efficiency

    # 3. 睡眠结构（深睡 + REM 占比）
    deep_min = _as_float(val.get("deep_min"))
    rem_min = _as_float(val.get("rem_min"))
    if sleep_min and sleep_min > 0 and (deep_min is not None or rem_min is not None):
        restorative_ratio = ((deep_min or 0.0) + (rem_min or 0.0)) / sleep_min
        q_arch = clip(restorative_ratio / max(0.1, p.ideal_deep_rem_ratio), 0.0, 1.0)
        sig.components["architecture_score"] = q_arch
        weighted_sum += p.w_architecture * q_arch
        weight_total += p.w_architecture

    # 4. 可选：7 日入睡规律性 SD（分钟）与社会时差（小时，Wittmann 2006）
    bedtime_sd = _as_float(val.get("bedtime_sd_min"))
    social_jetlag = _as_float(val.get("social_jetlag_h"))
    if bedtime_sd is not None or social_jetlag is not None:
        reg_parts = []
        if bedtime_sd is not None:
            reg_parts.append(clip(1.0 - bedtime_sd / 120.0, 0.0, 1.0))
        if social_jetlag is not None:
            reg_parts.append(clip(1.0 - abs(social_jetlag) / 3.0, 0.0, 1.0))
        q_reg = sum(reg_parts) / len(reg_parts)
        sig.components["regularity_score"] = q_reg
        weighted_sum += p.w_regularity * q_reg
        weight_total += p.w_regularity

    # 5. 九维睡眠障碍文本映射（severity 越高，睡眠质量越差）
    if weight_total == 0.0 and "severity" in val:
        sev = _as_float(val.get("severity"))
        if sev is not None:
            sig.components["self_report_sleep"] = clip(1.0 - sev, 0.0, 1.0)
            weighted_sum = sig.components["self_report_sleep"]
            weight_total = 1.0

    # 6. 直接睡眠质量标量
    direct_q = _as_float(val.get("sleep_quality"))
    if weight_total == 0.0 and direct_q is not None:
        sig.components["sleep_quality"] = clip(direct_q, 0.0, 1.0)
        weighted_sum = sig.components["sleep_quality"]
        weight_total = 1.0

    if weight_total > 0.0:
        sig.scalar = clip(weighted_sum / weight_total, 0.0, 1.0)
        sig.has_structured_signal = True
    return sig


def _extract_d4(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    p = cfg.d4
    sig = ExtractedSignal(evidence=ev, dimension=Dim.d4)

    weighted_sum = 0.0
    weight_total = 0.0

    # 1. 主观疲劳 VAS（1-10，越高越疲惫 → 精力越低）
    vas = _as_float(val.get("fatigue_vas") if "fatigue_vas" in val else val.get("vas"))
    if vas is not None:
        e_vas = 1.0 - (clip((vas - 1.0) / 9.0, 0.0, 1.0) if vas > 1.0 else clip(vas, 0.0, 1.0))
        sig.components["vas_energy"] = e_vas
        weighted_sum += p.w_vas * e_vas
        weight_total += p.w_vas

    # 2. 步数与久坐活动代理（区分 steps_1h 短期窗口 vs steps 日内累计）
    steps_1h = _as_float(val.get("steps_1h"))
    steps_day = _as_float(val.get("steps"))
    sedentary_min = _as_float(val.get("sedentary_min"))

    if steps_1h is not None:
        step_score = clip(steps_1h / max(1.0, p.steps_1h_target), 0.0, 1.0)
        if sedentary_min is not None:
            sed_score = clip(1.0 - sedentary_min / max(1.0, p.sedentary_1h_limit), 0.0, 1.0)
            act_raw = p.w_steps_in_activity * step_score + (1.0 - p.w_steps_in_activity) * sed_score
        else:
            act_raw = step_score
        e_act = clip(p.activity_baseline_floor + (1.0 - p.activity_baseline_floor) * act_raw, 0.0, 1.0)
        sig.components["activity_energy"] = e_act
        weighted_sum += p.w_activity * e_act
        weight_total += p.w_activity
    elif steps_day is not None or sedentary_min is not None:
        dt = parse_iso_ts(ev.ts)
        # 按日内清醒小时（默认 07:00 起算）动态调整期望步数与久坐占比，防止清晨误判低精力
        awake_hours = max(1.5, (dt.hour + dt.minute / 60.0) - 7.0) if dt else 8.0
        expected_steps = min(p.steps_day_target, awake_hours * 420.0)
        parts: List[Tuple[float, float]] = []
        if steps_day is not None:
            parts.append((p.w_steps_in_activity, clip(steps_day / max(100.0, expected_steps), 0.0, 1.0)))
        if sedentary_min is not None:
            sed_ratio = sedentary_min / max(60.0, awake_hours * 60.0)
            parts.append((1.0 - p.w_steps_in_activity, clip(1.0 - sed_ratio / 0.65, 0.0, 1.0)))
        w_sum = sum(w for w, _ in parts)
        act_raw = sum(w * v for w, v in parts) / max(1e-6, w_sum)
        e_act = clip(p.activity_baseline_floor + (1.0 - p.activity_baseline_floor) * act_raw, 0.0, 1.0)
        sig.components["activity_energy"] = e_act
        weighted_sum += p.w_activity * e_act
        weight_total += p.w_activity

    # 3. 文本疲劳线索 / 九维 fatigue 严重度 / 直接 energy 标量
    direct_energy = _as_float(val.get("energy"))
    if direct_energy is not None:
        e_dir = clip(direct_energy, 0.0, 1.0)
        sig.components["direct_energy"] = e_dir
        weighted_sum += p.w_text * e_dir
        weight_total += p.w_text
    elif "severity" in val:
        sev = _as_float(val.get("severity"))
        if sev is not None:
            e_sev = clip(1.0 - sev, 0.0, 1.0)
            sig.components["fatigue_severity_energy"] = e_sev
            weighted_sum += p.w_text * e_sev
            weight_total += p.w_text
    elif weight_total == 0.0 and _FATIGUE_CLAIM_RE.search(ev.claim or ""):
        sig.components["claim_fatigue"] = 0.28
        weighted_sum += p.w_text * 0.28
        weight_total += p.w_text

    if weight_total > 0.0:
        sig.scalar = clip(weighted_sum / weight_total, 0.0, 1.0)
        sig.has_structured_signal = True
    return sig


def _extract_d5(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    sig = ExtractedSignal(evidence=ev, dimension=Dim.d5)
    raw_intent = val.get("intent") or val.get("need") or val.get("label")
    if isinstance(raw_intent, str) and raw_intent.strip():
        key = raw_intent.strip().lower()
        sig.label = INTENT_CANONICAL.get(key, key)
        sig.has_structured_signal = True
    urgency = val.get("urgency")
    if isinstance(urgency, str):
        urgency_map = {"low": 0.25, "mid": 0.55, "medium": 0.55, "high": 0.90}
        if urgency.lower() in urgency_map:
            sig.secondary = urgency_map[urgency.lower()]
    return sig


def _extract_d6(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    sig = ExtractedSignal(evidence=ev, dimension=Dim.d6)

    # 1. 直接投入度 / 意象共鸣相似度（B 侧 imagery_match）
    score = _as_float(
        val.get("engagement")
        if "engagement" in val
        else val.get("resonance_score")
        if "resonance_score" in val
        else val.get("similarity")
        if "similarity" in val
        else val.get("flow_score")
    )
    if score is not None:
        sig.scalar = clip(score, 0.0, 1.0)
        sig.components["engagement_score"] = sig.scalar
        sig.has_structured_signal = True

    # 2. 活动前后状态变化 Δ(d1, d2)：d1 上升且 d2 下降 → 正向后效活动
    delta_d1 = _as_float(val.get("delta_d1"))
    delta_d2 = _as_float(val.get("delta_d2"))
    if sig.scalar is None and (delta_d1 is not None or delta_d2 is not None):
        pos_effect = 0.50 + 0.35 * (delta_d1 or 0.0) - 0.30 * (delta_d2 or 0.0)
        sig.scalar = clip(pos_effect, 0.0, 1.0)
        sig.components["after_effect_score"] = sig.scalar
        sig.has_structured_signal = True

    # 3. 九维 anhedonia（快感缺失）反向映射
    if sig.scalar is None and "severity" in val:
        sev = _as_float(val.get("severity"))
        if sev is not None:
            sig.scalar = clip(1.0 - sev, 0.0, 1.0)
            sig.components["anhedonia_inverse"] = sig.scalar
            sig.has_structured_signal = True

    # 4. 文本正向投入线索兜底
    if sig.scalar is None and _ENGAGEMENT_POSITIVE_RE.search(ev.claim or ""):
        sig.scalar = 0.72
        sig.components["claim_engagement"] = 0.72
        sig.has_structured_signal = True

    if isinstance(val.get("activity"), str) and val["activity"].strip():
        sig.label = val["activity"].strip()
    return sig


def _extract_safety(ev: Evidence, cfg: FusionConfig) -> ExtractedSignal:
    val = ev.value or {}
    sig = ExtractedSignal(evidence=ev, dimension=Dim.safety)
    raw_level = str(val.get("risk_level") or val.get("severity") or val.get("level") or "").strip().lower()

    if raw_level in {"critical", "high", "severe", "emergency"}:
        sig.safety_risk = RiskLevel.critical
        sig.scalar = 1.0
        sig.has_structured_signal = True
    elif raw_level in {"warning", "medium", "moderate", "mid"}:
        sig.safety_risk = RiskLevel.warning
        sig.scalar = 0.6
        sig.has_structured_signal = True
    elif raw_level in {"normal", "low", "none", "safe"}:
        sig.safety_risk = RiskLevel.normal
        sig.scalar = 0.0
        sig.has_structured_signal = True
    elif ev.type == "red_flag":
        # 明确标为 red_flag 但未细分等级时按高安全原则至少视为 warning（或有高置信度时 critical）
        if (ev.confidence or 0.0) >= 0.75:
            sig.safety_risk = RiskLevel.critical
            sig.scalar = 1.0
        else:
            sig.safety_risk = RiskLevel.warning
            sig.scalar = 0.6
        sig.has_structured_signal = True

    sig.safety_reason = ev.claim or str(val.get("reason") or "触发安全阀信号")
    sig.label = sig.safety_risk.value
    return sig


def extract_signal(ev: Evidence, config: Optional[FusionConfig] = None) -> ExtractedSignal:
    """将任意合法 Evidence 标准化为对应维度的 ExtractedSignal。"""
    cfg = config or FusionConfig.default()
    if ev.dimension == Dim.d1:
        return _extract_d1(ev, cfg)
    if ev.dimension == Dim.d2:
        return _extract_d2(ev, cfg)
    if ev.dimension == Dim.d3:
        return _extract_d3(ev, cfg)
    if ev.dimension == Dim.d4:
        return _extract_d4(ev, cfg)
    if ev.dimension == Dim.d5:
        return _extract_d5(ev, cfg)
    if ev.dimension == Dim.d6:
        return _extract_d6(ev, cfg)
    return _extract_safety(ev, cfg)
