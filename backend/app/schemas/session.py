from datetime import datetime
from pydantic import BaseModel, ConfigDict


class SessionBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    source: str
    status: str
    created_at: datetime
    closed_at: datetime | None = None


class SessionOut(SessionBase):
    pass


class SessionCreate(BaseModel):
    source: str = "app"


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    user_id: str
    role: str
    content: str
    created_at: datetime
