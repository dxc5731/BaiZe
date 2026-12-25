"""add theanine memory embedding column and memory_edges table

Revision ID: b4c9e2f8a1d3
Revises: a7c4e1f9b2d6, a9e2d4c6b8f1
Create Date: 2026-12-22 22:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b4c9e2f8a1d3"
down_revision: Union[str, tuple[str, ...], None] = ("a7c4e1f9b2d6", "a9e2d4c6b8f1")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_VARIANT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    mem_cols = {c["name"] for c in inspector.get_columns("memories")}
    if "embedding" not in mem_cols:
        op.add_column("memories", sa.Column("embedding", JSON_VARIANT, nullable=True))

    if "memory_edges" not in set(inspector.get_table_names()):
        op.create_table(
            "memory_edges",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("src_memory_id", sa.String(length=36), nullable=False),
            sa.Column("dst_memory_id", sa.String(length=36), nullable=False),
            sa.Column("relation_type", sa.String(length=24), nullable=False),
            sa.Column("evidence_quote", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["src_memory_id"], ["memories.id"]),
            sa.ForeignKeyConstraint(["dst_memory_id"], ["memories.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("src_memory_id", "dst_memory_id", "relation_type", name="uq_memory_edge_src_dst_rel"),
        )
        op.create_index("ix_memory_edges_user_id", "memory_edges", ["user_id"])
        op.create_index("ix_memory_edges_src_memory_id", "memory_edges", ["src_memory_id"])
        op.create_index("ix_memory_edges_dst_memory_id", "memory_edges", ["dst_memory_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "memory_edges" in set(inspector.get_table_names()):
        op.drop_index("ix_memory_edges_dst_memory_id", table_name="memory_edges")
        op.drop_index("ix_memory_edges_src_memory_id", table_name="memory_edges")
        op.drop_index("ix_memory_edges_user_id", table_name="memory_edges")
        op.drop_table("memory_edges")

    mem_cols = {c["name"] for c in inspector.get_columns("memories")}
    if "embedding" in mem_cols:
        op.drop_column("memories", "embedding")
