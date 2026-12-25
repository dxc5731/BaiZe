from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DeviceProvisionRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=64)


class DeviceProvisionResult(BaseModel):
    device_id: str
    pair_code: str
    expires_at: datetime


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
    created_at: datetime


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


class DeviceSnapshotIn(BaseModel):
    """桌搭实景镜头上报（可选）：设备/服务端可推最新一帧地址。"""

    snapshot_url: str | None = Field(default=None, max_length=255)
    frame_base64: str | None = None
    captured_at: datetime | None = None


class DeviceSnapshotOut(BaseModel):
    snapshot_url: str | None = None
    frame_base64: str | None = None
    stream_url: str | None = None
    captured_at: datetime | None = None
    online_status: str | None = None
