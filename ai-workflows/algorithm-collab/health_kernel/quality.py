from collections import defaultdict, deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import groupby
from statistics import fmean, median

from shared.health_models import LOCAL, ActivityState, HealthMetricSample, MetricType
from shared.models import ConsentScope, Source

from .policy import POLICY, extreme_kind

MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class SafetySample:
    kind: str
    source_id: str
    measured_at: datetime
    qualified: bool


@dataclass(frozen=True)
class Minute:
    """One completed, left-labelled minute. No backfill across missing minutes."""

    ts: datetime
    user_id: str
    is_demo: bool
    hr: float | None
    rmssd: float | None = None
    spo2: float | None = None
    stress: float | None = None
    steps: int | None = None
    activity: ActivityState = ActivityState.rest
    quality: float = 1.0
    sample_count: int = 1
    consent_scope: ConsentScope = ConsentScope.local_only
    source: Source = Source.watch

    safety_samples: tuple[SafetySample, ...] | None = None

    def __post_init__(self):
        if self.ts.utcoffset() is None or self.ts.second or self.ts.microsecond:
            raise ValueError("expected an offset-aware minute boundary")
        object.__setattr__(self, "ts", self.ts.astimezone(LOCAL))

    @property
    def valid(self) -> bool:
        return self.quality >= 0.5 and (self.hr is not None or self.spo2 is not None)


class ActivityTracker:
    def __init__(self):
        self.recovery_until: datetime | None = None

    def classify(
        self, ts: datetime, steps_5m: int, *, sleeping=False, exercising=False
    ) -> ActivityState:
        if sleeping:
            return ActivityState.sleep
        if exercising or steps_5m >= 120:
            self.recovery_until = ts + MINUTE * 21  # last exercise bucket ends at ts + 1 min
            return ActivityState.exercise
        if self.recovery_until and ts < self.recovery_until:
            return ActivityState.epoc_recovery
        return ActivityState.rest


def minute_stream(
    samples: Iterable[HealthMetricSample],
    *,
    expected_per_minute: int = 1,
    min_coverage: float = 0.8,
) -> Iterator[Minute]:
    """Ordered stream from one device. Steps are increments, never cumulative totals."""
    if expected_per_minute < 1 or not 0 < min_coverage <= 1:
        raise ValueError("invalid sampling cadence")
    tracker = ActivityTracker()
    step_window = deque(maxlen=5)
    scope = previous = None
    seen = set()
    recent = deque()

    def bucket(sample):
        return sample.measured_at.astimezone(LOCAL).replace(second=0, microsecond=0)

    for ts, group in groupby(samples, bucket):
        if previous and ts <= previous:
            raise ValueError("samples must be ordered by time")
        previous = ts
        while recent and recent[0][0] <= ts - 15 * MINUTE:
            _, sample_id = recent.popleft()
            seen.remove(sample_id)
        values = defaultdict(dict)
        observations = set()
        safety = {}
        expected_hr = expected_per_minute
        resting = sleeping = exercising = False
        for sample in group:
            key = (
                sample.user_id,
                sample.is_demo,
                sample.device_id,
                sample.consent_scope,
                sample.source,
            )
            if scope is not None and scope != key:
                raise ValueError("mixed health streams")
            scope = key
            if sample.sample_id in seen:
                continue
            seen.add(sample.sample_id)
            recent.append((ts, sample.sample_id))
            observations.add(sample.measured_at)
            if sample.metric_type == MetricType.heart_rate:
                expected_hr = max(
                    expected_hr, sample.extra.get("expected_per_minute", expected_per_minute)
                )
            metric_type = sample.metric_type.value
            upper = {"heart_rate": 300, "rmssd": 2000, "spo2": 100, "stress_index": 100}
            if metric_type in upper and (
                sample.value > upper[metric_type]
                or (sample.value == 0 and metric_type != "stress_index")
            ):
                continue
            if sample.signal_quality is None:
                continue
            good = sample.confidence > 0 and sample.signal_quality >= POLICY.min_sqi
            if metric_type in ("heart_rate", "spo2") and sample.extra.get("safety_eligible", True):
                # Keep normal observations too: they interrupt consecutive extremes.
                key = (metric_type, sample.measured_at)
                candidate = SafetySample(
                    extreme_kind(metric_type, sample.value) or metric_type,
                    sample.sample_id,
                    sample.measured_at,
                    good,
                )
                priority = (good, candidate.kind != metric_type, sample.signal_quality)
                if key not in safety or priority > safety[key][0]:
                    safety[key] = (priority, candidate)
            if not good:
                continue
            records = values[sample.metric_type]
            if (
                sample.measured_at not in records
                or sample.signal_quality > records[sample.measured_at].signal_quality
            ):
                records[sample.measured_at] = sample
            resting |= sample.extra.get("activity_state") == "rest"
            sleeping |= sample.extra.get("sleep") is True
            exercising |= sample.extra.get("exercise") is True
        if not observations:
            continue
        step_rows = values["steps"].values()
        steps = int(sum(s.value for s in step_rows)) if step_rows else None
        step_window.append((ts, steps))
        steps_5m = sum(n for at, n in step_window if n is not None and at > ts - 5 * MINUTE)
        activity = tracker.classify(ts, steps_5m, sleeping=sleeping, exercising=exercising)

        if activity == ActivityState.rest and not resting:
            activity = ActivityState.unknown

        def metric(name, values=values, required=1):
            rows = values[name].values()
            if len(rows) < required:
                return None, 0.0
            quality = fmean(s.signal_quality for s in rows)
            return (median(s.value for s in rows) if quality >= 0.5 else None), quality

        hr, hr_quality = metric("heart_rate", required=expected_hr * min_coverage)
        spo2, oxygen_quality = metric("spo2")

        yield Minute(
            ts,
            scope[0],
            scope[1],
            hr,
            metric("rmssd")[0],
            spo2,
            metric("stress_index")[0],
            steps,
            activity,
            hr_quality if hr is not None or spo2 is None else oxygen_quality,
            len(observations),
            scope[3],
            scope[4],
            tuple(
                item for _, item in sorted(safety.values(), key=lambda pair: pair[1].measured_at)
            ),
        )
