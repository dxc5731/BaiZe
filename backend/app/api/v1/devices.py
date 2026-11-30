from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.device import DeviceBindRequest, DeviceBindResult, DeviceOut

router = APIRouter()


@router.get("", response_model=ApiResponse[list[DeviceOut]])
async def list_devices(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Device)
        .join(UserDevice, UserDevice.device_id == Device.id)
        .where(UserDevice.user_id == user.id)
        .order_by(UserDevice.bound_at.desc())
    )
    return ApiResponse(data=[DeviceOut.model_validate(d) for d in result.scalars().all()])


@router.post("/bind", response_model=ApiResponse[DeviceBindResult])
async def bind_device(
    payload: DeviceBindRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await db.scalar(select(Device).where(Device.device_id == payload.device_id))
    if device is None:
        device = Device(device_id=payload.device_id, name=payload.name)
        db.add(device)
        await db.flush()

    existing = await db.scalar(
        select(UserDevice).where(
            UserDevice.user_id == user.id,
            UserDevice.device_id == device.id,
        )
    )
    if existing is not None:
        return ApiResponse(data=DeviceBindResult(device=DeviceOut.model_validate(device), already_bound=True))

    db.add(UserDevice(user_id=user.id, device_id=device.id))
    if device.default_user_id is None:
        device.default_user_id = user.id
    await db.commit()
    await db.refresh(device)
    return ApiResponse(data=DeviceBindResult(device=DeviceOut.model_validate(device), already_bound=False))


@router.post("/{device_db_id}/unbind", response_model=ApiResponse[dict])
async def unbind_device(
    device_db_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await db.get(Device, device_db_id)
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")

    bound = await db.scalar(
        select(UserDevice).where(
            UserDevice.user_id == user.id,
            UserDevice.device_id == device.id,
        )
    )
    if bound is None:
        raise HTTPException(status_code=404, detail="未绑定该设备")

    await db.execute(delete(UserDevice).where(UserDevice.id == bound.id))
    remaining = await db.scalar(
        select(UserDevice).where(UserDevice.device_id == device.id).limit(1)
    )
    if remaining is None and device.default_user_id == user.id:
        device.default_user_id = None
    await db.commit()
    return ApiResponse(data={"device_id": device.device_id, "status": "unbound"})
