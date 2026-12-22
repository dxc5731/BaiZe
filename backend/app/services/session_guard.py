"""硬件孤儿会话巡检。

扫描 ``status=active_draft`` 且 ``source=device`` 的会话，以 ``updated_at`` 作为最后
活动时间，超过 ``device_session_timeout_minutes``（默认 12 分钟）则直接闭合：
``status=closed``、``closed_at=now``。不做 WF2 凝星，不影响 App 会话。
"""

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.api.v1.gateway import (
    _archive_owner_session_core,
    _cleanup_guest_session_uploads,
    _is_guest_user_id,
)
from app.core.config import settings
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import ConversationSession, Device, Message
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.workflows.star_archive_workflow import count_substantive_user_hanzi

logger = logging.getLogger(__name__)

JOB_ID = "session_guard"
_scheduler: AsyncIOScheduler | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware_utc(value: datetime) -> datetime:
    """SQLite 读出的 datetime 可能丢失时区，统一按 UTC 处理。"""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def close_stale_device_sessions() -> int:
    """闭合超时的硬件会话，返回本次闭合数量；对非访客且有实质对话的超时会话同步调用 WF2 归档凝星。"""
    now = _now()
    timeout = timedelta(minutes=max(1, settings.device_session_timeout_minutes))
    closed = 0
    star_notifications: list[tuple[str | None, str, dict]] = []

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

                if _is_guest_user_id(session.user_id):
                    await _cleanup_guest_session_uploads(db, session.id, now)
                    session.status = "closed"
                    session.closed_at = now
                    await db.commit()
                    closed += 1
                    continue

                msg_rows = (
                    await db.execute(
                        select(Message.role, Message.content, Message.attachments).where(
                            Message.session_id == session.id
                        )
                    )
                ).all()
                total_user_hanzi = sum(
                    count_substantive_user_hanzi(content)
                    for role, content, _attachments in msg_rows
                    if role == "user"
                )
                has_explicit_moment = any(
                    isinstance(atts, list)
                    and any(
                        isinstance(a, dict) and str(a.get("photo_role") or "").lower() == "album_moment"
                        for a in atts
                    )
                    for role, _c, atts in msg_rows
                    if role == "user"
                )
                has_substantive_dialogue = total_user_hanzi >= 6 or has_explicit_moment

                if not has_substantive_dialogue:
                    session.status = "closed"
                    session.closed_at = now
                    await db.commit()
                    closed += 1
                    logger.info(
                        "硬件空会话超时闭合：session_id=%s last_active=%s",
                        session.id,
                        last_active.isoformat(),
                    )
                    continue

                device = await db.get(Device, session.device_id) if session.device_id else None
                archive_res = await _archive_owner_session_core(db, session, device)
                closed += 1
                star_obj = archive_res.get("star") if isinstance(archive_res, dict) else None
                if star_obj is not None and hasattr(star_obj, "model_dump"):
                    star_obj = star_obj.model_dump(mode="json")
                if archive_res.get("archived") and isinstance(star_obj, dict):
                    star_notifications.append(
                        (
                            device.device_id if device is not None else None,
                            session.user_id,
                            star_obj,
                        )
                    )
                logger.info(
                    "硬件孤儿会话超时闭合（含 WF2 凝星）：session_id=%s archived=%s timeout=%s 分钟",
                    session.id,
                    archive_res.get("archived"),
                    settings.device_session_timeout_minutes,
                )
            except Exception:
                logger.exception("硬件会话巡检异常：session_id=%s", session.id)
                try:
                    await db.rollback()
                except Exception:
                    pass

    for dev_hw_id, owner_uid, star_dict in star_notifications:
        if dev_hw_id and device_gateway.is_online(dev_hw_id):
            try:
                await device_gateway.send_command(
                    dev_hw_id,
                    "command.display",
                    {
                        "state": "star_light",
                        "four_symbol": star_dict.get("four_symbol"),
                        "star_host": star_dict.get("star_host"),
                        "color": star_dict.get("color"),
                        "title": star_dict.get("title"),
                        "star": star_dict,
                    },
                )
            except Exception:
                logger.warning("孤儿会话凝星设备推送跳过：device_id=%s", dev_hw_id)
        try:
            await app_gateway.send_to_user(owner_uid, "star.created", {"star": star_dict})
        except Exception:
            pass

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
