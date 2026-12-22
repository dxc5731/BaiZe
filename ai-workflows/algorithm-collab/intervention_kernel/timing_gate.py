from datetime import datetime, time

from shared.health_models import LOCAL, ActivityState


def suppression_reason(
    now: datetime,
    activity: ActivityState,
    exercise_habit: bool,
    d6: float | None,
    dnd: tuple[time, time] | None,
) -> str | None:
    if activity != ActivityState.rest:
        return activity.value
    if exercise_habit:
        return "exercise_habit"
    if d6 is not None and d6 >= 0.70:
        return "positive_flow"
    if dnd:
        start, end = dnd
        t = now.astimezone(LOCAL).time()
        quiet = start <= t < end if start <= end else t >= start or t < end
        if quiet:
            return "sleep_dnd"
    return None
