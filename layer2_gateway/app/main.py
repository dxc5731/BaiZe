# BaiZe Watch Mode wiring v1
"""BaiZe Layer 2 Real-Time Full-Duplex Voice & Multimodal Gateway (Round 3).

全链路闭环职责：
1. L1 (ESP32-S3) <-> L2 (/ws/baize)：16kHz 60ms 裸 Opus 全双工收发与 <5ms 随时打断穿透；
2. 本地离线 SenseVoice-Small INT8 ONNX（ThreadPoolExecutor max_workers=2, intra_op_num_threads=2）：
   中文转写 + 副语言情绪（normal/sigh/sob/laugh）与语速（slow/normal/fast）提取，拦截底噪幻觉；
3. 对接 L3 ``POST /api/v1/gateway/sessions/chat`` SSE 流：
   首句 6~10 字遇标点即刻切分并发 TTS 预合成，跨分句维持同一 60ms 单调时钟连续推流（target_rms=3600 护栏）；
4. 下行控制语义转发（5s turn_id 幂等去重）与口头改唤醒词 pypinyin（ü->v）无声调拼音热更新；
5. 会话静默超时自动闭合协程及 ``/debug/close-session`` 端点调用 L3 ``/api/v1/gateway/sessions/close``。
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import time
import uuid
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
import numpy as np
from pydantic import BaseModel

from app.biometric_auth import (
    ERES2NET_FILENAME,
    biometric_engine,
    decode_audio_bytes_to_pcm16_16k,
)
from app.config import settings
from app.watch_mode_service import WatchModeService, valid_board_token
from app.device_ws_bridge import DeviceWsBridge
from app.healing_intent import (
    build_acupoint_card_msg,
    build_wuyin_ctrl_from_effect,
    detect_acupoint_in_reply_text,
    detect_oral_wuyin_intent,
    normalize_wuyin_hyphen_code,
    pick_explicit_wuyin_track,
)
from app.layer3_client import (
    Layer3ClientError,
    SpeakerIdentity,
    identity_resolver,
    layer3_client,
    pick_local_fallback_fortune,
)
from app.opus_codec import (
    BP2_TYPE_JPEG,
    BP2_TYPE_OPUS,
    OpusFrameDecoder,
    OpusFrameEncoder,
    pack_bp2_opus,
    unpack_bp2_frame,
)
from app.oral_reminder import has_create_reminder_effect, parse_oral_reminder_intent
from app.pairing_manager import PairingManager
from app.pinyin_utils import (
    TurnCommandDeduplicator,
    chinese_to_multinet_pinyin,
    detect_oral_wake_word_rename,
    normalize_wuyin_track,
)
from app.reminder_manager import ReminderManager
from app.screen_mirror import MIRROR_UDP_PORT_DEFAULT, ScreenMirrorHub
from app.stars_sync import build_stars_sync_message, build_time_sync_message
from app.sensevoice_asr import (
    SenseVoiceResult,
    format_user_subtitle,
    sensevoice_engine,
    should_discard_cold_short_noise_fragment,
)
from app.telemetry_manager import DeviceTelemetryTracker
from app.tts_responder import (
    StreamingSentenceSplitter,
    detect_oral_voice_switch_intent,
    ensure_fallback_greeting_wav,
    ensure_fallback_short_wav,
    resolve_voice_profile,
    synthesize_greeting_pcm16,
    synthesize_sentence_pcm16,
    tts_rate_for_expression,
)
from app.vad_tracker import UplinkTurnTracker, VadTurnStats, save_pcm16_wav
from app.vision_pipeline import (
    CapturedVisionFrame,
    DeviceVisionTracker,
    VisionSettlement,
    compute_vision_gray_thumb,
    detect_oral_vision_privacy_intent,
    should_send_vision_to_llm,
    should_trigger_hd_capture,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("baize.l2.gateway")

_SILENT_PROMPT_TEXT = "我在呢，想聊什么慢慢跟我说就好。"
_SILENT_COMFORT_OFFLINE_TEXT = "唔，手挺暖和的，蹭蹭你。"
_L3_OFFLINE_FALLBACK_TEXT = "我刚刚和星图服务断了一下，不过还在桌边陪着你呢。"
_NONVERBAL_CUE_TEXT = {
    "sigh": "（轻叹了一口气）",
    "sob": "（声音有些哽咽）",
    "laugh": "（开心地笑了起来）",
}


class DeviceConnection:
    def __init__(
        self,
        websocket: WebSocket,
        device_id: str,
        client_id: str,
        *,
        pace_realtime: bool = True,
    ) -> None:
        self.websocket = websocket
        self.device_id = device_id
        self.client_id = client_id
        self.pace_realtime = pace_realtime
        self.session_id = f"gw-{uuid.uuid4().hex[:12]}"
        self.connected_at = time.time()
        self.send_lock = asyncio.Lock()
        self.decoder = OpusFrameDecoder(settings.sample_rate)
        self.vad = UplinkTurnTracker(
            sample_rate=settings.sample_rate,
            frame_duration_ms=settings.frame_duration_ms,
        )
        self.listening_active = False
        self.turn_task: asyncio.Task[None] | None = None
        self.turn_seq = 0
        self.watch = WatchModeService(
            self, layer3_client, transcribe=sensevoice_engine.transcribe, sample_rate=settings.sample_rate,
            authenticated=valid_board_token(getattr(websocket, "headers", {}).get("authorization")),
            sync_stars=self.sync_watch_stars,
        )
        self.aborted_count = 0

        # L3 会话、灵眸隐私、认主与高清望诊续接状态
        self.l3_session_id: str | None = None
        self.active_user_id: str | None = settings.default_owner_user_id
        self.active_is_guest: bool = False
        self.vision_privacy: bool = True
        self.pending_hd_context: dict[str, Any] | None = None
        self.last_dialogue_mono: float = 0.0
        self.voice_id: str = "loli"
        self.last_expression: str = "calm"
        self.turn_in_session: int = 0
        self.text_only_turns_since_last_vision: int = 0
        self.last_llm_vision_gray_thumb: np.ndarray | None = None
        self.last_llm_face_bbox: tuple[float, float, float, float] | None = None
        self.last_assistant_spoke_mono: float = 0.0
        self.last_assistant_text: str = ""
        self.telemetry_snapshot: dict[str, Any] = {}
        self.telemetry = DeviceTelemetryTracker(device_id=device_id)
        self.cmd_dedup = TurnCommandDeduplicator(ttl_sec=settings.control_dedup_ttl_sec)
        self.last_turn_metrics: dict[str, Any] = {}
        self.last_fortune: dict[str, Any] | None = None
        self.last_star_light: dict[str, Any] | None = None
        self.supports_watch_face: bool = False
        self.forwarded_ws_events: list[dict[str, Any]] = []
        self.vision = DeviceVisionTracker(
            device_id,
            debug_dir=settings.debug_vision_dir,
            debug_capture_enabled=settings.debug_capture_enabled,
            on_t0_frame=self._on_t0_frame,
            on_hd_frame=self._on_hd_frame,
        )

    def _on_t0_frame(self, frame: CapturedVisionFrame) -> None:
        if self.vision_privacy:
            biometric_engine.schedule_t0_face_extraction(
                self.device_id,
                frame.turn_seq,
                frame.jpeg_bytes,
            )

    def _on_hd_frame(self, frame: CapturedVisionFrame) -> None:
        ctx = self.pending_hd_context
        if ctx is None or not self.vision_privacy or self.listening_active:
            return
        age_sec = time.monotonic() - float(ctx.get("requested_at") or 0.0)
        if age_sec > 25.0:
            self.pending_hd_context = None
            return
        self.pending_hd_context = None
        self.cancel_active_turn("hd_capture_followup_start")
        self.turn_seq += 1
        logger.info(
            "[%s] Received 640x480 HD diagnosis frame (%d B) -> launching automatic hd_capture follow-up turn #%d",
            self.device_id,
            len(frame.jpeg_bytes),
            self.turn_seq,
        )
        self.turn_task = asyncio.create_task(
            _execute_dialogue_turn(
                self,
                self.turn_seq,
                pace_realtime=self.pace_realtime,
                hd_followup_frame=frame,
                hd_followup_ctx=ctx,
            )
        )

    @property
    def is_speaking(self) -> bool:
        return bool(self.turn_task is not None and not self.turn_task.done())

    def touch_dialogue_activity(self) -> None:
        self.last_dialogue_mono = time.monotonic()

    async def sync_watch_stars(self) -> None:
        if self.supports_watch_face:
            await _push_stars_sync(self, reason="watch_scope")

    async def send_json_safe(self, payload: dict[str, Any]) -> bool:
        try:
            text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            async with self.send_lock:
                await self.websocket.send_text(text)
            return True
        except Exception as exc:
            logger.warning("[%s] send_json failed: %s", self.device_id, exc)
            return False

    async def send_bytes_safe(self, data: bytes) -> bool:
        try:
            async with self.send_lock:
                await self.websocket.send_bytes(data)
            return True
        except Exception as exc:
            logger.warning("[%s] send_bytes failed: %s", self.device_id, exc)
            return False

    def cancel_active_turn(self, reason: str) -> bool:
        """<5ms 内同时取消正在请求的 L3 HTTP SSE 流与本地分句 TTS 推流队列，确保零串音。"""
        if self.turn_task is not None and not self.turn_task.done():
            t0 = time.perf_counter()
            self.turn_task.cancel()
            self.turn_task = None
            self.aborted_count += 1
            logger.info(
                "[%s] Cancelled active L3 SSE + TTS pipeline in %.2fms! reason=%s (total_aborts=%d)",
                self.device_id,
                (time.perf_counter() - t0) * 1000.0,
                reason,
                self.aborted_count,
            )
            return True
        self.turn_task = None
        return False


active_devices: dict[str, DeviceConnection] = {}
_idle_sweeper_task: asyncio.Task[None] | None = None


async def _stream_reminder_utterance(
    conn: DeviceConnection,
    *,
    subtitle: str,
    pcm: np.ndarray,
    source_tag: str,
    protect_playback: bool = False,
) -> int:
    conn.turn_seq += 1
    return await _stream_single_pcm_utterance(
        conn,
        turn_id=conn.turn_seq,
        subtitle=subtitle,
        pcm=pcm,
        source_tag=source_tag,
        pace_realtime=conn.pace_realtime,
        protect_playback=protect_playback,
    )


async def _on_device_paired(
    device_id: str,
    claimed_key: str | None,
    claim_status: str,
) -> None:
    if claimed_key:
        await device_ws_bridge.reconnect_device(device_id)
    try:
        await biometric_engine.sync_device_gallery(device_id)
    except Exception as exc:
        logger.warning("[%s] Post-pairing gallery sync deferred: %s", device_id, exc)


device_ws_bridge = DeviceWsBridge(
    l3_client=layer3_client,
    get_device_conn=lambda did: active_devices.get(did),
)
reminder_manager = ReminderManager(
    get_device_conn=lambda did: active_devices.get(did),
    stream_tts_utterance=_stream_reminder_utterance,
    send_l3_command_ack=device_ws_bridge.send_command_ack,
)
async def _dispatch_watch_reminder(device_id, command_id, payload):
    conn = active_devices.get(device_id)
    if conn is not None and await conn.watch.on_reminder_command(payload):
        return
    await reminder_manager.handle_incoming_reminder(device_id, command_id, payload)


async def _handle_l3_config_sync_biometric(device_id: str, payload: dict[str, Any]) -> None:
    fields = payload.get("fields")
    if payload.get("biometric_updated") or (isinstance(fields, list) and "biometric_samples" in fields):
        try:
            await biometric_engine.sync_device_gallery(device_id)
            logger.info("[%s] Hot-reloaded biometric gallery after App sample update", device_id)
        except Exception as exc:
            logger.warning("[%s] Biometric gallery hot-reload skipped: %s", device_id, exc)


async def _handle_l3_camera_snapshot_command(
    device_id: str,
    command_id: str | None,
    payload: dict[str, Any],
) -> None:
    conn = active_devices.get(device_id)
    snap_url: str | None = None
    if conn is not None and conn.vision_privacy and not conn.active_is_guest:
        baseline = conn.vision.total_frames_received
        hd_flag = bool(payload.get("hd", False))
        await conn.send_json_safe(
            {
                "type": "baize.camera_cmd",
                "action": "capture_hd" if hd_flag else "capture_test",
                "hd": hd_flag,
                "delay_ms": int(payload.get("delay_ms") or 200),
            }
        )
        fresh = await conn.vision.wait_for_fresh_frame(baseline_count=baseline, timeout_sec=3.2)
        chosen = fresh or conn.vision.last_any_frame
        if chosen is not None and chosen.jpeg_bytes:
            target_uid = str(payload.get("user_id") or conn.active_user_id or settings.default_owner_user_id)
            try:
                snap_url = await layer3_client.upload_attachment(
                    device_id=device_id,
                    file_bytes=chosen.jpeg_bytes,
                    filename=f"snapshot_{int(time.time())}.jpg",
                    content_type="image/jpeg",
                    kind="image",
                    user_id=target_uid,
                    is_guest=False,
                )
                logger.info("[%s] Uploaded live camera snapshot to L3: %s", device_id, snap_url)
            except Exception as exc:
                logger.warning("[%s] Upload live camera snapshot failed: %s", device_id, exc)
    if command_id:
        await device_ws_bridge.send_command_ack(
            device_id,
            command_id,
            status="completed" if snap_url else "no_frame",
            extra={"snapshot_url": snap_url} if snap_url else None,
        )


device_ws_bridge.set_reminder_handler(_dispatch_watch_reminder)
device_ws_bridge.set_config_sync_handler(_handle_l3_config_sync_biometric)
device_ws_bridge.set_camera_handler(_handle_l3_camera_snapshot_command)
pairing_manager = PairingManager(
    l3_client=layer3_client,
    get_device_conn=lambda did: active_devices.get(did),
    on_paired_callback=_on_device_paired,
)

# Demo Round: KEY3 on-demand PC screen mirror hub (UDP :8766 receiver + /ws/screen-viewer audience)
_MIRROR_RUNTIME_DIR = Path(__file__).resolve().parents[2] / ".runtime"
screen_mirror_hub = ScreenMirrorHub(
    udp_port=int(os.getenv("BAIZE_MIRROR_UDP_PORT", str(MIRROR_UDP_PORT_DEFAULT))),
    capture_dir=_MIRROR_RUNTIME_DIR,
    grace_sec=float(os.getenv("BAIZE_MIRROR_GRACE_SEC", "3.0")),
)
_last_board_demo_stats: dict[str, Any] = {}
_last_stars_sync: dict[str, Any] = {}


async def _push_stars_sync(conn: "DeviceConnection", *, reason: str) -> dict[str, Any]:
    """查询 L3 主人真实星宿列表 -> 下发 baize.stars_sync（L3 不可达时降级为六色示例星）。"""
    real: list[dict[str, Any]] = []
    scope = conn.watch.star_scope()
    _, (uid, guest, locked) = scope
    source = "l2_offline_demo"
    if not guest and not locked:
        try:
            real = await layer3_client.get_gateway_stars(device_id=conn.device_id, user_id=uid, limit=40)
            source = "l3"
        except Exception as exc:
            logger.warning("[%s] stars_sync L3 query degraded: %s", conn.device_id, exc)
    if scope != conn.watch.star_scope():
        return build_stars_sync_message([], source="l2_offline_demo")
    msg = build_stars_sync_message(real, source=source)
    msg["titles_verified"] = source == "l3"
    _last_stars_sync.clear()
    _last_stars_sync.update({**msg, "reason": reason, "device_id": conn.device_id, "ts": time.time()})
    await conn.send_json_safe(msg)
    logger.info(
        "[%s] Pushed baize.stars_sync (reason=%s): real=%d demo=%d total=%d",
        conn.device_id,
        reason,
        msg["real_count"],
        msg["demo_count"],
        msg["total"],
    )
    return msg


async def _persist_telemetry_bg(conn: DeviceConnection, record: dict[str, Any]) -> None:
    """后台异步将锁定完成的祥云探脉读数、4-7-8 同频呼吸平复数据或节流微环境快照上报 L3 /api/v1/gateway/telemetry。"""
    override_ident = identity_resolver.get_device_override(conn.device_id)
    if override_ident is not None:
        is_guest = override_ident.is_guest
        target_uid = None if is_guest else (override_ident.user_id or settings.default_owner_user_id)
    else:
        is_guest = conn.active_is_guest
        target_uid = None if is_guest else (conn.active_user_id or settings.default_owner_user_id)
    try:
        res = await layer3_client.post_telemetry(
            device_id=conn.device_id,
            payload=record,
            user_id=target_uid,
            is_guest=is_guest,
        )
        logger.info(
            "[%s] Persisted telemetry (%s) to L3: saved=%s id=%s",
            conn.device_id,
            record.get("record_type") or record.get("event_type"),
            res.get("saved"),
            res.get("telemetry_id"),
        )
    except Exception as exc:
        logger.warning("[%s] Telemetry persistence skipped: %s", conn.device_id, exc)


async def _close_device_l3_session(
    conn: DeviceConnection,
    *,
    reason: str = "idle_timeout",
) -> dict[str, Any]:
    """闭合当前设备对应的 L3 活跃硬件会话；只要 WF2 返回 archived==True 及 star 对象，立即向在线板端推送 baize.star_light！"""
    sid = conn.l3_session_id
    override_ident = identity_resolver.get_device_override(conn.device_id)
    if override_ident is not None:
        is_guest = override_ident.is_guest
        uid = None if is_guest else (override_ident.user_id or conn.active_user_id)
    else:
        uid = conn.active_user_id
        is_guest = conn.active_is_guest
    conn.l3_session_id = None
    conn.last_dialogue_mono = 0.0
    conn.turn_in_session = 0
    conn.text_only_turns_since_last_vision = 0
    conn.last_llm_vision_gray_thumb = None
    conn.last_llm_face_bbox = None

    result = await layer3_client.close_session(
        device_id=conn.device_id,
        session_id=sid,
        user_id=uid,
        is_guest=is_guest,
        reason=reason,
    )
    star = result.get("star")
    if result.get("archived") and isinstance(star, dict):
        star_payload = {
            "four_symbol": star.get("four_symbol"),
            "star_host": star.get("star_host"),
            "color": star.get("color"),
            "title": star.get("title"),
        }
        star_msg = {
            "type": "baize.star_light",
            **star_payload,
        }
        conn.last_star_light = dict(star_msg)
        await conn.send_json_safe(star_msg)
        await conn.send_json_safe(
            {
                "type": "baize.ui_state",
                "state": "idle",
                "expression": "calm",
                "star_light": star_payload,
            }
        )
        # Demo Round: refresh the wrist watch star dial with the newly archived real L3 star
        if getattr(conn, "supports_watch_face", False):
            asyncio.create_task(_push_stars_sync(conn, reason="wf2_archived"))
        logger.info(
            "[%s] Dispatched baize.star_light: symbol=%s host=%s color=%s title=%r",
            conn.device_id,
            star_payload["four_symbol"],
            star_payload["star_host"],
            star_payload["color"],
            star_payload["title"],
        )
    return result


async def _idle_session_sweeper_loop() -> None:
    """后台静默超时巡检协程：设备对话静默达阈值后自动调用 L3 /gateway/sessions/close。"""
    while True:
        await asyncio.sleep(10.0)
        now = time.monotonic()
        for conn in list(active_devices.values()):
            if (
                conn.l3_session_id
                and conn.last_dialogue_mono > 0
                and not conn.listening_active
                and not conn.is_speaking
                and (now - conn.last_dialogue_mono) >= settings.session_idle_close_sec
            ):
                try:
                    res = await _close_device_l3_session(conn, reason="idle_timeout")
                    logger.info(
                        "[%s] Auto-closed idle L3 session: archived=%s star_id=%s",
                        conn.device_id,
                        res.get("archived"),
                        res.get("star_id"),
                    )
                except Exception as exc:
                    logger.warning("[%s] Auto-close L3 session skipped: %s", conn.device_id, exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _idle_sweeper_task
    fb = await ensure_fallback_greeting_wav()
    fb_short = await ensure_fallback_short_wav()
    try:
        if (settings.sensevoice_model_dir / "model.int8.onnx").is_file():
            await sensevoice_engine.warmup()
    except Exception as exc:
        logger.warning("SenseVoice warmup deferred: %s", exc)

    try:
        if (settings.eres2net_model_dir / ERES2NET_FILENAME).is_file():
            await biometric_engine.warmup()
            gal = await biometric_engine.sync_device_gallery(settings.default_device_id)
            backup_dir = settings.debug_last_uplink_wav.parent.parent / ".runtime" / "owner_biometrics"
            b_face = backup_dir / "owner_face.jpg"
            b_voice = backup_dir / "owner_voice.wav"
            if settings.debug_capture_enabled and gal.get("cold_start_mode") and (b_face.is_file() or b_voice.is_file()):
                await debug_enroll_owner(
                    EnrollOwnerDebugRequest(
                        device_id=settings.default_device_id,
                        wav_path=str(b_voice) if b_voice.is_file() else None,
                        image_path=str(b_face) if b_face.is_file() else None,
                        allow_partial=True,
                    )
                )
    except Exception as exc:
        logger.warning("Biometric warmup / initial gallery sync deferred: %s", exc)

    _idle_sweeper_task = asyncio.create_task(_idle_session_sweeper_loop())
    await screen_mirror_hub.start()
    if os.getenv("BAIZE_L2_DISABLE_WS_BRIDGE") != "1":
        await device_ws_bridge.start([settings.default_device_id])
    logger.info(
        "BaiZe L2 Gateway v0.8.0 ready on %s:%d (/ws/baize) | L3=%s | fallback=%s/%s",
        settings.host,
        settings.port,
        settings.l3_base_url,
        fb.name,
        fb_short.name,
    )
    try:
        yield
    finally:
        if _idle_sweeper_task is not None:
            _idle_sweeper_task.cancel()
            _idle_sweeper_task = None
        await pairing_manager.stop_all()
        await screen_mirror_hub.stop()
        await device_ws_bridge.stop()
        for conn in list(active_devices.values()):
            conn.cancel_active_turn("server_shutdown")
        active_devices.clear()
        await layer3_client.aclose()


app = FastAPI(title="BaiZe Layer 2 Voice & Multimodal Gateway", version="0.8.0", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "baize-layer2-gateway",
        "version": "0.8.0",
        "l3_base_url": settings.l3_base_url,
        "l3_ws_bridge": device_ws_bridge.snapshot_debug(),
        "reminders": reminder_manager.snapshot_debug(),
        "sensevoice": {
            "loaded": sensevoice_engine.is_loaded,
            "max_workers": sensevoice_engine.max_workers,
            "intra_op_num_threads": sensevoice_engine.intra_op_num_threads,
            "model_dir": str(settings.sensevoice_model_dir),
        },
        "biometric": {
            "loaded": biometric_engine.models_loaded,
            "max_workers": biometric_engine.max_workers,
            "intra_op_num_threads": biometric_engine.intra_op_num_threads,
            "default_gallery": biometric_engine.get_gallery_summary(settings.default_device_id),
        },
        "audio": {
            "format": "opus",
            "sample_rate": settings.sample_rate,
            "channels": settings.channels,
            "frame_duration_ms": settings.frame_duration_ms,
        },
        "connected_devices": [
            {
                "device_id": c.device_id,
                "session_id": c.session_id,
                "l3_session_id": c.l3_session_id,
                "active_user_id": c.active_user_id,
                "active_is_guest": c.active_is_guest,
                "vision_privacy": c.vision_privacy,
                "vision_frames_received": c.vision.total_frames_received,
                "listening": c.listening_active,
                "speaking": c.is_speaking,
                "turn_seq": c.turn_seq,
                "aborted_count": c.aborted_count,
                "last_expression": c.last_expression,
                "telemetry": c.telemetry.snapshot_debug(),
                "last_fortune": c.last_fortune,
                "last_star_light": c.last_star_light,
                "last_turn_metrics": c.last_turn_metrics,
            }
            for c in active_devices.values()
        ],
    }


@app.get("/debug/telemetry")
async def debug_telemetry(device_id: str | None = None) -> dict[str, Any]:
    """返回在线设备最新微环境、三合一光感、祥云探脉、QMI8658 六轴 IMU、TF 卡审计与触屏/摇签交互状态。"""
    if device_id:
        conn = active_devices.get(device_id)
        return {
            "ok": True,
            "connected": conn is not None,
            "device_id": device_id,
            "telemetry": conn.telemetry.snapshot_debug() if conn is not None else None,
            "last_fortune": conn.last_fortune if conn is not None else None,
            "forwarded_ws_events": list(conn.forwarded_ws_events) if conn is not None else [],
            "device_context_preview": (
                conn.telemetry.build_device_context(vision_privacy=conn.vision_privacy)
                if conn is not None
                else None
            ),
        }
    return {
        "ok": True,
        "devices": {
            dev_id: {
                "telemetry": conn.telemetry.snapshot_debug(),
                "last_fortune": conn.last_fortune,
                "forwarded_ws_events": list(conn.forwarded_ws_events),
                "device_context_preview": conn.telemetry.build_device_context(
                    vision_privacy=conn.vision_privacy
                ),
            }
            for dev_id, conn in active_devices.items()
        },
    }


class ConfigSyncDebugRequest(BaseModel):
    wake_word_cn: str | None = None
    wake_word_pinyin: str | None = None
    volume: int | None = None
    vision_privacy: bool | None = None
    dark_avoid: bool | None = None
    dark_dnd: bool | None = None
    skin_id: str | None = None
    solar_term: str | None = None
    solar_term_auto: bool | None = None


@app.post("/debug/config-sync")
async def debug_push_config_sync(req: ConfigSyncDebugRequest) -> dict[str, Any]:
    msg: dict[str, Any] = {"type": "baize.config_sync"}
    if req.wake_word_cn:
        cn = req.wake_word_cn.strip()
        py = (req.wake_word_pinyin or "").strip() or chinese_to_multinet_pinyin(cn)
        msg["wake_word_cn"] = cn
        msg["wake_word_pinyin"] = py
    elif req.wake_word_pinyin:
        msg["wake_word_pinyin"] = req.wake_word_pinyin.strip()
        msg["wake_word_cn"] = req.wake_word_pinyin.strip()

    if req.volume is not None:
        msg["volume"] = req.volume
    if req.vision_privacy is not None:
        msg["vision_privacy"] = req.vision_privacy
    dark_val = req.dark_dnd if req.dark_dnd is not None else req.dark_avoid
    if dark_val is not None:
        msg["dark_avoid"] = dark_val
        msg["dark_dnd"] = dark_val
    if req.skin_id is not None:
        msg["skin_id"] = req.skin_id
    if req.solar_term is not None:
        msg["solar_term"] = req.solar_term
    if req.solar_term_auto is not None:
        msg["solar_term_auto"] = req.solar_term_auto

    pushed = []
    for dev_id, conn in list(active_devices.items()):
        if req.vision_privacy is not None:
            conn.vision_privacy = bool(req.vision_privacy)
            if not conn.vision_privacy:
                conn.pending_hd_context = None
        if await conn.send_json_safe(msg):
            pushed.append(dev_id)
    return {"ok": True, "pushed_devices": pushed, "payload": msg}


class InjectEventDebugRequest(BaseModel):
    event: str
    device_id: str | None = None
    sub_type: str | None = None
    skin_id: str | None = None
    solar_term: str | None = None
    solar_term_auto: bool | None = None
    track: str | None = None
    track_code: str | None = None
    bypass_cooldown: bool = True
    cycles: int | None = None
    speed_scale: int | None = None
    sim_before_bpm: int | None = None
    sim_after_bpm: int | None = None
    sim_spo2: int | None = None
    fade_minutes: int | None = None
    fade_seconds_override: int | None = None
    code: str | None = None
    name: str | None = None
    location_tip: str | None = None
    duration_sec: int | None = None
    four_symbol: str | None = None
    star_host: str | None = None
    color: str | None = None
    title: str | None = None
    dark: bool | None = None
    enter_sleep_now: bool | None = None
    pair_code: str | None = None
    phase: Literal["down", "move", "up", "cancel"] | None = None
    # Demo Round: watch-face / mirror HIL parameters
    x: int | None = None
    y: int | None = None
    index: int | None = None
    duration_ms: int | None = None
    amp_g: float | None = None
    freq_hz: float | None = None
    map: int | None = None
    mode: int | None = None
    bpm: int | None = None
    spo2: int | None = None
    epoch_ms: int | None = None


@app.post("/debug/inject-event")
async def debug_inject_event(req: InjectEventDebugRequest, request: Request) -> dict[str, Any]:
    """向在线 ESP32-S3 实板注入 ``baize.debug_inject`` 调试事件，驱动真机触控、体感、呼吸、五音、穴位、飞星与软复位闭环。"""
    if req.event.strip() in {"watch_lock", "watch_unlock", "watch_pointer"}:
        if not valid_board_token(request.headers.get("authorization")):
            raise HTTPException(401, "需要手表设备口令")
        if not req.device_id or req.device_id not in active_devices:
            raise HTTPException(404, "目标设备未连接")
    if req.event.strip() == "time_sync":
        ts_sec = (req.epoch_ms / 1000.0) if req.epoch_ms is not None else None
        sync_msg = build_time_sync_message(ts_sec)
        targets = (
            [active_devices[req.device_id]]
            if (req.device_id and req.device_id in active_devices)
            else list(active_devices.values())
        )
        pushed = []
        for conn in targets:
            if await conn.send_json_safe(sync_msg):
                pushed.append(conn.device_id)
        return {"ok": True, "pushed_devices": pushed, "payload": sync_msg}
    msg: dict[str, Any] = {
        "type": "baize.debug_inject",
        "event": req.event.strip(),
        "bypass_cooldown": bool(req.bypass_cooldown),
    }
    for key in (
        "sub_type",
        "skin_id",
        "solar_term",
        "solar_term_auto",
        "track",
        "track_code",
        "cycles",
        "speed_scale",
        "sim_before_bpm",
        "sim_after_bpm",
        "sim_spo2",
        "fade_minutes",
        "fade_seconds_override",
        "code",
        "name",
        "location_tip",
        "duration_sec",
        "four_symbol",
        "star_host",
        "color",
        "title",
        "dark",
        "enter_sleep_now",
        "pair_code",
        "phase",
        "x",
        "y",
        "index",
        "duration_ms",
        "amp_g",
        "freq_hz",
        "map",
        "mode",
        "bpm",
        "spo2",
    ):
        val = getattr(req, key)
        if val is not None:
            msg[key] = val

    targets = (
        [active_devices[req.device_id]]
        if (req.device_id and req.device_id in active_devices)
        else list(active_devices.values())
    )
    pushed = []
    for conn in targets:
        if await conn.send_json_safe(msg):
            pushed.append(conn.device_id)
    return {"ok": True, "pushed_devices": pushed, "payload": msg}


class CameraCmdDebugRequest(BaseModel):
    action: str = "capture_test"  # capture_test | capture_hd | set_privacy | set_orientation
    device_id: str | None = None
    hd: bool = False
    delay_ms: int = 1200
    vision_privacy: bool | None = None
    hmirror: bool | None = None
    vflip: bool | None = None


@app.post("/debug/camera-cmd")
async def debug_camera_cmd(req: CameraCmdDebugRequest) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "type": "baize.camera_cmd",
        "action": req.action,
        "hd": req.hd,
        "delay_ms": req.delay_ms,
    }
    if req.vision_privacy is not None:
        msg["vision_privacy"] = req.vision_privacy
    if req.hmirror is not None:
        msg["hmirror"] = req.hmirror
    if req.vflip is not None:
        msg["vflip"] = req.vflip

    targets = (
        [active_devices[req.device_id]]
        if (req.device_id and req.device_id in active_devices)
        else list(active_devices.values())
    )
    pushed = []
    for conn in targets:
        if req.action == "set_privacy" and req.vision_privacy is not None:
            conn.vision_privacy = bool(req.vision_privacy)
            if not conn.vision_privacy:
                conn.pending_hd_context = None
        if await conn.send_json_safe(msg):
            pushed.append(conn.device_id)
    return {"ok": True, "pushed_devices": pushed, "payload": msg}


class RefreshRecognitionBaseRequest(BaseModel):
    device_id: str = settings.default_device_id


@app.post("/debug/refresh-recognition-base")
async def debug_refresh_recognition_base(
    req: RefreshRecognitionBaseRequest = RefreshRecognitionBaseRequest(),
) -> dict[str, Any]:
    summary = await biometric_engine.sync_device_gallery(req.device_id)
    return {"ok": True, "gallery": summary}


class EnrollOwnerDebugRequest(BaseModel):
    device_id: str = settings.default_device_id
    user_id: str | None = None
    wav_path: str | None = None
    image_path: str | None = None
    require_face: bool = True
    require_voice: bool = True
    allow_partial: bool = True


@app.post("/debug/enroll-owner")
async def debug_enroll_owner(
    req: EnrollOwnerDebugRequest = EnrollOwnerDebugRequest(),
) -> dict[str, Any]:
    """一键读取实板有效上行语音与正脸图（自动回溯缓存的有效人像/人声，防平放桌面天花板废帧覆盖），校验后绑定主人底库。"""
    primary_wav = Path(req.wav_path) if req.wav_path else settings.debug_last_uplink_wav
    valid_wav_cache = settings.debug_last_uplink_wav.parent / "debug_last_valid_voice.wav"
    wav_candidates: list[Path] = []
    for p in (primary_wav, valid_wav_cache):
        if p.is_file() and p not in wav_candidates:
            wav_candidates.append(p)

    primary_img = Path(req.image_path) if req.image_path else (settings.debug_vision_dir / "last_t0.jpg")
    img_candidates: list[Path] = []
    default_img_fallbacks = (
        [primary_img]
        if (req.image_path and Path(req.image_path) != (settings.debug_vision_dir / "last_t0.jpg"))
        else [
            primary_img,
            settings.debug_vision_dir / "last_t1.jpg",
            settings.debug_vision_dir / "last_t2.jpg",
            settings.debug_vision_dir / "last_valid_face.jpg",
            settings.debug_vision_dir / "last_hd.jpg",
        ]
    )
    for p in default_img_fallbacks:
        if p.is_file() and p not in img_candidates:
            img_candidates.append(p)

    face_url: str | None = None
    voice_url: str | None = None
    face_meta: dict[str, Any] = {"enrolled": False}
    voice_meta: dict[str, Any] = {"enrolled": False}

    target_uid = (req.user_id or "").strip() or None
    if target_uid is None:
        summary_pre = await biometric_engine.sync_device_gallery(req.device_id)
        target_uid = summary_pre.get("primary_user_id") or settings.default_owner_user_id

    # 1. 在候选图像中择优挑选清晰度与置信度最高的正脸帧
    best_face_bytes: bytes | None = None
    best_face_file: Path | None = None
    best_face_obs = None
    best_face_rank = -1.0
    for cand_img in img_candidates:
        try:
            c_bytes = cand_img.read_bytes()
            obs = await biometric_engine.extract_face(c_bytes)
            if obs.detected and obs.embedding is not None:
                rank = float(obs.det_score) * 100.0 + min(50.0, float(obs.sharpness) * 0.08) + (20.0 if obs.is_frontal_pose else 0.0)
                if rank > best_face_rank:
                    best_face_rank = rank
                    best_face_bytes = c_bytes
                    best_face_file = cand_img
                    best_face_obs = obs
        except Exception as exc:
            logger.warning("Candidate face check failed on %s: %s", cand_img, exc)

    backup_dir = settings.debug_last_uplink_wav.parent.parent / ".runtime" / "owner_biometrics"
    if best_face_bytes is not None and best_face_obs is not None and best_face_file is not None:
        try:
            (settings.debug_vision_dir / "last_valid_face.jpg").write_bytes(best_face_bytes)
            backup_dir.mkdir(parents=True, exist_ok=True)
            (backup_dir / "owner_face.jpg").write_bytes(best_face_bytes)
        except Exception:
            pass
        face_url = await layer3_client.upload_attachment(
            device_id=req.device_id,
            file_bytes=best_face_bytes,
            filename="owner_face_t0.jpg",
            content_type="image/jpeg",
            kind="image",
            user_id=target_uid,
            is_guest=False,
        )
        face_meta = {
            "enrolled": True,
            "source_file": str(best_face_file),
            "url": face_url,
            "det_score": best_face_obs.det_score,
            "face_min_side_px": best_face_obs.face_min_side_px,
            "sharpness": best_face_obs.sharpness,
            "is_frontal_pose": best_face_obs.is_frontal_pose,
        }
    elif req.require_face and not req.allow_partial:
        raise HTTPException(
            status_code=422,
            detail="InsightFace 未在最近抓拍帧与缓存帧中检出清晰人脸，请拿起开发板让镜头正对脸部唤醒说一句话",
        )

    # 2. 在候选录音中择优挑选有效人声最充足的录音
    best_wav_bytes: bytes | None = None
    best_wav_file: Path | None = None
    best_voice_obs = None
    last_voiced_sec = 0.0
    for cand_wav in wav_candidates:
        try:
            w_bytes = cand_wav.read_bytes()
            pcm16 = decode_audio_bytes_to_pcm16_16k(w_bytes)
            v_obs = await biometric_engine.extract_voice(pcm16, 16000)
            last_voiced_sec = max(last_voiced_sec, v_obs.voiced_duration_sec)
            if v_obs.valid and v_obs.embedding is not None:
                if best_voice_obs is None or v_obs.voiced_duration_sec > best_voice_obs.voiced_duration_sec:
                    best_wav_bytes = w_bytes
                    best_wav_file = cand_wav
                    best_voice_obs = v_obs
        except Exception as exc:
            logger.warning("Candidate voice check failed on %s: %s", cand_wav, exc)

    if best_wav_bytes is not None and best_voice_obs is not None and best_wav_file is not None:
        try:
            backup_dir.mkdir(parents=True, exist_ok=True)
            (backup_dir / "owner_voice.wav").write_bytes(best_wav_bytes)
        except Exception:
            pass
        voice_url = await layer3_client.upload_attachment(
            device_id=req.device_id,
            file_bytes=best_wav_bytes,
            filename="owner_voiceprint.wav",
            content_type="audio/wav",
            kind="voice",
            user_id=target_uid,
            is_guest=False,
        )
        voice_meta = {
            "enrolled": True,
            "source_file": str(best_wav_file),
            "url": voice_url,
            "voiced_duration_sec": best_voice_obs.voiced_duration_sec,
            "active_rms": best_voice_obs.active_rms,
        }
    elif req.require_voice and not req.allow_partial:
        raise HTTPException(
            status_code=422,
            detail=(
                f"3D-Speaker ERes2Net 校验未通过：有效人声时长仅 {last_voiced_sec:.2f}s，"
                "请清晰说一句 1.5 秒以上的话后再注册"
            ),
        )
    else:
        voice_meta = {
            "enrolled": False,
            "voiced_duration_sec": last_voiced_sec,
            "note": "当前最新录音较短，下次对白泽说一句完整话将自动缓存有效声纹",
        }

    if not face_url and not voice_url:
        raise HTTPException(
            status_code=422,
            detail=(
                f"正脸与声纹均未检出有效样本（最近录音有效人声仅 {last_voiced_sec:.2f}s，且未缓存有效正脸图）；"
                "请拿起开发板正对摄像头清晰说一句 2~4 秒的话后再试"
            ),
        )

    bind_kwargs: dict[str, Any] = {"device_id": req.device_id, "user_id": target_uid}
    if face_url is not None:
        bind_kwargs["face_image_url"] = face_url
    if voice_url is not None:
        bind_kwargs["voiceprint_url"] = voice_url
    bound_samples = await layer3_client.update_owner_samples(**bind_kwargs)

    biometric_engine.reset_device_window(req.device_id)
    gallery_after = await biometric_engine.sync_device_gallery(req.device_id)

    conn = active_devices.get(req.device_id)
    if conn is not None:
        conn.active_user_id = target_uid
        conn.active_is_guest = False
        await conn.watch.identity_changed()
        await conn.send_json_safe(
            {
                "type": "baize.ui_state",
                "is_guest": False,
                "identity_badge": "主人",
            }
        )

    return {
        "ok": True,
        "device_id": req.device_id,
        "user_id": target_uid,
        "face": face_meta,
        "voice": voice_meta,
        "samples": bound_samples,
        "gallery": gallery_after,
    }


class SetSpeakerDebugRequest(BaseModel):
    device_id: str = settings.default_device_id
    user_id: str | None = None
    is_guest: bool = False
    clear: bool = False


@app.post("/debug/set-speaker")
async def debug_set_speaker(req: SetSpeakerDebugRequest) -> dict[str, Any]:
    if req.clear:
        identity_resolver.clear_device_override(req.device_id)
        ident = await identity_resolver.resolve(req.device_id)
    else:
        ident = identity_resolver.set_device_override(
            req.device_id,
            user_id=req.user_id,
            is_guest=req.is_guest,
        )
    conn = active_devices.get(req.device_id)
    if conn is not None:
        conn.active_user_id = ident.user_id
        conn.active_is_guest = ident.is_guest
        await conn.watch.identity_changed()
    return {
        "ok": True,
        "device_id": req.device_id,
        "identity": {
            "user_id": ident.user_id,
            "is_guest": ident.is_guest,
            "source": ident.source,
        },
    }


class CloseSessionDebugRequest(BaseModel):
    device_id: str | None = None
    reason: str = "manual_debug_close"


@app.post("/debug/close-session")
async def debug_close_session(
    req: CloseSessionDebugRequest = CloseSessionDebugRequest(),
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    targets = (
        [active_devices[req.device_id]]
        if (req.device_id and req.device_id in active_devices)
        else list(active_devices.values())
    )
    if not targets:
        target_dev = req.device_id or settings.default_device_id
        ident = await identity_resolver.resolve(target_dev)
        res = await layer3_client.close_session(
            device_id=target_dev,
            user_id=ident.user_id,
            is_guest=ident.is_guest,
            reason=req.reason,
        )
        return {"ok": True, "results": {target_dev: res}}

    for conn in targets:
        res = await _close_device_l3_session(conn, reason=req.reason)
        results[conn.device_id] = res
    return {"ok": True, "results": results}


class SimulateTurnRequest(BaseModel):
    text: str
    paralinguistic_emotion: str = "normal"
    speech_pace: str = "normal"
    device_id: str | None = None
    use_last_t0: bool = False
    vision_jpeg_b64: str | None = None


@app.post("/debug/simulate-turn")
async def debug_simulate_turn(req: SimulateTurnRequest) -> dict[str, Any]:
    """向在线实板触发一次完整的 L2 -> L3 WF1 SSE -> 分句流式 TTS -> Opus 实板播报链路。"""
    import base64 as _b64

    targets = (
        [active_devices[req.device_id]]
        if (req.device_id and req.device_id in active_devices)
        else list(active_devices.values())
    )
    triggered = []
    synthetic_asr = SenseVoiceResult(
        text=req.text.strip(),
        raw_text=req.text.strip(),
        paralinguistic_emotion=req.paralinguistic_emotion,  # type: ignore[arg-type]
        speech_pace=req.speech_pace,  # type: ignore[arg-type]
        spoken_duration_sec=1.8,
        infer_ms=0.0,
    )
    injected_jpg: bytes | None = None
    if req.vision_jpeg_b64:
        injected_jpg = _b64.b64decode(req.vision_jpeg_b64)
    for conn in targets:
        if reminder_manager.is_playing_one_shot(conn.device_id):
            continue
        conn.cancel_active_turn("debug_simulate_turn")
        conn.listening_active = False
        conn.turn_seq += 1
        turn_id = conn.turn_seq
        conn.vision.start_new_turn(turn_id)
        seed_jpg = injected_jpg
        if seed_jpg is None and req.use_last_t0:
            last_t0 = conn.vision.last_frames_by_anchor.get("T0")
            if last_t0 is not None and last_t0.jpeg_bytes:
                seed_jpg = last_t0.jpeg_bytes
            elif (settings.debug_vision_dir / "last_t0.jpg").is_file():
                seed_jpg = (settings.debug_vision_dir / "last_t0.jpg").read_bytes()
        if seed_jpg:
            for anchor_name in ("T0", "T2"):
                conn.vision._finalize_frame(
                    frame_id=(turn_id * 10 + (0 if anchor_name == "T0" else 2)),
                    turn_seq=turn_id,
                    anchor=anchor_name,
                    width=320,
                    height=240,
                    ts_ms=int(time.monotonic() * 1000) & 0x7FFFFFFF,
                    jpeg_bytes=seed_jpg,
                )
        await conn.watch.begin(turn_id)
        if conn.turn_seq != turn_id:
            continue
        conn.turn_task = asyncio.create_task(
            _execute_dialogue_turn(
                conn,
                turn_id,
                pace_realtime=True,
                precomputed_asr=synthetic_asr,
            )
        )
        triggered.append(conn.device_id)
    return {"ok": True, "triggered_devices": triggered, "text": req.text}


class StartPairingDebugRequest(BaseModel):
    device_id: str = settings.default_device_id
    name: str = "灵兽白泽"
    poll_interval_sec: float = 1.0
    timeout_sec: float = 600.0


@app.post("/debug/start-pairing")
async def debug_start_pairing(
    req: StartPairingDebugRequest = StartPairingDebugRequest(),
) -> dict[str, Any]:
    res = await pairing_manager.start_pairing(
        req.device_id,
        name=req.name,
        poll_interval_sec=req.poll_interval_sec,
        timeout_sec=req.timeout_sec,
    )
    return {"ok": True, **res}


@app.get("/debug/pairing-status")
async def debug_pairing_status(device_id: str = settings.default_device_id) -> dict[str, Any]:
    return {
        "ok": True,
        "device_id": device_id,
        "pairing": pairing_manager.get_status(device_id),
        "bridge": device_ws_bridge.snapshot_debug(device_id),
    }


class SetDeviceKeyDebugRequest(BaseModel):
    device_id: str = settings.default_device_id
    device_key: str | None = None
    reconnect: bool = True


@app.post("/debug/set-device-key")
async def debug_set_device_key(req: SetDeviceKeyDebugRequest) -> dict[str, Any]:
    layer3_client.save_persisted_credential(req.device_id, req.device_key)
    if req.reconnect:
        await device_ws_bridge.reconnect_device(req.device_id)
    return {
        "ok": True,
        "device_id": req.device_id,
        "has_custom_key": bool(req.device_key),
    }


class ReminderConfigDebugRequest(BaseModel):
    retry_interval_sec: float | None = None
    max_retries: int | None = None
    reply_window_sec: int | None = None
    force_no_reply_test: bool | None = None


@app.post("/debug/reminder-config")
async def debug_reminder_config(req: ReminderConfigDebugRequest) -> dict[str, Any]:
    cfg = reminder_manager.configure(
        retry_interval_sec=req.retry_interval_sec,
        max_retries=req.max_retries,
        reply_window_sec=req.reply_window_sec,
        force_no_reply_test=req.force_no_reply_test,
    )
    return {"ok": True, "config": cfg}


@app.post("/debug/trigger-tts")
async def debug_trigger_tts() -> dict[str, Any]:
    """Diagnostic endpoint to trigger one ~9s TTS test broadcast to verify live AEC stability."""
    triggered = []
    for dev_id, conn in list(active_devices.items()):
        conn.cancel_active_turn("debug_trigger_tts")
        conn.listening_active = False
        conn.turn_seq += 1
        conn.vad.reset()
        conn.turn_task = asyncio.create_task(_stream_diagnostic_greeting(conn, conn.turn_seq))
        triggered.append(dev_id)
    return {"ok": True, "triggered_devices": triggered}


async def _stream_diagnostic_greeting(conn: DeviceConnection, turn_id: int) -> None:
    try:
        subtitle, tts_pcm, tts_source = await synthesize_greeting_pcm16(0.0, 0.0)
        await _stream_single_pcm_utterance(
            conn,
            turn_id=turn_id,
            subtitle=subtitle,
            pcm=tts_pcm,
            source_tag=tts_source,
            pace_realtime=True,
        )
    except asyncio.CancelledError:
        logger.info("[%s] Diagnostic TTS #%d aborted cleanly", conn.device_id, turn_id)
        raise


async def _stream_single_pcm_utterance(
    conn: DeviceConnection,
    *,
    turn_id: int,
    subtitle: str,
    pcm: np.ndarray,
    source_tag: str,
    pace_realtime: bool,
    protect_playback: bool = False,
) -> int:
    encoder = OpusFrameEncoder(
        sample_rate=settings.sample_rate,
        channels=settings.channels,
        frame_duration_ms=settings.frame_duration_ms,
        bitrate=settings.opus_bitrate,
    )
    opus_packets = encoder.encode_pcm_stream(pcm, flush_pad=True)
    if not opus_packets:
        return 0

    start_msg = {"session_id": conn.session_id, "type": "tts", "state": "start"}
    if protect_playback:
        start_msg["protect_playback"] = True
    if not await conn.send_json_safe(start_msg):
        return 0
    if not await conn.send_json_safe(
        {
            "session_id": conn.session_id,
            "type": "tts",
            "state": "sentence_start",
            "text": subtitle,
        }
    ):
        return 0

    frame_sec = settings.frame_duration_ms / 1000.0
    prebuf = settings.prebuffer_frames
    t0 = time.perf_counter()

    for idx, opus_bytes in enumerate(opus_packets):
        if pace_realtime and idx >= prebuf:
            target_t = t0 + (idx - prebuf + 1) * frame_sec
            delay = target_t - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
        wire_frame = pack_bp2_opus(opus_bytes, timestamp_ms=idx * settings.frame_duration_ms)
        if not await conn.send_bytes_safe(wire_frame):
            return 0 if protect_playback else idx

    sent_stop = await conn.send_json_safe({"session_id": conn.session_id, "type": "tts", "state": "stop"})
    if protect_playback and not sent_stop:
        return 0
    logger.info(
        "[%s] Turn #%d single-utterance TTS (%s) finished (%d frames)",
        conn.device_id,
        turn_id,
        source_tag,
        len(opus_packets),
    )
    return len(opus_packets)


async def _dispatch_downlink_control(
    conn: DeviceConnection,
    turn_key: str | None,
    *,
    emotion: str | None,
    action_card_code: str | None,
    play_audio: dict[str, Any] | None,
    user_text: str = "",
) -> tuple[bool, dict[str, Any] | None]:
    """按 turn_id 5 秒滑动窗口幂等去重，将神态、穴位指引图卡、五音指令下发板端。

    返回 ``(acupoint_dispatched, pending_post_tts_wuyin_ctrl)``：
    - 命中 ``AC-ACU-*`` 穴位编码时附上种子库中文名与取穴简述下发 ``baize.acupoint_card``；
    - 命中 ``play_audio`` 时兼容保留 ``baize.audio_cmd``，并生成 ``baize.wuyin_ctrl``（若 ``action=='stop'`` 立即下发，
      若 ``action=='play'`` 返回由对话收尾在 ``tts:stop`` 之后下发，杜绝 ``tts:start / tts:stop`` 误杀刚开启的音乐！）。
    """
    expr = (emotion or "calm").strip() or "calm"
    conn.last_expression = expr
    acupoint_sent = False
    post_tts_wuyin: dict[str, Any] | None = None

    if conn.cmd_dedup.should_accept(turn_key, "ui_state"):
        ui_msg: dict[str, Any] = {
            "type": "baize.ui_state",
            "turn_id": turn_key,
            "expression": expr,
            "emotion": expr,
            "action_card_code": action_card_code,
        }
        if isinstance(play_audio, dict) and (play_audio.get("track_code") or play_audio.get("track")):
            norm_track = normalize_wuyin_hyphen_code(
                str(play_audio.get("track_code") or play_audio.get("track"))
            ) or normalize_wuyin_track(str(play_audio.get("track_code") or play_audio.get("track")))
            ui_msg["play_audio"] = {
                "track": norm_track,
                "action": str(play_audio.get("action") or "play"),
            }
        await conn.send_json_safe(ui_msg)

    if isinstance(action_card_code, str) and action_card_code.strip():
        acu_msg = build_acupoint_card_msg(action_card_code.strip())
        if acu_msg is not None:
            acupoint_sent = True
            if conn.cmd_dedup.should_accept(turn_key, "acupoint_card"):
                await conn.send_json_safe(acu_msg)
                logger.info(
                    "[%s] Dispatched baize.acupoint_card from SSE: code=%s name=%s",
                    conn.device_id,
                    acu_msg["code"],
                    acu_msg["name"],
                )

    if isinstance(play_audio, dict) and (play_audio.get("track_code") or play_audio.get("track")):
        effective_play = dict(play_audio)
        explicit_track = pick_explicit_wuyin_track(user_text)
        if explicit_track and str(effective_play.get("action") or "play").strip().lower() != "stop":
            effective_play["track_code"] = explicit_track
        wuyin_ctrl = build_wuyin_ctrl_from_effect(effective_play)
        raw_track = str(effective_play.get("track_code") or effective_play.get("track"))
        act = str(effective_play.get("action") or "play").strip().lower()
        norm_legacy = normalize_wuyin_track(raw_track)
        if (act == "stop" or norm_legacy == "stop") and conn.cmd_dedup.should_accept(turn_key, "audio_cmd"):
            await conn.send_json_safe({"type": "baize.audio_cmd", "action": "wuyin_stop"})
            if wuyin_ctrl is not None:
                await conn.send_json_safe(wuyin_ctrl)
        elif wuyin_ctrl is not None and wuyin_ctrl.get("action") == "play":
            if conn.cmd_dedup.should_accept(turn_key, "audio_cmd") and norm_legacy:
                wuyin_ctrl = dict(wuyin_ctrl)
                wuyin_ctrl["_legacy_audio_cmd"] = {
                    "type": "baize.audio_cmd",
                    "action": "wuyin_play",
                    "track": norm_legacy,
                    "fade_minutes": int(wuyin_ctrl.get("fade_minutes") or 30),
                }
            post_tts_wuyin = wuyin_ctrl

    return acupoint_sent, post_tts_wuyin


async def _dispatch_oral_config_effects(
    conn: DeviceConnection,
    turn_key: str | None,
    meta: dict[str, Any],
) -> None:
    """处理口头改唤醒词（pypinyin ü->v 无声调）与灵眸隐私开关热同步（同时兼容结构化字段与 side_effects 列表）。"""
    rename_cn = meta.get("rename_wake_word")
    vision_fx = meta.get("set_vision_privacy")

    for raw_fx in meta.get("side_effects") or []:
        if not isinstance(raw_fx, dict):
            continue
        fx_type = raw_fx.get("type")
        if fx_type == "rename_wake_word" and not rename_cn and raw_fx.get("wake_word"):
            rename_cn = raw_fx.get("wake_word")
        elif fx_type == "set_vision_privacy" and vision_fx is None:
            act = str(raw_fx.get("action") or "").lower()
            if act in {"open", "close"}:
                vision_fx = {"vision_privacy": (act == "open")}

    resolved_vp: bool | None = None
    if isinstance(vision_fx, dict):
        if "vision_privacy" in vision_fx:
            resolved_vp = bool(vision_fx["vision_privacy"])
        elif str(vision_fx.get("action") or "").lower() in {"open", "close"}:
            resolved_vp = str(vision_fx.get("action")).lower() == "open"
    elif isinstance(vision_fx, bool):
        resolved_vp = vision_fx

    if (rename_cn or resolved_vp is not None) and conn.cmd_dedup.should_accept(turn_key, "config_sync"):
        cfg_msg: dict[str, Any] = {"type": "baize.config_sync"}
        if isinstance(rename_cn, str) and rename_cn.strip():
            cn_clean = rename_cn.strip()
            py_clean = chinese_to_multinet_pinyin(cn_clean)
            if py_clean:
                cfg_msg["wake_word"] = cn_clean
                cfg_msg["wake_word_cn"] = cn_clean
                cfg_msg["wake_word_pinyin"] = py_clean
                device_ws_bridge.update_cached_board_config(
                    conn.device_id,
                    wake_word=cn_clean,
                    wake_word_cn=cn_clean,
                    wake_word_pinyin=py_clean,
                )
                logger.info(
                    "[%s] Oral wake word rename -> cn='%s' pinyin='%s'",
                    conn.device_id,
                    cn_clean,
                    py_clean,
                )
        if resolved_vp is not None:
            cfg_msg["vision_privacy"] = resolved_vp
            conn.vision_privacy = resolved_vp
            device_ws_bridge.update_cached_board_config(
                conn.device_id,
                vision_privacy=resolved_vp,
            )
            if not resolved_vp:
                conn.pending_hd_context = None
            logger.info(
                "[%s] Oral vision_privacy toggle -> %s",
                conn.device_id,
                cfg_msg["vision_privacy"],
            )
        if len(cfg_msg) > 1:
            await conn.send_json_safe(cfg_msg)


def _extract_first_sentence(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return ""
    for sep in ("。", "！", "？", ".", "!", "?"):
        pos = clean.find(sep)
        if 0 < pos < len(clean):
            return clean[: pos + 1]
    return clean


async def _forward_poke_stroke_bg(conn: DeviceConnection, sensor_name: str) -> None:
    """后台异步将板端 poke / stroke 事件转发至 L3 /api/v1/device/ws 并记录最近 20 条路由审计。"""
    if layer3_client.ws_forward_hook is not None:
        ok = await layer3_client.forward_device_ws_sensor_event(
            device_id=conn.device_id,
            sensor=sensor_name,
        )
    else:
        ok = await device_ws_bridge.send_sensor_event(conn.device_id, sensor_name)
    conn.forwarded_ws_events.append(
        {
            "sensor": sensor_name,
            "forwarded_to_l3_ws": ok,
            "wall_ts": round(time.time(), 2),
        }
    )
    if len(conn.forwarded_ws_events) > 20:
        conn.forwarded_ws_events = conn.forwarded_ws_events[-20:]


async def _execute_fortune_turn(
    conn: DeviceConnection,
    turn_id: int,
    req_data: dict[str, Any],
    *,
    pace_realtime: bool = True,
) -> None:
    """Round 6 摇一摇每日白泽灵签链路：拉取 L3 当日锁定签（或本地节气签库离线兜底）-> 秒推 baize.fortune_card -> 温柔简短 TTS 播报签诗与一句私语。"""
    turn_t0 = time.perf_counter()
    solar_term = str(req_data.get("solar_term") or "").strip() or None
    override_ident = identity_resolver.get_device_override(conn.device_id)
    if override_ident is not None:
        is_guest = override_ident.is_guest
        target_uid = None if is_guest else (override_ident.user_id or settings.default_owner_user_id)
    else:
        is_guest = conn.active_is_guest
        target_uid = None if is_guest else (conn.active_user_id or settings.default_owner_user_id)

    try:
        if is_guest:
            fortune = pick_local_fallback_fortune(
                f"guest:{conn.device_id}",
                solar_term=solar_term,
            )
        else:
            try:
                fortune = await layer3_client.get_today_fortune(
                    device_id=conn.device_id,
                    user_id=target_uid,
                )
            except Exception as exc:
                logger.warning(
                    "[%s] L3 fortune endpoint unreachable (%s) -> using local 16-sign solar-term fallback",
                    conn.device_id,
                    exc,
                )
                fortune = pick_local_fallback_fortune(
                    f"{conn.device_id}:{target_uid or 'default'}",
                    solar_term=solar_term,
                )

        card_msg: dict[str, Any] = {
            "type": "baize.fortune_card",
            "date": str(fortune.get("date") or ""),
            "sign_no": str(fortune.get("sign_no") or "01"),
            "sign_title": str(fortune.get("sign_title") or "瑞泽常伴"),
            "sign_poem": str(fortune.get("sign_poem") or ""),
            "yi": str(fortune.get("yi") or ""),
            "ji": str(fortune.get("ji") or ""),
            "detail": str(fortune.get("detail") or ""),
            "source": str(fortune.get("source") or "l3"),
        }
        if solar_term:
            card_msg["solar_term"] = solar_term

        conn.last_fortune = dict(card_msg)
        await conn.send_json_safe(card_msg)
        card_sent_ms = round((time.perf_counter() - turn_t0) * 1000.0, 1)

        poem_clean = card_msg["sign_poem"].strip()
        if poem_clean and poem_clean[-1] not in ("。", "！", "？", ".", "!", "?"):
            poem_clean += "。"
        whisper_one = _extract_first_sentence(card_msg["detail"])
        spoken_text = f"第{card_msg['sign_no']}签，{card_msg['sign_title']}。{poem_clean}{whisper_one}"

        txt, pcm, src = await synthesize_sentence_pcm16(
            spoken_text,
            voice=conn.voice_id,
            rate="-6%",
        )

        # 真机实板模式下，留出 ~0.58s 让板端本地竹签音效 shake.wav 自然播完再进入语音解签，避免抢断清脆抽签声
        if pace_realtime:
            rem_sfx = 0.58 - (time.perf_counter() - turn_t0)
            if rem_sfx > 0:
                await asyncio.sleep(rem_sfx)

        ttfa_ms = round((time.perf_counter() - turn_t0) * 1000.0, 1)
        frames_sent = await _stream_single_pcm_utterance(
            conn,
            turn_id=turn_id,
            subtitle=txt,
            pcm=pcm,
            source_tag=src,
            pace_realtime=pace_realtime,
        )
        conn.last_turn_metrics = {
            "turn_id": turn_id,
            "trigger_source": "fortune_req",
            "identity_user_id": target_uid,
            "identity_is_guest": is_guest,
            "fortune_date": card_msg["date"],
            "fortune_sign_no": card_msg["sign_no"],
            "fortune_sign_title": card_msg["sign_title"],
            "fortune_source": card_msg["source"],
            "card_sent_ms": card_sent_ms,
            "ttfa_ms": ttfa_ms,
            "opus_frames": frames_sent,
            "tts_sources": [src],
        }
        logger.info(
            "[%s] Fortune turn #%d delivered: sign=%s (%s) source=%s card_ms=%.1f frames=%d",
            conn.device_id,
            turn_id,
            card_msg["sign_no"],
            card_msg["sign_title"],
            card_msg["source"],
            card_sent_ms,
            frames_sent,
        )
    except asyncio.CancelledError:
        logger.info("[%s] Fortune turn #%d cancelled cleanly", conn.device_id, turn_id)
        raise
    except Exception as exc:
        logger.exception("[%s] Fortune turn #%d error: %s", conn.device_id, turn_id, exc)


async def _execute_dialogue_turn(
    conn: DeviceConnection,
    turn_id: int,
    *,
    pace_realtime: bool = True,
    precomputed_asr: SenseVoiceResult | None = None,
    hd_followup_frame: CapturedVisionFrame | None = None,
    hd_followup_ctx: dict[str, Any] | None = None,
    silent_comfort_event: dict[str, Any] | None = None,
) -> None:
    """单轮完整对话协程：兼容语音唤醒（情境 A/B）、高清望诊续接与无声抚摸/怀抱轻晃求安慰（情境 C）。"""
    turn_t0 = time.perf_counter()
    is_hd_followup = hd_followup_frame is not None
    is_silent_comfort = silent_comfort_event is not None
    all_pcm = (
        np.empty(0, dtype=np.int16)
        if (is_hd_followup or is_silent_comfort)
        else conn.vad.get_all_pcm()
    )
    vad_stats: VadTurnStats = conn.vad.snapshot_stats()

    # 1. 收音结束 / 高清定格 / 无声抚摸求安慰 -> 即刻通知板端切入对应神态
    await conn.send_json_safe(
        {
            "type": "baize.ui_state",
            "state": "thinking",
            "expression": "empathetic" if is_silent_comfort else "thinking",
            "text": (
                "白泽感受到你的抚摸..."
                if is_silent_comfort
                else ("正在细看高清画面..." if is_hd_followup else "白泽正在思考...")
            ),
        }
    )

    if settings.debug_capture_enabled and not is_hd_followup and not is_silent_comfort and all_pcm.size > 0:
        try:
            save_pcm16_wav(settings.debug_last_uplink_wav, all_pcm, settings.sample_rate)
        except Exception as exc:
            logger.warning("[%s] Save debug_last_uplink.wav skipped: %s", conn.device_id, exc)

    synth_tasks: list[asyncio.Task[tuple[str, np.ndarray, str]]] = []
    producer_task: asyncio.Task[None] | None = None

    try:
        vision_settlement = VisionSettlement(mode="none")
        vision_send_reason: str = "no_frame"
        oral_voice_locked_in_turn: str | None = None
        voice_switch_source: str | None = None
        oral_wake_synced_in_turn: str | None = None
        attachments_payload: list[dict[str, Any]] = []
        uploaded_image_urls: list[str] = []
        if is_silent_comfort:
            effective_trigger_source = "silent_comfort"
        elif is_hd_followup:
            effective_trigger_source = "hd_capture"
        else:
            effective_trigger_source = "voice"

        if is_silent_comfort:
            assert silent_comfort_event is not None
            sub_type = str(silent_comfort_event.get("sub_type") or "touch_petting")
            silent_frame: CapturedVisionFrame | None = None
            if conn.vision_privacy:
                want_wait_ms = 800 if silent_comfort_event.get("has_image") else 50
                silent_frame = await conn.vision.get_silent_frame(
                    frame_id=silent_comfort_event.get("frame_id"),
                    max_wait_ms=want_wait_ms,
                    max_age_sec=8.0,
                )

            silent_jpegs = (
                [silent_frame.jpeg_bytes]
                if (conn.vision_privacy and silent_frame is not None)
                else None
            )
            if settings.debug_capture_enabled and silent_jpegs:
                async def _cache_silent_face(jpg: bytes) -> None:
                    try:
                        f_obs = await biometric_engine.extract_face(jpg)
                        if f_obs.detected and f_obs.embedding is not None:
                            (settings.debug_vision_dir / "last_valid_face.jpg").write_bytes(jpg)
                    except Exception:
                        pass

                asyncio.create_task(_cache_silent_face(silent_jpegs[0]))

            # 纯人脸（无声 pcm16=None）自适应认主：正脸命中主人->主人；未检出人脸在活跃窗口或单主理人设备->平滑关联默认主人；陌生正脸->访客礼貌安抚
            identity = await identity_resolver.resolve(
                conn.device_id,
                turn_seq=turn_id,
                pcm16=None,
                vision_frames=silent_jpegs,
                vision_privacy=conn.vision_privacy,
                spoken_duration_sec=0.0,
            )
            conn.active_user_id = identity.user_id
            conn.active_is_guest = identity.is_guest

            await conn.send_json_safe(
                {
                    "type": "baize.ui_state",
                    "is_guest": identity.is_guest,
                    "identity_badge": "访客" if identity.is_guest else "主人",
                    "expression": "empathetic",
                    "emotion": "empathetic",
                }
            )

            if conn.vision_privacy and silent_frame is not None:
                try:
                    s_url = await layer3_client.upload_attachment(
                        device_id=conn.device_id,
                        file_bytes=silent_frame.jpeg_bytes,
                        filename=f"silent_t{turn_id}.jpg",
                        content_type="image/jpeg",
                        kind="image",
                        user_id=identity.user_id,
                        is_guest=identity.is_guest,
                    )
                    uploaded_image_urls.append(s_url)
                    attachments_payload.append(
                        {
                            "type": "image",
                            "url": s_url,
                            "mime_type": "image/jpeg",
                            "anchor": "silent",
                            "photo_role": "silent_comfort",
                        }
                    )
                    vision_settlement = VisionSettlement(
                        mode="silent_single",
                        jpeg_bytes=silent_frame.jpeg_bytes,
                        anchors_used=["silent"],
                        width=silent_frame.width,
                        height=silent_frame.height,
                    )
                except Exception as exc:
                    logger.warning("[%s] Upload silent_comfort frame skipped: %s", conn.device_id, exc)

            asr = SenseVoiceResult(
                text="",
                raw_text="",
                paralinguistic_emotion="normal",
                speech_pace="normal",
                spoken_duration_sec=0.0,
                infer_ms=0.0,
            )
            asr_done_ms = round((time.perf_counter() - turn_t0) * 1000.0, 1)
            query_text = ""
            logger.info(
                "[%s] Turn #%d silent_comfort (sub_type=%s, has_frame=%s, user=%s, guest=%s, src=%s)",
                conn.device_id,
                turn_id,
                sub_type,
                silent_frame is not None,
                identity.user_id,
                identity.is_guest,
                identity.source,
            )

        elif is_hd_followup:
            assert hd_followup_frame is not None
            ctx = hd_followup_ctx or {}
            prev_q = str(ctx.get("question") or "请帮我仔细看看画面细节").strip()
            identity_candidate = ctx.get("identity")
            identity: SpeakerIdentity = (
                identity_candidate
                if isinstance(identity_candidate, SpeakerIdentity)
                else SpeakerIdentity(
                    user_id=conn.active_user_id,
                    is_guest=conn.active_is_guest,
                    confidence=1.0,
                    source="hd_followup_inherit",
                )
            )
            asr = SenseVoiceResult(
                text=f"（高清定格回传：{prev_q}）",
                raw_text=prev_q,
                paralinguistic_emotion="normal",
                speech_pace="normal",
                spoken_duration_sec=0.0,
                infer_ms=0.0,
            )
            asr_done_ms = 0.0
            hd_reason_str = str(ctx.get("reason") or "")
            is_photo_moment = hd_reason_str.startswith("companion_photo_moment")
            hd_role = "album_moment" if is_photo_moment else "hd_capture"
            hd_fname = f"moment_hd_t{turn_id}.jpg" if is_photo_moment else f"hd_turn_{turn_id}.jpg"
            try:
                hd_url = await layer3_client.upload_attachment(
                    device_id=conn.device_id,
                    file_bytes=hd_followup_frame.jpeg_bytes,
                    filename=hd_fname,
                    content_type="image/jpeg",
                    kind="image",
                    user_id=identity.user_id,
                    is_guest=identity.is_guest,
                )
                uploaded_image_urls.append(hd_url)
                attachments_payload.append(
                    {
                        "type": "image",
                        "url": hd_url,
                        "mime_type": "image/jpeg",
                        "is_hd_capture": True,
                        "photo_role": hd_role,
                    }
                )
                vision_settlement = VisionSettlement(
                    mode="hd_capture",
                    jpeg_bytes=hd_followup_frame.jpeg_bytes,
                    clean_best_jpeg=hd_followup_frame.jpeg_bytes,
                    anchors_used=["hd"],
                    width=hd_followup_frame.width,
                    height=hd_followup_frame.height,
                    clean_width=hd_followup_frame.width,
                    clean_height=hd_followup_frame.height,
                )
                vision_send_reason = hd_role
                conn.last_llm_vision_gray_thumb = compute_vision_gray_thumb(hd_followup_frame.jpeg_bytes)
                conn.text_only_turns_since_last_vision = 0
            except Exception as exc:
                logger.warning("[%s] Upload 640x480 HD frame failed: %s", conn.device_id, exc)

            if is_photo_moment:
                query_text = (
                    f"（640x480高清留念照片已拍好并自动收进主人手机相册，主人刚才说「{prev_q}」，"
                    "请用1句甜萌元气的短语夸夸画面里的主人并告诉主人已经收进白泽相册啦~）"
                )
            else:
                query_text = (
                    f"（640x480高清望诊定格图已拍好回传，请针对我刚才的问题「{prev_q}」"
                    "仔细观察高清画面细节，直接给出温和清晰的日常观察与养生调理参考。）"
                )
        else:
            # 2. SenseVoice-Small 转写 与 150ms 视觉帧非阻塞结算 并行推进
            asr_coro = (
                asyncio.sleep(0.0, result=precomputed_asr)
                if precomputed_asr is not None
                else sensevoice_engine.transcribe(all_pcm, settings.sample_rate, vad_stats)
            )
            vision_coro = conn.vision.settle_turn_vision(
                turn_id,
                vision_privacy=conn.vision_privacy,
                max_wait_ms=150,
            )
            asr, vision_settlement = await asyncio.gather(asr_coro, vision_coro)

            asr_done_ms = (time.perf_counter() - turn_t0) * 1000.0
            logger.info(
                "[%s] Turn #%d SenseVoice+Vision settled in %.1fms (asr=%.1fms, vision=%s anchors=%s): text=%r emo=%s pace=%s",
                conn.device_id,
                turn_id,
                asr_done_ms,
                asr.infer_ms,
                vision_settlement.mode,
                vision_settlement.anchors_used,
                asr.text,
                asr.paralinguistic_emotion,
                asr.speech_pace,
            )

            # 拦截纯底噪幻觉空文本：不污染 L3 会话记忆，温和回应即可
            if not asr.has_meaningful_input:
                await conn.watch.final(turn_id, "", retry=True)
                await conn.send_json_safe(
                    {
                        "type": "baize.ui_state",
                        "expression": "calm",
                        "emotion": "calm",
                    }
                )
                txt, pcm, src = await synthesize_sentence_pcm16(
                    _SILENT_PROMPT_TEXT,
                    voice=conn.voice_id,
                    rate="-4%",
                )
                ttfa_ms = (time.perf_counter() - turn_t0) * 1000.0
                frames_sent = await _stream_single_pcm_utterance(
                    conn,
                    turn_id=turn_id,
                    subtitle=txt,
                    pcm=pcm,
                    source_tag=src,
                    pace_realtime=pace_realtime,
                )
                conn.last_turn_metrics = {
                    "turn_id": turn_id,
                    "mode": "silent_prompt",
                    "asr_ms": round(asr_done_ms, 1),
                    "ttfa_ms": round(ttfa_ms, 1),
                    "opus_frames": frames_sent,
                }
                return

            # 带上下文豁免锁的短碎底噪拦截：对 <0.55s 无意义 1~2 字虚词残片（这的/可/有/这个）静默丢弃回待机；
            # 强提醒 15s 窗口或白泽刚说完话 <45s 内的合法简短词（好/行/嗯/不用/吃了/喝了/冷/困/停）100% 放行！
            in_strong_window = reminder_manager.has_active_strong_reply_window(conn.device_id)
            since_last_reply = (
                (time.monotonic() - conn.last_assistant_spoke_mono)
                if conn.last_assistant_spoke_mono > 0
                else 9999.0
            )
            last_had_question = any(
                q_tok in conn.last_assistant_text
                for q_tok in ("？", "?", "吗", "呢", "好不好", "要不要", "行吗", "试试")
            )
            if should_discard_cold_short_noise_fragment(
                asr.text,
                spoken_duration_sec=asr.spoken_duration_sec,
                paralinguistic_emotion=asr.paralinguistic_emotion,
                in_strong_reminder_window=in_strong_window,
                since_last_assistant_reply_sec=since_last_reply,
                last_assistant_asked_question=last_had_question,
            ):
                logger.info(
                    "[%s] Turn #%d cold short noise fragment discarded (%r, %.2fs) -> silently back to idle",
                    conn.device_id,
                    turn_id,
                    asr.text,
                    asr.spoken_duration_sec,
                )
                await conn.watch.final(turn_id, "", retry=True)
                await conn.send_json_safe(
                    {
                        "type": "baize.ui_state",
                        "state": "idle",
                        "expression": "calm",
                        "emotion": "calm",
                    }
                )
                conn.last_turn_metrics = {
                    "turn_id": turn_id,
                    "mode": "noise_fragment_discarded",
                    "user_text": asr.text,
                    "spoken_duration_sec": asr.spoken_duration_sec,
                    "asr_ms": round(asr_done_ms, 1),
                }
                return

            # 若当前正处于强提醒播完后的 15s 自动开麦应答窗口（或阶梯重提醒等待窗口），立即确认应答并以 trigger_source="reminder_reply" 自然接话！
            rem_reply_ctx = reminder_manager.consume_voice_reply_trigger(conn.device_id)
            if rem_reply_ctx is not None:
                effective_trigger_source = "reminder_reply"
                logger.info(
                    "[%s] Turn #%d matched active strong reminder %s -> routing with trigger_source='reminder_reply'",
                    conn.device_id,
                    turn_id,
                    rem_reply_ctx.get("reminder_id"),
                )

            # 若本轮人声有效（>=1.0s 真实语句），自动持久化一份防短碎词覆盖的有效声纹缓存
            if settings.debug_capture_enabled and all_pcm.size > 0 and asr.spoken_duration_sec >= 1.0:
                try:
                    save_pcm16_wav(
                        settings.debug_last_uplink_wav.parent / "debug_last_valid_voice.wav",
                        all_pcm,
                        settings.sample_rate,
                    )
                except Exception:
                    pass

            # 3. 推送带副语言徽章的用户识别字幕至板端底部面板
            user_subtitle = format_user_subtitle(asr.text, asr.paralinguistic_emotion)
            await conn.send_json_safe(
                {
                    "session_id": conn.session_id,
                    "type": "stt",
                    "text": user_subtitle,
                    "paralinguistic_emotion": asr.paralinguistic_emotion,
                    "speech_pace": asr.speech_pace,
                }
            )

            # 4. 执行 1:N 双模态（T0 预提人脸 + T1/T2 补提 + 上行 PCM 声纹）自适应认主与 3 分钟滞回防抖
            turn_frames_map = conn.vision.get_turn_frames(turn_id)
            ordered_turn_jpegs = (
                [f.jpeg_bytes for k in ("T0", "T1", "T2") if (f := turn_frames_map.get(k)) is not None]
                if conn.vision_privacy
                else None
            )
            if settings.debug_capture_enabled and ordered_turn_jpegs:
                async def _cache_valid_face(candidates: list[bytes]) -> None:
                    for jpg in candidates:
                        try:
                            f_obs = await biometric_engine.extract_face(jpg)
                            if f_obs.detected and f_obs.embedding is not None:
                                (settings.debug_vision_dir / "last_valid_face.jpg").write_bytes(jpg)
                                break
                        except Exception:
                            pass

                asyncio.create_task(_cache_valid_face(list(ordered_turn_jpegs)))

            identity = await identity_resolver.resolve(
                conn.device_id,
                turn_seq=turn_id,
                pcm16=all_pcm,
                vision_frames=ordered_turn_jpegs,
                vision_privacy=conn.vision_privacy,
                spoken_duration_sec=asr.spoken_duration_sec,
            )
            conn.active_user_id = identity.user_id
            conn.active_is_guest = identity.is_guest

            # 实时刷新板端顶栏认主身份徽章（主人 / 访客）
            await conn.send_json_safe(
                {
                    "type": "baize.ui_state",
                    "is_guest": identity.is_guest,
                    "identity_badge": "访客" if identity.is_guest else "主人",
                }
            )

            # 灵眸开合需要在传图前生效。音色由正文前的 expression_hint 决定。
            oral_vp_pre: bool | None = None
            oral_wake_candidate: str | None = None
            if not identity.is_guest:
                oral_vp_pre = detect_oral_vision_privacy_intent(asr.text)
                if oral_vp_pre is not None:
                    conn.vision_privacy = oral_vp_pre
                    device_ws_bridge.update_cached_board_config(
                        conn.device_id,
                        vision_privacy=oral_vp_pre,
                    )
                    if not oral_vp_pre:
                        conn.pending_hd_context = None
                        vision_settlement = VisionSettlement(mode="privacy_blocked")
                    await conn.send_json_safe(
                        {"type": "baize.config_sync", "vision_privacy": oral_vp_pre}
                    )
                    logger.info(
                        "[%s] Turn #%d fast oral vision_privacy intent (%r) -> vision_privacy=%s",
                        conn.device_id,
                        turn_id,
                        asr.text,
                        oral_vp_pre,
                    )

                oral_wake_candidate = detect_oral_wake_word_rename(asr.text)

            conn.turn_in_session += 1

            # 5. 跨轮画面变化智能传图（BAIZE_VISION_SEND_MODE=smart_diff，兼容 always）：
            # 板端帧已在第 4 步供本地 InsightFace 完成 0 云端延迟人脸认主；此处按需决定是否向大模型传图！
            if conn.vision_privacy and vision_settlement.jpeg_bytes:
                active_vision_mode = (
                    os.getenv("BAIZE_VISION_SEND_MODE") or settings.vision_send_mode or "smart_diff"
                ).strip().lower()
                should_send_img, vision_send_reason, next_thumb = should_send_vision_to_llm(
                    send_mode=active_vision_mode,
                    settlement=vision_settlement,
                    turn_in_session=conn.turn_in_session,
                    text_only_turns_since_last_vision=conn.text_only_turns_since_last_vision,
                    prev_gray_thumb=conn.last_llm_vision_gray_thumb,
                    paralinguistic_emotion=asr.paralinguistic_emotion,
                    speech_pace=asr.speech_pace,
                    user_text=asr.text,
                    is_hd_capture=False,
                )
                if should_send_img:
                    try:
                        # 落库与 App 相册/星野展示统一使用零调试字样的干净原图 clean_best_jpeg；
                        # 若本轮产生了动态时序拼图 temporal_collage，拼图仅以瞬态 Base64 送给多模态大模型做动作推理，绝不污染用户相册！
                        clean_bytes = vision_settlement.clean_best_jpeg or vision_settlement.jpeg_bytes
                        fname = f"rep_clean_t{turn_id}.jpg"
                        img_url = await layer3_client.upload_attachment(
                            device_id=conn.device_id,
                            file_bytes=clean_bytes,
                            filename=fname,
                            content_type="image/jpeg",
                            kind="image",
                            user_id=identity.user_id,
                            is_guest=identity.is_guest,
                        )
                        if (
                            vision_settlement.mode == "temporal_collage"
                            and vision_settlement.jpeg_bytes
                            and vision_settlement.clean_best_jpeg is not None
                        ):
                            b64_collage = base64.b64encode(vision_settlement.jpeg_bytes).decode("ascii")
                            uploaded_image_urls.append(f"data:image/jpeg;base64,{b64_collage}")
                        else:
                            uploaded_image_urls.append(img_url)
                        attachments_payload.append(
                            {
                                "type": "image",
                                "url": img_url,
                                "mime_type": "image/jpeg",
                                "photo_role": "turn_context",
                            }
                        )
                        conn.last_llm_vision_gray_thumb = next_thumb
                        conn.text_only_turns_since_last_vision = 0
                        logger.info(
                            "[%s] Turn #%d clean vision uploaded to L3 (%s, mode=%s, reason=%s)",
                            conn.device_id,
                            turn_id,
                            fname,
                            vision_settlement.mode,
                            vision_send_reason,
                        )
                    except Exception as exc:
                        logger.warning("[%s] Vision attachment upload skipped: %s", conn.device_id, exc)
                else:
                    conn.text_only_turns_since_last_vision += 1
                    logger.info(
                        "[%s] Turn #%d smart_diff skipped LLM image upload (%s) -> pure-text fast stream (text_streak=%d)",
                        conn.device_id,
                        turn_id,
                        vision_send_reason,
                        conn.text_only_turns_since_last_vision,
                    )

            query_text = asr.text or _NONVERBAL_CUE_TEXT.get(asr.paralinguistic_emotion, "")
            await conn.watch.identity_changed()
            await conn.watch.final(turn_id, asr.text or query_text)

        multimodal_payload: dict[str, Any] = {
            "paralinguistic_emotion": asr.paralinguistic_emotion,
            "paralinguistic_tag": asr.paralinguistic_emotion,
            "speech_pace": asr.speech_pace,
            "chars_per_sec": asr.chars_per_sec,
            "pause_ratio": asr.pause_ratio,
            "pause_count": asr.pause_count,
            "spoken_duration_sec": asr.spoken_duration_sec,
        }
        if uploaded_image_urls:
            multimodal_payload["image_urls"] = uploaded_image_urls
            multimodal_payload["is_hd_capture"] = is_hd_followup
        if is_silent_comfort and silent_comfort_event is not None:
            multimodal_payload["silent_sub_type"] = str(
                silent_comfort_event.get("sub_type") or "touch_petting"
            )

        dev_ctx = conn.telemetry.build_device_context(vision_privacy=conn.vision_privacy)
        if is_silent_comfort and silent_comfort_event is not None:
            dev_ctx["silent_sub_type"] = str(
                silent_comfort_event.get("sub_type") or "touch_petting"
            )
        if conn.telemetry_snapshot and dev_ctx.get("temperature_c") is None:
            # 兼容直接注入 telemetry_snapshot 字典的旧测试路径
            if "temp_comp_c" in conn.telemetry_snapshot:
                dev_ctx["temperature_c"] = conn.telemetry_snapshot["temp_comp_c"]
            if "humidity_rh" in conn.telemetry_snapshot:
                dev_ctx["humidity_pct"] = conn.telemetry_snapshot["humidity_rh"]
            if conn.telemetry_snapshot.get("heart_rate_bpm") is not None:
                dev_ctx["heart_rate_bpm"] = conn.telemetry_snapshot["heart_rate_bpm"]
            if conn.telemetry_snapshot.get("spo2_pct") is not None:
                dev_ctx["spo2_pct"] = conn.telemetry_snapshot["spo2_pct"]

        # 6. 构建 L3 SSE 生产者 + 分句并发预合成队列
        synth_queue: asyncio.Queue[asyncio.Task[tuple[str, np.ndarray, str]] | None] = asyncio.Queue()
        splitter = StreamingSentenceSplitter()
        spoken_sentences: list[str] = []
        last_response_meta: dict[str, Any] = {}
        healing_turn_state: dict[str, Any] = {
            "acupoint_sent": False,
            "acupoint_code": None,
            "post_tts_wuyin_ctrl": None,
            "wuyin_stopped_in_turn": False,
        }
        # 若用户口头明确说“关闭/停止音乐”，在等待云端回复前即刻前置下发 stop，零延迟停音
        pre_wuyin_intent = detect_oral_wuyin_intent(query_text)
        if pre_wuyin_intent is not None and pre_wuyin_intent.get("action") == "stop":
            healing_turn_state["wuyin_stopped_in_turn"] = True
            await conn.send_json_safe(pre_wuyin_intent)
            logger.info("[%s] Turn #%d fast oral Wuyin STOP dispatched before SSE", conn.device_id, turn_id)
        fallback_budget: dict[str, bool] = {"used": False}
        dynamic_state: dict[str, Any] = {
            "voice": conn.voice_id,
            "rate": tts_rate_for_expression(
                "empathetic"
                if (is_silent_comfort or asr.paralinguistic_emotion in {"sigh", "sob"})
                else conn.last_expression,
                voice_id=conn.voice_id,
            ),
            "expression_hint": None,
            "l3_first_token_ms": 0.0,
            "sentences_count": 0,
            "l3_degraded": False,
        }

        import inspect as _inspect

        def _enqueue_sentence(sentence: str) -> None:
            s_clean = sentence.strip()
            if not s_clean:
                return
            spoken_sentences.append(s_clean)
            dynamic_state["sentences_count"] += 1
            synth_kwargs: dict[str, Any] = {
                "voice": str(dynamic_state["voice"]),
                "rate": str(dynamic_state["rate"]),
            }
            try:
                sig = _inspect.signature(synthesize_sentence_pcm16)
                params = sig.parameters
                if "fallback_budget" in params or any(
                    p.kind == _inspect.Parameter.VAR_KEYWORD for p in params.values()
                ):
                    synth_kwargs["fallback_budget"] = fallback_budget
            except (TypeError, ValueError):
                synth_kwargs["fallback_budget"] = fallback_budget
            t = asyncio.create_task(
                synthesize_sentence_pcm16(
                    s_clean,
                    **synth_kwargs,
                )
            )
            synth_tasks.append(t)
            synth_queue.put_nowait(t)

        oral_reminder_holder: dict[str, Any] = {"saved": None}

        async def _maybe_persist_oral_reminder_early() -> None:
            if (
                oral_reminder_holder["saved"] is not None
                or identity.is_guest
                or is_silent_comfort
                or is_hd_followup
                or dynamic_state["l3_degraded"]
                or has_create_reminder_effect(last_response_meta)
            ):
                return
            parsed_rem = parse_oral_reminder_intent(query_text, "".join(spoken_sentences))
            if parsed_rem is None:
                return
            try:
                saved_rem = await layer3_client.create_gateway_reminder(
                    device_id=conn.device_id,
                    user_id=identity.user_id,
                    text=parsed_rem["text"],
                    trigger_time_iso=parsed_rem["trigger_time_iso"],
                    reminder_type="strong",
                    related_session_id=conn.l3_session_id,
                )
                oral_reminder_holder["saved"] = saved_rem
                logger.info(
                    "[%s] Turn #%d deterministic oral reminder fallback persisted at SSE end: id=%s text=%r trigger=%s",
                    conn.device_id,
                    turn_id,
                    saved_rem.get("id"),
                    parsed_rem["text"],
                    parsed_rem["trigger_time_iso"],
                )
            except Exception as exc:
                logger.warning("[%s] Oral reminder fallback persistence skipped: %s", conn.device_id, exc)

        async def _apply_voice_hint(selected: str | None) -> None:
            nonlocal oral_voice_locked_in_turn, voice_switch_source
            source = "model"
            if selected is None:
                # 兼容旧版和离线 WF1。模型明确给出 keep 时尊重其决定。
                fallback = detect_oral_voice_switch_intent(asr.text)
                selected = fallback[0] if fallback else None
                source = "local_fallback"
            if selected not in ("loli", "cub", "gentle", "youth"):
                return

            saved = await layer3_client.update_gateway_user_config(
                device_id=conn.device_id,
                user_id=identity.user_id,
                is_guest=identity.is_guest,
                voice_id=selected,
            )
            if saved.get("voice_id") != selected:
                raise Layer3ClientError("Voice change was not acknowledged")

            # 在提交首句 TTS 前锁定整轮音色，防止并行生成的 response_meta 带回旧值。
            oral_voice_locked_in_turn = selected
            voice_switch_source = source
            conn.voice_id = selected
            device_ws_bridge.update_cached_voice_id(conn.device_id, selected)
            dynamic_state["voice"] = selected
            logger.info(
                "[%s] Turn #%d pre-speech voice switch source=%s voice_id=%s edge=%s",
                conn.device_id, turn_id, source, selected, resolve_voice_profile(selected).edge_voice,
            )

        async def _l3_sse_producer() -> None:
            l3_turn_key: str | None = None
            got_first_delta = False
            can_switch_voice = not (identity.is_guest or is_silent_comfort or is_hd_followup)
            completed = False
            try:
                async for ev_name, ev_data in layer3_client.stream_chat(
                    device_id=conn.device_id,
                    hardware_session_id=conn.session_id,
                    identity=identity,
                    text=query_text,
                    trigger_source=effective_trigger_source,
                    multimodal=multimodal_payload,
                    attachments=attachments_payload or None,
                    device_context=dev_ctx,
                ):
                    if ev_name == "message_start":
                        if ev_data.get("is_guest"):
                            can_switch_voice = False
                        new_sid = ev_data.get("session_id")
                        if new_sid and conn.l3_session_id and new_sid != conn.l3_session_id:
                            conn.turn_in_session = 1
                        conn.l3_session_id = new_sid or conn.l3_session_id
                        l3_turn_key = ev_data.get("turn_id") or ev_data.get("assistant_message_id")
                        if not oral_voice_locked_in_turn:
                            start_vid = ev_data.get("voice_id")
                            if isinstance(start_vid, str) and start_vid.strip():
                                conn.voice_id = start_vid.strip()
                                dynamic_state["voice"] = conn.voice_id
                                dynamic_state["rate"] = tts_rate_for_expression(
                                    dynamic_state.get("expression_hint") or conn.last_expression,
                                    voice_id=conn.voice_id,
                                )
                        conn.touch_dialogue_activity()

                    elif ev_name == "expression_hint":
                        if can_switch_voice and not got_first_delta:
                            can_switch_voice = False
                            await _apply_voice_hint(ev_data.get("switch_voice"))
                        hint_expr = str(ev_data.get("expression") or ev_data.get("emotion") or "").strip()
                        if hint_expr:
                            conn.last_expression = hint_expr
                            dynamic_state["expression_hint"] = hint_expr
                            dynamic_state["rate"] = tts_rate_for_expression(
                                hint_expr,
                                voice_id=str(dynamic_state["voice"]),
                            )
                            await conn.send_json_safe(
                                {
                                    "type": "baize.ui_state",
                                    "state": "speaking",
                                    "turn_id": ev_data.get("request_id") or l3_turn_key,
                                    "expression": hint_expr,
                                    "emotion": hint_expr,
                                }
                            )
                            logger.info(
                                "[%s] Turn #%d pre-speech expression_hint -> %s (rate=%s)",
                                conn.device_id,
                                turn_id,
                                hint_expr,
                                dynamic_state["rate"],
                            )

                    elif ev_name == "text_delta":
                        delta = str(ev_data.get("text") or "")
                        if delta:
                            await conn.watch.reply(turn_id, delta)
                        if delta and not got_first_delta:
                            got_first_delta = True
                            dynamic_state["l3_first_token_ms"] = round(
                                (time.perf_counter() - turn_t0) * 1000.0, 1
                            )
                        for sentence in splitter.feed(delta):
                            _enqueue_sentence(sentence)

                    elif ev_name == "control_cmd":
                        tkey = ev_data.get("turn_id") or ev_data.get("request_id") or l3_turn_key
                        payload = ev_data.get("payload") or {}
                        emo = payload.get("emotion") or payload.get("expression") or payload.get("state")
                        if emo:
                            dynamic_state["rate"] = tts_rate_for_expression(
                                str(emo),
                                voice_id=str(dynamic_state["voice"]),
                            )
                        acu_ok, wuyin_defer = await _dispatch_downlink_control(
                            conn,
                            str(tkey) if tkey else None,
                            emotion=str(emo) if emo else None,
                            action_card_code=payload.get("action_card_code"),
                            play_audio=payload.get("play_audio"),
                            user_text=query_text,
                        )
                        if acu_ok:
                            healing_turn_state["acupoint_sent"] = True
                            healing_turn_state["acupoint_code"] = payload.get("action_card_code")
                        if wuyin_defer is not None:
                            prev_legacy = (
                                healing_turn_state["post_tts_wuyin_ctrl"].get("_legacy_audio_cmd")
                                if isinstance(healing_turn_state["post_tts_wuyin_ctrl"], dict)
                                else None
                            )
                            if prev_legacy and "_legacy_audio_cmd" not in wuyin_defer:
                                wuyin_defer = dict(wuyin_defer)
                                wuyin_defer["_legacy_audio_cmd"] = prev_legacy
                            healing_turn_state["post_tts_wuyin_ctrl"] = wuyin_defer

                    elif ev_name == "response_meta":
                        last_response_meta.update(ev_data)
                        tkey = ev_data.get("turn_id") or ev_data.get("request_id") or l3_turn_key
                        v_id = ev_data.get("voice_id")
                        if not oral_voice_locked_in_turn and isinstance(v_id, str) and v_id:
                            conn.voice_id = v_id
                            dynamic_state["voice"] = v_id
                        emo = ev_data.get("expression") or ev_data.get("emotion")
                        dynamic_state["rate"] = tts_rate_for_expression(
                            str(emo) if emo else None,
                            ev_data.get("suggested_tts_rate"),
                            voice_id=str(dynamic_state["voice"]),
                        )
                        play_fx = ev_data.get("play_audio")
                        if play_fx is None:
                            for raw_fx in ev_data.get("side_effects") or []:
                                if isinstance(raw_fx, dict) and raw_fx.get("type") == "play_audio":
                                    play_fx = raw_fx
                                    break
                        acu_ok, wuyin_defer = await _dispatch_downlink_control(
                            conn,
                            str(tkey) if tkey else None,
                            emotion=str(emo) if emo else None,
                            action_card_code=ev_data.get("action_card_code"),
                            play_audio=play_fx,
                            user_text=query_text,
                        )
                        if acu_ok:
                            healing_turn_state["acupoint_sent"] = True
                            healing_turn_state["acupoint_code"] = ev_data.get("action_card_code")
                        if wuyin_defer is not None:
                            prev_legacy = (
                                healing_turn_state["post_tts_wuyin_ctrl"].get("_legacy_audio_cmd")
                                if isinstance(healing_turn_state["post_tts_wuyin_ctrl"], dict)
                                else None
                            )
                            if prev_legacy and "_legacy_audio_cmd" not in wuyin_defer:
                                wuyin_defer = dict(wuyin_defer)
                                wuyin_defer["_legacy_audio_cmd"] = prev_legacy
                            healing_turn_state["post_tts_wuyin_ctrl"] = wuyin_defer
                        eff_meta = dict(ev_data)
                        has_l3_wake_fx = bool(eff_meta.get("rename_wake_word")) or any(
                            isinstance(fx, dict)
                            and fx.get("type") == "rename_wake_word"
                            and fx.get("wake_word")
                            for fx in (eff_meta.get("side_effects") or [])
                        )
                        if not identity.is_guest and not has_l3_wake_fx:
                            fallback_wake = oral_wake_candidate or detect_oral_wake_word_rename(
                                query_text, "".join(spoken_sentences)
                            )
                            if fallback_wake:
                                eff_meta["rename_wake_word"] = fallback_wake

                                async def _persist_oral_wake_bg(uid: str | None, ww: str) -> None:
                                    try:
                                        await layer3_client.update_gateway_user_config(
                                            device_id=conn.device_id,
                                            user_id=uid,
                                            is_guest=False,
                                            wake_word=ww,
                                        )
                                    except Exception as exc:
                                        logger.warning(
                                            "[%s] Persist fallback oral wake_word=%s skipped: %s",
                                            conn.device_id,
                                            ww,
                                            exc,
                                        )

                                asyncio.create_task(_persist_oral_wake_bg(identity.user_id, fallback_wake))
                        oral_wake_synced_in_turn = str(eff_meta.get("rename_wake_word") or "") or None
                        await _dispatch_oral_config_effects(
                            conn,
                            str(tkey) if tkey else None,
                            eff_meta,
                        )

                    elif ev_name == "error":
                        await conn.watch.reply(turn_id, status="offline")
                    elif ev_name == "message_end":
                        completed = True
                        for tail in splitter.flush():
                            _enqueue_sentence(tail)

                for tail in splitter.flush():
                    _enqueue_sentence(tail)
                await conn.watch.reply(turn_id, status="end" if completed else "offline")
                await _maybe_persist_oral_reminder_early()

            except asyncio.CancelledError:
                raise
            except (Layer3ClientError, Exception) as exc:
                logger.warning("[%s] L3 SSE unavailable (%s), degrading to local reply", conn.device_id, exc)
                dynamic_state["l3_degraded"] = True
                await conn.watch.reply(turn_id, "" if got_first_delta else _L3_OFFLINE_FALLBACK_TEXT, status="offline")
                for tail in splitter.flush():
                    _enqueue_sentence(tail)
                if dynamic_state["sentences_count"] == 0:
                    await conn.send_json_safe(
                        {"type": "baize.ui_state", "expression": "empathetic", "emotion": "empathetic"}
                    )
                    _enqueue_sentence(
                        _SILENT_COMFORT_OFFLINE_TEXT
                        if is_silent_comfort
                        else _L3_OFFLINE_FALLBACK_TEXT
                    )
            finally:
                synth_queue.put_nowait(None)

        producer_task = asyncio.create_task(_l3_sse_producer())

        # 5. 跨分句共享同一条 60ms 单调时钟连续推流（所有分句播完前绝不提前发 tts stop！）
        encoder = OpusFrameEncoder(
            sample_rate=settings.sample_rate,
            channels=settings.channels,
            frame_duration_ms=settings.frame_duration_ms,
            bitrate=settings.opus_bitrate,
        )
        tts_started = False
        global_frame_idx = 0
        pacer_t0 = 0.0
        ttfa_ms = 0.0
        tts_sources: list[str] = []
        frame_sec = settings.frame_duration_ms / 1000.0
        prebuf = settings.prebuffer_frames

        async def _send_opus_packets(packets: list[bytes]) -> bool:
            nonlocal global_frame_idx
            for opus_bytes in packets:
                if pace_realtime and global_frame_idx >= prebuf:
                    target_t = pacer_t0 + (global_frame_idx - prebuf + 1) * frame_sec
                    delay = target_t - time.perf_counter()
                    if delay > 0:
                        await asyncio.sleep(delay)
                wire = pack_bp2_opus(
                    opus_bytes,
                    timestamp_ms=global_frame_idx * settings.frame_duration_ms,
                )
                if not await conn.send_bytes_safe(wire):
                    return False
                global_frame_idx += 1
            return True

        offline_fallback_played = False
        while True:
            next_synth_task = await synth_queue.get()
            if next_synth_task is None:
                break

            sent_text, sent_pcm, sent_src = await next_synth_task
            if sent_src == "local-fallback-short":
                if offline_fallback_played:
                    continue
                offline_fallback_played = True
            if sent_pcm.size == 0:
                continue
            if sent_src not in tts_sources:
                tts_sources.append(sent_src)

            # 分句间 flush_pad=False，由 OpusFrameEncoder._residual 无缝拼接采样点消除句间咔哒爆音
            opus_packets = encoder.encode_pcm_stream(sent_pcm, flush_pad=False)

            if not tts_started:
                if not await conn.send_json_safe(
                    {"session_id": conn.session_id, "type": "tts", "state": "start"}
                ):
                    return
                tts_started = True
                pacer_t0 = time.perf_counter()
                ttfa_ms = round((pacer_t0 - turn_t0) * 1000.0, 1)
                logger.info(
                    "[%s] Turn #%d FIRST AUDIO (TTFA) = %.1fms (ASR=%.1fms, L3_TTFT=%.1fms, src=%s, first_sent=%r)",
                    conn.device_id,
                    turn_id,
                    ttfa_ms,
                    asr_done_ms,
                    dynamic_state["l3_first_token_ms"],
                    sent_src,
                    sent_text,
                )

            if not healing_turn_state["acupoint_sent"]:
                live_acu = detect_acupoint_in_reply_text(sent_text, query_text)
                if live_acu is not None:
                    healing_turn_state["acupoint_sent"] = True
                    healing_turn_state["acupoint_code"] = live_acu["code"]
                    await conn.send_json_safe(live_acu)
                    logger.info(
                        "[%s] Turn #%d sentence-sync dispatched baize.acupoint_card: code=%s (%s)",
                        conn.device_id,
                        turn_id,
                        live_acu["code"],
                        live_acu["name"],
                    )

            if not await conn.send_json_safe(
                {
                    "session_id": conn.session_id,
                    "type": "tts",
                    "state": "sentence_start",
                    "text": sent_text,
                }
            ):
                return

            if not await _send_opus_packets(opus_packets):
                return

        if producer_task is not None:
            await producer_task

        # 冲刷最后一句话末尾不足 60ms (960 samples) 的采样尾巴，最后才发唯一一条 tts stop
        tail_packets = encoder.encode_pcm_stream(np.empty(0, dtype=np.int16), flush_pad=True)
        if tts_started and tail_packets:
            if not await _send_opus_packets(tail_packets):
                return

        full_assistant_text = "".join(spoken_sentences)

        # 预结算本轮收尾五音伴眠指令（legacy baize.audio_cmd 在 tts:stop 紧邻前下发以保持兼容且确保板端已处于 SPEAKING 尾声，baize.wuyin_ctrl 在 tts:stop 后紧随下发）
        final_wuyin_ctrl: dict[str, Any] | None = healing_turn_state["post_tts_wuyin_ctrl"]
        legacy_audio_cmd: dict[str, Any] | None = None
        if isinstance(final_wuyin_ctrl, dict) and "_legacy_audio_cmd" in final_wuyin_ctrl:
            final_wuyin_ctrl = dict(final_wuyin_ctrl)
            legacy_audio_cmd = final_wuyin_ctrl.pop("_legacy_audio_cmd", None)
        if not healing_turn_state["wuyin_stopped_in_turn"]:
            oral_wuyin = detect_oral_wuyin_intent(query_text, full_assistant_text)
            if final_wuyin_ctrl is None and oral_wuyin is not None:
                final_wuyin_ctrl = oral_wuyin
            elif (
                final_wuyin_ctrl is not None
                and final_wuyin_ctrl.get("action") == "play"
            ):
                explicit_user_track = pick_explicit_wuyin_track(query_text)
                if explicit_user_track:
                    final_wuyin_ctrl = dict(final_wuyin_ctrl)
                    final_wuyin_ctrl["track_code"] = explicit_user_track
                    if legacy_audio_cmd is not None:
                        legacy_audio_cmd = dict(legacy_audio_cmd)
                        legacy_audio_cmd["track"] = normalize_wuyin_track(explicit_user_track)
                if oral_wuyin is not None and oral_wuyin.get("fade_minutes") in {15, 30, 60}:
                    if str(oral_wuyin["fade_minutes"]) in query_text:
                        final_wuyin_ctrl = dict(final_wuyin_ctrl)
                        final_wuyin_ctrl["fade_minutes"] = oral_wuyin["fade_minutes"]

        if legacy_audio_cmd is not None:
            await conn.send_json_safe(legacy_audio_cmd)

        if tts_started:
            await conn.send_json_safe(
                {"session_id": conn.session_id, "type": "tts", "state": "stop"}
            )

        # 6.4 防 LLM 漏吐 [[CMD]] 确定性补强（Task 2.1）：
        # (a) 若回复正文明确建议按揉预设保健穴位但尚未下发，自动补发 baize.acupoint_card
        if not healing_turn_state["acupoint_sent"]:
            fallback_acu = detect_acupoint_in_reply_text(full_assistant_text, query_text)
            if fallback_acu is not None:
                healing_turn_state["acupoint_sent"] = True
                healing_turn_state["acupoint_code"] = fallback_acu["code"]
                await conn.send_json_safe(fallback_acu)
                logger.info(
                    "[%s] Turn #%d deterministic fallback dispatched baize.acupoint_card: code=%s (%s)",
                    conn.device_id,
                    turn_id,
                    fallback_acu["code"],
                    fallback_acu["name"],
                )

        # (b) 在 tts:stop 发送完毕后下发 baize.wuyin_ctrl（确保简短回应播完即刻开启本地五音伴眠，绝不被 tts:start/stop 误杀！）
        if final_wuyin_ctrl is not None:
            await conn.send_json_safe(final_wuyin_ctrl)
            logger.info(
                "[%s] Turn #%d post-tts:stop dispatched baize.wuyin_ctrl: action=%s track=%s fade=%sm",
                conn.device_id,
                turn_id,
                final_wuyin_ctrl.get("action"),
                final_wuyin_ctrl.get("track_code"),
                final_wuyin_ctrl.get("fade_minutes"),
            )

        # 6.5 若前置关键词未命中，但白泽在回复中明确口头答应了主人“把眼睛合上啦/睁开眼睛啦”，执行后置兜底同步
        if not identity.is_guest:
            oral_vp_post = detect_oral_vision_privacy_intent(
                query_text, "".join(spoken_sentences)
            )
            if oral_vp_post is not None and oral_vp_post != conn.vision_privacy:
                conn.vision_privacy = oral_vp_post
                if not oral_vp_post:
                    conn.pending_hd_context = None
                await conn.send_json_safe(
                    {"type": "baize.config_sync", "vision_privacy": oral_vp_post}
                )
                logger.info(
                    "[%s] Turn #%d post-reply oral vision_privacy sync -> vision_privacy=%s",
                    conn.device_id,
                    turn_id,
                    oral_vp_post,
                )

        # 6.6 口头约定定时提醒的确定性落库保障（已在 SSE message_end 提前持久化防打断丢失，此处兜底二次确认）
        await _maybe_persist_oral_reminder_early()
        oral_reminder_saved: dict[str, Any] | None = oral_reminder_holder["saved"]

        # 7. 高清望诊自动闭环：在本轮引导语音 tts:stop 播完后下发 baize.capture_hd（留出 ~1.2s 对准稳定窗口）
        need_hd, hd_reason = should_trigger_hd_capture(
            vision_privacy=conn.vision_privacy,
            current_trigger_source=effective_trigger_source,
            response_meta=last_response_meta,
            user_text=query_text,
            assistant_text="".join(spoken_sentences),
        )
        if need_hd:
            conn.pending_hd_context = {
                "turn_seq": turn_id,
                "question": query_text,
                "identity": identity,
                "reason": hd_reason,
                "requested_at": time.monotonic(),
            }
            await conn.send_json_safe(
                {
                    "type": "baize.capture_hd",
                    "action": "capture_hd",
                    "resolution": "640x480",
                    "delay_ms": 1200,
                    "turn_seq": turn_id,
                    "reason": hd_reason,
                }
            )
            logger.info(
                "[%s] Turn #%d tts:stop sent -> dispatched baize.capture_hd (delay=1200ms, reason=%s)",
                conn.device_id,
                turn_id,
                hd_reason,
            )

        conn.touch_dialogue_activity()
        if full_assistant_text:
            conn.last_assistant_spoke_mono = time.monotonic()
            conn.last_assistant_text = full_assistant_text
        conn.last_turn_metrics = {
            "turn_id": turn_id,
            "trigger_source": effective_trigger_source,
            "user_text": asr.text,
            "assistant_text": full_assistant_text,
            "identity_user_id": identity.user_id,
            "identity_is_guest": identity.is_guest,
            "identity_source": identity.source,
            "identity_confidence": identity.confidence,
            "voice_id": conn.voice_id,
            "resolved_edge_voice": resolve_voice_profile(conn.voice_id).edge_voice,
            "oral_voice_switched": oral_voice_locked_in_turn,
            "voice_switch_source": voice_switch_source,
            "vision_mode": vision_settlement.mode,
            "vision_anchors": vision_settlement.anchors_used,
            "vision_sent_to_llm": bool(uploaded_image_urls),
            "vision_send_reason": vision_send_reason,
            "vision_urls": uploaded_image_urls,
            "hd_capture_triggered": need_hd,
            "oral_reminder_fallback": oral_reminder_saved,
            "paralinguistic_emotion": asr.paralinguistic_emotion,
            "speech_pace": asr.speech_pace,
            "asr_ms": round(asr_done_ms, 1),
            "l3_first_token_ms": dynamic_state["l3_first_token_ms"],
            "ttfa_ms": ttfa_ms,
            "sentences": dynamic_state["sentences_count"],
            "opus_frames": global_frame_idx,
            "tts_sources": tts_sources,
            "l3_degraded": dynamic_state["l3_degraded"],
            "expression_hint": dynamic_state.get("expression_hint"),
            "expression": conn.last_expression,
        }
        logger.info(
            "[%s] Turn #%d completed cleanly: sentences=%d frames=%d (%.2fs) TTFA=%.1fms",
            conn.device_id,
            turn_id,
            dynamic_state["sentences_count"],
            global_frame_idx,
            global_frame_idx * frame_sec,
            ttfa_ms,
        )

    except asyncio.CancelledError:
        logger.info(
            "[%s] Turn #%d pipeline aborted (<5ms clean cancel of L3 SSE + TTS queue)",
            conn.device_id,
            turn_id,
        )
        raise
    except Exception as exc:
        logger.exception("[%s] Turn #%d unexpected pipeline error: %s", conn.device_id, turn_id, exc)
        await conn.send_json_safe({"session_id": conn.session_id, "type": "tts", "state": "stop"})
    finally:
        if producer_task is not None and not producer_task.done():
            producer_task.cancel()
        for t in synth_tasks:
            if not t.done():
                t.cancel()


@app.websocket("/ws/baize")
async def ws_baize_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    device_id = (
        websocket.headers.get("device-id")
        or websocket.query_params.get("device_id")
        or "unknown-esp32s3"
    )
    client_id = websocket.headers.get("client-id") or "unknown-client"
    proto_ver = websocket.headers.get("protocol-version") or "2"
    pace_realtime = websocket.query_params.get("fast_test") != "1"

    conn = DeviceConnection(
        websocket,
        device_id=device_id,
        client_id=client_id,
        pace_realtime=pace_realtime,
    )
    cached_vid = device_ws_bridge.get_cached_voice_id(device_id)
    if cached_vid:
        conn.voice_id = cached_vid
    prev = active_devices.get(device_id)
    if prev is not None and prev is not conn:
        prev.cancel_active_turn("device_reconnected")
        await prev.watch.aclose()
    active_devices[device_id] = conn
    device_ws_bridge.ensure_device_bridge(device_id)

    logger.info(
        "L1 Device connected: device_id=%s client_id=%s proto_v=%s session_id=%s",
        device_id,
        client_id,
        proto_ver,
        conn.session_id,
    )

    try:
        while True:
            msg = await websocket.receive()
            msg_type = msg.get("type")
            if msg_type == "websocket.disconnect":
                break

            text_data = msg.get("text")
            bytes_data = msg.get("bytes")

            if text_data is not None:
                try:
                    data = json.loads(text_data)
                except json.JSONDecodeError:
                    logger.warning("[%s] Ignored malformed JSON: %s", device_id, text_data[:120])
                    continue

                if not isinstance(data, dict):
                    continue
                ev_type = data.get("type")
                if reminder_manager.is_playing_one_shot(device_id) and ev_type in (
                    "abort", "listen", "baize.fortune_req",
                ):
                    continue
                if await conn.watch.handle(data):
                    continue
                if ev_type == "hello":
                    hello_resp = {
                        "type": "hello",
                        "transport": "websocket",
                        "session_id": conn.session_id,
                        "audio_params": {
                            "format": "opus",
                            "sample_rate": settings.sample_rate,
                            "channels": settings.channels,
                            "frame_duration": settings.frame_duration_ms,
                        },
                    }
                    await conn.send_json_safe(hello_resp)
                    # Demo Round: capability-negotiated (features.watch_face / screen_mirror) RTC time sync +
                    # real L3 memory stars for the watch dial — legacy clients see zero extra frames
                    feats = data.get("features") if isinstance(data.get("features"), dict) else {}
                    conn.supports_watch_face = bool(feats.get("watch_face"))
                    screen_mirror_hub.register_device(device_id, conn.send_json_safe)
                    if conn.supports_watch_face:
                        await conn.send_json_safe(build_time_sync_message())
                        asyncio.create_task(_push_stars_sync(conn, reason="hello"))
                    cached_cfg = device_ws_bridge.get_cached_board_config(device_id)
                    if cached_cfg is not None and len(cached_cfg) > 1:
                        if isinstance(cached_cfg.get("vision_privacy"), bool):
                            conn.vision_privacy = bool(cached_cfg["vision_privacy"])
                        await conn.send_json_safe(cached_cfg)
                    asyncio.create_task(biometric_engine.sync_device_gallery(device_id))
                    logger.info(
                        "[%s] Handshake 'hello' completed! client_features=%s session_id=%s",
                        device_id,
                        data.get("features"),
                        conn.session_id,
                    )

                elif ev_type == "baize.ping":
                    await conn.send_json_safe(
                        {"type": "baize.pong", "ts_ms": int(time.time() * 1000)}
                    )

                elif ev_type in {"watch.popup_action", "command_ack"}:
                    asyncio.create_task(device_ws_bridge._send_ws_json(device_id, data))

                elif ev_type == "baize.vision_meta":
                    if conn.vision_privacy:
                        conn.vision.handle_vision_meta(data, default_turn_seq=conn.turn_seq)

                elif ev_type == "baize.telemetry":
                    conn.telemetry_snapshot = dict(data)
                    records = conn.telemetry.ingest_telemetry(data)
                    for rec in records:
                        asyncio.create_task(_persist_telemetry_bg(conn, rec))
                    now_mono = time.monotonic()
                    last_push = getattr(conn, "_last_live_ws_telemetry_mono", 0.0)
                    has_finger = bool(data.get("finger_on") or data.get("heart_rate_bpm"))
                    if (now_mono - last_push) >= (3.0 if has_finger else 8.0):
                        setattr(conn, "_last_live_ws_telemetry_mono", now_mono)
                        live_ctx = conn.telemetry.build_device_context(vision_privacy=conn.vision_privacy)
                        asyncio.create_task(
                            device_ws_bridge.send_live_telemetry_event(
                                device_id,
                                {
                                    "temperature_c": live_ctx.get("temperature_c"),
                                    "humidity_pct": live_ctx.get("humidity_pct"),
                                    "heart_rate_bpm": live_ctx.get("heart_rate_bpm"),
                                    "spo2_pct": live_ctx.get("spo2_pct"),
                                    "ambient_lux": live_ctx.get("ambient_lux"),
                                    "is_dark_env": live_ctx.get("is_dark_env"),
                                },
                            )
                        )

                elif ev_type == "baize.sensor_event":
                    conn.telemetry.ingest_sensor_event(data)
                    ev_name = str(data.get("event") or "").strip()
                    logger.info(
                        "[%s] Sensor event: event=%s sub_type=%s has_image=%s ps_raw=%s als_lux=%s",
                        device_id,
                        ev_name,
                        data.get("sub_type"),
                        data.get("has_image"),
                        data.get("ps_raw"),
                        data.get("als_lux"),
                    )
                    if ev_name in {"poke", "stroke"}:
                        asyncio.create_task(_forward_poke_stroke_bg(conn, ev_name))
                    elif ev_name == "demo_stats":
                        _last_board_demo_stats.clear()
                        _last_board_demo_stats.update({**data, "rx_ts": time.time()})
                    elif ev_name == "silent_comfort":
                        if not conn.listening_active and not reminder_manager.is_playing_one_shot(device_id):
                            conn.pending_hd_context = None
                            conn.cancel_active_turn("silent_comfort_start")
                            conn.turn_seq += 1
                            conn.turn_task = asyncio.create_task(
                                _execute_dialogue_turn(
                                    conn,
                                    conn.turn_seq,
                                    pace_realtime=pace_realtime,
                                    silent_comfort_event=dict(data),
                                )
                            )

                elif ev_type == "baize.fortune_req":
                    conn.telemetry.record_fortune_request()
                    logger.info(
                        "[%s] Fortune request received: trigger=%s solar_term=%s",
                        device_id,
                        data.get("trigger"),
                        data.get("solar_term"),
                    )
                    if not conn.listening_active:
                        conn.pending_hd_context = None
                        conn.cancel_active_turn("fortune_req_start")
                        conn.turn_seq += 1
                        conn.turn_task = asyncio.create_task(
                            _execute_fortune_turn(
                                conn,
                                conn.turn_seq,
                                dict(data),
                                pace_realtime=pace_realtime,
                            )
                        )

                elif ev_type == "baize.breath_done":
                    breath_rec = conn.telemetry.record_breath_done(data)
                    logger.info(
                        "[%s] Mindful 4-7-8 breathing completed: cycles=%s dur=%ss before=%s -> after=%s BPM spo2=%s%%",
                        device_id,
                        data.get("cycles"),
                        data.get("duration_sec"),
                        data.get("before_bpm"),
                        data.get("after_bpm"),
                        data.get("spo2_pct"),
                    )
                    asyncio.create_task(_persist_telemetry_bg(conn, breath_rec))

                elif ev_type == "baize.interaction":
                    logger.info("[%s] Interaction event: %s", device_id, data)
                    if data.get("action") == "breath_done":
                        breath_rec = conn.telemetry.record_breath_done(data)
                        asyncio.create_task(_persist_telemetry_bg(conn, breath_rec))

                elif ev_type == "baize.session_end":
                    try:
                        await _close_device_l3_session(conn, reason="device_session_end")
                    except Exception as exc:
                        logger.warning("[%s] baize.session_end close failed: %s", device_id, exc)

                elif ev_type == "baize.pair_request":
                    logger.info("[%s] Received board baize.pair_request (trigger=%s)", device_id, data.get("trigger"))
                    asyncio.create_task(pairing_manager.start_pairing(device_id))

                elif ev_type == "baize.reminder_ack":
                    reminder_manager.on_board_reminder_ack(device_id, data)

                elif ev_type == "baize.screen_mirror":
                    await screen_mirror_hub.handle_device_message(device_id, data, conn.send_json_safe)

                elif ev_type == "abort":
                    reason = data.get("reason", "unknown")
                    conn.pending_hd_context = None
                    conn.cancel_active_turn(f"client_abort:{reason}")
                    conn.watch.abort()
                    conn.listening_active = False

                elif ev_type == "listen":
                    state = data.get("state")
                    if state == "detect":
                        wake_text = data.get("text", "")
                        logger.info("[%s] Wake event detected: '%s'", device_id, wake_text)
                        reminder_manager.on_user_presence_activity(device_id, mode="wake")
                        conn.pending_hd_context = None
                        conn.cancel_active_turn(f"wake_detect:{wake_text}")
                    elif state == "start":
                        conn.pending_hd_context = None
                        conn.cancel_active_turn("new_listen_start")
                        conn.turn_seq += 1
                        conn.vision.start_new_turn(conn.turn_seq)
                        conn.decoder = OpusFrameDecoder(settings.sample_rate)
                        conn.vad.reset()
                        conn.listening_active = True
                        await conn.watch.begin(conn.turn_seq)
                        conn.touch_dialogue_activity()
                        logger.info(
                            "[%s] Turn #%d LISTENING started (mode=%s)",
                            device_id,
                            conn.turn_seq,
                            data.get("mode"),
                        )
                    elif state == "stop":
                        if conn.listening_active:
                            conn.listening_active = False
                            turn_id = conn.turn_seq
                            logger.info("[%s] Turn #%d client sent listen:stop", device_id, turn_id)
                            conn.turn_task = asyncio.create_task(
                                _execute_dialogue_turn(
                                    conn,
                                    turn_id,
                                    pace_realtime=pace_realtime,
                                )
                            )

                else:
                    logger.info("[%s] JSON control event: %s", device_id, data)

            elif bytes_data is not None:
                bp_type = BP2_TYPE_OPUS
                bp_res = 0
                bp_ts = 0
                payload = bytes_data
                try:
                    if len(bytes_data) >= 16:
                        ver, parsed_type, parsed_res, parsed_ts, parsed_payload = unpack_bp2_frame(bytes_data)
                        if ver == 2:
                            bp_type = parsed_type
                            bp_res = parsed_res
                            bp_ts = parsed_ts
                            payload = parsed_payload
                except ValueError:
                    payload = bytes_data

                # 图像扩展帧（T0/T1/T2/T3/hd/test）可在 LISTENING、SPEAKING 或 IDLE 任意阶段异步送达
                if bp_type == BP2_TYPE_JPEG:
                    if conn.vision_privacy:
                        conn.vision.handle_vision_binary_chunk(
                            reserved=bp_res,
                            timestamp_ms=bp_ts,
                            payload=payload,
                            default_turn_seq=conn.turn_seq,
                        )
                    continue

                if not conn.listening_active or bp_type != BP2_TYPE_OPUS:
                    continue

                pcm = conn.decoder.decode_packet(payload)
                if pcm.size == 0:
                    continue

                ended = conn.vad.feed_pcm(pcm)
                if not ended:
                    conn.watch.maybe_partial(conn.turn_seq, conn.vad)
                if ended:
                    conn.listening_active = False
                    turn_id = conn.turn_seq
                    logger.info(
                        "[%s] Turn #%d server VAD detected end-of-speech (spoken=%.2fs, total=%.2fs)",
                        device_id,
                        turn_id,
                        conn.vad.spoken_duration_sec,
                        conn.vad.total_duration_sec,
                    )
                    conn.turn_task = asyncio.create_task(
                        _execute_dialogue_turn(
                            conn,
                            turn_id,
                            pace_realtime=pace_realtime,
                        )
                    )

    except WebSocketDisconnect:
        logger.info("L1 Device disconnected: device_id=%s", device_id)
    except Exception as exc:
        logger.exception("WebSocket error for device_id=%s: %s", device_id, exc)
    finally:
        conn.cancel_active_turn("ws_closed")
        await conn.watch.aclose()
        if active_devices.get(device_id) is conn:
            active_devices.pop(device_id, None)
            try:
                await screen_mirror_hub.device_disconnected(device_id)
            except Exception as exc:  # pragma: no cover
                logger.warning("[%s] screen mirror cleanup skipped: %s", device_id, exc)


# ============================================================================
# Demo Round: KEY3 on-demand PC real-time screen mirror (/screen + /ws/screen-viewer)
# ============================================================================
_SCREEN_HTML_PATH = Path(__file__).resolve().parent / "static" / "screen.html"


@app.get("/screen", response_class=HTMLResponse)
async def screen_page() -> HTMLResponse:
    return HTMLResponse(_SCREEN_HTML_PATH.read_text(encoding="utf-8"))


@app.websocket("/ws/screen-viewer")
async def ws_screen_viewer(websocket: WebSocket) -> None:
    await websocket.accept()

    async def _send(msg: Any) -> None:
        if isinstance(msg, (bytes, bytearray)):
            await websocket.send_bytes(bytes(msg))
        else:
            await websocket.send_text(str(msg))

    await screen_mirror_hub.add_viewer(websocket, _send)
    logger.info("Screen viewer connected (viewers=%d)", len(screen_mirror_hub.viewers))
    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover
        logger.info("Screen viewer error: %s", exc)
    finally:
        await screen_mirror_hub.remove_viewer(websocket)
        logger.info("Screen viewer disconnected (viewers=%d)", len(screen_mirror_hub.viewers))


@app.get("/screen/snapshot.png")
async def screen_snapshot(scale: int = 3) -> Response:
    scale = max(1, min(4, int(scale)))
    return Response(content=screen_mirror_hub.assembler.png_bytes(scale=scale), media_type="image/png")


@app.get("/debug/screen-mirror")
async def debug_screen_mirror() -> dict[str, Any]:
    st = screen_mirror_hub.status()
    st["board_demo_stats"] = dict(_last_board_demo_stats)
    st["last_stars_sync"] = {
        k: _last_stars_sync.get(k) for k in ("reason", "source", "real_count", "demo_count", "total", "ts")
    }
    return {"ok": True, **st}


class MirrorCaptureRequest(BaseModel):
    name: str = "mirror_capture.png"
    scale: int = 1


@app.post("/debug/mirror-capture")
async def debug_mirror_capture(req: MirrorCaptureRequest) -> dict[str, Any]:
    safe = Path(req.name).name or "mirror_capture.png"
    if not safe.lower().endswith(".png"):
        safe += ".png"
    p = screen_mirror_hub.assembler.save_png(_MIRROR_RUNTIME_DIR / safe, scale=max(1, min(4, req.scale)))
    return {"ok": True, "path": str(p), "frames": screen_mirror_hub.assembler.frames}


class StarsSyncDebugRequest(BaseModel):
    device_id: str = settings.default_device_id


@app.post("/debug/stars-sync")
async def debug_stars_sync(req: StarsSyncDebugRequest) -> dict[str, Any]:
    conn = active_devices.get(req.device_id)
    if conn is None:
        raise HTTPException(status_code=404, detail="device not connected")
    msg = await _push_stars_sync(conn, reason="debug")
    return {"ok": True, "message": msg}
