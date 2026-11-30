from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MemoryCreate(BaseModel):
    type: str
    content: str = Field(min_length=1)
    importance: float = 0.5
    evidence: dict[str, Any] | None = None


class MemoryPatch(BaseModel):
    content: str | None = None
    importance: float | None = None
    evidence: dict[str, Any] | None = None
    status: str | None = None


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    type: str
    content: str
    importance: float
    evidence: dict[str, Any] | None = None
    status: str
    created_at: datetime
    updated_at: datetime
