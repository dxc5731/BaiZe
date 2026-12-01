"""硬件孤儿会话巡检。

扫描 ``status=active_draft`` 且 ``source=device`` 的会话，以 ``updated_at`` 作为最后
活动时间，超过 ``device_session_timeout_minutes``（默认 12 分钟）则直接闭合：
``status=closed``、``closed_at=now``。不做 WF2 凝星，不影响 App 会话。
"""

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.core.config import settings
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import ConversationSession

logger = logging.getLogger(__name__)

JOB_ID = "session_guard"
_scheduler: AsyncIOScheduler | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware_utc(value: datetime) -> datetime:
    """SQLite 读出的 datetime 可能丢失时区，统一按 UTC 处理。"""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def close_stale_device_sessions() -> int:
    """闭合超时的硬件会话，返回本次闭合数量；单条异常不阻断后续扫描。"""
    now = _now()
    timeout = timedelta(minutes=max(1, settings.device_session_timeout_minutes))
    closed = 0

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ConversationSession).where(
                ConversationSession.status == "active_draft",
                ConversationSession.source == "device",
                ConversationSession.deleted_at.is_(None),
            )
        )
        for session in result.scalars().all():
            try:
                last_active = _as_aware_utc(session.updated_at)
                if now - last_active <= timeout:
                    continue
                session.status = "closed"
                session.closed_at = now
                closed += 1
                logger.info(
                    "硬件会话超时闭合：session_id=%s last_active=%s timeout=%s 分钟",
                    session.id,
                    last_active.isoformat(),
                    settings.device_session_timeout_minutes,
                )
            except Exception:
                logger.exception("硬件会话巡检异常：session_id=%s", session.id)
        try:
            await db.commit()
        except Exception:
            logger.exception("硬件会话巡检提交失败")

    return closed


def start_session_guard() -> AsyncIOScheduler | None:
    global _scheduler
    if not settings.session_guard_enabled:
        logger.info("硬件会话巡检未启用（SESSION_GUARD_ENABLED=false）")
        return None
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    scheduler.add_job(
        close_stale_device_sessions,
        "interval",
        seconds=max(1, settings.session_guard_interval_seconds),
        next_run_time=_now(),
        id=JOB_ID,
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    logger.info(
        "硬件会话巡检已启动：间隔 %s 秒，超时 %s 分钟",
        settings.session_guard_interval_seconds,
        settings.device_session_timeout_minutes,
    )
    return scheduler


def stop_session_guard() -> None:
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
    logger.info("硬件会话巡检已停止")
