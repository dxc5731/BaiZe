import asyncio

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, UserConfig, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.config import UserConfigOut, UserConfigUpdate
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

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
    config = await db.get(UserConfig, user.id)
    if config is None:
        config = UserConfig(user_id=user.id)
        db.add(config)
        await db.commit()
        await db.refresh(config)
    return ApiResponse(data=UserConfigOut.model_validate(config))


@router.put("", response_model=ApiResponse[UserConfigOut])
async def update_config(
    payload: UserConfigUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    config = await get_or_create_config(user.id, db)
    updated_fields = payload.model_dump(exclude_unset=True)
    for field, value in updated_fields.items():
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
    # 决策4：向绑定且在线的桌搭下发 command.config_sync；离线/未绑定不抛错、不阻塞
    try:
        row = (
            await db.execute(
                select(Device)
                .join(UserDevice, UserDevice.device_id == Device.id)
                .where(UserDevice.user_id == user.id)
                .limit(1)
            )
        ).scalars().first()
        if row is not None and device_gateway.is_online(row.device_id):
            asyncio.create_task(
                device_gateway.dispatch_control_cmd(
                    row.device_id,
                    "command.config_sync",
                    {
                        "scope": "device_level",
                        "fields": list(updated_fields.keys()),
                        "updated_at": config.updated_at.isoformat()
                        if config.updated_at
                        else None,
                    },
                )
            )
    except Exception:
        pass
    return ApiResponse(data=UserConfigOut.model_validate(config))
