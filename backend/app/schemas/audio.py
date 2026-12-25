from typing import Literal

from pydantic import BaseModel, Field

# 五音：角/徵/宫/商/羽
ELEMENT_CHOICES = Literal["角", "徵", "宫", "商", "羽"]
AUDIO_ACTION = Literal["play", "stop"]


class AudioTrackOut(BaseModel):
    id: str
    name: str
    element: str
    description: str
    duration_seconds: int
    audio_url: str | None = None


class DeviceAudioRequest(BaseModel):
    track_id: str | None = None
    action: AUDIO_ACTION
    volume: int | None = Field(default=None, ge=0, le=100)


class DeviceAudioResult(BaseModel):
    sent: bool
    command_id: str | None = None
