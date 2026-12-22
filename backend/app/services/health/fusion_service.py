"""Connect target calibration to authorized, revision-aware observations only."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from health_kernel.calibration import load_calibration
from health_kernel.target_fusion import estimate, fuse_target
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.health import HealthContextReference, HealthContinuityBreak, HealthFact


def coverage(target: str, facts: list[dict], days: int) -> float:
    if target in ("sleep_3d", "weight_14d"):
        return min(100.0, 100 * days / (3 if target == "sleep_3d" else 14))
    expected = {"hr", "rmssd", "spo2", "steps", "sleep_hours"}
    return 100 * len(expected.intersection(f["metric"] for f in facts)) / len(expected)


async def save_references(db: AsyncSession, scope: dict, device: str, refs: list[str]) -> None:
    rows = await db.scalars(
        sa.select(HealthFact.id).filter_by(**scope).where(HealthFact.id.in_(set(refs)))
    )
    for fact_id in rows:
        await db.merge(HealthContextReference(fact_id=fact_id, device_id=device))


async def clear_fusion_state(db: AsyncSession, scope: dict) -> None:
    ids = sa.select(HealthFact.id).filter_by(**scope)
    await db.execute(
        sa.delete(HealthContextReference).where(HealthContextReference.fact_id.in_(ids))
    )
    await db.execute(sa.delete(HealthContinuityBreak).filter_by(**scope))


async def assess_target(
    db: AsyncSession, scope: dict, env: Any, now: datetime, history: list[HealthFact], result: dict
) -> None:
    from .contract_v2 import as_fact

    # Keep Stage 2 statistics accessible without presenting an unvalidated inference.
    descriptive = result["assessment"]
    descriptive_level = result["degradation_level"]
    result["descriptive_summary"] = descriptive
    result["assessment"] = None
    result["degradation_level"] = 3 if result["facts"] or env.profile_only else 4
    result["display_text"] = (
        "正在建立个人基线"
        if "baseline_building" in result["reason_codes"]
        else "目前仅能展示有来源的记录"
    )
    result["descriptive_level"] = descriptive_level
    model, reason = load_calibration(settings.health_calibration_path)
    result["confidence_status"] = "uncalibrated" if result["facts"] else "unavailable"
    if result["conflict_status"] != "none":
        result.update(conflict_status="conflict_unresolved", confidence_status="unavailable")
        return
    if model is None or env.device_id not in model.device_ids:
        result["reason_codes"].append(reason if model is None else "calibration_device_mismatch")
        return
    if not descriptive or not result["facts"]:
        # The model is validated on mature personal references and covered resting windows.
        # A forecast or a phone copy must never relax those preconditions.
        return
    refs = list(
        await db.scalars(
            sa.select(HealthFact)
            .join(HealthContextReference, HealthContextReference.fact_id == HealthFact.id)
            .where(HealthContextReference.device_id == env.device_id)
            .where(
                HealthFact.user_id == scope["user_id"],
                HealthFact.is_demo == scope["is_demo"],
                HealthFact.consent_scope == scope["consent_scope"],
                HealthFact.device_id.in_(model.device_ids),
                HealthFact.measured_at <= now,
                HealthFact.measured_at > now - timedelta(seconds=model.window_s),
            )
            .order_by(HealthFact.measured_at.desc(), HealthFact.received_at.desc(), HealthFact.id)
        )
    )
    barrier = await db.get(HealthContinuityBreak, {**scope, "device_id": env.device_id})
    live_ids = {f["id"] for f in result["facts"]}
    timed_gaps = {"not_reported", "not_uploaded", "packet_loss"}
    candidates = []
    rejected = set()
    for name, spec in model.features.items():
        stream = reversed(history) if spec.chain == "watch" else iter(refs)
        row = next((r for r in stream if r.metric == spec.metric and r.measured_at <= now), None)
        predict_gap = bool(
            row
            and spec.chain == "watch"
            and spec.forecast
            and row.status == "missing"
            and row.reason in timed_gaps
        )
        if predict_gap:
            row = next(
                (
                    r
                    for r in stream
                    if r.metric == spec.metric and r.measured_at <= now and r.status != "missing"
                ),
                None,
            )
        if not row or row.status != "observed" or row.value is None:
            continue
        if spec.chain == "watch" and row.id not in live_ids and not predict_gap:
            continue
        if spec.chain == "context":
            # A newer failed acquisition from the same device invalidates its recalled copy.
            newer_bad = await db.scalar(
                sa.select(HealthFact.id)
                .filter_by(**scope, device_id=row.device_id, metric=row.metric)
                .where(
                    HealthFact.measured_at >= row.measured_at,
                    HealthFact.measured_at <= now,
                    HealthFact.status != "observed",
                )
                .limit(1)
            )
            if newer_bad:
                continue
        continuous = row.worn is True and (barrier is None or row.measured_at > barrier.occurred_at)
        if continuous:
            continuous = all(
                r.activity == model.activity
                and r.worn is not False
                and r.status not in ("low_sqi", "quality_unknown", "invalid")
                and not (r.status == "missing" and r.reason not in timed_gaps)
                for r in history
                if row.measured_at <= r.measured_at <= now
            )
        candidate = estimate(
            name,
            spec,
            as_fact(row),
            now,
            model.window_s,
            continuous=continuous,
            missing=predict_gap,
        )
        if candidate:
            candidates.append(candidate)
        elif 0 <= (now - row.measured_at).total_seconds() < spec.fresh_s and row.activity == "rest":
            rejected.add(name)
    answer = fuse_target(model, candidates)
    if rejected:
        answer.update(
            confidence_pct=None,
            confidence_interval_pct=None,
            confidence_status="uncalibrated",
            fusion_reason="invalid_numeric_result",
        )
    result.update(answer)
    result["reason_codes"].append(answer["fusion_reason"])
    result["evidence_ids"] = list(
        dict.fromkeys(
            result["evidence_ids"] + [e["evidence_id"] for e in answer["fusion_evidence"]]
        )
    )
    result["imputed_flags"].extend(
        e for e in answer["fusion_evidence"] if e["origin"] == "predicted"
    )
    if answer.get("conflict_status") == "conflict_unresolved":
        result["display_text"] = "两路估计不一致，请核对测量情境并复测。"
        if not result["safety_action"]:
            result["safety_action"] = {"action": "remeasure_now", "origin": "conflict"}
    elif answer["assessment"]:
        result["display_text"] = "已按目标校准模型计算"
        result["valid_until"] = min(result["valid_until"], answer["fusion_valid_until"])
