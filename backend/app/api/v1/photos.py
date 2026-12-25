"""Opt-in photo understanding for existing uploads and archived journal entries."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import ConversationSession, Message, PhotoRecord, Star, UploadedFile, User
from app.schemas.common import ApiResponse
from app.services.evidence import _lock_owner
from app.services.photo_memory import list_photos, public_photo, representatives, save_photo, search_photos

router = APIRouter()
Account = Annotated[User, Depends(get_current_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


async def _diary(db, user_id, diary_id):
    diary = await db.get(Star, str(diary_id))
    if (diary is None or diary.user_id != user_id or diary.source != "diary"
            or diary.deleted_at is not None):
        raise HTTPException(404, "手札不存在")
    return diary


@router.post("/uploads/{upload_id}")
async def analyze_upload(upload_id: UUID, user: Account, db: Db):
    await _lock_owner(db, user.id)
    file = await db.get(UploadedFile, str(upload_id))
    if file is None or file.user_id != user.id or file.kind != "image" or file.deleted_at is not None:
        raise HTTPException(404, "照片不存在")
    row = await save_photo(db, user.id, file)
    await db.commit()
    return ApiResponse(data=public_photo(row, file))


@router.post("/diaries/{diary_id}")
async def analyze_diary(diary_id: UUID, user: Account, db: Db):
    await _lock_owner(db, user.id)
    diary = await _diary(db, user.id, diary_id)
    message = await db.scalar(select(Message).where(
        Message.session_id == diary.session_id, Message.user_id == user.id, Message.role == "user",
        Message.deleted_at.is_(None),
    ).limit(1))
    paths = message.attachments or [] if message else []
    files = list(await db.scalars(select(UploadedFile).where(
        UploadedFile.user_id == user.id, UploadedFile.kind == "image",
        UploadedFile.deleted_at.is_(None),
        UploadedFile.url.in_([path for path in paths if isinstance(path, str)]),
    )))
    photos = [(await save_photo(db, user.id, file, diary), file) for file in files]
    await db.commit()
    return ApiResponse(data={"photos": [public_photo(row, file, diary.id) for row, file in photos],
                             "representatives": representatives(photos, diary.id, 8)})


@router.get("/diaries/{diary_id}")
async def diary_photos(diary_id: UUID, user: Account, db: Db):
    diary = await _diary(db, user.id, diary_id)
    photos = await list_photos(db, user.id, diary.id)
    return ApiResponse(data={"photos": [public_photo(row, file, diary.id) for row, file in photos],
                             "representatives": representatives(photos, diary.id, 8)})


@router.get("/search")
async def search(user: Account, db: Db, q: Annotated[str, Query(min_length=1, max_length=240)],
                 limit: Annotated[int, Query(ge=1, le=20)] = 8):
    if not q.strip():
        raise HTTPException(422, "请输入搜索内容")
    return ApiResponse(data=await search_photos(await list_photos(db, user.id), q, limit))


@router.delete("/uploads/{upload_id}")
async def forget_photo(upload_id: UUID, user: Account, db: Db):
    await _lock_owner(db, user.id)
    row = await db.get(PhotoRecord, str(upload_id))
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "照片记录不存在")
    await db.delete(row)
    await db.commit()
    return ApiResponse(data={"status": "deleted"})

