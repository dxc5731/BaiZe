"""Persist scoped context references and wearable continuity breaks."""

import sqlalchemy as sa
from alembic import op

revision = "c1831e609af4"
down_revision = "b7420ac832fe"


def upgrade() -> None:
    op.add_column("health_facts", sa.Column("worn", sa.Boolean(), nullable=True))
    op.create_table(
        "health_context_references",
        sa.Column(
            "fact_id",
            sa.String(36),
            sa.ForeignKey("health_facts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("device_id", sa.String(64), primary_key=True),
    )
    op.create_table(
        "health_continuity_breaks",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("consent_scope", sa.String(24), primary_key=True),
        sa.Column("is_demo", sa.Boolean(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("health_context_references")
    op.drop_table("health_continuity_breaks")
    op.drop_column("health_facts", "worn")
