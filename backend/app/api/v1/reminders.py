import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, Reminder, Star, UserConfig, UserDevice, UserProfile
from app.schemas.common import ApiResponse
from app.schemas.reminder import (
    CarePlanOut,
    CarePlanRequest,
    ReminderAck,
    ReminderCreate,
    ReminderOut,
    ReminderStatusUpdate,
    ReminderUpdate,
)
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.workflows.care_plan_workflow import care_plan_workflow
from app.workflows.contracts import DeviceContext, RecentStarSummary, UserConfigSnapshot
from app.workflows.extended_contracts import WF4Input

router = APIRouter()

_VALID_CARE_LEVELS = {"quiet", "medium", "warm", "moderate", "off"}
_CANCELLABLE_REMINDER_STATUSES = {"pending", "due", "sent", "delivered", "timeout_pushed_app"}


# 统一按 UTC 存储；无时区的入参视为 UTC，便于调度器比较
def _to_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _bound_device_or_404(db: AsyncSession, device_hw_id: str, user_id: str) -> Device:
    """按硬件 device_id 查设备，并校验已绑定当前用户。"""
    device = await db.scalar(select(Device).where(Device.device_id == device_hw_id))
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    bound = await db.scalar(
        select(UserDevice.id).where(
            UserDevice.user_id == user_id,
            UserDevice.device_id == device.id,
        )
    )
    if bound is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    return device


async def _hardware_id_map(db: AsyncSession, db_ids: set[str]) -> dict[str, str]:
    """devices.id(UUID) -> 硬件 device_id。"""
    if not db_ids:
        return {}
    rows = await db.execute(select(Device.id, Device.device_id).where(Device.id.in_(db_ids)))
    return {row[0]: row[1] for row in rows.all()}


def _to_out(reminder: Reminder, hardware_ids: dict[str, str]) -> ReminderOut:
    """显式映射，避免把数据库 UUID 当作 device_id 暴露出去。"""
    hardware_id = hardware_ids.get(reminder.device_id) if reminder.device_id else None
    return ReminderOut(
        id=reminder.id,
        user_id=reminder.user_id,
        device_id=hardware_id,
        type=reminder.type,
        trigger_time=reminder.trigger_time,
        text=reminder.text,
        status=reminder.status,
        related_session_id=reminder.related_session_id,
        created_at=reminder.created_at,
    )


async def _single_out(db: AsyncSession, reminder: Reminder) -> ReminderOut:
    hardware_ids = await _hardware_id_map(
        db, {reminder.device_id} if reminder.device_id else set()
    )
    return _to_out(reminder, hardware_ids)


@router.get("", response_model=ApiResponse[list[ReminderOut]])
async def list_reminders(
    status: str | None = None,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Reminder).where(Reminder.user_id == user.id, Reminder.deleted_at.is_(None))
    if status:
        stmt = stmt.where(Reminder.status == status)
    stmt = stmt.order_by(Reminder.trigger_time.asc())
    result = await db.execute(stmt)
    reminders = result.scalars().all()
    hardware_ids = await _hardware_id_map(
        db, {r.device_id for r in reminders if r.device_id}
    )
    return ApiResponse(data=[_to_out(r, hardware_ids) for r in reminders])


@router.post("", response_model=ApiResponse[ReminderOut])
async def create_reminder(
    payload: ReminderCreate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device: Device | None = None
    if payload.device_id:
        device = await _bound_device_or_404(db, payload.device_id, user.id)

    reminder = Reminder(
        user_id=user.id,
        device_id=device.id if device is not None else None,
        type=payload.type,
        trigger_time=_to_utc(payload.trigger_time),
        text=payload.text,
        related_session_id=payload.related_session_id,
    )
    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)
    out = await _single_out(db, reminder)
    await app_gateway.send_to_user(
        user.id, "reminder.updated", {"reminder_id": reminder.id, "status": reminder.status, "action": "created"}
    )
    return ApiResponse(data=out)


async def _care_config_snapshot(config: UserConfig | None) -> UserConfigSnapshot | None:
    if config is None:
        return None
    norm_care = {"moderate": "medium", "off": "quiet"}.get(
        (config.care_level or "").strip(), config.care_level
    )
    if norm_care not in {"quiet", "medium", "warm"}:
        norm_care = "warm"
    return UserConfigSnapshot(
        personality_tone=config.personality_tone,
        empathy_ratio=config.empathy_ratio,
        wake_word=config.wake_word,
        ignore_foods=list(config.ignore_foods or []),
        sensitive_topics=list(config.sensitive_topics or []),
        care_level=norm_care,
        dnd_start=config.dnd_start,
        dnd_end=config.dnd_end,
        dark_avoid=config.dark_avoid,
        vision_privacy=config.vision_privacy,
        skin_id=config.skin_id,
        voice_id=config.voice_id,
    )


async def _care_recent_stars(db: AsyncSession, user_id: str, now: datetime) -> list[RecentStarSummary]:
    rows = (
        await db.execute(
            select(Star)
            .where(
                Star.user_id == user_id,
                Star.deleted_at.is_(None),
                Star.created_at >= now - timedelta(hours=48),
            )
            .order_by(Star.created_at.desc())
            .limit(5)
        )
    ).scalars().all()
    return [
        RecentStarSummary(
            star_id=item.id,
            title=item.title,
            four_symbol=item.four_symbol,
            star_host=item.star_host,
            color=item.color,
            emotion_type=item.emotion_type,
            star_time=item.star_time,
        )
        for item in rows
    ]


async def _care_device_context(db: AsyncSession, user_id: str) -> DeviceContext | None:
    row = (
        await db.execute(
            select(Device)
            .join(UserDevice, UserDevice.device_id == Device.id)
            .where(UserDevice.user_id == user_id)
            .limit(1)
        )
    ).scalars().first()
    if row is None:
        return None
    return DeviceContext(
        device_id=row.device_id,
        online=device_gateway.is_online(row.device_id),
        firmware_version=row.firmware_version,
    )


async def _care_recent_care_count_72h(db: AsyncSession, user_id: str, now: datetime) -> int:
    return (
        await db.scalar(
            select(func.count()).select_from(Reminder).where(
                Reminder.user_id == user_id,
                Reminder.type == "surprise",
                Reminder.deleted_at.is_(None),
                Reminder.created_at >= now - timedelta(hours=72),
            )
        )
        or 0
    )


@router.post("/care-plan", response_model=ApiResponse[CarePlanOut])
async def create_care_plan(
    payload: CarePlanRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    config = await db.get(UserConfig, user.id)
    care_level = (
        payload.care_level
        if payload.care_level in _VALID_CARE_LEVELS
        else (config.care_level if config and config.care_level in _VALID_CARE_LEVELS else "medium")
    )
    req = WF4Input(
        request_id=str(uuid.uuid4()),
        user_id=user.id,
        care_level=care_level,
        recent_stars_48h=await _care_recent_stars(db, user.id, now),
        recent_star_summaries=[],
        portrait=None,
        config=await _care_config_snapshot(config),
        device_context=await _care_device_context(db, user.id),
        recent_care_count_72h=await _care_recent_care_count_72h(db, user.id, now),
        client_time=now,
    )
    result = await care_plan_workflow.run(req)
    if not result.should_schedule or result.scheduled_at is None:
        return ApiResponse(
            data=CarePlanOut(
                care_plan_id=None,
                should_schedule=False,
                scheduled_at=None,
                message=None,
                reason=result.reason,
            )
        )
    reminder = Reminder(
        user_id=user.id,
        type="surprise",
        trigger_time=_to_utc(result.scheduled_at),
        text=result.message or "",
        related_session_id=None,
    )
    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)
    return ApiResponse(
        data=CarePlanOut(
            care_plan_id=reminder.id,
            should_schedule=True,
            scheduled_at=result.scheduled_at,
            message=result.message,
            reason=result.reason,
        )
    )


@router.post("/{reminder_id}/ack", response_model=ApiResponse[ReminderOut])
async def ack_reminder(
    reminder_id: str,
    payload: ReminderAck,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await db.get(Reminder, reminder_id)
    if reminder is None or reminder.user_id != user.id or reminder.deleted_at is not None:
        raise HTTPException(status_code=404, detail="提醒不存在")
    if reminder.status == payload.status:
        return ApiResponse(data=await _single_out(db, reminder))
    reminder.status = payload.status or "acknowledged"
    await db.commit()
    await db.refresh(reminder)
    out = await _single_out(db, reminder)
    await app_gateway.send_to_user(
        user.id, "reminder.updated", {"reminder_id": reminder.id, "status": reminder.status, "action": "ack"}
    )
    return ApiResponse(data=out)


@router.patch("/{reminder_id}", response_model=ApiResponse[ReminderOut])
async def update_reminder(
    reminder_id: str,
    payload: ReminderUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await db.get(Reminder, reminder_id)
    if reminder is None or reminder.user_id != user.id or reminder.deleted_at is not None:
        raise HTTPException(status_code=404, detail="提醒不存在")
    if reminder.status != "pending":
        raise HTTPException(status_code=400, detail="仅待触发提醒可修改")

    data = payload.model_dump(exclude_unset=True)
    if "trigger_time" in data and data["trigger_time"] is not None:
        reminder.trigger_time = _to_utc(data["trigger_time"])
    if "text" in data and data["text"] is not None:
        reminder.text = data["text"]

    await db.commit()
    await db.refresh(reminder)
    out = await _single_out(db, reminder)
    await app_gateway.send_to_user(
        user.id, "reminder.updated", {"reminder_id": reminder.id, "status": reminder.status, "action": "updated"}
    )
    return ApiResponse(data=out)


@router.post("/{reminder_id}/cancel", response_model=ApiResponse[dict])
async def cancel_reminder(
    reminder_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await db.get(Reminder, reminder_id)
    if reminder is None or reminder.user_id != user.id or reminder.deleted_at is not None:
        raise HTTPException(status_code=404, detail="提醒不存在")
    if reminder.status == "cancelled":
        return ApiResponse(data={"id": reminder.id, "status": "cancelled"})
    if reminder.status not in _CANCELLABLE_REMINDER_STATUSES:
        raise HTTPException(status_code=400, detail="已完成提醒无需取消")

    reminder.status = "cancelled"
    await db.commit()
    await app_gateway.send_to_user(
        user.id, "reminder.updated", {"reminder_id": reminder.id, "status": "cancelled", "action": "cancelled"}
    )
    return ApiResponse(data={"id": reminder.id, "status": "cancelled"})


@router.patch("/{reminder_id}/status", response_model=ApiResponse[ReminderOut])
async def update_reminder_status(
    reminder_id: str,
    payload: ReminderStatusUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if payload.status != "cancelled":
        raise HTTPException(status_code=400, detail="仅支持取消提醒，请使用 /cancel")

    reminder = await db.get(Reminder, reminder_id)
    if reminder is None or reminder.user_id != user.id or reminder.deleted_at is not None:
        raise HTTPException(status_code=404, detail="提醒不存在")
    if reminder.status == "cancelled":
        return ApiResponse(data=await _single_out(db, reminder))
    if reminder.status != "pending":
        raise HTTPException(status_code=400, detail="仅待触发提醒可取消")

    reminder.status = "cancelled"
    await db.commit()
    await db.refresh(reminder)
    return ApiResponse(data=await _single_out(db, reminder))
