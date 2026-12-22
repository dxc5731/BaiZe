from typing import Literal

from pydantic import BaseModel, Field, computed_field


class InterventionOutcome(BaseModel):
    pre_hr_bpm: float = Field(gt=0, allow_inf_nan=False)
    post_hr_bpm: float = Field(gt=0, allow_inf_nan=False)
    feedback: Literal["helpful", "no_effect", "unwell"]

    @computed_field
    @property
    def hr_delta_bpm(self) -> float:
        return self.pre_hr_bpm - self.post_hr_bpm

    @computed_field
    @property
    def weight_delta(self) -> float:
        # Subjective discomfort always lowers priority, even when pulse falls.
        if self.feedback == "unwell":
            return -0.2
        adjustment = min(0.05, max(-0.05, self.hr_delta_bpm / 400))
        return round((0.1 if self.feedback == "helpful" else -0.05) + adjustment, 4)
