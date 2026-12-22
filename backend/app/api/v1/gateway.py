"""面向第 2 层（L2 实时语音网关）的免 JWT 内部对话 SSE 与会话闭合路由。

设计要点（严格遵循 CONTRACT_L1_L2_L3.md 第 6 节定案 3 与零破坏原则）：
1. 鉴权：校验 ``X-Device-Id``（或请求体 ``device_id``）+ ``X-Device-Key``；
   若设备已生成 ``device_key_hash`` 则按 SHA-256 比对，未生成时本地开发回退 ``DEVICE_SERVICE_KEY``。
2. 硬件会话自动托管与中途换人切分保护：
   按 ``(device.id, effective_user_id)`` 复用 ``source="device"`` 的活跃会话；
   若检测到同一台设备上一轮未闭合会话归属另一用户（如 用户A->用户B 或 用户A->访客），
   立即安全闭合前序会话（前序为主人时异步触发 WF2 凝星，访客直接丢弃），再为当前说话人新建独立会话。
3. 首轮“引星续谈”置顶消费：
   主人新建硬件会话首轮对话时，自动检查 ``user_configs.pending_star_id``，
   非空且有效时挂载至 ``session.source_star_id`` 注入 WF1 ``star_context``，并清空 ``pending_star_id``。
4. 双通道指令防重放（契约定案 3）：
   100% 复用 WF1 编排器与副作用落库逻辑，仅经 HTTP SSE 返回 ``control_cmd`` 与 ``response_meta``，
   显式抑制向发起本次请求的同一 ``device_id`` 重复经 ``/api/v1/device/ws`` 广播同源控制指令。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.api.v1.messages import (
    _apply_side_effects,
    _config_snapshot,
    _get_or_create_config,
    _memory_snapshots,
    _push_config_sync_for_user,
    _star_snapshot,
    default_response_meta,
    get_cached_portrait_snapshot,
    sse_event,
)
from app.api.v1.sessions import _build_original_locked, _close_payload, _refresh_profile_after_close
from app.services.memory_service import persist_memory_updates
from app.workflows.star_archive_workflow import count_substantive_user_hanzi
import app.api.v1.uploads as uploads_mod
from app.core.security import hash_password
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import (
    ConversationSession,
    Device,
    DeviceTelemetry,
    Memory,
    Message,
    Reminder,
    Star,
    UploadedFile,
    User,
    UserConfig,
    UserDevice,
    UserProfile,
)
from app.schemas.common import ApiResponse
from app.schemas.reminder import ReminderOut
from app.schemas.user import SampleOut, validate_sample_url
from app.services.app_gateway import app_gateway
from app.services.workflow_orchestrator import orchestrator
from app.workflows import WF2Input, star_archive_workflow
from app.workflows.extended_contracts import WF6BiometricSummary

logger = logging.getLogger(__name__)

router = APIRouter()

DEFAULT_DEVICE_SERVICE_KEY = "dev-device-key-change-me"
GUEST_SYSTEM_USER_ID = "00000000-0000-0000-0000-000000000000"
GUEST_SYSTEM_PHONE = "__baize_guest__"

# 跟踪换人时异步触发的后台 WF2 归档任务，防止 GC 回收并支持单测确定性等待
_BACKGROUND_ARCHIVE_TASKS: set[asyncio.Task[Any]] = set()


async def flush_background_archives() -> None:
    """等待当前所有后台换人归档协程执行完毕（供单元测试与优雅停机使用）。"""
    if not _BACKGROUND_ARCHIVE_TASKS:
        return
    pending = list(_BACKGROUND_ARCHIVE_TASKS)
    await asyncio.gather(*pending, return_exceptions=True)


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _verify_device_key(device: Device, device_key: str | None) -> bool:
    if not device_key:
        return False
    if device.device_key_hash:
        return hmac.compare_digest(_hash_secret(device_key), device.device_key_hash)
    expected = os.getenv("DEVICE_SERVICE_KEY", DEFAULT_DEVICE_SERVICE_KEY)
    return bool(expected) and hmac.compare_digest(device_key, expected)


async def _authenticate_gateway_device(
    db: AsyncSession,
    *,
    header_device_id: str | None,
    body_device_id: str | None,
    x_device_key: str | None,
) -> Device:
    hdr_id = (header_device_id or "").strip()
    bdy_id = (body_device_id or "").strip()
    if hdr_id and bdy_id and hdr_id != bdy_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Device-Id 与请求体 device_id 不一致",
        )
    hw_device_id = hdr_id or bdy_id
    if not hw_device_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少 X-Device-Id 或 device_id",
        )
    if not x_device_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少 X-Device-Key",
        )

    device = await db.scalar(
        select(Device).where(Device.device_id == hw_device_id, Device.deleted_at.is_(None))
    )
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="设备不存在")
    if not _verify_device_key(device, x_device_key):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="设备密钥无效")
    return device


async def _get_or_create_guest_user(db: AsyncSession) -> User:
    """幂等获取系统级访客占位账号，满足 sessions/messages 外键非空约束且与真实主人物理隔离。"""
    guest = await db.get(User, GUEST_SYSTEM_USER_ID)
    if guest is not None:
        return guest
    guest = await db.scalar(select(User).where(User.phone == GUEST_SYSTEM_PHONE))
    if guest is not None:
        return guest
    guest = User(
        id=GUEST_SYSTEM_USER_ID,
        phone=GUEST_SYSTEM_PHONE,
        password_hash=hash_password(uuid.uuid4().hex),
        nickname="访客",
    )
    db.add(guest)
    await db.flush()
    return guest


def _is_guest_user_id(user_id: str | None) -> bool:
    return not user_id or user_id == GUEST_SYSTEM_USER_ID


async def _archive_owner_session_core(
    db: AsyncSession,
    session: ConversationSession,
    device: Device | None,
) -> dict[str, Any]:
    """对单条主人硬件会话执行幂等 WF2 凝星落库并返回 _close_payload 结构。"""
    existing_star = await db.scalar(
        select(Star)
        .where(Star.session_id == session.id, Star.deleted_at.is_(None))
        .order_by(Star.created_at.asc())
    )
    now = datetime.now(timezone.utc)
    if existing_star is not None:
        if session.status != "closed":
            session.status = "closed"
            session.closed_at = now
            await db.commit()
        return _close_payload(
            status_text="already_closed",
            archived=True,
            star=existing_star,
            reason=None,
        )

    message_rows = (
        await db.execute(
            select(Message)
            .where(Message.session_id == session.id)
            .order_by(Message.created_at.asc())
        )
    ).scalars().all()

    total_user_hanzi = sum(
        count_substantive_user_hanzi(m.content) for m in message_rows if m.role == "user"
    )
    has_explicit_moment = any(
        isinstance(m.attachments, list)
        and any(
            isinstance(a, dict) and str(a.get("photo_role") or "").lower() == "album_moment"
            for a in m.attachments
        )
        for m in message_rows
        if m.role == "user"
    )
    if total_user_hanzi < 6 and not has_explicit_moment:
        session.status = "closed"
        session.closed_at = session.closed_at or now
        await db.commit()
        return _close_payload(
            status_text="closed",
            archived=False,
            star=None,
            reason="insufficient_content",
        )

    recent_star_rows = (
        await db.execute(
            select(Star)
            .where(Star.user_id == session.user_id, Star.deleted_at.is_(None))
            .order_by(Star.created_at.desc())
            .limit(5)
        )
    ).scalars().all()

    dev_ctx = (
        {
            "device_id": device.device_id,
            "online": True,
            "firmware_version": device.firmware_version,
        }
        if device is not None
        else None
    )

    archived = False
    reason: str | None = None
    degraded = False
    error_code: str | None = None
    star: Star | None = None
    wf3_new_star = None
    wf3_clues = None

    try:
        req = WF2Input(
            request_id=str(uuid.uuid4()),
            user_id=session.user_id,
            session_id=session.id,
            source="device",
            is_guest=False,
            messages=[
                {
                    "role": m.role,
                    "content": m.content,
                    "created_at": m.created_at,
                    "attachments": m.attachments,
                }
                for m in message_rows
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
            device_context=dev_ctx,
            client_time=now,
        )
        result = await star_archive_workflow.run(req)
        archived = bool(result.archived)
        reason = result.reason
        error_code = result.error_code
        degraded = result.status == "degraded"

        if archived and result.star is not None:
            p = result.star
            star = Star(
                user_id=session.user_id,
                session_id=session.id,
                title=p.title,
                summary=p.summary,
                four_symbol=p.four_symbol,
                star_host=p.star_host,
                color=p.color,
                emotion_type=p.emotion_type,
                scene_tag=p.scene_tag,
                tags=list(p.tags or []),
                source=p.source,
                star_time=p.star_time,
                classic_note=p.classic_note,
                care_note=p.care_note,
                original_locked=_build_original_locked(list(message_rows)),
            )
            db.add(star)

            user_config = await db.get(UserConfig, session.user_id)
            if user_config is not None and user_config.pending_star_id:
                user_config.pending_star_id = None

            # A-2 同步：硬件短会话（<5 轮）WF2 提炼的长期记忆落库，并记录线索供闭合后平滑迭代 WF3 画像
            if result.memories:
                await persist_memory_updates(db, session.user_id, result.memories, is_guest=False)
            wf3_new_star = result.star
            wf3_clues = result.profile_clues
    except Exception:
        logger.exception("网关会话 WF2 凝星异常：session_id=%s", session.id)
        archived = False
        reason = "workflow_error"
        error_code = "invalid_output"
        star = None

    session.status = "closed"
    session.closed_at = session.closed_at or now
    await db.commit()
    if star is not None:
        await db.refresh(star)
        if not _is_guest_user_id(session.user_id):
            try:
                from app.api.v1.stars import hydrate_star_out_list

                hydrated = await hydrate_star_out_list(db, [star])
                star_payload = (
                    hydrated[0].model_dump(mode="json")
                    if hydrated
                    else StarOut.model_validate(star).model_dump(mode="json")
                )
                await app_gateway.send_to_user(session.user_id, "star.created", {"star": star_payload})
                await app_gateway.send_to_user(
                    session.user_id,
                    "album.updated",
                    {"star_id": star.id, "session_id": session.id},
                )
            except Exception:
                logger.warning("推送硬件凝星至 App WS 跳过：session_id=%s", session.id)

    if wf3_new_star is not None and not _is_guest_user_id(session.user_id):
        wf3_task = asyncio.create_task(
            _refresh_profile_after_close(
                user_id=session.user_id,
                new_star=wf3_new_star,
                profile_clues=wf3_clues,
                client_time=now,
            )
        )
        _BACKGROUND_ARCHIVE_TASKS.add(wf3_task)
        wf3_task.add_done_callback(_BACKGROUND_ARCHIVE_TASKS.discard)

    return _close_payload(
        status_text="closed",
        archived=archived,
        star=star,
        reason=reason,
        degraded=degraded,
        error_code=error_code,
    )


async def _archive_switched_session_bg(session_id: str, device_db_id: str | None) -> None:
    """换人切分旧会话后的后台异步 WF2 凝星任务。"""
    try:
        async with AsyncSessionLocal() as bg_db:
            session = await bg_db.get(ConversationSession, session_id)
            if session is None or _is_guest_user_id(session.user_id):
                return
            device = await bg_db.get(Device, device_db_id) if device_db_id else None
            await _archive_owner_session_core(bg_db, session, device)
    except Exception:
        logger.exception("换人异步归档旧会话失败：session_id=%s", session_id)


def _spawn_background_archive(session_id: str, device_db_id: str | None) -> None:
    task = asyncio.create_task(_archive_switched_session_bg(session_id, device_db_id))
    _BACKGROUND_ARCHIVE_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_ARCHIVE_TASKS.discard)


class GatewayChatRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    device_id: str | None = None
    hardware_session_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("hardware_session_id", "device_session_id", "gw_session_id"),
    )
    user_id: str | None = None
    is_guest: bool = False
    trigger_source: Literal[
        "chat", "voice_companion", "silent_comfort", "reminder_reply", "hd_capture_followup"
    ] = "chat"
    text: str = Field(
        default="",
        validation_alias=AliasChoices("text", "content", "message"),
    )
    multimodal: dict[str, Any] | None = None
    attachments: list[dict[str, Any]] | None = None
    device_context: dict[str, Any] | None = None
    client_time: datetime | None = None

    @field_validator("trigger_source", mode="before")
    @classmethod
    def _normalize_trigger(cls, value: Any) -> Any:
        if value is None or value == "":
            return "chat"
        mapping = {
            "voice": "voice_companion",
            "normal": "chat",
            "companion_inline": "chat",
            "voice_companion": "voice_companion",
            "hd_capture": "hd_capture_followup",
        }
        return mapping.get(str(value), value)

    @field_validator("attachments", mode="before")
    @classmethod
    def _normalize_attachments(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        return [{"type": "image", "url": item} if isinstance(item, str) else item for item in value]


class GatewayCloseRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    device_id: str | None = None
    session_id: str | None = None
    hardware_session_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("hardware_session_id", "device_session_id", "gw_session_id"),
    )
    user_id: str | None = None
    is_guest: bool = False
    reason: str | None = None


def _normalize_multimodal(
    multimodal: dict[str, Any] | None,
    attachments: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    mm: dict[str, Any] = dict(multimodal or {})
    if "paralinguistic_emotion" in mm and not mm.get("paralinguistic_tag"):
        mm["paralinguistic_tag"] = mm["paralinguistic_emotion"]

    img_urls: list[str] = list(mm.get("image_urls") or [])
    is_hd = bool(mm.get("is_hd_capture", False))
    for item in attachments or []:
        if not isinstance(item, dict):
            continue
        url = item.get("url") or item.get("image_url")
        mime = str(item.get("mime_type") or item.get("content_type") or item.get("type") or "")
        if isinstance(url, str) and url.strip() and ("image" in mime or not mime):
            u = url.strip()
            if u not in img_urls:
                img_urls.append(u)
        if bool(item.get("is_hd_capture")) or mime == "hd_capture":
            is_hd = True

    if img_urls:
        mm["image_urls"] = img_urls
    if is_hd:
        mm["is_hd_capture"] = True

    return mm or None


def _extract_structured_effects(raw_effects: list[Any]) -> dict[str, Any]:
    """从 side_effects 提取网关消费的结构化标识。"""
    rename_wake_word: str | None = None
    set_vision_privacy: dict[str, Any] | None = None
    request_hd_capture: dict[str, Any] | None = None
    play_audio: dict[str, Any] | None = None

    for item in raw_effects or []:
        if not isinstance(item, dict):
            continue
        etype = item.get("type")
        if etype == "rename_wake_word" and item.get("wake_word"):
            rename_wake_word = str(item["wake_word"])
        elif etype == "set_vision_privacy" and item.get("action") in {"open", "close"}:
            act = str(item["action"])
            set_vision_privacy = {
                "action": act,
                "vision_privacy": act == "open",
            }
        elif etype == "request_hd_capture":
            request_hd_capture = {"reason": str(item.get("reason") or "高清细节确认")}
        elif etype == "play_audio" and item.get("track_code"):
            play_audio = {
                "track_code": str(item["track_code"]),
                "action": str(item.get("action") or "play"),
            }

    return {
        "rename_wake_word": rename_wake_word,
        "set_vision_privacy": set_vision_privacy,
        "request_hd_capture": request_hd_capture,
        "play_audio": play_audio,
    }


DEFAULT_DEVICE_VOICE_ID = "loli"


def _normalize_device_voice_id(raw_vid: str | None) -> str:
    cleaned = (raw_vid or "").strip()
    if cleaned in {"", "default", "baize"}:
        return DEFAULT_DEVICE_VOICE_ID
    return cleaned


def _guest_shared_config_snapshot(config_row: UserConfig | None) -> dict[str, Any] | None:
    """访客态复用桌搭当前公共伴宠设置（音色/性格/共情比/唤醒词/皮肤/灵眸），严格剥离主人私人忌口与敏感话题。"""
    snap = _config_snapshot(config_row)
    if not snap:
        return None
    sanitized = dict(snap)
    sanitized["ignore_foods"] = []
    sanitized["sensitive_topics"] = []
    sanitized["pending_star_id"] = None
    return sanitized


def _suggested_voice_meta(config_row: UserConfig | None, expression: str) -> dict[str, Any]:
    voice_id = _normalize_device_voice_id(config_row.voice_id if config_row else None)
    tone = (config_row.personality_tone if config_row and config_row.personality_tone else None) or "gentle"

    if expression == "sleepy":
        rate = "-10%"
        pace = "slow"
    elif expression in {"empathetic", "sad"}:
        rate = "-2%"
        pace = "slow"
    else:
        rate = "+4%"
        pace = "normal"

    return {
        "voice_id": voice_id,
        "personality_tone": tone,
        "suggested_rate": rate,
        "suggested_speech_pace": pace,
    }


@router.post("/sessions/chat")
async def gateway_session_chat(
    payload: GatewayChatRequest,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=payload.device_id,
        x_device_key=x_device_key,
    )

    # 1. 解析说话人身份（主人 vs 访客）
    effective_is_guest = bool(payload.is_guest)
    if effective_is_guest:
        guest_user = await _get_or_create_guest_user(db)
        effective_user_id = guest_user.id
    else:
        requested_uid = (payload.user_id or "").strip() or (device.default_user_id or "").strip()
        if not requested_uid:
            # 设备尚未绑定默认主人且未显式传 user_id 时安全降级为访客态
            effective_is_guest = True
            guest_user = await _get_or_create_guest_user(db)
            effective_user_id = guest_user.id
        else:
            owner_user = await db.get(User, requested_uid)
            if owner_user is None or owner_user.deleted_at is not None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
            if requested_uid != device.default_user_id:
                bound = await db.scalar(
                    select(UserDevice.id).where(
                        UserDevice.user_id == requested_uid,
                        UserDevice.device_id == device.id,
                    )
                )
                if bound is None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="该用户未绑定此设备",
                    )
            effective_user_id = owner_user.id

    # 2. 硬件端会话自动托管与中途换人切分保护
    now = datetime.now(timezone.utc)
    active_hw_sessions = (
        await db.execute(
            select(ConversationSession)
            .where(
                ConversationSession.device_id == device.id,
                ConversationSession.source == "device",
                ConversationSession.status == "active_draft",
                ConversationSession.deleted_at.is_(None),
            )
            .order_by(ConversationSession.updated_at.desc())
        )
    ).scalars().all()

    session: ConversationSession | None = None
    sessions_to_archive_bg: list[str] = []

    for candidate in active_hw_sessions:
        if candidate.user_id == effective_user_id and session is None:
            session = candidate
        else:
            # 同一台设备检测到换人（或存在多余孤儿草稿）：立即闭合旧会话，严防记忆串台
            candidate.status = "closed"
            candidate.closed_at = now
            if _is_guest_user_id(candidate.user_id):
                await _cleanup_guest_session_uploads(db, candidate.id, now)
            else:
                sessions_to_archive_bg.append(candidate.id)

    is_new_session = False
    if session is None:
        session = ConversationSession(
            user_id=effective_user_id,
            device_id=device.id,
            source="device",
            status="active_draft",
        )
        db.add(session)
        await db.flush()
        is_new_session = True

    # 3. 取当前会话历史（不含本轮输入，且显式剥离历史附件、确保非空 content）
    history_rows = (
        await db.execute(
            select(Message)
            .where(Message.session_id == session.id)
            .order_by(Message.created_at.desc())
            .limit(12)
        )
    ).scalars().all()
    history = [
        {
            "role": m.role,
            "content": (m.content or "").strip() or "[无声抚摸互动]",
            "emotion_tag": m.emotion_tag,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in reversed(history_rows)
    ]

    # 4. 组装主人上下文 & 首轮“引星续谈”置顶消费；访客态保持桌搭公共伴宠设置（音色/语调/唤醒词）一致，仅屏蔽主人个人独特记忆、星辰、画像与私人忌口
    config_row: UserConfig | None = None
    shared_device_config_row: UserConfig | None = None
    memory_rows: list[Memory] = []
    star_row: Star | None = None
    portrait_snap: dict[str, Any] | None = None
    mounted_pending_star_id: str | None = None
    pre_sync_fields: list[str] = []

    if effective_is_guest:
        primary_owner_uid = (device.default_user_id or "").strip()
        if not primary_owner_uid:
            primary_owner_uid = (
                await db.scalar(
                    select(UserDevice.user_id)
                    .where(UserDevice.device_id == device.id)
                    .order_by(UserDevice.bound_at.asc())
                    .limit(1)
                )
                or ""
            ).strip()
        if primary_owner_uid and not _is_guest_user_id(primary_owner_uid):
            shared_device_config_row = await db.get(UserConfig, primary_owner_uid)
    else:
        config_row = await db.get(UserConfig, effective_user_id)
        incoming_vp = (payload.device_context or {}).get("vision_privacy")
        incoming_vid_raw = (payload.device_context or {}).get("voice_id")
        incoming_vid = incoming_vid_raw.strip() if isinstance(incoming_vid_raw, str) else ""
        if isinstance(incoming_vp, bool) or incoming_vid:
            if config_row is None:
                config_row = await _get_or_create_config(db, effective_user_id)
            if isinstance(incoming_vp, bool) and config_row.vision_privacy != incoming_vp:
                config_row.vision_privacy = incoming_vp
                pre_sync_fields.append("vision_privacy")
            if incoming_vid and config_row.voice_id != incoming_vid:
                config_row.voice_id = incoming_vid
                pre_sync_fields.append("voice_id")
        if (is_new_session or len(history) == 0) and config_row is not None and config_row.pending_star_id:
            pending_star = await db.get(Star, config_row.pending_star_id)
            if (
                pending_star is not None
                and pending_star.user_id == effective_user_id
                and pending_star.deleted_at is None
            ):
                session.source_star_id = pending_star.id
                star_row = pending_star
                mounted_pending_star_id = pending_star.id
            # 挂载成功后（或悬空失效时）即刻清空 pending_star_id
            config_row.pending_star_id = None

        if star_row is None and session.source_star_id:
            s_candidate = await db.get(Star, session.source_star_id)
            if (
                s_candidate is not None
                and s_candidate.user_id == effective_user_id
                and s_candidate.deleted_at is None
            ):
                star_row = s_candidate

        memory_rows = list(
            (
                await db.execute(
                    select(Memory)
                    .where(
                        Memory.user_id == effective_user_id,
                        Memory.status == "active",
                        Memory.deleted_at.is_(None),
                    )
                    .order_by(Memory.importance.desc())
                    .limit(20)
                )
            ).scalars().all()
        )
        portrait_snap = await get_cached_portrait_snapshot(db, effective_user_id)

    # 5. 组装设备与多模态上下文
    dev_ctx: dict[str, Any] = dict(payload.device_context or {})
    dev_ctx["device_id"] = device.device_id
    dev_ctx["online"] = True
    if not dev_ctx.get("firmware_version") and device.firmware_version:
        dev_ctx["firmware_version"] = device.firmware_version

    normalized_mm = _normalize_multimodal(payload.multimodal, payload.attachments)
    para_tag = (normalized_mm or {}).get("paralinguistic_tag")

    # 6. 保存用户消息（严禁写入空字符串 content=""）并提交会话切分 / pending_star_id 消费
    clean_input_text = (payload.text or "").strip()
    stored_user_content = clean_input_text or "[无声抚摸互动]"
    user_message = Message(
        session_id=session.id,
        user_id=effective_user_id,
        role="user",
        content=stored_user_content,
        emotion_tag=str(para_tag) if para_tag else None,
        attachments=payload.attachments or None,
    )
    db.add(user_message)
    session.updated_at = now
    await db.commit()

    if payload.attachments and not effective_is_guest:
        try:
            await app_gateway.send_to_user(
                effective_user_id,
                "album.updated",
                {"session_id": session.id, "device_id": device.device_id},
            )
        except Exception:
            pass

    if pre_sync_fields and not effective_is_guest:
        await _push_config_sync_for_user(
            db,
            effective_user_id,
            pre_sync_fields,
            suppress_device_hw_id=device.device_id,
        )

    # 提交完成后异步触发前一位主人的旧会话 WF2 凝星
    for old_sid in sessions_to_archive_bg:
        _spawn_background_archive(old_sid, device.id)

    session_id = session.id
    device_db_id = device.id
    device_hw_id = device.device_id
    turn_id = str(uuid.uuid4())
    assistant_id = str(uuid.uuid4())
    effective_voice_cfg_row = shared_device_config_row if effective_is_guest else config_row
    config_snap = (
        _guest_shared_config_snapshot(shared_device_config_row)
        if effective_is_guest
        else _config_snapshot(config_row)
    )
    memory_snaps = [] if effective_is_guest else _memory_snapshots(memory_rows)
    star_snap = None if effective_is_guest else _star_snapshot(star_row)
    llm_history = history
    initial_voice_id = _normalize_device_voice_id(
        effective_voice_cfg_row.voice_id if effective_voice_cfg_row else None
    )

    async def event_stream():
        full_chunks: list[str] = []
        response_meta: dict[str, Any] = default_response_meta()
        raw_ctrl_cmd: dict[str, Any] | None = None
        had_error = False

        yield sse_event(
            "message_start",
            {
                "assistant_message_id": assistant_id,
                "session_id": session_id,
                "turn_id": turn_id,
                "hardware_session_id": payload.hardware_session_id,
                "user_id": None if effective_is_guest else effective_user_id,
                "is_guest": effective_is_guest,
                "voice_id": initial_voice_id,
                "switched_previous_sessions": sessions_to_archive_bg,
                "mounted_star_id": mounted_pending_star_id,
            },
        )

        async for item in orchestrator.stream_reply(
            session,
            payload.text,
            llm_history,
            request_id=turn_id,
            user_id=effective_user_id,
            channel="device",
            is_guest=effective_is_guest,
            trigger_source=payload.trigger_source,
            memories=memory_snaps,
            config=config_snap,
            device_context=dev_ctx,
            star_context=star_snap,
            portrait_summary=portrait_snap,
            multimodal=normalized_mm,
            attachments=payload.attachments,
            client_time=payload.client_time,
        ):
            event = item.get("event")
            data = item.get("data") or {}

            if event == "meta":
                continue
            if event == "text_delta":
                piece = str(data.get("text") or "")
                if piece:
                    full_chunks.append(piece)
                yield sse_event("text_delta", data)
            elif event == "control_cmd":
                # 契约定案 3：抑制向发起本次请求的 device_id 重复经 /api/v1/device/ws 广播！
                # 暂存并与 response_meta 的 expression/action_card_code/play_audio 合并为单条权威 control_cmd 下发
                raw_ctrl_cmd = dict(data)
            elif event == "response_meta":
                response_meta.update(data)
            elif event == "error":
                had_error = True
                yield sse_event("error", data)
            else:
                yield sse_event(str(event), data)

        final_text = "".join(full_chunks)

        if not had_error:
            structured_fx = _extract_structured_effects(response_meta.get("side_effects") or [])
            expr = str(response_meta.get("expression") or "calm")
            action_card_code = response_meta.get("action_card_code")

            latest_config: UserConfig | None = config_row
            async with AsyncSessionLocal() as session_db:
                assistant_message = Message(
                    id=assistant_id,
                    session_id=session_id,
                    user_id=effective_user_id,
                    role="assistant",
                    content=final_text,
                    emotion_tag=response_meta.get("emotion_tag"),
                )
                session_db.add(assistant_message)
                await persist_memory_updates(
                    session_db,
                    effective_user_id,
                    response_meta.get("memory_updates") or [],
                    is_guest=effective_is_guest,
                )
                changed_fields = await _apply_side_effects(
                    session_db,
                    response_meta.get("side_effects") or [],
                    user_id=effective_user_id,
                    device_db_id=device_db_id,
                    session_id=session_id,
                    is_guest=effective_is_guest,
                )
                target_session = await session_db.get(ConversationSession, session_id)
                if target_session is not None:
                    target_session.updated_at = datetime.now(timezone.utc)
                await session_db.commit()

                if not effective_is_guest:
                    latest_config = await session_db.get(UserConfig, effective_user_id)
                    if changed_fields:
                        # 同步通知 App WS，但显式抑制向本次同源请求的 device_hw_id 重复发 WS 指令
                        await _push_config_sync_for_user(
                            session_db,
                            effective_user_id,
                            changed_fields,
                            suppress_device_hw_id=device_hw_id,
                        )

            # 发射单条完整权威 control_cmd（含神态 emotion、穴位动作卡 action_card_code、五音 play_audio）
            base_payload = dict((raw_ctrl_cmd or {}).get("payload") or {})
            base_payload.update(
                {
                    "state": expr,
                    "emotion": expr,
                    "expression": expr,
                    "action_card_code": action_card_code,
                    "play_audio": structured_fx["play_audio"],
                }
            )
            ctrl_event = {
                "request_id": turn_id,
                "turn_id": turn_id,
                "command_type": str((raw_ctrl_cmd or {}).get("command_type") or "command.display"),
                "payload": base_payload,
                "ttl_seconds": int((raw_ctrl_cmd or {}).get("ttl_seconds") or 30),
                "priority": str((raw_ctrl_cmd or {}).get("priority") or "normal"),
            }
            yield sse_event("control_cmd", ctrl_event)

            voice_meta = _suggested_voice_meta(
                shared_device_config_row if effective_is_guest else latest_config,
                expr,
            )
            response_meta.update(
                {
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "emotion": expr,
                    "voice_id": voice_meta["voice_id"],
                    "suggested_tts_rate": voice_meta["suggested_rate"],
                    "voice_config": voice_meta,
                    "play_audio": structured_fx["play_audio"],
                    "rename_wake_word": None
                    if effective_is_guest
                    else structured_fx["rename_wake_word"],
                    "set_vision_privacy": None
                    if effective_is_guest
                    else structured_fx["set_vision_privacy"],
                    "request_hd_capture": structured_fx["request_hd_capture"],
                }
            )
            yield sse_event("response_meta", response_meta)

        yield sse_event(
            "message_end",
            {
                "assistant_message_id": assistant_id,
                "session_id": session_id,
                "turn_id": turn_id,
            },
        )

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/sessions/close", response_model=ApiResponse[dict])
async def gateway_session_close(
    payload: GatewayCloseRequest = Body(default_factory=GatewayCloseRequest),
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[dict]:
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=payload.device_id,
        x_device_key=x_device_key,
    )

    session: ConversationSession | None = None
    if payload.session_id:
        session = await db.scalar(
            select(ConversationSession).where(
                ConversationSession.id == payload.session_id,
                ConversationSession.device_id == device.id,
                ConversationSession.deleted_at.is_(None),
            )
        )
        if session is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    else:
        stmt = (
            select(ConversationSession)
            .where(
                ConversationSession.device_id == device.id,
                ConversationSession.source == "device",
                ConversationSession.status == "active_draft",
                ConversationSession.deleted_at.is_(None),
            )
            .order_by(ConversationSession.updated_at.desc())
        )
        if payload.user_id and not payload.is_guest:
            stmt = stmt.where(ConversationSession.user_id == payload.user_id)
        session = await db.scalar(stmt)

    if session is None:
        data = _close_payload(
            status_text="no_active_session",
            archived=False,
            star=None,
            reason="no_active_session",
        )
        data.update({"session_id": None, "is_guest": bool(payload.is_guest)})
        return ApiResponse(data=data)

    guest = bool(payload.is_guest) or _is_guest_user_id(session.user_id) or session.source == "guest"
    now = datetime.now(timezone.utc)

    if guest:
        # 访客会话硬隔离：直接闭合丢弃、清理访客临时上传附件，严禁触发 WF2 凝星
        await _cleanup_guest_session_uploads(db, session.id, now)
        if session.status != "closed":
            session.status = "closed"
            session.closed_at = now
        await db.commit()
        data = _close_payload(
            status_text="closed",
            archived=False,
            star=None,
            reason="guest_session_discarded",
        )
        data.update({"session_id": session.id, "is_guest": True})
        return ApiResponse(data=data)

    data = await _archive_owner_session_core(db, session, device)
    data.update({"session_id": session.id, "is_guest": False})
    return ApiResponse(data=data)


async def _cleanup_guest_session_uploads(
    db: AsyncSession,
    session_id: str,
    now: datetime,
) -> None:
    """清理访客会话期间上传的临时受控图片/音频文件，确保会话结束后不残留、不入星图。"""
    msg_rows = (
        await db.execute(select(Message.attachments).where(Message.session_id == session_id))
    ).scalars().all()
    guest_urls: set[str] = set()
    for atts in msg_rows:
        for item in atts or []:
            if isinstance(item, dict):
                u = str(item.get("url") or "").strip()
                if u.startswith("/static/"):
                    guest_urls.add(u)
    if not guest_urls:
        return
    records = (
        await db.execute(
            select(UploadedFile).where(
                UploadedFile.user_id == GUEST_SYSTEM_USER_ID,
                UploadedFile.url.in_(guest_urls),
                UploadedFile.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    for rec in records:
        rec.deleted_at = now
        (uploads_mod.UPLOAD_ROOT / rec.kind / rec.filename).unlink(missing_ok=True)


class GatewayOwnerSamplesRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    device_id: str | None = None
    user_id: str | None = None
    face_image_url: str | None = None
    voiceprint_url: str | None = None

    @field_validator("face_image_url", "voiceprint_url")
    @classmethod
    def _check_sample_url(cls, value: str | None) -> str | None:
        return validate_sample_url(value)


@router.put("/owner-samples", response_model=ApiResponse[SampleOut])
async def gateway_update_owner_samples(
    payload: GatewayOwnerSamplesRequest,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SampleOut]:
    """供实板一键注册脚本与 L2 网关更新设备绑定主理人的正脸/声纹样本 URL。"""
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=payload.device_id,
        x_device_key=x_device_key,
    )
    target_uid = (payload.user_id or "").strip() or (device.default_user_id or "").strip()
    if not target_uid:
        raise HTTPException(status_code=400, detail="设备尚未绑定默认主理人")

    owner = await db.get(User, target_uid)
    if owner is None or owner.deleted_at is not None:
        raise HTTPException(status_code=404, detail="主理人用户不存在")
    if target_uid != device.default_user_id:
        bound = await db.scalar(
            select(UserDevice.id).where(
                UserDevice.user_id == target_uid,
                UserDevice.device_id == device.id,
            )
        )
        if bound is None:
            raise HTTPException(status_code=403, detail="该用户未绑定此设备")

    provided = payload.model_dump(exclude_unset=True)
    if "face_image_url" in provided:
        owner.face_image_url = provided["face_image_url"]
    if "voiceprint_url" in provided:
        owner.voiceprint_url = provided["voiceprint_url"]
    await db.commit()
    await db.refresh(owner)
    return ApiResponse(
        data=SampleOut(face_image_url=owner.face_image_url, voiceprint_url=owner.voiceprint_url)
    )


async def _ensure_telemetry_table(db: AsyncSession) -> None:
    conn = await db.connection()
    await conn.run_sync(lambda sync_conn: DeviceTelemetry.__table__.create(sync_conn, checkfirst=True))


class GatewayTelemetryRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    device_id: str | None = None
    user_id: str | None = None
    is_guest: bool = False
    record_type: Literal["pulse", "environment", "breathing", "telemetry", "sensor_event"] = Field(
        default="telemetry",
        validation_alias=AliasChoices("record_type", "event_type"),
    )
    heart_rate_bpm: int | None = Field(default=None, ge=30, le=220)
    spo2_pct: float | None = Field(default=None, ge=70.0, le=100.0)
    temperature_c: float | None = Field(
        default=None,
        validation_alias=AliasChoices("temperature_c", "temp_comp_c"),
    )
    humidity_pct: float | None = Field(
        default=None,
        validation_alias=AliasChoices("humidity_pct", "humidity_rh"),
    )
    ambient_lux: float | None = Field(
        default=None,
        validation_alias=AliasChoices("ambient_lux", "als_lux"),
    )
    is_dark_env: bool | None = Field(
        default=None,
        validation_alias=AliasChoices("is_dark_env", "is_dark"),
    )
    breath_before_bpm: int | None = Field(
        default=None,
        ge=30,
        le=220,
        validation_alias=AliasChoices("breath_before_bpm", "hr_before_bpm", "before_bpm"),
    )
    breath_after_bpm: int | None = Field(
        default=None,
        ge=30,
        le=220,
        validation_alias=AliasChoices("breath_after_bpm", "hr_after_bpm", "after_bpm"),
    )
    duration_sec: int | None = Field(default=None, ge=0, le=7200)
    extra: dict[str, Any] | None = None
    recorded_at: datetime | None = Field(
        default=None,
        validation_alias=AliasChoices("recorded_at", "client_time"),
    )

    @field_validator("heart_rate_bpm", "spo2_pct", "breath_before_bpm", "breath_after_bpm", mode="before")
    @classmethod
    def _zero_biometric_as_none(cls, value: Any) -> Any:
        if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) <= 0:
            return None
        return value


@router.post("/telemetry", response_model=ApiResponse[dict])
async def gateway_ingest_telemetry(
    payload: GatewayTelemetryRequest,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[dict]:
    """免 JWT 探脉生理（BPM/SpO2）、微环境（校准温湿度/暗光）与 4-7-8 呼吸前后心率持久化接口。"""
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=payload.device_id,
        x_device_key=x_device_key,
    )
    if payload.is_guest:
        return ApiResponse(data={"saved": False, "reason": "guest_skipped"})

    target_uid = (payload.user_id or "").strip() or (device.default_user_id or "").strip()
    if not target_uid:
        return ApiResponse(data={"saved": False, "reason": "no_bound_owner"})

    owner = await db.get(User, target_uid)
    if owner is None or owner.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target_uid != device.default_user_id:
        bound = await db.scalar(
            select(UserDevice.id).where(
                UserDevice.user_id == target_uid,
                UserDevice.device_id == device.id,
            )
        )
        if bound is None:
            raise HTTPException(status_code=403, detail="该用户未绑定此设备")

    has_metric = any(
        val is not None
        for val in (
            payload.heart_rate_bpm,
            payload.spo2_pct,
            payload.temperature_c,
            payload.humidity_pct,
            payload.ambient_lux,
            payload.is_dark_env,
            payload.breath_before_bpm,
            payload.breath_after_bpm,
            payload.duration_sec,
        )
    )
    if not has_metric and not payload.extra:
        return ApiResponse(data={"saved": False, "reason": "empty_metrics"})

    await _ensure_telemetry_table(db)
    rec_type = payload.record_type
    if rec_type == "telemetry":
        if payload.breath_before_bpm is not None or payload.breath_after_bpm is not None:
            rec_type = "breathing"
        elif payload.heart_rate_bpm is not None or payload.spo2_pct is not None:
            rec_type = "pulse"
        elif payload.temperature_c is not None or payload.humidity_pct is not None:
            rec_type = "environment"

    row = DeviceTelemetry(
        user_id=owner.id,
        device_id=device.id,
        record_type=rec_type,
        heart_rate_bpm=payload.heart_rate_bpm,
        spo2_pct=payload.spo2_pct,
        temperature_c=payload.temperature_c,
        humidity_pct=payload.humidity_pct,
        ambient_lux=payload.ambient_lux,
        is_dark_env=payload.is_dark_env,
        breath_before_bpm=payload.breath_before_bpm,
        breath_after_bpm=payload.breath_after_bpm,
        duration_sec=payload.duration_sec,
        extra=payload.extra,
        recorded_at=payload.recorded_at or datetime.now(timezone.utc),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    try:
        await app_gateway.send_to_user(
            owner.id,
            "device_status",
            {
                "device_id": device.device_id,
                "online_status": "online",
                "temperature_c": row.temperature_c,
                "humidity_pct": row.humidity_pct,
                "heart_rate_bpm": row.heart_rate_bpm,
                "spo2_pct": row.spo2_pct,
                "ambient_lux": row.ambient_lux,
                "is_dark_env": row.is_dark_env,
                "breath_before_bpm": row.breath_before_bpm,
                "breath_after_bpm": row.breath_after_bpm,
            },
        )
    except Exception:
        pass
    return ApiResponse(
        data={
            "saved": True,
            "telemetry_id": row.id,
            "record_type": row.record_type,
            "user_id": row.user_id,
        }
    )


async def persist_ws_sensor_telemetry(device_hw_id: str, payload: dict[str, Any]) -> bool:
    """兼容 /api/v1/device/ws 的 sensor.event 生理/微环境/呼吸上报持久化。"""
    if not isinstance(payload, dict) or payload.get("valid") is False:
        return False
    sensor = str(payload.get("sensor") or "").strip().lower()
    val = payload.get("value")

    hr = payload.get("heart_rate_bpm")
    spo2 = payload.get("spo2_pct")
    temp_c = payload.get("temperature_c", payload.get("temp_comp_c"))
    hum = payload.get("humidity_pct", payload.get("humidity_rh"))
    lux = payload.get("ambient_lux", payload.get("als_lux"))
    b_before = payload.get("breath_before_bpm", payload.get("hr_before_bpm", payload.get("before_bpm")))
    b_after = payload.get("breath_after_bpm", payload.get("hr_after_bpm", payload.get("after_bpm")))
    dur = payload.get("duration_sec")

    if isinstance(b_before, (int, float)) and float(b_before) <= 0:
        b_before = None
    if isinstance(b_after, (int, float)) and float(b_after) <= 0:
        b_after = None

    if isinstance(val, (int, float)):
        if sensor in {"hr", "heart_rate", "pulse"} and hr is None:
            hr = int(round(float(val)))
        elif sensor == "spo2" and spo2 is None:
            spo2 = float(val)
        elif sensor in {"temp", "temperature"} and temp_c is None:
            temp_c = float(val)
        elif sensor in {"humidity", "rh"} and hum is None:
            hum = float(val)
        elif sensor in {"light", "als", "lux"} and lux is None:
            lux = float(val)

    is_breath_event = ("breath" in sensor) and isinstance(dur, (int, float)) and float(dur) > 0
    if all(x is None for x in (hr, spo2, temp_c, hum, lux, b_before, b_after)) and not is_breath_event:
        return False

    async with AsyncSessionLocal() as db:
        device = await db.scalar(
            select(Device).where(Device.device_id == device_hw_id, Device.deleted_at.is_(None))
        )
        if device is None or not device.default_user_id:
            return False
        await _ensure_telemetry_table(db)
        rec_type = (
            "breathing"
            if (b_before is not None or b_after is not None or "breath" in sensor)
            else ("pulse" if (hr is not None or spo2 is not None) else "environment")
        )
        row = DeviceTelemetry(
            user_id=device.default_user_id,
            device_id=device.id,
            record_type=rec_type,
            heart_rate_bpm=int(hr) if isinstance(hr, (int, float)) and 30 <= int(hr) <= 220 else None,
            spo2_pct=float(spo2) if isinstance(spo2, (int, float)) and 70.0 <= float(spo2) <= 100.0 else None,
            temperature_c=float(temp_c) if isinstance(temp_c, (int, float)) else None,
            humidity_pct=float(hum) if isinstance(hum, (int, float)) else None,
            ambient_lux=float(lux) if isinstance(lux, (int, float)) else None,
            breath_before_bpm=int(b_before) if isinstance(b_before, (int, float)) else None,
            breath_after_bpm=int(b_after) if isinstance(b_after, (int, float)) else None,
            duration_sec=int(dur) if isinstance(dur, (int, float)) else None,
            extra={"source": "device_ws", "sensor": sensor},
        )
        db.add(row)
        await db.commit()
        try:
            await app_gateway.send_to_user(
                device.default_user_id,
                "device_status",
                {
                    "device_id": device.device_id,
                    "online_status": "online",
                    "temperature_c": row.temperature_c,
                    "humidity_pct": row.humidity_pct,
                    "heart_rate_bpm": row.heart_rate_bpm,
                    "spo2_pct": row.spo2_pct,
                    "ambient_lux": row.ambient_lux,
                    "breath_before_bpm": row.breath_before_bpm,
                    "breath_after_bpm": row.breath_after_bpm,
                },
            )
        except Exception:
            pass
        return True


async def build_wf6_biometric_summary(
    db: AsyncSession,
    *,
    user_id: str,
    start_utc: datetime,
    end_utc: datetime,
) -> WF6BiometricSummary | None:
    """汇总统计周期内的硬件探脉、微环境与同频呼吸记录供 WF6 双风格报告直接消费。"""
    await _ensure_telemetry_table(db)
    rows = (
        await db.execute(
            select(DeviceTelemetry).where(
                DeviceTelemetry.user_id == user_id,
                DeviceTelemetry.deleted_at.is_(None),
                DeviceTelemetry.recorded_at >= start_utc,
                DeviceTelemetry.recorded_at <= end_utc,
            )
        )
    ).scalars().all()
    if not rows:
        return None

    hrs = [int(r.heart_rate_bpm) for r in rows if r.heart_rate_bpm is not None]
    spo2s = [float(r.spo2_pct) for r in rows if r.spo2_pct is not None]
    temps = [float(r.temperature_c) for r in rows if r.temperature_c is not None]
    hums = [float(r.humidity_pct) for r in rows if r.humidity_pct is not None]
    breath_rows = [
        r
        for r in rows
        if r.record_type == "breathing"
        or r.breath_before_bpm is not None
        or r.breath_after_bpm is not None
    ]
    hr_drops = [
        float(r.breath_before_bpm - r.breath_after_bpm)
        for r in breath_rows
        if r.breath_before_bpm is not None and r.breath_after_bpm is not None
    ]

    if not any((hrs, spo2s, temps, hums, breath_rows)):
        return None

    return WF6BiometricSummary(
        resting_hr_min_bpm=min(hrs) if hrs else None,
        resting_hr_max_bpm=max(hrs) if hrs else None,
        avg_spo2_pct=round(sum(spo2s) / len(spo2s), 1) if spo2s else None,
        breathing_sessions_count=len(breath_rows),
        avg_hr_drop_after_breathing_bpm=round(sum(hr_drops) / len(hr_drops), 1) if hr_drops else None,
        avg_temperature_c=round(sum(temps) / len(temps), 1) if temps else None,
        avg_humidity_pct=round(sum(hums) / len(hums), 1) if hums else None,
    )


async def build_wf3_rhythm_stats(
    db: AsyncSession,
    *,
    user_id: str,
    override_stats: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """汇总近 7 天深夜会话、实测静息脉率、正念呼吸降心率均值与微环境异常供【识人卷】WF3 画像消费。"""
    await _ensure_telemetry_table(db)
    now_utc = (
        now.astimezone(timezone.utc)
        if (now is not None and now.tzinfo is not None)
        else (now.replace(tzinfo=timezone.utc) if now is not None else datetime.now(timezone.utc))
    )
    since_utc = now_utc - timedelta(days=7)
    cn_tz = timezone(timedelta(hours=8))

    rows = (
        await db.execute(
            select(DeviceTelemetry).where(
                DeviceTelemetry.user_id == user_id,
                DeviceTelemetry.deleted_at.is_(None),
                DeviceTelemetry.recorded_at >= since_utc,
            )
        )
    ).scalars().all()

    if not rows and override_stats is None:
        return None

    session_times = (
        await db.execute(
            select(ConversationSession.created_at).where(
                ConversationSession.user_id == user_id,
                ConversationSession.deleted_at.is_(None),
                ConversationSession.created_at >= since_utc,
            )
        )
    ).scalars().all()
    late_nights = 0
    for dt in session_times:
        aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        h = aware.astimezone(cn_tz).hour
        if h >= 23 or h < 6:
            late_nights += 1

    hrs = [int(r.heart_rate_bpm) for r in rows if r.heart_rate_bpm is not None]
    breath_rows = [
        r
        for r in rows
        if r.record_type == "breathing"
        or r.breath_before_bpm is not None
        or r.breath_after_bpm is not None
    ]
    drops = [
        float(r.breath_before_bpm - r.breath_after_bpm)
        for r in breath_rows
        if r.breath_before_bpm is not None and r.breath_after_bpm is not None
    ]
    temps = [float(r.temperature_c) for r in rows if r.temperature_c is not None]
    hums = [float(r.humidity_pct) for r in rows if r.humidity_pct is not None]

    env_notes: list[str] = []
    if temps:
        avg_t = sum(temps) / len(temps)
        if avg_t < 18.0:
            env_notes.append(f"近一周桌面室温偏凉（均温 {avg_t:.1f}℃）")
        elif avg_t > 28.5:
            env_notes.append(f"近一周桌面室温偏热（均温 {avg_t:.1f}℃）")
    if hums:
        avg_h = sum(hums) / len(hums)
        if avg_h < 38.0:
            env_notes.append(f"近一周室内湿度偏燥（均湿 {avg_h:.0f}%）")
        elif avg_h > 72.0:
            env_notes.append(f"近一周室内湿度偏潮（均湿 {avg_h:.0f}%）")

    merged: dict[str, Any] = {
        "late_night_sessions_7d": late_nights,
        "breathing_sessions_7d": len(breath_rows),
        "avg_heart_rate_bpm": round(sum(hrs) / len(hrs), 1) if hrs else None,
        "avg_hr_drop_after_breathing": round(sum(drops) / len(drops), 1) if drops else None,
        "env_abnormal_notes": env_notes,
    }
    if isinstance(override_stats, dict):
        for k, v in override_stats.items():
            if v is None:
                continue
            if k == "env_abnormal_notes" and isinstance(v, list) and not v and env_notes:
                continue
            merged[k] = v
    return merged


class GatewayReminderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    device_id: str | None = None
    user_id: str | None = None
    type: Literal["strong", "surprise"] = "strong"
    trigger_time: datetime
    text: str = Field(min_length=1, max_length=256)
    related_session_id: str | None = None


@router.post("/reminders", response_model=ApiResponse[ReminderOut])
async def gateway_create_reminder(
    payload: GatewayReminderCreateRequest,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[ReminderOut]:
    """供 L2 口头定时提醒确定性兜底与实板提醒验收使用的免 JWT 创建提醒路由。"""
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=payload.device_id,
        x_device_key=x_device_key,
    )
    target_uid = (payload.user_id or "").strip() or (device.default_user_id or "").strip()
    if not target_uid:
        target_uid = (
            await db.scalar(
                select(UserDevice.user_id)
                .where(UserDevice.device_id == device.id)
                .order_by(UserDevice.bound_at.asc())
                .limit(1)
            )
            or ""
        ).strip()
    if not target_uid:
        raise HTTPException(status_code=400, detail="设备尚未绑定用户")

    owner = await db.get(User, target_uid)
    if owner is None or owner.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target_uid != device.default_user_id:
        bound = await db.scalar(
            select(UserDevice.id).where(
                UserDevice.user_id == target_uid,
                UserDevice.device_id == device.id,
            )
        )
        if bound is None:
            raise HTTPException(status_code=403, detail="目标用户未绑定该设备")

    trig_utc = (
        payload.trigger_time.astimezone(timezone.utc)
        if payload.trigger_time.tzinfo
        else payload.trigger_time.replace(tzinfo=timezone.utc)
    )
    clean_text = payload.text.strip()

    # 防重复落库：若同一用户 60s 时间窗内已有相同文案 pending 提醒则幂等返回
    dup = await db.scalar(
        select(Reminder).where(
            Reminder.user_id == owner.id,
            Reminder.type == payload.type,
            Reminder.status == "pending",
            Reminder.text == clean_text,
            Reminder.deleted_at.is_(None),
            Reminder.trigger_time >= trig_utc - timedelta(seconds=60),
            Reminder.trigger_time <= trig_utc + timedelta(seconds=60),
        )
    )
    if dup is not None:
        return ApiResponse(
            data=ReminderOut(
                id=dup.id,
                user_id=dup.user_id,
                device_id=device.device_id,
                type=dup.type,
                trigger_time=dup.trigger_time,
                text=dup.text,
                status=dup.status,
                related_session_id=dup.related_session_id,
                created_at=dup.created_at,
            )
        )

    reminder = Reminder(
        user_id=owner.id,
        device_id=device.id,
        type=payload.type,
        trigger_time=trig_utc,
        text=clean_text,
        status="pending",
        related_session_id=payload.related_session_id,
    )
    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)
    out_dto = ReminderOut(
        id=reminder.id,
        user_id=reminder.user_id,
        device_id=device.device_id,
        type=reminder.type,
        trigger_time=reminder.trigger_time,
        text=reminder.text,
        status=reminder.status,
        related_session_id=reminder.related_session_id,
        created_at=reminder.created_at,
    )
    try:
        await app_gateway.send_to_user(
            owner.id,
            "reminder.updated",
            {"reminder_id": reminder.id, "status": reminder.status, "action": "created"},
        )
    except Exception:
        pass
    return ApiResponse(data=out_dto)


@router.get("/stars", response_model=ApiResponse[dict])
async def gateway_list_device_owner_stars(
    user_id: str | None = None,
    limit: int = 40,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[dict]:
    """供 L2 “腕上星晷”手表重力星盘 ``baize.stars_sync`` 使用的免 JWT 主人真实星宿列表（纯只读、零破坏 App 接口）。

    - 鉴权：``X-Device-Id + X-Device-Key``（开发期回退 ``DEVICE_SERVICE_KEY``）；
    - 目标用户：``user_id``（须已绑定该设备）缺省回退 ``device.default_user_id``；访客系统账号直接返回空列表；
    - 仅返回未删除星辰的轻量字段（不含 summary / original_locked 等隐私长文本），按 ``star_time`` 升序。
    """
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=None,
        x_device_key=x_device_key,
    )
    target_uid = (user_id or "").strip() or (device.default_user_id or "").strip()
    if not target_uid or _is_guest_user_id(target_uid):
        return ApiResponse(data={"user_id": target_uid or None, "items": [], "total": 0})
    if target_uid != device.default_user_id:
        bound = await db.scalar(
            select(UserDevice.id).where(
                UserDevice.user_id == target_uid,
                UserDevice.device_id == device.id,
            )
        )
        if bound is None:
            raise HTTPException(status_code=403, detail="目标用户未绑定该设备")

    lim = max(1, min(int(limit or 40), 100))
    rows = (
        await db.scalars(
            select(Star)
            .where(Star.user_id == target_uid, Star.deleted_at.is_(None))
            .order_by(Star.star_time.desc().nullslast(), Star.created_at.desc())
            .limit(lim)
        )
    ).all()
    items = [
        {
            "id": s.id,
            "title": s.title,
            "four_symbol": s.four_symbol,
            "star_host": s.star_host,
            "color": s.color,
            "emotion_type": s.emotion_type,
            "is_favorite": bool(s.is_favorite),
            "star_time": (s.star_time or s.created_at).isoformat() if (s.star_time or s.created_at) else None,
        }
        for s in reversed(rows)
    ]
    return ApiResponse(data={"user_id": target_uid, "items": items, "total": len(items)})


class GatewayUserConfigSyncRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    device_id: str | None = None
    user_id: str | None = None
    is_guest: bool = False
    voice_id: str | None = None
    wake_word: str | None = None
    vision_privacy: bool | None = None
    skin_id: str | None = None


@router.put("/user-config", response_model=ApiResponse[dict])
async def gateway_sync_user_config(
    payload: GatewayUserConfigSyncRequest,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[dict]:
    """供 L2 网关在识别到主人确定性口头换音色/改配置时免 JWT 持久化 UserConfig 并同步通知手机 App。"""
    device = await _authenticate_gateway_device(
        db,
        header_device_id=x_device_id,
        body_device_id=payload.device_id,
        x_device_key=x_device_key,
    )
    if payload.is_guest:
        return ApiResponse(data={"updated": False, "reason": "guest_isolated"})

    target_uid = (payload.user_id or "").strip() or (device.default_user_id or "").strip()
    if not target_uid or _is_guest_user_id(target_uid):
        return ApiResponse(data={"updated": False, "reason": "no_bound_owner"})

    owner = await db.get(User, target_uid)
    if owner is None or owner.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target_uid != device.default_user_id:
        bound = await db.scalar(
            select(UserDevice.id).where(
                UserDevice.user_id == target_uid,
                UserDevice.device_id == device.id,
            )
        )
        if bound is None:
            raise HTTPException(status_code=403, detail="目标用户未绑定该设备")

    config = await _get_or_create_config(db, target_uid)
    changed_fields: list[str] = []
    if isinstance(payload.voice_id, str) and payload.voice_id.strip():
        vid = payload.voice_id.strip()
        if config.voice_id != vid:
            config.voice_id = vid
            changed_fields.append("voice_id")
    if isinstance(payload.wake_word, str) and payload.wake_word.strip():
        ww = payload.wake_word.strip()
        if config.wake_word != ww:
            config.wake_word = ww
            changed_fields.append("wake_word")
    if isinstance(payload.vision_privacy, bool) and config.vision_privacy != payload.vision_privacy:
        config.vision_privacy = payload.vision_privacy
        changed_fields.append("vision_privacy")
    if isinstance(payload.skin_id, str) and payload.skin_id.strip():
        sk = payload.skin_id.strip()
        if config.skin_id != sk:
            config.skin_id = sk
            changed_fields.append("skin_id")

    await db.commit()
    await db.refresh(config)
    if changed_fields:
        await _push_config_sync_for_user(
            db,
            target_uid,
            changed_fields,
            suppress_device_hw_id=device.device_id,
        )
    return ApiResponse(
        data={
            "updated": bool(changed_fields),
            "user_id": target_uid,
            "changed_fields": changed_fields,
            "voice_id": config.voice_id,
            "wake_word": config.wake_word,
            "vision_privacy": config.vision_privacy,
            "skin_id": config.skin_id,
        }
    )
