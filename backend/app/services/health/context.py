import asyncio
import base64
import hashlib
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import sqlalchemy as sa
from fastapi import HTTPException
from health_kernel.policy import POLICY
from intervention_kernel.habit_matcher import retrieve_competence_evidences
from PIL import Image, ImageOps
from shared.health_models import LOCAL
from shared.models import Evidence

from app.models import (
    ActionCard,
    ActionFeedback,
    EvidenceLedger,
    InterventionEvent,
    Memory,
    PhysioBaseline,
    PhysioSegment,
)
from app.models.base import UploadedFile, utcnow
from app.services.evidence import append_evidence
from app.workflows.contracts import EventSceneContext

from .store import HealthStore, stable_id

ASSETS = Path(__file__).resolve().parents[2] / "watch_stage" / "samples" / "demo_assets"


def _encode(path):
    try:
        with Image.open(path) as image:
            if image.width * image.height > 24000000:
                raise ValueError("oversize image")
            image.thumbnail((1024, 1024))
            out = BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(
                out, "JPEG", quality=80, optimize=True
            )
    except (Image.DecompressionBombError, ValueError, OSError) as exc:
        raise HTTPException(422, "无法解析图片或尺寸过大") from exc
    digest = hashlib.sha256(path.read_bytes()).digest()
    sample = None
    for name, scene in [
        ("milktea_cake", "high_sugar_diet"),
        ("latenight_gaming", "late_night_gaming"),
    ]:
        ref = ASSETS / (name + ".png")
        if ref.is_file() and hashlib.sha256(ref.read_bytes()).digest() == digest:
            sample = scene
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii"), sample


async def prepare_images(db, uid, attachments, multimodal):
    from app.api.v1.uploads import UPLOAD_ROOT

    mm = dict(multimodal or {})
    refs = list(mm.get("image_urls") or [])
    hints = [str(mm.get(k, "")) for k in ("tags", "scene", "image_tags", "labels")]
    for item in attachments or []:
        if isinstance(item, str):
            item = {"url": item}
        mime = str(item.get("type") or item.get("content_type") or item.get("mime_type") or "")
        if mime and "image" not in mime and mime not in ("photo", "hd_capture"):
            continue
        url = item.get("url") or item.get("image_url")
        if not url and item.get("filename"):
            url = "/static/image/" + str(item["filename"])
        if url:
            refs.append(url)
        hints.extend(
            str(item.get(k, "")) for k in ("tags", "original_name", "label", "scene", "description")
        )
        if item.get("is_hd_capture") or mime == "hd_capture":
            mm["is_hd_capture"] = True
    images = []
    sample = None
    for url in list(dict.fromkeys(x for x in refs if isinstance(x, str)))[:3]:
        path = urlsplit(url).path
        if path.startswith("/static/image/"):
            file = await db.scalar(
                sa.select(UploadedFile).filter_by(
                    user_id=uid, kind="image", url=path, deleted_at=None
                )
            )
            if not file:
                raise HTTPException(404, "图片不存在或无访问权限")
            folder = (UPLOAD_ROOT / "image").resolve()
            target = (folder / file.filename).resolve()
            if target.parent != folder or not target.is_file():
                raise HTTPException(404, "本地图片缺失")
            uri, matched = await asyncio.to_thread(_encode, target)
            images.append(uri)
            hints.append(file.original_name or "")
            sample = sample or matched
        elif url.startswith(("https://", "http://", "data:image/")):
            images.append(url)
    mm["image_urls"] = images
    return mm, " ".join(hints), sample


class HealthContextAssembler(HealthStore):
    async def feedback(self):
        rows = await self.db.execute(
            sa.select(ActionCard.code, ActionFeedback.result)
            .join(ActionFeedback, ActionFeedback.action_card_id == ActionCard.id)
            .where(
                ActionFeedback.user_id == self.uid,
                ActionFeedback.is_demo == self.demo,
                ActionFeedback.deleted_at.is_(None),
            )
            .order_by(ActionFeedback.created_at.desc())
            .limit(50)
        )
        return [{"code": code, "result": result} for code, result in rows]

    async def breathing_result(self, at):
        row = await self.db.scalar(
            self.query(InterventionEvent)
            .where(
                InterventionEvent.status == "completed",
                InterventionEvent.action_card_code == "AC-BREATHE-60S",
                InterventionEvent.evaluated_at <= at,
            )
            .order_by(InterventionEvent.evaluated_at.desc(), InterventionEvent.created_at.desc())
            .limit(1)
        )
        if not row or row.pre_hr_bpm is None or row.post_hr_bpm is None:
            return None
        return {
            "event_id": row.decision_id,
            "pre_hr_bpm": row.pre_hr_bpm,
            "post_hr_bpm": row.post_hr_bpm,
            "hr_delta_bpm": row.hr_delta_bpm,
            "duration_sec": row.duration_sec,
            "evaluated_at": row.evaluated_at.astimezone(LOCAL).isoformat(),
            "competence_evidence_ids": row.competence_evidence_ids,
            "memory_ids": row.matched_memory_ids,
        }

    async def active_segment(self, at, live):
        query = self.query(PhysioSegment).where(
            PhysioSegment.start_ts < at, PhysioSegment.end_ts >= at - timedelta(minutes=15)
        )
        if live:
            query = query.where(PhysioSegment.device_id == live["device_id"])
        else:
            query = query.where(PhysioSegment.end_ts <= at)
        segment = await self.db.scalar(query.order_by(PhysioSegment.end_ts.desc()).limit(1))
        if not segment:
            return live
        base = await self.db.scalar(
            self.query(PhysioBaseline).filter_by(
                metric_type="heart_rate",
                rhythm_slot=segment.rhythm_slot,
                is_weekend=segment.local_date.weekday() >= 5,
            )
        )
        return {
            "device_id": segment.device_id,
            "hr": segment.hr_median,
            "quality": segment.signal_quality_avg,
            "activity_state": segment.activity_state,
            "deviation_tier": segment.deviation_tier,
            "hr_baseline": base.median_val if base else None,
            **live,
            "segment_id": segment.segment_id,
            "baseline_id": base.id if base else None,
            "consent_scope": segment.consent_scope,
        }

    async def assemble(self, scene, client_time, device, *, moment=None, question=""):
        latest = await self.latest()
        if client_time and client_time.tzinfo is None:
            client_time = client_time.replace(tzinfo=LOCAL)
        at = ((client_time if self.demo else None) or utcnow()).astimezone(LOCAL)
        overview = moment is None and any(
            k in question
            for k in ("最近身体", "身体状态", "近况", "最近状态", "最近怎么样", "最近我怎么样")
        )
        if self.demo and not client_time and latest:
            at = latest.ts.astimezone(LOCAL)
        # A new home question can follow an earlier replay. Use the last complete
        # afternoon for retrospective questions, keeping explicit times authoritative.
        retrospective = overview or (
            moment is None
            and scene.scene == "high_sugar_diet"
            and any(k in question for k in ("下午", "困", "提神"))
        )
        if self.demo and not client_time and (retrospective or not latest):
            from .demo import STAGES

            marker = await self.db.get(Memory, stable_id(self.uid, "m-meet"))
            if marker and not marker.deleted_at:
                at = STAGES["stage_4_gaming"]
                if retrospective and not overview:
                    at = (at - timedelta(days=1)).replace(hour=15, minute=30)
        live = (
            latest.snapshot["health"]
            if latest and -60 < (at - latest.ts).total_seconds() < 900
            else {}
        )
        live = await self.active_segment(at, live)
        if not self.demo and (live or device):
            from .contract_v2 import HealthEnvelope, process
            from .fusion_service import save_references

            device = dict(device or {})
            raw_refs = device.pop("context_refs", [])
            refs = (
                [ref for ref in raw_refs[:64] if isinstance(ref, str) and 0 < len(ref) <= 36]
                if isinstance(raw_refs, list)
                else []
            )
            requested_device = device.get("device_id")
            source_device = (
                requested_device
                if isinstance(requested_device, str) and 0 < len(requested_device) <= 64
                else live.get("device_id") or "watch"
            )
            consent = live.get("consent_scope", "local_only")
            params = HealthEnvelope(device_id=source_device, consent_scope=consent)
            if refs:
                from app.models.health import HealthRevocation
                from app.services.evidence import _lock_owner

                await _lock_owner(self.db, self.uid)
                if not await self.db.get(HealthRevocation, (self.uid, False, consent)):
                    await save_references(
                        self.db, {**self.scope, "consent_scope": consent}, source_device, refs
                    )
            current, _ = await process(self.db, self.uid, params, read_only=True)
            hr_facts = [fact for fact in current["facts"] if fact["metric"] == "hr"]
            if not hr_facts or current["conflict_status"] != "none":
                live = {}
            else:
                last = hr_facts[-1]
                live = {
                    "device_id": last["device_id"],
                    "hr": last["value"],
                    "activity_state": last["activity_state"],
                    "quality": POLICY.min_sqi,
                    "segment_id": last["id"],
                    "source_event_id": last["source_event_id"],
                    "measured_at": last["measured_at"].isoformat(),
                    "consent_scope": consent,
                }
        sleep, trend, records, _ = await self.slow(at)
        rows, slots, efforts = await self.memories(at)
        active = [s for s in slots if s.matches(at) and s.kind == "pressure"]
        rest = live.get("activity_state") == "rest" and live.get("quality", 0) >= 0.5
        # Only persisted, scoped observations may enter health narration.
        device = {
            k: v
            for k, v in (device or {}).items()
            if k not in ("heart_rate_bpm", "spo2_pct", "rmssd", "stress_index")
        }
        hr = live.get("hr") if rest else None
        if (
            not overview
            and moment is None
            and scene.scene == "general_chat"
            and (at.hour >= 23 or at.hour < 6)
            and (
                (sleep and sleep.avg_sleep_3d_min is not None and sleep.avg_sleep_3d_min < 330)
                or (rest and live.get("deviation_tier") == 2)
            )
        ):
            scene = EventSceneContext(scene="late_night_gaming", source="time")
        elif (
            not overview
            and moment is None
            and scene.scene == "general_chat"
            and active
            and rest
            and live.get("deviation_tier") == 2
        ):
            scene = EventSceneContext(scene="academic_checkin", source="time")
        ctx = {"is_demo": self.demo, "facts": [], "evidences": [], "memory_ids": []}
        ctx["live"] = live
        ctx["sleep"] = sleep.model_dump(mode="json") if sleep else None
        ctx["body_trend"] = trend.model_dump(mode="json") if trend else None
        ctx["segment_id"] = live.get("segment_id")
        ctx["baseline_id"] = live.get("baseline_id")
        if moment is None:
            ctx["breathing"] = await self.breathing_result(at)
        facts = ctx["facts"]
        relevant = []
        ctx["overview"] = overview
        if overview or scene.scene == "high_sugar_diet":
            if trend and trend.delta_14d_kg is not None:
                label = {"rising": "上升", "falling": "下降", "stable": "相对平稳"}[trend.trend]
                ctx["weight"] = (
                    f"体脂秤近14天记录{len(records)}次，从{records[0].weight_kg:.1f}到{trend.weight_kg:.1f} kg，累计{trend.delta_14d_kg:+.1f} kg，趋势{label}"
                )
                facts.append(ctx["weight"])
                relevant.append("body_trend")
            goal = next(
                (
                    m
                    for m in rows
                    if any(
                        word in m.content for word in ("控糖", "血脂", "血糖", "减糖", "体重管理")
                    )
                ),
                None,
            )
            if goal:
                ctx["goal"] = goal.content
                ctx["memory_ids"].append(goal.id)
                facts.append(goal.content)
        if hr and (overview or scene.scene in ("late_night_gaming", "academic_checkin")):
            phrase = (
                f"当前心率 {hr:g} bpm"
                if self.demo
                else f"{live['measured_at']} 记录的心率为 {hr:g} bpm"
            )
            if (
                rest
                and live.get("hr") == hr
                and live.get("deviation_tier") == 2
                and live.get("hr_baseline")
            ):
                phrase += f"，高于同时段静息基线 {live['hr_baseline']:.0f} bpm，偏高[+2档]"
            facts.append(phrase)
            if self.demo and hr == live.get("hr"):
                relevant.append("heart_rate")
            elif live.get("source_event_id"):
                ctx["observed_facts"] = [
                    {
                        "id": live["segment_id"],
                        "source_event_id": live["source_event_id"],
                        "value": hr,
                        "unit": "bpm",
                        "origin": "observed",
                        "measured_at": live["measured_at"],
                    }
                ]
                ctx["historical_vitals_only"] = True
        if (
            sleep
            and sleep.avg_sleep_3d_min is not None
            and (
                overview
                or scene.scene == "late_night_gaming"
                or (
                    scene.scene == "high_sugar_diet"
                    and any(k in question for k in ("困", "提神", "累", "熬夜"))
                )
            )
        ):
            facts.append(
                f"近3日平均睡眠 {sleep.avg_sleep_3d_min / 60:.1f} 小时，滚动睡眠债 {sleep.rolling_debt_min:.0f} 分钟"
            )
            relevant.append("sleep")
        if moment is None and (overview or scene.scene == "academic_checkin"):
            breathing = ctx.get("breathing")
            if breathing:
                facts.append(
                    f"最近呼吸练习心率从{breathing['pre_hr_bpm']:g}到{breathing['post_hr_bpm']:g}"
                )
            related = active or [
                slot
                for slot in slots
                if slot.kind == "pressure"
                and (
                    slot.topic in question
                    or (breathing and slot.memory_id in breathing["memory_ids"])
                )
            ]
            if related:
                slot = related[0]
                ctx["memory_ids"].append(slot.memory_id)
                facts.extend(m.content for m in rows if m.id == slot.memory_id)
                dates = {f.evidence_id: f.ts.astimezone(LOCAL) for f in efforts}
                ctx["efforts"] = []
                for eid, phrase in reversed(
                    retrieve_competence_evidences(slot.topic, at, efforts)[:2]
                ):
                    weekday = "一二三四五六日"[dates[eid].weekday()]
                    fact = f"周{weekday}" + phrase
                    ctx["efforts"].append(fact)
                    facts.append(fact)
                    ctx["memory_ids"].append(eid)
        if scene.scene == "exercise_checkin" and live.get("activity_state") in (
            "exercise",
            "epoc_recovery",
        ):
            facts.append("手表刚记录到运动或恢复状态")
        if rest and self.demo:
            device = dict(device or {})
            device.setdefault("device_id", live["device_id"])
            if live.get("hr") and self.demo:
                device.setdefault("heart_rate_bpm", round(live["hr"]))
            if live.get("spo2") is not None:
                device.setdefault("spo2_pct", round(live["spo2"]))
            ctx["personal_hr_rest"] = live.get("hr_baseline")
        ctx["local_only"] = not self.demo and live.get("consent_scope") == "local_only"
        parents = []
        for kind in relevant:
            # Sleep summaries are already deduplicated by local date. Never replay
            # old safety flags or old heart-rate peaks as the current reading.
            age = {
                "body_trend": timedelta(days=14),
                "sleep": timedelta(days=7),
                "heart_rate": timedelta(minutes=15),
            }[kind]
            rows = await self.db.scalars(
                self.query(EvidenceLedger)
                .where(
                    EvidenceLedger.status == "active",
                    EvidenceLedger.type == kind,
                    EvidenceLedger.ts <= at,
                    EvidenceLedger.ts > at - age,
                )
                .order_by(EvidenceLedger.ts.desc(), EvidenceLedger.created_at.desc())
                .limit(7 if kind == "sleep" else 1)
            )
            for index, ledger in enumerate(rows):
                ev = Evidence.model_validate(
                    {
                        **ledger.__dict__,
                        "ts": ledger.ts.isoformat(),
                        "created_at": ledger.created_at.isoformat(),
                    }
                )
                if not self.demo and ledger.consent_scope == "local_only":
                    ctx["local_only"] = True
                ctx.setdefault("weekly" if index else "evidences", []).append(
                    ev.model_dump(mode="json")
                )
                parents.append(ev.evidence_id)
        if moment is not None or scene.scene != "general_chat" or scene.visual_fact:
            ev = Evidence(
                **self.scope,
                evidence_id=str(uuid4()),
                ts=at.isoformat(),
                source="app",
                modality="image" if scene.source in ("vision", "sample", "metadata") else "text",
                type="event_scene",
                dimension="d5",
                claim=scene.visual_fact or scene.scene,
                value={
                    "scene": scene.scene,
                    "intent": scene.scene,
                    "source": scene.source,
                    **(moment or {}),
                },
                confidence=0.9 if scene.source in ("vision", "sample") else 0.65,
                consent_scope=(moment or {}).get("consent_scope", "local_only"),
                parent_evidence_ids=parents,
            )
            await append_evidence(self.db, ev)
            ctx["evidences"].append(ev.model_dump(mode="json"))
        return scene, ctx, device or None, at
