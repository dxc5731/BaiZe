"""Nullable personal estimates, coverage and scoped wearable facts."""

import sqlalchemy as sa
from alembic import op

revision = "b7420ac832fe"
down_revision = "a31b02e118f1"


def upgrade():
    op.create_table(
        "health_revocations",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("is_demo", sa.Boolean(), primary_key=True),
        sa.Column("consent_scope", sa.String(24), primary_key=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=False),
    )
    # A deleted health day/segment in v1 denotes a revoked health scope. Preserve
    # the fence even if receipts had already been physically removed by v1.
    op.execute("""insert into health_revocations(user_id,is_demo,consent_scope,revoked_at)
        select user_id,is_demo,consent_scope,max(deleted_at) from (
            select user_id,is_demo,consent_scope,deleted_at from physio_daily_summaries
            union all select user_id,is_demo,consent_scope,deleted_at from body_measurements
            union all select user_id,is_demo,consent_scope,deleted_at from physio_segments
        ) revoked where deleted_at is not null group by user_id,is_demo,consent_scope""")
    op.create_table(
        "health_facts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(24), nullable=False),
        sa.Column("metric", sa.String(24), nullable=False),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("source_event_id", sa.String(200), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("value", sa.Float()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(80), nullable=False),
        sa.Column("activity", sa.String(16), nullable=False),
        *[
            sa.Column(k, sa.DateTime(timezone=True), nullable=k == "deleted_at")
            for k in ("created_at", "updated_at", "deleted_at", "measured_at", "received_at")
        ],
    )
    op.create_index(
        "ix_health_fact_scope_time",
        "health_facts",
        ["user_id", "is_demo", "consent_scope", "device_id", "measured_at"],
    )
    with op.batch_alter_table("physio_baselines") as b:
        for key in ("median_val", "mad_val", "ewma_val"):
            b.alter_column(key, existing_type=sa.Float(), nullable=True)
    op.execute(
        "update physio_baselines set median_val=null,mad_val=null,ewma_val=null where is_cold_start"
    )
    with op.batch_alter_table("physio_segments") as b:
        b.alter_column("deviation_tier", existing_type=sa.Integer(), nullable=True)
    op.execute("update physio_segments set deviation_tier=null where z_hr is null")
    for days in (3, 7):
        op.add_column(
            "physio_daily_summaries",
            sa.Column(f"observed_days_{days}d", sa.Integer(), server_default="0", nullable=False),
        )
    table = sa.table(
        "physio_daily_summaries",
        sa.column("id"),
        sa.column("user_id"),
        sa.column("is_demo"),
        sa.column("consent_scope"),
        sa.column("deleted_at"),
        sa.column("local_date", sa.Date()),
        sa.column("sleep_min"),
        *[sa.column(f"observed_days_{d}d") for d in (3, 7)],
        *[sa.column(f"avg_sleep_{d}d_min") for d in (3, 7)],
    )
    from collections import defaultdict
    from datetime import timedelta

    history = defaultdict(dict)
    db = op.get_bind()
    for row in (
        db.execute(
            sa.select(table)
            .where(table.c.deleted_at.is_(None), table.c.sleep_min.is_not(None))
            .order_by(table.c.local_date)
        )
        .mappings()
        .all()
    ):
        group = history[row["user_id"], row["is_demo"], row["consent_scope"]]
        day = row["local_date"]
        group[day] = row["sleep_min"]
        updates = {}
        for d in (3, 7):
            vals = [
                group[day - timedelta(days=i)] for i in range(d) if day - timedelta(days=i) in group
            ]
            updates[f"observed_days_{d}d"] = len(vals)
            updates[f"avg_sleep_{d}d_min"] = sum(vals) / d if len(vals) == d else None
        db.execute(table.update().where(table.c.id == row["id"]).values(**updates))


def downgrade():
    db = op.get_bind()
    if db.scalar(
        sa.text("select count(*) from physio_segments where deviation_tier is null")
    ) or db.scalar(sa.text("select count(*) from physio_baselines where median_val is null")):
        raise RuntimeError(
            "Earlier schema cannot represent unknown estimates; reconcile before downgrade"
        )
    with op.batch_alter_table("physio_segments") as b:
        b.alter_column("deviation_tier", existing_type=sa.Integer(), nullable=False)
    with op.batch_alter_table("physio_baselines") as b:
        for key in ("median_val", "mad_val", "ewma_val"):
            b.alter_column(key, existing_type=sa.Float(), nullable=False)
    for d in (3, 7):
        op.drop_column("physio_daily_summaries", f"observed_days_{d}d")
    op.drop_table("health_facts")
    op.drop_table("health_revocations")
