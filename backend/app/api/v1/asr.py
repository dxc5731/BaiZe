"""中文语音转文字 + 声纹说话人核验三合一接口（POST /api/v1/asr/transcribe）。

配合 Android 原生 AudioRecord + 能量 VAD 自动切句上传 16kHz WAV：
- 一次上传、一次解码，同时返回：中文转写文本 + SenseVoice 副语言情绪 + 主人/访客声纹核验结果；
- 未携带登录 Token 时自动跳过声纹比对，100% 向后兼容既有调用方。
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_optional_current_user
from app.models.base import User, UserVoiceprint
from app.schemas.common import ApiResponse
from app.services.asr_service import LocalAsrService, asr_service
from app.services.voiceprint_service import (
    DEFAULT_GUEST_THRESHOLD,
    DEFAULT_OWNER_THRESHOLD,
    VoiceprintMatchResult,
    voiceprint_service,
)

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_AUDIO_BYTES = 8 * 1024 * 1024  # 8 MB (~4 分钟 16kHz 16bit 单声道)


class SpeakerMatchOut(BaseModel):
    role: str = "unenrolled"  # owner | uncertain | guest | unenrolled | disabled | too_short | unavailable
    verified_owner: bool = False
    is_guest: bool = False
    confidence: float | None = None
    owner_name: str | None = None
    voiced_ms: int = 0
    reason: str = ""


class AsrTranscribeOut(BaseModel):
    text: str
    emotion: str | None = None
    duration_ms: int = 0
    engine: str = "sherpa-sense-voice"
    speaker: SpeakerMatchOut | None = None


@router.get("/health", response_model=ApiResponse[dict])
async def asr_health():
    return ApiResponse(
        data={
            **asr_service.status,
            "voiceprint": voiceprint_service.status,
        }
    )


def _run_asr_and_voiceprint(
    raw: bytes,
    language: str,
    *,
    has_user: bool,
    owner_embedding: list[float] | None,
    sample_embeddings: list[list[float]] | None,
    owner_name: str | None,
    vp_enabled: bool,
    owner_threshold: float,
    guest_threshold: float,
):
    samples, duration_ms = LocalAsrService._decode_wav_to_16k_float32(raw)
    asr_res = asr_service.transcribe_samples_16k(samples, duration_ms, language=language)

    vp_res: VoiceprintMatchResult | None = None
    if has_user:
        try:
            vp_res = voiceprint_service.verify_against_owner(
                raw,
                owner_embedding=owner_embedding,
                sample_embeddings=sample_embeddings,
                owner_name=owner_name,
                enabled=vp_enabled,
                owner_threshold=owner_threshold,
                guest_threshold=guest_threshold,
                samples_16k=samples,
                duration_ms=duration_ms,
            )
        except Exception as exc:
            logger.warning("声纹识别辅助核验失败（不影响 ASR 主转写）: %s", exc)
            vp_res = VoiceprintMatchResult(
                role="unavailable",
                verified_owner=False,
                is_guest=False,
                confidence=None,
                owner_name=owner_name,
                duration_ms=duration_ms,
                voiced_ms=0,
                reason="声纹识别暂时不可用",
            )
    return asr_res, vp_res


@router.post("/transcribe", response_model=ApiResponse[AsrTranscribeOut])
async def transcribe_audio(
    file: UploadFile = File(...),
    language: str = Form("zh"),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传音频为空")
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="音频文件超过 8MB 上限")

    vp_record: UserVoiceprint | None = None
    if current_user is not None:
        vp_record = await db.get(UserVoiceprint, current_user.id)

    try:
        asr_res, vp_res = await asyncio.to_thread(
            _run_asr_and_voiceprint,
            raw,
            language,
            has_user=current_user is not None,
            owner_embedding=vp_record.embedding if vp_record else None,
            sample_embeddings=vp_record.sample_embeddings if vp_record else None,
            owner_name=(
                (vp_record.display_name if vp_record else None)
                or (current_user.nickname if current_user else None)
                or "主人"
            ),
            vp_enabled=vp_record.enabled if vp_record else True,
            owner_threshold=vp_record.owner_threshold if vp_record else DEFAULT_OWNER_THRESHOLD,
            guest_threshold=vp_record.guest_threshold if vp_record else DEFAULT_GUEST_THRESHOLD,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    speaker_out = (
        SpeakerMatchOut(
            role=vp_res.role,
            verified_owner=vp_res.verified_owner,
            is_guest=vp_res.is_guest,
            confidence=vp_res.confidence,
            owner_name=vp_res.owner_name,
            voiced_ms=vp_res.voiced_ms,
            reason=vp_res.reason,
        )
        if vp_res is not None
        else None
    )

    return ApiResponse(
        data=AsrTranscribeOut(
            text=asr_res.text,
            emotion=asr_res.emotion,
            duration_ms=asr_res.duration_ms,
            engine=asr_res.engine,
            speaker=speaker_out,
        )
    )
