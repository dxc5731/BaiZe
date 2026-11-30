from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class StarOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    session_id: str | None = None
    title: str
    summary: str
    four_symbol: str | None = None
    star_host: str | None = None
    color: str | None = None
    emotion_type: str | None = None
    created_at: datetime


class StarCreateResult(BaseModel):
    archived: bool
    star: StarOut | None = None
    reason: str | None = None


class StarPatch(BaseModel):
    title: str | None = Field(default=None, max_length=64)
    color: str | None = None
    emotion_type: str | None = None
