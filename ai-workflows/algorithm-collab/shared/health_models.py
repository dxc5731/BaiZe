"""Wearable input and aggregates. Calendar features use China Standard Time."""

from datetime import date, datetime, timedelta, timezone
from enum import Enum, IntEnum
from math import isfinite
from typing import Annotated, ClassVar, Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from shared.models import ConsentScope, Source

LOCAL = timezone(timedelta(hours=8))
Ratio = Annotated[float, Field(ge=0, le=1)]


class MetricType(str, Enum):
    heart_rate = "heart_rate"
    resting_hr = "resting_hr"
    rmssd = "rmssd"
    spo2 = "spo2"
    stress_index = "stress_index"
    steps = "steps"
    sleep_summary = "sleep_summary"
    weight_kg = "weight_kg"
    body_fat_pct = "body_fat_pct"
    bmi = "bmi"


class ActivityState(str, Enum):
    rest = "rest"
    exercise = "exercise"
    epoc_recovery = "epoc_recovery"
    sleep = "sleep"
    unknown = "unknown"


class RhythmSlot(str, Enum):
    morning_06_09 = "morning_06_09"
    forenoon_09_12 = "forenoon_09_12"
    noon_12_14 = "noon_12_14"
    afternoon_14_18 = "afternoon_14_18"
    evening_18_23 = "evening_18_23"
    latenight_23_06 = "latenight_23_06"


class DeviationTier(IntEnum):
    SIGNIFICANT_LOW = -2
    MILD_LOW = -1
    BASELINE_NORMAL = 0
    MILD_HIGH = 1
    SIGNIFICANT_HIGH = 2


class ScopedRecord(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    user_id: str = Field(min_length=1)
    is_demo: bool = False
    consent_scope: ConsentScope = ConsentScope.local_only


class HealthMetricSample(ScopedRecord):
    sample_id: str = Field(min_length=1)
    device_id: str = Field(min_length=1)
    metric_type: MetricType
    measured_at: AwareDatetime
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    value: float = Field(ge=0)
    extra: dict = Field(default_factory=dict)
    source: Source = Source.watch
    signal_quality: Ratio | None = None
    confidence: Ratio = 1.0

    @model_validator(mode="after")
    def valid_range(self):
        if self.window_start and self.window_end and self.window_start > self.window_end:
            raise ValueError("inverted sampling window")
        if (
            self.metric_type in (MetricType.spo2, MetricType.body_fat_pct, MetricType.stress_index)
            and self.value > 100
        ):
            raise ValueError("percentage exceeds 100")
        return self


class PhysioSegmentRecord(ScopedRecord):
    segment_id: str
    local_date: date
    rhythm_slot: RhythmSlot
    start_ts: AwareDatetime
    end_ts: AwareDatetime
    activity_state: ActivityState
    hr_median: float | None = None
    hr_max: float | None = None
    rmssd_median: float | None = None
    stress_median: float | None = None
    spo2_min: float | None = None
    steps_sum: int | None = None
    deviation_tier: DeviationTier | None = None
    z_hr: float | None = None
    z_hrv: float | None = None
    breach_minutes: int = 0
    sample_count: int = Field(gt=0)
    signal_quality_avg: Ratio
    source: Source = Source.watch


class PersonalSlotBaseline(ScopedRecord):
    metric_type: MetricType
    rhythm_slot: RhythmSlot
    is_weekend: bool
    median_val: float | None
    mad_val: float | None = Field(ge=0)
    ewma_val: float | None
    sample_days: int = Field(ge=0)
    is_cold_start: bool
    updated_at: AwareDatetime


class SleepDebtSummary(ScopedRecord):
    local_date: date
    sleep_min: int = Field(ge=0, le=1440)
    deep_min: int | None = None
    rem_min: int | None = None
    efficiency: float | None = Field(default=None, ge=0, le=100)
    rolling_debt_min: float
    observed_days_3d: int = 0
    observed_days_7d: int = 0
    avg_sleep_3d_min: float | None
    avg_sleep_7d_min: float | None
    consecutive_short_days: int
    bedtime_sd_min: float | None = None
    social_jetlag_h: float | None = None


class BodyMeasurementRecord(ScopedRecord):
    measured_at: AwareDatetime
    weight_kg: float = Field(gt=0)
    height_cm: float | None = None
    body_fat_pct: float | None = Field(default=None, ge=0, le=100)
    bmi: float | None = None

    @model_validator(mode="after")
    def compute_bmi(self):
        self.bmi = None
        if self.height_cm is None or not 30 <= self.height_cm <= 300:
            self.height_cm = None
            return self
        value = self.weight_kg / (self.height_cm / 100) ** 2
        if isfinite(value):
            self.bmi = round(value, 1)
        return self


class BodyTrendSummary(BodyMeasurementRecord):
    observed_days_14d: int = 0
    measurement_count_14d: int
    delta_14d_kg: float | None
    slope_kg_per_week: float | None
    trend: Literal["rising", "falling", "stable"] | None


class HealthDataProvider(Protocol):
    def fetch(self, user_id: str, start: datetime, end: datetime) -> list[HealthMetricSample]:
        """Read a half-open interval [start, end)."""
        ...


class OppoHealthSdkProviderStub:
    """待接入 OPPO 健康服务真机 SDK。按测量时间、设备、指标、单位与质量映射。"""

    units: ClassVar[dict[str, str]] = {
        "heart_rate": "bpm",
        "resting_hr": "bpm",
        "rmssd": "ms",
        "spo2": "%",
        "steps": "count",
        "sleep_summary": "min",
        "stress_index": "index",
        "weight_kg": "kg",
        "body_fat_pct": "%",
        "bmi": "kg/m2",
    }

    def fetch(self, user_id: str, start: datetime, end: datetime) -> list[HealthMetricSample]:
        raise NotImplementedError("OPPO 健康服务真机 SDK 待接入")
