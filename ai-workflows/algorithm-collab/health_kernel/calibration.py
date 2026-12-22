"""Service-owned calibration artifacts. No coefficients or validation counts ship by default."""

from __future__ import annotations

from functools import lru_cache
from math import sqrt
from pathlib import Path
from statistics import NormalDist
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class ValidationCounts(Spec):
    hits: int = Field(ge=0, strict=True)
    trials: int = Field(gt=0, le=2**53, strict=True)

    @model_validator(mode="after")
    def check_hits(self):
        if self.hits > self.trials:
            raise ValueError("hits exceed validation cohort")
        return self

    def percentages(self) -> tuple[float, list[float]]:
        p = self.hits / self.trials
        z = NormalDist().inv_cdf(0.975)
        adjustment = z * z / self.trials
        center = p + adjustment / 2
        radius = z * sqrt((p * (1 - p) + adjustment / 4) / self.trials)
        return 100 * p, [
            max(0.0, 100 * (center - radius) / (1 + adjustment)),
            min(100.0, 100 * (center + radius) / (1 + adjustment)),
        ]


class Forecast(Spec):
    horizon_s: float = Field(gt=0, le=900)
    p0: float = Field(gt=0)
    q: float = Field(gt=0)


class Feature(Spec):
    chain: Literal["watch", "context"]
    metric: Literal["hr", "rmssd", "spo2", "stress_index", "steps"]
    slope: float
    intercept: float
    bias: float
    fresh_s: float = Field(gt=0, le=900)
    forecast: Forecast | None = None

    @model_validator(mode="after")
    def identifiable(self):
        if self.slope == 0:
            raise ValueError("constant mapping")
        if self.forecast and (self.chain != "watch" or self.forecast.horizon_s <= self.fresh_s):
            raise ValueError("prediction requires a wearable horizon beyond measurement freshness")
        return self


class ForecastBin(ValidationCounts):
    until_s: float = Field(gt=0)
    feature: str


class Pattern(Spec):
    features: list[str] = Field(min_length=1, max_length=7)
    covariance: list[list[float]]
    validation: ValidationCounts
    forecast_validation: list[ForecastBin] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_bins(self):
        last = {}
        for b in self.forecast_validation:
            age, p = last.get(b.feature, (0, self.validation.hits / self.validation.trials))
            if b.feature not in self.features or b.until_s <= age or b.hits / b.trials > p:
                raise ValueError("invalid forecast validation strata")
            last[b.feature] = (b.until_s, b.hits / b.trials)
        return self


class Calibration(Spec):
    schema_version: Literal[1]
    algorithm_version: Literal["baize-fusion-1"]
    calibration_id: str = Field(min_length=1)
    validation_dataset: str = Field(min_length=1)
    target: Literal["current_resting_load"]
    device_ids: list[str] = Field(min_length=1)
    activity: Literal["rest"]
    unit: str = Field(min_length=1)
    window_s: int = Field(gt=0, le=900)
    delta_task: float = Field(gt=0)
    conflict_cutoff: float = Field(gt=0)
    features: dict[str, Feature] = Field(min_length=1, max_length=7)
    patterns: list[Pattern] = Field(min_length=1)

    @model_validator(mode="after")
    def check_patterns(self):
        seen = set()
        for p in self.patterns:
            key = frozenset(p.features)
            if len(key) != len(p.features) or key in seen or not key.issubset(self.features):
                raise ValueError("ambiguous calibration pattern")
            seen.add(key)
        return self

    def pattern(self, keys) -> Pattern | None:
        return next((p for p in self.patterns if set(p.features) == set(keys)), None)


@lru_cache(maxsize=8)
def _load(path: str, modified_ns: int, size: int) -> Calibration:
    return Calibration.model_validate_json(Path(path).read_bytes())


def load_calibration(path: str | None) -> tuple[Calibration | None, str]:
    if not path:
        return None, "calibration_absent"
    try:
        stat = Path(path).stat()
        return _load(path, stat.st_mtime_ns, stat.st_size), "calibration_loaded"
    except (OSError, ValidationError, ValueError):
        return None, "calibration_invalid_or_incompatible"
