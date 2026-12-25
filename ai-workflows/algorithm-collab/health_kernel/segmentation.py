from collections.abc import Iterable
from itertools import groupby, pairwise
from statistics import fmean, median
from uuid import NAMESPACE_URL, uuid5

from shared.health_models import ActivityState, PhysioSegmentRecord

from .anomaly_gate import ScoredMinute
from .baseline import deviation_tier, rhythm_slot
from .quality import MINUTE


def _record(rows: list[ScoredMinute]) -> PhysioSegmentRecord:
    first, last = rows[0].point, rows[-1].point
    points = [row.point for row in rows]

    def aggregate(values, fn=median):
        valid = [v for v in values if v is not None]
        return fn(valid) if valid else None

    z_hr = aggregate(r.z_hr for r in rows)
    scope = f"{first.user_id}/{first.is_demo}/{first.consent_scope.value}/{first.source.value}/{first.ts.isoformat()}"
    return PhysioSegmentRecord(
        segment_id=str(uuid5(NAMESPACE_URL, scope)),
        user_id=first.user_id,
        local_date=first.ts.date(),
        rhythm_slot=rhythm_slot(first.ts),
        start_ts=first.ts,
        end_ts=last.ts + MINUTE,
        activity_state=first.activity if first.valid else ActivityState.unknown,
        hr_median=aggregate(p.hr for p in points),
        hr_max=aggregate((p.hr for p in points), max),
        rmssd_median=aggregate(p.rmssd for p in points),
        stress_median=aggregate(p.stress for p in points),
        spo2_min=aggregate((p.spo2 for p in points), min),
        steps_sum=aggregate((p.steps for p in points), sum),
        deviation_tier=deviation_tier(z_hr) if z_hr is not None else None,
        z_hr=z_hr,
        z_hrv=aggregate(r.z_hrv for r in rows),
        breach_minutes=sum(r.breach for r in rows),
        sample_count=sum(p.sample_count for p in points),
        signal_quality_avg=fmean(p.quality for p in points),
        source=first.source,
        is_demo=first.is_demo,
        consent_scope=first.consent_scope,
    )


def segment_minutes(stream: Iterable[ScoredMinute]) -> list[PhysioSegmentRecord]:
    """Split hard boundaries, then isolate entire same-sign excursions of >=10 minutes."""

    def key(row):
        p = row.point
        return (
            p.user_id,
            p.is_demo,
            p.source,
            p.consent_scope,
            p.ts.date(),
            rhythm_slot(p.ts),
            p.activity,
            p.valid,
        )

    result = []
    for _, group in groupby(stream, key):
        rows = list(group)
        cuts = {0, len(rows)}
        run = 0
        for i, row in enumerate(rows):
            if not i:
                continue
            prev = rows[i - 1]
            gap = row.point.ts - prev.point.ts
            if row.point.ts <= prev.point.ts:
                raise ValueError("unordered minute stream")
            boundary = (
                gap != MINUTE
                or (row.tier is None) != (prev.tier is None)
                or (
                    row.tier is not None
                    and prev.tier is not None
                    and abs(row.tier - prev.tier) >= 2
                    and (abs(row.tier) == 2 or abs(prev.tier) == 2)
                )
            )
            if boundary:
                cuts.add(i)
            if boundary or row.tier is None or prev.tier is None or row.tier * prev.tier <= 0:
                if prev.tier and i - run >= 10:
                    cuts.update((run, i))
                run = i
        if rows[-1].tier and len(rows) - run >= 10:
            cuts.add(run)
        ordered = sorted(cuts)
        result.extend(_record(rows[a:b]) for a, b in pairwise(ordered))
    return result
