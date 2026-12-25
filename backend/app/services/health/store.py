from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from fastapi import HTTPException
from health_kernel.baseline import compute_baseline
from health_kernel.body_trend import body_trend
from health_kernel.evidence_builder import body_evidence, sleep_evidence
from health_kernel.policy import POLICY
from health_kernel.sleep_metrics import summarize_sleep
from intervention_kernel.habit_matcher import Preparation, parse_habit
from shared.health_models import (
    LOCAL,
    BodyMeasurementRecord,
    HealthMetricSample,
    MetricType,
    PhysioSegmentRecord,
    SleepDebtSummary,
)
from shared.models import Evidence
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    BodyMeasurement,
    EvidenceLedger,
    InterventionEvent,
    Memory,
    PhysioBaseline,
    PhysioDailySummary,
    PhysioSegment,
    Star,
    StateSnapshot,
)
from app.models.base import utcnow
from app.services.evidence import append_evidence


def stable_id(*parts):
    return str(uuid5(NAMESPACE_URL, "/".join(map(str, parts))))


def columns(row):
    return {
        col.key: getattr(row, col.key)
        for col in row.__table__.columns
        if col.key not in ("created_at", "deleted_at", "updated_at")
    }


def aware(ts):
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


async def demo_mode(db, uid, requested=None):
    # A real session can enter the sandbox only by explicitly requesting it.
    return requested is True


class HealthStore:
    def __init__(self, db: AsyncSession, uid: str, demo: bool):
        self.db = db
        self.uid = uid
        self.demo = demo
        self.scope = {"user_id": uid, "is_demo": demo}

    def query(self, table):
        return sa.select(table).filter_by(**self.scope, deleted_at=None)

    async def latest(self):
        return await self.db.scalar(
            self.query(StateSnapshot)
            .where(StateSnapshot.snapshot_id.like("watch:%"), StateSnapshot.expires_at > utcnow())
            .order_by(StateSnapshot.updated_at.desc() if self.demo else StateSnapshot.ts.desc())
            .limit(1)
        )

    async def day(self, date, consent):
        row = await self.db.scalar(
            sa.select(PhysioDailySummary).filter_by(**self.scope, local_date=date)
        )
        if row is None:
            row = PhysioDailySummary(**self.scope, local_date=date, consent_scope=consent)
            self.db.add(row)
        elif row.deleted_at or row.consent_scope != consent:
            raise HTTPException(409, "当日授权域不一致或已撤回")
        return row

    async def body(self, at, consent=None):
        rows = await self.db.scalars(
            self.query(BodyMeasurement)
            .where(
                BodyMeasurement.measured_at <= at,
                BodyMeasurement.consent_scope == consent if consent else sa.true(),
                BodyMeasurement.measured_at > at - timedelta(days=14),
            )
            .order_by(BodyMeasurement.measured_at)
        )
        records = [
            BodyMeasurementRecord.model_validate(r, from_attributes=True).model_copy(
                update={"measured_at": r.measured_at.astimezone(LOCAL)}
            )
            for r in rows
        ]
        trend = body_trend(records, **self.scope, as_of=at)
        return trend, records

    async def save_summary(self, evidence):
        # Preserve the original evidence for historical decisions, while serving only
        # the latest revision for this sleep day or scale observation to a new turn.
        versions = await self.db.scalars(
            self.query(EvidenceLedger).where(
                EvidenceLedger.ref == evidence.ref,
                EvidenceLedger.type == evidence.type,
                EvidenceLedger.status == "active",
                EvidenceLedger.evidence_id != evidence.evidence_id,
            )
        )
        for previous in versions:
            previous.status = "archived"
        row = await append_evidence(self.db, evidence)
        row.status = "active"

    async def add_body(self, record):
        existing = await self.db.scalar(
            sa.select(BodyMeasurement).filter_by(**self.scope, measured_at=record.measured_at)
        )
        if existing:
            if (
                existing.deleted_at
                or BodyMeasurementRecord.model_validate(existing, from_attributes=True) != record
            ):
                raise HTTPException(409, "同一测量时间已有不同记录或已撤回")
        else:
            self.db.add(BodyMeasurement(**record.model_dump()))
        # Recompute affected 14-day summaries in ascending order on backfill.
        times = await self.db.scalars(
            sa.select(BodyMeasurement.measured_at)
            .filter_by(**self.scope, deleted_at=None)
            .where(
                BodyMeasurement.measured_at >= record.measured_at,
                BodyMeasurement.measured_at < record.measured_at + timedelta(days=14),
            )
            .order_by(BodyMeasurement.measured_at)
        )
        for measured_at in times:
            trend, _ = await self.body(measured_at, record.consent_scope)
            day = await self.day(measured_at.astimezone(LOCAL).date(), trend.consent_scope)
            day.body_trend = trend.model_dump(mode="json")
            await self.save_summary(body_evidence(trend))
        return trend

    async def add_sleep(self, sample):
        wake = sample.window_end or sample.measured_at
        day = await self.day(wake.astimezone(LOCAL).date(), sample.consent_scope)
        if day.wake_at and day.wake_at > wake:
            raise HTTPException(409, "该日期已有更新睡眠记录")
        day.sleep_min = round(sample.value)
        day.wake_at = wake
        day.bedtime = sample.window_start
        day.deep_min = sample.extra.get("deep_min")
        day.rem_min = sample.extra.get("rem_min")
        day.efficiency = sample.extra.get("efficiency")
        days = list(
            await self.db.scalars(
                self.query(PhysioDailySummary)
                .where(
                    PhysioDailySummary.wake_at.is_not(None),
                    PhysioDailySummary.consent_scope == sample.consent_scope,
                )
                .order_by(PhysioDailySummary.local_date)
            )
        )
        samples = [
            HealthMetricSample(
                **self.scope,
                consent_scope=d.consent_scope,
                device_id="watch",
                sample_id=d.id,
                signal_quality=POLICY.min_sqi,  # persisted days already passed the acquisition gate
                measured_at=d.wake_at,
                window_start=d.bedtime,
                window_end=d.wake_at,
                metric_type="sleep_summary",
                value=d.sleep_min,
                extra={"deep_min": d.deep_min, "rem_min": d.rem_min, "efficiency": d.efficiency},
            )
            for d in days
        ]
        summaries = summarize_sleep(samples, **self.scope, as_of=days[-1].wake_at)
        for target, summary in zip(days, summaries, strict=True):
            for key, value in summary.model_dump().items():
                setattr(target, key, value)
            if target.local_date >= day.local_date:
                await self.save_summary(sleep_evidence(summary, target.wake_at.astimezone(LOCAL)))
        await self.db.flush()
        return SleepDebtSummary.model_validate(day, from_attributes=True)

    async def slow(self, at, consent=None):
        day = await self.db.scalar(
            self.query(PhysioDailySummary)
            .where(
                PhysioDailySummary.wake_at <= at,
                PhysioDailySummary.consent_scope == consent if consent else sa.true(),
            )
            .order_by(PhysioDailySummary.wake_at.desc())
            .limit(1)
        )
        trend, body = await self.body(at, consent)
        evidence = []
        summary = None
        if day and (at.astimezone(LOCAL).date() - day.local_date).days <= 1:
            summary = SleepDebtSummary.model_validate(day, from_attributes=True)
            evidence.append(sleep_evidence(summary, day.wake_at.astimezone(LOCAL)))
        if trend:
            evidence.append(body_evidence(trend))
        return summary, trend, body, evidence

    async def history(self, at, device_id=None):
        day = at.astimezone(LOCAL).date()
        rows = await self.db.scalars(
            self.query(PhysioSegment).where(
                PhysioSegment.device_id == device_id if device_id else sa.true(),
                PhysioSegment.local_date >= day - timedelta(days=28),
                PhysioSegment.local_date < day,
                PhysioSegment.activity_state == "rest",
            )
        )
        return [PhysioSegmentRecord.model_validate(r, from_attributes=True) for r in rows]

    async def baselines(self, history, at, consent):
        pair = []
        for metric in (MetricType.heart_rate, MetricType.rmssd):
            base = compute_baseline(
                history, **self.scope, metric_type=metric, at=at, consent_scope=consent
            )
            key = stable_id(
                self.uid, self.demo, metric.value, base.rhythm_slot.value, base.is_weekend
            )
            await self.db.merge(PhysioBaseline(id=key, **base.model_dump(), deleted_at=None))
            pair.append(base)
        return pair

    async def memories(self, at):
        rows = list(await self.db.scalars(self.query(Memory).where(Memory.status == "active")))
        slots = [s for m in rows if (s := parse_habit(m.id, m.content))]
        stars = await self.db.scalars(
            self.query(Star).where(Star.star_time >= at - timedelta(days=7), Star.star_time <= at)
        )
        facts = [
            Preparation(
                evidence_id=s.id, ts=aware(s.star_time), text=s.summary or s.title, source="star"
            )
            for s in stars
        ]
        facts.extend(
            Preparation(evidence_id=m.id, ts=aware(m.created_at), text=m.content, source="goal")
            for m in rows
            if m.type == "ongoing_goal"
        )
        return rows, slots, facts

    async def save_evaluation(
        self,
        evaluation,
        metadata,
        consent,
        *,
        source="watch",
        received: datetime | None = None,
        replay: bool = False,
        as_of: datetime | None = None,
    ):
        decision = evaluation.decision
        received = received or utcnow()
        measured = (
            datetime.fromisoformat(metadata["measured_at"])
            if "measured_at" in metadata
            else decision.evaluated_at
        )
        as_of = measured if replay else (as_of or received)
        valid_until = min(measured + POLICY.live_ttl, as_of + POLICY.delivery_ttl)
        metadata.update(
            measured_at=measured.isoformat(),
            received_at=received.isoformat(),
            as_of=as_of.isoformat(),
            valid_until=valid_until.isoformat(),
        )
        if decision.should_popup and POLICY.classify_time(measured, as_of) != "live":
            decision.should_popup = False
            decision.popup_payload = None
            decision.route = type(decision.route).observe_quietly
            decision.suppression_reason = "outside_live_window"
            decision.cooldown_until = None
        snapshot = evaluation.snapshot
        # A derived ledger entry binds the whole decision to its inputs for grant withdrawal.
        for ev in evaluation.evidence:
            await append_evidence(self.db, ev)
        parents = [ev.evidence_id for ev in evaluation.evidence]
        stamp = decision.evaluated_at
        if parents:
            derived = Evidence(
                **self.scope,
                consent_scope=consent,
                evidence_id=stable_id(decision.decision_id, "fusion", *parents),
                ts=stamp.isoformat(),
                source="app" if source == "moment" else "watch",
                modality=next(ev.modality for ev in evaluation.evidence if ev.type == "event_scene")
                if source == "moment"
                else "physio",
                type="moment_assessment" if source == "moment" else "watch_assessment",
                dimension="d2",
                claim="体征窗口融合",
                value={"route": decision.route.value},
                parent_evidence_ids=parents,
            )
            await append_evidence(self.db, derived)
            snapshot.evidence_ids = list(
                dict.fromkeys([*snapshot.evidence_ids, *parents, derived.evidence_id])
            )
        sid = source + ":" + decision.decision_id
        snapshot.snapshot_id = decision.snapshot_id = sid
        data = {**snapshot.model_dump(mode="json"), "health": metadata}
        await self.db.merge(
            StateSnapshot(
                **self.scope,
                consent_scope=consent,
                snapshot_id=sid,
                ts=stamp,
                updated_at=utcnow(),
                expires_at=utcnow() + timedelta(hours=24 if self.demo else 2),
                snapshot=data,
            )
        )
        await self.db.flush()
        existing = await self.db.get(InterventionEvent, decision.decision_id)
        if existing:
            return existing, False
        event = InterventionEvent(
            **decision.model_dump(),
            consent_scope=consent,
            measured_at=measured,
            received_at=received,
            as_of=as_of,
            valid_until=valid_until,
        )
        event.transition("delivered" if decision.should_popup else "suppressed", utcnow())
        self.db.add(event)
        await self.db.flush()
        return event, True

    async def overview(self):
        latest = await self.latest()
        meta = latest.snapshot["health"] if latest else {}
        at = latest.ts.astimezone(LOCAL) if latest and self.demo else datetime.now(LOCAL)
        if latest and not self.demo:
            from .contract_v2 import HealthEnvelope, process

            live, _ = await process(
                self.db,
                self.uid,
                HealthEnvelope(device_id=meta["device_id"], consent_scope=latest.consent_scope),
                read_only=True,
            )
            meta = {
                "device_id": meta["device_id"],
                "facts": live["facts"],
                "assessment": live["assessment"],
                "measured_at": live["measured_at"],
            }
            for fact in live["facts"]:
                meta[fact["metric"]] = fact["value"]
            latest = None
        if not latest and self.demo:
            last = await self.db.scalar(
                self.query(PhysioSegment).order_by(PhysioSegment.end_ts.desc()).limit(1)
            )
            if last and self.demo:
                at = last.end_ts.astimezone(LOCAL) - timedelta(microseconds=1)
            if last and self.demo:
                meta = {
                    "device_id": last.device_id,
                    "hr": last.hr_median,
                    "rmssd": last.rmssd_median,
                    "activity_state": last.activity_state,
                    "measured_at": last.end_ts,
                    "deviation_tier": last.deviation_tier,
                    "segment_id": last.segment_id,
                    "quality": last.signal_quality_avg,
                    "source": "segment",
                }
        summary, trend, records, _ = await self.slow(at)
        segments = await self.db.scalars(
            self.query(PhysioSegment)
            .where(PhysioSegment.local_date == at.date(), PhysioSegment.start_ts < at)
            .order_by(PhysioSegment.start_ts)
        )
        baselines = await self.db.scalars(self.query(PhysioBaseline))
        return {
            "is_demo": self.demo,
            "as_of": at,
            "latest": meta,
            "snapshot": latest.snapshot if latest else None,
            "segments": [columns(s) for s in segments],
            "baselines": [columns(b) for b in baselines],
            "sleep": summary,
            "body_trend": trend,
            "body_measurements": records,
        }
