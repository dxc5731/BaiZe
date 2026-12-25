from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .health import HealthScope, HealthTimestamp


class EvidenceLedger(HealthScope, Base):
    __tablename__ = "evidence_ledger"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "is_demo", "evidence_id", name="uq_evidence_owner"),
        sa.Index("ix_evidence_lookup", "user_id", "is_demo", "status", "ts"),
    )
    evidence_id: Mapped[str] = mapped_column(sa.String(160), primary_key=True)
    ts: Mapped[datetime] = mapped_column(HealthTimestamp())
    source: Mapped[str] = mapped_column(sa.String(32))
    modality: Mapped[str] = mapped_column(sa.String(32))
    type: Mapped[str] = mapped_column(sa.String(64))
    dimension: Mapped[str] = mapped_column(sa.String(16))
    claim: Mapped[str] = mapped_column(sa.Text())
    value: Mapped[dict | None] = mapped_column(sa.JSON())
    confidence: Mapped[float | None]
    signal_quality: Mapped[float | None]
    window_sec: Mapped[int | None]
    ref: Mapped[str | None] = mapped_column(sa.Text())
    producer: Mapped[str] = mapped_column(sa.String(16), default="legacy")
    schema_version: Mapped[str] = mapped_column(sa.String(16), default="1.1")
    status: Mapped[str] = mapped_column(sa.String(16), default="active")


class EvidenceLink(HealthScope, Base):
    __tablename__ = "evidence_links"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["user_id", "is_demo", "parent_evidence_id"],
            ["evidence_ledger.user_id", "evidence_ledger.is_demo", "evidence_ledger.evidence_id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id", "is_demo", "child_evidence_id"],
            ["evidence_ledger.user_id", "evidence_ledger.is_demo", "evidence_ledger.evidence_id"],
        ),
        sa.CheckConstraint("parent_evidence_id <> child_evidence_id"),
        sa.Index("ix_evidence_child", "child_evidence_id"),
    )
    parent_evidence_id: Mapped[str] = mapped_column(sa.String(160), primary_key=True)
    child_evidence_id: Mapped[str] = mapped_column(sa.String(160), primary_key=True)
    status: Mapped[str] = mapped_column(sa.String(16), default="active")


class StateSnapshot(HealthScope, Base):
    __tablename__ = "state_snapshots"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "is_demo", "snapshot_id", name="uq_snapshot_owner"),
        sa.Index("ix_snapshot_expiry", "user_id", "is_demo", "expires_at"),
    )
    snapshot_id: Mapped[str] = mapped_column(sa.String(160), primary_key=True)
    ts: Mapped[datetime] = mapped_column(HealthTimestamp())
    expires_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    snapshot: Mapped[dict] = mapped_column(sa.JSON())
