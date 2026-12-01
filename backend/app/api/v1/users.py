"""认主底库样本同步接口（/users/me/samples）。"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import User
from app.schemas.common import ApiResponse
from app.schemas.user import SampleOut, SampleUpdateRequest

router = APIRouter()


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
