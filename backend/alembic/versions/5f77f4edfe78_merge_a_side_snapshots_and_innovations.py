"""merge a-side snapshots and innovations

Revision ID: 5f77f4edfe78
Revises: 4c90b70a16df, c9e1d4f2a8b3
Create Date: 2026-12-25 14:24:17.322465

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5f77f4edfe78'
down_revision: Union[str, None] = ('4c90b70a16df', 'c9e1d4f2a8b3')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
