"""桌搭下行发送能力（进程内单例，不依赖 FastAPI 路由）。

供 WebSocket 网关、提醒调度器、App 戳一戳、配置同步等复用。
连接映射与 pending 指令状态都收敛在这里；WebSocket 协议字段保持不变：
``{type, command_id, expires_at, payload}``。
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # 仅类型标注，运行时不引入 FastAPI 依赖
    from fastapi import WebSocket

logger = logging.getLogger(__name__)

COMMAND_TYPES = frozenset({"command.display", "command.voice", "command.light"})
DEFAULT_TTL_SECONDS = 30


class DeviceGatewayService:
    def __init__(self) -> None:
        self._connections: dict[str, "WebSocket"] = {}
        # device_id -> {command_id: expires_at}
        self._pending: dict[str, dict[str, datetime]] = {}

    # ---- 连接管理 -------------------------------------------------

    def register(self, device_id: str, websocket: "WebSocket") -> None:
        self._connections[device_id] = websocket

    def unregister(self, device_id: str, websocket: "WebSocket | None" = None) -> None:
        current = self._connections.get(device_id)
        if websocket is not None and current is not websocket:
            return
        self._connections.pop(device_id, None)
        self._pending.pop(device_id, None)

    def is_online(self, device_id: str) -> bool:
        return device_id in self._connections

    # ---- 下行发送 -------------------------------------------------

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    def _prune_expired(self, device_id: str) -> None:
        pending = self._pending.get(device_id)
        if not pending:
            return
        now = self._now()
        for command_id, expires_at in list(pending.items()):
            if expires_at <= now:
                pending.pop(command_id, None)

    def pending_command_count(self, device_id: str) -> int:
        self._prune_expired(device_id)
        return len(self._pending.get(device_id, {}))

    async def send_command(
        self,
        device_id: str,
        command_type: str,
        payload: dict[str, Any],
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> bool:
        sent, _ = await self.send_command_with_id(device_id, command_type, payload, ttl_seconds)
        return sent

    async def send_command_with_id(
        self,
        device_id: str,
        command_type: str,
        payload: dict[str, Any],
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> tuple[bool, str | None]:
        """下发指令并返回 (是否发出, command_id)；设备离线返回 (False, None)。"""
        if command_type not in COMMAND_TYPES:
            raise ValueError(f"unsupported command type: {command_type}")

        websocket = self._connections.get(device_id)
        if websocket is None:
            return False, None

        self._prune_expired(device_id)
        command_id = str(uuid.uuid4())
        expires_at = self._now() + timedelta(seconds=ttl_seconds)
        self._pending.setdefault(device_id, {})[command_id] = expires_at

        message = {
            "type": command_type,
            "command_id": command_id,
            "expires_at": expires_at.isoformat(),
            "payload": payload,
        }
        try:
            await websocket.send_json(message)
            logger.info("下发指令：device_id=%s type=%s command_id=%s", device_id, command_type, command_id)
            return True, command_id
        except Exception:
            logger.exception("下发指令失败，清理连接：device_id=%s", device_id)
            self.unregister(device_id, websocket)
            return False, None

    # ---- 回执 -----------------------------------------------------

    def ack_command(self, device_id: str, command_id: str) -> bool:
        """标记 command_id 已送达；未知或过期返回 False。"""
        pending = self._pending.get(device_id)
        if not pending or command_id not in pending:
            logger.warning("收到未知或已清理的 command_ack：device_id=%s command_id=%s", device_id, command_id)
            return False

        expires_at = pending.pop(command_id)
        if expires_at <= self._now():
            logger.info("过期指令被确认，视为丢弃：device_id=%s command_id=%s", device_id, command_id)
            return False

        logger.info("指令已送达：device_id=%s command_id=%s", device_id, command_id)
        return True


device_gateway = DeviceGatewayService()
