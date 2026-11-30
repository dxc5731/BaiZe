from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ActionCardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    state_label: str | None = None
    timing: str | None = None
    duration: str | None = None
    method: str
    contraindication: str | None = None
    source_ref: str | None = None
    category: str | None = None
    risk_level: str


class ActionFeedbackCreate(BaseModel):
    # 取值遵循《数据对象草案》冻结枚举：做了 / 没做 / 好一些
    result: Literal["done", "skipped", "better"]
    star_id: str | None = None


class ActionFeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    action_card_id: str | None = None
    star_id: str | None = None
    result: str
    created_at: datetime
