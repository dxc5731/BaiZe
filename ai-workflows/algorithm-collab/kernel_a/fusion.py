# -*- coding: utf-8 -*-
"""
#1 六维估计与融合公式（A 侧：理解与证据内核）。

冻结契约签名：
    def fuse_to_snapshot(user_id: str, ev_list: List[Evidence],
                         window: str = "instant") -> StateSnapshot

严格遵守冻结契约五条兜底规则（design/接口与数据/接口契约-冻结版.md §5）：
1. 证据缺 confidence → 记 null，融合时不参与常规加权；若某维全缺 confidence 则不下结论；
2. 状态维度无数据 → {value: None, confidence: None, evidence_ids: []}, readiness[dim]=False；
3. 多源冲突 → 调用 resolve_conflicts 检出后，该维不下数值裁决（value=None, label='conflict_ask_only'），
   readiness[dim]=False，交由上游转“只发问不裁决”策略；
4. 风险等级 critical 优先于一切，立即标红并交由下游熔断/转介；
5. schema_version 不一致：同主版本取较大版本号向下兼容，跨主版本语义冲突则拒收并告警。
"""
from __future__ import annotations

import logging
import math
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import (  # noqa: E402
    Dim,
    DimState,
    Evidence,
    RiskLevel,
    SCHEMA_VERSION,
    StateSnapshot,
    empty_dim,
)

from .confidence import ConfidenceBreakdown, explain_confidence  # noqa: E402
from .config import FusionConfig  # noqa: E402
from .conflict import resolve_conflicts  # noqa: E402
from .signals import (  # noqa: E402
    ExtractedSignal,
    TZ_SHANGHAI,
    check_schema_compatibility,
    clip,
    extract_signal,
    format_iso_ts,
    parse_iso_ts,
    parse_semver,
)

logger = logging.getLogger(__name__)

_SIX_DIMS = (Dim.d1, Dim.d2, Dim.d3, Dim.d4, Dim.d5, Dim.d6)
_RISK_RANK = {RiskLevel.normal: 0, RiskLevel.warning: 1, RiskLevel.critical: 2}


@dataclass
class FusionReport:
    """带全链路可解释性信息的融合报告（供 Demo、标定与评测使用）。"""
    snapshot: StateSnapshot
    conflict_report: Dict
    confidence_breakdowns: List[ConfidenceBreakdown] = field(default_factory=list)
    schema_warnings: List[str] = field(default_factory=list)
    rejected_evidence_ids: List[str] = field(default_factory=list)
    safety_reasons: List[str] = field(default_factory=list)
    dimension_details: Dict[str, Dict] = field(default_factory=dict)
    critical_evidence_ids: list[str] = field(default_factory=list)


def _select_effective_schema_version(versions: List[str]) -> str:
    """契约五第 5 条：同主版本内以 schema_version 较大者为准。"""
    candidates = [SCHEMA_VERSION] + [v for v in versions if v]
    return max(candidates, key=parse_semver)


def _combine_confidence(weighted_confs: List[Tuple[float, float]]) -> float:
    """
    多源证据融合置信度公式：
    以加权平均置信度为基准，多条独立有效证据一致印证时给予有界对数增益（上限 0.98）。
    """
    if not weighted_confs:
        return 0.0
    total_w = sum(w for w, _ in weighted_confs)
    if total_w <= 0:
        return 0.0
    base = sum(w * c for w, c in weighted_confs) / total_w
    k = len(weighted_confs)
    corroboration_bonus = 0.06 * min(1.0, math.log1p(max(0, k - 1)))
    return round(clip(base + corroboration_bonus, 0.0, 0.98), 4)


def _label_d1(valence: float, arousal: float, dominant_label: Optional[str], cfg: FusionConfig) -> str:
    p = cfg.d1
    if valence <= p.strong_negative_threshold:
        if arousal >= p.high_arousal_threshold:
            return "angry" if dominant_label == "angry" else "distressed"
        return "sad"
    if valence <= p.negative_valence_threshold:
        if arousal >= p.high_arousal_threshold:
            return "tense"
        if arousal >= p.mid_arousal_threshold:
            return "anxious"
        return "fatigued" if dominant_label in {"fatigued", "tired"} else "low_mood"
    if valence >= p.positive_valence_threshold:
        if arousal >= 0.62:
            return "happy"
        return "content"
    # 中性效价区间
    if arousal >= p.high_arousal_threshold:
        return "alert"
    if dominant_label == "uncertain":
        return "uncertain"
    return "calm" if arousal <= 0.40 else "neutral"


def _label_d2(load: float, cfg: FusionConfig) -> str:
    if load >= cfg.d2.high_load_threshold:
        return "high_load"
    if load >= cfg.d2.moderate_load_threshold:
        return "moderate_load"
    return "low_load"


def _label_d3(quality: float, cfg: FusionConfig) -> str:
    if quality < cfg.d3.debt_threshold:
        return "sleep_debt"
    if quality < cfg.d3.well_rested_threshold:
        return "suboptimal_sleep"
    return "well_rested"


def _label_d4(energy: float, cfg: FusionConfig) -> str:
    if energy < cfg.d4.low_energy_threshold:
        return "low_energy"
    if energy < cfg.d4.energetic_threshold:
        return "moderate_energy"
    return "energetic"


def _label_d6(engagement: float, cfg: FusionConfig) -> str:
    if engagement >= cfg.d6.high_threshold:
        return "high_engagement"
    if engagement >= cfg.d6.moderate_threshold:
        return "moderate_engagement"
    return "low_engagement"


def _d2_type_weight(ev_type: str, cfg: FusionConfig) -> float:
    mapping = {
        "heart_rate": cfg.d2.w_hr,
        "hrv": cfg.d2.w_hrv,
        "stress": cfg.d2.w_stress,
        "subjective_stress": cfg.d2.w_subjective,
    }
    return mapping.get(ev_type, 0.35)


def _d4_type_weight(ev_type: str, cfg: FusionConfig) -> float:
    mapping = {
        "fatigue_vas": cfg.d4.w_vas,
        "activity": cfg.d4.w_activity,
        "nine_dim_fatigue": cfg.d4.w_text,
        "fatigue_text": cfg.d4.w_text,
    }
    return mapping.get(ev_type, 0.35)


def _fuse_dimension(
    dim: Dim,
    entries: List[Tuple[Evidence, ExtractedSignal, ConfidenceBreakdown]],
    dim_conflict_status: str,
    window: str,
    cfg: FusionConfig,
) -> Tuple[DimState, bool, Dict]:
    """
    融合单个维度，返回 (DimState, is_ready_flag, detail_dict)。
    严格落实兜底规则：无数据 / 缺置信度 / 冲突均不下草率裁决。
    """
    if not entries:
        return empty_dim(), False, {"status": "missing"}

    all_ids = [ev.evidence_id for ev, _, _ in entries]

    # 契约五第 3 条：存在未解决冲突 → 不下数值裁决，readiness=False，转只发问策略
    if dim_conflict_status == "conflict":
        valid_scores = [bd.score for _, _, bd in entries if not bd.is_missing_confidence]
        reduced_conf = (
            round(clip(statistics.mean(valid_scores) * cfg.conflict.conflict_confidence_factor, 0.05, 0.60), 4)
            if valid_scores
            else None
        )
        return (
            DimState(
                value=None,
                confidence=reduced_conf,
                label="conflict_ask_only",
                evidence_ids=all_ids,
            ),
            False,
            {"status": "conflict_ask_only", "evidence_count": len(all_ids)},
        )

    # 契约五第 1 条：区分有 confidence 证据与缺失 confidence 证据（缺失者不参与常规加权）
    weighted_entries = [item for item in entries if not item[2].is_missing_confidence]
    if not weighted_entries:
        # 全部证据均缺 confidence：仅保留溯源 evidence_ids，不下数值结论
        return (
            DimState(value=None, confidence=None, label=None, evidence_ids=all_ids),
            False,
            {"status": "all_missing_confidence", "evidence_count": len(all_ids)},
        )

    min_ready_conf = cfg.readiness_min_confidence.get(dim.value, 0.25)

    # ---- d5：离散需求与意图维度（value=None, label=主意图） ----
    if dim == Dim.d5:
        votes: Dict[str, float] = {}
        confs: Dict[str, List[float]] = {}
        used_ids: List[str] = []
        for ev, sig, bd in weighted_entries:
            if not sig.label:
                continue
            votes[sig.label] = votes.get(sig.label, 0.0) + bd.score
            confs.setdefault(sig.label, []).append(bd.score)
            used_ids.append(ev.evidence_id)
        if not votes:
            return empty_dim(), False, {"status": "no_intent_label"}
        best_intent = max(votes.items(), key=lambda x: x[1])[0]
        # 主意图置信度：得票占比 × 该意图平均可信度
        total_votes = sum(votes.values())
        share = votes[best_intent] / max(1e-6, total_votes)
        best_conf = round(clip(max(confs[best_intent]) * (0.55 + 0.45 * share), 0.0, 0.98), 4)
        ready = best_conf >= min_ready_conf
        return (
            DimState(
                value=None,
                confidence=best_conf,
                label=best_intent,
                evidence_ids=used_ids,
            ),
            ready,
            {"status": "fused", "intent_votes": {k: round(v, 4) for k, v in votes.items()}},
        )

    # ---- d1：情绪感受（效价 + 唤醒度二维加权融合） ----
    if dim == Dim.d1:
        v_num, v_den = 0.0, 0.0
        a_num, a_den = 0.0, 0.0
        w_confs: List[Tuple[float, float]] = []
        used_ids = []
        best_label = None
        best_label_w = -1.0

        for ev, sig, bd in weighted_entries:
            if sig.scalar is None:
                continue
            t_w = cfg.d1.type_weights.get(ev.type, 0.65)
            eff_w = max(1e-4, bd.score * t_w)
            v_num += eff_w * sig.scalar
            v_den += eff_w
            if sig.secondary is not None:
                a_num += eff_w * sig.secondary
                a_den += eff_w
            w_confs.append((eff_w, bd.score))
            used_ids.append(ev.evidence_id)
            if sig.label and eff_w > best_label_w:
                best_label_w = eff_w
                best_label = sig.label

        if v_den <= 0.0:
            return empty_dim(), False, {"status": "no_scalar"}

        fused_v = round(clip(v_num / v_den, -1.0, 1.0), 4)
        fused_a = round(clip(a_num / a_den, 0.0, 1.0), 4) if a_den > 0 else 0.50
        fused_conf = _combine_confidence(w_confs)
        label = _label_d1(fused_v, fused_a, best_label, cfg)
        ready = fused_conf >= min_ready_conf
        return (
            DimState(value=fused_v, confidence=fused_conf, label=label, evidence_ids=used_ids),
            ready,
            {"status": "fused", "valence": fused_v, "arousal": fused_a, "dominant_raw_label": best_label},
        )

    # ---- d2 / d3 / d4 / d6：连续 [0, 1] 维度加权融合 ----
    s_num, s_den = 0.0, 0.0
    w_confs = []
    used_ids = []
    sleep_mins: List[float] = []

    for ev, sig, bd in weighted_entries:
        if sig.scalar is None:
            continue
        if dim == Dim.d2:
            sub_w = _d2_type_weight(ev.type, cfg)
        elif dim == Dim.d4:
            sub_w = _d4_type_weight(ev.type, cfg)
        else:
            sub_w = 1.0
        eff_w = max(1e-4, bd.score * sub_w)
        s_num += eff_w * sig.scalar
        s_den += eff_w
        w_confs.append((eff_w, bd.score))
        used_ids.append(ev.evidence_id)
        if dim == Dim.d3 and ev.value and ev.value.get("sleep_min") is not None:
            try:
                sleep_mins.append(float(ev.value["sleep_min"]))
            except (TypeError, ValueError):
                pass

    if s_den <= 0.0:
        return empty_dim(), False, {"status": "no_scalar"}

    fused_val = clip(s_num / s_den, 0.0, 1.0)

    # d3 7d 窗口规律性补偿：若存在多日不同睡眠时长，计算波动惩罚
    extra_detail: Dict = {"status": "fused"}
    if dim == Dim.d3 and window == "7d" and len(sleep_mins) >= 3:
        sd_min = statistics.pstdev(sleep_mins)
        reg_score = clip(1.0 - sd_min / 150.0, 0.0, 1.0)
        fused_val = clip(0.85 * fused_val + 0.15 * reg_score, 0.0, 1.0)
        extra_detail["sleep_duration_sd_min"] = round(sd_min, 2)

    fused_val = round(fused_val, 4)
    fused_conf = _combine_confidence(w_confs)

    if dim == Dim.d2:
        label = _label_d2(fused_val, cfg)
    elif dim == Dim.d3:
        label = _label_d3(fused_val, cfg)
    elif dim == Dim.d4:
        label = _label_d4(fused_val, cfg)
    else:
        label = _label_d6(fused_val, cfg)

    ready = fused_conf >= min_ready_conf
    return (
        DimState(value=fused_val, confidence=fused_conf, label=label, evidence_ids=used_ids),
        ready,
        extra_detail,
    )


def fuse_with_report(
    user_id: str,
    ev_list: List[Evidence],
    window: str = "instant",
    *,
    now_ts: Optional[str] = None,
    config: Optional[FusionConfig] = None,
    enable_conflict_gate: bool = True,
    use_simple_mean_baseline: bool = False,
) -> FusionReport:
    """
    执行六维融合并返回完整的 FusionReport（含 StateSnapshot、冲突判定、可信度分解与告警）。
    注：use_simple_mean_baseline 仅用于 #9 消融实验对比。
    """
    cfg = config or FusionConfig.load_calibrated()

    # 1. 契约五第 5 条：schema 版本校验 + 用户隔离 + 过滤归档证据
    schema_warnings: List[str] = []
    rejected_ids: List[str] = []
    valid_evs: List[Evidence] = []

    for ev in ev_list or []:
        if ev.user_id != user_id:
            rejected_ids.append(ev.evidence_id)
            continue
        ok, warn = check_schema_compatibility(
            ev.schema_version,
            expected_version=SCHEMA_VERSION,
            supported_major=cfg.supported_schema_major,
        )
        if warn:
            schema_warnings.append(f"[{ev.evidence_id}] {warn}")
            logger.warning("%s: %s", ev.evidence_id, warn)
        if not ok:
            rejected_ids.append(ev.evidence_id)
            continue
        if ev.status.value == "archived":
            continue
        valid_evs.append(ev)

    # 2. 确定快照参考时间（取外部指定 now_ts 或当前批次最新证据 ts，历史回放与实时均确定）
    parsed_dts = [(parse_iso_ts(e.ts), e.ts) for e in valid_evs]
    parsed_dts = [(dt, raw) for dt, raw in parsed_dts if dt is not None]
    if now_ts:
        ref_dt = parse_iso_ts(now_ts) or datetime.now(TZ_SHANGHAI)
        ref_ts_str = format_iso_ts(ref_dt)
    elif parsed_dts:
        ref_dt = max(parsed_dts, key=lambda x: x[0])[0]
        ref_ts_str = format_iso_ts(ref_dt)
    else:
        ref_dt = datetime.now(TZ_SHANGHAI)
        ref_ts_str = format_iso_ts(ref_dt)

    # 3. 按 window 最大有效时长剔除过窗陈旧证据
    in_window_evs: List[Evidence] = []
    for ev in valid_evs:
        ev_dt = parse_iso_ts(ev.ts)
        if ev_dt is not None:
            age_min = (ref_dt - ev_dt).total_seconds() / 60.0
            if age_min < -5.0:
                # 略微容忍 5 分钟时钟漂移；更遥远未来时间戳不纳入当前瞬时窗口
                continue
            max_age = cfg.get_max_age(window, ev.dimension.value)
            if age_min > max_age:
                continue
        in_window_evs.append(ev)

    # 4. #3 多源冲突判定
    if enable_conflict_gate and not use_simple_mean_baseline:
        conflict_report = resolve_conflicts(in_window_evs, window=window, now_ts=ref_ts_str, config=cfg)
    else:
        conflict_report = {
            "status": "agree" if in_window_evs else "missing",
            "note": "冲突门控已关闭（消融基线模式）",
            "policy": "normal",
            "dimension_status": {d.value: "agree" for d in _SIX_DIMS},
            "conflicts": [],
            "suggested_questions": [],
        }

    # 5. #2 证据可信度打分 + 信号抽取 + 安全阀聚合
    by_dim: Dict[Dim, List[Tuple[Evidence, ExtractedSignal, ConfidenceBreakdown]]] = {d: [] for d in _SIX_DIMS}
    breakdowns: List[ConfidenceBreakdown] = []
    highest_risk = RiskLevel.normal
    safety_reasons: List[str] = []
    safety_evidence_ids: List[str] = []
    critical_evidence_ids: list[str] = []

    for ev in in_window_evs:
        sig = extract_signal(ev, cfg)
        if use_simple_mean_baseline:
            raw_c = ev.confidence if ev.confidence is not None else 0.5
            bd = ConfidenceBreakdown(
                evidence_id=ev.evidence_id,
                score=round(raw_c, 4),
                raw_confidence=ev.confidence,
                source_weight=1.0,
                freshness=1.0,
                consistency=1.0,
                traceability=1.0,
                status_weight=1.0,
                age_minutes=0.0,
                is_missing_confidence=False,
            )
        else:
            bd = explain_confidence(
                ev,
                now_ts=ref_ts_str,
                peer_ev_list=in_window_evs,
                window=window,
                config=cfg,
            )
        breakdowns.append(bd)

        # 契约五第 4 条：安全阀（critical 优先于一切）
        if sig.safety_risk != RiskLevel.normal:
            if _RISK_RANK[sig.safety_risk] > _RISK_RANK[highest_risk]:
                highest_risk = sig.safety_risk
            if sig.safety_reason:
                safety_reasons.append(f"[{ev.evidence_id}] {sig.safety_reason}")
            safety_evidence_ids.append(ev.evidence_id)
            if sig.safety_risk == RiskLevel.critical:
                critical_evidence_ids.append(ev.evidence_id)

        if ev.dimension in by_dim:
            by_dim[ev.dimension].append((ev, sig, bd))

    # 6. #1 逐维融合
    dim_states: Dict[str, DimState] = {}
    readiness: Dict[str, bool] = {}
    dim_details: Dict[str, Dict] = {}
    all_snapshot_evidence_ids: List[str] = []

    for dim in _SIX_DIMS:
        dim_conf_status = conflict_report["dimension_status"].get(dim.value, "missing")
        if use_simple_mean_baseline:
            state, ready, detail = _fuse_simple_mean_baseline(dim, by_dim[dim], cfg)
        else:
            state, ready, detail = _fuse_dimension(dim, by_dim[dim], dim_conf_status, window, cfg)
        dim_states[dim.value] = state
        readiness[dim.value] = ready
        dim_details[dim.value] = detail
        for eid in state.evidence_ids:
            if eid not in all_snapshot_evidence_ids:
                all_snapshot_evidence_ids.append(eid)

    for eid in safety_evidence_ids:
        if eid not in all_snapshot_evidence_ids:
            all_snapshot_evidence_ids.append(eid)

    # 契约五第 4 条守卫：critical 风险优先于一切，压制普通闲聊追问建议
    if highest_risk == RiskLevel.critical:
        conflict_report = dict(conflict_report)
        conflict_report["policy"] = "crisis_circuit_breaker"
        conflict_report["suggested_questions"] = []
        conflict_report["note"] = "已触发 critical 安全阀，优先执行安全熔断与转介，暂停普通状态提问。"

    # 7. 构造符合冻结契约 v1.0 的 StateSnapshot
    snap_ts_slug = ref_dt.strftime("%Y%m%d_%H%M")
    eff_schema_ver = _select_effective_schema_version([e.schema_version for e in in_window_evs])
    produced_at = format_iso_ts(datetime.now(TZ_SHANGHAI))

    snapshot = StateSnapshot(
        snapshot_id=f"ss_{user_id}_{snap_ts_slug}_{window}",
        user_id=user_id,
        ts=ref_ts_str,
        window=window,
        d1=dim_states["d1"],
        d2=dim_states["d2"],
        d3=dim_states["d3"],
        d4=dim_states["d4"],
        d5=dim_states["d5"],
        d6=dim_states["d6"],
        risk_level=highest_risk,
        readiness=readiness,
        evidence_ids=all_snapshot_evidence_ids,
        schema_version=eff_schema_ver,
        produced_at=produced_at,
    )

    return FusionReport(
        snapshot=snapshot,
        conflict_report=conflict_report,
        confidence_breakdowns=breakdowns,
        schema_warnings=schema_warnings,
        rejected_evidence_ids=rejected_ids,
        safety_reasons=safety_reasons,
        critical_evidence_ids=critical_evidence_ids,
        dimension_details=dim_details,
    )


def _fuse_simple_mean_baseline(
    dim: Dim,
    entries: List[Tuple[Evidence, ExtractedSignal, ConfidenceBreakdown]],
    cfg: FusionConfig,
) -> Tuple[DimState, bool, Dict]:
    """#9 消融实验基线：等权简单均值（无来源权重、无时间衰减、无冲突拦截、无缺置信度保护）。"""
    if not entries:
        return empty_dim(), False, {"status": "missing"}
    ids = [ev.evidence_id for ev, _, _ in entries]
    if dim == Dim.d5:
        labels = [sig.label for _, sig, _ in entries if sig.label]
        if not labels:
            return empty_dim(), False, {"status": "missing"}
        best = max(set(labels), key=labels.count)
        return DimState(value=None, confidence=0.5, label=best, evidence_ids=ids), True, {"status": "baseline"}

    vals = [sig.scalar for _, sig, _ in entries if sig.scalar is not None]
    if not vals:
        return empty_dim(), False, {"status": "missing"}
    mean_v = round(sum(vals) / len(vals), 4)
    if dim == Dim.d1:
        arousals = [sig.secondary for _, sig, _ in entries if sig.secondary is not None]
        mean_a = sum(arousals) / len(arousals) if arousals else 0.5
        lbl = _label_d1(mean_v, mean_a, None, cfg)
    elif dim == Dim.d2:
        lbl = _label_d2(mean_v, cfg)
    elif dim == Dim.d3:
        lbl = _label_d3(mean_v, cfg)
    elif dim == Dim.d4:
        lbl = _label_d4(mean_v, cfg)
    else:
        lbl = _label_d6(mean_v, cfg)
    return DimState(value=mean_v, confidence=0.5, label=lbl, evidence_ids=ids), True, {"status": "baseline"}


def fuse_to_snapshot(
    user_id: str,
    ev_list: List[Evidence],
    window: str = "instant",
    *,
    now_ts: Optional[str] = None,
    config: Optional[FusionConfig] = None,
) -> StateSnapshot:
    """#1 + #8 六维融合：Evidence 列表 → 状态快照（含各维阈值/权重与五条兜底规则）。"""
    return fuse_with_report(
        user_id=user_id,
        ev_list=ev_list,
        window=window,
        now_ts=now_ts,
        config=config,
    ).snapshot
