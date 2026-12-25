"""主仓工作流（WF1）与算法协作 A 侧内核（kernel_a）的 0ms 无状态桥接层。

职责：
1. 将 WF1Input（文本、副语言/SenseVoice 情绪标签、桌搭/穿戴心率血氧）、Empathy v15
   九维 4 态输出与前置红旗安全评估统一转化为冻结契约 v1.0 的 ``shared.models.Evidence``；
2. 调用 ``kernel_a.fuse_with_report`` 实时生成六维 ``StateSnapshot`` 与冲突策略；
3. 将多源冲突的“只发问不裁决”建议与六维状态摘要注入对话上下文，并在体征出现
   ``critical`` 极值（如心率骤升/极低血氧）时提供安全阀熔断信号；
4. 若运行环境缺失 ``ai-workflows/algorithm-collab``，自动优雅降级返回 ``None``，永不阻塞主链路。
"""

from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.workflows.algorithm_path import algorithm_root
from app.workflows.contracts import RiskLevel as LegacyRiskLevel
from app.workflows.contracts import WF1Input
from app.workflows.empathy_kernel import EmpathyContextAnalysis
from app.workflows.safety import SafetyAssessment

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))

# 动态定位 ai-workflows/algorithm-collab（保持与主仓松耦合）
_COLLAB_ROOT = algorithm_root(__file__)
if _COLLAB_ROOT.is_dir() and str(_COLLAB_ROOT) not in sys.path:
    sys.path.insert(0, str(_COLLAB_ROOT))

try:
    from kernel_a import (  # type: ignore[import-not-found]
        fuse_with_report,
        map_contract_risk_to_legacy,
        nine_dim_to_evidences,
        situation_to_evidences,
    )
    from shared.models import (  # type: ignore[import-not-found]
        ConsentScope,
        Dim,
        Evidence,
        EvidenceStatus,
        Modality,
        Producer,
        Source,
    )

    KERNEL_A_AVAILABLE = True
except Exception as _exc:  # pragma: no cover - 缺少协作包时优雅降级
    logger.warning("kernel_a 未加载，跳过六维状态快照桥接：%s", _exc)
    KERNEL_A_AVAILABLE = False

# SenseVoice / 副语言情绪标签 → Russell (valence, arousal, label)
_PARALINGUISTIC_MAP: dict[str, tuple[float, float, str]] = {
    "happy": (0.72, 0.70, "happy"),
    "sad": (-0.60, 0.25, "sad"),
    "angry": (-0.68, 0.85, "angry"),
    "fearful": (-0.62, 0.80, "fearful"),
    "disgusted": (-0.55, 0.65, "frustrated"),
    "surprised": (0.15, 0.78, "alert"),
    "neutral": (0.05, 0.35, "calm"),
    "tense": (-0.25, 0.78, "tense"),
    "anxious": (-0.30, 0.70, "anxious"),
    "tired": (-0.22, 0.28, "fatigued"),
    "stressed": (-0.35, 0.76, "tense"),
}

_CALM_DENIAL_RE = re.compile(r"(?:我没事|没事的?|还好|挺好的?|不紧张|不累|没压力|不用担心|一切正常|我很好)")
_TEXT_EMOTION_RULES: tuple[tuple[tuple[str, ...], float, float, str], ...] = (
    (("难过", "伤心", "委屈", "想哭", "失落", "低落", "心碎"), -0.58, 0.28, "sad"),
    (("崩溃", "绝望", "受不了", "气死", "愤怒", "烦躁"), -0.65, 0.78, "distressed"),
    (("紧张", "焦虑", "压力大", "担心", "害怕搞砸", "心慌"), -0.25, 0.72, "tense"),
    (("累", "疲惫", "困", "失眠", "睡不好", "熬夜", "脑子转不动"), -0.22, 0.30, "fatigued"),
    (("获奖", "开心", "高兴", "太棒", "顺利", "好消息", "通过"), 0.68, 0.66, "happy"),
)


@dataclass
class TurnSnapshotBundle:
    """本轮对话的六维状态快照与上游消费摘要。"""

    snapshot_dict: dict[str, Any]
    risk_level_legacy: LegacyRiskLevel
    conflict_status: str
    conflict_policy: str
    suggested_questions: list[str] = field(default_factory=list)
    safety_reasons: list[str] = field(default_factory=list)
    is_physio_critical: bool = False
    prompt_summary: str | None = None


def _iso_now(client_time: datetime | None) -> str:
    dt = client_time or datetime.now(_CN_TZ)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_CN_TZ)
    return dt.astimezone(_CN_TZ).isoformat(timespec="seconds")


def _extract_text_emotion_evidence(
    req: WF1Input,
    ts_iso: str,
    ts_slug: str,
) -> Any | None:
    clean = (req.message or "").strip()
    if not clean:
        return None
    if _CALM_DENIAL_RE.search(clean):
        return Evidence(
            evidence_id=f"wf1_{ts_slug}_text_d1",
            user_id=req.user_id,
            ts=ts_iso,
            source=Source.app if req.channel == "app" else Source.desk,
            modality=Modality.text,
            type="emotion_text",
            dimension=Dim.d1,
            claim=clean[:120],
            value={"valence": 0.20, "arousal": 0.30, "label": "calm"},
            confidence=0.72,
            ref=f"wf1:{req.request_id}",
            consent_scope=ConsentScope.full,
            status=EvidenceStatus.active,
            producer=Producer.legacy,
        )
    for keywords, val, aro, lbl in _TEXT_EMOTION_RULES:
        if any(k in clean for k in keywords):
            return Evidence(
                evidence_id=f"wf1_{ts_slug}_text_d1",
                user_id=req.user_id,
                ts=ts_iso,
                source=Source.app if req.channel == "app" else Source.desk,
                modality=Modality.text,
                type="emotion_text",
                dimension=Dim.d1,
                claim=clean[:120],
                value={"valence": val, "arousal": aro, "label": lbl},
                confidence=0.68,
                ref=f"wf1:{req.request_id}",
                consent_scope=ConsentScope.full,
                status=EvidenceStatus.active,
                producer=Producer.legacy,
            )
    return None


def _convert_empathy_nine_dims(analysis: EmpathyContextAnalysis) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """将 EmpathyContextAnalysis.nine_dimensions 的真实结构归一化为 nine_dim_to_evidences 入参。"""
    catalog_map: dict[str, str] = {}
    for row in analysis.evidence_catalog or []:
        eid = row.get("evidence_id")
        quote = row.get("quote")
        if eid and quote:
            catalog_map[str(eid)] = str(quote)

    suicide_kinds = [
        str(item.get("kind") or "").strip().lower()
        for item in (analysis.suicide_evidence_types or [])
        if isinstance(item, dict)
    ]

    normalized: dict[str, dict[str, Any]] = {}
    for dim_key, item in (analysis.nine_dimensions or {}).items():
        if not isinstance(item, dict):
            continue
        ev_rows = item.get("evidence") or []
        ev_ids = [str(r.get("evidence_id")) for r in ev_rows if isinstance(r, dict) and r.get("evidence_id")]
        roles = [str(r.get("support_role") or "current").lower() for r in ev_rows if isinstance(r, dict)]
        support_role = "current" if ("current" in roles or not roles) else roles[0]

        entry: dict[str, Any] = {
            "status": item.get("status", "no_evidence"),
            "score": item.get("value"),
            "support_role": support_role,
            "evidence_ids": ev_ids,
        }
        if dim_key == "suicidal_ideation" and suicide_kinds:
            positive = {"wish_to_die", "self_harm", "suicidal_thought", "suicidal_plan"}
            pos_hit = next((k for k in suicide_kinds if k in positive), None)
            entry["kind"] = pos_hit or suicide_kinds[0]
        normalized[dim_key] = entry
    return normalized, catalog_map


def is_physio_critical_event(report: Any, evidences: list[Any]) -> bool:
    if report.snapshot.risk_level != "critical":
        return False
    ids = set(getattr(report, "critical_evidence_ids", ()))
    if ids:
        return any(
            ev.evidence_id in ids and (ev.modality == "physio" or "physio_d2" in ev.evidence_id)
            for ev in evidences
        )
    # Older reports only supplied formatted reasons.
    return any(
        ev.modality == "physio" and ev.dimension == "safety"
        and (ev.value or {}).get("risk_level") == "critical"
        for ev in evidences
    ) or any("physio_d2" in reason for reason in report.safety_reasons)


def build_turn_state_snapshot(
    req: WF1Input,
    analysis: EmpathyContextAnalysis | None,
    safety: SafetyAssessment | None = None,
) -> TurnSnapshotBundle | None:
    """将本轮 WF1 多模态输入与 Empathy 分析融合为冻结契约 v1.0 六维 StateSnapshot。"""
    if not KERNEL_A_AVAILABLE:
        return None

    ts_iso = _iso_now(req.client_time)
    ts_slug = req.request_id.replace("-", "")[:12] or ts_iso.replace(":", "").replace("-", "").replace("+", "")
    evs: list[Any] = []

    # 1. 文本情绪线索（若分析已有情境情绪则优先由情境提供，避免同句重复计权）
    has_situation_emotion = bool(analysis and analysis.situation and analysis.situation.get("emotion"))
    if not has_situation_emotion:
        text_ev = _extract_text_emotion_evidence(req, ts_iso, ts_slug)
        if text_ev is not None:
            evs.append(text_ev)

    # 2. 语音/副语言情绪线索（如 SenseVoice paralinguistic_tag）
    if req.multimodal and req.multimodal.paralinguistic_tag:
        raw_tag = req.multimodal.paralinguistic_tag.strip().lower()
        for key, (val, aro, lbl) in _PARALINGUISTIC_MAP.items():
            if key in raw_tag:
                evs.append(
                    Evidence(
                        evidence_id=f"wf1_{ts_slug}_voice_d1",
                        user_id=req.user_id,
                        ts=ts_iso,
                        source=Source.app if req.channel == "app" else Source.desk,
                        modality=Modality.voice,
                        type="emotion_voice",
                        dimension=Dim.d1,
                        claim=f"语音副语言线索：{req.multimodal.paralinguistic_tag}",
                        value={"valence": val, "arousal": aro, "label": lbl},
                        confidence=0.76,
                        ref=f"wf1_audio:{req.request_id}",
                        consent_scope=ConsentScope.full,
                        status=EvidenceStatus.active,
                        producer=Producer.B,
                    )
                )
                break

    # 3. 桌搭/手表生理体征（heart_rate_bpm / spo2_pct → d2 + 安全阀守门）
    if req.device_context is not None and not req.health_context.get("historical_vitals_only"):
        hr = req.device_context.heart_rate_bpm
        spo2 = req.device_context.spo2_pct
        if hr is not None or spo2 is not None:
            physio_val: dict[str, Any] = {}
            parts = []
            if hr is not None:
                physio_val["hr"] = float(hr)
                rest = req.health_context.get("personal_hr_rest")
                if rest and not req.is_guest:
                    physio_val.update(personal_hr_rest=rest, personal_hr_high=rest+55)
                parts.append(f"心率 {hr} bpm")
            if spo2 is not None:
                physio_val["spo2"] = float(spo2)
                parts.append(f"血氧 {spo2}%")
            evs.append(
                Evidence(
                    evidence_id=f"wf1_{ts_slug}_physio_d2",
                    user_id=req.user_id,
                    ts=ts_iso,
                    source=Source.watch if req.channel == "app" else Source.desk,
                    modality=Modality.physio,
                    type="heart_rate",
                    dimension=Dim.d2,
                    claim="实时体征监测：" + "，".join(parts),
                    value=physio_val,
                    confidence=0.86,
                    ref=f"device:{req.device_context.device_id}",
                    consent_scope=ConsentScope.local_only,
                    status=EvidenceStatus.active,
                    producer=Producer.device,
                )
            )

    # 4. Empathy v15 九维 4 态与情境 JSON 桥接（访客态或声纹待确认时跳过以严格保持隔离）
    speaker_role = req.speaker_context.role if req.speaker_context is not None else "unknown"
    is_privacy_isolated = req.is_guest or speaker_role in {"guest", "uncertain"}
    if analysis is not None and not is_privacy_isolated:
        norm_9d, catalog_map = _convert_empathy_nine_dims(analysis)
        evs.extend(
            nine_dim_to_evidences(
                req.user_id,
                ts_iso,
                norm_9d,
                evidence_catalog=catalog_map,
                session_ref=f"session:{req.session_id}",
            )
        )
        sit_payload = dict(analysis.situation or {})
        if not sit_payload.get("need") and sit_payload.get("need_code"):
            sit_payload["need"] = sit_payload["need_code"]
        evs.extend(
            situation_to_evidences(
                req.user_id,
                ts_iso,
                sit_payload,
                dialogue_ref=f"wf1:{req.request_id}",
            )
        )

    # 5. 前置文本红旗安全评估注入 safety 维度
    if safety is not None and (safety.intercepted or safety.risk_level in {"medium", "high"}):
        c_risk = "critical" if (safety.intercepted or safety.risk_level == "high") else "warning"
        evs.append(
            Evidence(
                evidence_id=f"wf1_{ts_slug}_safety",
                user_id=req.user_id,
                ts=ts_iso,
                source=Source.app if req.channel == "app" else Source.desk,
                modality=Modality.text,
                type="red_flag",
                dimension=Dim.safety,
                claim=safety.reason or "前置安全规则检出风险信号",
                value={"risk_level": c_risk, "category": safety.category},
                confidence=0.95 if c_risk == "critical" else 0.72,
                ref=f"wf1:{req.request_id}",
                consent_scope=ConsentScope.full,
                status=EvidenceStatus.active,
                producer=Producer.legacy,
            )
        )

    context = {} if is_privacy_isolated else req.health_context
    extra = [Evidence.model_validate(data) for data in context.get("evidences", [])]
    demo = bool(context.get("is_demo"))
    for ev in evs:
        ev.is_demo = demo
    extra = [ev for ev in extra if ev.user_id == req.user_id and ev.is_demo == demo]
    evs.extend(ev for ev in extra if ev.type != "heart_rate" or not req.device_context)
    report = fuse_with_report(
        user_id=req.user_id,
        ev_list=evs,
        window="instant",
        now_ts=ts_iso,
    )
    snap = report.snapshot
    legacy_risk: LegacyRiskLevel = map_contract_risk_to_legacy(snap.risk_level)  # type: ignore[assignment]
    is_physio_critical = bool(
        not (safety and safety.intercepted)
        and is_physio_critical_event(report, evs)
    )

    # 构造注入 LLM System Prompt 的简明六维状态提示
    ready_parts = []
    for dim_name in ("d1", "d2", "d3", "d4", "d5", "d6"):
        dim_obj = getattr(snap, dim_name)
        if dim_name == "d2" and context.get("personal_hr_rest") and not context.get("facts"):
            continue
        if snap.readiness and snap.readiness.get(dim_name) and dim_obj is not None:
            val_str = f"({dim_obj.value:.2f})" if dim_obj.value is not None else ""
            ready_parts.append(f"{dim_name}={dim_obj.label}{val_str}")

    prompt_lines = []
    if ready_parts:
        prompt_lines.append("【六维状态快照】" + "，".join(ready_parts) + f"，risk={snap.risk_level.value}")
    if report.conflict_report.get("policy") == "ask_only_no_verdict":
        q_hint = (report.conflict_report.get("suggested_questions") or [""])[0]
        prompt_lines.append(
            f"【多源冲突·只发问不裁决】{report.conflict_report.get('note', '')} "
            f"严禁武断下结论，请用温和提问向用户核实（参考：{q_hint}）。"
        )

    snapshot_dict = snap.model_dump(mode="json")
    if extra:
        history = [Evidence.model_validate(data) for data in context.get("weekly", [])]
        weekly_evs = evs + [ev for ev in history if ev.user_id == req.user_id and ev.is_demo == demo and ev.type == "sleep"]
        weekly = fuse_with_report(user_id=req.user_id, ev_list=weekly_evs, window="7d", now_ts=ts_iso)
        snapshot_dict["window_7d"] = weekly.snapshot.model_dump(mode="json")
    return TurnSnapshotBundle(
        snapshot_dict=snapshot_dict,
        risk_level_legacy=legacy_risk,
        conflict_status=str(report.conflict_report.get("status", "missing")),
        conflict_policy=str(report.conflict_report.get("policy", "normal")),
        suggested_questions=list(report.conflict_report.get("suggested_questions") or []),
        safety_reasons=list(report.safety_reasons),
        is_physio_critical=is_physio_critical,
        prompt_summary="\n".join(prompt_lines) if prompt_lines else None,
    )
