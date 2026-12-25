"""Persist observation revisions and real-time action deadlines."""

import sqlalchemy as sa
from alembic import op

revision = "a31b02e118f1"
down_revision = "9cb250f816da"


def segment_batch():
    # SQLite batch reflection drops anonymous CHECK constraints on rebuild.
    additions = ()
    if op.get_bind().dialect.name == "sqlite":
        checks = sa.inspect(op.get_bind()).get_check_constraints("physio_segments")
        if not any(c["name"] == "ck_physio_segment_values" for c in checks):
            additions = (
                sa.CheckConstraint(
                    "end_ts > start_ts AND sample_count > 0 AND deviation_tier BETWEEN -2 AND 2",
                    name="ck_physio_segment_values",
                ),
            )
    return op.batch_alter_table("physio_segments", table_args=additions)


def upgrade() -> None:
    for name in ("measured_at", "received_at", "as_of", "valid_until"):
        op.add_column("intervention_events", sa.Column(name, sa.DateTime(timezone=True)))
    with segment_batch() as batch:
        batch.alter_column("steps_sum", existing_type=sa.Integer(), nullable=True)
    with op.batch_alter_table("body_measurements") as batch:
        for name in ("height_cm", "bmi"):
            batch.alter_column(name, existing_type=sa.Float(), nullable=True)
    op.add_column(
        "physio_segments",
        sa.Column("contribution_backed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "watch_contributions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("consent_scope", sa.String(24), nullable=False),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(256), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("contribution", sa.JSON(), nullable=False),
        sa.Column("event_id", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_watch_stream_time",
        "watch_contributions",
        ["user_id", "is_demo", "consent_scope", "device_id", "measured_at"],
    )


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(
        sa.text("select count(*) from body_measurements where bmi is null or height_cm is null")
    ) or db.scalar(sa.text("select count(*) from physio_segments where steps_sum is null")):
        raise RuntimeError(
            "v1 cannot represent unknown BMI or step coverage; export and reconcile before downgrade"
        )
    op.drop_table("watch_contributions")
    op.drop_column("physio_segments", "contribution_backed")
    with segment_batch() as batch:
        batch.alter_column("steps_sum", existing_type=sa.Integer(), nullable=False)
    with op.batch_alter_table("body_measurements") as batch:
        for name in ("height_cm", "bmi"):
            batch.alter_column(name, existing_type=sa.Float(), nullable=False)
    for name in ("measured_at", "received_at", "as_of", "valid_until"):
        op.drop_column("intervention_events", name)
