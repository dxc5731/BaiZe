import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.config import settings
from app.models.base import Device, DeviceSnapshot, User, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.device import (
    DeviceBindRequest,
    DeviceBindResult,
    DeviceBoundUser,
    DeviceDetailOut,
    DeviceOut,
    DevicePrimaryUserUpdate,
    DeviceProvisionRequest,
    DeviceProvisionResult,
    DeviceSnapshotIn,
    DeviceSnapshotOut,
)
from app.schemas.user import RecognitionBaseEntry
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

router = APIRouter()

logger = logging.getLogger(__name__)

PAIR_CODE_TTL_MINUTES = 10
_LEGACY_PSEUDO_VOICEPRINT_URL = "/static/voiceprint/enrolled-vector"


def _mask_phone(phone: str | None) -> str:
    """对同机其他绑定成员的手机号做脱敏，保留本人明文展示。"""
    text = (phone or "").strip()
    if len(text) >= 7:
        return f"{text[:3]}****{text[-4:]}"
    if len(text) >= 4:
        return f"{text[:1]}***{text[-1:]}"
    return "***" if text else ""


def _hash_secret(value: str) -> str:
    """配对码与设备密钥统一用 sha256 存哈希。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """SQLite 读出的 datetime 可能不带时区，统一按 UTC 处理。"""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


async def _get_device(db: AsyncSession, device_id: str) -> Device | None:
    return await db.scalar(select(Device).where(Device.device_id == device_id))


async def _require_bound_device(db: AsyncSession, device_id: str, user_id: str) -> Device:
    device = await _get_device(db, device_id)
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


@router.get("", response_model=ApiResponse[list[DeviceOut]])
async def list_devices(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Device)
        .join(UserDevice, UserDevice.device_id == Device.id)
        .where(UserDevice.user_id == user.id)
        .order_by(UserDevice.bound_at.desc())
    )
    return ApiResponse(data=[DeviceOut.model_validate(d) for d in result.scalars().all()])


@router.post("/provision", response_model=ApiResponse[DeviceProvisionResult])
async def provision_device(
    payload: DeviceProvisionRequest,
    x_provision_key: str | None = Header(default=None, alias="X-Provision-Key"),
    db: AsyncSession = Depends(get_db),
):
    if not x_provision_key or not hmac.compare_digest(x_provision_key, settings.device_provision_key):
        raise HTTPException(status_code=401, detail="provision key 无效")

    device = await _get_device(db, payload.device_id)
    if device is None:
        device = Device(device_id=payload.device_id, name=payload.name)
        db.add(device)
    elif payload.name:
        device.name = payload.name

    pair_code = f"{secrets.randbelow(1_000_000):06d}"
    expires_at = _utcnow() + timedelta(minutes=PAIR_CODE_TTL_MINUTES)
    device.pair_code_hash = _hash_secret(pair_code)
    device.pair_code_expires_at = expires_at

    await db.commit()
    return ApiResponse(
        data=DeviceProvisionResult(device_id=device.device_id, pair_code=pair_code, expires_at=expires_at)
    )


@router.post("/bind", response_model=ApiResponse[DeviceBindResult])
async def bind_device(
    payload: DeviceBindRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await _get_device(db, payload.device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")

    if not device.pair_code_hash or device.pair_code_expires_at is None:
        raise HTTPException(status_code=400, detail="配对码无效")
    if _as_utc(device.pair_code_expires_at) < _utcnow():
        raise HTTPException(status_code=400, detail="配对码已过期")
    if not hmac.compare_digest(_hash_secret(payload.pair_code), device.pair_code_hash):
        raise HTTPException(status_code=400, detail="配对码错误")

    existing = await db.scalar(
        select(UserDevice).where(
            UserDevice.user_id == user.id,
            UserDevice.device_id == device.id,
        )
    )
    if existing is not None:
        return ApiResponse(
            data=DeviceBindResult(device=DeviceOut.model_validate(device), already_bound=True)
        )

    device_key: str | None = None
    if not device.device_key_hash:
        device_key = secrets.token_hex(32)
        device.device_key_hash = _hash_secret(device_key)

    if payload.name and not device.name:
        device.name = payload.name
    if device.default_user_id is None:
        device.default_user_id = user.id

    db.add(UserDevice(user_id=user.id, device_id=device.id))
    # 配对码一次性使用
    device.pair_code_hash = None
    device.pair_code_expires_at = None
    await db.commit()
    await db.refresh(device)

    return ApiResponse(
        data=DeviceBindResult(
            device=DeviceOut.model_validate(device), already_bound=False, device_key=device_key
        )
    )


async def _device_detail(
    db: AsyncSession,
    device: Device,
    *,
    viewer_id: str,
) -> DeviceDetailOut:
    rows = (
        await db.execute(
            select(UserDevice, User)
            .join(User, User.id == UserDevice.user_id)
            .where(UserDevice.device_id == device.id)
            .order_by(UserDevice.bound_at)
        )
    ).all()
    bound_users = [
        DeviceBoundUser(
            user_id=account.id,
            phone=account.phone if account.id == viewer_id else _mask_phone(account.phone),
            nickname=account.nickname,
            bound_at=binding.bound_at,
        )
        for binding, account in rows
        if account.deleted_at is None
    ]
    return DeviceDetailOut(
        device=DeviceOut.model_validate(device),
        online=device_gateway.is_online(device.device_id),
        bound_users=bound_users,
        default_user_id=device.default_user_id,
        is_primary=device.default_user_id == viewer_id,
    )


@router.get("/{device_id}", response_model=ApiResponse[DeviceDetailOut])
async def get_device(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await _require_bound_device(db, device_id, user.id)
    return ApiResponse(data=await _device_detail(db, device, viewer_id=user.id))


@router.put("/{device_id}/primary-user", response_model=ApiResponse[DeviceDetailOut])
async def set_primary_user(
    device_id: str,
    payload: DevicePrimaryUserUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """切换桌搭主理人：任意已绑定成员可切给自己或另一名已绑定成员。"""
    device = await _get_device(db, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")

    caller_binding = await db.scalar(
        select(UserDevice.id).where(
            UserDevice.user_id == user.id,
            UserDevice.device_id == device.id,
        )
    )
    if caller_binding is None:
        raise HTTPException(status_code=403, detail="未绑定该设备")

    target_binding = await db.scalar(
        select(UserDevice.id).where(
            UserDevice.user_id == payload.user_id,
            UserDevice.device_id == device.id,
        )
    )
    if target_binding is None:
        raise HTTPException(status_code=400, detail="目标用户未绑定该设备")

    previous_default_user_id = device.default_user_id
    device.default_user_id = payload.user_id
    await db.commit()
    await db.refresh(device)

    detail = await _device_detail(db, device, viewer_id=user.id)

    event_payload = {
        "device_id": device.device_id,
        "default_user_id": device.default_user_id,
        "previous_default_user_id": previous_default_user_id,
        "updated_by": user.id,
    }
    for member in detail.bound_users:
        try:
            await app_gateway.send_to_user(member.user_id, "device.primary_changed", event_payload)
        except Exception:
            # 推送失败不影响切换结果
            logger.warning("主理人切换推送失败：device=%s user=%s", device.device_id, member.user_id)

    return ApiResponse(data=detail)


@router.get("/{device_id}/recognition-base", response_model=ApiResponse[list[RecognitionBaseEntry]])
async def get_recognition_base(
    device_id: str,
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
):
    """设备拉取认主底库：设备鉴权，返回绑定用户中至少有一个样本的条目。"""
    device = await _get_device(db, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="设备不存在")

    if device.device_key_hash:
        if not x_device_key or not hmac.compare_digest(_hash_secret(x_device_key), device.device_key_hash):
            raise HTTPException(status_code=401, detail="设备密钥无效")
    else:
        # 未配置设备级密钥时回退 DEVICE_SERVICE_KEY，仅限本地开发
        expected = os.getenv("DEVICE_SERVICE_KEY", "dev-device-key-change-me")
        if not expected or not x_device_key or not hmac.compare_digest(x_device_key, expected):
            raise HTTPException(status_code=401, detail="设备密钥无效")

    rows = (
        await db.execute(
            select(UserDevice, User)
            .join(User, User.id == UserDevice.user_id)
            .where(UserDevice.device_id == device.id, User.deleted_at.is_(None))
            .order_by(UserDevice.bound_at)
        )
    ).all()
    entries = []
    for _, account in rows:
        vp_url = (
            None
            if account.voiceprint_url == _LEGACY_PSEUDO_VOICEPRINT_URL
            else account.voiceprint_url
        )
        if account.face_image_url or vp_url:
            entries.append(
                RecognitionBaseEntry(
                    user_id=account.id,
                    face_image_url=account.face_image_url,
                    voiceprint_url=vp_url,
                )
            )
    return ApiResponse(data=entries)


@router.post("/{device_id}/unbind", response_model=ApiResponse[dict])
async def unbind_device(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await _get_device(db, device_id)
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
    remaining_bindings = (
        await db.execute(
            select(UserDevice)
            .where(UserDevice.device_id == device.id)
            .order_by(UserDevice.bound_at.asc())
        )
    ).scalars().all()
    primary_changed = False
    previous_default_user_id = device.default_user_id
    if device.default_user_id == user.id:
        device.default_user_id = remaining_bindings[0].user_id if remaining_bindings else None
        primary_changed = True
    await db.commit()

    if primary_changed and remaining_bindings:
        event_payload = {
            "device_id": device.device_id,
            "default_user_id": device.default_user_id,
            "previous_default_user_id": previous_default_user_id,
            "updated_by": user.id,
        }
        for member in remaining_bindings:
            try:
                await app_gateway.send_to_user(member.user_id, "device.primary_changed", event_payload)
            except Exception:
                logger.warning("解绑后主理人交接推送失败：device=%s user=%s", device.device_id, member.user_id)

    return ApiResponse(data={"device_id": device.device_id, "status": "unbound"})


async def _get_snapshot(db: AsyncSession, device: Device) -> DeviceSnapshot | None:
    return await db.scalar(
        select(DeviceSnapshot).where(DeviceSnapshot.device_id == device.id)
    )


def _snapshot_out(device: Device, snap: DeviceSnapshot | None) -> DeviceSnapshotOut:
    return DeviceSnapshotOut(
        snapshot_url=snap.snapshot_url if snap else None,
        captured_at=snap.captured_at if snap else None,
        online_status="online" if device_gateway.is_online(device.device_id) else "offline",
    )


@router.post("/{device_id}/snapshot", response_model=ApiResponse[DeviceSnapshotOut])
async def request_device_snapshot(
    device_id: str,
    payload: DeviceSnapshotIn | None = None,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """请求桌搭实景镜头：附带帧地址则更新最新一帧，否则返回已存的最新一帧。

    App 的 ``requestDeskCameraSnapshot`` 先 POST（无体，作为"请求抓拍"）再 GET；
    设备端/服务端推送新帧时可带 ``snapshot_url`` 上报。取不到帧时返回空字段，前端自行降级。
    """
    device = await _require_bound_device(db, device_id, user.id)
    snap = await _get_snapshot(db, device)
    if payload is not None and payload.snapshot_url:
        if snap is None:
            snap = DeviceSnapshot(device_id=device.id)
            db.add(snap)
        snap.snapshot_url = payload.snapshot_url[:255]
        snap.captured_at = payload.captured_at or _utcnow()
        await db.commit()
        await db.refresh(snap)
    return ApiResponse(data=_snapshot_out(device, snap))


@router.get("/{device_id}/snapshot", response_model=ApiResponse[DeviceSnapshotOut])
async def get_device_snapshot(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await _require_bound_device(db, device_id, user.id)
    snap = await _get_snapshot(db, device)
    return ApiResponse(data=_snapshot_out(device, snap))
