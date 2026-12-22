import asyncio
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import (
    ConversationSession,
    Device,
    Memory,
    Message,
    Star,
    UserConfig,
    UserProfile,
)
from app.schemas.common import ApiResponse
from app.schemas.session import SessionCreate, SessionOut
from app.schemas.star import StarOut
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.services.memory_service import persist_memory_updates
from app.workflows import (
    WF2Input,
    WF2ProfileClues,
    WF2StarPayload,
    WF3Input,
    WF3Portrait,
    profile_workflow,
    star_archive_workflow,
)

logger = logging.getLogger(__name__)

router = APIRouter()
ORIGINAL_LOCKED_MAX_CHARS = 4000

_PORTRAIT_ADAPTER = TypeAdapter(WF3Portrait)

# 持有后台任务强引用，避免 create_task 的协程被 GC 中途回收
_BACKGROUND_TASKS: set[asyncio.Task] = set()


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


async def _refresh_profile_after_close(
    *,
    user_id: str,
    new_star: "WF2StarPayload | None",
    profile_clues: "WF2ProfileClues | None",
    client_time: datetime,
) -> None:
    """会话闭合凝星后异步迭代 WF3 画像；失败静默，不阻塞 /close 响应。"""
    try:
        async with AsyncSessionLocal() as db:
            profile = await db.get(UserProfile, user_id)
            config_row = await db.get(UserConfig, user_id)
            star_rows = (
                await db.execute(
                    select(Star)
                    .where(Star.user_id == user_id, Star.deleted_at.is_(None))
                    .order_by(Star.created_at.desc())
                    .limit(5)
                )
            ).scalars().all()
            memory_rows = (
                await db.execute(
                    select(Memory)
                    .where(Memory.user_id == user_id, Memory.status == "active")
                    .order_by(Memory.importance.desc())
                    .limit(20)
                )
            ).scalars().all()

            existing_portrait = None
            if profile is not None and isinstance(profile.portrait, dict):
                try:
                    existing_portrait = _PORTRAIT_ADAPTER.validate_python(profile.portrait)
                except ValidationError:
                    existing_portrait = None

            current_config = None
            if config_row is not None:
                current_config = {
                    "personality_tone": config_row.personality_tone,
                    "empathy_ratio": config_row.empathy_ratio,
                    "wake_word": config_row.wake_word,
                    "ignore_foods": list(config_row.ignore_foods or []),
                    "sensitive_topics": list(config_row.sensitive_topics or []),
                    "care_level": config_row.care_level,
                    "dnd_start": config_row.dnd_start,
                    "dnd_end": config_row.dnd_end,
                    "dark_avoid": config_row.dark_avoid,
                    "vision_privacy": config_row.vision_privacy,
                    "skin_id": config_row.skin_id,
                    "voice_id": config_row.voice_id,
                }

            from app.api.v1.gateway import build_wf3_rhythm_stats

            rhythm_stats = await build_wf3_rhythm_stats(db, user_id=user_id, now=client_time)

            result = await profile_workflow.run(
                WF3Input(
                    request_id=str(uuid.uuid4()),
                    user_id=user_id,
                    trigger="star_archived",
                    existing_portrait=existing_portrait,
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
                        for item in star_rows
                    ],
                    new_star=new_star,
                    new_clues=profile_clues,
                    rhythm_stats=rhythm_stats,
                    existing_memories=[
                        {
                            "type": m.type,
                            "content": m.content,
                            "importance": m.importance,
                            "status": m.status,
                            "evidence": m.evidence,
                        }
                        for m in memory_rows
                    ],
                    current_config=current_config,
                    client_time=client_time,
                )
            )

            if result.status != "ok" or result.portrait is None:
                logger.info("WF3 画像迭代未产出（status=%s），保留旧画像", result.status)
                return

            if profile is None:
                profile = UserProfile(user_id=user_id)
                db.add(profile)
            profile.portrait = result.portrait.model_dump(mode="json")
            profile.config_suggestions = [
                suggestion.model_dump(mode="json") for suggestion in result.config_suggestions
            ]
            profile.evidence = [item.model_dump(mode="json") for item in result.evidence]
            profile.updated_at = result.updated_at
            await db.commit()
            from app.api.v1.messages import invalidate_portrait_cache

            invalidate_portrait_cache(user_id)
            await app_gateway.send_to_user(user_id, "profile.updated", {"user_id": user_id})
    except Exception:
        logger.exception("WF3 后台画像更新失败：user_id=%s", user_id)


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
    # A-4：新建会话时若存在“留待续谈”的星辰，自动绑定到会话并清空标记，实现跨场次衔接
    user_config = await db.get(UserConfig, user.id)
    if user_config is not None and user_config.pending_star_id:
        pending_star = await db.get(Star, user_config.pending_star_id)
        if (
            pending_star is not None
            and pending_star.user_id == user.id
            and pending_star.deleted_at is None
        ):
            session.source_star_id = pending_star.id
        user_config.pending_star_id = None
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
            .where(Message.session_id == session_id)
            .order_by(Message.created_at.asc())
        )
    ).scalars().all()
    recent_star_rows = (
        await db.execute(
            select(Star)
            .where(Star.user_id == user.id, Star.deleted_at.is_(None))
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
    wf3_new_star: WF2StarPayload | None = None
    wf3_clues: WF2ProfileClues | None = None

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
                    "attachments": message.attachments,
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

            # A-2：短会话（<5 轮）不触发 fixed_5，WF2 提炼的长期记忆需在此落库
            if not guest and result.memories:
                await persist_memory_updates(db, user.id, result.memories, is_guest=False)

            # A-2：保留 WF2 的凝星与画像线索，供闭合后异步迭代 WF3
            wf3_new_star = result.star
            wf3_clues = result.profile_clues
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

    # A-2：主人会话凝星成功后，异步平滑迭代识人卷画像（不阻塞 /close 响应）
    if not guest and wf3_new_star is not None:
        task = asyncio.create_task(
            _refresh_profile_after_close(
                user_id=user.id,
                new_star=wf3_new_star,
                profile_clues=wf3_clues,
                client_time=now,
            )
        )
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_TASKS.discard)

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
