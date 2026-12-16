# -*- coding: utf-8 -*-
"""
#2 证据可信度打分公式（A 侧：理解与证据内核）。

冻结契约签名：
    def score_confidence(ev: Evidence) -> float

四因子公式（设计文档 §6.3-B #2 & 接口契约 §4）：
    score = clip(来源权重 × 新鲜度 × 一致性 × 可引用性, 0.0, 1.0)

兜底规则（接口契约 §5.1）：
- 当 ev.confidence 为 None（缺失）时，按最低权重 missing_confidence_floor 处理，
  并在融合层标记为不参与常规加权平均（仅保留追溯证据 ID）。
"""
from __future__ import annotations

import math
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import Dim, Evidence  # noqa: E402

from .config import FusionConfig  # noqa: E402
from .signals import clip, extract_signal, parse_iso_ts  # noqa: E402


@dataclass(frozen=True)
class ConfidenceBreakdown:
    """可信度打分四因子透明明细（供可解释性报告与评测使用）。"""
    evidence_id: str
    score: float
    raw_confidence: Optional[float]
    source_weight: float
    freshness: float
    consistency: float
    traceability: float
    status_weight: float
    age_minutes: float
    is_missing_confidence: bool


def _compute_freshness(
    ev: Evidence,
    now_ts: Optional[str],
    window: str,
    cfg: FusionConfig,
) -> tuple[float, float]:
    """按维度物理/心理半衰期计算指数时间衰减。"""
    ev_dt = parse_iso_ts(ev.ts)
    ref_dt = parse_iso_ts(now_ts) if now_ts else (parse_iso_ts(ev.created_at) or ev_dt)
    if ev_dt is None or ref_dt is None:
        return 1.0, 0.0
    age_min = max(0.0, (ref_dt - ev_dt).total_seconds() / 60.0)
    half_life = max(1.0, cfg.get_half_life(window, ev.dimension.value))
    decay = math.exp(-math.log(2.0) * age_min / half_life)
    return max(cfg.min_freshness, decay), age_min


def _compute_traceability(ev: Evidence, cfg: FusionConfig) -> float:
    """可引用性因子：评估原始引用 ref、结构化 value 与 claim 完整性。"""
    has_ref = bool(ev.ref and ev.ref.strip())
    has_value = bool(ev.value)
    has_claim = bool(ev.claim and ev.claim.strip())
    tw = cfg.traceability_weights
    if has_ref and has_value and has_claim:
        return tw.get("full", 1.0)
    if has_value and has_claim:
        return tw.get("no_ref", 0.92)
    if has_ref and has_claim:
        return tw.get("no_value", 0.82)
    return tw.get("bare", 0.70)


def _compute_consistency(
    ev: Evidence,
    peer_ev_list: Optional[List[Evidence]],
    cfg: FusionConfig,
) -> float:
    """
    跨证据一致性因子：
    - 无同维同伴证据时为中性值 1.0；
    - 存在同维同伴证据时，按归一化标量或离散标签一致度给轻度加权或冲突折减。
    """
    if not peer_ev_list:
        return 1.0

    ev_dt = parse_iso_ts(ev.ts)
    peers = []
    for p in peer_ev_list:
        if (
            p.evidence_id == ev.evidence_id
            or p.dimension != ev.dimension
            or p.status.value == "archived"
        ):
            continue
        # 仅与时间邻近（30 分钟内）的同伴比较即时一致性，避免把不同时段的正常演变误当冲突降权
        p_dt = parse_iso_ts(p.ts)
        if ev_dt is not None and p_dt is not None and abs((ev_dt - p_dt).total_seconds()) > 1800:
            continue
        peers.append(p)
    if not peers:
        return 1.0

    cur_sig = extract_signal(ev, cfg)
    peer_sigs = [extract_signal(p, cfg) for p in peers]

    # d5 为离散意图维度：比较主意图是否一致
    if ev.dimension == Dim.d5:
        if not cur_sig.label:
            return 1.0
        peer_labels = [s.label for s in peer_sigs if s.label]
        if not peer_labels:
            return 1.0
        agree_ratio = sum(1 for lbl in peer_labels if lbl == cur_sig.label) / len(peer_labels)
        if agree_ratio >= 0.5:
            return 1.0 + cfg.consistency_agree_bonus * agree_ratio
        return cfg.consistency_conflict_penalty

    # 连续标量维度（d1~d4, d6）
    if cur_sig.scalar is None:
        return 1.0
    peer_scalars = [s.scalar for s in peer_sigs if s.scalar is not None]
    if not peer_scalars:
        return 1.0

    # d1 值域宽为 2（[-1, 1]），其余维度宽为 1（[0, 1]）
    span = 2.0 if ev.dimension == Dim.d1 else 1.0
    median_val = statistics.median(peer_scalars)
    diff = abs(cur_sig.scalar - median_val)
    conflict_thr = cfg.conflict.intra_thresholds.get(ev.dimension.value, 0.35)
    agree_thr = conflict_thr * 0.45

    if diff <= agree_thr:
        return 1.0 + cfg.consistency_agree_bonus * (1.0 - diff / max(1e-6, agree_thr))
    if diff >= conflict_thr:
        return cfg.consistency_conflict_penalty
    # 平滑线性过渡
    ratio = (diff - agree_thr) / max(1e-6, conflict_thr - agree_thr)
    return 1.0 - ratio * (1.0 - cfg.consistency_conflict_penalty)


def explain_confidence(
    ev: Evidence,
    *,
    now_ts: Optional[str] = None,
    peer_ev_list: Optional[List[Evidence]] = None,
    window: str = "instant",
    config: Optional[FusionConfig] = None,
) -> ConfidenceBreakdown:
    """计算并返回单条证据的四因子可信度分解明细。"""
    cfg = config or FusionConfig.load_calibrated()
    source_weight = cfg.get_source_weight(ev.source.value, ev.modality.value, ev.type)
    status_weight = cfg.status_weights.get(ev.status.value, 1.0)
    freshness, age_min = _compute_freshness(ev, now_ts, window, cfg)
    consistency = _compute_consistency(ev, peer_ev_list, cfg)
    traceability = _compute_traceability(ev, cfg)

    # 契约五第 1 条：confidence 缺失 → 按最低权重处理
    if ev.confidence is None:
        floor_score = clip(cfg.missing_confidence_floor * freshness * status_weight, 0.0, 1.0)
        return ConfidenceBreakdown(
            evidence_id=ev.evidence_id,
            score=round(floor_score, 4),
            raw_confidence=None,
            source_weight=round(source_weight, 4),
            freshness=round(freshness, 4),
            consistency=round(consistency, 4),
            traceability=round(traceability, 4),
            status_weight=round(status_weight, 4),
            age_minutes=round(age_min, 2),
            is_missing_confidence=True,
        )

    raw_score = ev.confidence * source_weight * status_weight * freshness * consistency * traceability
    final_score = round(clip(raw_score, 0.0, 1.0), 4)
    return ConfidenceBreakdown(
        evidence_id=ev.evidence_id,
        score=final_score,
        raw_confidence=ev.confidence,
        source_weight=round(source_weight, 4),
        freshness=round(freshness, 4),
        consistency=round(consistency, 4),
        traceability=round(traceability, 4),
        status_weight=round(status_weight, 4),
        age_minutes=round(age_min, 2),
        is_missing_confidence=False,
    )


def score_confidence(
    ev: Evidence,
    *,
    now_ts: Optional[str] = None,
    peer_ev_list: Optional[List[Evidence]] = None,
    window: str = "instant",
    config: Optional[FusionConfig] = None,
) -> float:
    """#2 证据可信度打分：来源权重×新鲜度×一致性×可引用性。返回 0~1。"""
    return explain_confidence(
        ev,
        now_ts=now_ts,
        peer_ev_list=peer_ev_list,
        window=window,
        config=config,
    ).score
