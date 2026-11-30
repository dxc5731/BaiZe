from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Reminder
from app.schemas.common import ApiResponse
from app.schemas.reminder import ReminderCreate, ReminderOut, ReminderStatusUpdate

router = APIRouter()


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
    return ApiResponse(data=[ReminderOut.model_validate(r) for r in result.scalars().all()])


@router.post("", response_model=ApiResponse[ReminderOut])
async def create_reminder(
    payload: ReminderCreate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = Reminder(
        user_id=user.id,
        device_id=payload.device_id,
        type=payload.type,
        trigger_time=payload.trigger_time,
        text=payload.text,
        related_session_id=payload.related_session_id,
    )
    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)
    return ApiResponse(data=ReminderOut.model_validate(reminder))


@router.patch("/{reminder_id}/status", response_model=ApiResponse[ReminderOut])
async def update_reminder_status(
    reminder_id: str,
    payload: ReminderStatusUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    reminder = await db.get(Reminder, reminder_id)
    if reminder is None or reminder.user_id != user.id or reminder.deleted_at is not None:
        raise HTTPException(status_code=404, detail="提醒不存在")
    reminder.status = payload.status
    await db.commit()
    await db.refresh(reminder)
    return ApiResponse(data=ReminderOut.model_validate(reminder))
