from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator


class MessageOut(BaseModel):
    is_demo: bool = False
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    user_id: str
    role: str
    content: str
    created_at: datetime
    attachments: list[str] | None = None

    @field_validator("attachments", mode="before")
    @classmethod
    def attachment_urls(cls, value):
        urls = (item.get("url") if isinstance(item, dict) else item for item in (value or []))
        return [url for url in urls if isinstance(url, str) and url] or None


class SendMessageRequest(BaseModel):
    """发消息入参：既有 ``content`` 语义不变，仅按 WF1Input 契约追加可选字段。"""

    content: str

    # WF1 新增：多模态附件 / 通道 / 访客态 / 触发来源 / 设备与客户端时间
    attachments: list[dict[str, Any]] | None = None
    channel: Literal["app", "device"] | None = None
    is_guest: bool = False
    is_demo: bool | None = None
    trigger_source: Literal[
        "chat", "voice_companion", "home_voice", "silent_comfort", "reminder_reply", "hd_capture_followup"
    ] | None = None
    device_context: dict[str, Any] | None = None
    multimodal: dict[str, Any] | None = None
    speaker_context: dict[str, Any] | None = None
    client_time: datetime | None = None

    @field_validator("trigger_source", mode="before")
    @classmethod
    def normalize_client_trigger(cls, value):
        return {
            "normal": "chat",
            "companion_inline": "chat",
            "voice_companion": "voice_companion",
            "hd_capture": "hd_capture_followup",
        }.get(value, value)

    @field_validator("attachments", mode="before")
    @classmethod
    def normalize_client_attachments(cls, value):
        if not isinstance(value, list):
            return value
        return [{"type": "image", "url": item} if isinstance(item, str) else item for item in value]


class SendMessageResponse(BaseModel):
    session_id: str
    message_id: str
