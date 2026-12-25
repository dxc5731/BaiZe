import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import (
    ActionCard,
    ConversationSession,
    Device,
    Memory,
    MemoryEdge,
    Message,
    Reminder,
    Star,
    User,
    UserConfig,
    UserProfile,
)
from app.schemas.common import ApiResponse
from app.schemas.message import MessageOut, SendMessageRequest
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.services.health.context import HealthContextAssembler, prepare_images
from app.services.health.store import demo_mode
from app.services.memory_service import persist_memory_updates
from app.services.memory_timeline_service import (
    edge_row_to_dict,
    load_user_memory_graph,
    memory_row_to_dict,
    run_async_memory_graph_update,
)
from app.workflows.safety import assess_safety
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
    return [memory_row_to_dict(memory) for memory in memories]


def _edge_snapshots(edges: list[MemoryEdge]) -> list[dict[str, Any]]:
    return [edge_row_to_dict(edge) for edge in edges]


def _star_snapshot(star: Star | None) -> dict[str, Any] | None:
    if star is None:
        return None
    return {
        "star_id": star.id,
        "title": star.title,
        "summary": star.summary,
        "four_symbol": star.four_symbol,
        "star_host": star.star_host,
        "color": star.color,
        "emotion_type": star.emotion_type,
        "star_time": star.star_time,
        "original_excerpt": getattr(star, "original_excerpt", None) or (star.original_locked[:200] if star.original_locked else None),
    }


def _portrait_summary_snapshot(profile: UserProfile | None) -> dict[str, Any] | None:
    if profile is None or not isinstance(profile.portrait, dict):
        return None
    portrait = profile.portrait
    constitution = portrait.get("constitution") if isinstance(portrait.get("constitution"), dict) else {}
    emotion_weather = portrait.get("emotion_weather") if isinstance(portrait.get("emotion_weather"), dict) else {}
    rhythm = portrait.get("rhythm") if isinstance(portrait.get("rhythm"), dict) else {}
    raw_stressors = portrait.get("stressors") if isinstance(portrait.get("stressors"), list) else []
    stressors: list[str] = []
    for item in raw_stressors[:3]:
        if isinstance(item, dict) and item.get("keyword"):
            stressors.append(str(item["keyword"]).strip())
        elif isinstance(item, str) and item.strip():
            stressors.append(item.strip())
    summary = {
        "primary_tendency": constitution.get("primary_tendency"),
        "mood_summary": emotion_weather.get("summary") or emotion_weather.get("trend_label"),
        "stressors": stressors,
        "rhythm_note": rhythm.get("comment") or rhythm.get("level"),
    }
    if not any([summary["primary_tendency"], summary["mood_summary"], summary["stressors"], summary["rhythm_note"]]):
        return None
    return summary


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


async def _apply_side_effects(
    db: AsyncSession,
    raw_effects: list[Any],
    *,
    user_id: str,
    device_db_id: str | None,
    session_id: str,
    is_guest: bool,
) -> dict[str, Any] | None:
    """契约校验通过的 side_effects 落库；播放/高清拍照类仅透传客户端，不写库。

    - 访客态一律不写库（避免访客篡改主人配置 / 创建提醒）；
    - 当 wake_word 或 vision_privacy 变更时，返回最新配置快照，供调用方广播设备与 App 同步。
    """
    if is_guest:
        return None

    config_touched = False
    for raw in raw_effects or []:
        try:
            effect = _SIDE_EFFECT_ADAPTER.validate_python(raw)
        except ValidationError:
            logger.warning("跳过未通过契约校验的 side_effect：%s", raw)
            continue

        if effect.type == "rename_wake_word":
            config = await _get_or_create_config(db, user_id)
            config.wake_word = effect.wake_word
            config_touched = True
        elif effect.type == "set_vision_privacy":
            config = await _get_or_create_config(db, user_id)
            # True=开启灵眸可见，False=闭眼隐私态；仅 action=="open" 才应为 True
            config.vision_privacy = effect.action == "open"
            config_touched = True
        elif effect.type == "create_reminder":
            db.add(
                Reminder(
                    user_id=user_id,
                    device_id=device_db_id,
                    type=effect.reminder_type,
                    trigger_time=effect.trigger_time,
                    text=effect.text,
                    status="pending",
                    related_session_id=session_id,
                )
            )
        else:
            logger.debug("side_effect 仅透传客户端，无需落库：type=%s", effect.type)

    if not config_touched:
        return None
    config = await _get_or_create_config(db, user_id)
    return _config_snapshot(config)


@router.post("/{session_id}/messages")
async def send_message(
    session_id: str,
    payload: SendMessageRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    if session.status != "active_draft":
        raise HTTPException(status_code=400, detail="会话已结束，请新建会话")

    # 说话人声纹身份判定与三道防串人隔离锁：
    # - role == "guest" 或 payload.is_guest -> 陌生访客硬隔离；
    # - role == "uncertain" -> 灰区待确认，同样执行隐私读写隔离（不传主人记忆、不污染主人会话与长期记忆）。
    speaker_ctx = dict(payload.speaker_context) if isinstance(payload.speaker_context, dict) else None
    speaker_role = str((speaker_ctx or {}).get("role") or "unknown").strip().lower()
    if speaker_role not in {"owner", "uncertain", "guest", "unknown"}:
        speaker_role = "unknown"
    if speaker_ctx is not None:
        speaker_ctx["role"] = speaker_role
        if not speaker_ctx.get("display_name") and speaker_role == "owner":
            speaker_ctx["display_name"] = current_user.nickname or "主人"

    effective_is_guest = bool(payload.is_guest or session.source == "guest" or speaker_role == "guest")
    is_unverified_speaker = bool(effective_is_guest or speaker_role == "uncertain")

    demo = False if is_unverified_speaker else await demo_mode(db, current_user.id, payload.is_demo)

    # 第一道锁（读隔离）：陌生访客或声纹待确认时，物理上不查询、不传入主人历史消息/记忆图/星辰与私人配置
    if is_unverified_speaker:
        history: list[dict[str, Any]] = []
        config_row = None
        profile_row = None
        memory_rows: list[Memory] = []
        edge_rows: list[MemoryEdge] = []
        star_row = None
    else:
        history_rows = await db.execute(
            select(Message)
            .where(Message.session_id == session_id, Message.is_demo == demo, Message.deleted_at.is_(None))
            .order_by(Message.created_at.desc())
            .limit(20)
        )
        history = [
            {
                "role": message.role,
                "content": message.content,
                "emotion_tag": message.emotion_tag,
                "created_at": message.created_at.isoformat() if message.created_at else None,
                "memory_excluded": message.memory_excluded,
            }
            for message in reversed(history_rows.scalars().all())
        ]
        config_row = await db.get(UserConfig, current_user.id)
        profile_row = await db.get(UserProfile, current_user.id)
        memory_rows, edge_rows = await load_user_memory_graph(db, current_user.id, is_demo=demo)
        star_row = (
            await db.get(Star, session.source_star_id) if session.source_star_id else None
        )

    if star_row and (star_row.is_demo != demo or star_row.user_id != current_user.id or star_row.deleted_at):
        star_row = None

    device_hw_id, device_context = await _resolve_device_context(
        db, session, payload.device_context
    )
    scene, context, feedback = None, {}, []
    client_time = payload.client_time
    multimodal = None
    if is_unverified_speaker:
        device_context = None
    else:
        multimodal, hints, sample = await prepare_images(
            db, current_user.id, payload.attachments, payload.multimodal
        )
        if payload.trigger_source in (None, "chat", "voice_companion", "home_voice") and not assess_safety(payload.content).intercepted:
            scene = await orchestrator.classify_scene(payload.content, multimodal["image_urls"], hints, sample)
            assembler = HealthContextAssembler(db, current_user.id, demo)
            if payload.device_context:
                device_context = {"device_id": "watch", **(device_context or {}), **payload.device_context}
            scene, context, device_context, client_time = await assembler.assemble(
                scene, client_time, device_context, question=payload.content
            )
            feedback = await assembler.feedback()
    channel = payload.channel
    if channel is None:
        if device_context and device_context.get("online"):
            channel = "device"
        else:
            channel = session.source if session.source in {"app", "device"} else "app"

    # 第三道锁（写隔离）：访客/待确认说话人消息不写入主人会话历史，避免污染主人星野与凝星
    if not is_unverified_speaker:
        user_message = Message(
            is_demo=demo,
            session_id=session_id,
            user_id=current_user.id,
            role="user",
            content=payload.content,
            memory_excluded=assess_safety(payload.content).intercepted,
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
            is_guest=effective_is_guest,
            trigger_source=payload.trigger_source,
            memories=_memory_snapshots(list(memory_rows)),
            memory_edges=_edge_snapshots(list(edge_rows)),
            config=_config_snapshot(config_row),
            device_context=device_context,
            star_context=_star_snapshot(star_row),
            portrait_summary=_portrait_summary_snapshot(profile_row),
            speaker_context=speaker_ctx,
            multimodal=multimodal,
            attachments=None if is_unverified_speaker else payload.attachments,
            client_time=client_time,
            event_scene=scene,
            health_context=context,
            feedback_history=feedback,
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
        if scene and (scene.scene != "general_chat" or context.get("overview") or payload.trigger_source == "home_voice"):
            response_meta["event_scene"] = scene.model_dump()
            response_meta["health_basis"] = {
                "is_demo": demo,
                "breathing": context.get("breathing"),
                "efforts": context.get("efforts", []),
                "current": context.get("live"),
                "sleep": context.get("sleep"),
                "body_trend": context.get("body_trend"),
                "facts": context["facts"],
                "observed_facts":context.get("observed_facts",[]),
                "memory_ids": context["memory_ids"],
                "segment_id": context.get("segment_id"),
                "baseline_id": context.get("baseline_id"),
                "evidence_ids": [
                    ev["evidence_id"] for ev in context["evidences"] + context.get("weekly", [])
                ],
            }

        # 全部内容推送完毕后再落库；访客/声纹待确认对话绝不污染主人历史、长期记忆或私人配置
        if not had_error:
            action_code = response_meta.get("action_card_code")
            if action_code and not response_meta.get("action_card_id"):
                async with AsyncSessionLocal() as card_db:
                    card_id = await card_db.scalar(
                        select(ActionCard.id).where(
                            ActionCard.code == str(action_code),
                            ActionCard.deleted_at.is_(None),
                        )
                    )
                    if card_id is not None:
                        response_meta["action_card_id"] = card_id
            changed_config: dict[str, Any] | None = None
            if not is_unverified_speaker:
                async with AsyncSessionLocal() as session_db:
                    assistant_message = Message(
                        is_demo=demo,
                        id=assistant_id,
                        session_id=session_id,
                        user_id=current_user.id,
                        role="assistant",
                        content=final_text,
                        emotion_tag=response_meta.get("emotion_tag"),
                        memory_excluded=bool(response_meta.get("safety_intercepted")),
                    )
                    if assistant_message.memory_excluded:
                        recorded = await session_db.get(Message, user_message.id)
                        if recorded is not None:
                            recorded.memory_excluded = True
                    session_db.add(assistant_message)
                    await persist_memory_updates(
                        session_db,
                        current_user.id,
                        response_meta.get("memory_updates") or [],
                        is_guest=demo or bool(response_meta.get("safety_intercepted")),
                    )
                    changed_config = await _apply_side_effects(
                        session_db,
                        [] if demo else response_meta.get("side_effects") or [],
                        user_id=current_user.id,
                        device_db_id=session.device_id,
                        session_id=session_id,
                        is_guest=demo or is_unverified_speaker,
                    )
                    target_session = await session_db.get(ConversationSession, session_id)
                    if target_session is not None:
                        target_session.updated_at = datetime.now(timezone.utc)
                    await session_db.commit()
                    await session_db.refresh(assistant_message)

                # THEANINE Phase I 异步后台触发（每满 5 轮，0 阻塞主链路；危机拦截态严禁入记忆）
                if not demo and not response_meta.get("safety_intercepted") and final_text.strip():
                    completed_window = [
                        *history,
                        {"role": "user", "content": payload.content},
                        {"role": "assistant", "content": final_text},
                    ]
                    async with AsyncSessionLocal() as graph_db:
                        turn_count = await graph_db.scalar(select(func.count(Message.id)).where(
                            Message.session_id == session_id, Message.role == "assistant",
                            Message.is_demo.is_(False), Message.deleted_at.is_(None),
                            Message.memory_excluded.is_(False), Message.content != "",
                        ))
                    if turn_count and turn_count % 5 == 0:
                        window = completed_window[-10:]
                        if not any(m.get("memory_excluded") for m in window):
                            background_tasks.add_task(
                                run_async_memory_graph_update, current_user.id, session_id, window,
                                trigger_source="fixed5_async",
                            )

            # 配置变更落库后，广播设备与 App 同步（尽力而为，异常不影响 SSE 收尾）
            if changed_config is not None:
                try:
                    await app_gateway.send_to_user(
                        current_user.id, "config.updated", changed_config
                    )
                    if device_hw_id:
                        await device_gateway.dispatch_control_cmd(
                            device_hw_id, "command.config_sync", changed_config, 30, "normal"
                        )
                except Exception:
                    logger.exception("配置变更广播失败：user_id=%s", current_user.id)

            yield sse_event("response_meta", response_meta)

        yield sse_event("message_end", {"assistant_message_id": assistant_id})

    return StreamingResponse(event_stream(), media_type="text/event-stream", background=background_tasks)


@router.get("/{session_id}/messages", response_model=ApiResponse[list[MessageOut]])
async def get_messages(
    session_id: str,
    is_demo: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    result = await db.execute(
        select(Message)
        .where(
            Message.session_id == session_id,
            Message.is_demo.is_(bool(is_demo)),
            Message.deleted_at.is_(None),
        )
        .order_by(Message.created_at.asc())
    )
    messages = result.scalars().all()
    return ApiResponse(data=[MessageOut.model_validate(m) for m in messages])
