"""add uploaded files ownership

Revision ID: f3a7c2d8e9b1
Revises: d9f2a6b7c8e1
Create Date: 2026-12-04 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3a7c2d8e9b1'
down_revision: Union[str, None] = 'd9f2a6b7c8e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'uploaded_files',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('filename', sa.String(length=128), nullable=False),
        sa.Column('original_name', sa.String(length=255), nullable=True),
        sa.Column('size', sa.Integer(), nullable=False),
        sa.Column('content_type', sa.String(length=128), nullable=True),
        sa.Column('url', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('kind', 'filename', name='uq_uploaded_file_kind_name'),
    )
    op.create_index('ix_uploaded_files_user_id', 'uploaded_files', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_uploaded_files_user_id', table_name='uploaded_files')
    op.drop_table('uploaded_files')
