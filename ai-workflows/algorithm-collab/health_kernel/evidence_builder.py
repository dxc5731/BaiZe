import json
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from shared.health_models import (
    ActivityState,
    BodyTrendSummary,
    PersonalSlotBaseline,
    PhysioSegmentRecord,
    SleepDebtSummary,
)
from shared.models import Dim, Evidence, Modality, Producer, Source

from .baseline import personal_interval


def _evidence(
    record,
    ts: datetime,
    kind: str,
    dimension: Dim,
    claim: str,
    value: dict,
    *,
    ref: str,
    source=Source.watch,
    **extra,
) -> Evidence:
    key = f"{record.user_id}/{record.is_demo}/{kind}/{ref}/{ts.isoformat()}"
    if kind in {"body_trend", "sleep", "heart_rate", "red_flag"}:
        # A late measurement can change a rolling summary at the same observation time.
        key += "/" + json.dumps(value, sort_keys=True, ensure_ascii=False)
    return Evidence(
        evidence_id=str(uuid5(NAMESPACE_URL, key)),
        user_id=record.user_id,
        ts=ts.isoformat(),
        source=source,
        modality=Modality.physio,
        type=kind,
        dimension=dimension,
        claim=claim,
        value=value,
        confidence=extra.get("signal_quality", 0.9),
        producer=Producer.B,
        consent_scope=record.consent_scope,
        is_demo=record.is_demo,
        ref=ref,
        **extra,
    )


def segment_evidence(row: PhysioSegmentRecord, baseline: PersonalSlotBaseline) -> Evidence:
    if row.signal_quality_avg < 0.5 or row.activity_state != ActivityState.rest:
        raise ValueError("personal inference requires valid resting observations")
    if (row.user_id, row.is_demo, row.rhythm_slot, row.local_date.weekday() >= 5) != (
        baseline.user_id,
        baseline.is_demo,
        baseline.rhythm_slot,
        baseline.is_weekend,
    ):
        raise ValueError("unrelated baseline")
    value = dict(
        hr=row.hr_median,
        rmssd=row.rmssd_median,
        stress=row.stress_median,
        spo2_min=row.spo2_min,
        z_hr=row.z_hr,
        z_hrv=row.z_hrv,
        breach_minutes=row.breach_minutes,
        deviation_tier=int(row.deviation_tier) if row.deviation_tier is not None else None,
        **personal_interval(baseline),
    )
    return _evidence(
        row,
        row.end_ts,
        "heart_rate",
        Dim.d2,
        "静息窗口心率与心率变异性",
        value,
        ref=row.segment_id,
        source=row.source,
        signal_quality=row.signal_quality_avg,
        window_sec=int((row.end_ts - row.start_ts).total_seconds()),
    )


def safety_evidence(
    row: PhysioSegmentRecord, sources: tuple[str, ...], metrics: tuple[str, ...]
) -> Evidence:
    return _evidence(
        row,
        row.end_ts,
        "red_flag",
        Dim.safety,
        "同一指标两次独立测量达到极值",
        {
            "risk_level": "critical",
            "hr": row.hr_median,
            "spo2": row.spo2_min,
            "source_ids": list(sources),
            "metrics": list(metrics),
        },
        ref=str(uuid5(NAMESPACE_URL, json.dumps([row.segment_id, sources]))),
        source=row.source,
        signal_quality=row.signal_quality_avg,
        window_sec=120,
    )


def sleep_evidence(summary: SleepDebtSummary, wake: datetime) -> Evidence:
    return _evidence(
        summary,
        wake,
        "sleep",
        Dim.d3,
        "睡眠时长与累积睡眠债",
        summary.model_dump(mode="json"),
        ref=f"sleep:{summary.local_date}",
    )


def body_evidence(trend: BodyTrendSummary) -> Evidence:
    # No fatigue score can be inferred from weight alone.
    return _evidence(
        trend,
        trend.measured_at,
        "body_trend",
        Dim.d4,
        "近14天体重实测趋势",
        trend.model_dump(mode="json"),
        ref=f"scale:{trend.measured_at.isoformat()}",
        source=Source.external,
    )
