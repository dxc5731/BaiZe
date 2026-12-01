"""add daily fortune and user recognition samples

Revision ID: b8d5f2a9c4e7
Revises: e4b8c2f1a7d9
Create Date: 2026-12-01 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8d5f2a9c4e7'
down_revision: Union[str, None] = 'e4b8c2f1a7d9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('face_image_url', sa.String(length=255), nullable=True))
    op.add_column('users', sa.Column('voiceprint_url', sa.String(length=255), nullable=True))

    op.create_table(
        'daily_fortunes',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('fortune_date', sa.Date(), nullable=False),
        sa.Column('sign_no', sa.String(length=16), nullable=False),
        sa.Column('sign_title', sa.String(length=64), nullable=False),
        sa.Column('sign_poem', sa.Text(), nullable=False),
        sa.Column('yi', sa.String(length=255), nullable=True),
        sa.Column('ji', sa.String(length=255), nullable=True),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'fortune_date', name='uq_daily_fortune_user_date'),
    )
    op.create_index(
        op.f('ix_daily_fortunes_user_id'), 'daily_fortunes', ['user_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_daily_fortunes_user_id'), table_name='daily_fortunes')
    op.drop_table('daily_fortunes')
    op.drop_column('users', 'voiceprint_url')
    op.drop_column('users', 'face_image_url')
