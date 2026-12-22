"""Coverage policy for descriptive targets; thresholds are not clinical risk scores."""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class CoveragePolicy:
    baseline_days: int = 7
    lookback_days: int = 28
    resting_minutes: int = 5
    sleep_window: timedelta = timedelta(days=3)
    weight_window: timedelta = timedelta(days=14)
    version: str = "baize-stage2.1"


COVERAGE = CoveragePolicy()
