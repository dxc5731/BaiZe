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
from typing import Any

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from sqlalchemy import select

from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Device, UserDevice
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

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
        await db.commit()
        return "ok"


async def _mark_offline(device_id: str) -> None:
    if device_gateway.is_online(device_id):
        return
    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is not None:
            device.online_status = "offline"
            await db.commit()


async def _handle_hello(device_id: str, payload: dict[str, Any]) -> None:
    fw = payload.get("firmware_version")
    logger.info("device.hello：device_id=%s firmware=%s", device_id, fw)
    if isinstance(fw, str) and fw.strip():
        async with AsyncSessionLocal() as db:
            device = await db.scalar(select(Device).where(Device.device_id == device_id))
            if device is not None and device.firmware_version != fw.strip()[:32]:
                device.firmware_version = fw.strip()[:32]
                await db.commit()
    # 骨架阶段：握手成功后下发一条待机展示指令，供模拟器验证下行与 ACK 通道
    await device_gateway.send_command(device_id, "command.display", {"state": "idle", "text": "白泽已连线"})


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
    device_gateway.record_sensor_event(device_id, payload)
    if payload.get("sensor") != "poke":
        return

    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_id))
        if device is None:
            return
        user_ids = (
            await db.execute(select(UserDevice.user_id).where(UserDevice.device_id == device.id))
        ).scalars().all()

    for user_id in dict.fromkeys(user_ids):
        await app_gateway.send_to_user(user_id, "poke", {"device_id": device_id})


async def _watch_message(device_id: str, message_type: str, payload: dict):
    from fastapi.encoders import jsonable_encoder

    from app.api.v1.wearables import submit
    from app.services.health.contract_v2 import HealthEnvelope
    from app.services.health.events import bound_owner, handle_action
    from app.services.health.schemas import WatchAction

    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).filter_by(device_id=device_id, deleted_at=None))
        if not device:
            raise HTTPException(403, "设备不存在")
        owner = await bound_owner(db, device)
        if message_type == "sensor.vitals_window":
            data = HealthEnvelope.model_validate({**payload, "device_id": device_id})
            result = await submit(db, owner, data)
            return jsonable_encoder(result.data)
        return await handle_action(
            db, owner, payload.get("event_id"), WatchAction.model_validate(payload)
        )


async def _dispatch(device_id: str, message: dict[str, Any]) -> dict | None:
    message_type = message.get("type")
    payload = message.get("payload") or {}
    if not isinstance(payload, dict):
        return {"type": "watch.error", "code": 422}
    if message_type in ("sensor.vitals_window", "watch.popup_action"):
        try:
            result = await _watch_message(device_id, message_type, payload)
            return {"type": "watch.ack", "message_id": message.get("message_id"), "payload": result}
        except (HTTPException, ValidationError, ValueError) as exc:
            return {
                "type": "watch.error",
                "code": getattr(exc, "status_code", 422),
                "message_id": message.get("message_id"),
            }
    command_id = message.get("command_id") or payload.get("command_id")

    if message_type == "device.hello":
        await _handle_hello(device_id, payload)
    elif message_type == "sensor.event":
        await _handle_sensor(device_id, payload)
    elif message_type == "transcription.text":
        await _handle_transcription(device_id, payload)
    elif message_type == "command_ack":
        if command_id:
            device_gateway.ack_command(device_id, str(command_id))
        else:
            logger.warning("command_ack 缺少 command_id：device_id=%s", device_id)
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
            response = await _dispatch(device_id, message)
            if response:
                await websocket.send_json(response)
    except WebSocketDisconnect:
        logger.info("设备主动断开：device_id=%s", device_id)
    except Exception:
        logger.exception("设备连接异常：device_id=%s", device_id)
    finally:
        device_gateway.unregister(device_id, websocket)
        with CancelScope(shield=True):
            await _mark_offline(device_id)
        logger.info("设备连接已清理：device_id=%s", device_id)
