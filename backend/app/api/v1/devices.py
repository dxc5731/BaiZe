import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.api.v1.album import is_clean_user_facing_photo_name
from app.api.v1.fortunes import get_or_create_today_fortune
from app.core.config import settings
from app.models.base import Device, DeviceTelemetry, UploadedFile, User, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.fortune import FortuneOut
from app.schemas.device import (
    DeviceBindRequest,
    DeviceBindResult,
    DeviceBoundUser,
    DeviceClaimKeyRequest,
    DeviceClaimKeyResult,
    DeviceDetailOut,
    DeviceOut,
    DevicePrimaryUserUpdate,
    DeviceProvisionRequest,
    DeviceProvisionResult,
    DeviceSnapshotOut,
    DeviceTelemetryRecordOut,
    DeviceTelemetrySummaryOut,
)
from app.schemas.user import RecognitionBaseEntry
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

router = APIRouter()

logger = logging.getLogger(__name__)

PAIR_CODE_TTL_MINUTES = 10

# 契约定案 5：结契配对一次性待领密钥暂存槽（绑定并由硬件 claim-key 领取一次后即刻销毁明文）
_PAIR_CLAIM_VAULT: dict[str, dict[str, Any]] = {}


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


_ALIAS_HEX_RE = re.compile(r"^baize-([0-9a-f]{12})$", re.IGNORECASE)


async def _find_latest_clean_snapshot(db: AsyncSession, user_id: str) -> UploadedFile | None:
    rows = (
        await db.execute(
            select(UploadedFile)
            .where(
                UploadedFile.user_id == user_id,
                UploadedFile.kind == "image",
                UploadedFile.deleted_at.is_(None),
            )
            .order_by(UploadedFile.created_at.desc())
            .limit(20)
        )
    ).scalars().all()
    return next((r for r in rows if is_clean_user_facing_photo_name(r.original_name)), None)


async def _enrich_device_out(db: AsyncSession, device: Device, user_id: str) -> DeviceOut:
    dto = DeviceOut.model_validate(device)
    is_live = device_gateway.is_online(device.device_id) or device.online_status == "online"
    dto.online_status = "online" if is_live else "offline"

    try:
        latest_env = await db.scalar(
            select(DeviceTelemetry)
            .where(
                DeviceTelemetry.device_id == device.id,
                DeviceTelemetry.user_id == user_id,
                DeviceTelemetry.temperature_c.is_not(None),
            )
            .order_by(DeviceTelemetry.recorded_at.desc())
            .limit(1)
        )
        if latest_env is not None:
            dto.temperature_c = latest_env.temperature_c
            dto.humidity_pct = latest_env.humidity_pct
            dto.ambient_lux = latest_env.ambient_lux
            dto.is_dark_env = latest_env.is_dark_env

        latest_pulse = await db.scalar(
            select(DeviceTelemetry)
            .where(
                DeviceTelemetry.device_id == device.id,
                DeviceTelemetry.user_id == user_id,
                DeviceTelemetry.heart_rate_bpm.is_not(None),
            )
            .order_by(DeviceTelemetry.recorded_at.desc())
            .limit(1)
        )
        if latest_pulse is not None:
            dto.heart_rate_bpm = latest_pulse.heart_rate_bpm
            dto.spo2_pct = latest_pulse.spo2_pct

        since_7d = _utcnow() - timedelta(days=7)
        breath_rows = (
            await db.execute(
                select(DeviceTelemetry).where(
                    DeviceTelemetry.device_id == device.id,
                    DeviceTelemetry.user_id == user_id,
                    DeviceTelemetry.record_type == "breathing",
                    DeviceTelemetry.recorded_at >= since_7d,
                )
            )
        ).scalars().all()
        dto.breathing_sessions_7d = len(breath_rows)
        drops = [
            float(r.breath_before_bpm - r.breath_after_bpm)
            for r in breath_rows
            if r.breath_before_bpm and r.breath_after_bpm and r.breath_before_bpm > r.breath_after_bpm
        ]
        if drops:
            dto.avg_hr_drop_after_breathing = round(sum(drops) / len(drops), 1)
    except Exception:
        pass

    snap = await _find_latest_clean_snapshot(db, user_id)
    if snap is not None:
        dto.snapshot_url = snap.url
        dto.snapshot_captured_at = snap.created_at
    return dto


@router.get("", response_model=ApiResponse[list[DeviceOut]])
async def list_devices(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Device)
        .join(UserDevice, UserDevice.device_id == Device.id)
        .where(UserDevice.user_id == user.id, Device.deleted_at.is_(None))
        .order_by(UserDevice.bound_at.desc())
    )
    all_devs = list(result.scalars().all())
    mac_hex_set = {
        d.device_id.replace(":", "").lower()
        for d in all_devs
        if ":" in (d.device_id or "")
    }
    filtered: list[Device] = []
    for d in all_devs:
        m = _ALIAS_HEX_RE.match(d.device_id or "")
        if m and m.group(1).lower() in mac_hex_set and not device_gateway.is_online(d.device_id):
            continue
        filtered.append(d)

    enriched = [await _enrich_device_out(db, d, user.id) for d in filtered]
    enriched.sort(key=lambda item: (0 if item.online_status == "online" else 1))
    return ApiResponse(data=enriched)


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
    claim_nonce = (payload.claim_nonce or "").strip() or secrets.token_hex(16)
    expires_at = _utcnow() + timedelta(minutes=PAIR_CODE_TTL_MINUTES)
    pair_code_hash = _hash_secret(pair_code)
    device.pair_code_hash = pair_code_hash
    device.pair_code_expires_at = expires_at

    _PAIR_CLAIM_VAULT[device.device_id] = {
        "pair_code_hash": pair_code_hash,
        "claim_nonce_hash": _hash_secret(claim_nonce),
        "expires_at": expires_at,
        "bound": False,
        "status": "pending",
        "pending_device_key": None,
    }

    await db.commit()
    return ApiResponse(
        data=DeviceProvisionResult(
            device_id=device.device_id,
            pair_code=pair_code,
            expires_at=expires_at,
            claim_nonce=claim_nonce,
        )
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
    matched_pair_hash = device.pair_code_hash
    if not hmac.compare_digest(_hash_secret(payload.pair_code), matched_pair_hash):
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

    bound_count = (
        await db.scalar(
            select(func.count()).select_from(UserDevice).where(UserDevice.device_id == device.id)
        )
        or 0
    )

    # 契约定案 5：仅在首次绑定或所有用户解绑归零后重新绑定时签发新 device_key；
    # 第 2 位及更多家庭成员追加绑定已拥有有效 device_key_hash 的设备时，严禁覆盖重置原有密钥！
    device_key: str | None = None
    if not device.device_key_hash or bound_count == 0:
        device_key = secrets.token_hex(32)
        device.device_key_hash = _hash_secret(device_key)

    if payload.name and not device.name:
        device.name = payload.name
    if device.default_user_id is None or bound_count == 0:
        device.default_user_id = user.id

    db.add(UserDevice(user_id=user.id, device_id=device.id))
    # 配对码一次性使用
    device.pair_code_hash = None
    device.pair_code_expires_at = None
    await db.commit()
    await db.refresh(device)

    vault_entry = _PAIR_CLAIM_VAULT.get(device.device_id)
    if vault_entry is not None and hmac.compare_digest(
        str(vault_entry.get("pair_code_hash") or ""), matched_pair_hash
    ):
        vault_entry["bound"] = True
        vault_entry["status"] = "claimed" if device_key is not None else "bound_existing_key"
        vault_entry["pending_device_key"] = device_key

    return ApiResponse(
        data=DeviceBindResult(
            device=DeviceOut.model_validate(device), already_bound=False, device_key=device_key
        )
    )


@router.post("/claim-key", response_model=ApiResponse[DeviceClaimKeyResult])
async def claim_device_key(
    payload: DeviceClaimKeyRequest,
    x_provision_key: str | None = Header(default=None, alias="X-Provision-Key"),
):
    """硬件/L2 网关凭 X-Provision-Key + device_id + pair_code + claim_nonce 原子领取一次 device_key 并销毁明文暂存。"""
    if not x_provision_key or not hmac.compare_digest(x_provision_key, settings.device_provision_key):
        raise HTTPException(status_code=401, detail="provision key 无效")

    entry = _PAIR_CLAIM_VAULT.get(payload.device_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="配对领钥会话不存在或已被领取销毁")

    expires_at = entry.get("expires_at")
    if isinstance(expires_at, datetime) and _as_utc(expires_at) < _utcnow():
        _PAIR_CLAIM_VAULT.pop(payload.device_id, None)
        raise HTTPException(status_code=400, detail="配对领钥会话已过期")

    if not hmac.compare_digest(
        _hash_secret(payload.pair_code), str(entry.get("pair_code_hash") or "")
    ):
        raise HTTPException(status_code=400, detail="配对码不匹配")
    if not hmac.compare_digest(
        _hash_secret(payload.claim_nonce), str(entry.get("claim_nonce_hash") or "")
    ):
        raise HTTPException(status_code=401, detail="claim_nonce 不匹配")

    if not entry.get("bound"):
        return ApiResponse(
            data=DeviceClaimKeyResult(
                device_id=payload.device_id,
                status="pending",
                bound=False,
                device_key=None,
            )
        )

    # 原子弹出并彻底抹除内存中的明文密钥令牌
    claimed = _PAIR_CLAIM_VAULT.pop(payload.device_id, {})
    raw_key = claimed.get("pending_device_key")
    claimed["pending_device_key"] = None
    return ApiResponse(
        data=DeviceClaimKeyResult(
            device_id=payload.device_id,
            status=str(claimed.get("status") or "claimed"),
            bound=True,
            device_key=raw_key,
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
            phone=account.phone,
            nickname=account.nickname,
            bound_at=binding.bound_at,
        )
        for binding, account in rows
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
    include_all: bool = False,
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
):
    """设备拉取认主底库：设备鉴权，默认返回绑定用户中至少有一个样本的条目（include_all=true 时含冷启动无样本主理人）。"""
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
            .where(UserDevice.device_id == device.id)
            .order_by(UserDevice.bound_at)
        )
    ).all()
    entries = [
        RecognitionBaseEntry(
            user_id=account.id,
            nickname=account.nickname,
            is_primary=(account.id == device.default_user_id),
            face_image_url=account.face_image_url,
            voiceprint_url=account.voiceprint_url,
            voice_clone_url=getattr(account, "voice_clone_url", None),
        )
        for _, account in rows
        if include_all or account.face_image_url or account.voiceprint_url
    ]
    return ApiResponse(data=entries)


@router.get("/{device_id}/fortune/today", response_model=ApiResponse[FortuneOut])
async def get_device_today_fortune(
    device_id: str,
    user_id: str | None = None,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    db: AsyncSession = Depends(get_db),
):
    """硬件免 JWT 拉取当日白泽灵签（复用 WF5 与 daily_fortunes 当日锁定缓存，确保实体小屏与手机 App 同日同签）。"""
    hdr_id = (x_device_id or "").strip()
    if not hdr_id:
        raise HTTPException(status_code=401, detail="缺少 X-Device-Id")
    if hdr_id != device_id:
        raise HTTPException(status_code=400, detail="X-Device-Id 与路径 device_id 不一致")

    device = await _get_device(db, device_id)
    if device is None or device.deleted_at is not None:
        raise HTTPException(status_code=404, detail="设备不存在")

    if device.device_key_hash:
        if not x_device_key or not hmac.compare_digest(_hash_secret(x_device_key), device.device_key_hash):
            raise HTTPException(status_code=401, detail="设备密钥无效")
    else:
        expected = os.getenv("DEVICE_SERVICE_KEY", "dev-device-key-change-me")
        if not expected or not x_device_key or not hmac.compare_digest(x_device_key, expected):
            raise HTTPException(status_code=401, detail="设备密钥无效")

    target_uid = (user_id or "").strip() or (device.default_user_id or "").strip()
    if not target_uid:
        target_uid = (
            await db.scalar(
                select(UserDevice.user_id)
                .where(UserDevice.device_id == device.id)
                .order_by(UserDevice.bound_at.asc())
                .limit(1)
            )
            or ""
        ).strip()
    if not target_uid:
        raise HTTPException(status_code=400, detail="设备尚未绑定用户")

    owner = await db.get(User, target_uid)
    if owner is None or owner.deleted_at is not None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target_uid != device.default_user_id:
        bound = await db.scalar(
            select(UserDevice.id).where(UserDevice.user_id == target_uid, UserDevice.device_id == device.id)
        )
        if bound is None:
            raise HTTPException(status_code=403, detail="目标用户未绑定该设备")

    return ApiResponse(data=await get_or_create_today_fortune(db, target_uid))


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
    remaining = await db.scalar(
        select(UserDevice).where(UserDevice.device_id == device.id).order_by(UserDevice.bound_at.asc()).limit(1)
    )
    if remaining is None:
        device.default_user_id = None
        device.device_key_hash = None
        _PAIR_CLAIM_VAULT.pop(device.device_id, None)
    elif device.default_user_id == user.id:
        device.default_user_id = remaining.user_id
    await db.commit()
    return ApiResponse(data={"device_id": device.device_id, "status": "unbound"})


@router.get("/{device_id}/snapshot", response_model=ApiResponse[DeviceSnapshotOut])
async def get_device_snapshot(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await _require_bound_device(db, device_id, user.id)
    snap = await _find_latest_clean_snapshot(db, user.id)
    online = device_gateway.is_online(device.device_id) or device.online_status == "online"
    return ApiResponse(
        data=DeviceSnapshotOut(
            device_id=device.device_id,
            snapshot_url=snap.url if snap is not None else None,
            captured_at=snap.created_at if snap is not None else None,
            online=online,
        )
    )


@router.post("/{device_id}/snapshot", response_model=ApiResponse[DeviceSnapshotOut])
async def capture_device_snapshot(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.infrastructure.database import AsyncSessionLocal

    device = await _require_bound_device(db, device_id, user.id)
    dev_hw_id = str(device.device_id)
    dev_status = str(device.online_status or "offline")
    user_uid = str(user.id)

    prev_snap = await _find_latest_clean_snapshot(db, user_uid)
    prev_id = prev_snap.id if prev_snap is not None else None
    online = device_gateway.is_online(dev_hw_id)

    if online:
        sent, _cmd_id = await device_gateway.send_command_with_id(
            dev_hw_id,
            "command.camera",
            {"action": "capture_test", "user_id": user_uid, "hd": False, "delay_ms": 150},
        )
        if sent:
            for _ in range(14):
                await asyncio.sleep(0.25)
                async with AsyncSessionLocal() as poll_db:
                    cand = await _find_latest_clean_snapshot(poll_db, user_uid)
                    if cand is not None and cand.id != prev_id:
                        cand_url = str(cand.url)
                        cand_at = cand.created_at
                        await app_gateway.send_to_user(
                            user_uid,
                            "album.updated",
                            {"device_id": dev_hw_id, "snapshot_url": cand_url},
                        )
                        return ApiResponse(
                            data=DeviceSnapshotOut(
                                device_id=dev_hw_id,
                                snapshot_url=cand_url,
                                captured_at=cand_at,
                                online=True,
                            )
                        )

    latest = await _find_latest_clean_snapshot(db, user_uid)
    return ApiResponse(
        data=DeviceSnapshotOut(
            device_id=dev_hw_id,
            snapshot_url=latest.url if latest is not None else None,
            captured_at=latest.created_at if latest is not None else None,
            online=online or dev_status == "online",
        )
    )


@router.get("/{device_id}/telemetry", response_model=ApiResponse[DeviceTelemetrySummaryOut])
async def get_device_telemetry_summary(
    device_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    device = await _require_bound_device(db, device_id, user.id)
    enriched = await _enrich_device_out(db, device, user.id)
    pulse_rows: list[DeviceTelemetry] = []
    breath_rows: list[DeviceTelemetry] = []
    try:
        pulse_rows = list(
            (
                await db.execute(
                    select(DeviceTelemetry)
                    .where(
                        DeviceTelemetry.device_id == device.id,
                        DeviceTelemetry.user_id == user.id,
                        DeviceTelemetry.heart_rate_bpm.is_not(None),
                    )
                    .order_by(DeviceTelemetry.recorded_at.desc())
                    .limit(15)
                )
            ).scalars().all()
        )
        breath_rows = list(
            (
                await db.execute(
                    select(DeviceTelemetry)
                    .where(
                        DeviceTelemetry.device_id == device.id,
                        DeviceTelemetry.user_id == user.id,
                        DeviceTelemetry.record_type == "breathing",
                    )
                    .order_by(DeviceTelemetry.recorded_at.desc())
                    .limit(15)
                )
            ).scalars().all()
        )
    except Exception:
        pass

    def _to_rec(r: DeviceTelemetry) -> DeviceTelemetryRecordOut:
        return DeviceTelemetryRecordOut(
            id=r.id,
            record_type=r.record_type,
            heart_rate_bpm=r.heart_rate_bpm,
            spo2_pct=r.spo2_pct,
            temperature_c=r.temperature_c,
            humidity_pct=r.humidity_pct,
            ambient_lux=r.ambient_lux,
            is_dark_env=r.is_dark_env,
            breath_before_bpm=r.breath_before_bpm,
            breath_after_bpm=r.breath_after_bpm,
            duration_sec=r.duration_sec,
            recorded_at=r.recorded_at,
        )

    return ApiResponse(
        data=DeviceTelemetrySummaryOut(
            device_id=device.device_id,
            online=enriched.online_status == "online",
            temperature_c=enriched.temperature_c,
            humidity_pct=enriched.humidity_pct,
            ambient_lux=enriched.ambient_lux,
            is_dark_env=enriched.is_dark_env,
            latest_heart_rate_bpm=enriched.heart_rate_bpm,
            latest_spo2_pct=enriched.spo2_pct,
            pulse_recorded_at=pulse_rows[0].recorded_at if pulse_rows else None,
            breathing_sessions_7d=enriched.breathing_sessions_7d or 0,
            avg_hr_drop_after_breathing=enriched.avg_hr_drop_after_breathing,
            recent_pulse=[_to_rec(r) for r in pulse_rows],
            recent_breathing=[_to_rec(r) for r in breath_rows],
        )
    )
