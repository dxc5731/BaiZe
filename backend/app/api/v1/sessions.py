import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import ConversationSession, Device, Message, Star, UserConfig
from app.schemas.common import ApiResponse
from app.schemas.session import SessionCreate, SessionOut
from app.schemas.star import StarOut
from app.services.device_gateway import device_gateway
from app.services.memory_timeline_service import run_async_memory_graph_update
from app.workflows import WF2Input, star_archive_workflow

logger = logging.getLogger(__name__)

router = APIRouter()
ORIGINAL_LOCKED_MAX_CHARS = 4000


def _to_channel(source: str | None) -> str:
    return "device" if source == "device" else "app"


async def _device_context(db: AsyncSession, session: ConversationSession) -> dict | None:
    """按会话绑定设备构造 WF2 DeviceContext；无绑定设备时返回 None。"""
    if not session.device_id:
        return None
    device = await db.get(Device, session.device_id)
    if device is None:
        return None
    return {
        "device_id": device.device_id,
        "online": device_gateway.is_online(device.device_id),
        "firmware_version": device.firmware_version,
    }


def _build_original_locked(messages: list[Message]) -> str | None:
    """由 A 侧直接从消息表拼接原文快照，不依赖模型复述。"""
    lines = []
    for message in messages:
        speaker = "你" if message.role == "user" else "白泽"
        content = (message.content or "").strip()
        if content:
            lines.append(f"{speaker}：{content}")
    text = "\n".join(lines).strip()
    return text[:ORIGINAL_LOCKED_MAX_CHARS] or None


def _close_payload(
    *,
    status_text: str,
    archived: bool,
    star: Star | None = None,
    reason: str | None = None,
    degraded: bool = False,
    error_code: str | None = None,
) -> dict:
    """close 响应（字段只增不改）：保留 status/star_id/archived/reason/degraded，新增 star/error_code。"""
    return {
        "status": status_text,
        "star_id": star.id if star is not None else None,
        "archived": archived,
        "reason": reason,
        "degraded": degraded,
        "error_code": error_code,
        "star": StarOut.model_validate(star) if star is not None else None,
    }


@router.post("/", response_model=ApiResponse[SessionOut])
async def create_session(payload: SessionCreate, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    existing = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.user_id == user.id,
            ConversationSession.status == "active_draft",
        )
    )
    if existing:
        return ApiResponse(data=SessionOut.model_validate(existing))
    session = ConversationSession(user_id=user.id, source=payload.source)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return ApiResponse(data=SessionOut.model_validate(session))


@router.get("/current", response_model=ApiResponse[SessionOut | None])
async def current_session(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    session = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.user_id == user.id,
            ConversationSession.status == "active_draft",
        )
    )
    return ApiResponse(data=SessionOut.model_validate(session) if session else None)


@router.get("/{session_id}", response_model=ApiResponse[SessionOut])
async def get_session(session_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="会话不存在")
    return ApiResponse(data=SessionOut.model_validate(session))


@router.post("/{session_id}/close", response_model=ApiResponse[dict])
async def close_session(
    session_id: str,
    background_tasks: BackgroundTasks,
    is_guest: bool = False,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.id == session_id,
            ConversationSession.user_id == user.id,
        ).with_for_update()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")

    # 幂等：同一会话只凝一颗星；重复关闭返回原记录 ID
    existing_star = await db.scalar(
        select(Star)
        .where(Star.session_id == session_id, Star.deleted_at.is_(None))
        .order_by(Star.created_at.asc())
    )
    if session.status == "closed" or existing_star is not None:
        if session.status != "closed":
            session.status = "closed"
            session.closed_at = datetime.now(timezone.utc)
            await db.commit()
        return ApiResponse(
            data=_close_payload(
                status_text="already_closed",
                archived=existing_star is not None,
                star=existing_star,
                reason=None if existing_star is not None else "already_closed",
            )
        )

    now = datetime.now(timezone.utc)
    message_rows = (
        await db.execute(
            select(Message)
            .where(Message.session_id == session_id, Message.is_demo.is_(False), Message.deleted_at.is_(None))
            .order_by(Message.created_at.asc())
        )
    ).scalars().all()
    recent_star_rows = (
        await db.execute(
            select(Star)
            .where(Star.user_id == user.id, Star.deleted_at.is_(None), Star.is_demo.is_(False))
            .order_by(Star.created_at.desc())
            .limit(5)
        )
    ).scalars().all()

    guest = bool(is_guest) or session.source == "guest"
    archived = False
    reason: str | None = None
    degraded = False
    error_code: str | None = None
    star: Star | None = None

    try:
        req = WF2Input(
            request_id=str(uuid.uuid4()),
            user_id=user.id,
            session_id=session.id,
            source=_to_channel(session.source),
            is_guest=guest,
            messages=[
                {
                    "role": message.role,
                    "content": message.content,
                    "created_at": message.created_at,
                }
                for message in message_rows
            ],
            recent_stars=[
                {
                    "star_id": item.id,
                    "title": item.title,
                    "four_symbol": item.four_symbol,
                    "star_host": item.star_host,
                    "color": item.color,
                    "emotion_type": item.emotion_type,
                    "star_time": item.star_time or item.created_at,
                }
                for item in recent_star_rows
            ],
            device_context=await _device_context(db, session),
            client_time=now,
        )
        result = await star_archive_workflow.run(req)
        archived = bool(result.archived)
        reason = result.reason
        error_code = result.error_code
        degraded = result.status == "degraded"

        if archived and result.star is not None:
            payload = result.star
            star = Star(
                user_id=user.id,
                session_id=session.id,
                title=payload.title,
                summary=payload.summary,
                four_symbol=payload.four_symbol,
                star_host=payload.star_host,
                color=payload.color,
                emotion_type=payload.emotion_type,
                scene_tag=payload.scene_tag,
                tags=list(payload.tags or []),
                source=payload.source,
                star_time=payload.star_time,
                classic_note=payload.classic_note,
                care_note=payload.care_note,
                original_locked=_build_original_locked(list(message_rows)),
            )
            db.add(star)

            # 决策3：WF2 成功归档后同事务清空待续谈星标记，避免重复凝星
            user_config = await db.get(UserConfig, user.id)
            if user_config is not None and user_config.pending_star_id:
                user_config.pending_star_id = None
    except Exception:
        # 凝星失败不阻断会话关闭：保留旧会话状态之外的体验，返回可诊断错误码
        logger.exception("WF2 凝星失败：session_id=%s", session_id)
        archived = False
        reason = "workflow_error"
        error_code = "invalid_output"
        star = None

    session.status = "closed"
    session.closed_at = now
    await db.commit()
    if star is not None:
        await db.refresh(star)

    # THEANINE Phase I 会话闭合异步触发（补齐 2~4 轮短对话记忆盲区，不阻塞凝星响应）
    if not guest and archived and message_rows and not any(m.memory_excluded for m in message_rows):
        background_tasks.add_task(
            run_async_memory_graph_update, user.id, session.id,
            [{"role": m.role, "content": m.content} for m in message_rows],
            trigger_source="wf2_close", fallback_memories=result.memories,
        )

    return ApiResponse(
        data=_close_payload(
            status_text="closed",
            archived=archived,
            star=star,
            reason=reason,
            degraded=degraded,
            error_code=error_code,
        )
    )
