from datetime import datetime
from typing import ClassVar

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from .health import HealthScope, HealthTimestamp


class InterventionEvent(HealthScope, Base):
    __tablename__ = "intervention_events"
    __table_args__ = (
        sa.Index("ix_event_time", "user_id", "is_demo", "evaluated_at"),
        sa.ForeignKeyConstraint(
            ["user_id", "is_demo", "snapshot_id"],
            ["state_snapshots.user_id", "state_snapshots.is_demo", "state_snapshots.snapshot_id"],
        ),
        sa.CheckConstraint(
            "hr_delta_bpm IS NULL OR (pre_hr_bpm IS NOT NULL AND post_hr_bpm IS NOT NULL AND abs(hr_delta_bpm - (pre_hr_bpm - post_hr_bpm)) < 0.0001)"
        ),
    )
    decision_id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    evaluated_at: Mapped[datetime] = mapped_column(HealthTimestamp())
    measured_at: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    received_at: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    as_of: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    valid_until: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    route: Mapped[str] = mapped_column(sa.String(48))
    should_popup: Mapped[bool]
    suppression_reason: Mapped[str | None] = mapped_column(sa.String(64))
    popup_payload: Mapped[dict | None] = mapped_column(sa.JSON(none_as_null=True))
    action_card_code: Mapped[str | None] = mapped_column(sa.String(64))
    recommended_audio_id: Mapped[str | None] = mapped_column(sa.String(128))
    matched_memory_ids: Mapped[list] = mapped_column(sa.JSON(), default=list)
    competence_evidence_ids: Mapped[list] = mapped_column(sa.JSON(), default=list)
    trigger_evidence_ids: Mapped[list] = mapped_column(sa.JSON(), default=list)
    snapshot_id: Mapped[str | None] = mapped_column(sa.String(160))
    cooldown_until: Mapped[datetime | None] = mapped_column(HealthTimestamp())
    status: Mapped[str] = mapped_column(sa.String(24), default="decided")
    transitions: Mapped[list] = mapped_column(sa.JSON(), default=list)
    pre_hr_bpm: Mapped[float | None]
    duration_sec: Mapped[int | None]
    post_hr_bpm: Mapped[float | None]
    hr_delta_bpm: Mapped[float | None]
    feedback: Mapped[str | None] = mapped_column(sa.String(24))
    weight_delta: Mapped[float | None]
    __mapper_args__: ClassVar[dict] = {"version_id_col": status, "version_id_generator": False}

    def transition(self, target: str, at: datetime, *, outcome=None) -> None:
        """Acyclic transitions. SQLAlchemy checks the previous status at flush."""
        current = self.status or "decided"
        if target == current:
            return
        allowed = {
            "decided": {"sent", "failed", "delivered", "expired"}
            if self.should_popup
            else {"suppressed"},
            "delivered": {"shown", "accepted", "dismissed", "expired"},
            "sent": {"shown", "failed", "expired"},
            "shown": {"accepted", "dismissed", "expired"},
            "accepted": {"completed", "cancelled"},
        }
        if target not in allowed.get(current, set()):
            raise ValueError(f"invalid transition {current} -> {target}")
        if outcome is not None:
            if target != "completed":
                raise ValueError("only completed events accept feedback")
            self.pre_hr_bpm = outcome.pre_hr_bpm
            self.post_hr_bpm = outcome.post_hr_bpm
            self.hr_delta_bpm = outcome.hr_delta_bpm
            self.feedback = outcome.feedback
            self.weight_delta = outcome.weight_delta
        self.transitions = [
            *(self.transitions or []),
            {"from": current, "to": target, "at": at.isoformat()},
        ]
        self.status = target
