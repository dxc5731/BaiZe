import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from app.models import (
    Base,
    BodyMeasurement,
    EvidenceLedger,
    EvidenceLink,
    InterventionEvent,
    PhysioDailySummary,
    PhysioSegment,
    StateSnapshot,
    User,
)
from app.services.evidence import append_evidence, revoke_evidence
from shared.models import Evidence
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


def test_sqlite_ledger_and_lifecycle(run):
    async def exercise():
        engine = create_async_engine("sqlite+aiosqlite://")

        @event.listens_for(engine.sync_engine, "connect")
        def enable_fk(connection, record):
            connection.execute("PRAGMA foreign_keys=ON")

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        scene = run.scenes["mon_0850_meeting"]
        decision = scene.evaluation.decision
        now = datetime.now(UTC)
        async with async_sessionmaker(engine, expire_on_commit=False).begin() as db:
            db.add(User(id="linche", phone="demo", password_hash="x"))
            await db.flush()
            db.add(PhysioSegment(**run.segments[0].model_dump()))
            db.add(PhysioDailySummary(**scene.sleep.model_dump()))
            db.add(
                BodyMeasurement(
                    **scene.body.model_dump(include=set(BodyMeasurement.__table__.columns.keys()))
                )
            )
            for ev in scene.evaluation.evidence:
                await append_evidence(db, ev)
            for name, parents in [("a", []), ("b", ["a"]), ("c", ["a", "b"]), ("d", [])]:
                ev = Evidence(
                    evidence_id=name,
                    user_id="linche",
                    is_demo=True,
                    ts=now.isoformat(),
                    source="watch",
                    modality="physio",
                    type="heart_rate",
                    dimension="d2",
                    claim="HR",
                    parent_evidence_ids=parents,
                )
                await append_evidence(db, ev)
            db.add(
                StateSnapshot(
                    snapshot_id=decision.snapshot_id,
                    user_id="linche",
                    is_demo=True,
                    ts=now,
                    expires_at=now + timedelta(hours=1),
                    snapshot=scene.evaluation.snapshot.model_dump(mode="json"),
                )
            )
            await db.flush()
            item = InterventionEvent(**decision.model_dump())
            db.add(item)
            await db.flush()
            for status in ("sent", "shown", "accepted"):
                item.transition(status, now)
                await db.flush()
            item.transition("completed", now, outcome=scene.outcome)
            await db.flush()
            await db.refresh(item)
            assert item.evaluated_at == decision.evaluated_at
            measurement = await db.scalar(select(BodyMeasurement))
            assert measurement.measured_at == scene.body.measured_at
            assert item.hr_delta_bpm == 32 and len(item.transitions) == 4
            assert item.popup_payload["title"] == "会前先稳一下"
            with pytest.raises(ValueError):
                item.transition("sent", now)
            assert not await revoke_evidence(db, user_id="linche", is_demo=False, evidence_id="a")
            assert await revoke_evidence(db, user_id="linche", is_demo=True, evidence_id="a") == {
                "a",
                "b",
                "c",
            }
            assert not await revoke_evidence(db, user_id="linche", is_demo=True, evidence_id="a")
            assert (await db.get(EvidenceLedger, "d")).status == "active"
            assert set(await db.scalars(select(EvidenceLink.status))) == {"revoked"}
            with pytest.raises(ValueError):
                await append_evidence(
                    db, ev.model_copy(update={"evidence_id": "e", "parent_evidence_ids": ["b"]})
                )
            assert "d" in await revoke_evidence(
                db, user_id="linche", is_demo=True, consent_scope="full"
            )
            await revoke_evidence(db, user_id="linche", is_demo=True, consent_scope="local_only")
            snapshot = await db.get(StateSnapshot, decision.snapshot_id)
            assert snapshot.expires_at < now + timedelta(minutes=1)
        await engine.dispose()

    asyncio.run(exercise())
