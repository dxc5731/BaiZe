"""Daily summaries are attributed to the local wake date. Latest revision wins."""

import math
from collections.abc import Iterable
from datetime import datetime, timedelta
from statistics import fmean

from shared.health_models import LOCAL, HealthMetricSample, MetricType, SleepDebtSummary


def _resultant(minutes):
    angles = [m * math.tau / 1440 for m in minutes]
    return complex(fmean(map(math.cos, angles)), fmean(map(math.sin, angles)))


def circular_sd_min(minutes: list[float]) -> float | None:
    if len(minutes) < 2:
        return None
    length = min(1.0, abs(_resultant(minutes)))
    if length < 1e-10:
        return None
    return math.sqrt(-2 * math.log(length)) * 1440 / math.tau


def _jetlag(groups):
    if not all(groups):
        return None
    work, free = map(_resultant, groups)
    if min(abs(work), abs(free)) < 1e-10:
        return None
    delta = free / work
    return abs(math.atan2(delta.imag, delta.real)) * 24 / math.tau


def summarize_sleep(
    samples: Iterable[HealthMetricSample],
    *,
    user_id: str,
    is_demo: bool,
    as_of: datetime,
    sleep_need_min: int = 450,
) -> list[SleepDebtSummary]:
    days = {}
    for sample in samples:
        if sample.metric_type != MetricType.sleep_summary or (sample.user_id, sample.is_demo) != (
            user_id,
            is_demo,
        ):
            continue
        wake = sample.window_end or sample.measured_at
        if (
            max(wake, sample.measured_at) > as_of
            or sample.signal_quality is None
            or sample.signal_quality < 0.5
            or not sample.confidence
        ):
            continue
        day = wake.astimezone(LOCAL).date()
        if day not in days or days[day].measured_at <= sample.measured_at:
            days[day] = sample
    result = []
    debt = 0.0
    short = 0
    previous = None
    for day in sorted(days):
        sample = days[day]
        duration = round(sample.value)
        debt = min(900.0, max(0.0, 0.85 * debt + sleep_need_min - duration))
        if previous != day - timedelta(days=1):
            short = 0
        short = short + 1 if duration < 330 else 0
        previous = day
        week, recent, bedtimes = [], [], []
        midpoints = ([], [])
        for offset in range(14):
            d = day - timedelta(days=offset)
            row = days.get(d)
            if row is None:
                continue
            if offset < 7:
                week.append(row.value)
            if offset < 3:
                recent.append(row.value)
            if row.window_start:
                start = row.window_start.astimezone(LOCAL)
                minute = start.hour * 60 + start.minute
                bedtimes.append(minute)
                midpoints[d.weekday() >= 5].append((minute + row.value / 2) % 1440)
        result.append(
            SleepDebtSummary(
                user_id=user_id,
                is_demo=is_demo,
                consent_scope=sample.consent_scope,
                local_date=day,
                sleep_min=duration,
                deep_min=sample.extra.get("deep_min"),
                rem_min=sample.extra.get("rem_min"),
                efficiency=sample.extra.get("efficiency"),
                rolling_debt_min=debt,
                observed_days_3d=len(recent),
                observed_days_7d=len(week),
                avg_sleep_3d_min=fmean(recent) if len(recent) == 3 else None,
                avg_sleep_7d_min=fmean(week) if len(week) == 7 else None,
                consecutive_short_days=short,
                bedtime_sd_min=circular_sd_min(bedtimes),
                social_jetlag_h=_jetlag(midpoints),
            )
        )
    return result
