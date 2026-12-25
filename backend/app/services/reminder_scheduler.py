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
from app.models.base import Device, Reminder, UserConfig
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

logger = logging.getLogger(__name__)

LOCAL_TZ = timezone(timedelta(hours=8))
JOB_ID = "reminder_scan"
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

    if not reminder.device_id:
        reminder.status = "failed"
        logger.warning("提醒未配置设备：reminder_id=%s", reminder.id)
        return

    device = await db.get(Device, reminder.device_id)
    if device is None or device.deleted_at is not None:
        reminder.status = "failed"
        logger.warning("提醒关联设备不存在：reminder_id=%s device_pk=%s", reminder.id, reminder.device_id)
        return

    sent = await device_gateway.send_command(
        device.device_id,
        "command.display",
        {"state": "reminder", "text": reminder.text},
    )
    if sent:
        reminder.status = "sent"
        logger.info("提醒已下发：reminder_id=%s device=%s", reminder.id, device.device_id)
        return

    if reminder.type == "strong":
        reminder.status = "timeout_pushed_app"
        await app_gateway.send_to_user(
            reminder.user_id,
            "reminder.timeout",
            {
                "reminder_id": reminder.id,
                "text": reminder.text,
                "trigger_time": _as_aware_utc(reminder.trigger_time).isoformat(),
            },
        )
        logger.warning("强提醒设备离线，转 App 兜底：reminder_id=%s", reminder.id)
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
    scheduler.start()
    _scheduler = scheduler
    logger.info("提醒调度器已启动：间隔 %s 秒", settings.reminder_scan_interval_seconds)
    return scheduler


def stop_reminder_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
    logger.info("提醒调度器已停止")
