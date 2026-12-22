"""Per-WebSocket watch state. This bridge shares the already open L3 client and voice turn."""

import asyncio
import hmac
import json
import logging
import os
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)
SHANGHAI = timezone(timedelta(hours=8), "Asia/Shanghai")
WEEKDAYS = "一二三四五六日"
WATCH_TYPES = {"baize.watch_mode", "baize.watch_sync", "baize.watch_todo_action"}


def valid_board_token(authorization: str | None) -> bool:
    expected = os.getenv("BAIZE_WATCH_GATEWAY_TOKEN") or os.getenv("BAIZE_WS_TOKEN") or ""
    if expected.lower().startswith("bearer "):
        expected = expected[7:]
    scheme, _, value = (authorization or "").partition(" ")
    return bool(expected and scheme.lower() == "bearer" and
                hmac.compare_digest(value.encode(), expected.encode()))


def _text(value, limit):
    return value[:limit] if isinstance(value, str) else ""


def _clock(now):
    local = now.astimezone(SHANGHAI)
    return {"epoch_ms": int(now.timestamp() * 1000), "tz_offset_min": 480,
            "timezone": "Asia/Shanghai", "date": local.date().isoformat(),
            "date_label": f"{local.month}月{local.day}日 周{WEEKDAYS[local.weekday()]}"}


def _time_fields(value):
    if not isinstance(value, str):
        return 0, "", ""
    try:
        parsed = datetime.fromisoformat(value).astimezone(SHANGHAI)
        return int(parsed.timestamp()), parsed.strftime("%H:%M"), parsed.date().isoformat()
    except (ValueError, OverflowError):
        return 0, "", ""


def _board_item(item):
    trigger, clock, date = _time_fields(item.get("trigger_time"))
    expire, _, _ = _time_fields(item.get("expire_time"))
    _, updated, _ = _time_fields(item.get("updated_at"))
    return {**item, "title": _text(item.get("title"), 160), "summary": _text(item.get("summary"), 256),
            "detail": _text(item.get("detail"), 512), "trigger_epoch": trigger, "expire_epoch": expire,
            "trigger_clock": clock, "trigger_date": date, "updated_clock": updated}


class WatchModeService:
    def __init__(self, conn, layer3_client, *, transcribe, sample_rate, authenticated=False, sync_stars=None):
        self.conn = conn
        self.l3 = layer3_client
        self.transcribe = transcribe
        self.sample_rate = sample_rate
        self.authenticated = authenticated
        self.sync_stars = sync_stars
        self.active = False
        self.locked = False
        self._scope = None
        self._generation = 0
        self._revision = 0
        self._sync_task = None
        self._star_task = None
        self._poll_task = None
        self._partial_task = None
        self._action_task = None
        self._next_partial = 0.0
        self._last_partial = ""
        self._final_turn = None
        self._voice_turn = None
        self._reply_seq = 0
        self._reply_done = False
        self._shown = OrderedDict()
        self._items = {}

    def _privacy(self):
        return (self.conn.active_user_id, bool(self.conn.active_is_guest or not self.authenticated), self.locked)

    def star_scope(self):
        return self._generation, self._privacy()

    def _scope_is_current(self, generation, scope):
        return self.active and generation == self._generation and scope == self._privacy()

    async def identity_changed(self):
        scope = self._privacy()
        if scope == self._scope:
            return
        self._scope = scope
        self._generation += 1
        self._items.clear()
        if self._voice_turn is not None and (self._final_turn == self._voice_turn or scope[2]):
            self.abort()
        if self.active:
            await self.conn.send_json_safe({"type": "baize.watch_privacy", "locked": scope[2],
                                            "is_guest": scope[1], "reset": True})
            self.queue_sync(replace=True)
            if self.sync_stars is not None:
                if self._star_task is not None:
                    self._star_task.cancel()
                self._star_task = asyncio.create_task(self.sync_stars())

    def _headers(self):
        return self.l3._headers(self.conn.device_id)

    async def handle(self, message):
        kind = message.get("type")
        if not isinstance(kind, str) or kind not in WATCH_TYPES:
            return False
        if kind == "baize.watch_mode":
            was_active = self.active
            self.active = message.get("active") is True
            self.locked = message.get("locked") is True
            if self.active:
                await self.identity_changed()
                if not was_active:
                    self._poll_task = asyncio.create_task(self._poll())
                self.queue_sync()
            elif was_active:
                self._deactivate()
        elif self.active and kind == "baize.watch_sync":
            self.queue_sync()
        elif self.active and (self._action_task is None or self._action_task.done()):
            self._action_task = asyncio.create_task(self._action(message))
        return True

    def _deactivate(self):
        self._generation += 1
        self._items.clear()
        self._scope = None
        for task in (self._sync_task, self._poll_task, self._action_task, self._star_task):
            if task is not None:
                task.cancel()
        self._sync_task = self._poll_task = self._action_task = self._star_task = None
        self.abort()

    async def aclose(self):
        tasks = [task for task in (self._sync_task, self._poll_task, self._partial_task, self._action_task, self._star_task)
                 if task is not None]
        self.active = False
        self._deactivate()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _poll(self):
        while self.active:
            await asyncio.sleep(8)
            self.queue_sync()

    def queue_sync(self, *, replace=False):
        if not self.active:
            return
        if self._sync_task and not self._sync_task.done():
            if not replace:
                return
            self._sync_task.cancel()
        self._sync_task = asyncio.create_task(self.refresh())

    async def _request(self, method, path, **options):
        response = await self.l3._get_client().request(
            method, f"{self.l3.base_url}/api/v1/gateway/watch{path}", headers=self._headers(),
            timeout=4.0, **options,
        )
        response.raise_for_status()
        body = response.json()
        if body.get("code") != 0 or not isinstance(body.get("data"), dict):
            raise ValueError("invalid watch response")
        return body["data"]

    async def refresh(self):
        generation, scope = self._generation, self._privacy()
        if not self.active:
            return
        uid, guest, locked = scope
        notice = "已锁屏" if locked else "访客模式" if guest else ""
        items = []
        if not guest and not locked:
            try:
                snapshot = await self._request("GET", "/todos", params={"user_id": uid} if uid else {})
                guest = snapshot.get("is_guest") is not False
                notice = _text(snapshot.get("notice"), 48)
                if not guest:
                    items = [_board_item(item) for item in snapshot["items"]]
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
                logger.warning("Watch todo sync failed for device %s: %s", self.conn.device_id, exc)
                if self._scope_is_current(generation, scope):
                    await self.conn.send_json_safe({"type": "baize.watch_sync", "online": False,
                                                    **_clock(datetime.now(timezone.utc)),
                                                    "notice": "离线，点此重试"})
                return
        if not self._scope_is_current(generation, scope):
            return
        self._revision += 1
        revision = self._revision
        # A complete revision is committed by the board only after the final chunk.
        self._items = {item["source_id"]: item for item in items if item.get("source") == "reminder"}
        for offset, chunk in self._chunks(items):
            if not self._scope_is_current(generation, scope) or revision != self._revision:
                return
            sent = await self.conn.send_json_safe({
                "type": "baize.watch_sync", "revision": revision, "offset": offset,
                "complete": offset + len(chunk) == len(items), "items": chunk,
                "is_guest": guest, "locked": locked, "online": True, "notice": notice,
                **(_clock(datetime.now(timezone.utc)) if offset == 0 else {}),
            })
            if not sent:
                return
        for item in items:
            if item.get("due") and self._scope_is_current(generation, scope) and revision == self._revision:
                if await self._offer(item):
                    break

    @staticmethod
    def _chunks(items):
        offset = 0
        chunk = []
        size = 0
        for item in items:
            length = len(json.dumps(item, ensure_ascii=False).encode())
            if chunk and size + length > 1300:
                yield offset, chunk
                offset += len(chunk)
                chunk, size = [], 0
            chunk.append(item)
            size += length
        yield offset, chunk

    async def _offer(self, item):
        key = (item["source_id"], item["trigger_time"])
        if key in self._shown:
            return False
        # Reserve before yielding to the WebSocket writer.
        self._shown[key] = None
        sent = await self.conn.send_json_safe({"type": "baize.watch_reminder_due",
                                               "reminder_id": key[0], "item": item})
        if not sent:
            self._shown.pop(key, None)
        if len(self._shown) > 128:
            self._shown.popitem(last=False)
        return sent

    async def on_reminder_command(self, payload):
        if not self.active or not self.authenticated:
            return False
        uid, guest, locked = self._privacy()
        if not guest and not locked and (not uid or payload.get("user_id") in (None, uid)):
            # Fetch authoritative owner/trigger data. A delayed push for a snoozed
            # or cancelled occurrence must never reopen its card.
            self.queue_sync(replace=True)
        return True

    async def _action(self, message):
        generation, scope = self._generation, self._privacy()
        uid, guest, locked = scope
        reminder_id = _text(message.get("reminder_id"), 36)
        action = message.get("action")
        request_id = _text(message.get("request_id"), 48)
        item = self._items.get(reminder_id)
        minutes = message.get("minutes", 10)
        result = None
        if (not guest and not locked and item and action in item.get("actions", [])
                and message.get("expected_trigger_time") == item.get("trigger_time")
                and type(minutes) is int and 1 <= minutes <= 1440):
            try:
                result = await self._request("POST", f"/reminders/{quote(reminder_id, safe='')}/action", json={
                    "action": action, "user_id": uid, "minutes": minutes,
                    "expected_trigger_time": item["trigger_time"],
                })
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                logger.info("Watch reminder action failed for device %s", self.conn.device_id)
        if self._scope_is_current(generation, scope):
            await self.conn.send_json_safe({"type": "baize.watch_todo_result", "request_id": request_id,
                                            "ok": result is not None and not result.get("stale"),
                                            "reminder_id": reminder_id, "result": result})
            self.queue_sync(replace=True)

    async def begin(self, turn):
        self.abort()
        if not self.active or self.locked or not self.authenticated:
            return
        self._voice_turn = turn
        self._final_turn = None
        self._next_partial = 0.0
        self._last_partial = ""
        self._reply_seq = 0
        self._reply_done = False
        await self.conn.send_json_safe({"type": "baize.watch_asr_partial", "turn_id": turn, "text": ""})

    def abort(self):
        self._voice_turn = None
        task = self._partial_task
        if task is not None:
            task.cancel()

    def maybe_partial(self, turn, vad):
        now = time.monotonic()
        if (not self._current(turn) or self._final_turn == turn or not vad.speech_started
                or vad.spoken_duration_sec < 0.55 or now < self._next_partial
                or (self._partial_task is not None and not self._partial_task.done())):
            return
        self._next_partial = now + 0.75
        pcm = vad.get_all_pcm()
        self._partial_task = asyncio.create_task(self._partial(turn, pcm, vad.snapshot_stats()))

    async def _partial(self, turn, pcm, stats):
        try:
            partial = await self.transcribe(pcm, self.sample_rate, stats)
            text = _text(partial.text, 600)
            if self._current(turn) and self._final_turn != turn and text and text != self._last_partial:
                self._last_partial = text
                await self.conn.send_json_safe({"type": "baize.watch_asr_partial", "turn_id": turn, "text": text})
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Interim ASR unavailable for device %s", self.conn.device_id, exc_info=True)

    def _current(self, turn):
        return self.active and self._voice_turn == turn and self.conn.turn_seq == turn

    async def final(self, turn, text, *, retry=False):
        if self._current(turn) and self._final_turn != turn:
            self._final_turn = turn
            task = self._partial_task
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if self._current(turn):
                await self.conn.send_json_safe({"type": "baize.watch_asr_final", "turn_id": turn,
                                                "text": _text(text, 2048), "retry": retry})

    async def reply(self, turn, text="", *, status="delta"):
        if not self._current(turn) or self._final_turn != turn or self._reply_done:
            return
        if status != "delta":
            self._reply_done = True
        pieces = [text[pos:pos + 512] for pos in range(0, len(text), 512)] or [""]
        for piece in pieces:
            if not self._current(turn):
                return
            self._reply_seq += 1
            if not await self.conn.send_json_safe({"type": "baize.watch_reply_delta", "turn_id": turn,
                                                   "seq": self._reply_seq, "status": status, "text": piece}):
                return
