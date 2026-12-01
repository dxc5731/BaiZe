from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import UserConfig
from app.schemas.common import ApiResponse
from app.schemas.config import UserConfigOut, UserConfigUpdate
from app.services.app_gateway import app_gateway

router = APIRouter()


async def get_or_create_config(user_id: str, db: AsyncSession) -> UserConfig:
    config = await db.get(UserConfig, user_id)
    if config is None:
        config = UserConfig(user_id=user_id)
        db.add(config)
        await db.commit()
        await db.refresh(config)
    return config


@router.get("", response_model=ApiResponse[UserConfigOut])
async def get_config(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    config = await get_or_create_config(user.id, db)
    return ApiResponse(data=UserConfigOut.model_validate(config))


@router.put("", response_model=ApiResponse[UserConfigOut])
async def update_config(
    payload: UserConfigUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    config = await get_or_create_config(user.id, db)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(config, field, value)
    await db.commit()
    await db.refresh(config)
    await app_gateway.send_to_user(
        user.id,
        "config.updated",
        {
            "user_id": user.id,
            "updated_at": config.updated_at.isoformat() if config.updated_at else None,
        },
    )
    return ApiResponse(data=UserConfigOut.model_validate(config))
