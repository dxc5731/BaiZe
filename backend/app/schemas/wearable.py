from pydantic import BaseModel, ConfigDict


class WearableSnapshotIn(BaseModel):
    """穿戴/健康快照上报：宽容接收，未知字段一并保留。"""

    model_config = ConfigDict(extra="allow")

    sleep_hours: float | None = None
    deep_sleep_hours: float | None = None
    light_sleep_hours: float | None = None
    awake_count: int | None = None
    sleep_quality_score: int | None = None
    resting_hr: int | None = None
    current_hr: int | None = None
    stress_index: int | None = None
    stress_trend: str | None = None
    weight_kg: float | None = None
    body_fat_pct: float | None = None
    muscle_pct: float | None = None
    bmi: float | None = None
    steps: int | None = None
    active_minutes: int | None = None
    daily_mood: str | None = None
    desk_camera_frame_url: str | None = None
    data_source: str | None = None
    updated_at: str | None = None
