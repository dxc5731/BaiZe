"""用户画像结果读写模型（对应 user_profiles 表）。"""

from typing import Any

from pydantic import BaseModel, Field


class ProfileOut(BaseModel):
    """画像视图：无记录时返回空结构，不建默认行。"""

    portrait: dict[str, Any] | None = None
    config_suggestions: list[Any] = Field(default_factory=list)
    evidence: list[Any] = Field(default_factory=list)
