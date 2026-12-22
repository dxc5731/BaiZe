from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import fmean

from shared.health_models import (
    LOCAL,
    ActivityState,
    DeviationTier,
    MetricType,
    PersonalSlotBaseline,
)

from .baseline import deviation_tier, personal_interval, rhythm_slot, robust_z
from .policy import POLICY, extreme_kind
from .quality import MINUTE, Minute, SafetySample

SAFETY_PRIORITY = {"poor_contact": 1, "remeasure_now": 2, "critical": 3}


@dataclass(frozen=True)
class ScoredMinute:
    point: Minute
    z_hr: float | None
    z_hrv: float | None
    tier: DeviationTier | None
    d2: float | None

    @property
    def breach(self) -> bool:
        if not self.point.valid or self.point.activity != ActivityState.rest or self.z_hr is None:
            return False
        if self.z_hrv is None:
            return self.d2 is not None and self.d2 >= 0.68
        return self.z_hr >= 2 and self.z_hrv >= 1.5

    @property
    def extreme(self) -> bool:
        p = self.point
        return (
            p.valid
            and p.activity == ActivityState.rest
            and (
                (p.hr is not None and (p.hr >= 150 or p.hr <= 40))
                or (p.spo2 is not None and p.spo2 < 90)
            )
        )


def score_minute(
    point: Minute, hr: PersonalSlotBaseline, hrv: PersonalSlotBaseline
) -> ScoredMinute:
    for baseline in (hr, hrv):
        if (baseline.user_id, baseline.is_demo, baseline.rhythm_slot, baseline.is_weekend) != (
            point.user_id,
            point.is_demo,
            rhythm_slot(point.ts),
            point.ts.astimezone(LOCAL).weekday() >= 5,
        ):
            raise ValueError("baseline outside the current stream or rhythm slot")
    if (
        hr.metric_type not in (MetricType.heart_rate, MetricType.resting_hr)
        or hrv.metric_type != MetricType.rmssd
    ):
        raise ValueError("invalid baseline metric")
    if not point.valid or point.activity != ActivityState.rest:
        return ScoredMinute(point, None, None, None, None)
    z_hr = robust_z(point.hr, hr)
    z_hrv = robust_z(point.rmssd, hrv)
    interval = personal_interval(hr)
    d2 = None
    if point.hr is not None and z_hr is not None:
        rest = interval["personal_hr_rest"]
        d2 = min(1.0, max(0.0, (point.hr - rest) / (interval["personal_hr_high"] - rest)))
    return ScoredMinute(point, z_hr, z_hrv, deviation_tier(z_hr) if z_hr is not None else None, d2)


@dataclass(frozen=True)
class GateResult:
    reason: str
    acute_ratio: float = 0
    sustained_ratio: float = 0
    cooldown_until: datetime | None = None

    sources: tuple[str, ...] = ()
    metrics: tuple[str, ...] = ()
    measured_at: datetime | None = None

    @property
    def triggered(self):
        return self.reason in ("acute_stress", "sustained_stress")


class AnomalyGate:
    """One stream per instance. Commit cooldown only after an actual popup."""

    def __init__(self, as_of: datetime | None = None, new_sources: set[str] | None = None):
        self.new_sources = new_sources
        self.as_of = as_of
        self.last_extreme: dict[str, SafetySample] = {}
        self.window: deque[ScoredMinute] = deque(maxlen=15)
        self.cooldown_until: datetime | None = None

    def mark_popup(self, at: datetime) -> datetime:
        self.cooldown_until = at + 90 * MINUTE
        return self.cooldown_until

    def check_safety(self, point: Minute) -> GateResult | None:
        samples = point.safety_samples
        if samples is None:  # Aggregated inputs from the original algorithm API.
            samples = tuple(
                SafetySample(
                    extreme_kind(metric, value) or metric,
                    f"{metric}:{point.ts.isoformat()}",
                    point.ts,
                    point.quality >= POLICY.min_sqi,
                )
                for metric, value in (("heart_rate", point.hr), ("spo2", point.spo2))
                if value is not None
            )
        findings: list[GateResult] = []
        for item in samples:
            if self.as_of and POLICY.classify_time(item.measured_at, self.as_of) != "live":
                continue
            axis = "spo2" if item.kind.startswith("spo2") else "heart_rate"
            if item.kind == axis:
                self.last_extreme.pop(axis, None)
                continue
            if not item.qualified:
                self.last_extreme.pop(axis, None)
                findings.append(
                    GateResult(
                        "poor_contact",
                        sources=(item.source_id,),
                        metrics=(item.kind,),
                        measured_at=item.measured_at,
                    )
                )
                continue
            if axis == "heart_rate" and point.activity in (
                ActivityState.exercise,
                ActivityState.epoc_recovery,
                ActivityState.sleep,
            ):
                self.last_extreme.pop(axis, None)
                continue
            prior = self.last_extreme.get(axis)
            self.last_extreme[axis] = item
            confirmed = (
                prior is not None
                and (axis != "heart_rate" or point.activity == ActivityState.rest)
                and prior.kind == item.kind
                and prior.source_id != item.source_id
                and timedelta(0) < item.measured_at - prior.measured_at <= POLICY.recheck_window
            )
            findings.append(
                GateResult(
                    "critical" if confirmed else "remeasure_now",
                    sources=(prior.source_id, item.source_id) if confirmed else (item.source_id,),
                    metrics=(item.kind,),
                    measured_at=item.measured_at,
                )
            )
        if self.new_sources is not None:
            findings = [entry for entry in findings if entry.sources[-1] in self.new_sources]
        if not findings:
            return None
        top = max(findings, key=lambda item: (SAFETY_PRIORITY[item.reason], item.measured_at))
        return top

    def evaluate(self, row: ScoredMinute) -> GateResult:
        p = row.point
        if self.window:
            last = self.window[-1].point
            if (last.user_id, last.is_demo, last.consent_scope) != (
                p.user_id,
                p.is_demo,
                p.consent_scope,
            ):
                raise ValueError("mixed gate streams")
            if p.ts <= last.ts:
                raise ValueError("expected one ordered record per minute")
            if p.ts - last.ts != MINUTE or last.activity != p.activity:
                self.window.clear()
        self.window.append(row)
        safety = self.check_safety(p)
        if safety is not None:
            return safety
        if not p.valid:
            return GateResult("signal_insufficient")
        if p.activity != ActivityState.rest:
            return GateResult(p.activity.value)
        if self.cooldown_until:
            if p.ts + MINUTE >= self.cooldown_until:
                self.cooldown_until = None
            elif row.d2 is not None and row.d2 < 0.50:
                self.cooldown_until = None
                self.window.clear()
                self.window.append(row)
            else:
                return GateResult("cooldown", cooldown_until=self.cooldown_until)

        def ratio(size: int) -> float | None:
            if len(self.window) < size:
                return None
            rows = list(self.window)[-size:]
            if sum(r.point.valid and r.point.hr is not None for r in rows) < 0.8 * size:
                return None
            if fmean(r.point.quality for r in rows) < 0.5:
                return None
            return sum(r.breach for r in rows) / size

        acute, sustained = ratio(5), ratio(15)
        if (acute is None and sustained is None) or p.hr is None:
            return GateResult("signal_insufficient")
        reason = "normal"
        if sustained is not None and sustained >= 0.70:
            reason = "sustained_stress"
        elif acute is not None and acute >= 0.80:
            reason = "acute_stress"
        return GateResult(reason, acute or 0.0, sustained or 0.0)
