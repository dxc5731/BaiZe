"""Adaptive Energy VAD, Pause Statistics & End-of-Turn Detector for 16kHz 60ms Uplink Frames."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import wave

import numpy as np


def save_pcm16_wav(path: Path, pcm: np.ndarray, sample_rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(pcm, dtype=np.int16).reshape(-1)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(arr.tobytes())


@dataclass
class VadTurnStats:
    total_duration_sec: float
    spoken_duration_sec: float
    utterance_span_sec: float
    pause_ratio: float
    pause_count: int
    peak_rms: float
    speech_detected: bool


@dataclass
class UplinkTurnTracker:
    sample_rate: int = 16000
    frame_duration_ms: int = 60
    min_speech_rms: float = 260.0
    min_silence_rms: float = 175.0
    speech_onset_frames: int = 2          # 120ms of voice confirms speech started
    trailing_silence_frames: int = 13     # ~780ms silence after speech ends turn
    no_speech_timeout_frames: int = 50    # ~3.0s after wake-up with no extra speech -> respond promptly
    max_turn_frames: int = 180            # ~10.8s max single turn cap

    frames_pcm: list[np.ndarray] = field(default_factory=list)
    noise_floor: float = 80.0
    total_frames: int = 0
    speech_started: bool = False
    consecutive_speech: int = 0
    consecutive_silence: int = 0
    active_speech_frames: int = 0
    peak_rms: float = 0.0
    first_speech_frame: int = -1
    last_speech_frame: int = -1
    pause_count: int = 0
    pending_pause_frames: int = 0
    completed: bool = False

    def reset(self) -> None:
        self.frames_pcm.clear()
        self.noise_floor = 80.0
        self.total_frames = 0
        self.speech_started = False
        self.consecutive_speech = 0
        self.consecutive_silence = 0
        self.active_speech_frames = 0
        self.peak_rms = 0.0
        self.first_speech_frame = -1
        self.last_speech_frame = -1
        self.pause_count = 0
        self.pending_pause_frames = 0
        self.completed = False

    def feed_pcm(self, pcm: np.ndarray) -> bool:
        """Feed one decoded 60ms PCM chunk. Returns True when utterance turn has ended."""
        if self.completed or pcm.size == 0:
            return self.completed

        frame_idx = self.total_frames
        self.frames_pcm.append(pcm)
        self.total_frames += 1

        rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2)))
        if rms > self.peak_rms:
            self.peak_rms = rms

        onset_thresh = max(self.min_speech_rms, self.noise_floor * 2.4)
        keep_thresh = max(self.min_silence_rms, self.noise_floor * 1.6)

        if not self.speech_started:
            if rms >= onset_thresh:
                self.consecutive_speech += 1
                self.active_speech_frames += 1
                if self.first_speech_frame < 0:
                    self.first_speech_frame = frame_idx
                self.last_speech_frame = frame_idx
                if self.consecutive_speech >= self.speech_onset_frames:
                    self.speech_started = True
                    self.consecutive_silence = 0
            else:
                if self.consecutive_speech > 0:
                    # False single-frame spike before onset
                    self.active_speech_frames = max(0, self.active_speech_frames - self.consecutive_speech)
                    self.first_speech_frame = -1
                    self.last_speech_frame = -1
                self.consecutive_speech = 0
                self.noise_floor = 0.90 * self.noise_floor + 0.10 * max(30.0, rms)
                if self.total_frames >= self.no_speech_timeout_frames:
                    self.completed = True
        else:
            if rms >= keep_thresh:
                if self.pending_pause_frames >= 3:
                    # >= 180ms mid-sentence pause followed by resumed speech
                    self.pause_count += 1
                self.pending_pause_frames = 0
                self.active_speech_frames += 1
                self.last_speech_frame = frame_idx
                self.consecutive_silence = 0
            else:
                self.pending_pause_frames += 1
                self.consecutive_silence += 1
                if self.consecutive_silence >= self.trailing_silence_frames:
                    self.completed = True

        if self.total_frames >= self.max_turn_frames:
            self.completed = True

        return self.completed

    @property
    def total_duration_sec(self) -> float:
        total_samples = sum(chunk.size for chunk in self.frames_pcm)
        return total_samples / float(self.sample_rate)

    @property
    def spoken_duration_sec(self) -> float:
        return (self.active_speech_frames * self.frame_duration_ms) / 1000.0

    @property
    def utterance_span_sec(self) -> float:
        if self.first_speech_frame < 0 or self.last_speech_frame < self.first_speech_frame:
            return 0.0
        span_frames = self.last_speech_frame - self.first_speech_frame + 1
        return (span_frames * self.frame_duration_ms) / 1000.0

    @property
    def pause_ratio(self) -> float:
        span = self.utterance_span_sec
        if span <= 0.0:
            return 0.0
        ratio = 1.0 - (self.spoken_duration_sec / span)
        return float(min(1.0, max(0.0, ratio)))

    def snapshot_stats(self) -> VadTurnStats:
        return VadTurnStats(
            total_duration_sec=round(self.total_duration_sec, 3),
            spoken_duration_sec=round(self.spoken_duration_sec, 3),
            utterance_span_sec=round(self.utterance_span_sec, 3),
            pause_ratio=round(self.pause_ratio, 3),
            pause_count=self.pause_count,
            peak_rms=round(self.peak_rms, 1),
            speech_detected=self.speech_started and self.spoken_duration_sec >= 0.12,
        )

    def get_all_pcm(self) -> np.ndarray:
        if not self.frames_pcm:
            return np.empty(0, dtype=np.int16)
        return np.concatenate(self.frames_pcm)
