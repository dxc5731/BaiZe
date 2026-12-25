from dataclasses import replace
from datetime import datetime, timedelta
from statistics import median

import pytest
from health_kernel.anomaly_gate import AnomalyGate, score_minute
from health_kernel.baseline import compute_baseline, deviation_tier, robust_z
from health_kernel.body_trend import body_trend
from health_kernel.evidence_builder import segment_evidence
from health_kernel.quality import MINUTE, ActivityTracker, Minute, minute_stream
from health_kernel.segmentation import segment_minutes
from health_kernel.sleep_metrics import circular_sd_min, summarize_sleep
from kernel_a.signals import extract_signal
from shared.health_models import (
    LOCAL,
    ActivityState,
    BodyMeasurementRecord,
    HealthMetricSample,
    MetricType,
)

AT = datetime(2026, 12, 14, 8, tzinfo=LOCAL)
POINT = Minute(AT, "u", False, 114, 19)
SCOPE = {"user_id": "u", "is_demo": False}
HR, HRV = [
    compute_baseline([], **SCOPE, metric_type=m, at=AT).model_copy(
        update={
            "median_val": 65 if m == MetricType.heart_rate else 45,
            "mad_val": 4 if m == MetricType.heart_rate else 8,
            "sample_days": 7,
            "is_cold_start": False,
        }
    )
    for m in (MetricType.heart_rate, MetricType.rmssd)
]


def scored(i=0, **values):
    return score_minute(replace(POINT, ts=AT + MINUTE * i, **values), HR, HRV)


def test_stream_quality_and_epoc():
    sample = HealthMetricSample(
        signal_quality=1,
        sample_id="1",
        user_id="u",
        device_id="d",
        metric_type="heart_rate",
        measured_at=AT,
        value=110,
    )
    duplicate = sample.model_copy(update={"sample_id": "2"})
    (point,) = minute_stream([sample, sample, duplicate], expected_per_minute=2)
    assert not point.valid and point.sample_count == 1
    weak = duplicate.model_copy(update={"signal_quality": 0.49})
    assert not next(minute_stream([weak])).valid
    gate = AnomalyGate()
    assert gate.evaluate(scored(quality=0.49)).reason == "signal_insufficient"
    tracker = ActivityTracker()
    assert tracker.classify(AT, 119) == ActivityState.rest
    assert tracker.classify(AT, 120) == ActivityState.exercise
    assert tracker.classify(AT, 0, sleeping=True) == ActivityState.sleep
    for i in range(1, 21):
        state = tracker.classify(AT + i * MINUTE, 0)
        assert state == ActivityState.epoc_recovery
        assert gate.evaluate(scored(i, activity=state, hr=155)).reason == "epoc_recovery"
    assert tracker.classify(AT + 21 * MINUTE, 0) == ActivityState.rest


def test_change_points():
    for duration, count in ((9, 1), (10, 3)):
        rows = [scored(i, hr=73 if 4 <= i < 4 + duration else 65) for i in range(18)]
        assert len(segment_minutes(rows)) == count
    rows = [
        scored(0, hr=65),
        scored(1),
        scored(2, activity=ActivityState.exercise),
        scored(3, hr=65),
    ]
    assert len(segment_minutes(rows)) == 4
    assert len(segment_minutes([scored(0), scored(5)])) == 2


def test_isolated_daily_robust_baseline_and_injection():
    template = segment_minutes([scored()])[0]
    days = [11, 10, 7, 6, 5, 4, 3]
    values = [68, 69, 70, 71, 72, 73, 110]
    history = [
        template.model_copy(
            update={
                "local_date": (AT - timedelta(days=d)).date(),
                "end_ts": AT - timedelta(days=d),
                "hr_median": v,
            }
        )
        for d, v in zip(days, values)
    ]
    for extra in (
        {"is_demo": True},
        {"user_id": "other"},
        {"activity_state": ActivityState.exercise},
        {"local_date": (AT - timedelta(days=1)).date()},
    ):
        history.append(history[0].model_copy(update={"hr_median": 170, **extra}))
    base = compute_baseline(reversed(history), **SCOPE, metric_type=MetricType.heart_rate, at=AT)
    assert (base.sample_days, base.median_val, base.mad_val) == (7, median(values), 2)
    ewma = values[0]
    for v in values[1:]:
        ewma = 0.8 * ewma + 0.2 * v
    assert base.ewma_val == pytest.approx(ewma)
    assert not base.is_cold_start
    cold = compute_baseline(history[:1], **SCOPE, metric_type=MetricType.heart_rate, at=AT)
    assert cold.is_cold_start and cold.median_val is None and robust_z(70, cold) is None
    assert robust_z(71 + 2 * 1.4826, base) == pytest.approx(1)
    assert robust_z(37, HRV) == pytest.approx(1 / 1.4826)
    assert [deviation_tier(z) for z in (-2, -1.2, 0, 1.2, 2)] == [-2, -1, 0, 1, 2]
    evidence = segment_evidence(template, base)
    assert extract_signal(evidence).components["hr_load"] == pytest.approx((114 - 71) / 55)
    evidence.value = {"hr": 114}
    assert extract_signal(evidence).scalar == pytest.approx((114 - 65) / 55)


def test_duty_cycle_and_hysteresis():
    gate = AnomalyGate()
    for i in range(5):
        result = gate.evaluate(scored(i, rmssd=45 if i == 0 else 19))
    assert result.reason == "acute_stress" and result.acute_ratio == 0.8
    gate.mark_popup(AT + 5 * MINUTE)
    assert gate.evaluate(scored(5)).reason == "cooldown"
    assert gate.evaluate(scored(6, hr=70)).reason != "cooldown"
    for i in range(7, 11):
        result = gate.evaluate(scored(i, rmssd=None))
    assert result.triggered
    gate = AnomalyGate()
    for i in range(15):
        result = gate.evaluate(scored(i, rmssd=45 if i in {1, 5, 10, 12} else 18))
    assert result.reason == "sustained_stress" and result.sustained_ratio == pytest.approx(11 / 15)
    assert result.acute_ratio == 0.6
    assert gate.evaluate(scored(16)).reason == "signal_insufficient"
    for i in range(17, 22):
        result = gate.evaluate(scored(i, rmssd=45))
    assert not result.triggered


def test_cooldown_expiry_and_safety_bypass():
    gate = AnomalyGate()
    gate.mark_popup(AT - 85 * MINUTE)
    for i in range(4):
        assert gate.evaluate(scored(i)).reason == "cooldown"
    assert gate.evaluate(scored(4)).triggered
    gate.mark_popup(AT + 5 * MINUTE)
    assert gate.evaluate(scored(5, hr=150)).reason == "remeasure_now"
    assert gate.evaluate(scored(6, hr=150)).reason == "critical"


def test_circular_sleep_debt_recovery_and_calendar():
    assert circular_sd_min([1430, 10]) == pytest.approx(10, abs=0.01)

    def sample(i, duration):
        at = AT + timedelta(days=i)
        return HealthMetricSample(
            signal_quality=1,
            sample_id=str(i),
            device_id="d",
            user_id="u",
            metric_type="sleep_summary",
            measured_at=at,
            window_start=at - duration * MINUTE,
            window_end=at,
            value=duration,
        )

    records = [sample(-3, 300), sample(-3, 300), sample(-2, 510), sample(0, 290), sample(1, 270)]
    rows = summarize_sleep(records, **SCOPE, as_of=AT)
    assert len(rows) == 3
    assert rows[1].rolling_debt_min == pytest.approx(0.85 * 150 - 60)
    assert rows[1].social_jetlag_h == pytest.approx(1.75)
    assert (
        rows[2].avg_sleep_3d_min is None
        and rows[2].observed_days_3d == 2
        and rows[2].consecutive_short_days == 1
    )
    assert rows[2].avg_sleep_7d_min is None and rows[2].observed_days_7d == 3


def test_sparse_body_trend():
    records = [
        BodyMeasurementRecord(
            **SCOPE, measured_at=AT - timedelta(days=i), height_cm=180, weight_kg=78 - i * 0.1
        )
        for i in (18, 13, 9, 0, -1)
    ]
    trend = body_trend(records, **SCOPE, as_of=AT)
    assert trend.measured_at == AT and trend.bmi == 24.1 and trend.measurement_count_14d == 3
    assert trend.slope_kg_per_week == 0.7 and trend.delta_14d_kg == 1.3 and trend.trend == "rising"
    assert body_trend(records[:3], **SCOPE, as_of=AT).trend is None
    assert body_trend(records, user_id="u", is_demo=True, as_of=AT) is None
