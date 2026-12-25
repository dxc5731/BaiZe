"""App 实时通道连接管理与推送（进程内单例，不依赖 FastAPI 路由）。

同一用户允许多端连接；事件契约固定为：
``app.ready`` / ``poke`` / ``config.updated`` / ``reminder.timeout``。
"""

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # 仅类型标注，运行时不引入 FastAPI 依赖
    from fastapi import WebSocket

logger = logging.getLogger(__name__)


class AppGatewayService:
    def __init__(self) -> None:
        # user_id -> websocket 集合
        self._connections: dict[str, set["WebSocket"]] = {}

    def connect(self, user_id: str, websocket: "WebSocket") -> None:
        self._connections.setdefault(user_id, set()).add(websocket)

    def disconnect(self, user_id: str, websocket: "WebSocket") -> None:
        connections = self._connections.get(user_id)
        if connections is None:
            return
        connections.discard(websocket)
        if not connections:
            self._connections.pop(user_id, None)

    def online_connection_count(self, user_id: str) -> int:
        return len(self._connections.get(user_id, ()))

    async def send_to_user(self, user_id: str, event: str, payload: dict[str, Any]) -> int:
        """向用户所有在线 App 连接推送事件，返回成功送达的连接数。"""
        connections = list(self._connections.get(user_id, ()))
        if not connections:
            return 0

        message = {"type": event, "payload": payload}
        delivered = 0
        failed: list["WebSocket"] = []
        for websocket in connections:
            if event == "watch.popup" and (websocket.query_params.get("is_demo") == "true") != bool(payload.get("is_demo")):
                continue
            try:
                await websocket.send_json(message)
                delivered += 1
            except Exception:
                logger.warning("App 推送失败，准备清理连接：user_id=%s event=%s", user_id, event)
                failed.append(websocket)

        for websocket in failed:
            self.disconnect(user_id, websocket)
        return delivered


app_gateway = AppGatewayService()
