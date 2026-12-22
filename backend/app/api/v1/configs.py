import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Device, UserConfig, UserDevice
from app.schemas.common import ApiResponse
from app.schemas.config import UserConfigOut, UserConfigUpdate
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.workflows.knowledge_loader import get_solar_term_code, normalize_solar_term_code

router = APIRouter()

# 设备级增量偏好缓存（免侵入迁移兼容 volume / solar_term_auto / solar_term，磁盘 DB 时自动落盘至 <db>-extra-cfg）
_EXTRA_USER_DEVICE_CFG: dict[str, dict[str, Any]] = {}
_LOADED_SIDECAR_PATHS: set[str] = set()


def _resolve_sidecar_path(db: AsyncSession | None) -> Path | None:
    if db is None:
        return None
    try:
        bind = db.get_bind()
        db_file = getattr(getattr(bind, "url", None), "database", None)
    except Exception:
        return None
    if not db_file or db_file == ":memory:" or str(db_file).startswith("file::memory:"):
        return None
    db_path = Path(str(db_file))
    if not db_path.parent.exists():
        return None
    return db_path.with_name(f"{db_path.name}-extra-cfg")


def _ensure_sidecar_loaded(db: AsyncSession | None) -> None:
    sidecar = _resolve_sidecar_path(db)
    if sidecar is None:
        return
    key = str(sidecar.resolve())
    if key in _LOADED_SIDECAR_PATHS:
        return
    _LOADED_SIDECAR_PATHS.add(key)
    if not sidecar.is_file():
        return
    try:
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for uid, vals in raw.items():
                if isinstance(uid, str) and isinstance(vals, dict):
                    merged = dict(vals)
                    merged.update(_EXTRA_USER_DEVICE_CFG.get(uid, {}))
                    _EXTRA_USER_DEVICE_CFG[uid] = merged
    except Exception:
        pass


def _persist_sidecar(db: AsyncSession | None) -> None:
    sidecar = _resolve_sidecar_path(db)
    if sidecar is None:
        return
    try:
        sidecar.write_text(
            json.dumps(_EXTRA_USER_DEVICE_CFG, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def resolve_user_solar_term_state(user_id: str) -> tuple[bool, str, bool]:
    """返回 ``(solar_term_auto, resolved_solar_term_code, is_manual_pinned)``。"""
    extras = _EXTRA_USER_DEVICE_CFG.get(user_id, {})
    raw_auto = extras.get("solar_term_auto")
    auto_flag = bool(raw_auto) if isinstance(raw_auto, bool) else True
    manual_code = normalize_solar_term_code(extras.get("solar_term"))
    resolved_code = manual_code if manual_code else get_solar_term_code()
    return auto_flag, resolved_code, bool(manual_code)


def serialize_user_config_out(config: UserConfig) -> UserConfigOut:
    out = UserConfigOut.model_validate(config)
    extras = _EXTRA_USER_DEVICE_CFG.get(config.user_id, {})
    auto_flag, resolved_term, _pinned = resolve_user_solar_term_state(config.user_id)
    vol = extras.get("volume")
    return out.model_copy(
        update={
            "volume": int(vol) if isinstance(vol, int) else None,
            "solar_term_auto": auto_flag,
            "solar_term": resolved_term,
        }
    )


def build_user_config_sync_payload(
    config: UserConfig,
    *,
    changed_fields: list[str] | None = None,
) -> dict[str, object]:
    extras = _EXTRA_USER_DEVICE_CFG.get(config.user_id, {})
    auto_flag, resolved_term, pinned = resolve_user_solar_term_state(config.user_id)
    payload: dict[str, object] = {
        "scope": "device_level",
        "fields": list(changed_fields or []),
        "wake_word": config.wake_word,
        "skin_id": config.skin_id,
        "voice_id": config.voice_id,
        "dark_avoid": config.dark_avoid,
        "dark_dnd": config.dark_avoid,
        "vision_privacy": config.vision_privacy,
        "personality_tone": config.personality_tone,
        "empathy_ratio": config.empathy_ratio,
        "care_level": config.care_level,
        "dnd_start": config.dnd_start,
        "dnd_end": config.dnd_end,
        "solar_term_auto": auto_flag,
        "solar_term": resolved_term,
        "solar_term_pinned": pinned,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }
    if isinstance(extras.get("volume"), int):
        payload["volume"] = extras["volume"]
    return payload


async def get_or_create_config(user_id: str, db: AsyncSession) -> UserConfig:
    _ensure_sidecar_loaded(db)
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
    return ApiResponse(data=serialize_user_config_out(config))


@router.put("", response_model=ApiResponse[UserConfigOut])
async def update_config(
    payload: UserConfigUpdate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    config = await get_or_create_config(user.id, db)
    updated_fields = payload.model_dump(exclude_unset=True)
    if "dark_dnd" in updated_fields and "dark_avoid" not in updated_fields:
        updated_fields["dark_avoid"] = updated_fields["dark_dnd"]
    extras = _EXTRA_USER_DEVICE_CFG.setdefault(user.id, {})
    extra_dirty = False
    for field, value in updated_fields.items():
        if field == "volume":
            extras["volume"] = value
            extra_dirty = True
        elif field == "solar_term_auto":
            if value is not None:
                extras["solar_term_auto"] = bool(value)
                # 重新打开自动节气且未在同一请求里手动钉选特定节气时，清除旧的手动覆盖，回归真实日期
                if bool(value) and "solar_term" not in updated_fields:
                    extras.pop("solar_term", None)
                extra_dirty = True
        elif field == "solar_term":
            norm = normalize_solar_term_code(value)
            if norm:
                extras["solar_term"] = norm
            else:
                extras.pop("solar_term", None)
            extra_dirty = True
        elif field == "dark_dnd":
            if value is not None:
                config.dark_avoid = bool(value)
        elif hasattr(config, field):
            setattr(config, field, value)
    if extra_dirty:
        _persist_sidecar(db)
    await db.commit()
    await db.refresh(config)
    serialized = serialize_user_config_out(config)
    await app_gateway.send_to_user(
        user.id,
        "config.updated",
        {
            "user_id": user.id,
            "fields": list(updated_fields.keys()),
            "solar_term_auto": serialized.solar_term_auto,
            "solar_term": serialized.solar_term,
            "volume": serialized.volume,
            "updated_at": config.updated_at.isoformat() if config.updated_at else None,
        },
    )
    # 决策4：向绑定且在线的桌搭下发 command.config_sync；离线/未绑定不抛错、不阻塞
    try:
        rows = (
            await db.execute(
                select(Device)
                .join(UserDevice, UserDevice.device_id == Device.id)
                .where(UserDevice.user_id == user.id)
            )
        ).scalars().all()
        sync_payload = build_user_config_sync_payload(
            config,
            changed_fields=list(updated_fields.keys()),
        )
        for dev in rows:
            if device_gateway.is_online(dev.device_id):
                asyncio.create_task(
                    device_gateway.dispatch_control_cmd(
                        dev.device_id,
                        "command.config_sync",
                        dict(sync_payload),
                    )
                )
    except Exception:
        pass
    return ApiResponse(data=serialized)
