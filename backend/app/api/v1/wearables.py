"""穿戴/健康快照同步：每用户仅保留最新一份（POST /api/v1/wearables/snapshot）。"""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import User, WearableSnapshot
from app.schemas.common import ApiResponse
from app.schemas.wearable import WearableSnapshotIn

router = APIRouter()


@router.post("/snapshot", response_model=ApiResponse[dict])
async def sync_wearable_snapshot(
    payload: WearableSnapshotIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.scalar(
        select(WearableSnapshot).where(WearableSnapshot.user_id == user.id)
    )
    data = payload.model_dump()
    if row is None:
        row = WearableSnapshot(user_id=user.id, payload=data)
        db.add(row)
    else:
        row.payload = data
    await db.commit()
    await db.refresh(row)
    return ApiResponse(
        data={
            "status": "ok",
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
    )
