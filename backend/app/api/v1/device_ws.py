# BaiZe Watch Mode wiring v1
"""桌搭设备 WSS 网关（P0-4）。

- 连接：``/api/v1/device/ws?device_id=...&device_key=...``（或 ``X-Device-Key`` 头）
- 上行：``device.hello`` / ``sensor.event`` / ``transcription.text`` / ``command_ack``
- 下行：``command.display`` / ``command.voice`` / ``command.light``，必带 command_id 与 expires_at
- 连接映射与 pending 指令状态由 :class:`DeviceGatewayService` 维护；本模块只负责收发与协议解析。
"""

import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select, update

from app.api.v1.configs import build_user_config_sync_payload, get_or_create_config
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Device, Reminder, UserDevice
from app.api.v1.gateway import persist_ws_sensor_telemetry
from app.api.v1.interventions import handle_ws_watch_popup_action
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.services.reminder_scheduler import REMINDER_COMMAND_MAP

logger = logging.getLogger(__name__)

router = APIRouter()

DEFAULT_DEVICE_KEY = "dev-device-key-change-me"


def _hash_device_key(device_key: str) -> str:
    return hashlib.sha256(device_key.encode("utf-8")).hexdigest()


def _device_key_matches(device: Device, device_key: str) -> bool:
    """设备级密钥优先；未配置时回退 DEVICE_SERVICE_KEY（仅本地开发）。"""
    if device.device_key_hash:
        return hmac.compare_digest(_hash_device_key(device_key), device.device_key_hash)

    expected_key = os.getenv("DEVICE_SERVICE_KEY", DEFAULT_DEVICE_KEY)
    if not expected_key:
        return False
    return hmac.compare_digest(device_key, expected_key)


async def _authenticate(device_id: str, device_key: str) -> str:
    """校验设备密钥与绑定关系；通过后置为 online。

    返回 ``ok`` / ``not_found`` / ``unauthorized`` / ``unbound``。
    """
    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is None:
            return "not_found"
        if not _device_key_matches(device, device_key):
            return "unauthorized"

        bound = await db.scalar(
            select(UserDevice.id).where(UserDevice.device_id == device.id).limit(1)
        )
        if bound is None:
            return "unbound"

        device.online_status = "online"
        bound_uids = list(
            (await db.execute(select(UserDevice.user_id).where(UserDevice.device_id == device.id))).scalars().all()
        )
        await db.commit()
    for uid in dict.fromkeys(bound_uids):
        try:
            await app_gateway.send_to_user(
                uid,
                "device_status",
                {"device_id": device_id, "online_status": "online"},
            )
        except Exception:
            pass
    return "ok"


async def _mark_offline(device_id: str) -> None:
    if device_gateway.is_online(device_id):
        return
    bound_uids: list[str] = []
    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is not None:
            device.online_status = "offline"
            bound_uids = list(
                (await db.execute(select(UserDevice.user_id).where(UserDevice.device_id == device.id))).scalars().all()
            )
            await db.commit()
    for uid in dict.fromkeys(bound_uids):
        try:
            await app_gateway.send_to_user(
                uid,
                "device_status",
                {"device_id": device_id, "online_status": "offline"},
            )
        except Exception:
            pass


async def _handle_hello(device_id: str, payload: dict[str, Any]) -> None:
    fw_ver = str(payload.get("firmware_version") or "").strip()
    logger.info("device.hello：device_id=%s firmware=%s", device_id, fw_ver or None)
    # 1. 握手成功后下发待机展示指令，保持既有模拟器/单测兼容
    await device_gateway.send_command(device_id, "command.display", {"state": "idle", "text": "白泽已连线"})

    # 2. 断线重连自动补推设备默认主理人最新配置（command.config_sync）
    sync_payload: dict[str, object] | None = None
    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is not None:
            if fw_ver and device.firmware_version != fw_ver:
                device.firmware_version = fw_ver
                await db.commit()
            target_uid = (device.default_user_id or "").strip()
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
            if target_uid:
                config = await get_or_create_config(target_uid, db)
                sync_payload = build_user_config_sync_payload(
                    config,
                    changed_fields=["hello_sync"],
                )
    if sync_payload is not None:
        await device_gateway.send_command(device_id, "command.config_sync", sync_payload)


_VALID_REMINDER_ACK_STATUSES = frozenset(
    {"acknowledged", "delivered", "skipped_dark", "timeout_pushed_app"}
)


async def _handle_command_ack(
    device_id: str,
    command_id: str | None,
    payload: dict[str, Any],
) -> None:
    if command_id:
        device_gateway.ack_command(device_id, str(command_id))
    elif not payload.get("reminder_id"):
        logger.warning("command_ack 缺少 command_id：device_id=%s", device_id)

    reminder_id = str(payload.get("reminder_id") or "").strip()
    if not reminder_id and command_id:
        reminder_id = REMINDER_COMMAND_MAP.get(str(command_id), "")

    raw_status = str(payload.get("status") or "").strip().lower()
    if raw_status == "completed":
        raw_status = "acknowledged"
    if not reminder_id or raw_status not in _VALID_REMINDER_ACK_STATUSES:
        return

    if command_id:
        REMINDER_COMMAND_MAP.pop(str(command_id), None)

    timeout_push_target: tuple[str, dict[str, str]] | None = None
    async with AsyncSessionLocal() as db:
        reminder = await db.get(Reminder, reminder_id)
        if reminder is None or reminder.deleted_at is not None:
            logger.warning("command_ack 关联提醒不存在：reminder_id=%s", reminder_id)
            return
        if reminder.status in {"acknowledged", "cancelled"}:
            return
        device_pk = await db.scalar(select(Device.id).where(Device.device_id == device_id, Device.deleted_at.is_(None)))
        if device_pk is None or reminder.device_id != device_pk:
            return
        trig = reminder.trigger_time
        aware = trig if trig.tzinfo else trig.replace(tzinfo=timezone.utc)
        if aware > datetime.now(timezone.utc):
            return  # Receipt from a previous occurrence after snooze.
        result = await db.execute(update(Reminder).where(
            Reminder.id == reminder_id, Reminder.status == reminder.status,
            Reminder.trigger_time == trig, Reminder.deleted_at.is_(None),
        ).values(status=raw_status).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            return
        await db.commit()
        reminder_owner_uid = reminder.user_id
        if raw_status == "timeout_pushed_app":
            trig = (
                reminder.trigger_time
                if reminder.trigger_time.tzinfo
                else reminder.trigger_time.replace(tzinfo=timezone.utc)
            )
            timeout_push_target = (
                reminder.user_id,
                {
                    "reminder_id": reminder.id,
                    "text": reminder.text,
                    "trigger_time": trig.isoformat(),
                },
            )

    logger.info(
        "提醒硬件执行回执已落库：device_id=%s reminder_id=%s status=%s",
        device_id,
        reminder_id,
        raw_status,
    )
    if timeout_push_target is not None:
        uid, push_payload = timeout_push_target
        await app_gateway.send_to_user(uid, "reminder.timeout", push_payload)
    try:
        await app_gateway.send_to_user(
            reminder_owner_uid,
            "reminder.updated",
            {"reminder_id": reminder_id, "status": raw_status, "device_id": device_id},
        )
    except Exception:
        pass


async def _handle_transcription(device_id: str, payload: dict[str, Any]) -> None:
    text = str(payload.get("text") or "").strip()
    logger.info("transcription.text：device_id=%s len=%s", device_id, len(text))
    if not text:
        return
    # 占位回复：WF1 接入后改为真实流式回复
    await device_gateway.send_command(
        device_id, "command.voice", {"text": "已收到转写，对话工作流接入后将在此播报回复。"}
    )


async def _handle_sensor(device_id: str, payload: dict[str, Any]) -> None:
    logger.info("sensor.event：device_id=%s payload=%s", device_id, payload)
    sensor_type = str(payload.get("sensor") or "").strip()
    if sensor_type == "telemetry":
        async with AsyncSessionLocal() as db:
            device = await db.scalar(select(Device).where(Device.device_id == device_id))
            if device is None:
                return
            user_ids = list(
                (await db.execute(select(UserDevice.user_id).where(UserDevice.device_id == device.id))).scalars().all()
            )
        live_payload = {
            "device_id": device_id,
            "online_status": "online",
            "temperature_c": payload.get("temperature_c"),
            "humidity_pct": payload.get("humidity_pct"),
            "heart_rate_bpm": payload.get("heart_rate_bpm"),
            "spo2_pct": payload.get("spo2_pct"),
            "ambient_lux": payload.get("ambient_lux"),
            "is_dark_env": payload.get("is_dark_env"),
        }
        for uid in dict.fromkeys(user_ids):
            try:
                await app_gateway.send_to_user(uid, "device_status", live_payload)
            except Exception:
                pass
        return

    if sensor_type not in {"poke", "stroke"}:
        try:
            await persist_ws_sensor_telemetry(device_id, payload)
        except Exception:
            logger.exception("sensor.event 遥测持久化跳过：device_id=%s", device_id)
        return

    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is None:
            return
        user_ids = (
            await db.execute(select(UserDevice.user_id).where(UserDevice.device_id == device.id))
        ).scalars().all()

    event_payload = {"device_id": device_id, "action": sensor_type}
    for user_id in dict.fromkeys(user_ids):
        if sensor_type == "poke":
            await app_gateway.send_to_user(user_id, "poke", event_payload)
        else:
            await app_gateway.send_to_user(user_id, "device.interaction", event_payload)
            await app_gateway.send_to_user(user_id, "stroke", event_payload)


async def _dispatch(device_id: str, message: dict[str, Any], websocket: WebSocket | None = None) -> None:
    message_type = message.get("type")
    payload = message.get("payload") or {}
    command_id = message.get("command_id") or payload.get("command_id")

    if message_type == "device.hello":
        await _handle_hello(device_id, payload)
    elif message_type == "sensor.event":
        await _handle_sensor(device_id, payload)
    elif message_type == "transcription.text":
        await _handle_transcription(device_id, payload)
    elif message_type in {"command_ack", "reminder.ack"}:
        await _handle_command_ack(device_id, str(command_id) if command_id else None, payload)
    elif message_type == "watch.popup_action":
        reply = await handle_ws_watch_popup_action(device_id, message)
        if websocket is not None:
            await websocket.send_text(json.dumps(reply, ensure_ascii=False))
    else:
        logger.warning("未知上行消息类型：device_id=%s type=%s", device_id, message_type)


@router.websocket("/ws")
async def desk_device_ws(websocket: WebSocket):
    device_id = websocket.query_params.get("device_id")
    device_key = websocket.query_params.get("device_key") or websocket.headers.get("x-device-key")

    if not device_id or not device_key:
        await websocket.close(code=4401, reason="missing device_id or device_key")
        return

    auth_state = await _authenticate(device_id, device_key)
    if auth_state == "not_found":
        await websocket.close(code=4403, reason="device not found")
        return
    if auth_state == "unauthorized":
        await websocket.close(code=4401, reason="invalid device_key")
        return
    if auth_state == "unbound":
        await websocket.close(code=4403, reason="device not bound")
        return

    await websocket.accept()
    device_gateway.register(device_id, websocket)
    logger.info("设备连接建立：device_id=%s", device_id)

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("上行消息不是合法 JSON：device_id=%s", device_id)
                continue
            if not isinstance(message, dict):
                continue
            await _dispatch(device_id, message, websocket)
    except WebSocketDisconnect:
        logger.info("设备主动断开：device_id=%s", device_id)
    except Exception:
        logger.exception("设备连接异常：device_id=%s", device_id)
    finally:
        device_gateway.unregister(device_id, websocket)
        await _mark_offline(device_id)
        logger.info("设备连接已清理：device_id=%s", device_id)
