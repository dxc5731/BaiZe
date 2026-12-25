"""add star scene/device fields, device snapshots and wearable snapshots

Revision ID: c9e1d4f2a8b3
Revises: a7c4e1f9b2d6
Create Date: 2026-12-12 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c9e1d4f2a8b3'
down_revision: Union[str, None] = 'a7c4e1f9b2d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # stars：来源设备 + 场景图（桌搭/相册用）
    op.add_column('stars', sa.Column('device_id', sa.String(length=36), nullable=True))
    op.add_column('stars', sa.Column('scene_images', sa.JSON(), nullable=True))

    # 桌搭实景镜头：每台设备保留最新一帧
    op.create_table(
        'device_snapshots',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('device_id', sa.String(length=36), nullable=False),
        sa.Column('snapshot_url', sa.String(length=255), nullable=True),
        sa.Column('captured_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['device_id'], ['devices.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('device_id', name='uq_device_snapshot_device'),
    )
    op.create_index(
        op.f('ix_device_snapshots_device_id'), 'device_snapshots', ['device_id'], unique=False
    )

    # 穿戴/健康快照：每用户保留最新一份
    op.create_table(
        'wearable_snapshots',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', name='uq_wearable_snapshot_user'),
    )
    op.create_index(
        op.f('ix_wearable_snapshots_user_id'), 'wearable_snapshots', ['user_id'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_wearable_snapshots_user_id'), table_name='wearable_snapshots')
    op.drop_table('wearable_snapshots')
    op.drop_index(op.f('ix_device_snapshots_device_id'), table_name='device_snapshots')
    op.drop_table('device_snapshots')
    op.drop_column('stars', 'scene_images')
    op.drop_column('stars', 'device_id')
