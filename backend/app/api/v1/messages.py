import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.api.v1.configs import build_user_config_sync_payload
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import (
    ConversationSession,
    Device,
    Memory,
    Message,
    Reminder,
    Star,
    User,
    UserConfig,
    UserDevice,
    UserProfile,
)
from app.schemas.common import ApiResponse
from app.schemas.message import MessageOut, SendMessageRequest
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.services.memory_service import persist_memory_updates
from app.services.workflow_orchestrator import orchestrator
from app.workflows import WF1SideEffect

logger = logging.getLogger(__name__)

router = APIRouter()

_SIDE_EFFECT_ADAPTER = TypeAdapter(WF1SideEffect)


def sse_event(event: str, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def default_response_meta() -> dict[str, Any]:
    """response_meta 默认字段（契约加法）；返回新对象避免跨请求共享。"""
    return {
        "expression": "calm",
        "action_card_id": None,
        "action_card_code": None,
        "emotion_tag": "calm",
        "risk_level": "low",
        "safety_intercepted": False,
        "degraded": False,
        "error_code": None,
        "side_effects": [],
    }


def _config_snapshot(config: UserConfig | None) -> dict[str, Any] | None:
    if config is None:
        return None
    return {
        "personality_tone": config.personality_tone,
        "empathy_ratio": config.empathy_ratio,
        "wake_word": config.wake_word,
        "ignore_foods": list(config.ignore_foods or []),
        "sensitive_topics": list(config.sensitive_topics or []),
        "care_level": config.care_level,
        "dnd_start": config.dnd_start,
        "dnd_end": config.dnd_end,
        "dark_avoid": config.dark_avoid,
        "vision_privacy": config.vision_privacy,
        "skin_id": config.skin_id,
        "voice_id": config.voice_id,
    }


def _memory_snapshots(memories: list[Memory]) -> list[dict[str, Any]]:
    return [
        {
            "type": memory.type,
            "content": memory.content,
            "importance": memory.importance,
            "status": memory.status,
            "evidence": memory.evidence,
            "updated_at": (memory.updated_at or memory.created_at).isoformat()
            if (memory.updated_at or memory.created_at)
            else None,
        }
        for memory in memories
    ]


def _star_snapshot(star: Star | None) -> dict[str, Any] | None:
    if star is None:
        return None
    excerpt = getattr(star, "original_excerpt", None)
    if excerpt is None and getattr(star, "original_locked", None):
        excerpt = star.original_locked[:300]
    return {
        "star_id": star.id,
        "title": star.title,
        "summary": star.summary,
        "four_symbol": star.four_symbol,
        "star_host": star.star_host,
        "color": star.color,
        "emotion_type": star.emotion_type,
        "star_time": star.star_time,
        "original_excerpt": excerpt,
    }


def _portrait_snapshot(profile: UserProfile | None) -> dict[str, Any] | None:
    if profile is None or not isinstance(profile.portrait, dict):
        return None
    return profile.portrait


_PORTRAIT_CACHE_TTL_SEC = 300.0
_PORTRAIT_TTL_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any] | None]] = {}


def _resolve_db_cache_namespace(db: AsyncSession) -> str:
    try:
        bind = db.get_bind()
        db_name = getattr(getattr(bind, "url", None), "database", None)
        return f"{id(bind)}:{db_name or 'mem'}"
    except Exception:
        return "default"


def invalidate_portrait_cache(user_id: str | None = None) -> None:
    """当 WF3 画像更新或单测重置时清理内存画像缓存。"""
    if user_id is None:
        _PORTRAIT_TTL_CACHE.clear()
        return
    stale_keys = [k for k in _PORTRAIT_TTL_CACHE if k[1] == user_id]
    for k in stale_keys:
        _PORTRAIT_TTL_CACHE.pop(k, None)


async def get_cached_portrait_snapshot(
    db: AsyncSession,
    user_id: str,
    *,
    ttl_sec: float = _PORTRAIT_CACHE_TTL_SEC,
) -> dict[str, Any] | None:
    """网关与对话层 user_profiles 5 分钟内存 TTL 缓存，显著降低高频对话 DB IO。"""
    if not user_id:
        return None
    key = (_resolve_db_cache_namespace(db), user_id)
    now_mono = time.monotonic()
    hit = _PORTRAIT_TTL_CACHE.get(key)
    if hit is not None and now_mono < hit[0]:
        return dict(hit[1]) if isinstance(hit[1], dict) else None
    profile_row = await db.get(UserProfile, user_id)
    snap = _portrait_snapshot(profile_row)
    _PORTRAIT_TTL_CACHE[key] = (now_mono + ttl_sec, dict(snap) if isinstance(snap, dict) else None)
    return snap


async def _resolve_device_context(
    db: AsyncSession,
    session: ConversationSession,
    requested: dict[str, Any] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """返回 (硬件 device_id, WF1 DeviceContext)。优先使用入参，其次回查会话绑定设备。"""
    if requested:
        hardware_id = str(requested.get("device_id") or "").strip()
        if hardware_id:
            context = dict(requested)
            context["device_id"] = hardware_id
            context.setdefault("online", device_gateway.is_online(hardware_id))
            return hardware_id, context

    if not session.device_id:
        return None, None

    device = await db.get(Device, session.device_id)
    if device is not None:
        hardware_id = device.device_id
        return hardware_id, {
            "device_id": hardware_id,
            "online": device_gateway.is_online(hardware_id),
            "firmware_version": device.firmware_version,
        }

    # 兼容历史数据：会话里直接存了硬件 device_id 的情况
    if device_gateway.is_online(session.device_id):
        return session.device_id, {"device_id": session.device_id, "online": True}
    return None, None


async def _get_or_create_config(db: AsyncSession, user_id: str) -> UserConfig:
    config = await db.get(UserConfig, user_id)
    if config is None:
        config = UserConfig(user_id=user_id)
        db.add(config)
        await db.flush()
    return config


# 向后兼容别名：统一委托给 memory_service.persist_memory_updates（支持 archived 回写与 active<=5 上限）
_persist_memory_updates = persist_memory_updates


async def _apply_side_effects(
    db: AsyncSession,
    raw_effects: list[Any],
    *,
    user_id: str,
    device_db_id: str | None,
    session_id: str,
    is_guest: bool = False,
) -> list[str]:
    """契约校验通过的 side_effects 落库；播放/高清拍照类仅透传客户端，不写库。

    - 访客态一律不写库（避免访客篡改主人配置 / 创建提醒）；
    - 返回本次实际修改的 UserConfig 字段名列表（如 ["wake_word", "vision_privacy"]）。
    """
    if is_guest:
        return []

    changed_config_fields: list[str] = []
    for raw in raw_effects or []:
        try:
            effect = _SIDE_EFFECT_ADAPTER.validate_python(raw)
        except ValidationError:
            logger.warning("跳过未通过契约校验的 side_effect：%s", raw)
            continue

        if effect.type == "rename_wake_word":
            config = await _get_or_create_config(db, user_id)
            config.wake_word = effect.wake_word
            if "wake_word" not in changed_config_fields:
                changed_config_fields.append("wake_word")
        elif effect.type == "set_vision_privacy":
            config = await _get_or_create_config(db, user_id)
            # True=开启灵眸可见，False=闭眼隐私态；仅 action=="open" 才应为 True
            config.vision_privacy = effect.action == "open"
            if "vision_privacy" not in changed_config_fields:
                changed_config_fields.append("vision_privacy")
        elif effect.type == "create_reminder":
            raw_trig = effect.trigger_time
            trig_utc = (
                raw_trig.astimezone(timezone.utc)
                if raw_trig.tzinfo is not None
                else raw_trig.replace(tzinfo=timezone(timedelta(hours=8))).astimezone(timezone.utc)
            )
            db.add(
                Reminder(
                    user_id=user_id,
                    device_id=device_db_id,
                    type=effect.reminder_type,
                    trigger_time=trig_utc,
                    text=effect.text,
                    status="pending",
                    related_session_id=session_id,
                )
            )
        else:
            logger.debug("side_effect 仅透传客户端，无需落库：type=%s", effect.type)
    return changed_config_fields


async def _push_config_sync_for_user(
    db: AsyncSession,
    user_id: str,
    changed_fields: list[str],
    *,
    fallback_device_hw_id: str | None = None,
    suppress_device_hw_id: str | None = None,
) -> None:
    """配置副作用落库后，同步通知 App WS 与在线绑定桌搭（网关同源请求可抑制重复广播）。"""
    if not changed_fields:
        return
    config = await db.get(UserConfig, user_id)
    if config is None:
        return

    updated_at_iso = config.updated_at.isoformat() if config.updated_at else None
    app_payload: dict[str, Any] = {
        **(_config_snapshot(config) or {}),
        "user_id": user_id,
        "fields": list(changed_fields),
        "updated_at": updated_at_iso,
    }
    try:
        await app_gateway.send_to_user(user_id, "config.updated", app_payload)
    except Exception:
        logger.debug("App WS config.updated 推送跳过：user_id=%s", user_id)

    sync_payload = build_user_config_sync_payload(config, changed_fields=changed_fields)
    try:
        devices = (
            await db.execute(
                select(Device)
                .join(UserDevice, UserDevice.device_id == Device.id)
                .where(UserDevice.user_id == user_id)
            )
        ).scalars().all()
        dispatched_hw_ids: set[str] = set()
        for dev in devices:
            dispatched_hw_ids.add(dev.device_id)
            if suppress_device_hw_id and dev.device_id == suppress_device_hw_id:
                continue
            if device_gateway.is_online(dev.device_id):
                await device_gateway.dispatch_control_cmd(
                    dev.device_id,
                    "command.config_sync",
                    dict(sync_payload),
                    30,
                    "normal",
                )
        if (
            fallback_device_hw_id
            and fallback_device_hw_id not in dispatched_hw_ids
            and fallback_device_hw_id != suppress_device_hw_id
            and device_gateway.is_online(fallback_device_hw_id)
        ):
            await device_gateway.dispatch_control_cmd(
                fallback_device_hw_id,
                "command.config_sync",
                dict(sync_payload),
                30,
                "normal",
            )
    except Exception:
        logger.exception("口头配置副作用推送 command.config_sync 异常：user_id=%s", user_id)


@router.post("/{session_id}/messages")
async def send_message(
    session_id: str,
    payload: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    if session.status != "active_draft":
        raise HTTPException(status_code=400, detail="会话已结束，请新建会话")

    # 取历史消息（不含本次输入），交给编排层作为上下文
    history_rows = await db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at.desc())
        .limit(20)
    )
    history = [
        {
            "role": message.role,
            "content": message.content,
            "emotion_tag": message.emotion_tag,
            "created_at": message.created_at.isoformat() if message.created_at else None,
        }
        for message in reversed(history_rows.scalars().all())
    ]

    # WF1 上下文：配置 / 长期记忆 / 引星 / 画像 / 设备（全部只读组装，B 侧无状态）
    config_row = await db.get(UserConfig, current_user.id)
    memory_rows = (
        await db.execute(
            select(Memory)
            .where(Memory.user_id == current_user.id, Memory.status == "active")
            .order_by(Memory.importance.desc())
            .limit(20)
        )
    ).scalars().all()
    star_row = (
        await db.get(Star, session.source_star_id) if session.source_star_id else None
    )
    portrait_snap = await get_cached_portrait_snapshot(db, current_user.id)
    device_hw_id, device_context = await _resolve_device_context(
        db, session, payload.device_context
    )

    channel = payload.channel
    if channel is None:
        if device_context and device_context.get("online"):
            channel = "device"
        else:
            channel = session.source if session.source in {"app", "device"} else "app"

    # 保存用户消息（严禁写入空字符串 content=""）
    stored_content = (payload.content or "").strip() or "[无声互动]"
    user_message = Message(
        session_id=session_id,
        user_id=current_user.id,
        role="user",
        content=stored_content,
        attachments=payload.attachments or None,
    )
    db.add(user_message)
    # 写消息即刷新会话最后活动时间，供硬件孤儿会话巡检使用
    session.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user_message)

    # 先预留助手消息 id，再由编排层流式产出；全文生成后再落库，避免首字卡顿。
    assistant_id = str(uuid.uuid4())

    async def event_stream():
        full_chunks: list[str] = []
        response_meta: dict[str, Any] = default_response_meta()
        had_error = False
        yield sse_event("message_start", {"assistant_message_id": assistant_id})

        async for item in orchestrator.stream_reply(
            session,
            payload.content,
            history,
            user_id=current_user.id,
            channel=channel,
            is_guest=payload.is_guest,
            trigger_source=payload.trigger_source,
            memories=_memory_snapshots(list(memory_rows)),
            config=_config_snapshot(config_row),
            device_context=device_context,
            star_context=_star_snapshot(star_row),
            portrait_summary=portrait_snap,
            multimodal=payload.multimodal,
            attachments=payload.attachments,
            client_time=payload.client_time,
        ):
            event = item.get("event")
            data = item.get("data") or {}

            if event == "meta":
                # 仅 A 侧链路追踪，不下发客户端
                continue
            if event == "text_delta":
                text = str(data.get("text") or "")
                if text:
                    full_chunks.append(text)
                yield sse_event("text_delta", data)
            elif event == "control_cmd":
                # 先转发设备网关（离线只记录），再同步给 App 便于调试观察
                await device_gateway.dispatch_control_cmd(
                    device_hw_id,
                    str(data.get("command_type") or ""),
                    data.get("payload") or {},
                    int(data.get("ttl_seconds") or 30),
                    str(data.get("priority") or "normal"),
                )
                yield sse_event("control_cmd", data)
            elif event == "response_meta":
                # 先铺默认字段，再透传编排层返回的字段（只增不改）
                response_meta.update(data)
            elif event == "error":
                had_error = True
                yield sse_event("error", data)
            else:
                yield sse_event(str(event), data)

        final_text = "".join(full_chunks)

        # 全部内容推送完毕后再落库；error 为不可恢复中断，不落半截助手消息
        if not had_error:
            async with AsyncSessionLocal() as session_db:
                assistant_message = Message(
                    id=assistant_id,
                    session_id=session_id,
                    user_id=current_user.id,
                    role="assistant",
                    content=final_text,
                    emotion_tag=response_meta.get("emotion_tag"),
                )
                session_db.add(assistant_message)
                await persist_memory_updates(
                    session_db,
                    current_user.id,
                    response_meta.get("memory_updates") or [],
                    is_guest=payload.is_guest,
                )
                changed_fields = await _apply_side_effects(
                    session_db,
                    response_meta.get("side_effects") or [],
                    user_id=current_user.id,
                    device_db_id=session.device_id,
                    session_id=session_id,
                    is_guest=payload.is_guest,
                )
                target_session = await session_db.get(ConversationSession, session_id)
                if target_session is not None:
                    target_session.updated_at = datetime.now(timezone.utc)
                await session_db.commit()
                await session_db.refresh(assistant_message)
                if changed_fields:
                    await _push_config_sync_for_user(
                        session_db,
                        current_user.id,
                        changed_fields,
                        fallback_device_hw_id=device_hw_id,
                    )

            yield sse_event("response_meta", response_meta)

        yield sse_event("message_end", {"assistant_message_id": assistant_id})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/{session_id}/messages", response_model=ApiResponse[list[MessageOut]])
async def get_messages(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    result = await db.execute(
        select(Message).where(Message.session_id == session_id).order_by(Message.created_at.asc())
    )
    messages = result.scalars().all()
    return ApiResponse(data=[MessageOut.model_validate(m) for m in messages])
