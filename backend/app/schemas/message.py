from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    user_id: str
    role: str
    content: str
    created_at: datetime


class SendMessageRequest(BaseModel):
    """发消息入参：既有 ``content`` 语义不变，仅按 WF1Input 契约追加可选字段。"""

    content: str

    # WF1 新增：多模态附件 / 通道 / 访客态 / 触发来源 / 设备与客户端时间
    attachments: list[dict[str, Any]] | None = None
    channel: Literal["app", "device"] | None = None
    is_guest: bool = False
    trigger_source: Literal[
        "chat", "silent_comfort", "reminder_reply", "hd_capture_followup"
    ] | None = None
    device_context: dict[str, Any] | None = None
    multimodal: dict[str, Any] | None = None
    client_time: datetime | None = None


class SendMessageResponse(BaseModel):
    session_id: str
    message_id: str
