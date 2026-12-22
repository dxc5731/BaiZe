from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import ConversationSession, Message, Star, UploadedFile, User
from app.schemas.common import ApiResponse
from app.schemas.star import StarOut

router = APIRouter()

DIARY_COLORS = {
    "xi": "danzhu",
    "nu": "cangdai",
    "si": "hupo",
    "you": "shuangyue",
    "kong": "xuanming",
    "he": "wenyu",
}


class DiaryArchiveRequest(BaseModel):
    client_diary_id: UUID
    title: str = Field(max_length=64)
    content: str = Field(max_length=30_000)
    mood_color: str
    emotion_type: Literal["xi", "nu", "si", "you", "kong", "he"]
    tags: list[str] = Field(default_factory=list, max_length=32)
    media_urls: list[str] = Field(default_factory=list, max_length=32)
    condense_to_star: Literal[True] = True


def _existing_diary(star: Star, user_id: str) -> ApiResponse[StarOut]:
    if star.user_id != user_id or star.source != "diary" or star.deleted_at is not None:
        raise HTTPException(status_code=409, detail="无法使用该手札归档标识")
    return ApiResponse(data=StarOut.model_validate(star))


@router.post("", response_model=ApiResponse[StarOut])
async def archive_diary(
    payload: DiaryArchiveRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if DIARY_COLORS[payload.emotion_type] != payload.mood_color:
        raise HTTPException(status_code=422, detail="手札心情与星色不匹配")
    title = payload.title.strip()
    text = payload.content.strip()
    if not title and not text:
        raise HTTPException(status_code=422, detail="请填写手札标题或内容")

    star_id = str(payload.client_diary_id)
    existing = await db.get(Star, star_id)
    if existing is not None:
        return _existing_diary(existing, user.id)

    media_paths = {urlsplit(url).path for url in payload.media_urls}
    if media_paths:
        owned_paths = set(await db.scalars(select(UploadedFile.url).where(
            UploadedFile.user_id == user.id, UploadedFile.url.in_(media_paths),
            UploadedFile.kind.in_(("image", "voice")),
        )))
        if owned_paths != media_paths:
            raise HTTPException(status_code=422, detail="手札附件不可用")

    now = datetime.now(timezone.utc)
    session = ConversationSession(user_id=user.id, source="diary", status="closed", closed_at=now)
    db.add(session)
    await db.flush()
    db.add(Message(
        session_id=session.id, user_id=user.id, role="user", content=text or title,
        attachments=sorted(media_paths) or None,
    ))
    star = Star(
        id=star_id, user_id=user.id, session_id=session.id, source="diary",
        title=title or text[:64], summary=(text or title)[:150], original_locked=text or title,
        color=payload.mood_color, emotion_type=payload.emotion_type, star_time=now,
        tags=list(dict.fromkeys(tag.strip()[:32] for tag in payload.tags if tag.strip())),
    )
    db.add(star)
    user_id = user.id
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await db.get(Star, star_id)
        if existing is not None:
            return _existing_diary(existing, user_id)
        raise
    await db.refresh(star)
    return ApiResponse(data=StarOut.model_validate(star))
