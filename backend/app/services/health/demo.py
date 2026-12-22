import asyncio
from datetime import UTC, timedelta
from functools import lru_cache
from uuid import uuid4

import sqlalchemy as sa
from fastapi import HTTPException
from health_kernel.anomaly_gate import AnomalyGate, score_minute
from health_kernel.evidence_builder import sleep_evidence
from health_kernel.quality import MINUTE, minute_stream
from health_kernel.scenarios.linche_14d import (
    CHECKPOINTS,
    START,
    USER,
    LincheProvider,
    demo_calibration,
    replay,
)
from health_kernel.sleep_metrics import summarize_sleep
from shared.health_models import MetricType
from shared.models import ConsentScope

from app.models import (
    ActionFeedback,
    BodyMeasurement,
    EvidenceLedger,
    EvidenceLink,
    InterventionEvent,
    Memory,
    PhysioBaseline,
    PhysioDailySummary,
    PhysioSegment,
    Star,
    StateSnapshot,
)
from app.models.base import Message, Report, utcnow
from app.models.health import HealthFact, WatchContribution
from app.services.evidence import append_evidence

from .ingestion import HealthIngestionService
from .store import stable_id

STAGES = dict(
    zip(
        ("stage_1_jogging", "stage_2_meeting", "stage_3_milktea", "stage_4_gaming"),
        CHECKPOINTS,
        strict=True,
    )
)


@lru_cache(maxsize=1)
def _script():
    return LincheProvider(), replay()


class HealthDemoService(HealthIngestionService):
    def __init__(self, db, uid):
        super().__init__(db, uid, True)

    async def clear(self):
        from .fusion_service import clear_fusion_state

        await clear_fusion_state(self.db, self.scope)
        for model in (
            HealthFact,
            WatchContribution,
            InterventionEvent,
            StateSnapshot,
            EvidenceLink,
            EvidenceLedger,
            PhysioSegment,
            PhysioBaseline,
            PhysioDailySummary,
            BodyMeasurement,
            ActionFeedback,
            Memory,
            Star,
            Message,
            Report,
        ):
            await self.db.execute(sa.delete(model).filter_by(**self.scope))

    async def seed(self, provider, run):
        for s in run.segments:
            values = s.model_dump()
            values.update(user_id=self.uid, segment_id=stable_id(self.uid, s.segment_id))
            self.db.add(PhysioSegment(device_id="demo-watch", **values))
        for key, content in provider.memories.items():
            self.db.add(
                Memory(
                    **self.scope,
                    id=stable_id(self.uid, key),
                    content=content,
                    importance=0.9,
                    type={
                        "m-run": "repeated_event",
                        "m-sugar": "ongoing_goal",
                        "m-meet": "ongoing_stress",
                    }[key],
                    evidence={"source": "linche_14d"},
                    created_at=START.astimezone(UTC),
                )
            )
        for fact in provider.preparations:
            self.db.add(
                Star(
                    **self.scope,
                    id=stable_id(self.uid, fact.evidence_id),
                    source="linche_14d",
                    title=fact.text,
                    summary=fact.text,
                    star_time=fact.ts.astimezone(UTC),
                    created_at=fact.ts.astimezone(UTC),
                )
            )
        sleep = [
            s.model_copy(update={"user_id": self.uid})
            for s in provider.samples
            if s.metric_type == MetricType.sleep_summary
        ]
        summaries = summarize_sleep(sleep, **self.scope, as_of=sleep[-1].measured_at)
        for s, summary in zip(sleep, summaries, strict=True):
            self.db.add(
                PhysioDailySummary(
                    **summary.model_dump(), wake_at=s.window_end, bedtime=s.window_start
                )
            )
        await self.db.flush()
        for s, summary in zip(sleep, summaries, strict=True):
            await append_evidence(self.db, sleep_evidence(summary, s.window_end))
        for record in provider.body:
            await self.add_body(record.model_copy(update={"user_id": self.uid}))
        end = START + timedelta(days=14)
        history = demo_calibration(self.uid) + await self.history(end)
        for day in (end, end + timedelta(days=2)):
            for hour in (0, 6, 9, 12, 14, 18):
                await self.baselines(history, day.replace(hour=hour), ConsentScope.local_only)

    async def advance(self, stage, options):
        if stage != "seed" and stage not in STAGES:
            raise HTTPException(404, "未知演示阶段")
        provider, run = await asyncio.to_thread(_script)
        if options.reset:
            await self.clear()
        marker = await self.db.get(Memory, stable_id(self.uid, "m-meet"))
        if marker is None:
            if await self.db.scalar(
                sa.select(PhysioDailySummary.id).filter_by(**self.scope).limit(1)
            ):
                raise HTTPException(409, "已存在其他演示数据，请先清理或指定 reset")
            await self.seed(provider, run)
        elif marker.deleted_at:
            raise HTTPException(409, "演示授权已撤回，请重新灌库")
        stats = {
            "stage": stage,
            "is_demo": True,
            "minutes": run.minutes,
            "segment_count": len(run.segments),
            "compression_pct": round(100 * (1 - len(run.segments) / run.minutes), 2),
        }
        if stage == "seed":
            return {**stats, **await self.overview()}, None
        at = STAGES[stage]
        history = demo_calibration(self.uid) + await self.history(at)
        pair = await self.baselines(history, at, ConsentScope.local_only)
        samples = provider.fetch(USER, at - 15 * MINUTE, at)
        gate = AnomalyGate()
        for p in minute_stream(
            s.model_copy(update={"user_id": self.uid})
            for s in samples
            if s.device_id == "demo-watch"
        ):
            result = gate.evaluate(score_minute(p, *pair))
        response, event = await self.evaluate(
            gate,
            result,
            pair,
            False,
            "demo-watch",
            stage,
            replay_id=options.moment_id or str(uuid4()),
        )
        # A replay replaces pending scripted popups, never a real alert or an accepted exercise.
        pending = self.query(InterventionEvent).where(
            InterventionEvent.status.in_(("delivered", "shown")),
            InterventionEvent.decision_id != response["event_id"],
            InterventionEvent.route != "critical_safety_alert",
        )
        for prior in await self.db.scalars(pending.with_for_update()):
            prior.transition("expired", utcnow())
        response["segments"] = (await self.overview())["segments"]
        return {**stats, **response}, event
