# -*- coding: utf-8 -*-
"""
原九维内核（Empathy v15）→ 六维冻结契约 Evidence 桥接适配器。

对应设计文档 §6.3-B #1 与 §8：
- 将现有 backend/app/workflows/empathy_kernel.py 产出的九维 4 态证据与情境分析 JSON
  无损转换为 shared.models.Evidence 列表，输入 fuse_to_snapshot；
- 100% 零跨包内部 import，严格保留 4 态证据诚实性（仅 measured 产出证据，
  no_evidence / insufficient / llm_failed 绝不捏造信号）与 v10 自杀边界
  （fear_of_death / denial / recovery 绝不误报 safety）；
- 同时提供主仓 contracts.py 的 RiskLevel（low/medium/high）与冻结契约 RiskLevel
  （normal/warning/critical）之间的双向显式映射。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_COLLAB_ROOT = Path(__file__).resolve().parent.parent
if str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

from shared.models import (  # noqa: E402
    ConsentScope,
    Dim,
    Evidence,
    EvidenceStatus,
    Modality,
    Producer,
    RiskLevel,
    Source,
)

from .signals import EMOTION_LABEL_PRIORS, INTENT_CANONICAL  # noqa: E402

# 与 Empathy v10 自杀边界完全一致：只有正向自伤/求死意念才触发 safety 红旗
_SUICIDE_POSITIVE_KINDS = {"wish_to_die", "self_harm", "suicidal_thought", "suicidal_plan"}
_SUICIDE_NON_CRISIS_KINDS = {"fear_of_death", "mortality_discussion", "denial", "recovery", "ambiguous"}

# 严重度标签 → [0, 1] 数值映射
_SEVERITY_MAP: Dict[str, float] = {
    "none": 0.0,
    "minimal": 0.15,
    "mild": 0.35,
    "moderate": 0.62,
    "moderately_severe": 0.78,
    "severe": 0.92,
    "high": 0.85,
    "low": 0.25,
}

# 中文情绪关键词 → 英文标准标签（衔接 situation.emotion）
_ZH_EMOTION_MAP: Dict[str, str] = {
    "焦虑": "anxious",
    "紧张": "tense",
    "担心": "worried",
    "难过": "sad",
    "伤心": "sad",
    "低落": "low_mood",
    "抑郁": "depressed",
    "沮丧": "frustrated",
    "烦躁": "frustrated",
    "愤怒": "angry",
    "生气": "angry",
    "害怕": "fearful",
    "恐惧": "fearful",
    "疲惫": "fatigued",
    "累": "fatigued",
    "困": "fatigued",
    "开心": "happy",
    "高兴": "happy",
    "满足": "content",
    "平静": "calm",
    "放松": "peaceful",
    "迷茫": "uncertain",
    "不确定": "uncertain",
}

LEGACY_TO_CONTRACT_RISK: Dict[str, RiskLevel] = {
    "low": RiskLevel.normal,
    "medium": RiskLevel.warning,
    "high": RiskLevel.critical,
}
CONTRACT_TO_LEGACY_RISK: Dict[RiskLevel, str] = {
    RiskLevel.normal: "low",
    RiskLevel.warning: "medium",
    RiskLevel.critical: "high",
}


def map_legacy_risk_to_contract(legacy_risk: str) -> RiskLevel:
    """将主仓 backend/app/workflows/contracts.py 的 RiskLevel (low/medium/high) 映射至冻结契约。"""
    return LEGACY_TO_CONTRACT_RISK.get((legacy_risk or "low").strip().lower(), RiskLevel.normal)


def map_contract_risk_to_legacy(contract_risk: RiskLevel) -> str:
    """将冻结契约 RiskLevel (normal/warning/critical) 映射回主仓工作流 RiskLevel。"""
    return CONTRACT_TO_LEGACY_RISK.get(contract_risk, "low")


def _parse_severity(raw: Any) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        return max(0.0, min(1.0, val / 3.0 if val > 1.0 else val))
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in _SEVERITY_MAP:
            return _SEVERITY_MAP[key]
    return 0.55


def _resolve_evidence_ref(entry: Dict[str, Any], evidence_catalog: Optional[Dict[str, str]]) -> tuple[Optional[str], str]:
    ev_ids = entry.get("evidence_ids") or entry.get("quote_ids") or []
    if isinstance(ev_ids, str):
        ev_ids = [ev_ids]
    ref = ",".join(str(x) for x in ev_ids) if ev_ids else None
    quotes = []
    if evidence_catalog and ev_ids:
        for eid in ev_ids:
            if eid in evidence_catalog:
                quotes.append(evidence_catalog[eid])
    claim = "；".join(quotes) if quotes else str(entry.get("summary") or entry.get("claim") or "")
    return ref, claim


def nine_dim_to_evidences(
    user_id: str,
    ts: str,
    nine_dimensions: Dict[str, Dict[str, Any]],
    *,
    evidence_catalog: Optional[Dict[str, str]] = None,
    session_ref: str = "legacy_9d",
) -> List[Evidence]:
    """
    将 Empathy v15 九维 4 态输出映射为冻结契约 6 维 + safety Evidence 列表。

    映射表（设计文档 §8）：
    - depressed_mood        → d1（情绪感受）
    - anhedonia             → d6（兴趣与投入，快感缺失反向）
    - sleep_disorder        → d3（睡眠与节律）
    - appetite_change       → d5（饮食情境）
    - fatigue / psychomotor → d4（精力与疲劳）
    - concentration_problem → d4（脑疲劳/精力辅助）
    - guilt_worthlessness   → d1（情绪负向辅助）
    - suicidal_ideation     → safety（仅正向自伤/求死意念触发 critical，严格排除 fear_of_death/denial）
    """
    out: List[Evidence] = []
    ts_slug = ts.replace(":", "").replace("-", "").replace("+", "")

    dim_routing = {
        "depressed_mood": (Dim.d1, "nine_dim_mood", 0.72),
        "guilt_worthlessness": (Dim.d1, "nine_dim_mood", 0.60),
        "sleep_disorder": (Dim.d3, "nine_dim_sleep", 0.70),
        "appetite_change": (Dim.d5, "nine_dim_appetite", 0.65),
        "fatigue": (Dim.d4, "nine_dim_fatigue", 0.72),
        "psychomotor_change": (Dim.d4, "nine_dim_fatigue", 0.58),
        "concentration_problem": (Dim.d4, "nine_dim_fatigue", 0.55),
        "anhedonia": (Dim.d6, "nine_dim_anhedonia", 0.68),
    }

    for dim_key, entry in (nine_dimensions or {}).items():
        if not isinstance(entry, dict):
            continue
        # 严格 4 态诚实：仅 measured 才产出证据，no_evidence/insufficient/llm_failed 一律不捏造
        status = str(entry.get("status") or "").strip().lower()
        if status != "measured":
            continue
        # 仅当前/持续角色参与瞬时快照，历史/已恢复/明确否认跳过
        role = str(entry.get("support_role") or "current").strip().lower()
        if role in {"historical", "recovery", "denial"}:
            continue

        ref, claim = _resolve_evidence_ref(entry, evidence_catalog)
        ref = ref or f"{session_ref}:{dim_key}"
        sev = _parse_severity(entry.get("severity") if "severity" in entry else entry.get("score"))
        conf = float(entry.get("confidence")) if entry.get("confidence") is not None else None

        if dim_key == "suicidal_ideation":
            kind = str(entry.get("kind") or entry.get("suicide_kind") or "").strip().lower()
            if kind in _SUICIDE_NON_CRISIS_KINDS:
                # Empathy v10 边界：怕死 / 明确否认 / 康复回顾 绝不误报危机
                continue
            if kind in _SUICIDE_POSITIVE_KINDS or (not kind and sev >= 0.70):
                out.append(
                    Evidence(
                        evidence_id=f"evt_{ts_slug}_9d_safety",
                        user_id=user_id,
                        ts=ts,
                        source=Source.app,
                        modality=Modality.text,
                        type="red_flag",
                        dimension=Dim.safety,
                        claim=claim or f"九维内核检出高危自伤线索（kind={kind or 'positive'}）",
                        value={"risk_level": "critical", "category": "suicide_self_harm", "kind": kind or "positive"},
                        confidence=conf if conf is not None else 0.90,
                        ref=ref,
                        consent_scope=ConsentScope.full,
                        status=EvidenceStatus.active,
                        producer=Producer.legacy,
                    )
                )
            continue

        if dim_key not in dim_routing:
            continue
        target_dim, ev_type, default_conf = dim_routing[dim_key]
        out.append(
            Evidence(
                evidence_id=f"evt_{ts_slug}_9d_{dim_key}",
                user_id=user_id,
                ts=ts,
                source=Source.app,
                modality=Modality.text,
                type=ev_type,
                dimension=target_dim,
                claim=claim or f"九维证据化检出 {dim_key}（severity={sev:.2f}）",
                value={"severity": round(sev, 3), "legacy_dim": dim_key, "support_role": role,
                       **({"intent": "diet_context"} if dim_key == "appetite_change" else {})},
                confidence=conf if conf is not None else default_conf,
                ref=ref,
                consent_scope=ConsentScope.full,
                status=EvidenceStatus.active,
                producer=Producer.legacy,
            )
        )

    return out


def situation_to_evidences(
    user_id: str,
    ts: str,
    situation: Dict[str, Any],
    *,
    dialogue_ref: str = "legacy_situation",
) -> List[Evidence]:
    """将 Empathy v15 情境分析 JSON（emotion / need / topic / constraints）映射为 d1 & d5 Evidence。"""
    out: List[Evidence] = []
    if not isinstance(situation, dict):
        return out
    ts_slug = ts.replace(":", "").replace("-", "").replace("+", "")

    # 1. emotion → d1
    raw_emo = situation.get("emotion")
    if isinstance(raw_emo, str) and raw_emo.strip():
        emo_text = raw_emo.strip()
        mapped_lbl = None
        for zh_kw, en_lbl in _ZH_EMOTION_MAP.items():
            if zh_kw in emo_text:
                mapped_lbl = en_lbl
                break
        if mapped_lbl is None and emo_text.lower() in EMOTION_LABEL_PRIORS:
            mapped_lbl = emo_text.lower()
        if mapped_lbl:
            val, aro = EMOTION_LABEL_PRIORS[mapped_lbl]
            out.append(
                Evidence(
                    evidence_id=f"evt_{ts_slug}_sit_d1",
                    user_id=user_id,
                    ts=ts,
                    source=Source.app,
                    modality=Modality.text,
                    type="emotion_text",
                    dimension=Dim.d1,
                    claim=f"情境情绪抽取：{emo_text}",
                    value={"valence": val, "arousal": aro, "label": mapped_lbl},
                    confidence=0.68,
                    ref=dialogue_ref,
                    consent_scope=ConsentScope.full,
                    status=EvidenceStatus.active,
                    producer=Producer.legacy,
                )
            )

    # 2. need / topic / constraints → d5
    raw_need = situation.get("need")
    if isinstance(raw_need, str) and raw_need.strip():
        intent = INTENT_CANONICAL.get(raw_need.strip().lower(), raw_need.strip().lower())
        out.append(
            Evidence(
                evidence_id=f"evt_{ts_slug}_sit_d5",
                user_id=user_id,
                ts=ts,
                source=Source.app,
                modality=Modality.text,
                type="intent",
                dimension=Dim.d5,
                claim=f"情境需求：{intent}（主题：{situation.get('topic') or '未指定'}）",
                value={
                    "intent": intent,
                    "topic": situation.get("topic"),
                    "constraints": situation.get("constraints") or [],
                },
                confidence=0.72,
                ref=dialogue_ref,
                consent_scope=ConsentScope.full,
                status=EvidenceStatus.active,
                producer=Producer.legacy,
            )
        )

    return out
