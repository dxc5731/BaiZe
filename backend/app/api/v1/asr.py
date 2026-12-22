"""中文语音转文字接口（POST /api/v1/asr/transcribe）。

配合 Android 原生 AudioRecord + 能量 VAD 自动切句上传 16kHz WAV，
彻底摆脱国行手机缺少系统 SpeechRecognizer 的限制。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from app.schemas.common import ApiResponse
from app.services.asr_service import asr_service

router = APIRouter()

MAX_AUDIO_BYTES = 8 * 1024 * 1024  # 8 MB (~4 分钟 16kHz 16bit 单声道)


class AsrTranscribeOut(BaseModel):
    text: str
    emotion: str | None = None
    duration_ms: int = 0
    engine: str = "sherpa-sense-voice"


@router.get("/health", response_model=ApiResponse[dict])
async def asr_health():
    return ApiResponse(data=asr_service.status)


@router.post("/transcribe", response_model=ApiResponse[AsrTranscribeOut])
async def transcribe_audio(
    file: UploadFile = File(...),
    language: str = Form("zh"),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传音频为空")
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="音频文件超过 8MB 上限")

    try:
        result = await asyncio.to_thread(asr_service.transcribe_wav_bytes, raw, language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return ApiResponse(
        data=AsrTranscribeOut(
            text=result.text,
            emotion=result.emotion,
            duration_ms=result.duration_ms,
            engine=result.engine,
        )
    )
