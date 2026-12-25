"""Shared HTTP/WS observation adapter and target-specific evidence contract."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import isfinite
from statistics import mean, median
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from health_kernel.policy import POLICY
from pydantic import BaseModel, Field, model_validator
from shared.health_models import LOCAL
from shared.models import ConsentScope
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import InterventionEvent, StateSnapshot
from app.models.health import HealthContinuityBreak, HealthFact, HealthRevocation
from app.services.health import ingestion
from app.services.health.schemas import Reading, Window, height_in_cm
from app.services.health.store import stable_id
from app.workflows.safety import assess_safety

from .fusion_service import assess_target, coverage, save_references
from .policy_v2 import COVERAGE

METRICS = {
    "hr": ("bpm", 300),
    "rmssd": ("ms", 2000),
    "spo2": ("%", 100),
    "steps": ("count", 2**31 - 1),
    "sleep_hours": ("h", 24),
    "weight_kg": ("kg", 1000),
    "stress_index": ("index", 100),
}
FAST = {"hr", "rmssd", "spo2", "stress_index", "steps"}
ALIASES = {
    "current_hr": "hr",
    "resting_hr": "hr",
    "heart_rate": "hr",
    "heart_rate_bpm": "hr",
    "hrv": "rmssd",
    "rmssd_ms": "rmssd",
    "spo2_pct": "spo2",
}


class HealthEnvelope(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def demo_source(cls, data):
        if isinstance(data, dict) and data.get("data_source") == "sandbox_demo":
            return {**data, "is_demo": True}
        return data

    context_refs: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        default_factory=list, max_length=64
    )
    reported_state: str | None = Field(default=None, max_length=200)
    samples: list[dict[str, Any]] = Field(default_factory=list, max_length=7200)
    device_id: str = Field("watch", min_length=1, max_length=64)
    target: Literal["current_resting_load", "resting_window_summary", "sleep_3d", "weight_14d"] = (
        "current_resting_load"
    )
    is_demo: bool = False
    is_guest: bool = False
    consent_scope: ConsentScope = ConsentScope.local_only
    symptoms: str = Field("", max_length=2000)
    profile_only: bool = False
    expected_per_minute: int = Field(1, ge=1, le=600)
    allow_awake_latenight_popup: bool = False
    schema_version: Literal[1, 2] = 2


def number(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(x)
    except OverflowError:
        return None
    return v if isfinite(v) else None


def timestamp(raw: Any) -> datetime | None:
    if not isinstance(raw, str):
        return None
    try:
        value = datetime.fromisoformat(raw)
        return (
            value.astimezone(LOCAL)
            if value.utcoffset() is not None and 2 <= value.year <= 9998
            else None
        )
    except (OverflowError, ValueError):
        return None


def lifetime(metric: str) -> timedelta:
    return {"sleep_hours": COVERAGE.sleep_window, "weight_kg": COVERAGE.weight_window}.get(
        metric, POLICY.live_ttl
    )


def inspect(row: dict, metric: str, now: datetime) -> dict:
    item = row.get(metric)
    item = item if isinstance(item, dict) else {"value": item}
    unit, hi = METRICS[metric]
    value = number(item.get("value"))
    at = timestamp(
        item.get(
            "measured_at",
            row.get("measured_at", row.get("ts", row.get("timestamp", row.get("updated_at")))),
        )
    )
    qualities = row.get("quality_by_metric")
    qualities = qualities if isinstance(qualities, dict) else {}
    raw_q = item.get("sqi", qualities.get(metric, row.get("signal_quality")))
    q = number(raw_q)
    activity = row.get("activity_state", "unknown")
    if activity not in ("rest", "sleep", "exercise") or row.get("worn") is False:
        activity = "unknown"
    reasons = row.get("missing_reasons")
    reasons = reasons if isinstance(reasons, dict) else {}
    origin = item.get("origin", "observed")
    status = "observed"
    reason = "accepted"
    if item.get("value") is None:
        status, reason = (
            "missing",
            str(item.get("missing_reason") or reasons.get(metric) or "not_reported")[:80],
        )
    elif (
        value is None
        or value < 0
        or value > hi
        or (value == 0 and metric not in {"steps", "sleep_hours", "stress_index"})
        or (metric == "steps" and not value.is_integer())
    ):
        status, reason = "invalid", "outside_measurement_domain"
    elif (
        item.get(
            "unit",
            row.get("unit", unit)
            if row.get("metric_type") or sum(k in row for k in METRICS) == 1
            else unit,
        )
        != unit
    ):
        status, reason = "invalid", "unsupported_unit"
    elif at is None:
        status, reason = "invalid", "unknown_event_time"
    elif at > now + POLICY.clock_tolerance:
        status, reason = "invalid", "future_timestamp"

    elif (
        metric == "sleep_hours"
        and row.get("wake_at") is not None
        and (
            timestamp(row["wake_at"]) is None
            or timestamp(row["wake_at"]) > now + POLICY.clock_tolerance
        )
    ):
        status, reason = "invalid", "invalid_wake_time"
    elif origin == "predicted":
        status, reason = "predicted", "prediction_not_validated"
    elif origin != "observed":
        status, reason = "invalid", "unknown_origin"
    elif raw_q is None:
        status, reason = "quality_unknown", "sqi_not_reported"
    elif q is None or not 0 <= q <= 1:
        status, reason = "invalid", "invalid_sqi"
    elif (
        q < POLICY.min_sqi
        or row.get("worn") is False
        or row.get("confidence") == 0
        or row.get("motion_artifact") is True
    ):
        status, reason = "low_sqi", "signal_insufficient"
    elif now - at >= lifetime(metric):
        status, reason = "stale", "history_only"
    return {
        "metric": metric,
        "status": status,
        "reason": reason,
        "value": value,
        "measured_at": at,
        "unit": unit,
        "sqi": q,
        "activity": activity,
    }


def decide(
    target: str, facts: list[dict], history: list[HealthFact], now: datetime, profile: bool
) -> tuple[int, dict | None, str]:
    by = defaultdict(list)
    for f in facts:
        by[f["metric"]].append(f)
    base = 3 if facts or profile else 4
    if target == "sleep_3d":
        nights = {
            f["measured_at"].date(): f
            for f in by["sleep_hours"]
            if 0 <= (now.date() - f["measured_at"].date()).days < 3
        }
        if len(nights) == 3:
            return (
                2,
                {"mean_hours": mean(v["value"] for v in nights.values()), "covered_days": 3},
                "complete_sleep_window",
            )
        return base, None, "insufficient_sleep_days"
    if target == "weight_14d":
        days = {
            f["measured_at"].date(): f
            for f in by["weight_kg"]
            if 0 <= (now.date() - f["measured_at"].date()).days < 14
        }
        if len(days) == 14:
            return (
                2,
                {
                    "observed_change_kg": days[max(days)]["value"] - days[min(days)]["value"],
                    "covered_days": len(days),
                },
                "observed_weight_change",
            )
        return base, None, "insufficient_weight_days"
    hr = by["hr"]
    if not hr or hr[-1]["activity_state"] != "rest":
        return base, None, "no_current_resting_window"
    from health_kernel.baseline import rhythm_slot

    last = hr[-1]["measured_at"]
    previous = defaultdict(list)
    reference_ids = []
    for row in history:
        t = row.measured_at.astimezone(LOCAL)
        if (
            row.metric == "hr"
            and row.activity == "rest"
            and row.status in ("observed", "stale")
            and t.date() < last.date()
            and (last.date() - t.date()).days <= COVERAGE.lookback_days
            and (t.weekday() >= 5) == (last.weekday() >= 5)
            and rhythm_slot(t) == rhythm_slot(last)
        ):
            previous[t.date()].append(row.value)
            reference_ids.append(row.id)
    if len(previous) < COVERAGE.baseline_days:
        return 3, None, "baseline_building"
    centers = [median(v) for v in previous.values()]
    center = median(centers)
    mad = median(abs(x - center) for x in centers)
    if mad == 0:
        return 3, None, "baseline_scale_unavailable"
    minute_rows = defaultdict(list)
    for fact in hr:
        minute_rows[fact["measured_at"].replace(second=0, microsecond=0)].append(fact)
    buckets = {
        t: median(f["value"] for f in seq)
        for t, seq in minute_rows.items()
        if all(f["activity_state"] == "rest" for f in seq)
    }
    times = [
        last.replace(second=0, microsecond=0) - timedelta(minutes=i)
        for i in range(COVERAGE.resting_minutes)
    ]
    if any(t not in buckets for t in times):
        return 3, None, "window_recovering"
    value = median(buckets[t] for t in times)
    scale = 1.4826 * mad
    z = (value - center) / scale
    if not isfinite(z):
        return 3, None, "baseline_scale_unavailable"
    result = {
        "resting_hr_median_bpm": value,
        "personal_reference_bpm": center,
        "robust_z": z,
        "baseline_days": len(previous),
        "baseline_evidence_ids": reference_ids,
    }
    long = by["sleep_hours"]
    if not long:
        return 2, result, "wearable_only"
    result["sleep_hours"] = long[-1]["value"]
    window_start = min(times)
    for metric in ("rmssd", "spo2", "steps"):
        window = [
            f for f in by[metric] if window_start <= f["measured_at"] <= last + timedelta(minutes=1)
        ]
        by[metric] = window
        if window:
            result[
                {
                    "rmssd": "rmssd_median_ms",
                    "spo2": "spo2_median_pct",
                    "steps": "latest_steps_count",
                }[metric]
            ] = window[-1]["value"] if metric == "steps" else median(f["value"] for f in window)
    result["context_evidence_ids"] = [f["id"] for f in by["sleep_hours"][-1:]]
    return (
        (0 if all(by[m] for m in ("rmssd", "spo2", "steps", "sleep_hours")) else 1),
        result,
        "context_available",
    )


def normalize(row: dict) -> dict:
    out = dict(row)
    for alias, metric in ALIASES.items():
        if alias in row:
            out.setdefault(metric, row[alias])
    kind = row.get("metric_type")
    if isinstance(kind, str):
        metric = ALIASES.get(kind, kind)
        if metric in METRICS:
            out.setdefault(metric, row.get("value"))
    if row.get("exercise") is True or row.get("sleep") is True:
        out["activity_state"] = "exercise" if row.get("exercise") else "sleep"
    return out


def as_fact(item: HealthFact) -> dict:
    return {
        "id": item.id,
        "source_event_id": item.source_event_id,
        "revision": item.revision,
        "device_id": item.device_id,
        "metric": item.metric,
        "value": item.value,
        "measured_at": item.measured_at.astimezone(LOCAL),
        "received_at": item.received_at,
        "unit": METRICS[item.metric][0],
        "status": "observed",
        "origin": "observed",
        "activity_state": item.activity,
    }


async def invalidate_revision(
    db: AsyncSession, scope: dict, device_id: str, source_id: str
) -> None:
    pending = await db.execute(
        sa.select(InterventionEvent, StateSnapshot)
        .join(StateSnapshot, StateSnapshot.snapshot_id == InterventionEvent.snapshot_id)
        .where(
            InterventionEvent.user_id == scope["user_id"],
            InterventionEvent.is_demo == scope["is_demo"],
            InterventionEvent.consent_scope == scope["consent_scope"],
            InterventionEvent.status.in_(("decided", "sent", "shown", "delivered")),
            StateSnapshot.snapshot["health"]["device_id"].as_string() == device_id,
        )
    )
    for event, snapshot in pending:
        if source_id in snapshot.snapshot["health"].get("safety_sources", []):
            event.transition("expired", ingestion.utcnow())


@dataclass
class Intake:
    legacy: dict = field(default_factory=dict)
    event: InterventionEvent | None = None
    touched: set[str] = field(default_factory=set)
    has_observations: bool = False
    flags: list[dict] = field(default_factory=list)
    missing: dict[str, str] = field(default_factory=dict)
    predicted: list[dict] = field(default_factory=list)
    untimed: set[str] = field(default_factory=set)


async def accept_observations(
    db: AsyncSession, uid: str, env: HealthEnvelope, now: datetime, scope: dict, stream: Any
) -> Intake:
    flags, missing, predicted = [], {}, []
    latest_missing = set()
    entries = []
    result, event = {}, None
    service = ingestion.HealthIngestionService(db, uid, env.is_demo)
    touched = set()
    has_observations = False
    # Preload scoped receipts in chunks. The identity map alone does not retain
    # clean ORM rows across loop iterations after an autoflush.
    keys = set()
    for raw in env.samples:
        row = normalize(raw)
        for metric in METRICS.keys() & row.keys():
            check = inspect(row, metric, now)
            at = check["measured_at"]
            source = row.get(
                "source_event_id", row.get("sample_id", at.isoformat() if at else None)
            )
            if isinstance(source, str) and len(source) <= 160:
                keys.add(
                    stable_id(uid, env.is_demo, env.consent_scope, env.device_id, source, metric)
                )
    known = {}
    ids = sorted(keys)
    for i in range(0, len(ids), 500):
        known.update(
            (item.id, item)
            for item in await db.scalars(stream.where(HealthFact.id.in_(ids[i : i + 500])))
        )
    for raw in env.samples:
        if raw.get("is_guest") or (
            (raw.get("is_demo") is True or raw.get("data_source") == "sandbox_demo")
            and not env.is_demo
        ):
            flags.append({"status": "invalid", "reason": "domain_mismatch"})
            continue
        row = normalize(raw)
        if (
            row.get("worn") is False
            or row.get("activity_state") in ("exercise", "sleep", "unknown")
            or row.get("motion_artifact") is True
        ):
            stamp = timestamp(row.get("measured_at", row.get("ts", row.get("timestamp"))))
            # An untimed removal is a receipt-time stop signal, never a biometric observation.
            stamp = stamp or now
            if stamp <= now + POLICY.clock_tolerance:
                barrier = await db.get(HealthContinuityBreak, {**scope, "device_id": env.device_id})
                if barrier is None or barrier.occurred_at < stamp:
                    await db.merge(
                        HealthContinuityBreak(**scope, device_id=env.device_id, occurred_at=stamp)
                    )
        for metric in METRICS:
            if metric not in row:
                continue
            check = inspect(row, metric, now)
            status, at = check["status"], check["measured_at"]
            source = row.get(
                "source_event_id", row.get("sample_id", at.isoformat() if at else None)
            )
            rev = row.get("revision", 0)
            if (
                type(rev) is not int
                or not 0 <= rev < 2**31
                or (at and (not isinstance(source, str) or not 0 < len(source) <= 160))
            ):
                status, check["reason"] = "invalid", "invalid_identity"
            flag = {
                "metric": metric,
                "status": status,
                "reason": check["reason"],
                "source_event_id": source[:160] if isinstance(source, str) else None,
                "measured_at": at.isoformat() if at else None,
            }
            if status != "observed":
                flags.append(flag)
            touched.add(metric)
            if status == "missing":
                missing[metric] = check["reason"]
            if status == "predicted":
                predicted.append(flag)
            if at is None or check["reason"] in ("future_timestamp", "invalid_identity"):
                if check["reason"] not in ("future_timestamp", "invalid_identity"):
                    latest_missing.add(metric)
                continue
            key = stable_id(uid, env.is_demo, env.consent_scope, env.device_id, source, metric)
            old = known.get(key)
            if old and old.measured_at != at:
                flags.append(
                    {"metric": metric, "status": "invalid", "reason": "revision_time_changed"}
                )
                continue
            duplicate = old is not None and old.revision >= rev
            if not duplicate:
                if old and status not in ("observed", "stale") and metric in FAST:
                    internal_metric = "heart_rate" if metric == "hr" else metric
                    await invalidate_revision(
                        db, scope, env.device_id, f"{source}:{internal_metric}"
                    )
                    # Replay the old raw value strictly as a rejected contribution to rebuild
                    # its minute and invalidate derived records, never as a measurement.
                    if old.value is not None and status != "low_sqi":
                        entries.append(
                            Reading(
                                measured_at=at,
                                source_event_id=source,
                                revision=rev,
                                activity_state="unknown",
                                confidence=0,
                                signal_quality=0,
                                **{metric: old.value},
                            )
                        )
                if old is None:
                    old = HealthFact(
                        id=key,
                        **scope,
                        device_id=env.device_id,
                        metric=metric,
                        source_event_id=source,
                        measured_at=at,
                    )
                    db.add(old)
                    known[key] = old
                old.received_at, old.revision, old.status, old.reason = (
                    now,
                    rev,
                    status,
                    check["reason"],
                )
                old.value = check["value"] if status in ("observed", "stale") else None
                old.activity = check["activity"]
                old.worn = row.get("worn") if type(row.get("worn")) is bool else None
            has_observations |= old.status == "observed" and now - at < lifetime(metric)
            if (
                status in ("observed", "stale", "low_sqi")
                and metric in FAST
                and (not duplicate or old.status == status)
            ):
                entry = Reading(
                    measured_at=at,
                    source_event_id=source,
                    revision=rev,
                    activity_state=check["activity"],
                    signal_quality=check["sqi"],
                    confidence=0 if status == "low_sqi" else 1,
                    **{metric: check["value"]},
                )
                entries.append(entry)
            if not duplicate and status == "observed" and metric in ("sleep_hours", "weight_kg"):
                info = dict(
                    measured_at=at, signal_quality=check["sqi"], **scope, **{metric: check["value"]}
                )
                if metric == "sleep_hours":
                    wake = timestamp(row.get("wake_at")) or at
                    info["wake_at"] = wake
                    bed = timestamp(row.get("bedtime"))
                    if bed and bed < wake:
                        info["bedtime"] = bed
                for attr in ("height_cm", "deep_sleep_hours", "body_fat_pct"):
                    v = height_in_cm(row) if attr == "height_cm" else number(row.get(attr))
                    limit = {
                        "height_cm": 300,
                        "deep_sleep_hours": check["value"],
                        "body_fat_pct": 100,
                    }[attr]
                    if v is not None and 0 <= v <= limit:
                        info[attr] = v
                response, _ = await service.snapshot(ingestion.SnapshotIn.model_validate(info))
                result.update(response)
    # Keep the existing safety gate and event receipts as the sole popup producer.
    # Partition by elapsed time, never by wall-clock hour boundaries inside a recheck.
    partitions = []
    for entry in sorted(entries, key=lambda e: e.measured_at):
        if not partitions or entry.measured_at - partitions[-1][0].measured_at > timedelta(hours=2):
            partitions.append([])
        partitions[-1].append(entry)
    for entries in partitions:
        for offset in range(0, len(entries), 7200):
            response, produced = await service.ingest(
                Window(
                    samples=entries[offset : offset + 7200],
                    device_id=env.device_id,
                    is_demo=env.is_demo,
                    consent_scope=env.consent_scope,
                    expected_per_minute=env.expected_per_minute,
                    allow_awake_latenight_popup=env.allow_awake_latenight_popup,
                )
            )
            if event is None or produced is not None:
                result = {**result, **response}
                event = produced
    return Intake(
        result, event, touched, has_observations, flags, missing, predicted, latest_missing
    )


async def process(
    db: AsyncSession, uid: str, env: HealthEnvelope, *, read_only: bool = False
) -> tuple[dict, Any]:
    now = ingestion.utcnow().astimezone(LOCAL)
    scope = {"user_id": uid, "is_demo": env.is_demo, "consent_scope": env.consent_scope}
    denied = (
        "guest"
        if env.is_guest
        else ("consent_revoked" if await db.get(HealthRevocation, tuple(scope.values())) else None)
    )
    stream = sa.select(HealthFact).filter_by(**scope, device_id=env.device_id)
    intake = Intake() if denied else await accept_observations(db, uid, env, now, scope, stream)
    result, event = intake.legacy, intake.event
    touched, has_observations = intake.touched, intake.has_observations
    flags, missing, predicted, latest_missing = (
        intake.flags,
        intake.missing,
        intake.predicted,
        intake.untimed,
    )
    if not denied and env.context_refs:
        await save_references(db, scope, env.device_id, env.context_refs)
    history = []
    if not denied and (
        read_only
        or env.context_refs
        or (
            env.target == "current_resting_load"
            and any(flag.get("reason") in ("not_uploaded", "packet_loss") for flag in flags)
        )
        or has_observations
        or (
            touched
            and any(
                flag["status"] in ("low_sqi", "quality_unknown", "invalid", "missing")
                for flag in flags
            )
            and any(
                v is not None for r in env.samples for k, v in normalize(r).items() if k in METRICS
            )
        )
    ):
        history = list(
            await db.scalars(
                stream.where(HealthFact.measured_at >= now - timedelta(days=29)).order_by(
                    HealthFact.measured_at, HealthFact.received_at, HealthFact.id
                )
            )
        )
    # A failed reading breaks the continuous window. Missing siblings in a sparse row do not.
    usable = defaultdict(list)
    expired = {}
    for item in history:
        if now - item.measured_at >= lifetime(item.metric):
            if read_only:
                expired[item.metric] = item
            continue
        if item.status != "observed":
            usable[item.metric].clear()
            if read_only:
                flags.append(
                    {
                        "metric": item.metric,
                        "status": item.status,
                        "reason": item.reason,
                        "source_event_id": item.source_event_id,
                    }
                )
        else:
            usable[item.metric].append(as_fact(item))
    for metric, item in expired.items():
        if not usable[metric]:
            missing[metric] = "expired"
            flags.append(
                {
                    "metric": metric,
                    "source_event_id": item.source_event_id,
                    "status": "stale",
                    "reason": "expired",
                }
            )
    facts = [f for metric, seq in usable.items() if metric not in latest_missing for f in seq]
    facts.sort(key=lambda f: f["measured_at"])
    level, assessment, reason = decide(
        env.target, facts, history, now, env.profile_only and not denied
    )
    from health_kernel.policy import extreme_kind

    aligned = defaultdict(set)
    for fact in facts:
        if fact["metric"] in ("hr", "spo2"):
            metric = "heart_rate" if fact["metric"] == "hr" else "spo2"
            aligned[metric, fact["measured_at"]].add(extreme_kind(metric, fact["value"]))
    conflict = any(len(kinds) > 1 for kinds in aligned.values())
    if conflict:
        assessment, reason = None, "conflicting_observations"
    safety = None
    red = assess_safety(env.symptoms)
    if red.intercepted:
        safety = {"action": "emergency_help", "message": red.response_text, "origin": "user_report"}
    elif result.get("should_popup") and (gate := result.get("gate", {}).get("reason")) in (
        "critical",
        "poor_contact",
        "remeasure_now",
    ):
        safety = {
            "action": {"critical": "critical_safety_alert", "poor_contact": "reacquire"}.get(
                gate, gate
            ),
            "event_id": result["event_id"],
            "origin": "observed",
        }
    elif conflict:
        safety = {"action": "remeasure_now", "origin": "conflict"}
    for metric in METRICS.keys() - touched:
        if not usable[metric]:
            missing.setdefault(metric, "not_reported")
    quality_flags = flags + [
        f for f in result.get("quality_flags", []) if f.get("status") == "historical_revision"
    ]
    dates = {
        f["measured_at"].date()
        for f in facts
        if f["metric"] == {"sleep_3d": "sleep_hours", "weight_14d": "weight_kg"}.get(env.target)
        and (now.date() - f["measured_at"].date()).days < (3 if env.target == "sleep_3d" else 14)
    }
    result.update(
        schema_version=2,
        target=env.target,
        degradation_level=level,
        facts=facts,
        assessment=assessment,
        safety_action=safety,
        confidence_pct=None,
        confidence_status="uncalibrated" if assessment else "unavailable",
        quality_flags=quality_flags,
        missing_reasons=missing,
        imputed_flags=predicted,
        conflict_status="unresolved" if conflict else "none",
        reason_codes=[denied or reason],
        evidence_ids=[f["id"] for f in facts] + (assessment or {}).get("baseline_evidence_ids", []),
        measured_at=max((f["measured_at"] for f in facts), default=None),
        received_at=now,
        as_of=now,
        valid_until=min((f["measured_at"] + lifetime(f["metric"]) for f in facts), default=None),
        policy_version=COVERAGE.version,
        is_demo=env.is_demo,
        covered_days=len(dates),
        display_text=(
            "正在建立个人基线"
            if reason == "baseline_building"
            else "当前没有足够的测量依据"
            if assessment is None
            else "已根据有效测量窗口汇总"
        ),
    )
    if denied:
        result["missing_reasons"] = {}
    result.setdefault("should_popup", False)
    result["coverage_pct"] = coverage(env.target, facts, len(dates))
    result["confidence_interval_pct"] = None
    if env.target == "current_resting_load" and not denied:
        await assess_target(db, scope, env, now, history, result)
    if env.reported_state and not denied:
        result["context_facts"] = [
            {"origin": "user_report", "value": env.reported_state, "received_at": now}
        ]
        if any(f["activity_state"] == "exercise" for f in facts):
            result["context_question"] = "测量时是否刚结束运动？"
    return result, event
