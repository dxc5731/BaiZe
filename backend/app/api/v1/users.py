"""用户相关接口（认主样本 / 画像）。"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.api.v1.gateway import build_wf3_rhythm_stats
from app.models.base import Memory, Star, User, UserConfig, UserProfile
from app.schemas.common import ApiResponse
from app.schemas.profile import (
    ProfileOut,
    ProfileTriggerRequest,
    ProfileTriggerResponse,
)
from app.schemas.user import SampleOut, SampleUpdateRequest
from app.workflows import MemoryItem, WF3Input, WF3Portrait, profile_workflow

logger = logging.getLogger(__name__)

router = APIRouter()

_MEMORY_ADAPTER = TypeAdapter(MemoryItem)
_PORTRAIT_ADAPTER = TypeAdapter(WF3Portrait)
_MAX_RECENT_STARS = 5
_MAX_MEMORIES = 20


def _safe_portrait(raw: Any) -> dict[str, Any] | None:
    """旧画像结构不兼容时丢弃，避免阻断本轮迭代（失败时保留旧库记录）。"""
    if not isinstance(raw, dict):
        return None
    try:
        return _PORTRAIT_ADAPTER.validate_python(raw).model_dump(mode="json")
    except ValidationError:
        logger.warning("已有画像无法通过 WF3 契约校验，本轮忽略")
        return None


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


def _memory_items(memories: list[Memory]) -> list[MemoryItem]:
    items: list[MemoryItem] = []
    for memory in memories:
        try:
            items.append(
                _MEMORY_ADAPTER.validate_python(
                    {
                        "type": memory.type,
                        "content": memory.content,
                        "importance": memory.importance,
                        "status": memory.status,
                        "evidence": memory.evidence,
                    }
                )
            )
        except ValidationError:
            logger.warning("跳过无法通过契约校验的长期记忆：id=%s", memory.id)
    return items


def _recent_star_dicts(stars: list[Star]) -> list[dict[str, Any]]:
    return [
        {
            "star_id": star.id,
            "title": star.title,
            "four_symbol": star.four_symbol,
            "star_host": star.star_host,
            "color": star.color,
            "emotion_type": star.emotion_type,
            "star_time": star.star_time or star.created_at,
        }
        for star in stars
    ]


def _star_payload(star: Star | None) -> dict[str, Any] | None:
    """把 A 侧星记录还原为 WF2StarPayload 入参；分类缺失时不强行编造。"""
    if star is None:
        return None
    if not (star.four_symbol and star.star_host and star.color and star.emotion_type):
        return None
    return {
        "title": star.title,
        "summary": star.summary,
        "four_symbol": star.four_symbol,
        "star_host": star.star_host,
        "color": star.color,
        "emotion_type": star.emotion_type,
        "scene_tag": star.scene_tag,
        "tags": list(star.tags or []),
        "source": star.source if star.source in {"app", "device", "workflow"} else "app",
        "star_time": star.star_time or star.created_at,
        "classic_note": star.classic_note,
        "care_note": star.care_note,
    }


def _failed_response(
    error_code: str | None,
    *,
    portrait: Any,
    config_suggestions: list[Any],
    evidence: list[Any],
    updated_at: datetime | None,
) -> ProfileTriggerResponse:
    return ProfileTriggerResponse(
        status="failed",
        error_code=error_code or "invalid_output",
        portrait=portrait if isinstance(portrait, dict) else None,
        config_suggestions=config_suggestions,
        evidence=evidence,
        updated_at=updated_at,
        preserved_previous=True,
    )


async def _persist_memories(
    db: AsyncSession,
    user_id: str,
    memories: list[MemoryItem],
    existing_contents: set[str],
) -> None:
    for memory in memories:
        if not memory.content or memory.content in existing_contents:
            continue
        db.add(
            Memory(
                user_id=user_id,
                type=memory.type,
                content=memory.content,
                importance=memory.importance,
                evidence=memory.evidence,
                status=memory.status,
            )
        )
        existing_contents.add(memory.content)


@router.put("/me/samples", response_model=ApiResponse[SampleOut])
async def update_samples(
    payload: SampleUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新当前用户认主样本；字段显式传 null 表示清空，未传保持不变。"""
    provided = payload.model_dump(exclude_unset=True)
    if "face_image_url" in provided:
        user.face_image_url = provided["face_image_url"]
    if "voiceprint_url" in provided:
        user.voiceprint_url = provided["voiceprint_url"]
    await db.commit()
    await db.refresh(user)
    try:
        from app.models.base import Device, UserDevice
        from app.services.device_gateway import device_gateway

        dev_hw_ids = (
            await db.execute(
                select(Device.device_id)
                .join(UserDevice, UserDevice.device_id == Device.id)
                .where(UserDevice.user_id == user.id, Device.deleted_at.is_(None))
            )
        ).scalars().all()
        for hw_id in dict.fromkeys(dev_hw_ids):
            if hw_id and device_gateway.is_online(hw_id):
                await device_gateway.send_command(
                    hw_id,
                    "command.config_sync",
                    {"fields": ["biometric_samples"], "biometric_updated": True},
                )
    except Exception:
        pass
    return ApiResponse(
        data=SampleOut(face_image_url=user.face_image_url, voiceprint_url=user.voiceprint_url)
    )


@router.get("/me/samples", response_model=ApiResponse[SampleOut])
async def get_samples(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return ApiResponse(
        data=SampleOut(face_image_url=user.face_image_url, voiceprint_url=user.voiceprint_url)
    )


@router.get("/me/profile", response_model=ApiResponse[ProfileOut])
async def get_profile(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回当前用户画像；无记录时返回空结构，不落库、不触发 WF3。"""
    profile = await db.get(UserProfile, user.id)
    if profile is None:
        return ApiResponse(data=ProfileOut())
    return ApiResponse(
        data=ProfileOut(
            portrait=profile.portrait,
            config_suggestions=profile.config_suggestions or [],
            evidence=profile.evidence or [],
            updated_at=profile.updated_at,
        )
    )


@router.post("/me/profile", response_model=ApiResponse[ProfileTriggerResponse])
async def trigger_profile(
    payload: ProfileTriggerRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按触发源调用 WF3 迭代画像；失败时保留旧画像并返回 status="failed"。"""
    existing = await db.get(UserProfile, user.id)
    old_portrait = existing.portrait if existing is not None else None
    old_suggestions = list(existing.config_suggestions or []) if existing is not None else []
    old_evidence = list(existing.evidence or []) if existing is not None else []
    old_updated_at = existing.updated_at if existing is not None else None

    config_row = await db.get(UserConfig, user.id)
    memory_rows = (
        await db.execute(
            select(Memory)
            .where(Memory.user_id == user.id, Memory.status == "active")
            .order_by(Memory.importance.desc())
            .limit(_MAX_MEMORIES)
        )
    ).scalars().all()
    star_rows = (
        await db.execute(
            select(Star)
            .where(Star.user_id == user.id, Star.deleted_at.is_(None))
            .order_by(Star.created_at.desc())
            .limit(_MAX_RECENT_STARS)
        )
    ).scalars().all()

    new_star: dict[str, Any] | None = None
    if payload.star_id:
        star = await db.get(Star, payload.star_id)
        if star is None or star.user_id != user.id or star.deleted_at is not None:
            raise HTTPException(status_code=404, detail="星不存在")
        new_star = _star_payload(star)
    elif payload.trigger == "star_archived" and star_rows:
        new_star = _star_payload(star_rows[0])

    rhythm_stats_payload = await build_wf3_rhythm_stats(
        db,
        user_id=user.id,
        override_stats=payload.rhythm_stats,
    )

    try:
        result = await profile_workflow.run(
            WF3Input(
                request_id=str(uuid.uuid4()),
                user_id=user.id,
                trigger=payload.trigger,
                quiz=payload.quiz,
                existing_portrait=_safe_portrait(old_portrait),
                recent_stars=_recent_star_dicts(list(star_rows)),
                new_star=new_star,
                new_clues=payload.new_clues,
                existing_memories=_memory_items(list(memory_rows)),
                current_config=_config_snapshot(config_row),
                rhythm_stats=rhythm_stats_payload,
                client_time=datetime.now(timezone.utc),
            )
        )
    except Exception:
        logger.exception("WF3 画像迭代失败：user_id=%s", user.id)
        return ApiResponse(
            data=_failed_response(
                "invalid_output",
                portrait=old_portrait,
                config_suggestions=old_suggestions,
                evidence=old_evidence,
                updated_at=old_updated_at,
            )
        )

    if result.status != "ok" or result.portrait is None:
        return ApiResponse(
            data=_failed_response(
                result.error_code,
                portrait=old_portrait,
                config_suggestions=old_suggestions,
                evidence=old_evidence,
                updated_at=old_updated_at,
            )
        )

    portrait = result.portrait.model_dump(mode="json")
    suggestions = [item.model_dump(mode="json") for item in result.config_suggestions]
    evidence = [item.model_dump(mode="json") for item in result.evidence]
    memories = [item.model_dump(mode="json") for item in result.memories]

    if existing is None:
        existing = UserProfile(user_id=user.id)
        db.add(existing)
    existing.portrait = portrait
    existing.config_suggestions = suggestions
    existing.evidence = evidence
    existing.updated_at = result.updated_at

    await _persist_memories(
        db,
        user.id,
        result.memories,
        {memory.content for memory in memory_rows},
    )
    await db.commit()
    await db.refresh(existing)

    return ApiResponse(
        data=ProfileTriggerResponse(
            status="ok",
            error_code=None,
            portrait=portrait,
            config_suggestions=suggestions,
            memories=memories,
            evidence=evidence,
            updated_at=existing.updated_at,
            preserved_previous=False,
        )
    )
