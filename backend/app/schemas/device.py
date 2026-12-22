from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DeviceProvisionRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=64)
    claim_nonce: str | None = Field(default=None, max_length=128)


class DeviceProvisionResult(BaseModel):
    device_id: str
    pair_code: str
    expires_at: datetime
    claim_nonce: str | None = None


class DeviceClaimKeyRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    pair_code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    claim_nonce: str = Field(min_length=8, max_length=128)


class DeviceClaimKeyResult(BaseModel):
    device_id: str
    status: str
    bound: bool = False
    device_key: str | None = None


class DeviceBindRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    pair_code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    name: str | None = Field(default=None, max_length=64)


class DeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    name: str | None = None
    online_status: str
    default_user_id: str | None = None
    firmware_version: str | None = None
    temperature_c: float | None = None
    humidity_pct: float | None = None
    heart_rate_bpm: int | None = None
    spo2_pct: float | None = None
    ambient_lux: float | None = None
    is_dark_env: bool | None = None
    snapshot_url: str | None = None
    snapshot_captured_at: datetime | None = None
    breathing_sessions_7d: int | None = None
    avg_hr_drop_after_breathing: float | None = None
    created_at: datetime


class DeviceSnapshotOut(BaseModel):
    device_id: str
    snapshot_url: str | None = None
    captured_at: datetime | None = None
    online: bool = False


class DeviceTelemetryRecordOut(BaseModel):
    id: str
    record_type: str
    heart_rate_bpm: int | None = None
    spo2_pct: float | None = None
    temperature_c: float | None = None
    humidity_pct: float | None = None
    ambient_lux: float | None = None
    is_dark_env: bool | None = None
    breath_before_bpm: int | None = None
    breath_after_bpm: int | None = None
    duration_sec: int | None = None
    recorded_at: datetime


class DeviceTelemetrySummaryOut(BaseModel):
    device_id: str
    online: bool
    temperature_c: float | None = None
    humidity_pct: float | None = None
    ambient_lux: float | None = None
    is_dark_env: bool | None = None
    latest_heart_rate_bpm: int | None = None
    latest_spo2_pct: float | None = None
    pulse_recorded_at: datetime | None = None
    breathing_sessions_7d: int = 0
    avg_hr_drop_after_breathing: float | None = None
    recent_pulse: list[DeviceTelemetryRecordOut] = Field(default_factory=list)
    recent_breathing: list[DeviceTelemetryRecordOut] = Field(default_factory=list)


class DeviceBindResult(BaseModel):
    device: DeviceOut
    already_bound: bool = False
    device_key: str | None = None


class DeviceBoundUser(BaseModel):
    user_id: str
    phone: str
    nickname: str | None = None
    bound_at: datetime


class DevicePrimaryUserUpdate(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)


class DeviceDetailOut(BaseModel):
    device: DeviceOut
    online: bool
    bound_users: list[DeviceBoundUser]
    # 只增不改：C 端洞天可直接读取主理人，无需再翻 device.default_user_id
    default_user_id: str | None = None
    is_primary: bool = False
