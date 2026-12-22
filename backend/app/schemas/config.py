from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UserConfigUpdate(BaseModel):
    personality_tone: str | None = None
    empathy_ratio: int | None = Field(default=None, ge=0, le=100)
    wake_word: str | None = None
    ignore_foods: list[str] | None = None
    sensitive_topics: list[str] | None = None
    dnd_start: str | None = None
    dnd_end: str | None = None
    care_level: str | None = None
    dark_avoid: bool | None = None
    dark_dnd: bool | None = None
    vision_privacy: bool | None = None
    skin_id: str | None = None
    voice_id: str | None = None
    volume: int | None = Field(default=None, ge=0, le=100)
    solar_term_auto: bool | None = None
    solar_term: str | None = None


class UserConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    personality_tone: str | None = None
    empathy_ratio: int | None = None
    wake_word: str | None = None
    ignore_foods: list[str] | None = None
    sensitive_topics: list[str] | None = None
    dnd_start: str | None = None
    dnd_end: str | None = None
    care_level: str | None = None
    dark_avoid: bool
    vision_privacy: bool
    skin_id: str | None = None
    voice_id: str | None = None
    pending_star_id: str | None = None
    volume: int | None = None
    solar_term_auto: bool = True
    solar_term: str | None = None
    created_at: datetime
    updated_at: datetime
