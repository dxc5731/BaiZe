"""BaiZe L2 按键触发式电脑实时投屏（Screen Mirror）中枢。

职责：
1. 解析 L1 板端经独立 UDP :8766 推送的 ``BM`` 脏行条带报文（单包 <= 1400 B，RLE 压缩 RGB565 LE）；
2. 在内存中重组 320x240 RGB565 影子帧，统计 FPS / 丢包自愈 / 首帧完整度并按需落盘 PNG；
3. 维护 ``/ws/screen-viewer`` 浏览器观众连接，严格按需握手：
   - 板端 ``baize.screen_mirror{action:request_start}``：有观众 -> ``accepted=true, udp_port=8766``；无观众 -> ``viewer_not_open``；
   - 板端 ``action:stop``：立即通知网页切换为“设备端已停止共享”；
   - 网页全部关闭后 3 秒宽限期（兼容 F5 刷新）仍无观众 -> 下发 ``viewer_closed`` 通知板端停止推流。

UDP 报文格式（16 B 小端帧头 + 载荷）::

    0  2  magic  b"BM"
    2  1  version = 1
    3  1  flags   bit0=KEY(全屏自愈刷新) bit1=EOF(本帧最后一包) bit2=RLE bit3=FIRST(本帧首包)
    4  2  frame_seq
    6  2  y_start
    8  2  row_count
    10 2  x_start
    12 2  width
    14 2  payload_len
    16 .. payload  （RLE：ctrl&0x80 -> 重复 (ctrl&0x7F)+1 个像素 + 1 个 u16；否则 ctrl+1 个字面像素）

像素严格为 LVGL 原生 RGB565 小端（板端在 esp_lvgl_port 执行 SPI 字节交换之前截获，零红蓝反色）。
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import socket
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

logger = logging.getLogger("baize.l2.screen_mirror")

MIRROR_W = 320
MIRROR_H = 240
MIRROR_UDP_PORT_DEFAULT = 8766
MIRROR_MAGIC = b"BM"
MIRROR_VERSION = 1
HEADER_FMT = "<2sBBHHHHHH"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 16
MAX_DATAGRAM = 1400
MAX_PAYLOAD = MAX_DATAGRAM - HEADER_SIZE  # 1384

FLAG_KEY = 0x01
FLAG_EOF = 0x02
FLAG_RLE = 0x04
FLAG_FIRST = 0x08
FLAG_DEFLATE = 0x10
FLAG_PKT_CNT = 0x20

UDP_SO_RCVBUF_BYTES = 2 * 1024 * 1024
PENDING_STALE_FLUSH_SEC = 0.18
KEYFRAME_NACK_COOLDOWN_SEC = 0.30

VIEWER_CLOSE_GRACE_SEC = 3.0


class MirrorPacketError(ValueError):
    pass


@dataclass
class MirrorPacket:
    flags: int
    frame_seq: int
    y_start: int
    row_count: int
    x_start: int
    width: int
    pixels: np.ndarray  # uint16, shape (row_count, width)
    pkt_idx: int | None = None
    pkt_total: int | None = None

    @property
    def is_eof(self) -> bool:
        return bool(self.flags & FLAG_EOF)

    @property
    def is_key(self) -> bool:
        return bool(self.flags & FLAG_KEY)


# ---------------------------------------------------------------------------
# RGB565 <-> RGB888 & RLE codec (reference encoder mirrors L1 C++ BaizeScreenMirror::EncodeRowRle)
# ---------------------------------------------------------------------------
def rgb565_to_rgb888(arr: np.ndarray) -> np.ndarray:
    """LVGL RGB565 (uint16 little-endian native value) -> uint8 RGB888 with bit replication."""
    a = arr.astype(np.uint16)
    r5 = (a >> 11) & 0x1F
    g6 = (a >> 5) & 0x3F
    b5 = a & 0x1F
    r = ((r5 << 3) | (r5 >> 2)).astype(np.uint8)
    g = ((g6 << 2) | (g6 >> 4)).astype(np.uint8)
    b = ((b5 << 3) | (b5 >> 2)).astype(np.uint8)
    return np.stack([r, g, b], axis=-1)


def rgb888_to_rgb565(r: int, g: int, b: int) -> int:
    return ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)


def encode_row_rle(row: np.ndarray) -> bytes:
    """与板端 C++ 实现逐字节一致的行内 RLE 编码（游程不跨行）。"""
    px = [int(v) for v in row.astype(np.uint16).tolist()]
    n = len(px)
    out = bytearray()
    i = 0
    while i < n:
        run = 1
        while i + run < n and run < 128 and px[i + run] == px[i]:
            run += 1
        if run >= 2:
            out.append(0x80 | (run - 1))
            out += struct.pack("<H", px[i])
            i += run
            continue
        lit_start = i
        lit = 0
        while i < n and lit < 128:
            if i + 1 < n and px[i + 1] == px[i]:
                break
            lit += 1
            i += 1
        out.append(lit - 1)
        out += struct.pack(f"<{lit}H", *px[lit_start:lit_start + lit])
    return bytes(out)


def decode_rle(payload: bytes, total_px: int) -> np.ndarray:
    out = np.empty(total_px, dtype=np.uint16)
    pos = 0
    i = 0
    n = len(payload)
    while pos < total_px:
        if i >= n:
            raise MirrorPacketError(f"RLE truncated at px {pos}/{total_px}")
        c = payload[i]
        i += 1
        if c & 0x80:
            cnt = (c & 0x7F) + 1
            if i + 2 > n:
                raise MirrorPacketError("RLE run truncated")
            val = payload[i] | (payload[i + 1] << 8)
            i += 2
            end = min(total_px, pos + cnt)
            out[pos:end] = val
            pos = end
        else:
            cnt = c + 1
            need = cnt * 2
            if i + need > n:
                raise MirrorPacketError("RLE literal truncated")
            lit = np.frombuffer(payload, dtype="<u2", count=cnt, offset=i)
            end = min(total_px, pos + cnt)
            out[pos:end] = lit[: end - pos]
            pos = end
            i += need
    return out


def build_packet(
    *,
    frame_seq: int,
    y_start: int,
    rows: np.ndarray,
    x_start: int = 0,
    flags: int = FLAG_RLE,
) -> bytes:
    """测试/仿真用：把 (row_count, width) 的 RGB565 条带编码为单个 UDP 报文。"""
    row_count, width = rows.shape
    payload = b"".join(encode_row_rle(rows[r]) for r in range(row_count)) if flags & FLAG_RLE else rows.astype("<u2").tobytes()
    if len(payload) > MAX_PAYLOAD:
        raise MirrorPacketError(f"payload {len(payload)} > {MAX_PAYLOAD}")
    hdr = struct.pack(
        HEADER_FMT,
        MIRROR_MAGIC,
        MIRROR_VERSION,
        flags,
        frame_seq & 0xFFFF,
        y_start,
        row_count,
        x_start,
        width,
        len(payload),
    )
    return hdr + payload


def packetize_frame(frame: np.ndarray, *, frame_seq: int, key: bool = True, rows: list[int] | None = None) -> list[bytes]:
    """测试/仿真用：按板端同款贪心策略把整帧（或指定行）切成 <=1400 B 报文。"""
    h, w = frame.shape
    row_list = list(range(h)) if rows is None else sorted(rows)
    pkts: list[bytes] = []
    i = 0
    while i < len(row_list):
        y0 = row_list[i]
        enc = [encode_row_rle(frame[y0])]
        size = len(enc[0])
        j = i + 1
        while j < len(row_list) and row_list[j] == row_list[j - 1] + 1 and j - i < 255:
            e = encode_row_rle(frame[row_list[j]])
            if size + len(e) > MAX_PAYLOAD:
                break
            enc.append(e)
            size += len(e)
            j += 1
        flags = FLAG_RLE | (FLAG_KEY if key else 0)
        if i == 0:
            flags |= FLAG_FIRST
        if j >= len(row_list):
            flags |= FLAG_EOF
        payload = b"".join(enc)
        hdr = struct.pack(HEADER_FMT, MIRROR_MAGIC, MIRROR_VERSION, flags, frame_seq & 0xFFFF, y0, j - i, 0, w, len(payload))
        pkts.append(hdr + payload)
        i = j
    return pkts


def parse_packet(data: bytes) -> MirrorPacket:
    if len(data) < HEADER_SIZE:
        raise MirrorPacketError("datagram shorter than header")
    if len(data) > MAX_DATAGRAM:
        raise MirrorPacketError(f"datagram {len(data)} B exceeds single-MTU limit {MAX_DATAGRAM}")
    magic, ver, flags, seq, y0, rows, x0, width, plen = struct.unpack_from(HEADER_FMT, data, 0)
    if magic != MIRROR_MAGIC or ver != MIRROR_VERSION:
        raise MirrorPacketError("bad magic/version")
    if rows <= 0 or width <= 0 or x0 + width > MIRROR_W or y0 + rows > MIRROR_H:
        raise MirrorPacketError(f"rect out of bounds x0={x0} w={width} y0={y0} rows={rows}")
    payload = data[HEADER_SIZE:HEADER_SIZE + plen]
    if len(payload) != plen:
        raise MirrorPacketError("payload length mismatch")
    pkt_idx: int | None = None
    pkt_total: int | None = None
    body = payload
    if flags & FLAG_PKT_CNT:
        if len(payload) < 2:
            raise MirrorPacketError("pkt_cnt prefix truncated")
        pkt_idx = payload[0]
        pkt_total = payload[1]
        if pkt_total <= 0 or pkt_idx >= pkt_total:
            raise MirrorPacketError(f"invalid pkt_cnt {pkt_idx}/{pkt_total}")
        body = payload[2:]
    total = rows * width
    if flags & FLAG_DEFLATE:
        try:
            raw = zlib.decompress(body, -15, total * 2)
        except zlib.error as exc:
            raise MirrorPacketError(f"deflate payload corrupt: {exc}") from exc
        if len(raw) != total * 2:
            raise MirrorPacketError(f"deflate decoded {len(raw)} B != {total * 2} B")
        px = np.frombuffer(raw, dtype="<u2").copy()
    elif flags & FLAG_RLE:
        px = decode_rle(body, total)
    else:
        if len(body) != total * 2:
            raise MirrorPacketError("raw payload size mismatch")
        px = np.frombuffer(body, dtype="<u2").astype(np.uint16)
    return MirrorPacket(flags, seq, y0, rows, x0, width, px.reshape(rows, width), pkt_idx=pkt_idx, pkt_total=pkt_total)


# ---------------------------------------------------------------------------
# Frame reassembly
# ---------------------------------------------------------------------------
class MirrorFrameAssembler:
    """Assemble RGB565 strips before publishing a frame to viewers."""

    def __init__(self) -> None:
        self.frame = np.zeros((MIRROR_H, MIRROR_W), dtype=np.uint16)
        self.rows_seen = np.zeros(MIRROR_H, dtype=bool)
        self.dirty: list[int] | None = None  # [x0, y0, x1, y1] inclusive since last viewer push
        self.packets = 0
        self.bytes = 0
        self.frames = 0
        self.bad_packets = 0
        self.key_packets = 0
        self.deflate_packets = 0
        self.loss_events = 0
        self.needs_keyframe = False
        self.last_seq: int | None = None
        self.max_datagram = 0
        self._pending = np.empty_like(self.frame)
        self._pending_rows = np.zeros(MIRROR_H, dtype=bool)
        self._pending_seq: int | None = None
        self._pending_dirty: list[int] | None = None
        self._pending_eof = False
        self._pending_is_key = False
        self._pending_pkt_seen: set[int] = set()
        self._pending_pkt_total: int | None = None
        self._pending_last_pkt_mono: float = 0.0

    def reset(self) -> None:
        self.__init__()

    def begin_stream(self) -> None:
        # The device starts again at sequence 1 for each new sender task.
        # Preserve aggregate statistics while discarding the old frame baseline.
        self.frame.fill(0)
        self.rows_seen.fill(False)
        self.dirty = None
        self.needs_keyframe = False
        self.last_seq = None
        self._clear_pending()

    def _clear_pending(self) -> None:
        self._pending_seq = None
        self._pending_eof = False
        self._pending_is_key = False
        self._pending_dirty = None
        self._pending_rows.fill(False)
        self._pending_pkt_seen.clear()
        self._pending_pkt_total = None
        self._pending_last_pkt_mono = 0.0

    def _commit_pending(self, seq: int, *, partial: bool = False) -> None:
        self.frame, self._pending = self._pending, self.frame
        self.rows_seen |= self._pending_rows
        self.dirty = self._merge_bounds(self.dirty, self._pending_dirty)
        if partial:
            self.loss_events += 1
            self.needs_keyframe = True
        elif self._pending_is_key and bool(self._pending_rows.all()):
            self.needs_keyframe = False
        self._clear_pending()
        self.frames += 1
        self.last_seq = seq

    def flush_stale_pending(self, now_mono: float | None = None, max_age_sec: float = PENDING_STALE_FLUSH_SEC) -> bool:
        """Commit partial pending frame ONLY after UDP stream has been completely quiet for max_age_sec."""
        if self._pending_seq is None or self._pending_dirty is None or self._pending_last_pkt_mono <= 0.0:
            return False
        now = time.monotonic() if now_mono is None else now_mono
        if now - self._pending_last_pkt_mono < max_age_sec:
            return False
        self._commit_pending(self._pending_seq, partial=True)
        return True

    @property
    def complete(self) -> bool:
        return bool(self.rows_seen.all())

    def apply(self, data: bytes) -> MirrorPacket | None:
        try:
            pkt = parse_packet(data)
        except MirrorPacketError as exc:
            self.bad_packets += 1
            logger.debug("bad mirror datagram: %s", exc)
            return None
        self.packets += 1
        self.bytes += len(data)
        self.max_datagram = max(self.max_datagram, len(data))
        if pkt.is_key:
            self.key_packets += 1
        if pkt.flags & FLAG_DEFLATE:
            self.deflate_packets += 1
        if self.last_seq is not None and not 0 < (pkt.frame_seq - self.last_seq) % 65536 < 32768:
            return pkt
        if self._pending_seq != pkt.frame_seq:
            if self._pending_seq is not None and (pkt.frame_seq - self._pending_seq) % 65536 >= 32768:
                return pkt
            # Salvage valid strips of an older incomplete frame instead of discarding the transition
            if self._pending_seq is not None and self._pending_dirty is not None:
                self._commit_pending(self._pending_seq, partial=True)
            if self.last_seq is not None and (pkt.frame_seq - self.last_seq) % 65536 > 1:
                self.loss_events += 1
                self.needs_keyframe = True
            self._pending_seq = pkt.frame_seq
            np.copyto(self._pending, self.frame)
            self._pending_rows.fill(False)
            self._pending_dirty = None
            self._pending_eof = False
            self._pending_is_key = pkt.is_key
            self._pending_pkt_seen.clear()
            self._pending_pkt_total = None
        self._pending_last_pkt_mono = time.monotonic()
        y1 = pkt.y_start + pkt.row_count
        x1 = pkt.x_start + pkt.width
        self._pending[pkt.y_start:y1, pkt.x_start:x1] = pkt.pixels
        if not pkt.is_key or pkt.width == MIRROR_W:
            self._pending_rows[pkt.y_start:y1] = True
        self._pending_dirty = self._merge_bounds(self._pending_dirty, [pkt.x_start, pkt.y_start, x1 - 1, y1 - 1])
        self._pending_eof |= pkt.is_eof
        self._pending_is_key |= pkt.is_key
        if pkt.pkt_idx is not None and pkt.pkt_total is not None:
            self._pending_pkt_seen.add(pkt.pkt_idx)
            self._pending_pkt_total = pkt.pkt_total
            if len(self._pending_pkt_seen) >= self._pending_pkt_total:
                self._commit_pending(pkt.frame_seq, partial=False)
        elif self._pending_eof and (not pkt.is_key or self._pending_rows.all()):
            self._commit_pending(pkt.frame_seq, partial=False)
        return pkt

    @staticmethod
    def _merge_bounds(old: list[int] | None, new: list[int]) -> list[int]:
        if old is None:
            return new
        return [min(old[0], new[0]), min(old[1], new[1]), max(old[2], new[2]), max(old[3], new[3])]

    def take_dirty_rect_message(self) -> bytes | None:
        """浏览器二进制帧：b'BR' + u16 x,y,w,h + RGB565 LE 像素。"""
        if self.dirty is None:
            return None
        x0, y0, x1, y1 = self.dirty
        self.dirty = None
        return self.rect_message(x0, y0, x1, y1)

    def full_frame_message(self) -> bytes:
        return self.rect_message(0, 0, MIRROR_W - 1, MIRROR_H - 1)

    def rect_message(self, x0: int, y0: int, x1: int, y1: int) -> bytes:
        w = x1 - x0 + 1
        h = y1 - y0 + 1
        hdr = b"BR" + struct.pack("<HHHH", x0, y0, w, h)
        return hdr + np.ascontiguousarray(self.frame[y0:y1 + 1, x0:x1 + 1]).astype("<u2").tobytes()

    def to_rgb888(self) -> np.ndarray:
        return rgb565_to_rgb888(self.frame)

    def save_png(self, path: Path, scale: int = 1) -> Path:
        from PIL import Image

        img = Image.fromarray(self.to_rgb888(), mode="RGB")
        if scale > 1:
            img = img.resize((MIRROR_W * scale, MIRROR_H * scale), Image.NEAREST)
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, format="PNG")
        return path

    def png_bytes(self, scale: int = 1) -> bytes:
        from PIL import Image

        img = Image.fromarray(self.to_rgb888(), mode="RGB")
        if scale > 1:
            img = img.resize((MIRROR_W * scale, MIRROR_H * scale), Image.NEAREST)
        bio = io.BytesIO()
        img.save(bio, format="PNG")
        return bio.getvalue()


# ---------------------------------------------------------------------------
# Hub: viewers + device handshake lifecycle + UDP receiver
# ---------------------------------------------------------------------------
SendJson = Callable[[dict[str, Any]], Awaitable[bool]]


@dataclass
class _DeviceMirrorState:
    device_id: str
    send_json: SendJson | None = None
    active: bool = False
    started_at: float = 0.0
    stopped_at: float = 0.0
    packets_at_start: int = 0
    last_ack: dict[str, Any] = field(default_factory=dict)
    last_stop_reason: str = ""
    requests: int = 0
    rejections: int = 0


class ScreenMirrorHub:
    def __init__(
        self,
        *,
        udp_port: int = MIRROR_UDP_PORT_DEFAULT,
        capture_dir: Path | None = None,
        grace_sec: float = VIEWER_CLOSE_GRACE_SEC,
    ) -> None:
        self.udp_port = udp_port
        self.capture_dir = capture_dir
        self.grace_sec = grace_sec
        self.assembler = MirrorFrameAssembler()
        self.viewers: set[Any] = set()
        self._viewer_send: dict[Any, Callable[[Any], Awaitable[None]]] = {}
        self.devices: dict[str, _DeviceMirrorState] = {}
        self.active_device_id: str | None = None
        self._grace_task: asyncio.Task[None] | None = None
        self._push_task: asyncio.Task[None] | None = None
        self._nack_task: asyncio.Task[None] | None = None
        self._frame_event = asyncio.Event()
        self._transport: asyncio.DatagramTransport | None = None
        self._frame_times: list[float] = []
        self.first_frame_saved: str | None = None
        self.first_frame_pending = False
        self.last_packet_mono = 0.0
        self.last_nack_mono = 0.0
        self.nacks_sent = 0
        self.udp_rcvbuf_bytes = 0
        self.last_source: tuple[str, int] | None = None
        self.total_udp_packets = 0
        self.events: list[dict[str, Any]] = []

    # ---------------- stats ----------------
    def _log_event(self, kind: str, **kw: Any) -> None:
        ev = {"t": round(time.time(), 3), "event": kind, **kw}
        self.events.append(ev)
        if len(self.events) > 60:
            del self.events[:-60]

    @property
    def fps(self) -> float:
        now = time.monotonic()
        self._frame_times = [t for t in self._frame_times if now - t <= 2.0]
        if len(self._frame_times) < 2:
            return float(len(self._frame_times)) / 2.0
        span = max(0.25, now - self._frame_times[0])
        return round(len(self._frame_times) / span, 1)

    def has_viewers(self) -> bool:
        return len(self.viewers) > 0

    def is_active(self, device_id: str | None = None) -> bool:
        if device_id is None:
            return any(s.active for s in self.devices.values())
        st = self.devices.get(device_id)
        return bool(st and st.active)

    def status(self) -> dict[str, Any]:
        a = self.assembler
        st = self.devices.get(self.active_device_id or "") if self.active_device_id else None
        return {
            "viewers": len(self.viewers),
            "active": self.is_active(),
            "active_device_id": self.active_device_id,
            "udp_port": self.udp_port,
            "udp_listening": self._transport is not None,
            "udp_packets_total": self.total_udp_packets,
            "udp_packets_since_start": (a.packets - st.packets_at_start) if st else 0,
            "udp_bytes_total": a.bytes,
            "bad_packets": a.bad_packets,
            "key_packets": a.key_packets,
            "deflate_packets": a.deflate_packets,
            "loss_events": a.loss_events,
            "nacks_sent": self.nacks_sent,
            "udp_rcvbuf_bytes": self.udp_rcvbuf_bytes,
            "frames_total": a.frames,
            "max_datagram_bytes": a.max_datagram,
            "fps": self.fps,
            "frame_complete": a.complete,
            "last_packet_age_ms": int((time.monotonic() - self.last_packet_mono) * 1000) if self.last_packet_mono else None,
            "last_source": list(self.last_source) if self.last_source else None,
            "first_frame_saved": self.first_frame_saved,
            "devices": {
                did: {
                    "active": s.active,
                    "requests": s.requests,
                    "rejections": s.rejections,
                    "last_ack": s.last_ack,
                    "last_stop_reason": s.last_stop_reason,
                }
                for did, s in self.devices.items()
            },
            "events": self.events[-20:],
        }

    # ---------------- device side ----------------
    def register_device(self, device_id: str, send_json: SendJson) -> None:
        st = self.devices.setdefault(device_id, _DeviceMirrorState(device_id=device_id))
        st.send_json = send_json

    async def device_disconnected(self, device_id: str) -> None:
        st = self.devices.get(device_id)
        if st is None:
            return
        st.send_json = None
        if st.active:
            await self._mark_stopped(st, reason="device_disconnected", notify_device=False)

    async def handle_device_message(self, device_id: str, data: dict[str, Any], send_json: SendJson) -> dict[str, Any] | None:
        """处理板端 ``baize.screen_mirror``，返回实际下发给板端的 ack（若有）。"""
        self.register_device(device_id, send_json)
        st = self.devices[device_id]
        action = str(data.get("action") or "").strip()
        if action == "request_start":
            st.requests += 1
            if self.has_viewers():
                ack = {"type": "baize.screen_mirror_ack", "accepted": True, "udp_port": self.udp_port}
                if not st.active or self.active_device_id != device_id:
                    self.assembler.begin_stream()
                    st.started_at = time.time()
                    st.packets_at_start = self.assembler.packets
                    self.first_frame_pending = True
                st.active = True
                self.active_device_id = device_id
                self._log_event("mirror_start", device_id=device_id, viewers=len(self.viewers))
                await self._broadcast_state("live")
            else:
                st.rejections += 1
                ack = {"type": "baize.screen_mirror_ack", "accepted": False, "reason": "viewer_not_open"}
                self._log_event("mirror_reject", device_id=device_id, reason="viewer_not_open")
            st.last_ack = dict(ack)
            await send_json(ack)
            logger.info("[%s] screen_mirror request_start -> %s", device_id, ack)
            return ack
        if action == "stop":
            if st.active:
                await self._mark_stopped(st, reason=str(data.get("reason") or "device_stop"), notify_device=False)
            else:
                self._log_event("mirror_stop_idle", device_id=device_id)
            return None
        logger.info("[%s] unknown screen_mirror action=%r", device_id, action)
        return None

    async def _mark_stopped(self, st: _DeviceMirrorState, *, reason: str, notify_device: bool) -> None:
        st.active = False
        st.stopped_at = time.time()
        st.last_stop_reason = reason
        self._log_event("mirror_stop", device_id=st.device_id, reason=reason)
        if notify_device and st.send_json is not None:
            ack = {"type": "baize.screen_mirror_ack", "accepted": False, "reason": reason}
            st.last_ack = dict(ack)
            try:
                await st.send_json(ack)
            except Exception as exc:  # pragma: no cover
                logger.warning("[%s] viewer_closed notify failed: %s", st.device_id, exc)
        if self.active_device_id == st.device_id:
            await self._broadcast_state("stopped", reason=reason)
        logger.info("[%s] screen mirror stopped (reason=%s)", st.device_id, reason)

    # ---------------- viewer side ----------------
    async def add_viewer(self, ws: Any, send_func: Callable[[Any], Awaitable[None]]) -> None:
        self.viewers.add(ws)
        self._viewer_send[ws] = send_func
        if self._grace_task is not None and not self._grace_task.done():
            self._grace_task.cancel()
            self._log_event("viewer_grace_cancelled", viewers=len(self.viewers))
        self._grace_task = None
        self._log_event("viewer_join", viewers=len(self.viewers))
        state = "live" if self.is_active() else "waiting"
        await self._send_to(ws, {"type": "mirror_state", "state": state, "fps": self.fps, "viewers": len(self.viewers)})
        if self.assembler.packets > 0:
            await self._send_to(ws, self.assembler.full_frame_message())

    async def remove_viewer(self, ws: Any) -> None:
        self.viewers.discard(ws)
        self._viewer_send.pop(ws, None)
        self._log_event("viewer_leave", viewers=len(self.viewers))
        if not self.viewers and self.is_active():
            if self._grace_task is None or self._grace_task.done():
                self._grace_task = asyncio.create_task(self._viewer_grace_then_close())

    async def _viewer_grace_then_close(self) -> None:
        try:
            await asyncio.sleep(self.grace_sec)
        except asyncio.CancelledError:
            return
        if self.viewers:
            return
        for st in list(self.devices.values()):
            if st.active:
                await self._mark_stopped(st, reason="viewer_closed", notify_device=True)

    async def _send_to(self, ws: Any, msg: Any) -> None:
        fn = self._viewer_send.get(ws)
        if fn is None:
            return
        try:
            await fn(json.dumps(msg, ensure_ascii=False) if isinstance(msg, dict) else msg)
        except Exception:
            self.viewers.discard(ws)
            self._viewer_send.pop(ws, None)

    async def _broadcast(self, msg: Any) -> None:
        for ws in list(self.viewers):
            await self._send_to(ws, msg)

    async def _broadcast_state(self, state: str, **kw: Any) -> None:
        await self._broadcast({"type": "mirror_state", "state": state, "fps": self.fps, "viewers": len(self.viewers), **kw})

    async def _send_keyframe_nack(self) -> None:
        did = self.active_device_id
        if not did:
            return
        st = self.devices.get(did)
        if st is None or not st.active or st.send_json is None:
            return
        try:
            await st.send_json(
                {
                    "type": "baize.screen_mirror_ack",
                    "accepted": True,
                    "udp_port": self.udp_port,
                    "force_key": True,
                }
            )
            self.nacks_sent += 1
        except Exception as exc:  # pragma: no cover
            logger.debug("[%s] keyframe nack send failed: %s", did, exc)

    def _maybe_schedule_keyframe_nack(self) -> None:
        if not self.assembler.needs_keyframe or not self.is_active():
            return
        now = time.monotonic()
        if now - self.last_nack_mono < KEYFRAME_NACK_COOLDOWN_SEC:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.last_nack_mono = now
        self.assembler.needs_keyframe = False
        if self._nack_task is None or self._nack_task.done():
            self._nack_task = loop.create_task(self._send_keyframe_nack())

    # ---------------- UDP ingestion ----------------
    def ingest_datagram(self, data: bytes, addr: tuple[str, int] | None = None) -> MirrorPacket | None:
        self.total_udp_packets += 1
        self.last_packet_mono = time.monotonic()
        self.last_source = addr
        frames_before = self.assembler.frames
        pkt = self.assembler.apply(data)
        if pkt is None:
            return None
        if self.assembler.frames != frames_before:
            self._frame_times.append(time.monotonic())
            self._frame_event.set()
            if self.first_frame_pending and self.assembler.complete:
                self.first_frame_pending = False
                if self.capture_dir is not None:
                    try:
                        p = self.assembler.save_png(self.capture_dir / "mirror_live_capture.png")
                        self.first_frame_saved = str(p)
                        self._log_event("first_frame_saved", path=str(p))
                        logger.info("Saved first complete live mirror frame -> %s", p)
                    except Exception as exc:  # pragma: no cover
                        logger.warning("first frame PNG save failed: %s", exc)
        if self.assembler.needs_keyframe:
            self._maybe_schedule_keyframe_nack()
        return pkt

    async def _viewer_push_loop(self) -> None:
        last_stats = 0.0
        while True:
            try:
                await asyncio.wait_for(self._frame_event.wait(), timeout=0.025)
                self._frame_event.clear()
            except asyncio.TimeoutError:
                pass
            if self.assembler.flush_stale_pending():
                self._frame_times.append(time.monotonic())
                self._maybe_schedule_keyframe_nack()
            if not self.viewers:
                continue
            msg = self.assembler.take_dirty_rect_message()
            if msg is not None:
                await self._broadcast(msg)
            now = time.monotonic()
            if now - last_stats >= 1.0:
                last_stats = now
                await self._broadcast(
                    {
                        "type": "mirror_stats",
                        "state": "live" if self.is_active() else "waiting",
                        "fps": self.fps,
                        "viewers": len(self.viewers),
                        "packets": self.assembler.packets,
                        "frames": self.assembler.frames,
                    }
                )

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        hub = self

        class _Proto(asyncio.DatagramProtocol):
            def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:  # noqa: D401
                hub.ingest_datagram(data, addr)

        if self._transport is None:
            try:
                transport, _ = await loop.create_datagram_endpoint(_Proto, local_addr=("0.0.0.0", self.udp_port))
                self._transport = transport  # type: ignore[assignment]
                sock_obj = transport.get_extra_info("socket")
                if sock_obj is not None:
                    try:
                        sock_obj.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, UDP_SO_RCVBUF_BYTES)
                        self.udp_rcvbuf_bytes = int(sock_obj.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF))
                    except OSError as exc:
                        logger.debug("UDP SO_RCVBUF tune skipped: %s", exc)
                logger.info(
                    "Screen mirror UDP receiver listening on 0.0.0.0:%d (SO_RCVBUF=%d B)",
                    self.udp_port,
                    self.udp_rcvbuf_bytes,
                )
            except OSError as exc:
                logger.warning("Screen mirror UDP bind :%d failed: %s", self.udp_port, exc)
        if self._push_task is None:
            self._push_task = asyncio.create_task(self._viewer_push_loop())

    async def stop(self) -> None:
        if self._push_task is not None:
            self._push_task.cancel()
            self._push_task = None
        if self._nack_task is not None:
            self._nack_task.cancel()
            self._nack_task = None
        if self._grace_task is not None:
            self._grace_task.cancel()
            self._grace_task = None
        if self._transport is not None:
            self._transport.close()
            self._transport = None
