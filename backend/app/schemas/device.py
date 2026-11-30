from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class DeviceBindRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    name: str | None = None
    pair_code: str | None = None


class DeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    device_id: str
    name: str | None = None
    online_status: str
    default_user_id: str | None = None
    firmware_version: str | None = None
    created_at: datetime


class DeviceBindResult(BaseModel):
    device: DeviceOut
    already_bound: bool = False
