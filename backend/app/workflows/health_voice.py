"""Short spoken responses use structured measurements, never rendered debug strings."""

import re

VOICE_RULES = (
    "用户主动来首页聊天。用自然口语回应，3到4句，共80到130字。先接住感受，再把一两件"
    "与话题相关的真实经历或身体变化融进日常建议。数字用每分钟、小时、公斤。"
    "禁止朗读分档、维度编号、技术缩写、统计标签、债务分钟数或证据面板内容。"
    "只有已完成的练习才提回落，准备事实只用已召回记录。避免诊断和承诺效果。"
)
TECHNICAL = re.compile(
    r"显著偏[高低]|分档|档位|[高低]档|档[\]】]|[+-]?\d+档|滚动|睡眠债|累计欠睡|趋势(?:上升|下降)|(?:上升|下降)趋势|基线|RMSSD|HRV|bpm|d[1-6]|[Ll][0-3]|z[_分]|证据链|\[演示数据\]",
    re.IGNORECASE,
)


def speakable(text):
    compact = re.sub(r"\s+", "", text)
    return (
        not TECHNICAL.search(compact)
        and 80 <= len(text) <= 130
        and 3 <= len(re.findall("[。！？]", text)) <= 4
    )


def sleep_words(sleep):
    if sleep.get("avg_sleep_3d_min") is None:
        return "近三晚的睡眠记录尚不完整"
    hours = sleep["avg_sleep_3d_min"] / 60
    if sleep["consecutive_short_days"] >= 3 and hours < 5:
        return "这三天平均睡了不到五个小时，身体也想补补觉了"
    return f"这几天平均睡了{hours:.1f}个小时"


def weight_words(trend):
    delta = trend.get("delta_14d_kg")
    if delta is None:
        return ""
    if abs(delta) < 0.1:
        return "这两周体重变化很小"
    return f"这两周体重{'涨' if delta > 0 else '降'}了{abs(delta):.1f}公斤"


def spoken_health_reply(req):
    if req.is_guest or not req.event_scene:
        return None
    ctx = req.health_context
    scene = req.event_scene.scene
    breath = ctx.get("breathing")
    sleep = ctx.get("sleep")
    weight = weight_words(ctx.get("body_trend") or {})
    if ctx.get("overview") and (sleep or weight or breath):
        lines = ["咱们一起看看这阵子身体给你的小提醒吧。"]
        if sleep:
            lines.append(sleep_words(sleep) + "。")
        if weight:
            lines.append(weight + "，先别急着给自己下结论。")
        elif breath:
            lines.append(
                f"上次练习前后，你的心率从{breath['pre_hr_bpm']:g}变到了{breath['post_hr_bpm']:g}。"
            )
        if len(lines) < 3:
            lines.append("这点变化只是一条线索，自己的感受也很重要。")
        return "".join(lines) + "今晚能不能给自己留半小时，把手上的事先放一放，早点休息？"
    if scene == "academic_checkin" and (breath or ctx.get("efforts") or ctx.get("facts")):
        lead = "快要上台了，心里还有点打鼓，很正常。"
        if breath and breath["hr_delta_bpm"] > 0:
            timing = "刚才" if "刚" in req.message else "上次"
            lead += f"{timing}呼吸练习后，心率从{breath['pre_hr_bpm']:g}降到{breath['post_hr_bpm']:g}，身体已经慢慢稳下来了。"
        else:
            lead += "先把脚踩实，慢慢呼口气，给自己一点时间。"
        efforts = [fact for fact in ctx.get("efforts", []) if not TECHNICAL.search(fact)]
        support = (
            "，".join(efforts) + "，你做的准备可都在呢。"
            if efforts
            else "开场时想不起来的细节，等说到那里再看提示就好。"
        )
        ending = "先讲最熟悉的那一页，停一下再往下说，我陪着你。"
        return (
            lead
            + support
            + (ending if len(lead + support + ending) <= 130 else "从最熟的那页讲起吧。")
        )
    if scene == "high_sugar_diet" and (weight or ctx.get("goal") or sleep):
        tired = any(k in req.message for k in ("困", "累", "提神", "熬夜"))
        lead = (
            sleep_words(sleep) + "，想喝点甜的提提神也很自然。"
            if sleep and tired
            else "忙到现在，想用一点甜的犒劳自己，我很能理解。"
        )
        goal = ctx.get("goal", "")
        target = (
            "你也说过想稳住血糖和血脂"
            if "血脂" in goal and "血糖" in goal
            else "你还惦记着控糖的事"
            if "控糖" in goal
            else ""
        )
        why = (
            "，".join(filter(None, [weight, target])) or "累的时候，先给自己一个喘口气的空当也挺好"
        )
        return (
            lead
            + why
            + "。要不要先换杯无糖茶，找个安静的地方眯二十分钟？醒来还想喝，就点杯小份少糖的，慢慢尝。"
        )
    if scene == "late_night_gaming" and ctx.get("facts"):
        hr = ctx.get("live", {}).get("hr")
        intro = (
            "这一局打得挺投入吧，刚停下来还舍不得放下手机。"
            if "游戏" in req.message + req.event_scene.visual_fact
            else "这么晚还醒着，今天心里是不是还装着很多事？"
        )
        body = []
        if hr and ctx["live"].get("activity_state") == "rest":
            body.append(f"刚才坐着时心率还有每分钟{hr:g}次")
        if sleep:
            body.append(
                f"这几天平均只睡了{sleep['avg_sleep_3d_min'] / 60:.1f}个小时"
                if sleep.get("avg_sleep_3d_min") is not None and sleep["avg_sleep_3d_min"] < 360
                else sleep_words(sleep)
            )
        return (
            intro
            + ("，".join(body) or "眼睛和身体都可以歇一会儿了")
            + "。要不要先把手机放到够不着的地方，喝口水，把灯调暗？等心慢慢静下来，咱们就去睡吧。"
        )
    if scene == "exercise_checkin" and ctx.get("facts"):
        return "刚活动完，身体还在慢慢平静下来，先别急着赶下一件事。要不要找块平坦的地方，按舒服的节奏走几步，喝两口水？等呼吸缓一缓，再跟我说说今天运动时最开心的那一刻吧。"
    return None
