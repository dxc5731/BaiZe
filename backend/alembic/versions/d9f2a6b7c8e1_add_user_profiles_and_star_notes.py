"""add user profiles and star notes

Revision ID: d9f2a6b7c8e1
Revises: b8d5f2a9c4e7
Create Date: 2026-12-02 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd9f2a6b7c8e1'
down_revision: Union[str, None] = 'b8d5f2a9c4e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'user_profiles',
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('portrait', sa.JSON().with_variant(postgresql.JSONB(), 'postgresql'), nullable=True),
        sa.Column('config_suggestions', sa.JSON().with_variant(postgresql.JSONB(), 'postgresql'), nullable=True),
        sa.Column('evidence', sa.JSON().with_variant(postgresql.JSONB(), 'postgresql'), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('user_id'),
    )

    op.add_column('stars', sa.Column('classic_note', sa.Text(), nullable=True))
    op.add_column('stars', sa.Column('care_note', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('stars', 'care_note')
    op.drop_column('stars', 'classic_note')
    op.drop_table('user_profiles')
