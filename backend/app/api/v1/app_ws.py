"""App 实时通道（``/api/v1/app/ws``）。

- 连接：``?token=<JWT>`` 或 ``Authorization: Bearer <JWT>``
- 下行事件：``app.ready`` / ``poke`` / ``config.updated`` / ``reminder.timeout``
- 上行事件：``poke``（payload.device_id 为硬件 device_id），转发为
  ``command.display {state: "poke"}`` 给设备网关。
"""

import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.core.security import decode_access_token
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Device, User, UserDevice
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway

logger = logging.getLogger(__name__)

router = APIRouter()


def _extract_token(websocket: WebSocket) -> str | None:
    # Browser WebSocket has no Authorization option. Keep the JWT out of access logs.
    protocols = websocket.scope.get("subprotocols", [])
    if len(protocols) == 2 and protocols[0] == "baize.app.v1":
        return protocols[1]
    token = websocket.query_params.get("token")
    if token:
        return token.strip()
    authorization = websocket.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


async def _resolve_user_id(token: str) -> str | None:
    try:
        payload = decode_access_token(token)
    except Exception:
        return None
    user_id = payload.get("sub")
    if not user_id:
        return None
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
    return user_id if user is not None else None


async def _handle_poke(user_id: str, payload: dict[str, Any]) -> None:
    """校验设备绑定后，把 App 戳一戳转发给桌搭；异常只记录，不断开连接。"""
    device_hw_id = str(payload.get("device_id") or "").strip()
    if not device_hw_id:
        logger.warning("poke 缺少 device_id：user_id=%s", user_id)
        return

    async with AsyncSessionLocal() as db:
        device = await db.scalar(select(Device).where(Device.device_id == device_hw_id))
        if device is None or device.deleted_at is not None:
            logger.warning("poke 设备不存在：user_id=%s device_id=%s", user_id, device_hw_id)
            return
        bound = await db.scalar(
            select(UserDevice.id).where(
                UserDevice.user_id == user_id,
                UserDevice.device_id == device.id,
            )
        )
        if bound is None:
            logger.warning("poke 设备未绑定当前用户：user_id=%s device_id=%s", user_id, device_hw_id)
            return

    sent = await device_gateway.send_command(device_hw_id, "command.display", {"state": "poke"})
    if not sent:
        logger.info("poke 目标设备离线：user_id=%s device_id=%s", user_id, device_hw_id)


async def _dispatch(user_id: str, message: dict[str, Any]) -> None:
    message_type = message.get("type")
    payload = message.get("payload") or {}
    if message_type == "poke":
        await _handle_poke(user_id, payload)
    else:
        logger.warning("未知 App 上行事件：user_id=%s type=%s", user_id, message_type)


@router.websocket("/ws")
async def app_ws(websocket: WebSocket):
    token = _extract_token(websocket)
    if not token:
        await websocket.close(code=4401, reason="missing token")
        return

    user_id = await _resolve_user_id(token)
    if user_id is None:
        await websocket.close(code=4401, reason="invalid token")
        return

    browser = "baize.app.v1" in websocket.scope.get("subprotocols", [])
    await websocket.accept(subprotocol="baize.app.v1" if browser else None)
    app_gateway.connect(user_id, websocket)
    logger.info("App 连接建立：user_id=%s", user_id)

    try:
        await websocket.send_json({"type": "app.ready", "payload": {"user_id": user_id}})
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("App 上行消息不是合法 JSON：user_id=%s", user_id)
                continue
            if not isinstance(message, dict):
                continue
            await _dispatch(user_id, message)
    except WebSocketDisconnect:
        logger.info("App 主动断开：user_id=%s", user_id)
    except Exception:
        logger.exception("App 连接异常：user_id=%s", user_id)
    finally:
        app_gateway.disconnect(user_id, websocket)
        logger.info("App 连接已清理：user_id=%s", user_id)
