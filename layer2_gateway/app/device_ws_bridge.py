"""Persistent Bidirectional WebSocket Bridge to Layer 3 ``/api/v1/device/ws`` (Round 8 Task 2.1).

核心职责：
1. 网关启动后（及新板端设备接入时）携带 ``device_id`` 与 ``device_key``（优先读取已领取的持久化设备密钥，开发态平滑回退 ``DEVICE_SERVICE_KEY``）
   常驻连接 L3 ``ws://127.0.0.1:8000/api/v1/device/ws``，内置心跳保活与断线自动重连，支持配对领钥后热切重连；
2. 下行实时转发：
   - ``command.config_sync``（App【洞天】改唤醒词/皮肤/节气/暗光勿扰/灵眸隐私/音量）：唤醒词经 ``pypinyin``（``ü->v``）转无声调拼音后即刻下发板端 ``baize.config_sync`` 写入 NVS；
   - ``command.display``：
     * ``state in {"poke", "stroke"}`` -> 即刻下发板端 ``baize.remote_interact`` 做出傲娇/顺毛动画与本地音效；
     * ``state == "reminder"`` -> 移交 ``ReminderManager`` 执行暗光免打扰分流与强提醒阶梯重试；
     * ``state == "star_light"`` -> 即刻下发板端 ``baize.star_light`` 播放六色飞星入宿动效；
   - ``command.voice``（App 远程点播/停止五音伴眠及渐弱时长）：归一化曲目编码后下发板端 ``baize.wuyin_ctrl``；
3. 上行实时透传：
   - 板端物理触发的 ``poke / stroke`` 事件经本常驻通道零建连开销直发 ``sensor.event`` 同步至手机 App 首页；
   - 提醒执行回执（``skipped_dark`` / ``delivered`` / ``acknowledged`` / ``timeout_pushed_app``）经本常驻通道回传 ``command_ack``。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import time
from typing import Any
from urllib.parse import urlencode

from app.healing_intent import normalize_wuyin_hyphen_code
from app.layer3_client import Layer3Client
from app.pinyin_utils import chinese_to_multinet_pinyin

logger = logging.getLogger("baize.l2.wsbridge")


def translate_l3_config_sync_to_board(payload: dict[str, Any]) -> dict[str, Any]:
    """将 L3 ``command.config_sync`` 载荷转换为板端 ``baize.config_sync`` 报文（含唤醒词 pypinyin ü->v 转换）。"""
    msg: dict[str, Any] = {"type": "baize.config_sync"}

    wake_cn = payload.get("wake_word")
    if isinstance(wake_cn, str) and wake_cn.strip():
        clean_cn = wake_cn.strip()
        try:
            py = chinese_to_multinet_pinyin(clean_cn)
            msg["wake_word"] = clean_cn
            msg["wake_word_cn"] = clean_cn
            msg["wake_word_pinyin"] = py
        except ValueError as exc:
            logger.warning("Skipped invalid wake_word %r in config_sync: %s", clean_cn, exc)

    skin_id = payload.get("skin_id")
    if isinstance(skin_id, str) and skin_id.strip():
        msg["skin_id"] = skin_id.strip()

    if isinstance(payload.get("solar_term"), str) and payload["solar_term"].strip():
        msg["solar_term"] = payload["solar_term"].strip()
    if isinstance(payload.get("solar_term_auto"), bool):
        msg["solar_term_auto"] = payload["solar_term_auto"]
    if isinstance(payload.get("solar_term_pinned"), bool):
        msg["solar_term_pinned"] = payload["solar_term_pinned"]

    dark_val = payload.get("dark_dnd")
    if not isinstance(dark_val, bool):
        dark_val = payload.get("dark_avoid")
    if isinstance(dark_val, bool):
        msg["dark_dnd"] = dark_val

    if isinstance(payload.get("vision_privacy"), bool):
        msg["vision_privacy"] = payload["vision_privacy"]

    vol = payload.get("volume")
    if isinstance(vol, (int, float)) and not isinstance(vol, bool):
        msg["volume"] = max(0, min(100, int(round(float(vol)))))

    return msg


def translate_l3_voice_cmd_to_wuyin_ctrl(payload: dict[str, Any]) -> dict[str, Any] | None:
    """将 L3 ``command.voice``（App 远程五音点播/停止）转换为板端 ``baize.wuyin_ctrl`` 报文。"""
    action = str(payload.get("action") or "").strip().lower()
    if action == "stop":
        return {"type": "baize.wuyin_ctrl", "action": "stop"}
    if action == "play":
        raw_track = payload.get("track_id") or payload.get("track_code")
        code = normalize_wuyin_hyphen_code(str(raw_track) if raw_track else None) or "wu-gong"
        fade_min = payload.get("fade_minutes")
        if not isinstance(fade_min, int) or fade_min <= 0:
            fade_min = 30
        msg: dict[str, Any] = {
            "type": "baize.wuyin_ctrl",
            "action": "play",
            "track_code": code,
            "fade_minutes": fade_min,
        }
        fade_sec_ovr = payload.get("fade_seconds_override")
        if isinstance(fade_sec_ovr, int) and fade_sec_ovr > 0:
            msg["fade_seconds_override"] = fade_sec_ovr
        vol = payload.get("volume")
        if isinstance(vol, (int, float)) and not isinstance(vol, bool):
            msg["volume"] = max(0, min(100, int(round(float(vol)))))
        return msg
    return None


class DeviceWsBridge:
    def __init__(
        self,
        *,
        l3_client: Layer3Client,
        get_device_conn: Callable[[str], Any],
        on_reminder_command: Callable[[str, str | None, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self._l3 = l3_client
        self._get_device_conn = get_device_conn
        self.on_reminder_command = on_reminder_command
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._sockets: dict[str, Any] = {}
        self._send_locks: dict[str, asyncio.Lock] = {}
        self._reconnect_events: dict[str, asyncio.Event] = {}
        self._cached_board_configs: dict[str, dict[str, Any]] = {}
        self._cached_voice_ids: dict[str, str] = {}
        self._stats: dict[str, dict[str, Any]] = {}
        self._running = False

    def set_reminder_handler(
        self,
        handler: Callable[[str, str | None, dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.on_reminder_command = handler

    def set_camera_handler(
        self,
        handler: Callable[[str, str | None, dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.on_camera_command = handler

    def set_config_sync_handler(
        self,
        handler: Callable[[str, dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.on_config_sync = handler

    def is_connected(self, device_id: str) -> bool:
        return device_id in self._sockets

    def get_cached_board_config(self, device_id: str) -> dict[str, Any] | None:
        cfg = self._cached_board_configs.get(device_id)
        return dict(cfg) if cfg is not None else None

    def update_cached_board_config(self, device_id: str, **updates: Any) -> None:
        if not device_id or (not self.is_connected(device_id) and device_id not in self._cached_board_configs):
            return
        cur = dict(self._cached_board_configs.get(device_id) or {"type": "baize.config_sync"})
        cur["type"] = "baize.config_sync"
        for k, v in updates.items():
            if v is not None:
                cur[k] = v
        self._cached_board_configs[device_id] = cur

    def get_cached_voice_id(self, device_id: str) -> str | None:
        return self._cached_voice_ids.get(device_id)

    def update_cached_voice_id(self, device_id: str, voice_id: str | None) -> None:
        if not device_id or not voice_id or not voice_id.strip():
            return
        if not self.is_connected(device_id) and device_id not in self._cached_voice_ids:
            return
        raw = voice_id.strip()
        self._cached_voice_ids[device_id] = "loli" if raw in {"default", "baize"} else raw

    def snapshot_debug(self, device_id: str | None = None) -> dict[str, Any]:
        if device_id:
            st = dict(self._stats.get(device_id) or {})
            st["connected"] = self.is_connected(device_id)
            return st
        return {
            did: {**st, "connected": self.is_connected(did)}
            for did, st in self._stats.items()
        }

    def ensure_device_bridge(self, device_id: str) -> None:
        if not self._running or not device_id or device_id == "unknown-esp32s3":
            return
        existing = self._tasks.get(device_id)
        if existing is not None and not existing.done():
            return
        self._send_locks.setdefault(device_id, asyncio.Lock())
        self._reconnect_events.setdefault(device_id, asyncio.Event())
        self._stats.setdefault(
            device_id,
            {
                "connect_count": 0,
                "downlink_count": 0,
                "uplink_count": 0,
                "last_command_type": None,
                "last_error": None,
            },
        )
        self._tasks[device_id] = asyncio.create_task(self._bridge_loop(device_id))

    async def start(self, initial_device_ids: list[str]) -> None:
        self._running = True
        for did in initial_device_ids:
            self.ensure_device_bridge(did)

    async def stop(self) -> None:
        self._running = False
        for ws in list(self._sockets.values()):
            try:
                await ws.close()
            except Exception:
                pass
        self._sockets.clear()
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()
        self._cached_board_configs.clear()
        self._cached_voice_ids.clear()

    async def reconnect_device(self, device_id: str) -> None:
        """配对领取新密钥后主动触发平滑重连 /api/v1/device/ws。"""
        self.ensure_device_bridge(device_id)
        ev = self._reconnect_events.get(device_id)
        if ev is not None:
            ev.set()
        ws = self._sockets.get(device_id)
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass

    async def _send_ws_json(self, device_id: str, message: dict[str, Any]) -> bool:
        ws = self._sockets.get(device_id)
        if ws is None:
            return False
        lock = self._send_locks.setdefault(device_id, asyncio.Lock())
        try:
            raw = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
            async with lock:
                await ws.send(raw)
            st = self._stats.get(device_id)
            if st is not None:
                st["uplink_count"] = int(st.get("uplink_count") or 0) + 1
            return True
        except Exception as exc:
            logger.warning("[%s] Send uplink to L3 /device/ws failed: %s", device_id, exc)
            return False

    async def send_sensor_event(self, device_id: str, sensor: str) -> bool:
        """优先通过常驻 /api/v1/device/ws 发送 poke/stroke 互动事件；若恰逢重连瞬间则回退单次投递。"""
        ok = await self._send_ws_json(
            device_id,
            {"type": "sensor.event", "payload": {"sensor": sensor, "valid": True}},
        )
        if ok:
            return True
        return await self._l3.forward_device_ws_sensor_event(device_id=device_id, sensor=sensor)

    async def send_live_telemetry_event(self, device_id: str, telemetry: dict[str, Any]) -> bool:
        """通过常驻 /api/v1/device/ws 推送轻量级实时温湿度/心率/血氧/光照遥测，使在线 App 灵境与识人卷实时跳动。"""
        return await self._send_ws_json(
            device_id,
            {"type": "sensor.event", "payload": {"sensor": "telemetry", "valid": True, **telemetry}},
        )

    async def send_command_ack(
        self,
        device_id: str,
        command_id: str | None,
        *,
        reminder_id: str | None = None,
        status: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        payload: dict[str, Any] = {}
        if command_id:
            payload["command_id"] = command_id
        if reminder_id:
            payload["reminder_id"] = reminder_id
        if status:
            payload["status"] = status
        if extra:
            payload.update(extra)

        msg: dict[str, Any] = {"type": "command_ack", "payload": payload}
        if command_id:
            msg["command_id"] = command_id

        # 若恰逢重连窗口，最多等待 2.5s 让常驻 WS 建连后再回传关键提醒回执
        for _ in range(10):
            if await self._send_ws_json(device_id, msg):
                return True
            if not status:
                break
            await asyncio.sleep(0.25)
        return False

    async def handle_l3_downlink_message(self, device_id: str, message: dict[str, Any]) -> None:
        """解析并路由一条来自 L3 ``/api/v1/device/ws`` 的下行指令。"""
        cmd_type = str(message.get("type") or "").strip()
        cmd_id = message.get("command_id")
        cmd_id_str = str(cmd_id) if cmd_id else None
        payload = message.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        st = self._stats.setdefault(device_id, {})
        st["downlink_count"] = int(st.get("downlink_count") or 0) + 1
        st["last_command_type"] = cmd_type
        st["last_downlink_ts"] = time.time()

        conn = self._get_device_conn(device_id)

        if cmd_type == "command.config_sync":
            board_cfg = translate_l3_config_sync_to_board(payload)
            self._cached_board_configs[device_id] = dict(board_cfg)
            v_id = payload.get("voice_id")
            if isinstance(v_id, str) and v_id.strip():
                norm_vid = "loli" if v_id.strip() in {"default", "baize"} else v_id.strip()
                self._cached_voice_ids[device_id] = norm_vid
            if conn is not None:
                if isinstance(board_cfg.get("vision_privacy"), bool):
                    conn.vision_privacy = bool(board_cfg["vision_privacy"])
                if isinstance(v_id, str) and v_id.strip():
                    conn.voice_id = "loli" if v_id.strip() in {"default", "baize"} else v_id.strip()
                if len(board_cfg) > 1:
                    await conn.send_json_safe(board_cfg)
                    logger.info("[%s] Synced L3 config_sync to board: %s", device_id, board_cfg)
            cb_cfg = getattr(self, "on_config_sync", None)
            if cb_cfg is not None:
                asyncio.create_task(cb_cfg(device_id, payload))
            if cmd_id_str:
                await self.send_command_ack(device_id, cmd_id_str)
            return

        if cmd_type == "command.camera":
            cb_cam = getattr(self, "on_camera_command", None)
            if cb_cam is not None:
                asyncio.create_task(cb_cam(device_id, cmd_id_str, payload))
            elif cmd_id_str:
                await self.send_command_ack(device_id, cmd_id_str)
            return

        if cmd_type == "command.voice":
            wuyin_msg = translate_l3_voice_cmd_to_wuyin_ctrl(payload)
            if conn is not None:
                if wuyin_msg is not None:
                    if isinstance(wuyin_msg.get("volume"), int):
                        await conn.send_json_safe(
                            {"type": "baize.config_sync", "volume": wuyin_msg["volume"]}
                        )
                    ctrl_clean = {k: v for k, v in wuyin_msg.items() if k != "volume"}
                    await conn.send_json_safe(ctrl_clean)
                    logger.info("[%s] Forwarded App remote Wuyin command.voice -> %s", device_id, ctrl_clean)
            if cmd_id_str:
                await self.send_command_ack(device_id, cmd_id_str)
            return

        if cmd_type == "command.display":
            disp_state = str(payload.get("state") or "").strip().lower()

            if disp_state in {"poke", "stroke"}:
                if conn is not None:
                    await conn.send_json_safe(
                        {
                            "type": "baize.remote_interact",
                            "action": disp_state,
                            "expression": "proud" if disp_state == "poke" else "happy",
                        }
                    )
                    logger.info("[%s] Forwarded App %s interaction to board!", device_id, disp_state)
                if cmd_id_str:
                    await self.send_command_ack(device_id, cmd_id_str)
                return

            if disp_state == "reminder":
                # 先回传轻量线路送达确认（不带业务 status，保持 L3 Reminder.status='sent'），
                # 终态回执（skipped_dark / delivered / acknowledged / timeout_pushed_app）由 ReminderManager 异步回传！
                if cmd_id_str:
                    await self.send_command_ack(device_id, cmd_id_str)
                if self.on_reminder_command is not None:
                    await self.on_reminder_command(device_id, cmd_id_str, payload)
                return

            if disp_state == "star_light":
                star_obj = payload.get("star") if isinstance(payload.get("star"), dict) else payload
                star_msg = {
                    "type": "baize.star_light",
                    "four_symbol": star_obj.get("four_symbol"),
                    "star_host": star_obj.get("star_host"),
                    "color": star_obj.get("color"),
                    "title": star_obj.get("title"),
                }
                if conn is not None:
                    conn.last_star_light = dict(star_msg)
                    await conn.send_json_safe(star_msg)
                if cmd_id_str:
                    await self.send_command_ack(device_id, cmd_id_str)
                return

            # 其他通用展示状态（如握手后的 idle）
            if cmd_id_str:
                await self.send_command_ack(device_id, cmd_id_str)
            return

        if cmd_type in {"command.watch_popup", "watch.ack", "watch.error"}:
            if conn is not None:
                await conn.send_json_safe(msg)
            if cmd_type == "command.watch_popup" and cmd_id_str and conn is None:
                await self.send_command_ack(device_id, cmd_id_str)
            return

        # command.light 等其他指令平稳确认
        if cmd_type == "command.light" and conn is not None:
            await conn.send_json_safe(msg)
        if cmd_id_str:
            await self.send_command_ack(device_id, cmd_id_str)

    async def _bridge_loop(self, device_id: str) -> None:
        try:
            import websockets
        except ImportError:
            logger.error("websockets package missing; DeviceWsBridge disabled")
            return

        backoff = 1.0
        reconnect_ev = self._reconnect_events.setdefault(device_id, asyncio.Event())

        while self._running:
            reconnect_ev.clear()
            ws_base = self._l3.base_url.replace("https://", "wss://").replace("http://", "ws://")
            dkey = self._l3.get_device_key(device_id)
            qs = urlencode({"device_id": device_id, "device_key": dkey})
            ws_url = f"{ws_base}/api/v1/device/ws?{qs}"

            try:
                async with websockets.connect(
                    ws_url,
                    open_timeout=3.0,
                    close_timeout=1.5,
                    ping_interval=20.0,
                    ping_timeout=20.0,
                ) as ws:
                    self._sockets[device_id] = ws
                    backoff = 1.0
                    st = self._stats.setdefault(device_id, {})
                    st["connect_count"] = int(st.get("connect_count") or 0) + 1
                    st["last_connected_ts"] = time.time()
                    st["last_error"] = None

                    logger.info("[%s] Connected persistent L3 /api/v1/device/ws bridge!", device_id)
                    await self._send_ws_json(
                        device_id,
                        {
                            "type": "device.hello",
                            "payload": {"firmware_version": "0.8.0-baize-s3"},
                        },
                    )

                    async for raw in ws:
                        if not self._running or reconnect_ev.is_set():
                            break
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="replace")
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(msg, dict):
                            await self.handle_l3_downlink_message(device_id, msg)

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                st = self._stats.setdefault(device_id, {})
                st["last_error"] = str(exc)
                logger.debug("[%s] L3 /device/ws bridge disconnected (%s); retrying in %.1fs", device_id, exc, backoff)
            finally:
                self._sockets.pop(device_id, None)

            if not self._running:
                break
            if reconnect_ev.is_set():
                await asyncio.sleep(0.05)
                continue
            try:
                await asyncio.wait_for(reconnect_ev.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                backoff = min(5.0, backoff * 1.6)
