"""health_funnel_and_interventions

Revision ID: 7f7470753a0b
Revises: a7c4e1f9b2d6
Create Date: 2026-12-19 15:07:39.722153

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7f7470753a0b"
down_revision: str | None = "a7c4e1f9b2d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "body_measurements",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("weight_kg", sa.Float(), nullable=False),
        sa.Column("height_cm", sa.Float(), nullable=False),
        sa.Column("body_fat_pct", sa.Float(), nullable=True),
        sa.Column("bmi", sa.Float(), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "is_demo", "measured_at", name="uq_body_time"),
    )
    op.create_table(
        "evidence_ledger",
        sa.Column("evidence_id", sa.String(length=160), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("modality", sa.String(length=32), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("dimension", sa.String(length=16), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column("value", sa.JSON(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("signal_quality", sa.Float(), nullable=True),
        sa.Column("window_sec", sa.Integer(), nullable=True),
        sa.Column("ref", sa.Text(), nullable=True),
        sa.Column("producer", sa.String(length=16), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("evidence_id"),
        sa.UniqueConstraint("user_id", "is_demo", "evidence_id", name="uq_evidence_owner"),
    )
    op.create_index(
        "ix_evidence_lookup",
        "evidence_ledger",
        ["user_id", "is_demo", "status", "ts"],
        unique=False,
    )
    op.create_table(
        "physio_baselines",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("metric_type", sa.String(length=32), nullable=False),
        sa.Column("rhythm_slot", sa.String(length=32), nullable=False),
        sa.Column("is_weekend", sa.Boolean(), nullable=False),
        sa.Column("median_val", sa.Float(), nullable=False),
        sa.Column("mad_val", sa.Float(), nullable=False),
        sa.Column("ewma_val", sa.Float(), nullable=False),
        sa.Column("sample_days", sa.Integer(), nullable=False),
        sa.Column("is_cold_start", sa.Boolean(), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "is_demo",
            "metric_type",
            "rhythm_slot",
            "is_weekend",
            name="uq_baseline_slot",
        ),
    )
    op.create_table(
        "physio_daily_summaries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("sleep_min", sa.Integer(), nullable=True),
        sa.Column("deep_min", sa.Integer(), nullable=True),
        sa.Column("rem_min", sa.Integer(), nullable=True),
        sa.Column("efficiency", sa.Float(), nullable=True),
        sa.Column("rolling_debt_min", sa.Float(), nullable=True),
        sa.Column("avg_sleep_3d_min", sa.Float(), nullable=True),
        sa.Column("avg_sleep_7d_min", sa.Float(), nullable=True),
        sa.Column("consecutive_short_days", sa.Integer(), nullable=True),
        sa.Column("bedtime_sd_min", sa.Float(), nullable=True),
        sa.Column("social_jetlag_h", sa.Float(), nullable=True),
        sa.Column("body_trend", sa.JSON(), nullable=True),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "is_demo", "local_date", name="uq_health_day"),
    )
    op.create_table(
        "physio_segments",
        sa.Column("segment_id", sa.String(length=64), nullable=False),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("rhythm_slot", sa.String(length=32), nullable=False),
        sa.Column("start_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activity_state", sa.String(length=24), nullable=False),
        sa.Column("hr_median", sa.Float(), nullable=True),
        sa.Column("hr_max", sa.Float(), nullable=True),
        sa.Column("rmssd_median", sa.Float(), nullable=True),
        sa.Column("stress_median", sa.Float(), nullable=True),
        sa.Column("spo2_min", sa.Float(), nullable=True),
        sa.Column("steps_sum", sa.Integer(), nullable=False),
        sa.Column("deviation_tier", sa.Integer(), nullable=False),
        sa.Column("z_hr", sa.Float(), nullable=True),
        sa.Column("z_hrv", sa.Float(), nullable=True),
        sa.Column("breach_minutes", sa.Integer(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("signal_quality_avg", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "end_ts > start_ts AND sample_count > 0 AND deviation_tier BETWEEN -2 AND 2"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("segment_id"),
    )
    op.create_index(
        "ix_segment_history",
        "physio_segments",
        ["user_id", "is_demo", "rhythm_slot", "activity_state", "local_date"],
        unique=False,
    )
    op.create_table(
        "state_snapshots",
        sa.Column("snapshot_id", sa.String(length=160), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("snapshot_id"),
        sa.UniqueConstraint("user_id", "is_demo", "snapshot_id", name="uq_snapshot_owner"),
    )
    op.create_index(
        "ix_snapshot_expiry", "state_snapshots", ["user_id", "is_demo", "expires_at"], unique=False
    )
    op.create_table(
        "evidence_links",
        sa.Column("parent_evidence_id", sa.String(length=160), nullable=False),
        sa.Column("child_evidence_id", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("parent_evidence_id <> child_evidence_id"),
        sa.ForeignKeyConstraint(
            ["user_id", "is_demo", "child_evidence_id"],
            ["evidence_ledger.user_id", "evidence_ledger.is_demo", "evidence_ledger.evidence_id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "is_demo", "parent_evidence_id"],
            ["evidence_ledger.user_id", "evidence_ledger.is_demo", "evidence_ledger.evidence_id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("parent_evidence_id", "child_evidence_id"),
    )
    op.create_index("ix_evidence_child", "evidence_links", ["child_evidence_id"], unique=False)
    op.create_table(
        "intervention_events",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("route", sa.String(length=48), nullable=False),
        sa.Column("should_popup", sa.Boolean(), nullable=False),
        sa.Column("suppression_reason", sa.String(length=64), nullable=True),
        sa.Column("popup_payload", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("action_card_code", sa.String(length=64), nullable=True),
        sa.Column("recommended_audio_id", sa.String(length=128), nullable=True),
        sa.Column("matched_memory_ids", sa.JSON(), nullable=False),
        sa.Column("competence_evidence_ids", sa.JSON(), nullable=False),
        sa.Column("trigger_evidence_ids", sa.JSON(), nullable=False),
        sa.Column("snapshot_id", sa.String(length=160), nullable=True),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("transitions", sa.JSON(), nullable=False),
        sa.Column("pre_hr_bpm", sa.Float(), nullable=True),
        sa.Column("post_hr_bpm", sa.Float(), nullable=True),
        sa.Column("hr_delta_bpm", sa.Float(), nullable=True),
        sa.Column("feedback", sa.String(length=24), nullable=True),
        sa.Column("weight_delta", sa.Float(), nullable=True),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "hr_delta_bpm IS NULL OR (pre_hr_bpm IS NOT NULL AND post_hr_bpm IS NOT NULL AND abs(hr_delta_bpm - (pre_hr_bpm - post_hr_bpm)) < 0.0001)"
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "is_demo", "snapshot_id"],
            ["state_snapshots.user_id", "state_snapshots.is_demo", "state_snapshots.snapshot_id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("decision_id"),
    )
    op.create_index(
        "ix_event_time", "intervention_events", ["user_id", "is_demo", "evaluated_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_event_time", table_name="intervention_events")
    op.drop_table("intervention_events")
    op.drop_index("ix_evidence_child", table_name="evidence_links")
    op.drop_table("evidence_links")
    op.drop_index("ix_snapshot_expiry", table_name="state_snapshots")
    op.drop_table("state_snapshots")
    op.drop_index("ix_segment_history", table_name="physio_segments")
    op.drop_table("physio_segments")
    op.drop_table("physio_daily_summaries")
    op.drop_table("physio_baselines")
    op.drop_index("ix_evidence_lookup", table_name="evidence_ledger")
    op.drop_table("evidence_ledger")
    op.drop_table("body_measurements")
