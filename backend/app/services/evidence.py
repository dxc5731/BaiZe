"""Ledger operations run inside the caller's transaction. Flush before linking parents."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EvidenceLedger, EvidenceLink, StateSnapshot, User
from app.models.base import utcnow


async def _lock_owner(db: AsyncSession, user_id: str) -> None:
    # SQLite ignores FOR UPDATE. Open a write transaction before checking parent status.
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(sa.update(EvidenceLedger).where(sa.false()).values(status="active"))
    owner = await db.scalar(sa.select(User.id).where(User.id == user_id).with_for_update())
    if owner is None:
        raise ValueError("unknown evidence owner")


async def append_evidence(db: AsyncSession, evidence) -> EvidenceLedger:
    """Persist a validated shared Evidence and its parent links, rejecting stale inputs."""
    await _lock_owner(db, evidence.user_id)
    scope = {"user_id": evidence.user_id, "is_demo": evidence.is_demo}
    parents = set(evidence.parent_evidence_ids)
    entry = await db.get(EvidenceLedger, evidence.evidence_id, populate_existing=True)
    if entry is not None:
        if (
            (entry.user_id, entry.is_demo)
            != (
                evidence.user_id,
                evidence.is_demo,
            )
            or entry.status == "revoked"
            or entry.deleted_at is not None
        ):
            raise ValueError("unavailable evidence id")
        linked = await db.scalars(
            sa.select(EvidenceLink.parent_evidence_id).filter_by(
                **scope, child_evidence_id=evidence.evidence_id
            )
        )
        if set(linked) != parents or entry.value != evidence.value or entry.claim != evidence.claim:
            raise ValueError("conflicting evidence id")
        return entry
    if parents:
        statement = (
            sa.select(EvidenceLedger.evidence_id)
            .filter_by(**scope, status="active")
            .where(EvidenceLedger.evidence_id.in_(parents), EvidenceLedger.deleted_at.is_(None))
        )
        if set(await db.scalars(statement)) != parents:
            raise ValueError("unknown or revoked parent")
    data = evidence.model_dump(mode="json", exclude={"parent_evidence_ids", "created_at"})
    data["ts"] = datetime.fromisoformat(data["ts"])
    entry = EvidenceLedger(**data)
    db.add(entry)
    await db.flush()
    db.add_all(
        EvidenceLink(
            **scope,
            consent_scope=evidence.consent_scope,
            parent_evidence_id=pid,
            child_evidence_id=evidence.evidence_id,
        )
        for pid in parents
    )
    await db.flush()
    return entry


async def revoke_evidence(
    db: AsyncSession,
    *,
    user_id: str,
    is_demo: bool,
    evidence_id: str | None = None,
    consent_scope: str | None = None,
) -> set[str]:
    """Revoke a deleted source or an entire grant, including descendants of other scopes."""
    if not evidence_id and not consent_scope:
        raise ValueError("an evidence id or a consent scope is required")
    await _lock_owner(db, user_id)
    owner = {"user_id": user_id, "is_demo": is_demo}
    roots = sa.select(EvidenceLedger.evidence_id).filter_by(**owner)
    if evidence_id is not None:
        roots = roots.where(EvidenceLedger.evidence_id == evidence_id)
    if consent_scope is not None:
        roots = roots.where(EvidenceLedger.consent_scope == consent_scope)
    tree = roots.cte("lineage", recursive=True)
    # UNION deduplicates shared descendants and terminates even for a corrupt cycle.
    tree = tree.union(
        sa.select(EvidenceLink.child_evidence_id)
        .filter_by(**owner)
        .where(EvidenceLink.parent_evidence_id == tree.c.evidence_id)
    )
    ids = sa.select(tree.c.evidence_id)
    revoked = set(
        await db.scalars(
            sa.update(EvidenceLedger)
            .filter_by(**owner)
            .where(EvidenceLedger.evidence_id.in_(ids), EvidenceLedger.status != "revoked")
            .values(status="revoked")
            .returning(EvidenceLedger.evidence_id)
            .execution_options(synchronize_session="fetch")
        )
    )
    await db.execute(
        sa.update(EvidenceLink)
        .filter_by(**owner)
        .where(EvidenceLink.child_evidence_id.in_(ids), EvidenceLink.status != "revoked")
        .values(status="revoked")
    )
    if revoked:
        now = utcnow()
        snapshots = await db.scalars(
            sa.select(StateSnapshot).filter_by(**owner).where(StateSnapshot.expires_at > now)
        )
        for snapshot in snapshots:
            if revoked.intersection(snapshot.snapshot.get("evidence_ids", [])):
                snapshot.expires_at = now
        await db.flush()
    return revoked
