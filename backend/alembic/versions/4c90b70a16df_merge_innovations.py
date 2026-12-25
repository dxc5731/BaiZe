"""Join the health and THEANINE branches and add derived photo records."""
import sqlalchemy as sa
from alembic import op

revision = "4c90b70a16df"
down_revision = ("b4c9e2f8a1d3", "c1831e609af4")
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("messages", sa.Column("memory_excluded", sa.Boolean(), nullable=False,
                                      server_default=sa.false()))
    op.create_table(
        "photo_records",
        sa.Column("upload_id", sa.String(36), sa.ForeignKey("uploaded_files.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("analysis", sa.JSON(), nullable=False),
        sa.Column("diary_refs", sa.JSON(), nullable=False),
    )
    op.create_index("ix_photo_records_user_id", "photo_records", ["user_id"])


def downgrade():
    op.drop_table("photo_records")
    op.drop_column("messages", "memory_excluded")

