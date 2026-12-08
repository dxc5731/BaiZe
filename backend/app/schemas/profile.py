"""用户画像结果读写模型（对应 user_profiles 表）。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ProfileTrigger = Literal["onboarding_quiz", "star_archived", "biometric_sync", "manual"]


class ProfileOut(BaseModel):
    """画像视图：无记录时返回空结构，不建默认行。"""

    portrait: dict[str, Any] | None = None
    config_suggestions: list[Any] = Field(default_factory=list)
    evidence: list[Any] = Field(default_factory=list)
    updated_at: datetime | None = None


class ProfileTriggerRequest(BaseModel):
    """WF3 触发入参：按触发源传入问卷 / 星辰 / 线索 / 作息统计。"""

    trigger: ProfileTrigger = "manual"
    quiz: dict[str, Any] | None = None
    star_id: str | None = None
    new_clues: dict[str, Any] | None = None
    rhythm_stats: dict[str, Any] | None = None


class ProfileTriggerResponse(BaseModel):
    status: str
    error_code: str | None = None
    portrait: dict[str, Any] | None = None
    config_suggestions: list[Any] = Field(default_factory=list)
    memories: list[Any] = Field(default_factory=list)
    evidence: list[Any] = Field(default_factory=list)
    updated_at: datetime | None = None
    preserved_previous: bool = False
