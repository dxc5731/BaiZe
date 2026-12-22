# -*- coding: utf-8 -*-
"""
#3 多源冲突判定 + 只发问不裁决规则（A 侧：理解与证据内核）。

冻结契约签名：
    def resolve_conflicts(ev_list: List[Evidence]) -> Dict
    返回：{status: 'agree' | 'conflict' | 'missing', note: str, ...}

核心机制（接口契约 §5.3 + 数据链路与算法梳理 §6.3-B #3）：
1. 缺失判定（missing）：输入为空或无有效可评估证据时，诚实标记 missing；
2. 同维跨源/跨模态冲突（intra_dimension）：
   - d1：文本 vs 语音情绪效价或唤醒度出现显著背离（排除低权重间接线索误报）；
   - d2/d3/d4/d6：主观自述 vs 生理/穿戴实测出现显著背离；
   - d5：同窗口内高置信度互斥意图冲突；
3. 跨维身心冲突（mind_body_cross_dimension）：
   - 契约经典案例：用户文本平静/否认（如“我没事/还好”）但生理监测显示高压力负荷（d2 >= 0.70）；
   - 区分正常“累但开心”的双态共存，避免错误触发冲突；
4. 只发问不裁决（ask_only_no_verdict）：
   - 冲突维度不下裁决，产出温和、非评判、可直接用于对话澄清的追问模板。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import Dim, Evidence  # noqa: E402

from .confidence import score_confidence  # noqa: E402
from .config import FusionConfig  # noqa: E402
from .signals import ExtractedSignal, check_schema_compatibility, extract_signal, parse_iso_ts  # noqa: E402

_ACTIVE_DIMS = (Dim.d1, Dim.d2, Dim.d3, Dim.d4, Dim.d5, Dim.d6)
# 间接弱代理线索不单独与强主观/语音信号构成“硬冲突”
_WEAK_PROXY_TYPES = {"gaze_posture", "expression_frame", "imagery_match"}


def _reference_ts(ev_list: List[Evidence]) -> Optional[str]:
    valid_dts = [(parse_iso_ts(e.ts), e.ts) for e in ev_list]
    valid_dts = [(dt, raw) for dt, raw in valid_dts if dt is not None]
    if not valid_dts:
        return None
    return max(valid_dts, key=lambda x: x[0])[1]


def _make_question_for_conflict(kind: str, dim: str, detail: str) -> str:
    if kind == "mind_body_cross_dimension":
        return (
            "你文字里提到自己还好，但刚刚测到心率或压力指标偏高。"
            "是刚忙完一件紧凑的事还没缓过来，还是心里其实有点绷着呀？"
        )
    if dim == "d1":
        return (
            "我注意到你表达的字面感受和语气状态有点不太一样，"
            "如果方便的话，你现在内心更接近哪一种感觉呢？"
        )
    if dim == "d2":
        return (
            "你的自述压力和穿戴设备测到的生理负荷有些出入，"
            "刚刚是有运动、喝咖啡，还是身体已经有点紧张但自己没太察觉？"
        )
    if dim == "d3":
        return "你对睡眠的感受和记录数据不太一致，昨晚是不是中间醒过几次，或者睡得比较浅？"
    if dim == "d4":
        return "从活动记录和你的自述看精力状态有点反差，你此刻更觉得是身体累，还是脑子有点累？"
    if dim == "d5":
        return "你既想先歇一歇又在考虑下一步怎么处理，眼下你更想我先听你说说，还是直接给你一个轻一点的建议？"
    return f"不同来源的信号出现了一些差异（{detail}），你现在自己最真实的感受是怎样的？"


def _check_intra_dimension_conflicts(
    dim: Dim,
    items: List[tuple[ExtractedSignal, float]],
    cfg: FusionConfig,
) -> Optional[Dict]:
    """检测单个维度内不同来源/模态证据之间的冲突。"""
    if len(items) < 2:
        return None

    min_conf = cfg.conflict.min_confidence_for_conflict
    # 过滤掉缺失 confidence、极低可信度及弱间接线索
    qualified = [
        (sig, sc)
        for sig, sc in items
        if sig.evidence.confidence is not None
        and sc >= min_conf
        and sig.evidence.type not in _WEAK_PROXY_TYPES
    ]
    if len(qualified) < 2:
        return None

    # d5 离散意图冲突判定：仅在互斥意图对上触发
    if dim == Dim.d5:
        mutually_exclusive = {frozenset({"rest", "advice"}), frozenset({"listen", "advice"})}
        labeled = [(sig, sc) for sig, sc in qualified if sig.label]
        for i in range(len(labeled)):
            for j in range(i + 1, len(labeled)):
                s1, c1 = labeled[i]
                s2, c2 = labeled[j]
                if s1.label == s2.label:
                    continue
                if frozenset({s1.label, s2.label}) in mutually_exclusive and min(c1, c2) >= 0.45:
                    # 若二者时间间隔超过 10 分钟，视为自然意图演化而非同时冲突
                    dt1, dt2 = parse_iso_ts(s1.evidence.ts), parse_iso_ts(s2.evidence.ts)
                    if dt1 and dt2 and abs((dt1 - dt2).total_seconds()) > 600:
                        continue
                    summary = f"d5 同时出现互斥意图（{s1.label} vs {s2.label}）"
                    return {
                        "kind": "intra_dimension",
                        "dimensions": ["d5"],
                        "evidence_ids": [s1.evidence.evidence_id, s2.evidence.evidence_id],
                        "delta": 1.0,
                        "summary": summary,
                        "question": _make_question_for_conflict("intra_dimension", "d5", summary),
                    }
        return None

    # 连续维度：寻找最大背离对（优先检查跨模态/跨来源）
    scalar_items = [(sig, sc) for sig, sc in qualified if sig.scalar is not None]
    if len(scalar_items) < 2:
        return None

    thr = cfg.conflict.intra_thresholds.get(dim.value, 0.35)
    best_pair = None
    best_delta = 0.0
    best_reason = ""

    for i in range(len(scalar_items)):
        for j in range(i + 1, len(scalar_items)):
            s1, _ = scalar_items[i]
            s2, _ = scalar_items[j]
            # 同采集端 + 同模态的物理传感器/生理通道（如 watch:physio 的连续心率或 HR/HRV 互补子指标）
            # 属于同一设备的时间演化或互补生理信号，不构成“多源冲突”
            same_device_sensor = (
                s1.evidence.source == s2.evidence.source
                and s1.evidence.modality == s2.evidence.modality
                and s1.evidence.modality.value in {"physio", "sensor"}
            )
            if same_device_sensor:
                continue

            # 同来源同模态同 type 的非生理信号（如连续对话文本）：间隔超过 2 分钟视为自然情绪演化
            same_channel = (
                s1.evidence.source == s2.evidence.source
                and s1.evidence.modality == s2.evidence.modality
                and s1.evidence.type == s2.evidence.type
            )
            dt1, dt2 = parse_iso_ts(s1.evidence.ts), parse_iso_ts(s2.evidence.ts)
            if same_channel and dt1 and dt2 and abs((dt1 - dt2).total_seconds()) > 120:
                continue

            v_diff = abs((s1.scalar or 0.0) - (s2.scalar or 0.0))
            a_diff = 0.0
            if dim == Dim.d1 and s1.secondary is not None and s2.secondary is not None:
                a_diff = abs(s1.secondary - s2.secondary)

            # d1 若一方为“我没事/还好”平静宣称，另一方明显负向或高唤醒，稍微放宽触发灵敏度
            eff_thr = thr * 0.80 if (dim == Dim.d1 and (s1.is_calm_or_denial or s2.is_calm_or_denial)) else thr
            is_v_conflict = v_diff >= eff_thr
            is_a_conflict = (
                dim == Dim.d1
                and a_diff >= cfg.conflict.d1_arousal_conflict_diff
                and (s1.is_calm_or_denial or s2.is_calm_or_denial or v_diff >= 0.30)
            )
            if is_v_conflict or is_a_conflict:
                score_delta = max(v_diff, a_diff)
                if score_delta > best_delta:
                    best_delta = score_delta
                    best_pair = (s1, s2)
                    best_reason = (
                        f"{dim.value} 跨源背离（{s1.evidence.modality.value}:{s1.scalar:.2f} "
                        f"vs {s2.evidence.modality.value}:{s2.scalar:.2f}，差值 {v_diff:.2f}"
                        + (f"，唤醒度差 {a_diff:.2f}" if is_a_conflict else "")
                        + "）"
                    )

    if best_pair is not None:
        s1, s2 = best_pair
        return {
            "kind": "intra_dimension",
            "dimensions": [dim.value],
            "evidence_ids": [s1.evidence.evidence_id, s2.evidence.evidence_id],
            "delta": round(best_delta, 4),
            "summary": best_reason,
            "question": _make_question_for_conflict("intra_dimension", dim.value, best_reason),
        }
    return None


def _check_mind_body_conflict(
    by_dim: Dict[Dim, List[tuple[ExtractedSignal, float]]],
    cfg: FusionConfig,
) -> Optional[Dict]:
    """
    跨维身心冲突判定（接口契约 §5.3 经典场景）：
    文本自述“我没事/平静”（d1 效价 >= 阈值且唤醒度低，或含明确平静/否认表达）
    vs 手表/生理测得高压力负荷（d2 >= mind_body_stress_min）。

    注：明确区分“画了一下午图，累但开心”（高 valence + 低/中压力）与“强撑说没事 + 高生理应激”。
    """
    d1_items = by_dim.get(Dim.d1, [])
    d2_items = by_dim.get(Dim.d2, [])
    if not d1_items or not d2_items:
        return None

    min_conf = cfg.conflict.min_confidence_for_conflict
    text_calm_candidates = [
        (sig, sc)
        for sig, sc in d1_items
        if sig.evidence.modality.value == "text"
        and sig.evidence.confidence is not None
        and sc >= min_conf
        and sig.scalar is not None
        and (
            sig.is_calm_or_denial
            or (
                sig.scalar >= cfg.conflict.mind_body_calm_valence_min
                and (sig.secondary is None or sig.secondary <= cfg.conflict.mind_body_calm_arousal_max)
            )
        )
    ]
    physio_high_stress = [
        (sig, sc)
        for sig, sc in d2_items
        if sig.evidence.modality.value == "physio"
        and sig.evidence.confidence is not None
        and sc >= min_conf
        and sig.scalar is not None
        and sig.scalar >= cfg.conflict.mind_body_stress_min
    ]

    if not text_calm_candidates or not physio_high_stress:
        return None

    # 选择时间最接近的一对（不超过 30 分钟）
    best_pair = None
    best_gap = float("inf")
    for s1, _ in text_calm_candidates:
        dt1 = parse_iso_ts(s1.evidence.ts)
        for s2, _ in physio_high_stress:
            dt2 = parse_iso_ts(s2.evidence.ts)
            gap = abs((dt1 - dt2).total_seconds()) / 60.0 if (dt1 and dt2) else 0.0
            if gap <= 30.0 and gap < best_gap:
                best_gap = gap
                best_pair = (s1, s2)

    if best_pair is None:
        return None

    s1, s2 = best_pair
    summary = (
        f"身心跨维冲突：文本自述偏平静/没事（d1 valence={s1.scalar:.2f}），"
        f"但生理监测显示高压力负荷（d2 load={s2.scalar:.2f}），按规则不下裁决转提问"
    )
    return {
        "kind": "mind_body_cross_dimension",
        "dimensions": ["d1", "d2"],
        "evidence_ids": [s1.evidence.evidence_id, s2.evidence.evidence_id],
        "delta": round(abs((s2.scalar or 0.0) - max(0.0, -(s1.scalar or 0.0))), 4),
        "summary": summary,
        "question": _make_question_for_conflict("mind_body_cross_dimension", "d1", summary),
    }


def resolve_conflicts(
    ev_list: List[Evidence],
    *,
    window: str = "instant",
    now_ts: Optional[str] = None,
    config: Optional[FusionConfig] = None,
) -> Dict:
    """#3 多源冲突判定：返回 {status: 'agree'|'conflict'|'missing', note: str}（含追问建议扩展字段）。"""
    cfg = config or FusionConfig.load_calibrated()

    # 过滤不兼容 schema 与归档证据
    active_evs: List[Evidence] = []
    for ev in ev_list or []:
        ok, _ = check_schema_compatibility(ev.schema_version, supported_major=cfg.supported_schema_major)
        if ok and ev.status.value != "archived":
            active_evs.append(ev)

    if not active_evs:
        return {
            "status": "missing",
            "note": "当前无可用有效证据，无法进行多源一致性判定，建议先温和询问了解现状。",
            "policy": "ask_for_more_info",
            "dimension_status": {d.value: "missing" for d in _ACTIVE_DIMS},
            "conflicts": [],
            "suggested_questions": ["今天感觉怎么样？方便的话可以和我说说你此刻的状态。"],
        }

    ref_ts = now_ts or _reference_ts(active_evs)
    by_dim: Dict[Dim, List[tuple[ExtractedSignal, float]]] = {d: [] for d in _ACTIVE_DIMS}
    usable_count = 0

    for ev in active_evs:
        if ev.dimension not in by_dim:
            continue
        sig = extract_signal(ev, cfg)
        if not sig.has_structured_signal:
            continue
        sc = score_confidence(ev, now_ts=ref_ts, window=window, config=cfg)
        by_dim[ev.dimension].append((sig, sc))
        usable_count += 1

    if usable_count == 0:
        return {
            "status": "missing",
            "note": "证据均缺少可解析的结构化信号，暂不下结论。",
            "policy": "ask_for_more_info",
            "dimension_status": {d.value: "missing" for d in _ACTIVE_DIMS},
            "conflicts": [],
            "suggested_questions": ["我还没有足够清晰的状态线索，你现在最想聊点什么？"],
        }

    dim_status: Dict[str, str] = {}
    conflicts: List[Dict] = []

    for dim in _ACTIVE_DIMS:
        items = by_dim[dim]
        if not items:
            dim_status[dim.value] = "missing"
            continue
        c_intra = _check_intra_dimension_conflicts(dim, items, cfg)
        if c_intra is not None:
            dim_status[dim.value] = "conflict"
            conflicts.append(c_intra)
        else:
            dim_status[dim.value] = "agree"

    # 跨维身心冲突检查
    c_mb = _check_mind_body_conflict(by_dim, cfg)
    if c_mb is not None:
        conflicts.append(c_mb)
        for d_name in c_mb["dimensions"]:
            dim_status[d_name] = "conflict"

    if conflicts:
        notes = "；".join(c["summary"] for c in conflicts)
        questions = list(dict.fromkeys(c["question"] for c in conflicts))
        return {
            "status": "conflict",
            "note": f"检测到多源信号冲突（{notes}）；遵循“只发问不裁决”原则，请先向用户澄清。",
            "policy": "ask_only_no_verdict",
            "dimension_status": dim_status,
            "conflicts": conflicts,
            "suggested_questions": questions,
        }

    present_dims = [d for d, st in dim_status.items() if st == "agree"]
    return {
        "status": "agree",
        "note": f"有效维度（{', '.join(present_dims)}）多源证据一致，未检测到显著冲突。",
        "policy": "normal",
        "dimension_status": dim_status,
        "conflicts": [],
        "suggested_questions": [],
    }
