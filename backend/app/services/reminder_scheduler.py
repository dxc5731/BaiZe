"""提醒调度器（APScheduler AsyncIOScheduler）。

扫描 ``status=pending`` 且 ``trigger_time <= now`` 的提醒，通过 DeviceGatewayService
下发 ``command.display``。Reminder.device_id 存的是 devices.id（UUID），下发前需
查询 Device 换成硬件 device_id。

状态流转：``pending -> sent | timeout | timeout_pushed_app | failed``
- sent：指令已通过在线连接发出
- timeout：AI 惊喜关怀设备离线，丢弃
- timeout_pushed_app：用户约定强提醒设备离线，转 App 兜底（推送通道后续接入）
- failed：未配置设备 / 设备不存在 / 下发异常
"""

import logging
from datetime import datetime, time, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.core.config import settings
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Device, Reminder, Star, User, UserConfig, UserDevice
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

logger = logging.getLogger(__name__)

LOCAL_TZ = timezone(timedelta(hours=8))
JOB_ID = "reminder_scan"
CARE_PLAN_JOB_ID = "wf4_care_plan_scan"
_scheduler: AsyncIOScheduler | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware_utc(value: datetime) -> datetime:
    """SQLite 读出的 datetime 可能丢失时区，统一按 UTC 处理。"""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_hhmm(value: str | None) -> time | None:
    if not value:
        return None
    parts = value.strip().split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour=hour, minute=minute)


def in_dnd(local_now: datetime, dnd_start: str | None, dnd_end: str | None) -> bool:
    start = _parse_hhmm(dnd_start)
    end = _parse_hhmm(dnd_end)
    if start is None or end is None or start == end:
        return False
    current = local_now.time()
    if start < end:
        return start <= current < end
    # 跨午夜，如 22:00 - 08:00
    return current >= start or current < end


def next_dnd_end(local_now: datetime, dnd_end: str) -> datetime:
    end = _parse_hhmm(dnd_end)
    if end is None:
        return local_now
    candidate = local_now.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate


async def _resolve_target_device(db, reminder: Reminder) -> Device | None:
    """定位提醒关联的实体设备；若未指定 device_id，则自动查找用户在线或默认绑定设备。"""
    if reminder.device_id:
        device = await db.get(Device, reminder.device_id)
        if device is not None and device.deleted_at is None:
            return device
        return None

    devices = (
        await db.execute(
            select(Device)
            .join(UserDevice, UserDevice.device_id == Device.id)
            .where(UserDevice.user_id == reminder.user_id, Device.deleted_at.is_(None))
            .order_by(UserDevice.bound_at.desc())
        )
    ).scalars().all()
    if not devices:
        return None
    return (
        next((d for d in devices if device_gateway.is_online(d.device_id)), None)
        or next((d for d in devices if d.default_user_id == reminder.user_id), None)
        or devices[0]
    )


async def _push_to_app_fallback(reminder: Reminder, *, event_type: str = "reminder.timeout") -> int:
    return await app_gateway.send_to_user(
        reminder.user_id,
        event_type,
        {
            "reminder_id": reminder.id,
            "type": reminder.type,
            "text": reminder.text,
            "trigger_time": _as_aware_utc(reminder.trigger_time).isoformat(),
        },
    )


async def _dispatch_reminder(db, reminder: Reminder, now: datetime) -> None:
    if reminder.type == "surprise":
        config = await db.get(UserConfig, reminder.user_id)
        if config is not None:
            local_now = now.astimezone(LOCAL_TZ)
            if in_dnd(local_now, config.dnd_start, config.dnd_end):
                # 夜间免打扰：顺延到免打扰结束，状态保持 pending
                reminder.trigger_time = next_dnd_end(local_now, config.dnd_end or "").astimezone(timezone.utc)
                logger.info(
                    "惊喜关怀处于免打扰时段，顺延：reminder_id=%s next=%s",
                    reminder.id,
                    reminder.trigger_time,
                )
                return

    device = await _resolve_target_device(db, reminder)
    if device is not None:
        sent = await device_gateway.send_command(
            device.device_id,
            "command.display",
            {
                "state": "reminder",
                "text": reminder.text,
                "reminder_id": reminder.id,
                "reminder_type": reminder.type,
            },
        )
        if sent:
            reminder.status = "sent"
            logger.info("提醒已下发：reminder_id=%s device=%s", reminder.id, device.device_id)
            return

    if reminder.type == "strong":
        reminder.status = "timeout_pushed_app"
        await _push_to_app_fallback(reminder, event_type="reminder.timeout")
        logger.warning(
            "强提醒无在线设备，转 App 兜底：reminder_id=%s has_device=%s",
            reminder.id,
            device is not None,
        )
    elif device is None:
        # 纯手机用户（未绑定桌搭）的惊喜关怀：若 App 在线则直接触达，离线则克制静默
        delivered = await _push_to_app_fallback(reminder, event_type="reminder.care")
        if delivered > 0:
            reminder.status = "sent"
            logger.info("惊喜关怀已直推在线 App：reminder_id=%s", reminder.id)
        else:
            reminder.status = "timeout"
            logger.info("惊喜关怀无绑定设备且 App 离线，克制跳过：reminder_id=%s", reminder.id)
    else:
        reminder.status = "timeout"
        logger.info("惊喜关怀设备离线，丢弃：reminder_id=%s", reminder.id)


async def scan_reminders() -> None:
    now = _now()
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(Reminder).where(
                Reminder.status == "pending",
                Reminder.deleted_at.is_(None),
            )
        )
        for reminder in result.scalars().all():
            if _as_aware_utc(reminder.trigger_time) > now:
                continue
            try:
                await _dispatch_reminder(db, reminder, now)
            except Exception:
                logger.exception("提醒下发异常：reminder_id=%s", reminder.id)
                reminder.status = "failed"
        await db.commit()


async def scan_care_plans() -> int:
    """后台低频扫描近 48h 活跃用户，按 WF4 克制原则自动规划惊喜式自主关怀。"""
    from app.api.v1.reminders import build_and_schedule_care_plan
    from app.workflows.care_plan_workflow import normalize_care_level

    now = _now()
    scheduled_count = 0
    async with AsyncSessionLocal() as db:
        star_user_ids = (
            await db.execute(
                select(Star.user_id)
                .join(User, User.id == Star.user_id)
                .where(
                    Star.is_demo.is_(False),
                    Star.deleted_at.is_(None),
                    Star.created_at >= now - timedelta(hours=48),
                    User.deleted_at.is_(None),
                )
                .distinct()
            )
        ).scalars().all()
        device_user_ids = (
            await db.execute(
                select(UserDevice.user_id)
                .join(User, User.id == UserDevice.user_id)
                .where(User.deleted_at.is_(None))
                .distinct()
            )
        ).scalars().all()
        candidate_users = list(dict.fromkeys([*star_user_ids, *device_user_ids]))

        for uid in candidate_users:
            try:
                config = await db.get(UserConfig, uid)
                if config is not None and normalize_care_level(config.care_level, default="medium") in {"off", "quiet"}:
                    continue
                out = await build_and_schedule_care_plan(db, uid, now=now)
                if out.should_schedule:
                    scheduled_count += 1
            except Exception:
                logger.exception("WF4 后台关怀规划异常：user_id=%s", uid)
    if scheduled_count:
        logger.info("WF4 后台关怀巡检完成：新埋设 %d 条惊喜关怀", scheduled_count)
    return scheduled_count


def start_reminder_scheduler() -> AsyncIOScheduler | None:
    global _scheduler
    if not settings.reminder_scheduler_enabled:
        logger.info("提醒调度器未启用（REMINDER_SCHEDULER_ENABLED=false）")
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.add_job(
        scan_reminders,
        "interval",
        seconds=max(1, settings.reminder_scan_interval_seconds),
        next_run_time=datetime.now(timezone.utc),
        id=JOB_ID,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    if settings.care_plan_scheduler_enabled:
        # 东八区每日固定低频窗口（12:30 / 18:30 / 21:30）= UTC 04:30 / 10:30 / 13:30
        scheduler.add_job(
            scan_care_plans,
            "cron",
            hour="4,10,13",
            minute=30,
            id=CARE_PLAN_JOB_ID,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "提醒调度器已启动：间隔 %s 秒（WF4 定时巡检=%s）",
        settings.reminder_scan_interval_seconds,
        settings.care_plan_scheduler_enabled,
    )
    return scheduler


def stop_reminder_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
    logger.info("提醒调度器已停止")
