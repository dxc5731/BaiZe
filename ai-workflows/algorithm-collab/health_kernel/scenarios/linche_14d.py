"""林澈，研二。完整 14 个自然日的可复现设备流和四个按需评估点。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from random import Random

from health_kernel.anomaly_gate import AnomalyGate, score_minute
from health_kernel.baseline import compute_baseline, rhythm_slot
from health_kernel.body_trend import body_trend
from health_kernel.evidence_builder import body_evidence, sleep_evidence
from health_kernel.quality import MINUTE, minute_stream
from health_kernel.segmentation import segment_minutes
from health_kernel.sleep_metrics import summarize_sleep
from intervention_kernel.habit_matcher import Preparation, parse_habit
from intervention_kernel.outcome import InterventionOutcome
from intervention_kernel.pipeline import Evaluation, evaluate_window
from shared.health_models import (
    LOCAL,
    BodyMeasurementRecord,
    BodyTrendSummary,
    HealthMetricSample,
    MetricType,
    PhysioSegmentRecord,
    SleepDebtSummary,
)

USER = "linche"
START = datetime(2026, 12, 5, tzinfo=LOCAL)
DAY = timedelta(days=1)
CHECKPOINTS = {
    START + 7 * DAY + timedelta(hours=19, minutes=15): "sat_1915_jogging",
    START + 9 * DAY + timedelta(hours=8, minutes=50): "mon_0850_meeting",
    START + 11 * DAY + timedelta(hours=15, minutes=30): "wed_1530_milktea",
    START + 13 * DAY + timedelta(hours=1, minutes=45): "fri_0145_gaming",
}


def demo_calibration(user_id: str) -> list[PhysioSegmentRecord]:
    """Explicit simulated pre-study resting observations, separate from the 14-day replay."""
    records = []
    for days_ago in range(1, 29):
        for hour in (0, 6, 9, 12, 14, 18):
            at = (START - DAY * days_ago).replace(hour=hour)
            offset = (days_ago % 5) - 2
            records.append(
                PhysioSegmentRecord(
                    user_id=user_id,
                    is_demo=True,
                    segment_id=f"demo-cal-{days_ago}-{hour}",
                    local_date=at.date(),
                    rhythm_slot=rhythm_slot(at),
                    start_ts=at,
                    end_ts=at + MINUTE,
                    activity_state="rest",
                    hr_median=66 + 2 * offset,
                    rmssd_median=46 + 4 * offset,
                    sample_count=1,
                    signal_quality_avg=1,
                )
            )
    return records


class LincheProvider:
    def __init__(self, seed: int = 42):
        self.memories = {
            "m-run": "周二四六晚上七点慢跑",
            "m-meet": "每周一早九点组会前会紧张",
            "m-sugar": "体检血糖血脂临界偏高，正在控糖",
        }
        self.preparations = [
            Preparation(
                evidence_id="star-papers",
                source="star",
                ts=START + 6 * DAY + 18 * 60 * MINUTE,
                text="精读完4篇论文",
            ),
            Preparation(
                evidence_id="note-ppt",
                source="note",
                ts=START + 7 * DAY + 15 * 60 * MINUTE,
                text="和师兄对过PPT思路",
            ),
        ]
        self.body = [
            BodyMeasurementRecord(
                user_id=USER,
                is_demo=True,
                measured_at=START + day * DAY + 8 * 60 * MINUTE,
                weight_kg=weight,
                height_cm=178,
                body_fat_pct=22 + i * 0.3,
            )
            for i, (day, weight) in enumerate(zip((0, 4, 8, 11), (76.2, 76.8, 77.4, 78.0)))
        ]
        self.samples = []
        rng = Random(seed)
        for day in range(14):
            date = START + day * DAY
            wake = date + (420 if day >= 10 else 390) * MINUTE
            duration = 288 if day >= 10 else 450
            bedtime = wake - duration * MINUTE
            self._add(
                wake,
                "sleep_summary",
                duration,
                window_start=bedtime,
                window_end=wake,
                extra={
                    "deep_min": round(duration * 0.2),
                    "rem_min": round(duration * 0.22),
                    "efficiency": 90,
                },
            )
            for minute in range(1440):
                ts = date + minute * MINUTE
                sleeping = bedtime <= ts < wake or (day < 9 and minute >= 1380)
                running = ts.weekday() in (1, 3, 5) and 1140 <= minute < 1170
                hr, rmssd = (
                    66 + ((day % 5) - 2) + rng.choice((-0.25, 0, 0.25)),
                    46 + 2 * ((day % 5) - 2) + rng.choice((-0.5, 0, 0.5)),
                )
                if sleeping:
                    hr, rmssd = 56, 55
                elif running:
                    hr, rmssd = 128, 22
                elif ts.weekday() in (1, 3, 5) and 1170 <= minute < 1194:
                    # Gradual recovery while the five-minute step count drains and EPOC ends.
                    elapsed = minute - 1170
                    hr, rmssd = 112 - 2 * elapsed, 23 + elapsed
                elif day == 9 and 526 <= minute < 530:
                    hr, rmssd = 114, 19
                elif day == 9 and minute == 530:
                    hr, rmssd = 82, 33
                elif day == 13 and 90 <= minute < 105:
                    hr, rmssd = 108, 21
                self._add(
                    ts,
                    "heart_rate",
                    hr,
                    extra={
                        "exercise": running,
                        "sleep": sleeping,
                        "activity_state": "sleep"
                        if sleeping
                        else "exercise"
                        if running
                        else "rest",
                    },
                )
                self._add(ts, "rmssd", rmssd)
                if running:
                    self._add(ts, "steps", 145)
        for row in self.body:
            self._add(
                row.measured_at,
                "weight_kg",
                row.weight_kg,
                extra={
                    "height_cm": row.height_cm,
                    "body_fat_pct": row.body_fat_pct,
                    "bmi": row.bmi,
                },
                device_id="demo-scale",
                source="external",
            )
        self.samples.sort(key=lambda s: s.measured_at)

    def _add(self, ts, metric, value, device_id="demo-watch", **kwargs):
        self.samples.append(
            HealthMetricSample(
                user_id=USER,
                is_demo=True,
                device_id=device_id,
                signal_quality=1,
                sample_id=f"lc-{len(self.samples)}",
                metric_type=metric,
                measured_at=ts,
                value=value,
                **kwargs,
            )
        )

    def fetch(self, user_id: str, start: datetime, end: datetime) -> list[HealthMetricSample]:
        return [s for s in self.samples if s.user_id == user_id and start <= s.measured_at < end]


@dataclass
class Scene:
    evaluation: Evaluation
    hr: float
    baseline_hr: float
    baseline_rmssd: float
    sleep: SleepDebtSummary
    body: BodyTrendSummary
    goal: str
    outcome: InterventionOutcome | None = None


@dataclass
class Replay:
    minutes: int
    segments: list[PhysioSegmentRecord]
    scenes: dict[str, Scene]


def replay(seed: int = 42) -> Replay:
    provider = LincheProvider(seed)
    streams = provider.fetch(USER, START, START + 14 * DAY)
    sleep = [s for s in streams if s.metric_type == MetricType.sleep_summary]
    vitals = (
        s
        for s in streams
        if s.metric_type in (MetricType.heart_rate, MetricType.rmssd, MetricType.steps)
    )
    slots = [slot for key, text in provider.memories.items() if (slot := parse_habit(key, text))]
    gate = AnomalyGate()
    segments, current, scenes = [], [], {}
    calibration = demo_calibration(USER)
    last_slot = None
    for count, p in enumerate(minute_stream(vitals), 1):
        key = (p.ts.date(), rhythm_slot(p.ts))
        if key != last_slot:
            segments.extend(segment_minutes(current))
            current = []
            last_slot = key
            hr, hrv = [
                compute_baseline(
                    calibration + segments, user_id=USER, is_demo=True, metric_type=m, at=p.ts
                )
                for m in (MetricType.heart_rate, MetricType.rmssd)
            ]
        row = score_minute(p, hr, hrv)
        current.append(row)
        result = gate.evaluate(row)
        now = p.ts + MINUTE
        if CHECKPOINTS.get(p.ts) == "mon_0850_meeting":
            meeting = scenes[CHECKPOINTS[p.ts]]
            meeting.outcome = InterventionOutcome(
                pre_hr_bpm=meeting.hr, post_hr_bpm=p.hr, feedback="helpful"
            )
        if now not in CHECKPOINTS:
            continue
        summary = summarize_sleep(sleep, user_id=USER, is_demo=True, as_of=now)[-1]
        wake = max(s.measured_at for s in sleep if s.measured_at <= now)
        trend = body_trend(provider.body, user_id=USER, is_demo=True, as_of=now)
        evaluation = evaluate_window(
            gate,
            result,
            hr,
            slots=slots,
            preparations=provider.preparations,
            context=[sleep_evidence(summary, wake), body_evidence(trend)],
        )
        scenes[CHECKPOINTS[now]] = Scene(
            evaluation,
            p.hr,
            hr.median_val,
            hrv.median_val,
            summary,
            trend,
            provider.memories["m-sugar"],
        )
    segments.extend(segment_minutes(current))
    return Replay(count, segments, scenes)
