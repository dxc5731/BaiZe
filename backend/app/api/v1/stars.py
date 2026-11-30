from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Star
from app.schemas.common import ApiResponse
from app.schemas.star import StarOut, StarPatch

router = APIRouter()


@router.get("", response_model=ApiResponse[list[StarOut]])
async def list_stars(
    four_symbol: str | None = None,
    color: str | None = None,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Star).where(Star.user_id == user.id)
    if four_symbol:
        stmt = stmt.where(Star.four_symbol == four_symbol)
    if color:
        stmt = stmt.where(Star.color == color)
    stmt = stmt.order_by(Star.created_at.desc())
    result = await db.execute(stmt)
    return ApiResponse(data=[StarOut.model_validate(s) for s in result.scalars().all()])


@router.get("/{star_id}", response_model=ApiResponse[StarOut])
async def get_star(star_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    star = await db.get(Star, star_id)
    if star is None or star.user_id != user.id:
        raise HTTPException(status_code=404, detail="星不存在")
    return ApiResponse(data=StarOut.model_validate(star))


@router.patch("/{star_id}", response_model=ApiResponse[StarOut])
async def patch_star(
    star_id: str,
    payload: StarPatch,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    star = await db.get(Star, star_id)
    if star is None or star.user_id != user.id:
        raise HTTPException(status_code=404, detail="星不存在")
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(star, field, value)
    await db.commit()
    await db.refresh(star)
    return ApiResponse(data=StarOut.model_validate(star))
