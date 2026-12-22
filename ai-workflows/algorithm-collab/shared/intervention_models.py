"""ESP32 text-only transport schema."""

from enum import Enum
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

ScreenText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=False,
        min_length=1,
        pattern=r"^[一-鿿A-Za-z0-9 ，。！？、：；（）【】,.!?:;()\[\]%+|/\-]+$",
    ),
]


class InterventionRoute(str, Enum):
    remeasure_now = "remeasure_now"
    critical_safety_alert = "critical_safety_alert"
    suppress_habit_or_flow = "suppress_habit_or_flow"
    ask_clarification_only = "ask_clarification_only"
    empathy_empower_popup = "empathy_empower_popup"
    gentle_stress_popup = "gentle_stress_popup"
    observe_quietly = "observe_quietly"
    diet_care_popup = "diet_care_popup"
    bedtime_care_popup = "bedtime_care_popup"


class PopupButtonSpec(BaseModel):
    button_id: str
    label: str = Field(pattern=r"^[一-鿿0-9]{1,6}$")
    role: Literal["primary", "secondary"]
    action: str


class TextBreathingGuideSpec(BaseModel):
    duration_sec: int = Field(default=60, gt=0)
    inhale_sec: int = Field(default=4, gt=0)
    hold_sec: int = Field(default=2, ge=0)
    exhale_sec: int = Field(default=4, gt=0)
    cycles: int = Field(default=6, gt=0)
    phase_texts: list[ScreenText] = Field(
        default_factory=lambda: ["吸气 4秒", "屏息 2秒", "慢呼 4秒"], min_length=3, max_length=3
    )

    @model_validator(mode="after")
    def check_duration(self):
        if self.duration_sec != self.cycles * (self.inhale_sec + self.hold_sec + self.exhale_sec):
            raise ValueError("breathing cycle duration mismatch")
        return self


class Esp32SmallScreenPopupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    popup_id: str
    fullscreen: Literal[True] = True
    priority: Literal["normal", "high", "critical"]
    vibrate_mode: Literal["none", "gentle_double", "alert_triple"]
    star_color_hex: str = Field(pattern=r"^#[A-Fa-f0-9]{6}$")
    top_status_line: ScreenText = Field(max_length=24)
    title: ScreenText = Field(max_length=8)
    primary_text: ScreenText = Field(max_length=40)
    scroll_detail_text: ScreenText = Field(max_length=60)
    buttons: list[PopupButtonSpec] = Field(min_length=1, max_length=2)
    breathing_guide: TextBreathingGuideSpec | None = None


class InterventionDecision(BaseModel):
    decision_id: str
    user_id: str
    evaluated_at: AwareDatetime
    route: InterventionRoute
    should_popup: bool
    suppression_reason: str | None = None
    popup_payload: Esp32SmallScreenPopupPayload | None = None
    action_card_code: str | None = None
    recommended_audio_id: str | None = None
    matched_memory_ids: list[str] = Field(default_factory=list)
    competence_evidence_ids: list[str] = Field(default_factory=list)
    trigger_evidence_ids: list[str] = Field(default_factory=list)
    snapshot_id: str | None = None
    cooldown_until: AwareDatetime | None = None
    is_demo: bool = False

    @model_validator(mode="after")
    def check_route(self):
        silent = self.route in (
            InterventionRoute.suppress_habit_or_flow,
            InterventionRoute.observe_quietly,
        )
        if silent == self.should_popup or self.should_popup != (self.popup_payload is not None):
            raise ValueError("route and popup presence disagree")
        if self.popup_payload:
            tag = "[演示数据]" if self.is_demo else "[设备实测]"
            if tag not in self.popup_payload.scroll_detail_text:
                raise ValueError("missing provenance")
        return self
