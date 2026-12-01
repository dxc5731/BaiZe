"""内部设备指令接口：供 App/提醒调度器/配置同步调用下行发送能力。"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.device_command import (
    DeviceCommandRequest,
    DeviceCommandResult,
    DeviceOnlineResult,
)
from app.services.device_gateway import COMMAND_TYPES, device_gateway

router = APIRouter()


async def _require_bound_device(device_id: str, user_id: str, db: AsyncSession) -> Device:
    device = await db.scalar(select(Device).where(Device.device_id == device_id))
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    bound = await db.scalar(
        select(UserDevice.id).where(
            UserDevice.user_id == user_id,
            UserDevice.device_id == device.id,
        )
    )
    if bound is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    return device


@router.post("/device-commands/{device_id}", response_model=ApiResponse[DeviceCommandResult])
async def send_device_command(
    device_id: str,
    payload: DeviceCommandRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_bound_device(device_id, user.id, db)

    if payload.type not in COMMAND_TYPES:
        raise HTTPException(status_code=400, detail="不支持的指令类型")

    sent, command_id = await device_gateway.send_command_with_id(device_id, payload.type, payload.payload)
    return ApiResponse(data=DeviceCommandResult(sent=sent, command_id=command_id))


@router.get("/devices/{device_id}/online", response_model=ApiResponse[DeviceOnlineResult])
async def get_device_online(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_bound_device(device_id, user.id, db)
    return ApiResponse(
        data=DeviceOnlineResult(device_id=device_id, online=device_gateway.is_online(device_id))
    )
