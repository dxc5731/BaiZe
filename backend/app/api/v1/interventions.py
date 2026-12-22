"""Authenticated watch intervention delivery, persistence, and action receipts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.security import decode_access_token
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Device, User, UserDevice
from app.schemas.common import ApiResponse
from app.services.device_gateway import device_gateway

router = APIRouter()
POLL_WINDOW = timedelta(minutes=5)


@dataclass
class InterventionEventRecord:
    event_id: str
    user_id: str
    scene_key: str
    route: str
    popup_payload: dict[str, Any]
    is_demo: bool
    status: str = "decided"  # decided -> delivered -> accepted -> completed | dismissed
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    transitions: list[dict[str, Any]] = field(default_factory=list)
    last_action: str | None = None
    duration_sec: int | None = None
    pre_hr_bpm: float | None = None
    post_hr_bpm: float | None = None
    hr_delta_bpm: float | None = None
    feedback: str | None = None
    weight_delta: float | None = None
    completed_snapshot: dict[str, Any] | None = None


_EVENTS_BY_ID: dict[str, InterventionEventRecord] = {}
_USER_EVENT_ORDER: dict[str, list[str]] = {}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso_now() -> str:
    return _now_utc().astimezone().isoformat(timespec="milliseconds")


def _sha256_hex(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


async def _ensure_intervention_table(db: AsyncSession) -> None:
    await db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS intervention_events (
                decision_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                scene_key TEXT NOT NULL,
                route TEXT NOT NULL,
                status TEXT NOT NULL,
                transitions TEXT NOT NULL,
                popup_payload TEXT,
                duration_sec INTEGER,
                pre_hr_bpm REAL,
                post_hr_bpm REAL,
                hr_delta_bpm REAL,
                feedback TEXT,
                weight_delta REAL,
                is_demo INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                deleted_at TEXT
            )
            """
        )
    )


async def _persist_record_to_db(db: AsyncSession, rec: InterventionEventRecord) -> None:
    await _ensure_intervention_table(db)
    await db.execute(
        text(
            """
            INSERT INTO intervention_events (
                decision_id, user_id, scene_key, route, status, transitions, popup_payload,
                duration_sec, pre_hr_bpm, post_hr_bpm, hr_delta_bpm, feedback, weight_delta,
                is_demo, created_at, deleted_at
            ) VALUES (
                :decision_id, :user_id, :scene_key, :route, :status, :transitions, :popup_payload,
                :duration_sec, :pre_hr_bpm, :post_hr_bpm, :hr_delta_bpm, :feedback, :weight_delta,
                :is_demo, :created_at, NULL
            )
            ON CONFLICT(decision_id) DO UPDATE SET
                status = excluded.status,
                transitions = excluded.transitions,
                popup_payload = excluded.popup_payload,
                duration_sec = excluded.duration_sec,
                pre_hr_bpm = excluded.pre_hr_bpm,
                post_hr_bpm = excluded.post_hr_bpm,
                hr_delta_bpm = excluded.hr_delta_bpm,
                feedback = excluded.feedback,
                weight_delta = excluded.weight_delta
            """
        ),
        {
            "decision_id": rec.event_id,
            "user_id": rec.user_id,
            "scene_key": rec.scene_key,
            "route": rec.route,
            "status": rec.status,
            "transitions": json.dumps(rec.transitions, ensure_ascii=False),
            "popup_payload": json.dumps(rec.popup_payload, ensure_ascii=False),
            "duration_sec": rec.duration_sec,
            "pre_hr_bpm": rec.pre_hr_bpm,
            "post_hr_bpm": rec.post_hr_bpm,
            "hr_delta_bpm": rec.hr_delta_bpm,
            "feedback": rec.feedback,
            "weight_delta": rec.weight_delta,
            "is_demo": 1 if rec.is_demo else 0,
            "created_at": rec.created_at.isoformat(),
        },
    )
    await db.commit()


async def _load_record_from_db_if_missing(db: AsyncSession, event_id: str) -> InterventionEventRecord | None:
    if event_id in _EVENTS_BY_ID:
        return _EVENTS_BY_ID[event_id]
    await _ensure_intervention_table(db)
    res = await db.execute(
        text(
            """
            SELECT decision_id, user_id, scene_key, route, status, transitions, popup_payload,
                   duration_sec, pre_hr_bpm, post_hr_bpm, hr_delta_bpm, feedback, weight_delta,
                   is_demo, created_at
            FROM intervention_events
            WHERE decision_id = :eid AND deleted_at IS NULL
            """
        ),
        {"eid": event_id},
    )
    row = res.mappings().first()
    if not row:
        return None
    created = datetime.fromisoformat(row["created_at"]) if row["created_at"] else _now_utc()
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    rec = InterventionEventRecord(
        event_id=str(row["decision_id"]),
        user_id=str(row["user_id"]),
        scene_key=str(row["scene_key"]),
        route=str(row["route"]),
        popup_payload=json.loads(row["popup_payload"] or "{}"),
        is_demo=bool(row["is_demo"]),
        status=str(row["status"]),
        created_at=created,
        transitions=json.loads(row["transitions"] or "[]"),
        duration_sec=row["duration_sec"],
        pre_hr_bpm=row["pre_hr_bpm"],
        post_hr_bpm=row["post_hr_bpm"],
        hr_delta_bpm=row["hr_delta_bpm"],
        feedback=row["feedback"],
        weight_delta=row["weight_delta"],
    )
    if rec.status == "completed" and rec.pre_hr_bpm is not None and rec.post_hr_bpm is not None:
        comp_text = f"心率从{int(rec.pre_hr_bpm)}缓到{int(rec.post_hr_bpm)}啦，身体稳住了。还紧张的话来首页跟我语音聊聊。"
        rec.completed_snapshot = {
            "duration_sec": rec.duration_sec,
            "pre_hr_bpm": int(rec.pre_hr_bpm),
            "post_hr_bpm": int(rec.post_hr_bpm),
            "feedback_result": rec.feedback,
            "response": {
                "event_id": rec.event_id,
                "status": "completed",
                "hr_delta_bpm": rec.hr_delta_bpm,
                "weight_delta": rec.weight_delta,
                "duration_sec": rec.duration_sec,
                "feedback_result": rec.feedback,
                "completion_text": comp_text,
            },
        }
    _EVENTS_BY_ID[rec.event_id] = rec
    order = _USER_EVENT_ORDER.setdefault(rec.user_id, [])
    if rec.event_id not in order:
        order.append(rec.event_id)
    return rec


async def _auth_esp32_headers(
    db: AsyncSession,
    x_device_id: str | None,
    x_device_key: str | None,
) -> tuple[Device, str]:
    if not x_device_id or not x_device_key:
        raise HTTPException(status_code=401, detail="缺少 X-Device-Id 或 X-Device-Key 请求头")
    device = await db.scalar(
        select(Device).where(Device.device_id == x_device_id.strip(), Device.deleted_at.is_(None))
    )
    if device is None:
        raise HTTPException(status_code=403, detail="设备未注册或未绑定")

    svc_key = os.getenv("DEVICE_SERVICE_KEY", "")
    key_ok = False
    if device.device_key_hash:
        key_ok = hmac.compare_digest(_sha256_hex(x_device_key.strip()), device.device_key_hash)
    if not key_ok and svc_key and hmac.compare_digest(x_device_key.strip(), svc_key):
        if not device.device_key_hash:
            key_ok = True
    if not key_ok:
        raise HTTPException(status_code=401, detail="X-Device-Key 校验失败")

    uid = (device.default_user_id or "").strip()
    if not uid:
        uid = (
            await db.scalar(
                select(UserDevice.user_id)
                .where(UserDevice.device_id == device.id)
                .order_by(UserDevice.bound_at.asc())
                .limit(1)
            )
            or ""
        ).strip()
    if not uid:
        raise HTTPException(status_code=403, detail="设备尚未绑定账户")
    return device, uid


async def _resolve_caller_user_id(
    db: AsyncSession,
    authorization: str | None,
    x_device_id: str | None,
    x_device_key: str | None,
) -> str:
    if x_device_id or x_device_key:
        _, uid = await _auth_esp32_headers(db, x_device_id, x_device_key)
        return uid
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        payload = decode_access_token(token)
        if not payload or not payload.get("sub"):
            raise HTTPException(status_code=401, detail="无效的登录令牌")
        return str(payload["sub"])
    raise HTTPException(status_code=401, detail="需要设备凭证或登录态")


async def clear_pending_for_user(db: AsyncSession, user_id: str) -> int:
    cleared = 0
    for eid in _USER_EVENT_ORDER.get(user_id, []):
        rec = _EVENTS_BY_ID.get(eid)
        if rec and rec.status in {"decided", "delivered", "shown"} and rec.popup_payload.get("priority") != "critical":
            rec.status = "expired"
            rec.transitions.append({"at": _iso_now(), "to": "expired", "action": "scene_switch"})
            await _persist_record_to_db(db, rec)
            cleared += 1
    await _ensure_intervention_table(db)
    await db.execute(
        text(
            """
            UPDATE intervention_events
            SET status = 'expired'
            WHERE user_id = :uid AND deleted_at IS NULL AND status IN ('decided', 'delivered', 'shown')
            """
        ),
        {"uid": user_id},
    )
    await db.commit()
    return cleared


async def get_latest_pollable_event(db: AsyncSession, user_id: str) -> dict[str, Any] | None:
    now = _now_utc()
    for eid in reversed(_USER_EVENT_ORDER.get(user_id, [])):
        rec = _EVENTS_BY_ID.get(eid)
        if rec is None:
            continue
        if now - rec.created_at > POLL_WINDOW:
            continue
        if rec.status in {"decided", "delivered", "shown"}:
            if rec.status == "decided":
                rec.status = "delivered"
                rec.transitions.append({"at": _iso_now(), "to": "delivered", "action": "esp32_poll"})
                await _persist_record_to_db(db, rec)
            return {
                "event_id": rec.event_id,
                "popup_payload": rec.popup_payload,
                "is_demo": rec.is_demo,
            }

    # Fallback check in SQLite in case server restarted within 5-minute window
    await _ensure_intervention_table(db)
    res = await db.execute(
        text(
            """
            SELECT decision_id FROM intervention_events
            WHERE user_id = :uid AND deleted_at IS NULL AND status IN ('decided', 'delivered', 'shown')
            ORDER BY created_at DESC LIMIT 1
            """
        ),
        {"uid": user_id},
    )
    row = res.first()
    if row:
        rec = await _load_record_from_db_if_missing(db, str(row[0]))
        if rec and (now - rec.created_at <= POLL_WINDOW):
            if rec.status == "decided":
                rec.status = "delivered"
                rec.transitions.append({"at": _iso_now(), "to": "delivered", "action": "esp32_poll"})
                await _persist_record_to_db(db, rec)
            return {
                "event_id": rec.event_id,
                "popup_payload": rec.popup_payload,
                "is_demo": rec.is_demo,
            }
    return None


class InterventionActionRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=40)
    duration_sec: int | None = None
    pre_hr_bpm: int | None = None
    post_hr_bpm: int | None = None
    feedback_result: str | None = None
    demo_fast_forward: bool = False


async def apply_intervention_action_for_user(
    db: AsyncSession,
    user_id: str,
    event_id: str,
    req: InterventionActionRequest,
) -> dict[str, Any]:
    rec = await _load_record_from_db_if_missing(db, event_id)
    if rec is None or rec.user_id != user_id:
        raise HTTPException(status_code=404, detail="事件不存在或不属于当前账户")

    act = req.action.strip()
    allowed_button_actions = {
        str(b.get("action") or "")
        for b in (rec.popup_payload.get("buttons") or [])
        if isinstance(b, dict)
    }

    if act == "start_breathing":
        if not rec.popup_payload.get("breathing_guide") or "start_breathing" not in allowed_button_actions:
            raise HTTPException(status_code=422, detail="当前事件不包含呼吸引导")
        if rec.status in {"completed", "dismissed", "expired"}:
            raise HTTPException(status_code=409, detail="事件已结束，无法重复开启呼吸")
        if rec.status != "accepted":
            rec.status = "accepted"
            rec.last_action = act
            rec.transitions.append({"at": _iso_now(), "to": "accepted", "action": act})
            await _persist_record_to_db(db, rec)
        return {
            "event_id": rec.event_id,
            "status": "accepted",
            "hr_delta_bpm": None,
            "weight_delta": None,
            "duration_sec": None,
            "feedback_result": None,
        }

    if act == "breathing_completed":
        if not rec.popup_payload.get("breathing_guide"):
            raise HTTPException(status_code=422, detail="当前事件不包含呼吸引导")
        if req.feedback_result not in {"helpful", "no_effect", "unwell"}:
            raise HTTPException(status_code=422, detail="feedback_result 必须为 helpful / no_effect / unwell")
        if (
            req.pre_hr_bpm is None
            or req.post_hr_bpm is None
            or not (30 <= req.pre_hr_bpm <= 240)
            or not (30 <= req.post_hr_bpm <= 240)
        ):
            raise HTTPException(status_code=422, detail="心率范围不合法")
        min_dur = 6 if (req.demo_fast_forward or rec.is_demo) else 60
        if req.duration_sec is None or req.duration_sec < min_dur or req.duration_sec > 300:
            raise HTTPException(status_code=422, detail="呼吸练习时长不合法")

        sig = {
            "duration_sec": req.duration_sec,
            "pre_hr_bpm": req.pre_hr_bpm,
            "post_hr_bpm": req.post_hr_bpm,
            "feedback_result": req.feedback_result,
        }
        if rec.status == "completed":
            if rec.completed_snapshot and all(rec.completed_snapshot.get(k) == v for k, v in sig.items()):
                return dict(rec.completed_snapshot["response"])
            raise HTTPException(status_code=409, detail="呼吸事件已完成，禁止变更心率或反馈")
        if rec.status in {"dismissed", "expired"}:
            raise HTTPException(status_code=409, detail="事件已忽略或切幕过期，无法标记完成")

        hr_delta = float(req.pre_hr_bpm - req.post_hr_bpm)
        weight_delta = 0.15 if req.feedback_result == "helpful" else (-0.10 if req.feedback_result == "unwell" else 0.0)
        comp_text = f"心率从{req.pre_hr_bpm}缓到{req.post_hr_bpm}啦，身体稳住了。还紧张的话来首页跟我语音聊聊。"
        resp = {
            "event_id": rec.event_id,
            "status": "completed",
            "hr_delta_bpm": int(hr_delta) if hr_delta.is_integer() else hr_delta,
            "weight_delta": weight_delta,
            "duration_sec": req.duration_sec,
            "feedback_result": req.feedback_result,
            "completion_text": comp_text,
        }
        rec.status = "completed"
        rec.last_action = act
        rec.duration_sec = req.duration_sec
        rec.pre_hr_bpm = float(req.pre_hr_bpm)
        rec.post_hr_bpm = float(req.post_hr_bpm)
        rec.hr_delta_bpm = hr_delta
        rec.feedback = req.feedback_result
        rec.weight_delta = weight_delta
        rec.transitions.append(
            {
                "at": _iso_now(),
                "to": "completed",
                "action": act,
                "demo_fast_forward": bool(req.demo_fast_forward),
            }
        )
        rec.completed_snapshot = {**sig, "response": resp}
        await _persist_record_to_db(db, rec)
        return resp

    if act in allowed_button_actions or act in {"acknowledge", "snooze", "remeasure"}:
        if allowed_button_actions and act not in allowed_button_actions:
            raise HTTPException(status_code=422, detail=f"当前事件不支持动作 {act}")
        if rec.status in {"completed", "expired"}:
            raise HTTPException(status_code=409, detail="事件已完成或切幕过期")
        if rec.status == "dismissed" and rec.last_action and rec.last_action != act:
            raise HTTPException(status_code=409, detail="事件已按其他动作处理")
        if rec.status != "dismissed":
            rec.status = "dismissed"
            rec.last_action = act
            rec.transitions.append({"at": _iso_now(), "to": "dismissed", "action": act})
            await _persist_record_to_db(db, rec)
        return {
            "event_id": rec.event_id,
            "status": "dismissed",
            "hr_delta_bpm": None,
            "weight_delta": None,
            "duration_sec": None,
            "feedback_result": None,
        }

    raise HTTPException(status_code=422, detail=f"不支持的动作: {act}")


Db = Annotated[AsyncSession, Depends(get_db)]


class InterventionCreateRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=128)
    popup_payload: dict[str, Any]


@router.post("")
async def create_intervention(
    request: InterventionCreateRequest,
    db: Db,
    user: Annotated[User, Depends(get_current_user)],
):
    device = await db.scalar(
        select(Device)
        .join(UserDevice, UserDevice.device_id == Device.id)
        .where(Device.device_id == request.device_id, Device.deleted_at.is_(None),
               UserDevice.user_id == user.id, Device.default_user_id == user.id)
    )
    if device is None:
        raise HTTPException(status_code=404, detail="未找到当前账户主绑定的设备")
    await clear_pending_for_user(db, user.id)
    event_id = str(uuid.uuid4())
    event = InterventionEventRecord(
        event_id=event_id,
        user_id=user.id,
        scene_key="custom",
        route="watch_popup",
        popup_payload={**request.popup_payload, "popup_id": event_id},
        is_demo=False,
        transitions=[{"at": _iso_now(), "to": "decided", "action": "created"}],
    )
    await _persist_record_to_db(db, event)
    _EVENTS_BY_ID[event_id] = event
    _USER_EVENT_ORDER.setdefault(user.id, []).append(event_id)
    payload = {"event_id": event_id, "popup_payload": event.popup_payload, "is_demo": False}
    if device_gateway.is_online(device.device_id):
        await device_gateway.send_command(device.device_id, "command.watch_popup", payload)
    return ApiResponse(data=payload)


@router.get("/esp32/poll")
async def esp32_poll_interventions(
    db: Db,
    x_device_id: Annotated[str | None, Header(alias="X-Device-Id")] = None,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
):
    _, uid = await _auth_esp32_headers(db, x_device_id, x_device_key)
    data = await get_latest_pollable_event(db, uid)
    return ApiResponse(code=0, data=data, msg="")


@router.post("/{event_id}/action")
async def esp32_intervention_action(
    event_id: str,
    payload: InterventionActionRequest,
    db: Db,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    x_device_id: Annotated[str | None, Header(alias="X-Device-Id")] = None,
    x_device_key: Annotated[str | None, Header(alias="X-Device-Key")] = None,
):
    uid = await _resolve_caller_user_id(
        db, authorization, x_device_id, x_device_key
    )
    res = await apply_intervention_action_for_user(db, uid, event_id, payload)
    return ApiResponse(code=0, data=res, msg="")


async def handle_ws_watch_popup_action(device_id: str, message: dict[str, Any]) -> dict[str, Any]:
    msg_id = str(message.get("message_id") or "")
    payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
    event_id = str(payload.get("event_id") or "").strip()
    if not event_id:
        return {"type": "watch.error", "code": 422, "message_id": msg_id, "msg": "缺少 event_id"}

    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id, Device.deleted_at.is_(None)))
        uid = (device.default_user_id or "").strip() if device else ""
        if not uid and device:
            uid = (
                await db.scalar(
                    select(UserDevice.user_id).where(UserDevice.device_id == device.id).limit(1)
                )
                or ""
            ).strip()
        if not uid:
            return {"type": "watch.error", "code": 403, "message_id": msg_id, "msg": "设备未绑定"}

        try:
            req = InterventionActionRequest(
                action=str(payload.get("action") or ""),
                duration_sec=payload.get("duration_sec"),
                pre_hr_bpm=payload.get("pre_hr_bpm"),
                post_hr_bpm=payload.get("post_hr_bpm"),
                feedback_result=payload.get("feedback_result"),
                demo_fast_forward=bool(payload.get("demo_fast_forward")),
            )
            data = await apply_intervention_action_for_user(db, uid, event_id, req)
            return {"type": "watch.ack", "message_id": msg_id, "payload": data}
        except HTTPException as exc:
            return {"type": "watch.error", "code": exc.status_code, "message_id": msg_id, "msg": str(exc.detail)}
