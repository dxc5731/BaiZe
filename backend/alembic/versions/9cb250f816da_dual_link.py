"""Scope supporting records and retain real sleep and breathing times."""

import sqlalchemy as sa
from alembic import op

revision = "9cb250f816da"
down_revision = "7f7470753a0b"


def upgrade():
    for table in ("memories", "stars", "action_feedbacks", "messages", "reports"):
        op.add_column(
            table, sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    op.add_column("intervention_events", sa.Column("duration_sec", sa.Integer()))
    op.add_column(
        "physio_segments",
        sa.Column("device_id", sa.String(64), nullable=False, server_default="watch"),
    )
    for column in ("wake_at", "bedtime"):
        op.add_column("physio_daily_summaries", sa.Column(column, sa.DateTime(timezone=True)))


def downgrade():
    for column in ("wake_at", "bedtime"):
        op.drop_column("physio_daily_summaries", column)
    op.drop_column("intervention_events", "duration_sec")
    op.drop_column("physio_segments", "device_id")
    for table in ("memories", "stars", "action_feedbacks", "messages", "reports"):
        op.drop_column(table, "is_demo")
