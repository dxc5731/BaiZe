from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.session import SessionOut


class StarOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    session_id: str | None = None
    source: str | None = None
    title: str
    summary: str
    four_symbol: str | None = None
    star_host: str | None = None
    color: str | None = None
    emotion_type: str | None = None
    scene_tag: str | None = None
    tags: list[str] | None = None
    source: str | None = None
    device_id: str | None = None
    scene_images: list[str] | None = None
    star_time: datetime | None = None
    is_favorite: bool
    is_archived_to_sea: bool
    classic_note: str | None = None
    care_note: str | None = None
    created_at: datetime


class StarCreateResult(BaseModel):
    archived: bool
    star: StarOut | None = None
    reason: str | None = None


class StarPatch(BaseModel):
    title: str | None = Field(default=None, max_length=64)
    color: str | None = None
    emotion_type: str | None = None
    scene_tag: str | None = None
    tags: list[str] | None = None
    is_favorite: bool | None = None
    is_archived_to_sea: bool | None = None


class StarReviewCreate(BaseModel):
    new_color: str | None = None
    new_emotion_type: str | None = None
    new_note: str | None = None


class StarReviewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    star_id: str
    new_color: str | None = None
    new_emotion_type: str | None = None
    new_note: str | None = None
    reviewed_at: datetime


class StarReviewResult(BaseModel):
    review: StarReviewOut
    star: StarOut


class StarContinueRequest(BaseModel):
    channel: Literal["app", "device"] = "app"
    # App 端存在未闭合暂存会话时，需客户端二次确认是否开启新续谈
    force: bool = False


class StarContinueResult(BaseModel):
    status: Literal["created", "needs_confirm", "pending_device"]
    session: SessionOut | None = None
    existing_session_id: str | None = None
