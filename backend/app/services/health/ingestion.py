from collections.abc import Iterator
from dataclasses import asdict
from datetime import datetime, time, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException
from health_kernel.anomaly_gate import (
    SAFETY_PRIORITY,
    AnomalyGate,
    GateResult,
    score_minute,
)
from health_kernel.baseline import rhythm_slot
from health_kernel.policy import POLICY
from health_kernel.quality import MINUTE, minute_stream
from health_kernel.segmentation import segment_minutes
from intervention_kernel.pipeline import evaluate_window
from shared.health_models import (
    LOCAL,
    BodyMeasurementRecord,
    HealthMetricSample,
    PersonalSlotBaseline,
)

from app.models import InterventionEvent, PhysioSegment, StateSnapshot, UserConfig
from app.models.base import utcnow
from app.models.health import WatchContribution

from .schemas import Reading, SnapshotIn, Window
from .store import HealthStore, stable_id


def readings(window: Window, uid: str) -> Iterator[HealthMetricSample]:
    for row in window.samples:
        ts = row.measured_at.astimezone(LOCAL)
        for attr, metric in [
            ("hr", "heart_rate"),
            ("rmssd", "rmssd"),
            ("spo2", "spo2"),
            ("stress_index", "stress_index"),
            ("steps", "steps"),
        ]:
            value = getattr(row, attr)
            if value is None:
                continue
            yield HealthMetricSample(
                user_id=uid,
                is_demo=window.is_demo,
                consent_scope=window.consent_scope,
                device_id=window.device_id,
                measured_at=ts,
                sample_id=f"{row.source_event_id or row.sample_id or ts.isoformat()}:{metric}",
                metric_type=metric,
                value=value,
                signal_quality=row.signal_quality,
                confidence=row.confidence,
                extra={
                    "revision": row.revision,
                    "activity_state": row.activity_state,
                    "expected_per_minute": window.expected_per_minute,
                    "exercise": row.exercise
                    or row.activity_state == "exercise"
                    or (row.steps_5m or 0) >= 120
                    or row.extra.get("exercise") is True,
                    "sleep": row.sleep
                    or row.activity_state == "sleep"
                    or row.extra.get("sleep") is True,
                },
            )


class HealthIngestionService(HealthStore):
    async def snapshot(self, data: SnapshotIn) -> tuple[dict[str, Any], InterventionEvent | None]:
        if data.measured_at is None:
            return {
                "status": "undated",
                "reason": "missing_measurement_time",
                "is_demo": self.demo,
                "latest": {"hr": data.current_hr, "measured_at": None},
                "should_popup": False,
                "popup_payload": None,
                "scale_note": "请提供带日期和时区的测量时间。",
            }, None
        at = data.measured_at.astimezone(LOCAL)
        if POLICY.classify_time(max(at, data.wake_at or at), utcnow()) == "future_timestamp":
            return {"status": "invalid", "reason": "future_timestamp", "should_popup": False}, None
        result = {}
        if data.weight_kg is not None:
            result["body_trend"] = await self.add_body(
                BodyMeasurementRecord(
                    **self.scope,
                    measured_at=at,
                    consent_scope=data.consent_scope,
                    weight_kg=data.weight_kg,
                    height_cm=data.height_cm,
                    body_fat_pct=data.body_fat_pct,
                )
            )
        if data.weight_kg is not None and data.height_cm is None:
            result["scale_note"] = "未提供有效身高，保留体重，BMI为空。"
        if (
            data.sleep_hours is not None
            and data.signal_quality is not None
            and data.signal_quality >= 0.5
        ):
            wake = (data.wake_at or at).astimezone(LOCAL)
            sample = HealthMetricSample(
                **self.scope,
                device_id=data.device_id,
                consent_scope=data.consent_scope,
                sample_id=stable_id(self.uid, wake),
                metric_type="sleep_summary",
                signal_quality=data.signal_quality,
                value=round(data.sleep_hours * 60),
                measured_at=at,
                window_start=data.bedtime,
                window_end=wake,
                extra={
                    "deep_min": round(data.deep_sleep_hours * 60)
                    if data.deep_sleep_hours is not None
                    else None
                },
            )
            result["sleep"] = await self.add_sleep(sample)
        if data.current_hr is not None or data.spo2 is not None:
            window = Window(
                device_id=data.device_id,
                is_demo=self.demo,
                consent_scope=data.consent_scope,
                samples=[Reading.model_validate(data.model_dump())],
                allow_awake_latenight_popup=data.allow_awake_latenight_popup,
            )
            response, event = await self.ingest(window)
            return {**result, **response}, event
        return result, None

    async def ingest(self, window: Window) -> tuple[dict[str, Any], InterventionEvent | None]:
        received = utcnow().astimezone(LOCAL)
        stream = self.query(WatchContribution).where(
            WatchContribution.device_id == window.device_id,
            WatchContribution.consent_scope == window.consent_scope,
        )
        previous_time = await self.db.scalar(
            stream.with_only_columns(sa.func.max(WatchContribution.measured_at))
        )
        # Include the pre-migration watermark. Older snapshots have minute-end labels.
        legacy = await self.db.scalar(
            self.query(StateSnapshot)
            .where(
                StateSnapshot.snapshot_id.like("watch:%"),
                StateSnapshot.consent_scope == window.consent_scope,
                StateSnapshot.snapshot["health"]["device_id"].as_string() == window.device_id,
            )
            .order_by(StateSnapshot.ts.desc())
            .limit(1)
        )
        if previous_time is None and legacy:
            stamp = legacy.snapshot["health"].get("window_end", legacy.ts.isoformat())
            previous_time = datetime.fromisoformat(stamp) - MINUTE
        changed: dict[str, WatchContribution] = {}
        eligible: set[str] = set()
        flags: list[dict] = []
        previous_event = None
        # Last revision wins independently of transport order within a batch.
        accepted_times = [
            r.measured_at
            for r in window.samples
            if POLICY.classify_time(r.measured_at, received) != "future_timestamp"
        ]
        if accepted_times and max(accepted_times) - min(accepted_times) > timedelta(hours=2):
            raise HTTPException(422, "window exceeds two hours")
        incoming = sorted(
            readings(window, self.uid), key=lambda sample: sample.extra["revision"], reverse=True
        )
        # Load receipts in bounded batches; a 7,200-row upload must not issue
        # one SELECT and autoflush per metric.
        keys = {
            sample.sample_id: stable_id(
                self.uid, self.demo, window.consent_scope, window.device_id, sample.sample_id
            )
            for sample in incoming
        }
        identifiers = list(keys.values())
        known: dict[str, WatchContribution] = {}
        for offset in range(0, len(identifiers), 500):
            rows = await self.db.scalars(
                stream.where(WatchContribution.id.in_(identifiers[offset : offset + 500]))
            )
            known.update((row.id, row) for row in rows)
        for sample in incoming:
            state = POLICY.classify_time(sample.measured_at, received)
            if state == "future_timestamp":
                flags.append({"source_id": sample.sample_id, "status": "invalid", "reason": state})
                continue
            key = keys[sample.sample_id]
            item = changed.get(key) or known.get(key)
            rev = sample.extra["revision"]
            if item and rev <= item.revision:
                previous_event = previous_event or item.event_id
                continue
            if item and item.measured_at != sample.measured_at:
                raise HTTPException(422, "revision cannot move an observation to a different time")
            historical = (
                item is not None
                or rev > 0
                or (previous_time is not None and sample.measured_at < previous_time)
            )
            if state == "stale" or historical:
                flags.append(
                    {
                        "source_id": sample.sample_id,
                        "status": "stale" if state == "stale" else "historical_revision",
                    }
                )
                sample.extra["safety_eligible"] = False
            else:
                eligible.add(sample.sample_id)
            if item is None:
                item = WatchContribution(
                    id=key,
                    **self.scope,
                    consent_scope=window.consent_scope,
                    device_id=window.device_id,
                    source_id=sample.sample_id,
                    measured_at=sample.measured_at,
                )
                self.db.add(item)
            item.revision = rev
            item.received_at = received
            item.contribution = sample.model_dump(mode="json")
            changed[key] = item
        if not changed:
            saved = await self.db.get(InterventionEvent, previous_event) if previous_event else None
            snapshot = await self.db.get(StateSnapshot, saved.snapshot_id) if saved else None
            return {
                "status": "invalid" if flags else "duplicate",
                "reason": flags[0]["reason"] if flags else None,
                "duplicate": not flags,
                "event_id": previous_event,
                "snapshot": snapshot.snapshot if snapshot else None,
                "should_popup": False,
                "quality_flags": flags,
            }, None
        await self.db.flush()
        first = min(item.measured_at for item in changed.values()).astimezone(LOCAL)
        last_time = max(item.measured_at for item in changed.values()).astimezone(LOCAL)
        start_day = first.replace(hour=0, minute=0, second=0, microsecond=0)
        stop_day = last_time.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        records = await self.db.scalars(
            stream.where(
                WatchContribution.measured_at >= start_day - 21 * MINUTE,
                WatchContribution.measured_at < stop_day,
            ).order_by(WatchContribution.measured_at, WatchContribution.id)
        )
        samples = [HealthMetricSample.model_validate(item.contribution) for item in records]
        points = list(minute_stream(samples))
        end = last_time.replace(second=0, microsecond=0) + MINUTE
        history = []
        history_day = None
        as_of = utcnow().astimezone(LOCAL)
        # Historical inputs may rebuild storage, but may never prime a live duty cycle.
        live_points = {
            point.ts: point
            for point in minute_stream(
                sample
                for sample in samples
                if sample.extra.get("safety_eligible", True)
                and POLICY.classify_time(sample.measured_at, as_of) == "live"
            )
        }
        gate = AnomalyGate(as_of=as_of, new_sources=eligible)
        last = await self.db.scalar(
            self.query(InterventionEvent)
            .where(
                InterventionEvent.cooldown_until.is_not(None),
                InterventionEvent.should_popup.is_(True),
                InterventionEvent.evaluated_at <= points[-1].ts,
            )
            .order_by(InterventionEvent.evaluated_at.desc())
            .limit(1)
        )
        restore = last and last.cooldown_until > points[-1].ts
        candidate = None
        best_priority = -1
        observed_times = {}
        for sample in samples:
            if sample.sample_id in eligible:
                bucket = sample.measured_at.replace(second=0, microsecond=0)
                observed_times[bucket] = max(
                    observed_times.get(bucket, sample.measured_at), sample.measured_at
                )
        scored = []
        pair = None
        for p in points:
            if p.ts.date() != history_day:
                history_day = p.ts.date()
                history = await self.history(p.ts, window.device_id)
            if (
                not pair
                or pair[0].rhythm_slot != rhythm_slot(p.ts)
                or pair[0].updated_at.date() != p.ts.date()
            ):
                pair = await self.baselines(history, p.ts, p.consent_scope)
            row = score_minute(p, *pair)
            if p.ts >= start_day:
                scored.append(row)
            live_point = live_points.get(p.ts)
            if live_point is None:
                continue
            if restore and p.ts >= last.evaluated_at:
                gate.cooldown_until = last.cooldown_until
                restore = False
            result = gate.evaluate(score_minute(live_point, *pair))
            if p.ts in observed_times:
                priority = SAFETY_PRIORITY.get(result.reason, 0)
                if result.sources and result.sources[-1] not in eligible:
                    continue
                if priority >= best_priority:
                    candidate = (
                        list(gate.window),
                        result,
                        pair,
                        result.measured_at or observed_times[p.ts],
                    )
                    best_priority = priority
        # Rebuild complete local days from their latest durable contributions.
        start = scored[0].point.ts
        existing = list(
            await self.db.scalars(
                self.query(PhysioSegment).where(
                    PhysioSegment.consent_scope == window.consent_scope,
                    PhysioSegment.device_id == window.device_id,
                    PhysioSegment.end_ts > start,
                    PhysioSegment.start_ts <= p.ts,
                )
            )
        )
        legacy_segments = [seg for seg in existing if not seg.contribution_backed]
        overlapping_legacy = [
            row
            for row in changed.values()
            if any(seg.start_ts <= row.measured_at < seg.end_ts for seg in legacy_segments)
        ]
        if overlapping_legacy:
            # There are no source IDs or independent observations for legacy medians.
            # Roll back atomically instead of silently overwriting neighbouring history.
            raise HTTPException(409, "旧分段缺少采集明细，无法安全重算；请保留原记录")
        for old in existing:
            if not old.contribution_backed:
                continue
            if old.start_ts < start:
                old.end_ts = start
                old.sample_count = max(1, int((start - old.start_ts) / MINUTE))
            else:
                await self.db.delete(old)
        await self.db.flush()
        segments = segment_minutes(scored)
        for s in segments:
            s.segment_id = stable_id(s.segment_id, window.device_id)
            self.db.add(
                PhysioSegment(
                    device_id=window.device_id, contribution_backed=True, **s.model_dump()
                )
            )
        for day in {s.local_date for s in segments}:
            await self.day(day, p.consent_scope)
        revised = {item.source_id for item in changed.values() if item.revision > 0}
        if revised:
            # The confirmation can depend on an earlier acquisition whose original
            # event_id points to a separate remeasure notification.
            pending = await self.db.execute(
                sa.select(InterventionEvent, StateSnapshot)
                .join(StateSnapshot, StateSnapshot.snapshot_id == InterventionEvent.snapshot_id)
                .where(
                    InterventionEvent.user_id == self.uid,
                    InterventionEvent.is_demo == self.demo,
                    InterventionEvent.consent_scope == window.consent_scope,
                    InterventionEvent.status.in_(("decided", "delivered", "shown")),
                    StateSnapshot.snapshot["health"]["device_id"].as_string() == window.device_id,
                )
            )
            direct = {item.event_id for item in changed.values() if item.revision > 0}
            for old_event, snap in pending:
                if old_event.decision_id in direct or revised.intersection(
                    snap.snapshot["health"].get("safety_sources", [])
                ):
                    old_event.transition("expired", received)
        if candidate is None:
            return {
                "event_id": None,
                "is_demo": self.demo,
                "should_popup": False,
                "popup_payload": None,
                "status": "history_only",
                "segments": segments,
                "quality_flags": flags,
                "latest": {"hr": scored[-1].point.hr, "measured_at": last_time},
            }, None
        rows, result, pair, measured = candidate
        gate.window.clear()
        gate.window.extend(rows)
        response, event = await self.evaluate(
            gate,
            result,
            pair,
            window.allow_awake_latenight_popup,
            window.device_id,
            window_end=end,
            measured=measured,
            received=received,
        )
        for item in changed.values():
            if item.source_id in eligible:
                item.event_id = response["event_id"]
        response.update(segments=segments, quality_flags=flags)
        return response, event

    async def evaluate(
        self,
        gate: AnomalyGate,
        result: GateResult,
        pair: list[PersonalSlotBaseline],
        allow_late: bool,
        device_id: str,
        stage: str | None = None,
        *,
        window_end: datetime | None = None,
        replay_id: str | None = None,
        measured: datetime | None = None,
        received: datetime | None = None,
    ) -> tuple[dict[str, Any], InterventionEvent | None]:
        row = gate.window[-1]
        p = row.point
        at = p.ts + MINUTE
        summary, trend, _, slow = await self.slow(at, p.consent_scope)
        _, slots, facts = await self.memories(at)
        config = await self.db.get(UserConfig, self.uid)
        dnd = (time(23), time(6))
        if config and config.dnd_start and config.dnd_end:
            try:
                dnd = (time.fromisoformat(config.dnd_start), time.fromisoformat(config.dnd_end))
            except ValueError:
                pass
        evaluation = evaluate_window(
            gate,
            result,
            pair[0],
            slots=slots,
            preparations=facts,
            context=slow,
            dnd=dnd,
            allow_awake_latenight_popup=allow_late,
            device_id=device_id,
        )
        decision = evaluation.decision
        decision.decision_id = stable_id(
            decision.decision_id,
            device_id,
            p.consent_scope,
            stage,
            decision.route.value,
            *result.sources,
        )
        if replay_id:
            decision.decision_id = stable_id(decision.decision_id, replay_id)
        if decision.popup_payload:
            decision.popup_payload.popup_id = decision.decision_id
        meta = {
            "device_id": device_id,
            "stage": stage,
            "event_id": decision.decision_id,
            "measured_at": (measured or at).isoformat(),
            "window_end": (window_end or at).isoformat(),
            "hr": p.hr,
            "rmssd": p.rmssd,
            "spo2": p.spo2,
            "quality": p.quality,
            "activity_state": p.activity.value,
            "deviation_tier": int(row.tier) if row.tier is not None else None,
            "z_hr": row.z_hr,
            "z_hrv": row.z_hrv,
            "d2": row.d2,
            "hr_baseline": pair[0].median_val,
            "rmssd_baseline": pair[1].median_val,
            "gate": result.reason,
            "safety_sources": list(result.sources),
            "safety_metrics": list(result.metrics),
            "extreme": row.extreme,
            "acute_ratio": result.acute_ratio,
            "sustained_ratio": result.sustained_ratio,
        }
        event, created = await self.save_evaluation(
            evaluation,
            meta,
            p.consent_scope,
            received=received,
            replay=bool(stage and self.demo),
            as_of=gate.as_of,
        )
        return {
            "event_id": event.decision_id,
            "decision": decision,
            "should_popup": event.should_popup,
            "status": event.status,
            "is_demo": self.demo,
            "latest": meta,
            "gate": asdict(result),
            "snapshot": evaluation.snapshot,
            "baselines": pair,
            "sleep": summary,
            "body_trend": trend,
            "evidence": evaluation.evidence,
            "popup_payload": event.popup_payload,
        }, event if created and event.should_popup else None
