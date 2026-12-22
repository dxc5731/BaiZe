from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.api.v1.album import collect_clean_star_scene_images
from app.core.time_utils import to_db_datetime
from app.models.base import ConversationSession, Device, Star, StarReview, UserConfig
from app.schemas.common import ApiResponse
from app.schemas.session import SessionOut
from app.schemas.star import (
    StarContinueRequest,
    StarContinueResult,
    StarOut,
    StarPatch,
    StarReviewCreate,
    StarReviewOut,
    StarReviewResult,
)

router = APIRouter()


async def _get_owned_star(star_id: str, user_id: str, db: AsyncSession) -> Star:
    star = await db.get(Star, star_id)
    if star is None or star.user_id != user_id or star.deleted_at is not None:
        raise HTTPException(status_code=404, detail="星不存在")
    return star


async def hydrate_star_out_list(db: AsyncSession, stars: list[Star]) -> list[StarOut]:
    if not stars:
        return []
    scene_map = await collect_clean_star_scene_images(db, stars)
    sids = [s.session_id for s in stars if s.session_id]
    dev_hw_by_sid: dict[str, str] = {}
    if sids:
        rows = (
            await db.execute(
                select(ConversationSession.id, Device.device_id)
                .join(Device, Device.id == ConversationSession.device_id)
                .where(ConversationSession.id.in_(sids))
            )
        ).all()
        dev_hw_by_sid = {sid: hw_id for sid, hw_id in rows if hw_id}

    out: list[StarOut] = []
    for s in stars:
        dto = StarOut.model_validate(s)
        imgs = scene_map.get(s.id)
        if imgs:
            dto.scene_images = imgs
        if s.session_id and s.session_id in dev_hw_by_sid:
            dto.device_id = dev_hw_by_sid[s.session_id]
        out.append(dto)
    return out


@router.get("", response_model=ApiResponse[list[StarOut]])
async def list_stars(
    four_symbol: str | None = None,
    color: str | None = None,
    emotion_type: str | None = None,
    scene_tag: str | None = None,
    is_favorite: bool | None = None,
    is_archived_to_sea: bool | None = None,
    keyword: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    order: Literal["asc", "desc"] = "desc",
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Star).where(Star.user_id == user.id, Star.deleted_at.is_(None))
    if four_symbol:
        stmt = stmt.where(Star.four_symbol == four_symbol)
    if color:
        stmt = stmt.where(Star.color == color)
    if emotion_type:
        stmt = stmt.where(Star.emotion_type == emotion_type)
    if scene_tag:
        stmt = stmt.where(Star.scene_tag == scene_tag)
    if is_favorite is not None:
        stmt = stmt.where(Star.is_favorite.is_(is_favorite))

    normalized_keyword = keyword.strip() if keyword and keyword.strip() else None
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        stmt = stmt.where(or_(Star.title.ilike(pattern), Star.summary.ilike(pattern)))

    # 搜索时默认包含星海归档星；普通列表默认只看星海之外
    if is_archived_to_sea is not None:
        stmt = stmt.where(Star.is_archived_to_sea.is_(is_archived_to_sea))
    elif normalized_keyword is None:
        stmt = stmt.where(Star.is_archived_to_sea.is_(False))

    if start_time is not None:
        dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"
        stmt = stmt.where(Star.created_at >= to_db_datetime(start_time, dialect_name))
    if end_time is not None:
        dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"
        stmt = stmt.where(Star.created_at <= to_db_datetime(end_time, dialect_name))

    if order == "asc":
        stmt = stmt.order_by(Star.created_at.asc(), Star.id.asc())
    else:
        stmt = stmt.order_by(Star.created_at.desc(), Star.id.desc())
    stmt = stmt.limit(limit).offset(offset)

    result = await db.execute(stmt)
    return ApiResponse(data=await hydrate_star_out_list(db, list(result.scalars().all())))


@router.get("/{star_id}", response_model=ApiResponse[StarOut])
async def get_star(star_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    star = await _get_owned_star(star_id, user.id, db)
    return ApiResponse(data=(await hydrate_star_out_list(db, [star]))[0])


@router.get("/{star_id}/reviews", response_model=ApiResponse[list[StarReviewOut]])
async def list_star_reviews(
    star_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    star = await _get_owned_star(star_id, user.id, db)
    result = await db.execute(
        select(StarReview)
        .where(StarReview.star_id == star.id)
        .order_by(StarReview.reviewed_at.asc())
    )
    return ApiResponse(data=[StarReviewOut.model_validate(r) for r in result.scalars().all()])


@router.patch("/{star_id}", response_model=ApiResponse[StarOut])
async def patch_star(
    star_id: str,
    payload: StarPatch,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    star = await _get_owned_star(star_id, user.id, db)
    data = payload.model_dump(exclude_unset=True)
    archived_changed = "is_archived_to_sea" in data
    for field, value in data.items():
        setattr(star, field, value)
    if archived_changed:
        star.archived_at = datetime.now(timezone.utc) if star.is_archived_to_sea else None
    await db.commit()
    await db.refresh(star)
    return ApiResponse(data=(await hydrate_star_out_list(db, [star]))[0])


@router.delete("/{star_id}", response_model=ApiResponse[dict])
async def delete_star(star_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    star = await _get_owned_star(star_id, user.id, db)
    star.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return ApiResponse(data={"id": star_id, "status": "deleted"})


@router.post("/{star_id}/reviews", response_model=ApiResponse[StarReviewResult])
async def review_star(
    star_id: str,
    payload: StarReviewCreate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    star = await _get_owned_star(star_id, user.id, db)

    review = StarReview(
        star_id=star.id,
        new_color=payload.new_color,
        new_emotion_type=payload.new_emotion_type,
        new_note=payload.new_note,
    )
    db.add(review)

    # 重评即改色：星当前色彩/五志跟随最近一次快照，original_locked 永不变更
    if payload.new_color:
        star.color = payload.new_color
    if payload.new_emotion_type:
        star.emotion_type = payload.new_emotion_type

    await db.commit()
    await db.refresh(review)
    await db.refresh(star)
    return ApiResponse(
        data=StarReviewResult(review=StarReviewOut.model_validate(review), star=StarOut.model_validate(star))
    )


@router.post("/{star_id}/continue", response_model=ApiResponse[StarContinueResult])
async def continue_from_star(
    star_id: str,
    payload: StarContinueRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    star = await _get_owned_star(star_id, user.id, db)

    if payload.channel == "device":
        config = await db.get(UserConfig, user.id)
        if config is None:
            config = UserConfig(user_id=user.id)
            db.add(config)
        config.pending_star_id = star.id
        await db.commit()
        return ApiResponse(data=StarContinueResult(status="pending_device"))

    existing = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.user_id == user.id,
            ConversationSession.status == "active_draft",
            ConversationSession.source == "app",
        )
    )
    if existing is not None and not payload.force:
        return ApiResponse(
            data=StarContinueResult(status="needs_confirm", existing_session_id=existing.id)
        )

    if existing is not None:
        # 用户确认覆盖：旧暂存会话直接闭合，不归档
        existing.status = "closed"
        existing.closed_at = datetime.now(timezone.utc)

    session = ConversationSession(user_id=user.id, source="app", source_star_id=star.id)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return ApiResponse(data=StarContinueResult(status="created", session=SessionOut.model_validate(session)))
