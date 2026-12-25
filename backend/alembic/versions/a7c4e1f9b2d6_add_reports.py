"""add reports table

Revision ID: a7c4e1f9b2d6
Revises: f3a7c2d8e9b1
Create Date: 2026-12-04 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a7c4e1f9b2d6'
down_revision: Union[str, None] = 'f3a7c2d8e9b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSON_VARIANT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    op.create_table(
        'reports',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('style', sa.String(length=32), nullable=False),
        sa.Column('period_start', sa.Date(), nullable=False),
        sa.Column('period_end', sa.Date(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('markdown_report', sa.Text(), nullable=False),
        sa.Column('medical_data', JSON_VARIANT, nullable=True),
        sa.Column('guofeng_data', JSON_VARIANT, nullable=True),
        sa.Column('validation', JSON_VARIANT, nullable=True),
        sa.Column('error_code', sa.String(length=32), nullable=True),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_reports_user_id', 'reports', ['user_id'])
    op.create_index('ix_reports_style', 'reports', ['style'])
    op.create_index('ix_reports_period_start', 'reports', ['period_start'])
    op.create_index('ix_reports_period_end', 'reports', ['period_end'])


def downgrade() -> None:
    op.drop_index('ix_reports_period_end', table_name='reports')
    op.drop_index('ix_reports_period_start', table_name='reports')
    op.drop_index('ix_reports_style', table_name='reports')
    op.drop_index('ix_reports_user_id', table_name='reports')
    op.drop_table('reports')
