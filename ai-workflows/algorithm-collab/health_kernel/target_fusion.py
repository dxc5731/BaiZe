"""Target-space fusion. Input features share a target, activity and evaluation window."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import combinations
from math import isfinite, sqrt

import numpy as np

from .calibration import Calibration, Feature, Pattern


@dataclass(frozen=True)
class Estimate:
    feature: str
    value: float
    root: str
    fact_id: str
    measured_at: datetime
    expires: datetime
    age_s: float
    observed_value: float
    observed_unit: str
    device_id: str
    prediction_variance: float | None = None


def estimate(
    name: str,
    spec: Feature,
    fact: dict,
    now: datetime,
    window_s: int,
    *,
    continuous: bool,
    missing: bool = False,
) -> Estimate | None:
    age = (now - fact["measured_at"]).total_seconds()
    if not 0 <= age < window_s or fact["activity_state"] != "rest" or fact["origin"] != "observed":
        return None
    extra = None
    horizon = spec.fresh_s
    if missing or age >= spec.fresh_s:
        if not spec.forecast or not continuous or age >= spec.forecast.horizon_s:
            return None
        extra = spec.forecast.p0 + spec.forecast.q * age
        horizon = spec.forecast.horizon_s
    value = spec.slope * fact["value"] + spec.intercept - spec.bias
    if not isfinite(value) or (extra is not None and not isfinite(extra)):
        return None
    return Estimate(
        name,
        value,
        fact["source_event_id"],
        fact["id"],
        fact["measured_at"],
        fact["measured_at"] + timedelta(seconds=min(horizon, window_s)),
        age,
        fact["value"],
        fact["unit"],
        fact["device_id"],
        extra,
    )


def covariance_for(pattern: Pattern, rows: list[Estimate]) -> np.ndarray:
    cov = np.array(pattern.covariance, dtype=float)
    n = len(rows)
    if cov.shape != (n, n) or not np.all(np.isfinite(cov)) or not np.array_equal(cov, cov.T):
        raise ValueError("invalid_covariance")
    # Reject even a singular *original* model; forecast noise cannot repair its identity.
    for add_prediction in (False, True):
        if add_prediction:
            cov = cov + np.diag([row.prediction_variance or 0.0 for row in rows])
        spectrum = np.linalg.eigvalsh(cov)
        if spectrum[0] <= np.finfo(float).eps * n * spectrum[-1] or spectrum[0] <= 0:
            raise ValueError("invalid_covariance")
    return cov


def minimum_variance_simplex(cov: np.ndarray) -> tuple[np.ndarray, float]:
    """For <=7 features, solve the equality problem on each nonempty simplex face."""
    n = len(cov)
    best = None
    for count in range(1, n + 1):
        for face in combinations(range(n), count):
            sub = cov[np.ix_(face, face)]
            raw = np.linalg.solve(sub, np.ones(count))
            total = raw.sum()
            if not np.isfinite(total) or total <= 0:
                continue
            w = raw / total
            if np.any(w <= 0):
                continue
            full = np.zeros(n)
            full[list(face)] = w
            var = float(full @ cov @ full)
            if isfinite(var) and var > 0 and (best is None or var < best[1]):
                best = (full, var)
    if best is None:
        raise ValueError("unidentifiable_weights")
    return best


def fuse_target(model: Calibration, candidates: list[Estimate]) -> dict:
    # Keep the original observed wearable over a recalled copy or a prediction.
    by_root = {}
    for row in sorted(
        candidates,
        key=lambda r: (
            r.prediction_variance is not None,
            model.features[r.feature].chain != "watch",
            r.feature,
        ),
    ):
        by_root.setdefault(row.root, row)
    rows = {r.feature: r for r in by_root.values()}
    details = [
        {
            "feature": r.feature,
            "value": r.value,
            "target_unit": model.unit,
            "observed_value": r.observed_value,
            "observed_unit": r.observed_unit,
            "device_id": r.device_id,
            "valid_until": r.expires,
            "source_event_id": r.root,
            "evidence_id": r.fact_id,
            "measured_at": r.measured_at,
            "origin": "predicted" if r.prediction_variance is not None else "observed",
            "prediction_variance": r.prediction_variance,
        }
        for r in rows.values()
    ]
    out = {
        "assessment": None,
        "confidence_pct": None,
        "confidence_interval_pct": None,
        "confidence_status": "uncalibrated",
        "fusion_evidence": details,
        "calibration_id": model.calibration_id,
        "delta_task": model.delta_task,
        "coverage_pct": 100
        * sum(r.prediction_variance is None for r in rows.values())
        / len(model.features),
    }
    if not rows:
        return {**out, "fusion_reason": "no_eligible_estimates"}
    pattern = model.pattern(rows)
    fallback = None
    try:
        if pattern is None:
            raise ValueError("uncalibrated_pattern")
        return _evaluate(model, pattern, rows, out)
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
        fallback = str(exc) if isinstance(exc, ValueError) else "invalid_numeric_result"
    # No implicit submatrix or weights. Only an explicitly validated single model qualifies.
    singles = sorted(
        (p for p in model.patterns if len(p.features) == 1 and p.features[0] in rows),
        key=lambda p: (-p.validation.hits / p.validation.trials, p.features[0]),
    )
    for p in singles:
        try:
            result = _evaluate(model, p, rows, out)
            result.update(
                confidence_status="uncalibrated",
                confidence_pct=None,
                confidence_interval_pct=None,
                fusion_reason=fallback,
            )
            return result
        except (ValueError, ArithmeticError, np.linalg.LinAlgError):
            continue
    return {**out, "fusion_reason": fallback}


def _evaluate(model: Calibration, pattern: Pattern, available: dict, out: dict) -> dict:
    rows = [available[k] for k in pattern.features]
    with np.errstate(all="raise"):
        cov = covariance_for(pattern, rows)
        for i, j in combinations(range(len(rows)), 2):
            if any(rows[t].prediction_variance is not None for t in (i, j)):
                continue
            dvar = cov[i, i] + cov[j, j] - 2 * cov[i, j]
            if dvar <= 0:
                raise ValueError("unidentifiable_difference")
            d = abs(rows[i].value - rows[j].value) / sqrt(dvar)
            if not isfinite(d):
                raise ValueError("invalid_numeric_result")
            if d > model.conflict_cutoff:
                return {
                    **out,
                    "degradation_level": (
                        2
                        if len({model.features[r.feature].chain for r in rows}) == 1
                        else int(len(rows) < len(model.features))
                    ),
                    "conflict_status": "conflict_unresolved",
                    "confidence_status": "unavailable",
                    "fusion_reason": "incompatible_target_estimates",
                    "standardized_difference": d,
                }
        weights, var = minimum_variance_simplex(cov)
        value = float(weights @ np.array([r.value for r in rows]))
        if not isfinite(value):
            raise ValueError("invalid_numeric_result")
    predicted = [r for r in rows if r.prediction_variance is not None]
    stats = pattern.validation
    if predicted:
        stats = next(
            (
                b
                for b in pattern.forecast_validation
                if len(predicted) == 1
                and b.feature == predicted[0].feature
                and predicted[0].age_s < b.until_s
            ),
            None,
        )
        if stats is None:
            raise ValueError("uncalibrated_forecast_age")
    pct, interval = stats.percentages()
    expires = min(r.expires for r in rows)
    if predicted:
        expires = min(expires, predicted[0].measured_at + timedelta(seconds=stats.until_s))
    positive = [r for r, w in zip(rows, weights, strict=True) if w > 0]
    chains = {model.features[r.feature].chain for r in positive}
    level = 2 if len(chains) == 1 else 1 if predicted or len(positive) < len(model.features) else 0
    return {
        **out,
        "degradation_level": level,
        "assessment": {
            "estimate": value,
            "unit": model.unit,
            "variance": var,
            "weights": dict(zip(pattern.features, map(float, weights), strict=True)),
            "window_s": model.window_s,
            "evidence_ids": [r.fact_id for r in rows],
        },
        "confidence_status": "calibrated",
        "confidence_pct": pct,
        "confidence_interval_pct": interval,
        "fusion_reason": "validated_pattern",
        "fusion_valid_until": expires,
    }
