"""BaiZe Layer 2 Telemetry Freshness Cache & Throttled Persistence Manager (Round 5).

核心职责：
1. 实时缓存板端 ``baize.telemetry``（AHT30 温漂校准温湿度、LTR-578ALS-01 光照/接近/暗光态、MAX30102 探脉）与 ``baize.sensor_event``；
2. 生理指标 45 秒保鲜窗口：
   - 区分“当前手指正搭在探脉窗上”与“刚测完松手不久”；
   - 松手后保留有效心率/血氧 45 秒（方便用户测完松手唤醒说“我有点心慌”时本轮对话仍携带刚测的 BPM/SpO2）；
   - 超过 45 秒未再探脉时，在 ``device_context`` 中显式置 ``heart_rate_bpm=None, spo2_pct=None``，杜绝陈旧读数误导大模型；
3. 持久化节流策略：
   - 祥云探脉锁定落库：手指持续有效探脉满 10 秒自动锁定上报一次，或测出有效读数后松手瞬间立即上报一次均值；
   - 微环境节流落库：首次收到有效温湿度、每满 5 分钟（300s），或温差 >= 1.2℃ / 湿差 >= 6.0%（带 30s 防抖）时异步落库 L3，避免每 5s 狂写 SQLite。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import statistics
import time
from typing import Any, Callable


PULSE_FRESHNESS_WINDOW_SEC = 45.0
PULSE_CONTINUOUS_LOCK_SEC = 10.0
ENV_PERSIST_INTERVAL_SEC = 300.0
ENV_MIN_DEBOUNCE_SEC = 30.0
ENV_TEMP_DELTA_THRESHOLD_C = 1.2
ENV_HUMIDITY_DELTA_THRESHOLD_PCT = 6.0


def _valid_hr(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    hr = int(round(float(val)))
    return hr if 40 <= hr <= 200 else None


def _valid_spo2(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    sp = int(round(float(val)))
    return sp if 80 <= sp <= 100 else None


def _opt_float(val: Any, ndigits: int = 1) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return round(float(val), ndigits)


def _opt_int(val: Any) -> int | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    return int(round(float(val)))


@dataclass
class PulseSample:
    mono_ts: float
    hr_bpm: int
    spo2_pct: int | None


@dataclass
class DeviceTelemetryTracker:
    device_id: str
    clock: Callable[[], float] = time.monotonic
    pulse_freshness_sec: float = PULSE_FRESHNESS_WINDOW_SEC
    pulse_lock_sec: float = PULSE_CONTINUOUS_LOCK_SEC
    env_interval_sec: float = ENV_PERSIST_INTERVAL_SEC

    # 最新传感器在线态与环境快照
    aht30_present: bool | None = None
    ltr578_present: bool | None = None
    ltr_chip: str | None = None
    qmi8658_present: bool | None = None
    max30102_present: bool | None = None

    temp_raw_c: float | None = None
    temp_offset_c: float | None = None
    temperature_c: float | None = None
    humidity_raw_pct: float | None = None
    humidity_pct: float | None = None
    als_raw: int | None = None
    ambient_lux: float | None = None
    ps_raw: int | None = None
    ps_baseline: int | None = None
    is_dark_env: bool = False
    screen_asleep: bool = False
    uptime_sec: int | None = None

    # Round 6 QMI8658 六轴 IMU 实时重力与角速度遥测快照
    acc_x_g: float | None = None
    acc_y_g: float | None = None
    acc_z_g: float | None = None
    acc_norm_g: float | None = None
    gyro_norm_dps: float | None = None
    tilt_delta_deg: float | None = None

    # Round 6/7 触屏、体感与呼吸引导交互统计
    interaction_counts: dict[str, int] = field(
        default_factory=lambda: {
            "poke": 0,
            "stroke": 0,
            "silent_comfort": 0,
            "breath_long_press": 0,
            "breath_done": 0,
            "fortune_req": 0,
        }
    )
    last_sdcard_audit: dict[str, Any] | None = None
    last_breath_done: dict[str, Any] | None = None
    breathing_records_emitted: int = 0

    # MAX30102 探脉实时与保鲜态
    finger_on_sensor: bool = False
    pulse_state: str = "idle"
    ir_dc: int | None = None
    red_dc: int | None = None
    pulse_confidence: float | None = None

    live_hr_bpm: int | None = None
    live_spo2_pct: int | None = None
    cached_hr_bpm: int | None = None
    cached_spo2_pct: int | None = None
    last_valid_pulse_mono: float | None = None
    finger_released_mono: float | None = None

    # 当前搭手探脉轮次累计（用于 10s 持续锁定或松手锁定单次落库）
    _active_touch_samples: list[PulseSample] = field(default_factory=list)
    _first_valid_in_touch_mono: float | None = None
    _touch_persisted: bool = False

    # 微环境节流状态
    _last_env_persist_mono: float | None = None
    _last_persisted_temp_c: float | None = None
    _last_persisted_hum_pct: float | None = None

    # 诊断统计与事件环形日志
    telemetry_frames_received: int = 0
    pulse_records_emitted: int = 0
    env_records_emitted: int = 0
    last_rx_mono: float | None = None
    last_rx_wall_ts: float | None = None
    recent_events: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=25))

    def ingest_telemetry(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """消费一帧 ``baize.telemetry``，返回需要异步上报 L3 ``/gateway/telemetry`` 的持久化记录列表。"""
        now = self.clock()
        self.telemetry_frames_received += 1
        self.last_rx_mono = now
        self.last_rx_wall_ts = time.time()
        to_persist: list[dict[str, Any]] = []

        # 1. 更新传感器在线标识
        for key, attr in (
            ("aht30_present", "aht30_present"),
            ("ltr578_present", "ltr578_present"),
            ("qmi8658_present", "qmi8658_present"),
            ("max30102_present", "max30102_present"),
        ):
            if isinstance(data.get(key), bool):
                setattr(self, attr, bool(data[key]))
        if isinstance(data.get("ltr_chip"), str) and data["ltr_chip"]:
            self.ltr_chip = str(data["ltr_chip"])

        # 2. 更新温湿度（校准值优先，兼容原始字段命名）
        raw_t = _opt_float(data.get("temp_raw_c"), 2)
        if raw_t is not None:
            self.temp_raw_c = raw_t
        off_t = _opt_float(data.get("temp_offset_c"), 2)
        if off_t is not None:
            self.temp_offset_c = off_t
        comp_t = _opt_float(
            data.get("temp_comp_c") if data.get("temp_comp_c") is not None else data.get("temperature_c"),
            1,
        )
        if comp_t is not None:
            self.temperature_c = comp_t

        raw_h = _opt_float(data.get("humidity_raw_rh"), 1)
        if raw_h is not None:
            self.humidity_raw_pct = raw_h
        comp_h = _opt_float(
            data.get("humidity_rh") if data.get("humidity_rh") is not None else data.get("humidity_pct"),
            1,
        )
        if comp_h is not None:
            self.humidity_pct = comp_h

        # 3. 更新光照、接近与暗光息屏态
        als_raw = _opt_int(data.get("als_raw"))
        if als_raw is not None:
            self.als_raw = als_raw
        lux = _opt_float(
            data.get("als_lux") if data.get("als_lux") is not None else data.get("ambient_lux"),
            1,
        )
        if lux is not None:
            self.ambient_lux = lux

        ps_r = _opt_int(data.get("ps_raw"))
        if ps_r is not None:
            self.ps_raw = ps_r
        ps_b = _opt_int(data.get("ps_baseline"))
        if ps_b is not None:
            self.ps_baseline = ps_b

        if isinstance(data.get("is_dark"), bool):
            self.is_dark_env = bool(data["is_dark"])
        elif isinstance(data.get("is_dark_env"), bool):
            self.is_dark_env = bool(data["is_dark_env"])

        if isinstance(data.get("screen_asleep"), bool):
            self.screen_asleep = bool(data["screen_asleep"])
        up_s = _opt_int(data.get("uptime_sec"))
        if up_s is not None:
            self.uptime_sec = up_s

        # 3.5 更新 Round 6 QMI8658 六轴 IMU 实时重力与姿态快照
        for key, attr, nd in (
            ("acc_x_g", "acc_x_g", 3),
            ("acc_y_g", "acc_y_g", 3),
            ("acc_z_g", "acc_z_g", 3),
            ("acc_norm_g", "acc_norm_g", 3),
            ("gyro_norm_dps", "gyro_norm_dps", 1),
            ("tilt_delta_deg", "tilt_delta_deg", 1),
        ):
            v = _opt_float(data.get(key), nd)
            if v is not None:
                setattr(self, attr, v)

        # 4. 更新 MAX30102 探脉状态机与 45s 保鲜窗口
        ir_val = _opt_int(data.get("ir_dc"))
        if ir_val is not None:
            self.ir_dc = ir_val
        red_val = _opt_int(data.get("red_dc"))
        if red_val is not None:
            self.red_dc = red_val
        conf_val = _opt_float(data.get("confidence"), 2)
        if conf_val is not None:
            self.pulse_confidence = conf_val
        if isinstance(data.get("pulse_state"), str) and data["pulse_state"]:
            self.pulse_state = str(data["pulse_state"])

        hr = _valid_hr(data.get("heart_rate_bpm"))
        spo2 = _valid_spo2(data.get("spo2_pct"))

        raw_finger = data.get("finger_detected")
        if not isinstance(raw_finger, bool):
            raw_finger = data.get("hr_present")
        finger_now = bool(raw_finger) if isinstance(raw_finger, bool) else (hr is not None)

        was_finger_on = self.finger_on_sensor
        self.finger_on_sensor = finger_now

        if finger_now:
            if not was_finger_on:
                # 新一次搭手开始：重置本轮搭手采样缓冲（未过期前仍保留上一轮保鲜值直至新值产出）
                self._active_touch_samples.clear()
                self._first_valid_in_touch_mono = None
                self._touch_persisted = False

            self.live_hr_bpm = hr
            self.live_spo2_pct = spo2
            if hr is not None:
                self.cached_hr_bpm = hr
                if spo2 is not None:
                    self.cached_spo2_pct = spo2
                self.last_valid_pulse_mono = now
                self.finger_released_mono = None
                if self._first_valid_in_touch_mono is None:
                    self._first_valid_in_touch_mono = now
                self._active_touch_samples.append(PulseSample(mono_ts=now, hr_bpm=hr, spo2_pct=spo2))

                # 持续有效探脉满 10s -> 锁定上报一条探脉生理记录
                if (
                    not self._touch_persisted
                    and self._first_valid_in_touch_mono is not None
                    and (now - self._first_valid_in_touch_mono) >= self.pulse_lock_sec
                    and len(self._active_touch_samples) >= 2
                ):
                    rec = self._build_locked_pulse_record(now)
                    if rec is not None:
                        to_persist.append(rec)
                        self._touch_persisted = True
        else:
            # 手指未搭放或刚刚移开：实时显示立即置空，保鲜窗口从松手时刻起计时 45s
            self.live_hr_bpm = None
            self.live_spo2_pct = None
            if was_finger_on:
                if self.cached_hr_bpm is not None and self.last_valid_pulse_mono is not None:
                    self.finger_released_mono = now
                if not self._touch_persisted and self._active_touch_samples:
                    rec = self._build_locked_pulse_record(now)
                    if rec is not None:
                        to_persist.append(rec)
                        self._touch_persisted = True
                self._active_touch_samples.clear()
                self._first_valid_in_touch_mono = None

        # 5. 微环境节流持久化检查
        if self._should_persist_environment(now, already_persisted_pulse=bool(to_persist)):
            env_rec: dict[str, Any] = {
                "record_type": "environment",
                "temperature_c": self.temperature_c,
                "humidity_pct": self.humidity_pct,
                "ambient_lux": self.ambient_lux,
                "is_dark_env": self.is_dark_env,
            }
            to_persist.append(env_rec)
            self.env_records_emitted += 1
            self._mark_env_persisted(now)

        return to_persist

    def ingest_sensor_event(self, data: dict[str, Any]) -> None:
        """记录 ``baize.sensor_event``（如 ``proximity_greet``、``poke``、``stroke``、``silent_comfort``、``sdcard_audit``）。"""
        now = self.clock()
        ev_name = str(data.get("event") or "unknown")
        if isinstance(data.get("is_dark"), bool):
            self.is_dark_env = bool(data["is_dark"])
        if ev_name == "dark_sleep_enter":
            self.screen_asleep = True
        elif ev_name in {"dark_sleep_wake", "proximity_greet", "poke", "stroke", "silent_comfort"}:
            self.screen_asleep = False
        if _opt_int(data.get("ps_raw")) is not None:
            self.ps_raw = _opt_int(data.get("ps_raw"))
        if _opt_float(data.get("als_lux"), 1) is not None:
            self.ambient_lux = _opt_float(data.get("als_lux"), 1)

        if ev_name in self.interaction_counts:
            self.interaction_counts[ev_name] += 1
        elif ev_name != "unknown":
            self.interaction_counts[ev_name] = self.interaction_counts.get(ev_name, 0) + 1

        if ev_name == "sdcard_audit":
            self.last_sdcard_audit = {
                "mounted": bool(data.get("mounted")),
                "mount_mode": data.get("mount_mode"),
                "manifest_ready": bool(data.get("manifest_ready")),
                "bootstrapped_this_boot": bool(data.get("bootstrapped_this_boot")),
                "total_mb": data.get("total_mb"),
                "free_mb": data.get("free_mb"),
                "baize_files": data.get("baize_files"),
                "baize_bytes": data.get("baize_bytes"),
                "factory_entries": data.get("factory_entries"),
                "bootstrap_ms": data.get("bootstrap_ms"),
            }

        event_record: dict[str, Any] = {
            "event": ev_name,
            "ps_raw": data.get("ps_raw"),
            "ps_baseline": data.get("ps_baseline"),
            "als_lux": data.get("als_lux"),
            "is_dark": data.get("is_dark"),
            "reason": data.get("reason"),
            "mono_ts": round(now, 2),
            "wall_ts": round(time.time(), 2),
        }
        for opt_k in (
            "sub_type",
            "x",
            "y",
            "dx",
            "duration_ms",
            "count_12s",
            "has_image",
            "frame_id",
            "vision_privacy",
            "skin_id",
            "solar_term",
            "solar_term_auto",
            "mounted",
            "manifest_ready",
            "baize_files",
            "factory_entries",
            "total_mb",
        ):
            if data.get(opt_k) is not None:
                event_record[opt_k] = data.get(opt_k)

        self.recent_events.append(event_record)

    def record_fortune_request(self) -> None:
        self.interaction_counts["fortune_req"] = self.interaction_counts.get("fortune_req", 0) + 1

    def record_breath_done(self, data: dict[str, Any]) -> dict[str, Any]:
        """消费板端 ``baize.breath_done``，更新诊断快照并生成上报 L3 ``/api/v1/gateway/telemetry`` 的呼吸记录。"""
        self.interaction_counts["breath_done"] = self.interaction_counts.get("breath_done", 0) + 1
        self.breathing_records_emitted += 1
        dur = _opt_int(data.get("duration_sec"))
        cycles = _opt_int(data.get("cycles")) or 2
        before_raw = _opt_int(data.get("before_bpm", data.get("hr_before_bpm")))
        after_raw = _opt_int(data.get("after_bpm", data.get("hr_after_bpm")))
        spo2_raw = _opt_int(data.get("spo2_pct"))

        before_bpm = before_raw if (before_raw is not None and 35 <= before_raw <= 210) else None
        after_bpm = after_raw if (after_raw is not None and 35 <= after_raw <= 210) else None
        spo2_pct = spo2_raw if (spo2_raw is not None and 70 <= spo2_raw <= 100) else None

        summary = {
            "duration_sec": dur if (dur is not None and dur >= 0) else 0,
            "cycles": cycles,
            "before_bpm": before_bpm,
            "after_bpm": after_bpm,
            "hr_drop_bpm": (before_bpm - after_bpm) if (before_bpm is not None and after_bpm is not None) else None,
            "spo2_pct": spo2_pct,
            "wall_ts": round(time.time(), 2),
        }
        self.last_breath_done = summary
        self.recent_events.append({"event": "breath_done", **summary})
        return {
            "event_type": "breathing",
            "record_type": "breathing",
            "duration_sec": summary["duration_sec"],
            "before_bpm": before_bpm,
            "after_bpm": after_bpm,
            "spo2_pct": spo2_pct,
            "extra": {"cycles": cycles},
        }

    def _build_locked_pulse_record(self, now: float) -> dict[str, Any] | None:
        if not self._active_touch_samples:
            return None
        hrs = [s.hr_bpm for s in self._active_touch_samples]
        spo2s = [s.spo2_pct for s in self._active_touch_samples if s.spo2_pct is not None]
        med_hr = int(round(statistics.median(hrs)))
        med_spo2 = int(round(statistics.median(spo2s))) if spo2s else self.cached_spo2_pct
        self.cached_hr_bpm = med_hr
        if med_spo2 is not None:
            self.cached_spo2_pct = med_spo2

        self.pulse_records_emitted += 1
        if self.temperature_c is not None or self.humidity_pct is not None:
            self._mark_env_persisted(now)

        return {
            "record_type": "pulse",
            "heart_rate_bpm": med_hr,
            "spo2_pct": med_spo2,
            "temperature_c": self.temperature_c,
            "humidity_pct": self.humidity_pct,
            "ambient_lux": self.ambient_lux,
            "is_dark_env": self.is_dark_env,
            "extra": {
                "samples_count": len(self._active_touch_samples),
                "ir_dc": self.ir_dc,
                "confidence": self.pulse_confidence,
            },
        }

    def _mark_env_persisted(self, now: float) -> None:
        self._last_env_persist_mono = now
        if self.temperature_c is not None:
            self._last_persisted_temp_c = self.temperature_c
        if self.humidity_pct is not None:
            self._last_persisted_hum_pct = self.humidity_pct

    def _should_persist_environment(self, now: float, *, already_persisted_pulse: bool) -> bool:
        if already_persisted_pulse:
            return False
        if self.temperature_c is None and self.humidity_pct is None:
            return False
        if self._last_env_persist_mono is None:
            return True
        elapsed = now - self._last_env_persist_mono
        if elapsed >= self.env_interval_sec:
            return True
        if elapsed < ENV_MIN_DEBOUNCE_SEC:
            return False
        if (
            self.temperature_c is not None
            and self._last_persisted_temp_c is not None
            and abs(self.temperature_c - self._last_persisted_temp_c) >= ENV_TEMP_DELTA_THRESHOLD_C
        ):
            return True
        if (
            self.humidity_pct is not None
            and self._last_persisted_hum_pct is not None
            and abs(self.humidity_pct - self._last_persisted_hum_pct) >= ENV_HUMIDITY_DELTA_THRESHOLD_PCT
        ):
            return True
        return False

    def get_effective_biometrics(self) -> tuple[int | None, int | None, str, float]:
        """返回 ``(heart_rate_bpm, spo2_pct, status, remaining_fresh_sec)``。"""
        now = self.clock()
        if self.finger_on_sensor and self.live_hr_bpm is not None:
            return self.live_hr_bpm, (self.live_spo2_pct or self.cached_spo2_pct), "live_finger_on", self.pulse_freshness_sec

        if self.cached_hr_bpm is not None and self.last_valid_pulse_mono is not None:
            anchor = self.finger_released_mono if self.finger_released_mono is not None else self.last_valid_pulse_mono
            age = max(0.0, now - anchor)
            if age <= self.pulse_freshness_sec:
                return (
                    self.cached_hr_bpm,
                    self.cached_spo2_pct,
                    "fresh_window_after_release" if not self.finger_on_sensor else "finger_measuring_keep_fresh",
                    round(self.pulse_freshness_sec - age, 1),
                )

        return None, None, "expired_or_empty", 0.0

    def build_device_context(
        self,
        *,
        vision_privacy: bool = True,
    ) -> dict[str, Any]:
        """构造注入 L3 ``POST /api/v1/gateway/sessions/chat`` 的 ``device_context``。"""
        hr, spo2, _status, _rem = self.get_effective_biometrics()
        return {
            "device_id": self.device_id,
            "online": True,
            "vision_privacy": vision_privacy,
            "temperature_c": self.temperature_c,
            "humidity_pct": self.humidity_pct,
            "heart_rate_bpm": hr,
            "spo2_pct": spo2,
            "ambient_lux": self.ambient_lux,
            "is_dark_env": self.is_dark_env,
        }

    def snapshot_debug(self) -> dict[str, Any]:
        hr, spo2, bio_status, rem_sec = self.get_effective_biometrics()
        return {
            "device_id": self.device_id,
            "telemetry_frames_received": self.telemetry_frames_received,
            "last_rx_wall_ts": self.last_rx_wall_ts,
            "uptime_sec": self.uptime_sec,
            "sensors_present": {
                "aht30_0x38": self.aht30_present,
                "ltr578_0x53": self.ltr578_present,
                "ltr_chip": self.ltr_chip,
                "qmi8658_0x6a": self.qmi8658_present,
                "max30102_0x57": self.max30102_present,
            },
            "environment": {
                "temp_raw_c": self.temp_raw_c,
                "temp_offset_c": self.temp_offset_c,
                "temperature_c": self.temperature_c,
                "humidity_raw_pct": self.humidity_raw_pct,
                "humidity_pct": self.humidity_pct,
                "als_raw": self.als_raw,
                "ambient_lux": self.ambient_lux,
                "ps_raw": self.ps_raw,
                "ps_baseline": self.ps_baseline,
                "is_dark_env": self.is_dark_env,
                "screen_asleep": self.screen_asleep,
            },
            "biometrics": {
                "finger_on_sensor": self.finger_on_sensor,
                "pulse_state": self.pulse_state,
                "ir_dc": self.ir_dc,
                "red_dc": self.red_dc,
                "confidence": self.pulse_confidence,
                "live_hr_bpm": self.live_hr_bpm,
                "live_spo2_pct": self.live_spo2_pct,
                "effective_heart_rate_bpm": hr,
                "effective_spo2_pct": spo2,
                "freshness_status": bio_status,
                "freshness_remaining_sec": rem_sec,
            },
            "imu": {
                "acc_x_g": self.acc_x_g,
                "acc_y_g": self.acc_y_g,
                "acc_z_g": self.acc_z_g,
                "acc_norm_g": self.acc_norm_g,
                "gyro_norm_dps": self.gyro_norm_dps,
                "tilt_delta_deg": self.tilt_delta_deg,
            },
            "interactions": dict(self.interaction_counts),
            "last_breath_done": self.last_breath_done,
            "sdcard": self.last_sdcard_audit,
            "persistence": {
                "pulse_records_emitted": self.pulse_records_emitted,
                "env_records_emitted": self.env_records_emitted,
                "breathing_records_emitted": self.breathing_records_emitted,
            },
            "recent_events": list(self.recent_events),
        }
