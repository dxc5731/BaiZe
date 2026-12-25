"""主人声纹认主与访客隔离管理接口（/api/v1/voiceprint）。

支持：
- GET    /api/v1/voiceprint/status    查询主人声纹状态、已录入句数与灵敏度配置
- POST   /api/v1/voiceprint/enroll    录入/追加一句 16kHz WAV 声纹样本（建议 3 句）
- POST   /api/v1/voiceprint/verify    实时试测当前声音是否识别为主人或陌生访客
- PATCH  /api/v1/voiceprint/settings  开关访客保护、修改主人称呼或灵敏度档位
- DELETE /api/v1/voiceprint           一键删除全部声纹向量（隐私可控可删）
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import User, UserVoiceprint
from app.schemas.common import ApiResponse
from app.services.voiceprint_service import (
    DEFAULT_GUEST_THRESHOLD,
    DEFAULT_OWNER_THRESHOLD,
    MAX_STORED_TEMPLATES,
    voiceprint_service,
)

router = APIRouter()

MAX_VOICEPRINT_BYTES = 8 * 1024 * 1024
RECOMMENDED_SAMPLES = 3
_LEGACY_PSEUDO_VOICEPRINT_URL = "/static/voiceprint/enrolled-vector"

# 三档预设灵敏度（方便用户在手机端一键调节）
SENSITIVITY_PRESETS: dict[str, tuple[float, float]] = {
    "relaxed": (0.52, 0.36),   # 宽松：减少主人感冒/远场误拒
    "balanced": (0.60, 0.42),  # 标准：默认推荐
    "strict": (0.68, 0.48),    # 严格：更严格拦截陌生人
}


def _resolve_sensitivity(owner_thr: float) -> str:
    if owner_thr <= 0.55:
        return "relaxed"
    if owner_thr >= 0.65:
        return "strict"
    return "balanced"


class VoiceprintStatusOut(BaseModel):
    enrolled: bool
    enabled: bool = True
    sample_count: int = 0
    recommended_samples: int = RECOMMENDED_SAMPLES
    display_name: str | None = None
    sensitivity: str = "balanced"
    owner_threshold: float = DEFAULT_OWNER_THRESHOLD
    guest_threshold: float = DEFAULT_GUEST_THRESHOLD
    engine_ready: bool = False
    model_present: bool = False
    model_name: str = "3dspeaker_campplus_zh_16k"
    updated_at: datetime | None = None


class VoiceprintEnrollOut(BaseModel):
    enrolled: bool = True
    sample_count: int
    recommended_samples: int = RECOMMENDED_SAMPLES
    completed: bool
    voiced_ms: int
    display_name: str | None = None
    message: str


class VoiceprintVerifyOut(BaseModel):
    role: str
    verified_owner: bool
    is_guest: bool
    confidence: float | None = None
    owner_name: str | None = None
    duration_ms: int = 0
    voiced_ms: int = 0
    reason: str = ""


class VoiceprintSettingsUpdate(BaseModel):
    enabled: bool | None = None
    display_name: str | None = Field(default=None, max_length=64)
    sensitivity: Literal["relaxed", "balanced", "strict"] | None = None
    owner_threshold: float | None = Field(default=None, ge=0.35, le=0.90)
    guest_threshold: float | None = Field(default=None, ge=0.20, le=0.80)


def _build_status_out(record: UserVoiceprint | None, user: User) -> VoiceprintStatusOut:
    svc_status = voiceprint_service.status
    if record is None or not record.embedding:
        return VoiceprintStatusOut(
            enrolled=False,
            enabled=True,
            sample_count=0,
            display_name=user.nickname or "主人",
            sensitivity="balanced",
            owner_threshold=DEFAULT_OWNER_THRESHOLD,
            guest_threshold=DEFAULT_GUEST_THRESHOLD,
            engine_ready=bool(svc_status["ready"]),
            model_present=bool(svc_status["model_present"]),
            model_name=str(svc_status["model_name"]),
            updated_at=None,
        )
    return VoiceprintStatusOut(
        enrolled=True,
        enabled=bool(record.enabled),
        sample_count=int(record.sample_count or len(record.sample_embeddings or []) or 1),
        display_name=record.display_name or user.nickname or "主人",
        sensitivity=_resolve_sensitivity(record.owner_threshold),
        owner_threshold=float(record.owner_threshold),
        guest_threshold=float(record.guest_threshold),
        engine_ready=bool(svc_status["ready"]),
        model_present=bool(svc_status["model_present"]),
        model_name=record.model_name,
        updated_at=record.updated_at,
    )


@router.get("/status", response_model=ApiResponse[VoiceprintStatusOut])
async def get_voiceprint_status(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    record = await db.get(UserVoiceprint, current_user.id)
    return ApiResponse(data=_build_status_out(record, current_user))


@router.post("/enroll", response_model=ApiResponse[VoiceprintEnrollOut])
async def enroll_voiceprint(
    file: UploadFile = File(...),
    reset: bool = Form(False),
    display_name: str | None = Form(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传音频为空")
    if len(raw) > MAX_VOICEPRINT_BYTES:
        raise HTTPException(status_code=413, detail="声纹音频不能超过 8MB")

    try:
        extracted = await asyncio.to_thread(voiceprint_service.extract_for_enrollment, raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    record = await db.get(UserVoiceprint, current_user.id)
    clean_name = (display_name or "").strip() or (record.display_name if record else None) or current_user.nickname or "主人"

    existing_templates: list[list[float]] = []
    if record is not None and not reset and isinstance(record.sample_embeddings, list):
        existing_templates = [t for t in record.sample_embeddings if isinstance(t, list) and len(t) == len(extracted.embeddings[0])]

    merged_templates = (existing_templates + extracted.embeddings)[-MAX_STORED_TEMPLATES:]
    centroid = voiceprint_service.compute_centroid(merged_templates)

    if record is None:
        record = UserVoiceprint(
            user_id=current_user.id,
            display_name=clean_name,
            enabled=True,
            embedding=centroid,
            sample_embeddings=merged_templates,
            sample_count=len(merged_templates),
            model_name=extracted.model_name,
            owner_threshold=DEFAULT_OWNER_THRESHOLD,
            guest_threshold=DEFAULT_GUEST_THRESHOLD,
        )
        db.add(record)
    else:
        record.display_name = clean_name
        record.embedding = centroid
        record.sample_embeddings = merged_templates
        record.sample_count = len(merged_templates)
        record.model_name = extracted.model_name
        record.enabled = True

    # 声纹特征以不可逆向量存于 user_voiceprints（通过 /voiceprint/status 查询）；
    # 不向 users.voiceprint_url 写入不存在的伪静态路径，避免设备拉取 recognition-base 时 404 或覆盖真实样本 URL。
    if current_user.voiceprint_url == _LEGACY_PSEUDO_VOICEPRINT_URL:
        current_user.voiceprint_url = None
    await db.commit()
    await db.refresh(record)

    count = record.sample_count
    completed = count >= RECOMMENDED_SAMPLES
    msg = (
        f"主人声纹已录入完成（共 {count} 条样本），白泽现在可以辨认你的声音啦"
        if completed
        else f"已录入第 {count}/{RECOMMENDED_SAMPLES} 句声纹，再录 {RECOMMENDED_SAMPLES - count} 句识别更稳"
    )
    return ApiResponse(
        data=VoiceprintEnrollOut(
            enrolled=True,
            sample_count=count,
            recommended_samples=RECOMMENDED_SAMPLES,
            completed=completed,
            voiced_ms=extracted.voiced_ms,
            display_name=record.display_name,
            message=msg,
        )
    )


@router.post("/verify", response_model=ApiResponse[VoiceprintVerifyOut])
async def verify_voiceprint(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传音频为空")
    if len(raw) > MAX_VOICEPRINT_BYTES:
        raise HTTPException(status_code=413, detail="音频不能超过 8MB")

    record = await db.get(UserVoiceprint, current_user.id)
    try:
        res = await asyncio.to_thread(
            voiceprint_service.verify_against_owner,
            raw,
            owner_embedding=record.embedding if record else None,
            sample_embeddings=record.sample_embeddings if record else None,
            owner_name=(record.display_name if record else None) or current_user.nickname or "主人",
            enabled=record.enabled if record else True,
            owner_threshold=record.owner_threshold if record else DEFAULT_OWNER_THRESHOLD,
            guest_threshold=record.guest_threshold if record else DEFAULT_GUEST_THRESHOLD,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return ApiResponse(
        data=VoiceprintVerifyOut(
            role=res.role,
            verified_owner=res.verified_owner,
            is_guest=res.is_guest,
            confidence=res.confidence,
            owner_name=res.owner_name,
            duration_ms=res.duration_ms,
            voiced_ms=res.voiced_ms,
            reason=res.reason,
        )
    )


@router.patch("/settings", response_model=ApiResponse[VoiceprintStatusOut])
async def update_voiceprint_settings(
    payload: VoiceprintSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    record = await db.get(UserVoiceprint, current_user.id)
    if record is None:
        raise HTTPException(status_code=404, detail="尚未录入主人声纹，请先录入后再调整设置")

    if payload.enabled is not None:
        record.enabled = payload.enabled
    if payload.display_name is not None and payload.display_name.strip():
        record.display_name = payload.display_name.strip()
    if payload.sensitivity is not None:
        o_thr, g_thr = SENSITIVITY_PRESETS[payload.sensitivity]
        record.owner_threshold = o_thr
        record.guest_threshold = g_thr
    if payload.owner_threshold is not None:
        record.owner_threshold = payload.owner_threshold
    if payload.guest_threshold is not None:
        record.guest_threshold = payload.guest_threshold
    if record.guest_threshold >= record.owner_threshold:
        raise HTTPException(status_code=400, detail="访客阈值必须小于主人确认阈值")

    await db.commit()
    await db.refresh(record)
    return ApiResponse(data=_build_status_out(record, current_user))


@router.delete("", response_model=ApiResponse[VoiceprintStatusOut])
async def delete_voiceprint(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    record = await db.get(UserVoiceprint, current_user.id)
    if record is not None:
        await db.delete(record)
    if current_user.voiceprint_url == _LEGACY_PSEUDO_VOICEPRINT_URL:
        current_user.voiceprint_url = None
    await db.commit()
    return ApiResponse(data=_build_status_out(None, current_user))
