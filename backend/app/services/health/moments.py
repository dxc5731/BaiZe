"""Classify one post, then persist a single wearable decision in the owner's transaction."""

import asyncio
import hashlib
from uuid import uuid4

from fastapi import HTTPException
from intervention_kernel.moments import decide_moment
from intervention_kernel.pipeline import Evaluation
from kernel_a import fuse_with_report
from shared.models import Evidence

from app.models import InterventionEvent, Memory, StateSnapshot
from app.services.evidence import _lock_owner
from app.services.workflow_orchestrator import orchestrator

from .context import ASSETS, HealthContextAssembler, _encode, prepare_images
from .demo import STAGES, HealthDemoService
from .schemas import MomentEventIn, StageOptions
from .store import stable_id

POSTS = {
    "stage_3_milktea": (
        "milktea_cake",
        "改代码改得头秃，点杯全糖奶茶配块奶油蛋糕回回血。",
        "high_sugar_diet",
    ),
    "stage_4_gaming": (
        "latenight_gaming",
        "这把逆风翻盘太刺激了，手还在抖，趁手感好再冲一把！",
        "late_night_gaming",
    ),
}


async def record_moment(db, uid, data: MomentEventIn | None = None, *, stage=None, options=None):
    if stage:
        asset, caption, _ = POSTS[stage]
        image, sample = await asyncio.to_thread(_encode, ASSETS / (asset + ".png"))
        images, hints = [image], asset
        data = MomentEventIn(
            caption=caption, is_demo=True, client_time=STAGES[stage], moment_id=options.moment_id
        )
    else:
        mm, hints, sample = await prepare_images(db, uid, data.attachments, data.multimodal)
        images = mm["image_urls"]
    fingerprint = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    scene = await orchestrator.classify_scene(data.caption, images, hints, sample)
    await _lock_owner(db, uid)
    demo = data.is_demo
    if (
        demo
        and not stage
        and data.active_user_moment
        and await db.get(Memory, stable_id(uid, "m-meet"))
    ):
        stage = next(
            (
                key
                for key, (_, _, name) in POSTS.items()
                if name == scene.scene and (not data.client_time or data.client_time == STAGES[key])
            ),
            None,
        )
    event_id = stable_id(uid, demo, "moment", data.moment_id or uuid4())
    existing = await db.get(InterventionEvent, event_id)
    if existing and not (options and options.reset):
        if existing.deleted_at:
            raise HTTPException(409, "该记录授权已撤回")
        saved = await db.get(StateSnapshot, existing.snapshot_id)
        if (
            not saved
            or saved.deleted_at
            or saved.snapshot["health"].get("fingerprint") != fingerprint
        ):
            raise HTTPException(409, "请为新的图文使用独立 moment_id")
        metadata = {
            key: value for key, value in saved.snapshot["health"].items() if key != "fingerprint"
        }
        return {
            **metadata,
            "event_id": event_id,
            "is_demo": demo,
            "status": existing.status,
            "duplicate": True,
            "should_popup": existing.should_popup,
            "popup_payload": existing.popup_payload,
        }, None
    base = {}
    if stage:
        base, _ = await HealthDemoService(db, uid).advance(stage, options or StageOptions())
        base["passive_decision"] = base["decision"]
    assembler = HealthContextAssembler(db, uid, demo)
    moment = {
        "active_user_moment": data.active_user_moment,
        "caption": data.caption,
        "moment_id": event_id,
        "consent_scope": data.consent_scope,
    }
    scene, ctx, _, at = await assembler.assemble(scene, data.client_time, None, moment=moment)
    evidence = [Evidence.model_validate(row) for row in ctx["evidences"] + ctx.get("weekly", [])]
    snapshot = fuse_with_report(uid, evidence, window="today", now_ts=at.isoformat()).snapshot
    decision = decide_moment(
        uid, demo, event_id, at, scene, ctx, active=data.active_user_moment, caption=data.caption
    )
    info = {
        "scene": scene.scene,
        "visual_fact": scene.visual_fact,
        "active_user_moment": data.active_user_moment,
        "phone_message_created": False,
        "facts": ctx["facts"],
        "segment_id": ctx["segment_id"],
        "baseline_id": ctx["baseline_id"],
    }
    event, created = await assembler.save_evaluation(
        Evaluation(decision, snapshot, evidence),
        {**info, "fingerprint": fingerprint},
        data.consent_scope,
        source="moment",
        replay=bool(stage and demo),
    )
    return {
        **base,
        **info,
        "event_id": event_id,
        "status": event.status,
        "is_demo": demo,
        "decision": decision,
        "latest": ctx["live"],
        "snapshot": snapshot,
        "sleep": ctx["sleep"],
        "body_trend": ctx["body_trend"],
        "should_popup": event.should_popup,
        "popup_payload": event.popup_payload,
        "evidence": evidence,
    }, event if created and event.should_popup else None
