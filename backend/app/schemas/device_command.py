from typing import Any

from pydantic import BaseModel, Field


class DeviceCommandRequest(BaseModel):
    type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class DeviceCommandResult(BaseModel):
    sent: bool
    command_id: str | None = None


class DeviceOnlineResult(BaseModel):
    device_id: str
    online: bool
