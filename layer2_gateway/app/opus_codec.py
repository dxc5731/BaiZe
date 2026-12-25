"""Opus 16kHz Mono Naked-Frame Codec & BinaryProtocol2 Wire Framing (Windows PyAV/libopus)."""

from __future__ import annotations

from fractions import Fraction
import struct
from typing import Iterable

import av
import numpy as np

# CONTRACT_L1_L2_L3.md Section 3.1: BinaryProtocol2 (16-byte Big-Endian header)
# uint16 version (2), uint16 type (0=OPUS, 1=JSON, 2=JPEG), uint32 reserved, uint32 timestamp, uint32 payload_size
BP2_STRUCT = struct.Struct(">HHIII")
BP2_VERSION = 2
BP2_TYPE_OPUS = 0
BP2_TYPE_JSON = 1
BP2_TYPE_JPEG = 2


def pack_bp2_opus(opus_payload: bytes, timestamp_ms: int = 0, reserved: int = 0) -> bytes:
    header = BP2_STRUCT.pack(
        BP2_VERSION,
        BP2_TYPE_OPUS,
        reserved & 0xFFFFFFFF,
        timestamp_ms & 0xFFFFFFFF,
        len(opus_payload),
    )
    return header + opus_payload


def unpack_bp2_frame(raw_frame: bytes) -> tuple[int, int, int, int, bytes]:
    """Unpack BinaryProtocol2 frame -> (version, msg_type, reserved, timestamp_ms, payload)."""
    if len(raw_frame) < BP2_STRUCT.size:
        raise ValueError(f"Frame too short for BinaryProtocol2 header: {len(raw_frame)} bytes")
    version, msg_type, reserved, timestamp_ms, payload_size = BP2_STRUCT.unpack_from(raw_frame, 0)
    end = BP2_STRUCT.size + payload_size
    if end > len(raw_frame):
        raise ValueError(
            f"Truncated BinaryProtocol2 payload: declared={payload_size}, actual={len(raw_frame) - BP2_STRUCT.size}"
        )
    return version, msg_type, reserved, timestamp_ms, raw_frame[BP2_STRUCT.size:end]


class OpusFrameEncoder:
    """Encodes 16kHz 16-bit mono PCM into naked RFC 6716 Opus frames (default 60ms = 960 samples)."""

    def __init__(
        self,
        sample_rate: int = 16000,
        channels: int = 1,
        frame_duration_ms: int = 60,
        bitrate: int = 24000,
    ) -> None:
        if channels != 1:
            raise ValueError("BaiZe voice pipeline requires mono (channels=1)")
        self.sample_rate = sample_rate
        self.channels = channels
        self.frame_duration_ms = frame_duration_ms
        self.frame_samples = sample_rate * frame_duration_ms // 1000

        ctx = av.CodecContext.create("libopus", "w")
        ctx.sample_rate = sample_rate
        ctx.layout = "mono"
        ctx.format = "s16"
        ctx.bit_rate = bitrate
        ctx.time_base = Fraction(1, sample_rate)
        ctx.options = {
            "frame_duration": str(frame_duration_ms),
            "application": "voip",
            "vbr": "on",
        }
        ctx.open()
        self._ctx = ctx
        self._pts = 0
        self._residual = np.empty(0, dtype=np.int16)

    @property
    def codec_frame_size(self) -> int:
        return int(self._ctx.frame_size or self.frame_samples)

    def encode_frame(self, pcm_960: np.ndarray) -> list[bytes]:
        """Encode exact frame_samples int16 array into naked Opus packet(s)."""
        arr = np.asarray(pcm_960, dtype=np.int16).reshape(-1)
        if arr.size != self.frame_samples:
            raise ValueError(f"Expected {self.frame_samples} samples, got {arr.size}")

        frame = av.AudioFrame.from_ndarray(arr.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self.sample_rate
        frame.pts = self._pts
        self._pts += arr.size

        packets = self._ctx.encode(frame)
        return [bytes(p) for p in packets if len(bytes(p)) > 0]

    def encode_pcm_stream(self, pcm_samples: np.ndarray, flush_pad: bool = False) -> list[bytes]:
        """Chunk arbitrary-length 16kHz int16 mono PCM into 60ms naked Opus packets."""
        arr = np.asarray(pcm_samples, dtype=np.int16).reshape(-1)
        if self._residual.size > 0:
            arr = np.concatenate([self._residual, arr])

        out: list[bytes] = []
        offset = 0
        while offset + self.frame_samples <= arr.size:
            chunk = arr[offset : offset + self.frame_samples]
            out.extend(self.encode_frame(chunk))
            offset += self.frame_samples

        self._residual = arr[offset:].copy()
        if flush_pad and self._residual.size > 0:
            padded = np.zeros(self.frame_samples, dtype=np.int16)
            padded[: self._residual.size] = self._residual
            self._residual = np.empty(0, dtype=np.int16)
            out.extend(self.encode_frame(padded))
        return out


class OpusFrameDecoder:
    """Decodes naked RFC 6716 Opus frames from ESP32-S3 into 16kHz 16-bit mono PCM."""

    def __init__(self, sample_rate: int = 16000) -> None:
        self.sample_rate = sample_rate
        try:
            ctx = av.CodecContext.create("libopus", "r")
        except Exception:
            ctx = av.CodecContext.create("opus", "r")
        ctx.sample_rate = sample_rate
        ctx.layout = "mono"
        ctx.open()
        self._ctx = ctx
        self._resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)

    def decode_packet(self, opus_payload: bytes) -> np.ndarray:
        if not opus_payload:
            return np.empty(0, dtype=np.int16)
        pkt = av.Packet(opus_payload)
        frames = self._ctx.decode(pkt)
        chunks: list[np.ndarray] = []
        for frame in frames:
            for rframe in self._resampler.resample(frame):
                arr = rframe.to_ndarray().reshape(-1).astype(np.int16, copy=False)
                chunks.append(arr.copy())
        if not chunks:
            return np.empty(0, dtype=np.int16)
        return np.concatenate(chunks) if len(chunks) > 1 else chunks[0]

    def flush(self) -> np.ndarray:
        """Flush trailing samples held in swresample FIR filter delay line."""
        chunks: list[np.ndarray] = []
        for rframe in self._resampler.resample(None):
            arr = rframe.to_ndarray().reshape(-1).astype(np.int16, copy=False)
            chunks.append(arr.copy())
        if not chunks:
            return np.empty(0, dtype=np.int16)
        return np.concatenate(chunks) if len(chunks) > 1 else chunks[0]

    def decode_packets(self, packets: Iterable[bytes], flush: bool = True) -> np.ndarray:
        decoded = [self.decode_packet(p) for p in packets]
        if flush:
            tail = self.flush()
            if tail.size > 0:
                decoded.append(tail)
        non_empty = [d for d in decoded if d.size > 0]
        if not non_empty:
            return np.empty(0, dtype=np.int16)
        return np.concatenate(non_empty)
