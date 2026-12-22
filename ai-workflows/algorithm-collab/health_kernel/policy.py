"""Operational delivery limits for the v1 wearable pipeline."""

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class SafetyPolicy:
    live_ttl: timedelta = timedelta(minutes=15)
    clock_tolerance: timedelta = timedelta(seconds=60)
    recheck_window: timedelta = timedelta(minutes=2)
    delivery_ttl: timedelta = timedelta(minutes=5)
    min_sqi: float = 0.5

    def classify_time(self, measured: datetime, now: datetime) -> str:
        if measured > now + self.clock_tolerance:
            return "future_timestamp"
        return "stale" if now >= measured + self.live_ttl else "live"


POLICY = SafetyPolicy()


def extreme_kind(metric: str, value: float) -> str | None:
    if metric == "heart_rate":
        if 0 < value <= 40:
            return "hr_low"
        if 150 <= value <= 300:
            return "hr_high"
    if metric == "spo2" and 0 < value < 90:
        return "spo2_low"
    return None
