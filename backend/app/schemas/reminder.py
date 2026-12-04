from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ReminderCreate(BaseModel):
    type: str = Field(min_length=1, max_length=32)
    trigger_time: datetime
    text: str = Field(min_length=1)
    device_id: str | None = None
    related_session_id: str | None = None


class ReminderUpdate(BaseModel):
    trigger_time: datetime | None = None
    text: str | None = Field(default=None, min_length=1)


class ReminderStatusUpdate(BaseModel):
    status: str


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    device_id: str | None = None
    type: str
    trigger_time: datetime
    text: str
    status: str
    related_session_id: str | None = None
    created_at: datetime


class CarePlanRequest(BaseModel):
    care_level: str | None = None


class CarePlanOut(BaseModel):
    care_plan_id: str | None
    should_schedule: bool
    scheduled_at: datetime | None
    message: str | None
    reason: str


class ReminderAck(BaseModel):
    status: str = "acknowledged"
