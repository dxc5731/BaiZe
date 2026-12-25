from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, time
from uuid import NAMESPACE_URL, uuid5

from health_kernel.anomaly_gate import AnomalyGate, GateResult
from health_kernel.evidence_builder import safety_evidence, segment_evidence
from health_kernel.quality import MINUTE
from health_kernel.segmentation import segment_minutes
from kernel_a import fuse_with_report
from shared.health_models import ActivityState, PersonalSlotBaseline
from shared.intervention_models import InterventionDecision
from shared.models import Evidence, EvidenceStatus, StateSnapshot

from .context_router import decide
from .habit_matcher import HabitSlot, Preparation


@dataclass(frozen=True)
class Evaluation:
    decision: InterventionDecision
    snapshot: StateSnapshot
    evidence: list[Evidence]


def evaluate_window(
    gate: AnomalyGate,
    result: GateResult,
    baseline: PersonalSlotBaseline,
    *,
    slots: list[HabitSlot],
    preparations: list[Preparation],
    context: Iterable[Evidence] = (),
    device_id: str | None = None,
    allow_awake_latenight_popup: bool = False,
    dnd: tuple[time, time] | None = (time(23), time(6)),
) -> Evaluation:
    """Fuse a single aggregate per stream. Context contains the current slow variables and dialogue."""
    row = gate.window[-1]
    p = row.point
    now = p.ts + MINUTE
    evidence = [
        ev
        for ev in context
        if (ev.user_id, ev.is_demo) == (p.user_id, p.is_demo)
        and ev.status == EvidenceStatus.active
        and datetime.fromisoformat(ev.ts) <= now
    ]
    if result.reason == "critical":
        evidence.append(
            safety_evidence(
                segment_minutes(list(gate.window)[-2:])[-1], result.sources, result.metrics
            )
        )
    elif (
        p.valid
        and row.z_hr is not None
        and p.activity == ActivityState.rest
        and result.reason not in ("signal_insufficient", "poor_contact", "remeasure_now")
        and not row.extreme
    ):
        width = 15 if result.reason == "sustained_stress" else 5
        segment = segment_minutes(list(gate.window)[-width:])[-1]
        evidence.append(segment_evidence(segment, baseline))
    if device_id:
        for ev in evidence:
            if ev.type in {"heart_rate", "red_flag"} and ev.ref:
                ev.ref = str(uuid5(NAMESPACE_URL, f"{ev.ref}/{device_id}"))
                ev.evidence_id = str(uuid5(NAMESPACE_URL, f"{ev.evidence_id}/{device_id}"))
    report = fuse_with_report(p.user_id, evidence, window="today", now_ts=now.isoformat())
    if p.is_demo:
        report.snapshot.snapshot_id += "_demo"
        # The simulator runs on event time, including snapshot creation timestamps.
        report.snapshot.produced_at = now.isoformat()
    # The scale contributes context without fabricating a d4 energy score.
    for ev in evidence:
        if ev.type == "body_trend" and ev.evidence_id not in report.snapshot.evidence_ids:
            report.snapshot.evidence_ids.append(ev.evidence_id)
    decision = decide(
        row,
        result,
        report.snapshot,
        baseline_hr=baseline.median_val,
        gate=gate,
        slots=slots,
        preparations=preparations,
        conflict_policy=report.conflict_report.get("policy"),
        allow_awake_latenight_popup=allow_awake_latenight_popup,
        sleep_debt_min=next(
            ((ev.value or {}).get("rolling_debt_min") for ev in evidence if ev.type == "sleep"),
            None,
        ),
        dnd=dnd,
    )
    return Evaluation(decision, report.snapshot, evidence)
