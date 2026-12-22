"""Device-authenticated watch snapshot and operations on the shared Reminder rows."""

from datetime import datetime, time, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.api.v1.gateway import GUEST_SYSTEM_USER_ID, _authenticate_gateway_device
from app.models.base import ActionCard, DailyFortune, Device, Reminder, Report, User, UserConfig, UserDevice, UserProfile
from app.schemas.common import ApiResponse
from app.services.reminder_scheduler import LOCAL_TZ, in_dnd

router = APIRouter(prefix="/watch")
Action = Literal["ack", "snooze", "cancel"]
OPEN_REMINDERS = frozenset({"pending", "sent", "delivered", "failed", "timeout", "timeout_pushed_app"})
DUE_WINDOW = timedelta(minutes=5)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes for timezone-aware columns.
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


class WatchTodo(BaseModel):
    item_id: str
    source: Literal["reminder", "user_profile", "daily_fortune", "action_card", "report"]
    source_id: str
    category: str
    title: str
    summary: str
    detail: str | None = None
    priority: Literal["high", "normal"] = "normal"
    trigger_time: AwareDatetime | None = None
    expire_time: AwareDatetime | None = None
    updated_at: AwareDatetime
    privacy_level: Literal["owner"] = "owner"
    status: str
    actions: list[Action] = Field(default_factory=list)
    carousel: bool = True
    due: bool = False


class Snapshot(BaseModel):
    is_guest: bool
    locked: bool
    notice: str = ""
    items: list[WatchTodo] = Field(default_factory=list)


class ReminderAction(BaseModel):
    action: Action
    user_id: str | None = Field(default=None, max_length=36)
    is_guest: bool = False
    locked: bool = False
    minutes: int = Field(default=10, ge=1, le=1440)
    expected_trigger_time: AwareDatetime | None = None


class ActionResult(BaseModel):
    reminder_id: str
    status: str
    trigger_time: AwareDatetime
    applied: bool
    stale: bool = False


async def _owner(db: AsyncSession, device: Device, user_id: str | None) -> str | None:
    uid = user_id or device.default_user_id
    if not uid or uid == GUEST_SYSTEM_USER_ID:
        return None
    return await db.scalar(
        select(User.id).join(UserDevice, UserDevice.user_id == User.id).where(
            User.id == uid, User.deleted_at.is_(None), UserDevice.device_id == device.id,
        ).limit(1)
    )


def _reminder_scope(uid: str, device: Device):
    return (
        Reminder.user_id == uid, Reminder.deleted_at.is_(None),
        or_(Reminder.device_id.is_(None), Reminder.device_id == "", Reminder.device_id == device.id),
    )


def _reminder_item(row: Reminder, now: datetime, quiet: bool) -> WatchTodo:
    trigger = _utc(row.trigger_time)
    due = (now - DUE_WINDOW <= trigger <= now
           and row.status in {"pending", "sent", "delivered", "timeout_pushed_app"}
           and not (row.type == "surprise" and quiet))
    title = (row.text or "提醒").strip() or "提醒"
    return WatchTodo(
        item_id=f"reminder:{row.id}", source="reminder", source_id=row.id,
        category="约定提醒" if row.type == "strong" else "白泽关怀",
        title=title, summary=title, priority="high" if row.type == "strong" else "normal",
        trigger_time=trigger, updated_at=_utc(row.updated_at), status=row.status,
        actions=["ack", "snooze", "cancel"], due=due, carousel=due or trigger > now,
    )


def _suggestion(source, source_id, category, title, summary, stamp, expires, *, key=None, detail=None):
    return WatchTodo(
        item_id=f"{source}:{key or source_id}", source=source, source_id=source_id,
        category=category, title=title, summary=summary, detail=detail,
        updated_at=stamp, expire_time=expires, status="available",
    )


async def _suggestions(db: AsyncSession, uid: str, now: datetime) -> list[WatchTodo]:
    today = now.astimezone(LOCAL_TZ).date()
    midnight = datetime.combine(today + timedelta(days=1), time.min, LOCAL_TZ)
    profile = await db.get(UserProfile, uid)
    fortune = await db.scalar(select(DailyFortune).where(
        DailyFortune.user_id == uid, DailyFortune.fortune_date == today,
        DailyFortune.deleted_at.is_(None),
    ))
    report = await db.scalar(select(Report).where(
        Report.user_id == uid, Report.deleted_at.is_(None), Report.status.in_(("ok", "degraded")),
    ).order_by(func.coalesce(Report.generated_at, Report.created_at).desc(), Report.id).limit(1))
    items: list[WatchTodo] = []
    recommendation = ""
    profile_time = None
    if profile:
        profile_time = _utc(profile.updated_at)
        notes = (profile.portrait or {}).get("care_notes") or {}
        if isinstance(notes, dict) and profile_time + timedelta(days=7) > now:
            for key, title in (("tea", "饮茶调养"), ("diet", "饮食调养"),
                               ("acupoint", "穴位调养"), ("routine", "作息调养")):
                text = notes.get(key)
                if isinstance(text, str) and text.strip():
                    items.append(_suggestion(
                        "user_profile", uid, "白泽调理笺", title, text.strip(), profile_time,
                        profile_time + timedelta(days=7), key=f"{uid}:{key}",
                    ))
            recommendation = str(notes.get("acupoint") or "")
    if fortune:
        description = "  ".join(text for text in (
            f"宜 {fortune.yi}" if fortune.yi else "", f"忌 {fortune.ji}" if fortune.ji else "",
        ) if text)
        if description:
            items.append(_suggestion("daily_fortune", fortune.id, "今日灵签", fortune.sign_title,
                                     description, _utc(fortune.updated_at), midnight))
    if report:
        stamp = _utc(report.generated_at or report.created_at)
        if stamp + timedelta(days=7) > now:
            style = "国风长卷" if report.style == "guofeng_scroll" else "身心参考报告"
            items.append(_suggestion("report", report.id, "报告通知", f"{style}已生成",
                                     f"{report.period_start:%m月%d日}至{report.period_end:%m月%d日}",
                                     stamp, stamp + timedelta(days=7)))
    if recommendation and profile_time:
        cards = (await db.scalars(select(ActionCard).where(
            ActionCard.category == "acupoint", ActionCard.risk_level == "low",
            ActionCard.deleted_at.is_(None),
        ).order_by(ActionCard.code))).all()
        for card in cards:
            # Seed reference ends in the actual point name (for example 手厥阴心包经·内关).
            point = (card.source_ref or "").rsplit("·", 1)
            name = point[-1].strip() if len(point) == 2 else ""
            if card.code not in recommendation and (not name or name not in recommendation):
                continue
            detail = "\n".join(s for s in (card.method, card.contraindication) if s)
            items.append(_suggestion("action_card", card.id, "中医动作卡", name or card.state_label or "日常调养",
                                     card.timing or card.method, profile_time, profile_time + timedelta(days=7),
                                     detail=detail))
    return items


def _order(item: WatchTodo) -> tuple[int, float, str]:
    if item.due:
        return (0, item.trigger_time.timestamp(), item.item_id)
    if item.trigger_time and item.carousel:
        return (1, item.trigger_time.timestamp(), item.item_id)
    if item.trigger_time:
        return (3, -item.trigger_time.timestamp(), item.item_id)
    return (2, -item.updated_at.timestamp(), item.item_id)


Db = Annotated[AsyncSession, Depends(get_db)]
DeviceId = Annotated[str | None, Header(alias="X-Device-Id")]
DeviceKey = Annotated[str | None, Header(alias="X-Device-Key")]


@router.get("/todos", response_model=ApiResponse[Snapshot])
async def watch_todos(db: Db, x_device_id: DeviceId = None, x_device_key: DeviceKey = None,
                      user_id: str | None = None, is_guest: bool = False, locked: bool = False):
    device = await _authenticate_gateway_device(
        db, header_device_id=x_device_id, body_device_id=None, x_device_key=x_device_key,
    )
    uid = None if is_guest or locked else await _owner(db, device, user_id)
    if uid is None:
        return ApiResponse(data=Snapshot(is_guest=is_guest or not locked, locked=locked,
                                         notice="已锁屏" if locked else "访客模式"))
    now = _now()
    config = await db.get(UserConfig, uid)
    quiet = bool(config and in_dnd(now.astimezone(LOCAL_TZ), config.dnd_start, config.dnd_end))
    rows = (await db.scalars(select(Reminder).where(
        *_reminder_scope(uid, device), Reminder.status.in_(OPEN_REMINDERS),
    ))).all()
    items = [_reminder_item(row, now, quiet) for row in rows]
    items.extend(await _suggestions(db, uid, now))
    return ApiResponse(data=Snapshot(is_guest=False, locked=False, items=sorted(items, key=_order)))


@router.post("/reminders/{reminder_id}/action", response_model=ApiResponse[ActionResult])
async def watch_reminder_action(reminder_id: str, payload: ReminderAction, db: Db,
                                x_device_id: DeviceId = None, x_device_key: DeviceKey = None):
    device = await _authenticate_gateway_device(
        db, header_device_id=x_device_id, body_device_id=None, x_device_key=x_device_key,
    )
    uid = None if payload.is_guest or payload.locked else await _owner(db, device, payload.user_id)
    if uid is None:
        raise HTTPException(403, "仅已绑定且解锁的主人可以处理提醒")
    scope = (*_reminder_scope(uid, device), Reminder.id == reminder_id)
    row = await db.scalar(select(Reminder).where(*scope))
    if row is None:
        raise HTTPException(404, "提醒不存在")

    now = _now()
    trigger = _utc(row.trigger_time)
    if payload.action == "snooze" and payload.expected_trigger_time is None:
        raise HTTPException(422, "稍后提醒需要当前触发时间")
    expected = payload.expected_trigger_time
    target = {"ack": "acknowledged", "cancel": "cancelled", "snooze": "pending"}[payload.action]
    if payload.action != "snooze" and row.status == target:
        return ApiResponse(data=ActionResult(reminder_id=reminder_id, status=row.status,
                                             trigger_time=trigger, applied=False))
    if expected is not None and _utc(expected) != trigger:
        return ApiResponse(data=ActionResult(reminder_id=reminder_id, status=row.status,
                                             trigger_time=trigger, applied=False, stale=True))
    if row.status not in OPEN_REMINDERS:
        raise HTTPException(409, "提醒已经处理")

    next_trigger = trigger
    values = {"status": target, "updated_at": now}
    if payload.action == "snooze":
        next_trigger = max(now, trigger) + timedelta(minutes=payload.minutes)
        values["trigger_time"] = next_trigger
    # Both trigger_time and status guard against a competing transition.
    changed = await db.execute(update(Reminder).where(
        *scope, Reminder.status == row.status, Reminder.trigger_time == row.trigger_time,
    ).values(**values).execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        await db.rollback()
        current = await db.scalar(select(Reminder).where(*scope))
        if current is None:
            raise HTTPException(404, "提醒不存在")
        return ApiResponse(data=ActionResult(reminder_id=reminder_id, status=current.status,
                                             trigger_time=_utc(current.trigger_time), applied=False, stale=True))
    await db.commit()
    try:
        from app.services.app_gateway import app_gateway

        await app_gateway.send_to_user(
            uid,
            "reminder.updated",
            {"reminder_id": reminder_id, "status": target, "action": payload.action, "source": "watch"},
        )
    except Exception:
        pass
    return ApiResponse(data=ActionResult(reminder_id=reminder_id, status=target,
                                         trigger_time=next_trigger, applied=True))
