from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

ReportStyle = Literal["medical_reference", "guofeng_scroll"]


class ReportCreateRequest(BaseModel):
    is_demo: bool | None = None
    style: ReportStyle = "medical_reference"
    period_start: date
    period_end: date

    @model_validator(mode="after")
    def _check_period(self):
        if self.period_start > self.period_end:
            raise ValueError("period_start 不能晚于 period_end")
        return self


class ReportOut(BaseModel):
    is_demo: bool = False
    model_config = ConfigDict(from_attributes=True)

    id: str
    report_id: str | None = None
    user_id: str
    style: str
    period_start: date
    period_end: date
    status: str
    markdown_report: str
    medical_data: dict[str, Any] | None = None
    guofeng_data: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    error_code: str | None = None
    generated_at: datetime | None = None
    created_at: datetime


class ReportListItem(BaseModel):
    is_demo: bool = False
    model_config = ConfigDict(from_attributes=True)

    id: str
    report_id: str | None = None
    style: str
    period_start: date
    period_end: date
    status: str
    error_code: str | None = None
    generated_at: datetime | None = None
    created_at: datetime
