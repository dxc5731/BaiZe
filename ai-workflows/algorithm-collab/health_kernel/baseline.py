from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from math import isfinite
from statistics import median

from shared.health_models import (
    LOCAL,
    ActivityState,
    DeviationTier,
    MetricType,
    PersonalSlotBaseline,
    PhysioSegmentRecord,
    RhythmSlot,
)
from shared.models import ConsentScope


def rhythm_slot(ts: datetime) -> RhythmSlot:
    hour = ts.astimezone(LOCAL).hour
    for start, end, slot in zip((6, 9, 12, 14, 18), (9, 12, 14, 18, 23), RhythmSlot):
        if start <= hour < end:
            return slot
    return RhythmSlot.latenight_23_06


def compute_baseline(
    history: Iterable[PhysioSegmentRecord],
    *,
    user_id: str,
    is_demo: bool,
    metric_type: MetricType,
    at: datetime,
    days: int = 28,
    consent_scope: ConsentScope = ConsentScope.local_only,
) -> PersonalSlotBaseline:
    """Give every observed date one vote, independent of the number of split segments."""
    if not 14 <= days <= 28:
        raise ValueError("expected a 14–28 day lookback")
    if metric_type in (MetricType.heart_rate, MetricType.resting_hr):
        field = "hr_median"
    elif metric_type == MetricType.rmssd:
        field = "rmssd_median"
    else:
        raise ValueError("no baseline prior for this metric")
    day = at.astimezone(LOCAL).date()
    weekend = day.weekday() >= 5
    slot = rhythm_slot(at)
    daily = defaultdict(list)
    for row in history:
        if (row.user_id, row.is_demo, row.rhythm_slot, row.local_date.weekday() >= 5) != (
            user_id,
            is_demo,
            slot,
            weekend,
        ):
            continue
        if (
            row.consent_scope != consent_scope
            or row.activity_state != ActivityState.rest
            or row.signal_quality_avg < 0.5
        ):
            continue
        if not day - timedelta(days=days) <= row.local_date < day or row.end_ts > at:
            continue
        value = getattr(row, field)
        if value is not None:
            daily[row.local_date].append(value)
    values = [median(daily[d]) for d in sorted(daily)]
    mature = len(values) >= 7
    center = median(values) if mature else None
    mad = median(abs(x - center) for x in values) if mature else None
    ewma = None
    if mature:
        ewma = values[0]
        for value in values[1:]:
            ewma = 0.8 * ewma + 0.2 * value
    return PersonalSlotBaseline(
        user_id=user_id,
        is_demo=is_demo,
        consent_scope=consent_scope,
        metric_type=metric_type,
        rhythm_slot=slot,
        is_weekend=weekend,
        median_val=center,
        mad_val=mad,
        ewma_val=ewma,
        sample_days=len(values),
        is_cold_start=not mature,
        updated_at=at,
    )


def robust_z(value: float | None, baseline: PersonalSlotBaseline) -> float | None:
    if (
        value is None
        or baseline.is_cold_start
        or baseline.median_val is None
        or not baseline.mad_val
    ):
        return None
    hrv = baseline.metric_type == MetricType.rmssd
    diff = baseline.median_val - value if hrv else value - baseline.median_val
    z = diff / (1.4826 * baseline.mad_val)
    return z if isfinite(z) else None


def deviation_tier(z: float) -> DeviationTier:
    magnitude = 2 if abs(z) >= 2 else 1 if abs(z) >= 1.2 else 0
    return DeviationTier(-magnitude if z < 0 else magnitude)


def personal_interval(baseline: PersonalSlotBaseline) -> dict[str, float]:
    if baseline.is_cold_start or baseline.median_val is None:
        return {}
    # Shift the original 55 bpm span with the user's resting median.
    return {"personal_hr_rest": baseline.median_val, "personal_hr_high": baseline.median_val + 55.0}
