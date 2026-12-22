"""Active posts are distinct from passive measurements. No raw user text on the watch."""

from shared.intervention_models import (
    Esp32SmallScreenPopupPayload,
    InterventionDecision,
)
from shared.intervention_models import InterventionRoute as Route

from .context_router import _button


def decide_moment(uid, demo, event_id, at, scene, ctx, *, active, caption):
    live = ctx["live"]
    common = {
        "user_id": uid,
        "is_demo": demo,
        "decision_id": event_id,
        "evaluated_at": at,
        "matched_memory_ids": ctx["memory_ids"],
        "trigger_evidence_ids": [e["evidence_id"] for e in ctx["evidences"]],
    }

    def quiet(reason):
        return InterventionDecision(
            **common, route=Route.observe_quietly, should_popup=False, suppression_reason=reason
        )

    if not active:
        return quiet("passive")
    if (
        live.get("activity_state") in {"exercise", "epoc_recovery", "sleep"}
        or live.get("gate") == "critical"
        or live.get("extreme")
    ):
        return quiet("activity_or_safety")
    tag = "[演示数据]" if demo else "[设备实测]"
    night = at.hour >= 23 or at.hour < 6
    if scene.scene == "high_sugar_diet" and not night:
        if scene.source == "text" and not any(
            w in caption for w in ("奶茶", "蛋糕", "甜点", "甜食", "甜品", "全糖", "高糖")
        ):
            return quiet("missing_food_event")
        trend = ctx.get("body_trend") or {}
        if trend.get("trend") != "rising" or not any(
            w in ctx.get("goal", "") for w in ("控糖", "减糖", "稳住血糖")
        ):
            return quiet("missing_diet_basis")
        change = trend["delta_14d_kg"]
        if change > 99:
            return quiet("check_measurement")
        food = (
            "奶茶蛋糕"
            if "奶茶" in caption + scene.visual_fact and "蛋糕" in caption + scene.visual_fact
            else "甜食"
        )
        route = Route.diet_care_popup
        title = "甜食浅尝提醒"
        status = f"14d +{change:.1f}kg | 控糖期"
        body = f"刚看你晒了{food}，近两周体重涨了{change:.1f}kg，控糖期浅尝几口解馋就好。"
        source = "体检控糖记忆" if "体检" in ctx["goal"] else "控糖目标"
        detail = f"{tag}识别高糖饮食图文，关联14天体重+{change:.1f}kg与{source}。"
        label, color = "记下了", "#D9822B"
    elif scene.scene == "late_night_gaming" and night:
        if scene.source == "text" and not any(
            w in caption for w in ("翻盘", "冲一把", "排位", "游戏", "开黑", "打了一局", "电竞")
        ):
            return quiet("missing_game_event")
        sleep = ctx.get("sleep") or {}
        if not (
            live.get("activity_state") == "rest"
            and live.get("quality", 0) >= 0.5
            and live.get("hr")
            and live.get("deviation_tier") == 2
            and live.get("gate") != "signal_insufficient"
            and sleep.get("consecutive_short_days", 0) >= 3
            and sleep.get("avg_sleep_3d_min") is not None
            and sleep.get("rolling_debt_min") is not None
            and sleep["rolling_debt_min"] >= 300
        ):
            return quiet("missing_night_basis")
        hr = round(live["hr"])
        hours = sleep["avg_sleep_3d_min"] / 60
        route = Route.bedtime_care_popup
        title = "夜深早点睡啦"
        status = f"HR {hr} | 均睡{hours:.1f}h"
        ending = (
            "赢完快去睡吧。"
            if any(word in caption for word in ("翻盘", "赢了", "胜利"))
            else "这局后歇歇吧。"
        )
        body = f"这局打得心跳都到{hr}了，你连熬三天平均才睡不到{int(hours) + 1}小时，" + ending
        detail = f"{tag}深夜发游戏图文确认未眠，静息心率{hr}且近3日均睡{hours:.1f}小时。"
        label, color = "这就睡", "#4A7C59"
    else:
        return quiet("no_care_match")
    payload = Esp32SmallScreenPopupPayload(
        popup_id=event_id,
        priority="normal",
        vibrate_mode="gentle_double",
        top_status_line=status,
        title=title,
        primary_text=body,
        scroll_detail_text=detail,
        star_color_hex=color,
        buttons=[_button(label, "acknowledge"), _button("稍后", "snooze", False)],
    )
    return InterventionDecision(**common, route=route, should_popup=True, popup_payload=payload)
