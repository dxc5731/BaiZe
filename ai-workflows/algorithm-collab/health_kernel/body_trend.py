from collections.abc import Iterable
from datetime import datetime, timedelta
from statistics import fmean

from shared.health_models import LOCAL, BodyMeasurementRecord, BodyTrendSummary


def body_trend(
    records: Iterable[BodyMeasurementRecord], *, user_id: str, is_demo: bool, as_of: datetime
) -> BodyTrendSummary | None:
    """Time-weighted least squares on actual days. The delta uses observed endpoints."""
    by_time = {
        r.measured_at: r
        for r in records
        if (r.user_id, r.is_demo) == (user_id, is_demo)
        and as_of - timedelta(days=14) < r.measured_at <= as_of
    }
    if not by_time:
        return None
    times = sorted(by_time)
    latest = by_time[times[-1]]
    slope = delta = trend = None
    if len({t.astimezone(LOCAL).date() for t in times}) >= 3:
        x = [(t - times[0]).total_seconds() / 86400 for t in times]
        y = [by_time[t].weight_kg for t in times]
        # Half the interval to each neighbour, downweighting clustered measurements.
        weights = [(x[min(i + 1, len(x) - 1)] - x[max(0, i - 1)]) / 2 for i in range(len(x))]
        mx, my = fmean(x, weights), fmean(y, weights)
        covariance = sum(w * (t - mx) * (v - my) for t, v, w in zip(x, y, weights))
        variance = sum(w * (t - mx) ** 2 for t, w in zip(x, weights))
        slope = round(7 * covariance / variance, 6)
        delta = round(y[-1] - y[0], 6)
        trend = "stable"
        if delta >= 0.8 and slope > 0.2:
            trend = "rising"
        elif delta <= -0.8 and slope < -0.2:
            trend = "falling"
    return BodyTrendSummary(
        **latest.model_dump(),
        measurement_count_14d=len(times),
        observed_days_14d=len({t.astimezone(LOCAL).date() for t in times}),
        delta_14d_kg=delta,
        slope_kg_per_week=slope,
        trend=trend,
    )
