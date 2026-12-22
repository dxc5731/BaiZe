# BaiZe Watch Mode wiring v1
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
import os
from datetime import datetime, time, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import case, select, update

from app.core.config import settings
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Device, Reminder, UserConfig, UserDevice
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

logger = logging.getLogger(__name__)

LOCAL_TZ = timezone(timedelta(hours=8))
JOB_ID = "reminder_scan"
_scheduler: AsyncIOScheduler | None = None

# command_id -> reminder_id 映射，便于 command_ack 回执关联提醒记录
REMINDER_COMMAND_MAP: dict[str, str] = {}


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


def _build_reminder_voice_config(config: UserConfig | None, reminder_type: str) -> dict[str, str]:
    voice_id = (config.voice_id if config and config.voice_id else None) or "loli"
    if voice_id in {"default", "baize"}:
        voice_id = "loli"
    tone = (config.personality_tone if config and config.personality_tone else None) or "gentle"
    if reminder_type == "surprise":
        return {
            "voice_id": voice_id,
            "personality_tone": tone,
            "suggested_rate": "-8%",
            "suggested_speech_pace": "slow",
        }
    return {
        "voice_id": voice_id,
        "personality_tone": tone,
        "suggested_rate": "+0%",
        "suggested_speech_pace": "normal",
    }


async def _dispatch_reminder(db, reminder: Reminder, now: datetime) -> None:
    config = await db.get(UserConfig, reminder.user_id)
    if reminder.type == "surprise" and config is not None:
        local_now = now.astimezone(LOCAL_TZ)
        if in_dnd(local_now, config.dnd_start, config.dnd_end):
            # 固定夜间免打扰前置硬拦截：直接置 blocked_night_dnd，绝不下发硬件惊扰用户
            reminder.status = "blocked_night_dnd"
            logger.info(
                "惊喜关怀命中固定夜间免打扰时段，已拦截：reminder_id=%s dnd=%s-%s",
                reminder.id,
                config.dnd_start,
                config.dnd_end,
            )
            return

    device: Device | None = None
    if reminder.device_id:
        device = await db.get(Device, reminder.device_id)
    else:
        device = (
            await db.execute(
                select(Device)
                .join(UserDevice, UserDevice.device_id == Device.id)
                .where(UserDevice.user_id == reminder.user_id, Device.deleted_at.is_(None))
                .order_by(
                    case((Device.default_user_id == reminder.user_id, 0), else_=1),
                    UserDevice.bound_at.asc(),
                )
                .limit(1)
            )
        ).scalars().first()
        if device is not None:
            reminder.device_id = device.id

    if device is None or device.deleted_at is not None:
        reminder.status = "failed"
        logger.warning("提醒未配置或关联设备不存在：reminder_id=%s device_pk=%s", reminder.id, reminder.device_id)
        return

    is_strong = reminder.type == "strong"
    expression = "calm" if is_strong else "empathetic"
    reminder_payload = {
        "state": "reminder",
        "reminder_id": reminder.id,
        "user_id": reminder.user_id,
        "reminder_type": reminder.type,
        "text": reminder.text,
        "expression": expression,
        "voice_config": _build_reminder_voice_config(config, reminder.type),
        "bypass_dark_check": is_strong,
        "expect_reply": False,
    }
    sent, command_id = await device_gateway.send_command_with_id(
        device.device_id,
        "command.display",
        reminder_payload,
        ttl_seconds=600,
        priority="high" if is_strong else "normal",
    )
    if sent:
        reminder.status = "sent"
        if command_id:
            if len(REMINDER_COMMAND_MAP) > 2048:
                REMINDER_COMMAND_MAP.clear()
            REMINDER_COMMAND_MAP[command_id] = reminder.id
        logger.info(
            "提醒已下发：reminder_id=%s type=%s device=%s command_id=%s",
            reminder.id,
            reminder.type,
            device.device_id,
            command_id,
        )
        return

    if is_strong:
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
            # A concurrent watch/mobile action may already have processed or moved this occurrence.
            trigger = reminder.trigger_time
            reminder_id = reminder.id
            try:
                await _dispatch_reminder(db, reminder, now)
            except Exception:
                logger.exception("提醒下发异常：reminder_id=%s", reminder.id)
                reminder.status = "failed"
            new_status, target = reminder.status, reminder.device_id
            db.expunge(reminder)
            await db.execute(update(Reminder).where(
                Reminder.id == reminder_id, Reminder.status == "pending",
                Reminder.trigger_time == trigger, Reminder.deleted_at.is_(None),
            ).values(status=new_status, device_id=target))
        await db.commit()


def start_reminder_scheduler() -> AsyncIOScheduler | None:
    global _scheduler
    raw_enabled = os.getenv("REMINDER_SCHEDULER_ENABLED")
    enabled = (
        settings.reminder_scheduler_enabled
        if raw_enabled is None
        else raw_enabled.strip().lower() not in {"0", "false", "no", "off"}
    )
    if not enabled:
        logger.info("提醒调度器未启用（REMINDER_SCHEDULER_ENABLED=false）")
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    raw_interval = os.getenv("REMINDER_SCAN_INTERVAL_SECONDS")
    try:
        interval_sec = int(raw_interval) if raw_interval is not None else settings.reminder_scan_interval_seconds
    except ValueError:
        interval_sec = settings.reminder_scan_interval_seconds
    interval_sec = max(1, interval_sec)

    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.add_job(
        scan_reminders,
        "interval",
        seconds=interval_sec,
        next_run_time=datetime.now(timezone.utc),
        id=JOB_ID,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info("提醒调度器已启动：间隔 %s 秒", interval_sec)
    return scheduler


def stop_reminder_scheduler() -> None:
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
    logger.info("提醒调度器已停止")
