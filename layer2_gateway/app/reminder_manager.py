"""约定提醒默认完整播报一次，允许亮屏。惊喜关怀保留暗光拦截。

显式要求应答的旧调用仍可开启响应窗口及阶梯重试。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import logging
import time
from typing import TYPE_CHECKING, Any

from app.config import settings
from app.tts_responder import synthesize_sentence_pcm16

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger("baize.l2.reminder")


@dataclass
class ActiveReminderContext:
    device_id: str
    command_id: str | None
    reminder_id: str
    user_id: str | None
    reminder_type: str  # "strong" | "surprise"
    text: str
    expression: str
    voice_config: dict[str, Any]
    bypass_dark_check: bool
    expect_reply: bool
    reply_timeout_sec: int
    max_retries: int
    retry_interval_sec: float
    attempt: int = 0
    status: str = "init"
    awaiting_voice_reply: bool = False
    created_mono: float = field(default_factory=time.monotonic)
    precheck_event: asyncio.Event = field(default_factory=asyncio.Event)
    precheck_status: str = ""
    reply_event: asyncio.Event = field(default_factory=asyncio.Event)
    reply_outcome: str = ""  # "acknowledged" | "no_reply_15s"
    reply_mode: str = "none"
    runner_task: asyncio.Task[None] | None = None


class ReminderManager:
    def __init__(
        self,
        *,
        get_device_conn: Callable[[str], Any],
        stream_tts_utterance: Callable[..., Awaitable[int]],
        send_l3_command_ack: Callable[..., Awaitable[bool]],
    ) -> None:
        self._get_device_conn = get_device_conn
        self._stream_tts_utterance = stream_tts_utterance
        self._send_l3_command_ack = send_l3_command_ack
        self.retry_interval_sec: float = float(settings.reminder_retry_sec)
        self.max_retries: int = int(settings.reminder_max_retries)
        self.reply_window_sec: int = int(settings.reminder_reply_window_sec)
        self.force_no_reply_test: bool = False
        self._active: dict[str, ActiveReminderContext] = {}
        self._history: list[dict[str, Any]] = []

    def configure(
        self,
        *,
        retry_interval_sec: float | None = None,
        max_retries: int | None = None,
        reply_window_sec: int | None = None,
        force_no_reply_test: bool | None = None,
    ) -> dict[str, Any]:
        if retry_interval_sec is not None:
            self.retry_interval_sec = max(0.5, float(retry_interval_sec))
        if max_retries is not None:
            self.max_retries = max(0, min(5, int(max_retries)))
        if reply_window_sec is not None:
            self.reply_window_sec = max(2, min(60, int(reply_window_sec)))
        if force_no_reply_test is not None:
            self.force_no_reply_test = bool(force_no_reply_test)
        return {
            "retry_interval_sec": self.retry_interval_sec,
            "max_retries": self.max_retries,
            "reply_window_sec": self.reply_window_sec,
            "force_no_reply_test": self.force_no_reply_test,
        }

    def snapshot_debug(self, device_id: str | None = None) -> dict[str, Any]:
        active_info = {}
        for did, ctx in self._active.items():
            if device_id and did != device_id:
                continue
            active_info[did] = {
                "reminder_id": ctx.reminder_id,
                "command_id": ctx.command_id,
                "reminder_type": ctx.reminder_type,
                "attempt": ctx.attempt,
                "status": ctx.status,
                "awaiting_voice_reply": ctx.awaiting_voice_reply,
                "reply_timeout_sec": ctx.reply_timeout_sec,
                "retry_interval_sec": ctx.retry_interval_sec,
            }
        hist = [
            item
            for item in self._history[-20:]
            if not device_id or item.get("device_id") == device_id
        ]
        return {
            "config": {
                "retry_interval_sec": self.retry_interval_sec,
                "max_retries": self.max_retries,
                "reply_window_sec": self.reply_window_sec,
            },
            "active": active_info,
            "history": hist,
        }

    def is_playing_one_shot(self, device_id: str) -> bool:
        ctx = self._active.get(device_id)
        return ctx is not None and not ctx.expect_reply and ctx.status == "speaking"

    def has_active_strong_reply_window(self, device_id: str) -> bool:
        """非破坏性查询当前设备是否处于 strong 强提醒 15s 应答窗口（或活跃重试等待期）。"""
        if self.force_no_reply_test:
            return False
        ctx = self._active.get(device_id)
        if ctx is None or not ctx.expect_reply:
            return False
        return ctx.status not in {"acknowledged", "timeout_pushed_app"}

    def consume_voice_reply_trigger(self, device_id: str) -> dict[str, Any] | None:
        """当板端在强提醒 15s 倾听窗口（或重试等待期）内收到用户语音开口回应时调用：
        立即标记强提醒已应答、取消重试，并返回提醒上下文使本轮对话以 ``trigger_source='reminder_reply'`` 自然接话！
        """
        if self.force_no_reply_test:
            return None
        ctx = self._active.get(device_id)
        if ctx is None or not ctx.expect_reply:
            return None
        if ctx.status in {"acknowledged", "timeout_pushed_app"}:
            return None
        info = {
            "reminder_id": ctx.reminder_id,
            "command_id": ctx.command_id,
            "text": ctx.text,
            "attempt": ctx.attempt,
        }
        self._mark_acknowledged(ctx, mode="voice")
        return info

    def on_user_presence_activity(self, device_id: str, mode: str = "wake") -> bool:
        """用户在强提醒播报/15s 倾听/阶梯重试等待期内发生唤醒、触屏或按键交互，视为已在场应答。"""
        if self.force_no_reply_test:
            return False
        ctx = self._active.get(device_id)
        if ctx is None or not ctx.expect_reply:
            return False
        if ctx.status in {"acknowledged", "timeout_pushed_app"}:
            return False
        self._mark_acknowledged(ctx, mode=mode)
        return True

    def _mark_acknowledged(self, ctx: ActiveReminderContext, *, mode: str) -> None:
        ctx.awaiting_voice_reply = False
        ctx.reply_mode = mode
        ctx.reply_outcome = "acknowledged"
        ctx.status = "acknowledged"
        ctx.reply_event.set()

    def on_board_reminder_ack(self, device_id: str, data: dict[str, Any]) -> None:
        """处理板端上报的 ``baize.reminder_ack``（``skipped_dark`` / ``ready_to_play`` / ``acknowledged`` / ``no_reply_15s``）。"""
        ctx = self._active.get(device_id)
        if ctx is None:
            logger.info("[%s] Received reminder_ack with no active context: %s", device_id, data)
            return

        incoming_rid = str(data.get("reminder_id") or "").strip()
        if incoming_rid and ctx.reminder_id and incoming_rid != ctx.reminder_id:
            logger.info(
                "[%s] Ignored stale reminder_ack for %s (current=%s)",
                device_id,
                incoming_rid,
                ctx.reminder_id,
            )
            return

        st = str(data.get("status") or "").strip().lower()
        mode = str(data.get("reply_mode") or "none").strip()
        logger.info(
            "[%s] Board reminder_ack: reminder_id=%s type=%s attempt=%d status=%s mode=%s",
            device_id,
            ctx.reminder_id,
            ctx.reminder_type,
            ctx.attempt,
            st,
            mode,
        )

        if st in {"skipped_dark", "ready_to_play"}:
            ctx.precheck_status = st
            ctx.precheck_event.set()
        elif ctx.expect_reply and st in {"acknowledged", "completed"}:
            if self.force_no_reply_test:
                ctx.awaiting_voice_reply = False
                ctx.reply_outcome = "no_reply_15s"
                ctx.reply_mode = "none"
                ctx.reply_event.set()
            else:
                self._mark_acknowledged(ctx, mode=mode if mode != "none" else "touch")
        elif ctx.expect_reply and st in {"no_reply_15s", "no_reply_single", "timeout"}:
            ctx.awaiting_voice_reply = False
            ctx.reply_outcome = "no_reply_15s"
            ctx.reply_mode = "none"
            ctx.reply_event.set()

    async def handle_incoming_reminder(
        self,
        device_id: str,
        command_id: str | None,
        payload: dict[str, Any],
    ) -> None:
        """接收来自 L3 ``/api/v1/device/ws`` 下发的到期提醒指令并启动异步状态机托管。"""
        prev = self._active.get(device_id)
        while prev is not None and not prev.expect_reply and prev.runner_task is not None:
            # 同一台设备连续到点时，让当前一次性播报先完成。
            await asyncio.shield(prev.runner_task)
            prev = self._active.get(device_id)
        if prev is not None and prev.runner_task is not None and not prev.runner_task.done():
            prev.runner_task.cancel()

        r_type = str(payload.get("reminder_type") or payload.get("type") or "strong").strip().lower()
        if r_type not in {"strong", "surprise"}:
            r_type = "strong"
        is_strong = r_type == "strong"
        r_id = str(payload.get("reminder_id") or command_id or f"rem-{int(time.time()*1000)}")
        reply_sec = int(payload.get("reply_timeout_sec") or self.reply_window_sec)
        retry_sec = float(payload.get("retry_interval_sec") or self.retry_interval_sec)

        ctx = ActiveReminderContext(
            device_id=device_id,
            command_id=command_id,
            reminder_id=r_id,
            user_id=payload.get("user_id"),
            reminder_type=r_type,
            text=str(payload.get("text") or "主人，到约定的时间啦。").strip(),
            expression=str(payload.get("expression") or ("calm" if is_strong else "empathetic")),
            voice_config=dict(payload.get("voice_config") or {}),
            bypass_dark_check=bool(payload.get("bypass_dark_check", is_strong)),
            expect_reply=is_strong and bool(payload.get("expect_reply", False)),
            reply_timeout_sec=max(2, reply_sec),
            max_retries=self.max_retries if is_strong else 0,
            retry_interval_sec=max(0.5, retry_sec),
        )
        self._active[device_id] = ctx
        ctx.runner_task = asyncio.create_task(self._run_reminder_lifecycle(ctx))

    def _record_history(self, ctx: ActiveReminderContext, final_status: str) -> None:
        self._history.append(
            {
                "device_id": ctx.device_id,
                "reminder_id": ctx.reminder_id,
                "command_id": ctx.command_id,
                "reminder_type": ctx.reminder_type,
                "text": ctx.text,
                "attempts": ctx.attempt,
                "final_status": final_status,
                "reply_mode": ctx.reply_mode,
                "ts": time.time(),
            }
        )
        if len(self._history) > 60:
            del self._history[:-40]

    async def _synthesize_reminder_pcm(self, ctx: ActiveReminderContext, attempt: int) -> tuple[str, "np.ndarray", str]:
        voice = str(ctx.voice_config.get("voice_id") or settings.tts_voice)
        rate = str(ctx.voice_config.get("suggested_rate") or ("-8%" if ctx.reminder_type == "surprise" else "+0%"))
        spoken = ctx.text
        if ctx.reminder_type == "strong" and not any(k in spoken for k in ("白泽提醒", "提醒你", "到时间")):
            spoken = f"主人，白泽提醒你：{spoken}"
        if attempt >= 2:
            spoken = f"白泽再轻声提醒一次：{ctx.text}"
        return await synthesize_sentence_pcm16(spoken, voice=voice, rate=rate)

    async def _run_reminder_lifecycle(self, ctx: ActiveReminderContext) -> None:
        final_status = "failed"
        try:
            conn = self._get_device_conn(ctx.device_id)
            if conn is None:
                final_status = "timeout_pushed_app" if ctx.reminder_type == "strong" else "skipped_dark"
                if ctx.reminder_type == "strong":
                    await self._send_l3_command_ack(
                        ctx.device_id,
                        ctx.command_id,
                        reminder_id=ctx.reminder_id,
                        status="timeout_pushed_app",
                    )
                self._record_history(ctx, final_status)
                return

            # 一次性播报。约定提醒可以亮屏，惊喜关怀继续执行板端暗光预检。
            if not ctx.expect_reply:
                ctx.attempt = 1
                ctx.status = "prechecking_dark"
                ctx.precheck_event.clear()
                ctx.precheck_status = ""

                await conn.send_json_safe(
                    {
                        "type": "baize.reminder_push",
                        "command_id": ctx.command_id,
                        "reminder_id": ctx.reminder_id,
                        "reminder_type": ctx.reminder_type,
                        "text": ctx.text,
                        "expression": ctx.expression,
                        "bypass_dark_check": ctx.bypass_dark_check,
                        "expect_reply": False,
                    }
                )
                try:
                    await asyncio.wait_for(ctx.precheck_event.wait(), timeout=1.8)
                except asyncio.TimeoutError:
                    # 兼容未实现预检回执的轻量模拟端：回退检查网关侧遥测暗光快照
                    snap = conn.telemetry.snapshot_debug()
                    if not ctx.bypass_dark_check and bool((snap.get("environment") or {}).get("is_dark_env")):
                        ctx.precheck_status = "skipped_dark"
                    else:
                        ctx.precheck_status = "ready_to_play"

                if ctx.precheck_status == "skipped_dark":
                    ctx.status = "skipped_dark"
                    final_status = "skipped_dark"
                    logger.info(
                        "[%s] Surprise reminder %s hard-intercepted by board dark_dnd -> ZERO audio streamed!",
                        ctx.device_id,
                        ctx.reminder_id,
                    )
                    await self._send_l3_command_ack(
                        ctx.device_id,
                        ctx.command_id,
                        reminder_id=ctx.reminder_id,
                        status="skipped_dark",
                    )
                    self._record_history(ctx, final_status)
                    return

                # 允许播报：流式合成关怀话术推给板端，播完安静退回 IDLE（零开麦、零重试）
                ctx.status = "speaking"
                conn.cancel_active_turn("reminder_speak_once")
                conn.listening_active = False
                txt, pcm, src = await self._synthesize_reminder_pcm(ctx, attempt=1)
                frames = await self._stream_tts_utterance(
                    conn,
                    subtitle=txt,
                    pcm=pcm,
                    source_tag=src,
                    protect_playback=True,
                )
                final_status = "delivered" if frames else (
                    "timeout_pushed_app" if ctx.reminder_type == "strong" else "failed"
                )
                ctx.status = final_status
                await self._send_l3_command_ack(
                    ctx.device_id,
                    ctx.command_id,
                    reminder_id=ctx.reminder_id,
                    status=final_status,
                )
                self._record_history(ctx, final_status)
                return

            # ================= 分支 B：strong（用户约定强提醒 + 阶梯重试） =================
            total_broadcasts = 1 + ctx.max_retries
            for attempt_idx in range(1, total_broadcasts + 1):
                conn = self._get_device_conn(ctx.device_id)
                if conn is None:
                    break

                ctx.attempt = attempt_idx
                ctx.status = f"speaking_attempt_{attempt_idx}"
                ctx.precheck_event.clear()
                ctx.precheck_status = ""
                ctx.reply_event.clear()
                ctx.reply_outcome = ""

                # 若用户此刻正在说话收音，说明用户就在桌前，等收音结束即可，不强行切断收音
                if not conn.listening_active:
                    conn.cancel_active_turn(f"strong_reminder_attempt_{attempt_idx}")

                await conn.send_json_safe(
                    {
                        "type": "baize.reminder_push",
                        "command_id": ctx.command_id,
                        "reminder_id": ctx.reminder_id,
                        "reminder_type": "strong",
                        "text": ctx.text,
                        "expression": ctx.expression,
                        "bypass_dark_check": True,
                        "expect_reply": True,
                        "reply_timeout_sec": ctx.reply_timeout_sec,
                        "attempt": attempt_idx,
                        "max_attempts": total_broadcasts,
                    }
                )
                try:
                    await asyncio.wait_for(ctx.precheck_event.wait(), timeout=0.35)
                except asyncio.TimeoutError:
                    pass

                txt, pcm, src = await self._synthesize_reminder_pcm(ctx, attempt=attempt_idx)
                ctx.awaiting_voice_reply = True
                await self._stream_tts_utterance(
                    conn,
                    subtitle=txt,
                    pcm=pcm,
                    source_tag=src,
                )

                # tts:stop 已发出，板端无缝开启麦克风进入 reply_timeout_sec (默认 15s) 倾听窗口
                ctx.status = f"waiting_reply_{attempt_idx}"
                logger.info(
                    "[%s] Strong reminder %s attempt %d/%d spoken -> waiting %ds auto-mic reply window",
                    ctx.device_id,
                    ctx.reminder_id,
                    attempt_idx,
                    total_broadcasts,
                    ctx.reply_timeout_sec,
                )
                try:
                    await asyncio.wait_for(
                        ctx.reply_event.wait(),
                        timeout=float(ctx.reply_timeout_sec) + 3.5,
                    )
                except asyncio.TimeoutError:
                    ctx.reply_outcome = "no_reply_15s"

                if ctx.reply_outcome == "acknowledged" or ctx.status == "acknowledged":
                    ctx.awaiting_voice_reply = False
                    final_status = "acknowledged"
                    logger.info(
                        "[%s] Strong reminder %s ACKNOWLEDGED on attempt %d (mode=%s)",
                        ctx.device_id,
                        ctx.reminder_id,
                        attempt_idx,
                        ctx.reply_mode,
                    )
                    await self._send_l3_command_ack(
                        ctx.device_id,
                        ctx.command_id,
                        reminder_id=ctx.reminder_id,
                        status="acknowledged",
                        extra={"reply_mode": ctx.reply_mode, "attempts": attempt_idx},
                    )
                    self._record_history(ctx, final_status)
                    return

                ctx.awaiting_voice_reply = False
                if attempt_idx < total_broadcasts:
                    ctx.status = f"backoff_before_retry_{attempt_idx + 1}"
                    ctx.reply_event.clear()
                    logger.info(
                        "[%s] Strong reminder %s attempt %d/%d got no reply -> stepped retry in %.1fs",
                        ctx.device_id,
                        ctx.reminder_id,
                        attempt_idx,
                        total_broadcasts,
                        ctx.retry_interval_sec,
                    )
                    try:
                        await asyncio.wait_for(
                            ctx.reply_event.wait(),
                            timeout=ctx.retry_interval_sec,
                        )
                        if ctx.reply_outcome == "acknowledged" or ctx.status == "acknowledged":
                            final_status = "acknowledged"
                            await self._send_l3_command_ack(
                                ctx.device_id,
                                ctx.command_id,
                                reminder_id=ctx.reminder_id,
                                status="acknowledged",
                                extra={"reply_mode": ctx.reply_mode, "attempts": attempt_idx},
                            )
                            self._record_history(ctx, final_status)
                            return
                    except asyncio.TimeoutError:
                        continue

            # 全部重提醒次数耗尽仍无人应答 -> 回传 timeout_pushed_app 触发 L3 手机 App 推送兜底！
            ctx.status = "timeout_pushed_app"
            final_status = "timeout_pushed_app"
            logger.warning(
                "[%s] Strong reminder %s exhausted %d broadcasts with NO reply -> escalating timeout_pushed_app to L3 App WS!",
                ctx.device_id,
                ctx.reminder_id,
                total_broadcasts,
            )
            await self._send_l3_command_ack(
                ctx.device_id,
                ctx.command_id,
                reminder_id=ctx.reminder_id,
                status="timeout_pushed_app",
                extra={"attempts": total_broadcasts},
            )
            self._record_history(ctx, final_status)

        except asyncio.CancelledError:
            logger.info("[%s] Active reminder %s cancelled", ctx.device_id, ctx.reminder_id)
            raise
        except Exception as exc:
            logger.exception("[%s] Reminder %s lifecycle error: %s", ctx.device_id, ctx.reminder_id, exc)
        finally:
            if self._active.get(ctx.device_id) is ctx:
                self._active.pop(ctx.device_id, None)
