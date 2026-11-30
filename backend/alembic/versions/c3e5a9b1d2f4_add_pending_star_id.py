"""add pending star id for cross-device continuation

Revision ID: c3e5a9b1d2f4
Revises: 05d3537045d9
Create Date: 2026-11-30 23:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3e5a9b1d2f4'
down_revision: Union[str, None] = '05d3537045d9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'user_configs',
        sa.Column('pending_star_id', sa.String(length=36), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('user_configs', 'pending_star_id')
