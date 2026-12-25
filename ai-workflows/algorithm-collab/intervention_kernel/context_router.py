from datetime import time
from uuid import NAMESPACE_URL, uuid5

from health_kernel.anomaly_gate import AnomalyGate, GateResult, ScoredMinute
from health_kernel.quality import MINUTE
from shared.intervention_models import (
    Esp32SmallScreenPopupPayload,
    InterventionDecision,
    PopupButtonSpec,
    TextBreathingGuideSpec,
)
from shared.intervention_models import InterventionRoute as Route
from shared.models import StateSnapshot

from .habit_matcher import HabitSlot, Preparation, retrieve_competence_evidences
from .timing_gate import suppression_reason


def _button(label: str, action: str, primary: bool = True) -> PopupButtonSpec:
    return PopupButtonSpec(
        button_id=action, label=label, role="primary" if primary else "secondary", action=action
    )


def _status(row: ScoredMinute) -> str:
    p = row.point
    parts = []
    if p.hr is not None:
        parts.append(f"HR {p.hr:.0f}")
    if p.spo2 is not None and p.spo2 < 90:
        parts.append(f"SpO2 {p.spo2:.0f}%")
    elif p.rmssd is not None:
        parts.append(f"HRV {p.rmssd:.0f}ms")
    return " | ".join(parts)[:24] or "请确认佩戴"


def decide(
    row: ScoredMinute,
    result: GateResult,
    snapshot: StateSnapshot,
    *,
    baseline_hr: float,
    gate: AnomalyGate,
    slots: list[HabitSlot],
    preparations: list[Preparation],
    conflict_policy: str | None = None,
    allow_awake_latenight_popup: bool = False,
    sleep_debt_min: float | None = None,
    dnd: tuple[time, time] | None = (time(23), time(6)),
) -> InterventionDecision:
    """Arbitrate a completed window with the corresponding Kernel A snapshot."""
    p = row.point
    now = p.ts + MINUTE
    if snapshot.user_id != p.user_id:
        raise ValueError("unrelated snapshot")
    decision_id = str(uuid5(NAMESPACE_URL, f"{snapshot.snapshot_id}/{p.is_demo}/{now.isoformat()}"))
    matches = [s for s in slots if s.matches(now)]
    common = {
        "decision_id": decision_id,
        "user_id": p.user_id,
        "evaluated_at": now,
        "is_demo": p.is_demo,
        "snapshot_id": snapshot.snapshot_id,
        "trigger_evidence_ids": snapshot.evidence_ids,
        "matched_memory_ids": [s.memory_id for s in matches],
    }
    tag = "[演示数据]" if p.is_demo else "[设备实测]"
    screen = {"popup_id": decision_id, "top_status_line": _status(row)}
    if result.reason in ("remeasure_now", "poor_contact"):
        poor = result.reason == "poor_contact"
        payload = Esp32SmallScreenPopupPayload(
            **screen,
            priority="normal" if poor else "high",
            vibrate_mode="gentle_double",
            star_color_hex="#A87735",
            title="请检查佩戴" if poor else "请现在复测",
            primary_text="信号质量不足，请调整佩戴后重新采集。"
            if poor
            else "本次读数需要复核，请安静坐好并重新测量。",
            scroll_detail_text=tag
            + (
                "接触不良可能影响读数。"
                if poor
                else "单次测量触发复测提示。若明显不适，请及时求助。"
            ),
            buttons=[_button("立即复测", "remeasure")],
        )
        return InterventionDecision(
            **common, route=Route.remeasure_now, should_popup=True, popup_payload=payload
        )
    if result.reason == "critical":
        payload = Esp32SmallScreenPopupPayload(
            **screen,
            priority="critical",
            vibrate_mode="alert_triple",
            star_color_hex="#C94A4A",
            title="请先确认安全",
            primary_text="请停止活动，确认佩戴并复测。若持续异常或明显不适，请及时就医或呼叫急救。",
            scroll_detail_text=tag + "同一指标两次独立测量达到安全提示阈值。",
            buttons=[_button("立即复测", "remeasure")],
        )
        return InterventionDecision(
            **common, route=Route.critical_safety_alert, should_popup=True, popup_payload=payload
        )
    if snapshot.risk_level == "critical":
        # WF1 owns non-wearable red flags; never suggest ordinary breathing in that case.
        return InterventionDecision(
            **common,
            route=Route.observe_quietly,
            should_popup=False,
            suppression_reason="safety_override",
        )
    reason = suppression_reason(
        now,
        p.activity,
        any(s.kind == "exercise" for s in matches),
        snapshot.d6.value if snapshot.d6 else None,
        dnd,
    )
    late = (
        reason == "sleep_dnd"
        and allow_awake_latenight_popup
        and (now.hour >= 23 or now.hour < 6)
        and result.triggered
        and sleep_debt_min is not None and sleep_debt_min >= 300
        and row.breach
        and not row.extreme
    )
    if (reason and not late) or result.reason == "cooldown":
        return InterventionDecision(
            **common,
            route=Route.suppress_habit_or_flow,
            should_popup=False,
            suppression_reason=reason or result.reason,
            cooldown_until=result.cooldown_until,
        )
    if baseline_hr is None or row.z_hr is None or not p.valid or result.reason == "signal_insufficient" or row.extreme:
        return InterventionDecision(
            **common,
            route=Route.observe_quietly,
            should_popup=False,
            suppression_reason="pending_recheck" if row.extreme else "signal_insufficient",
        )
    period = "晨间" if 6 <= p.ts.hour < 9 else "同时段"
    detail = f"{tag}{period}静息基线{baseline_hr:.0f}，当前心率{p.hr:.0f}。"
    screen.update(priority="normal", vibrate_mode="gentle_double", star_color_hex="#4A7C59")
    used = []
    action = None
    if late:
        route = Route.gentle_stress_popup
        screen.update(
            title="深夜早点休息",
            primary_text="已经很晚了，心率还偏高。要不要放下屏幕，给自己留点睡意？",
            vibrate_mode="none",
            buttons=[_button("知道了", "acknowledge"), _button("稍后", "snooze", False)],
        )
        detail += f"近期累计睡眠债约{sleep_debt_min:.0f}分钟。"
    elif conflict_policy == "ask_only_no_verdict":
        route = Route.ask_clarification_only
        screen.update(
            title="状态轻核实",
            primary_text="你刚才在活动，还是感觉有点紧绷？",
            buttons=[
                _button("刚在活动", "recent_activity"),
                _button("有点紧绷", "feeling_tense", False),
            ],
        )
    elif result.triggered:
        slot = next((s for s in matches if s.kind == "pressure"), None)
        route = Route.gentle_stress_popup
        title = "放松一分钟"
        body = "静息心率持续偏高。愿意停一停，跟我慢慢呼吸一分钟吗？"
        if slot:
            route = Route.empathy_empower_popup
            clock = slot.start.strftime("%H:%M") if slot.start.minute else f"{slot.start.hour}点"
            weekday = "一二三四五六日"[now.weekday()]
            detail = f"{tag}静息心率{p.hr:.0f}高于{period}基线{baseline_hr:.0f}，结合周{weekday}{clock}{slot.topic}记忆触发。"
            title = "会前先稳一下" if slot.topic == "组会" else f"{slot.topic}稳一下"
            spoken_time = "九点" if clock == "9点" else clock
            lead = (
                f"快到{spoken_time}{slot.topic}了吧？"
                if now.time() < slot.start
                else f"{slot.topic}开始了吧？"
            )
            body = lead + "看你静息心跳升得有点急，先跟我慢呼吸一分钟稳稳神。"
            recent = retrieve_competence_evidences(slot.topic, now, preparations)
            used = [eid for eid, _ in recent[:2]]
        action = "AC-BREATHE-60S"
        screen.update(
            title=title,
            primary_text=body,
            star_color_hex="#D9822B" if slot else "#4A7C59",
            buttons=[_button("呼吸1分钟", "start_breathing"), _button("稍后", "snooze", False)],
            breathing_guide=TextBreathingGuideSpec(),
        )
    else:
        return InterventionDecision(**common, route=Route.observe_quietly, should_popup=False)
    payload = Esp32SmallScreenPopupPayload(**screen, scroll_detail_text=detail)
    return InterventionDecision(
        **common,
        route=route,
        should_popup=True,
        popup_payload=payload,
        action_card_code=action,
        competence_evidence_ids=used,
        cooldown_until=gate.mark_popup(now),
    )
