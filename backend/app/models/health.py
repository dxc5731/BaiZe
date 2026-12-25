from datetime import UTC, date, datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class HealthTimestamp(sa.TypeDecorator):
    """SQLite strips offsets. Store UTC so a round trip preserves the instant."""

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("health timestamps require a timezone")
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class HealthScope(TimestampMixin):
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id"))
    is_demo: Mapped[bool] = mapped_column(default=False)
    consent_scope: Mapped[str] = mapped_column(sa.String(24), default="local_only")


class PhysioSegment(HealthScope, Base):
    __tablename__ = "physio_segments"
    __table_args__ = (
        sa.Index(
            "ix_segment_history",
            "user_id",
            "is_demo",
            "rhythm_slot",
            "activity_state",
            "local_date",
        ),
        sa.CheckConstraint(
            "end_ts > start_ts AND sample_count > 0 AND deviation_tier BETWEEN -2 AND 2"
        ),
    )
    segment_id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    device_id: Mapped[str] = mapped_column(sa.String(64), server_default="watch")
    local_date: Mapped[date]
    rhythm_slot: Mapped[str] = mapped_column(sa.String(32))
    start_ts: Mapped[datetime] = mapped_column(HealthTimestamp())
    end_ts: Mapped[datetime] = mapped_column(HealthTimestamp())
    activity_state: Mapped[str] = mapped_column(sa.String(24))
    hr_median: Mapped[float | None]
    hr_max: Mapped[float | None]
    rmssd_median: Mapped[float | None]
    stress_median: Mapped[float | None]
    spo2_min: Mapped[float | None]
    contribution_backed: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    steps_sum: Mapped[int | None]
    deviation_tier: Mapped[int | None]
    z_hr: Mapped[float | None]
    z_hrv: Mapped[float | None]
    breach_minutes: Mapped[int]
    sample_count: Mapped[int]
    signal_quality_avg: Mapped[float]
    source: Mapped[str] = mapped_column(sa.String(32))


class PhysioDailySummary(HealthScope, Base):
    __tablename__ = "physio_daily_summaries"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "is_demo", "local_date", name="uq_health_day"),
    )
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=lambda: str(uuid4()))
    local_date: Mapped[date]
    sleep_min: Mapped[int | None]
    wake_at: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    bedtime: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    deep_min: Mapped[int | None]
    rem_min: Mapped[int | None]
    efficiency: Mapped[float | None]
    rolling_debt_min: Mapped[float | None]
    observed_days_3d: Mapped[int] = mapped_column(server_default="0", default=0)
    observed_days_7d: Mapped[int] = mapped_column(server_default="0", default=0)
    avg_sleep_3d_min: Mapped[float | None]
    avg_sleep_7d_min: Mapped[float | None]
    consecutive_short_days: Mapped[int | None]
    bedtime_sd_min: Mapped[float | None]
    social_jetlag_h: Mapped[float | None]
    body_trend: Mapped[dict | None] = mapped_column(sa.JSON())


class PhysioBaseline(HealthScope, Base):
    __tablename__ = "physio_baselines"
    __table_args__ = (
        sa.UniqueConstraint(
            "user_id",
            "is_demo",
            "metric_type",
            "rhythm_slot",
            "is_weekend",
            name="uq_baseline_slot",
        ),
    )
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=lambda: str(uuid4()))
    metric_type: Mapped[str] = mapped_column(sa.String(32))
    rhythm_slot: Mapped[str] = mapped_column(sa.String(32))
    is_weekend: Mapped[bool]
    median_val: Mapped[float | None]
    mad_val: Mapped[float | None]
    ewma_val: Mapped[float | None]
    sample_days: Mapped[int]
    is_cold_start: Mapped[bool]


class BodyMeasurement(HealthScope, Base):
    __tablename__ = "body_measurements"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "is_demo", "measured_at", name="uq_body_time"),
    )
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True, default=lambda: str(uuid4()))
    measured_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    weight_kg: Mapped[float]
    height_cm: Mapped[float | None]
    body_fat_pct: Mapped[float | None]
    bmi: Mapped[float | None]


class WatchContribution(HealthScope, Base):
    """Latest normalized contribution for each source observation and metric."""

    __tablename__ = "watch_contributions"
    __table_args__ = (
        sa.Index(
            "ix_watch_stream_time",
            "user_id",
            "is_demo",
            "consent_scope",
            "device_id",
            "measured_at",
        ),
    )
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(sa.String(64))
    source_id: Mapped[str] = mapped_column(sa.String(256))
    revision: Mapped[int]
    measured_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    received_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    contribution: Mapped[dict] = mapped_column(sa.JSON())
    event_id: Mapped[str | None] = mapped_column(sa.String(64))


class HealthRevocation(Base):
    __tablename__ = "health_revocations"
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id"), primary_key=True)
    is_demo: Mapped[bool] = mapped_column(primary_key=True)
    consent_scope: Mapped[str] = mapped_column(sa.String(24), primary_key=True)
    revoked_at: Mapped[datetime] = mapped_column(HealthTimestamp())


class HealthFact(HealthScope, Base):
    __tablename__ = "health_facts"
    __table_args__ = (
        sa.Index(
            "ix_health_fact_scope_time",
            "user_id",
            "is_demo",
            "consent_scope",
            "device_id",
            "measured_at",
        ),
    )
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(sa.String(64))
    source_event_id: Mapped[str] = mapped_column(sa.String(200))
    metric: Mapped[str] = mapped_column(sa.String(24))
    worn: Mapped[bool | None]
    revision: Mapped[int]
    measured_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    received_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    value: Mapped[float | None]
    status: Mapped[str] = mapped_column(sa.String(24))
    reason: Mapped[str] = mapped_column(sa.String(80))
    activity: Mapped[str] = mapped_column(sa.String(16))


class HealthContextReference(Base):
    """A scoped phone context refers to the original observation, never a second sample."""

    __tablename__ = "health_context_references"
    fact_id: Mapped[str] = mapped_column(
        sa.ForeignKey("health_facts.id", ondelete="CASCADE"), primary_key=True
    )
    device_id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)


class HealthContinuityBreak(Base):
    __tablename__ = "health_continuity_breaks"
    user_id: Mapped[str] = mapped_column(sa.ForeignKey("users.id"), primary_key=True)
    device_id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    consent_scope: Mapped[str] = mapped_column(sa.String(24), primary_key=True)
    is_demo: Mapped[bool] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(HealthTimestamp())
