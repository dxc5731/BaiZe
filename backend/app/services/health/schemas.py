from datetime import datetime, time
from math import isfinite
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from shared.health_models import BodyMeasurementRecord, MetricType
from shared.models import ConsentScope


class Scope(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    is_demo: bool = False
    consent_scope: ConsentScope = ConsentScope.local_only


class Reading(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    measured_at: AwareDatetime = Field(
        validation_alias=AliasChoices("measured_at", "ts", "timestamp")
    )
    hr: float | None = Field(
        None,
        gt=0,
        le=300,
        validation_alias=AliasChoices(
            "hr", "current_hr", "heart_rate_bpm", "heart_rate"
        ),
    )
    rmssd: float | None = Field(
        None, gt=0, le=2000, validation_alias=AliasChoices("rmssd", "rmssd_ms", "hrv")
    )
    spo2: float | None = Field(
        None, gt=0, le=100, validation_alias=AliasChoices("spo2", "spo2_pct")
    )
    stress_index: float | None = Field(None, ge=0, le=100)
    steps: int | None = Field(None, ge=0)
    steps_5m: int | None = Field(None, ge=0)
    activity_state: Literal["sleep", "exercise", "rest", "unknown"] = "unknown"
    exercise: bool = False
    sleep: bool = False
    signal_quality: float | None = Field(None, ge=0, le=1)
    confidence: float = Field(1, ge=0, le=1)
    sample_id: str | None = Field(None, max_length=200)
    source_event_id: str | None = Field(None, min_length=1, max_length=160)
    revision: int = Field(0, ge=0)
    metric_type: MetricType | None = None
    value: float | None = None
    extra: dict = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def expand_metric(cls, data):
        if not isinstance(data, dict) or not data.get("metric_type"):
            return data
        metric = MetricType(data["metric_type"])
        name = {"heart_rate": "hr", "resting_hr": "hr"}.get(metric, metric.value)
        if (
            name not in {"hr", "spo2", "rmssd", "stress_index", "steps"}
            or data.get("value") is None
        ):
            raise ValueError("expected a vital metric and value")
        return {**data, name: data["value"]}


class Window(Scope):
    device_id: str = Field("watch", min_length=1, max_length=64)
    samples: list[Reading] = Field(min_length=1, max_length=7200)
    expected_per_minute: int = Field(1, ge=1, le=600)
    allow_awake_latenight_popup: bool = False

    @model_validator(mode="after")
    def check_span(self):
        if not any(
            any(
                getattr(s, key) is not None
                for key in ("hr", "spo2", "rmssd", "steps", "stress_index")
            )
            for s in self.samples
        ):
            raise ValueError("missing measurement")
        return self


def height_in_cm(row: dict[str, Any]) -> float | None:
    value = row.get("height_cm")
    if row.get("height_unit", "cm") != "cm":
        return None
    if isinstance(value, dict):
        if value.get("unit", "cm") != "cm":
            return None
        value = value.get("value")
    if isinstance(value, bool) or value is None:
        return None
    try:
        height = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return height if isfinite(height) and 30 <= height <= 300 else None


class BodyIn(Scope):
    measured_at: AwareDatetime
    weight_kg: float = Field(gt=0, le=1000)
    height_cm: float | None = None
    body_fat_pct: float | None = Field(None, ge=0, le=100)

    @model_validator(mode="before")
    @classmethod
    def normalize_height(cls, data: Any) -> Any:
        if isinstance(data, dict) and "height_cm" in data:
            return {**data, "height_cm": height_in_cm(data)}
        return data

    def record(self, user_id: str) -> BodyMeasurementRecord:
        return BodyMeasurementRecord(user_id=user_id, **self.model_dump())


class SnapshotIn(Scope):
    device_id: str = Field("watch", min_length=1, max_length=64)
    measured_at: AwareDatetime | None = None
    updated_at: str | None = None
    data_source: str = "watch"
    source_event_id: str | None = Field(None, min_length=1, max_length=160)
    revision: int = Field(0, ge=0)
    current_hr: float | None = Field(
        None,
        gt=0,
        le=300,
        validation_alias=AliasChoices("current_hr", "hr", "heart_rate_bpm"),
    )
    resting_hr: float | None = Field(None, gt=0, le=300)
    rmssd: float | None = Field(None, gt=0, le=2000)
    spo2: float | None = Field(
        None, gt=0, le=100, validation_alias=AliasChoices("spo2", "spo2_pct")
    )
    stress_index: float | None = Field(None, ge=0, le=100)
    steps_5m: int | None = Field(None, ge=0)
    activity_state: Literal["sleep", "exercise", "rest", "unknown"] = "unknown"
    signal_quality: float | None = Field(None, ge=0, le=1)
    sleep_hours: float | None = Field(None, ge=0, le=24)
    deep_sleep_hours: float | None = Field(None, ge=0, le=24)
    bedtime: AwareDatetime | None = None
    wake_at: AwareDatetime | None = None
    weight_kg: float | None = Field(None, gt=0, le=1000)
    height_cm: float | None = None
    body_fat_pct: float | None = Field(None, ge=0, le=100)
    allow_awake_latenight_popup: bool = False

    @model_validator(mode="after")
    def normalize(self):
        if self.data_source == "sandbox_demo":
            self.is_demo = True
        if not self.measured_at and self.updated_at:
            if self.is_demo and self.updated_at.startswith("今日 "):
                # Android v1 display text has no original date or offset.
                # Validate the legacy label, but never invent an observation time.
                time.fromisoformat(self.updated_at[3:])
                return self
            self.measured_at = datetime.fromisoformat(self.updated_at)
            if self.measured_at.utcoffset() is None:
                raise ValueError("expected timestamp with timezone offset")
        if (
            self.measured_at is None
            and self.weight_kg is not None
            and self.height_cm is not None
        ):
            raise ValueError("body measurement requires its original timestamp")
        if self.measured_at is None:
            raise ValueError("original measurement timestamp required")
        if self.bedtime and self.bedtime >= (self.wake_at or self.measured_at):
            raise ValueError("invalid sleep range")
        if (
            self.current_hr is None
            and self.spo2 is None
            and self.sleep_hours is None
            and self.weight_kg is None
        ):
            raise ValueError("snapshot needs vitals, sleep or timestamped body data")
        return self


class WatchAction(BaseModel):
    demo_fast_forward: bool = False
    action: Literal[
        "start_breathing",
        "snooze",
        "recent_activity",
        "feeling_tense",
        "remeasure",
        "acknowledge",
        "breathing_completed",
        "complete_breathing",
        "breathing_complete",
        "completed",
    ]
    duration_sec: int | None = None
    pre_hr_bpm: float | None = Field(None, gt=0, le=300)
    post_hr_bpm: float | None = Field(None, gt=0, le=300)
    feedback_result: Literal[
        "helpful", "no_effect", "unwell", "better", "done", "skipped"
    ] = "done"


class StageOptions(BaseModel):
    moment_id: str | None = Field(None, min_length=1, max_length=80)
    allow_awake_latenight_popup: bool = False
    reset: bool = False


class Revoke(BaseModel):
    consent_scope: ConsentScope = ConsentScope.local_only
    is_demo: bool = False


class MomentEventIn(Scope):
    caption: str = Field(
        default="", max_length=500, validation_alias=AliasChoices("caption", "content")
    )
    attachments: list[dict | str] = Field(default_factory=list, max_length=3)
    multimodal: dict = Field(default_factory=dict)
    client_time: AwareDatetime | None = None
    active_user_moment: bool = True
    moment_id: str | None = Field(None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def require_content(self):
        if not self.caption.strip() and not self.attachments and not self.multimodal:
            raise ValueError("请提供配文或图片")
        return self
