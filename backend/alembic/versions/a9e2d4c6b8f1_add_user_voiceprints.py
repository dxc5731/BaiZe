"""add user_voiceprints table

Revision ID: a9e2d4c6b8f1
Revises: f3a7c2d8e9b1
Create Date: 2026-12-16 22:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a9e2d4c6b8f1"
down_revision: Union[str, None] = "f3a7c2d8e9b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_voiceprints",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("display_name", sa.String(length=64), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("embedding", sa.JSON(), nullable=False),
        sa.Column("sample_embeddings", sa.JSON(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model_name", sa.String(length=128), nullable=False, server_default="3dspeaker_campplus_zh_16k"),
        sa.Column("owner_threshold", sa.Float(), nullable=False, server_default="0.6"),
        sa.Column("guest_threshold", sa.Float(), nullable=False, server_default="0.42"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("user_voiceprints")
