from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, Reminder, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.reminder import (
    ReminderCreate,
    ReminderOut,
    ReminderStatusUpdate,
    ReminderUpdate,
)

router = APIRouter()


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
    return ApiResponse(data=await _single_out(db, reminder))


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
    return ApiResponse(data=await _single_out(db, reminder))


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
    if reminder.status != "pending":
        raise HTTPException(status_code=400, detail="仅待触发提醒可取消")

    reminder.status = "cancelled"
    await db.commit()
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
