"""桌搭下行发送能力（进程内单例，不依赖 FastAPI 路由）。

供 WebSocket 网关、提醒调度器、App 戳一戳、配置同步等复用。
连接映射与 pending 指令状态都收敛在这里；WebSocket 协议保持兼容：
``{type, command_id, expires_at, payload}``，并追加可选 ``priority`` 字段。
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # 仅类型标注，运行时不引入 FastAPI 依赖
    from fastapi import WebSocket

logger = logging.getLogger(__name__)

COMMAND_TYPES = frozenset(
    {"command.display", "command.voice", "command.light", "command.config_sync", "command.watch_popup"}
)
DEFAULT_TTL_SECONDS = 30


class DeviceGatewayService:
    def __init__(self) -> None:
        self._connections: dict[str, "WebSocket"] = {}
        # device_id -> {command_id: expires_at}
        self._pending: dict[str, dict[str, datetime]] = {}
        # device_id -> 最新微环境传感快照（temperature_c / humidity_pct / light_lux / updated_at）
        self._sensor_snapshots: dict[str, dict[str, Any]] = {}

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

    def health_domain(self, device_id: str) -> bool:
        ws = self._connections.get(device_id)
        return bool(ws and (ws.query_params.get("is_demo") == "true" or device_id.startswith("baize-demo-esp32-")))

    # ---- 传感快照缓存（供 WF4 / 灵境等读取最新微环境） -------------

    def record_sensor_event(self, device_id: str, payload: dict[str, Any]) -> None:
        """从桌搭 sensor.event 提取并缓存最新微环境读数（仅保留有效数值）。"""
        if not device_id or not isinstance(payload, dict):
            return
        if payload.get("valid") is False:
            return
        snap = self._sensor_snapshots.setdefault(device_id, {})
        updated = False

        def _as_float(val: Any) -> float | None:
            try:
                f = float(val)
                return f if f == f else None
            except (TypeError, ValueError):
                return None

        sensor = str(payload.get("sensor") or "").strip().lower()
        value = _as_float(payload.get("value"))
        if sensor in {"temperature", "temp", "temperature_c"} and value is not None:
            snap["temperature_c"] = value
            updated = True
        elif sensor in {"humidity", "humidity_pct", "rh"} and value is not None:
            snap["humidity_pct"] = value
            updated = True
        elif sensor in {"light", "lux", "light_lux"} and value is not None:
            snap["light_lux"] = value
            updated = True

        for key, target in (
            ("temperature_c", "temperature_c"),
            ("temperature", "temperature_c"),
            ("humidity_pct", "humidity_pct"),
            ("humidity", "humidity_pct"),
            ("light_lux", "light_lux"),
        ):
            if key in payload:
                parsed = _as_float(payload.get(key))
                if parsed is not None:
                    snap[target] = parsed
                    updated = True

        if updated:
            snap["updated_at"] = self._now()

    def get_sensor_snapshot(self, device_id: str, *, max_age_seconds: int = 3600) -> dict[str, Any]:
        """获取设备最近一次有效微环境读数；超时则返回空字典。"""
        snap = self._sensor_snapshots.get(device_id)
        if not snap:
            return {}
        updated_at = snap.get("updated_at")
        if isinstance(updated_at, datetime) and (self._now() - updated_at).total_seconds() > max_age_seconds:
            return {}
        return {k: v for k, v in snap.items() if k in {"temperature_c", "humidity_pct", "light_lux"}}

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
        priority: str = "normal",
    ) -> bool:
        sent, _ = await self.send_command_with_id(
            device_id, command_type, payload, ttl_seconds, priority
        )
        return sent

    async def dispatch_control_cmd(
        self,
        device_id: str | None,
        command_type: str,
        payload: dict[str, Any],
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        priority: str = "normal",
    ) -> bool:
        """WF1 ``control_cmd`` 下发入口：离线/未知设备仅记录，不抛错、不阻塞 SSE。"""
        if not device_id:
            logger.info("control_cmd 缺少目标设备，已跳过：type=%s", command_type)
            return False
        try:
            sent, _ = await self.send_command_with_id(
                device_id, command_type, payload, ttl_seconds, priority
            )
        except Exception:
            logger.exception(
                "control_cmd 下发失败：device_id=%s type=%s", device_id, command_type
            )
            return False
        if not sent:
            logger.info(
                "control_cmd 目标设备离线或已断开：device_id=%s type=%s priority=%s",
                device_id,
                command_type,
                priority,
            )
        return sent

    async def send_command_with_id(
        self,
        device_id: str,
        command_type: str,
        payload: dict[str, Any],
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        priority: str = "normal",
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
            # 契约加法字段：旧设备忽略未知字段即可，不影响既有协议解析
            "priority": priority,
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
