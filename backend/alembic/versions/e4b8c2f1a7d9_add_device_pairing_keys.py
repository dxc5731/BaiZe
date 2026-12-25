"""add device pairing and key hashes

Revision ID: e4b8c2f1a7d9
Revises: c3e5a9b1d2f4
Create Date: 2026-11-30 23:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e4b8c2f1a7d9'
down_revision: Union[str, None] = 'c3e5a9b1d2f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('devices', sa.Column('pair_code_hash', sa.String(length=128), nullable=True))
    op.add_column(
        'devices', sa.Column('pair_code_expires_at', sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column('devices', sa.Column('device_key_hash', sa.String(length=128), nullable=True))


def downgrade() -> None:
    op.drop_column('devices', 'device_key_hash')
    op.drop_column('devices', 'pair_code_expires_at')
    op.drop_column('devices', 'pair_code_hash')
