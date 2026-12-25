from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import model_validator
from shared.models import ConsentScope
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import bearer_scheme, get_current_user, get_db
from app.api.v1.device_ws import _device_key_matches
from app.models import (
    BodyMeasurement,
    Device,
    InterventionEvent,
    Memory,
    PhysioBaseline,
    PhysioDailySummary,
    PhysioSegment,
    Star,
    StateSnapshot,
    User,
)
from app.models.base import ActionFeedback, Message, Report, utcnow
from app.models.health import HealthFact, HealthRevocation, WatchContribution
from app.schemas.common import ApiResponse
from app.services.evidence import _lock_owner, revoke_evidence
from app.services.health.contract_v2 import HealthEnvelope, process
from app.services.health.demo import HealthDemoService
from app.services.health.events import bound_owner, handle_action, poll, publish
from app.services.health.fusion_service import clear_fusion_state
from app.services.health.moments import POSTS, record_moment
from app.services.health.pairing import ensure_demo_pair
from app.services.health.schemas import (
    BodyIn,
    MomentEventIn,
    Revoke,
    StageOptions,
    WatchAction,
)
from app.services.health.store import HealthStore, demo_mode

router = APIRouter()
Db = Annotated[AsyncSession, Depends(get_db)]
Account = Annotated[User, Depends(get_current_user)]


async def watch_owner(
    request: Request,
    db: Db,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    device_id: str | None = None,
    x_device_key: str | None = Header(None),
):
    if credentials:
        return (await get_current_user(credentials, db)).id
    hardware = device_id or request.headers.get("x-device-id")
    device = (
        await db.scalar(sa.select(Device).filter_by(device_id=hardware, deleted_at=None))
        if hardware
        else None
    )
    if not device or not x_device_key or not _device_key_matches(device, x_device_key):
        raise HTTPException(401, "需要绑定设备凭证或登录令牌")
    request.state.hardware = hardware
    return await bound_owner(db, device)


Owner = Annotated[str, Depends(watch_owner)]


async def commit_result(db, pair):
    response, event = pair
    await db.commit()
    if event is not None:
        await publish(db, event)
        if event.status == "expired":
            response.update(status="expired", should_popup=False, popup_payload=None)
            if (response.get("safety_action") or {}).get("event_id") == event.decision_id:
                response["safety_action"] = None
            decision = response.get("decision")
            if decision is not None:
                decision.should_popup = False
                decision.popup_payload = None
                decision.route = type(decision.route).observe_quietly
                decision.suppression_reason = "expired"
    return ApiResponse(data=response)


async def submit(db, uid, data):
    await _lock_owner(db, uid)
    result = await process(db, uid, data)
    return await commit_result(db, result)


class SnapshotEnvelope(HealthEnvelope):
    @model_validator(mode="before")
    @classmethod
    def as_window(cls, value):
        if isinstance(value, dict):
            return {**value, "samples": [value]}
        return value


def assessment_params(
    device_id: Annotated[str, Query(min_length=1, max_length=64)] = "watch",
    is_demo: bool = False,
    target: Literal[
        "current_resting_load", "resting_window_summary", "sleep_3d", "weight_14d"
    ] = "current_resting_load",
    consent_scope: ConsentScope = ConsentScope.local_only,
):
    return HealthEnvelope(
        device_id=device_id, is_demo=is_demo, target=target, consent_scope=consent_scope
    )


@router.get("/wearables/assessment")
async def assessment(
    request: Request,
    uid: Owner,
    db: Db,
    params: Annotated[HealthEnvelope, Depends(assessment_params)],
):
    params.device_id = getattr(request.state, "hardware", params.device_id)
    result, _ = await process(db, uid, params, read_only=True)
    return ApiResponse(data=result)


@router.post("/wearables/snapshot")
async def snapshot(request: Request, data: SnapshotEnvelope, uid: Owner, db: Db):
    data.device_id = getattr(request.state, "hardware", data.device_id)
    return await submit(db, uid, data)


@router.post("/wearables/stream-window")
async def stream_window(request: Request, data: HealthEnvelope, uid: Owner, db: Db):
    data.device_id = getattr(request.state, "hardware", data.device_id)
    return await submit(db, uid, data)


@router.post("/wearables/body-measurements")
async def body_measurements(data: BodyIn, uid: Owner, db: Db):
    await _lock_owner(db, uid)
    if await db.get(HealthRevocation, (uid, data.is_demo, data.consent_scope)):
        raise HTTPException(403, "体征授权已撤回")
    trend = await HealthStore(db, uid, data.is_demo).add_body(data.record(uid))
    await db.commit()
    return ApiResponse(data=trend)


@router.post("/wearables/moment-event")
async def moment_event(data: MomentEventIn, user: Account, db: Db):
    await _lock_owner(db, user.id)
    if await db.get(HealthRevocation, (user.id, data.is_demo, data.consent_scope)):
        raise HTTPException(403, "授权已撤回")
    return await commit_result(db, await record_moment(db, user.id, data))


@router.get("/wearables/overview")
async def overview(user: Account, db: Db, is_demo: bool | None = None):
    service = HealthStore(db, user.id, await demo_mode(db, user.id, is_demo))
    return ApiResponse(data=await service.overview())


@router.delete("/wearables/demo-data")
async def clear_demo(user: Account, db: Db):
    await _lock_owner(db, user.id)
    await HealthDemoService(db, user.id).clear()
    await db.commit()
    return ApiResponse(data={"cleared": True})


@router.get("/interventions/esp32/pairing-info")
async def pairing_info(request: Request, response: Response, user: Account, db: Db):
    await _lock_owner(db, user.id)
    info = await ensure_demo_pair(db, user.id, request)
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return ApiResponse(data=info)


@router.post("/wearables/consent-revoke")
async def revoke(data: Revoke, user: Account, db: Db):
    scope = {"user_id": user.id, "is_demo": data.is_demo}
    revoked = await revoke_evidence(db, **scope, consent_scope=data.consent_scope)
    now = utcnow()
    await db.merge(HealthRevocation(**scope, consent_scope=data.consent_scope, revoked_at=now))
    await clear_fusion_state(db, {**scope, "consent_scope": data.consent_scope})
    await db.execute(sa.delete(HealthFact).filter_by(**scope, consent_scope=data.consent_scope))
    for model in (
        BodyMeasurement,
        PhysioDailySummary,
        PhysioBaseline,
        PhysioSegment,
        InterventionEvent,
        StateSnapshot,
    ):
        values = {"deleted_at": now}
        if model == StateSnapshot:
            values["expires_at"] = now
        await db.execute(
            sa.update(model).filter_by(**scope, consent_scope=data.consent_scope).values(**values)
        )
    # v1 reports have no per-field lineage; discard derived cached reports on revoke.
    await db.execute(sa.update(Report).filter_by(**scope).values(deleted_at=now))
    if data.is_demo and data.consent_scope == "local_only":
        for model in (Memory, Star, Message, Report, ActionFeedback):
            await db.execute(sa.update(model).filter_by(**scope).values(deleted_at=now))
    await db.execute(
        sa.delete(WatchContribution).filter_by(**scope, consent_scope=data.consent_scope)
    )
    await db.commit()
    return ApiResponse(data={"revoked": len(revoked)})


@router.get("/interventions/esp32/poll")
async def poll_popup(request: Request, db: Db, uid: Owner, is_demo: bool = False):
    demo_device = getattr(request.state, "hardware", None) == "baize-demo-esp32-" + uid
    return ApiResponse(data=await poll(db, uid, is_demo or demo_device))


@router.post("/interventions/{event_id}/action")
async def action(event_id: str, data: WatchAction, uid: Owner, db: Db):
    return ApiResponse(data=await handle_action(db, uid, event_id, data))


@router.post("/interventions/demo/linche/{stage}")
async def demo_stage(
    stage: str,
    request: Request,
    response: Response,
    user: Account,
    db: Db,
    options: StageOptions | None = None,
):
    await _lock_owner(db, user.id)
    if await db.get(HealthRevocation, (user.id, True, "local_only")):
        raise HTTPException(403, "演示授权已撤回")
    options = options or StageOptions()
    if stage in POSTS:
        return await commit_result(
            db, await record_moment(db, user.id, stage=stage, options=options)
        )
    result, event = await HealthDemoService(db, user.id).advance(stage, options)
    if stage == "seed":
        result["pairing"] = await ensure_demo_pair(db, user.id, request)
        response.headers["Cache-Control"] = "no-store"
    return await commit_result(db, (result, event))
