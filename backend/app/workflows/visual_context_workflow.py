"""Pre-fusion scene extraction. Only exact sample bytes count as offline image recognition."""

import asyncio
import re

from app.workflows.contracts import EventSceneContext
from app.workflows.llm_client import AsyncLLMClient

RULES = (
    (
        "high_sugar_diet",
        r"奶茶|蛋糕|甜点|甜品|控糖|血糖|血脂|体重|饮食|吃饭|高糖|糖分|炸鸡|milktea|milk.?tea|cake|dessert|high_sugar_diet",
    ),
    (
        "late_night_gaming",
        r"翻盘|冲一把|排位|游戏|开黑|打了一局|熬夜|刷视频|短视频|电竞|gaming|gameplay|睡不着|睡眠债",
    ),
    ("academic_checkin", r"上台|心里发虚|论文|汇报|答辩|组会|考试|面试|academic"),
    ("exercise_checkin", r"跑步|慢跑|运动|骑行|锻炼|exercise"),
)


async def extract_scene(
    llm: AsyncLLMClient, text: str, images: list[str], hints: str, sample: str | None
):
    picture = None
    if images and llm.has_vision:
        try:
            prompt = "只描述客观画面。仅返回JSON，scene取 high_sugar_diet, late_night_gaming, academic_checkin, exercise_checkin, general_chat 之一。visual_fact 为80字内物品或活动，不猜测疾病或摄入量。"
            messages = [
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": text[:240] or "描述物品和活动"},
                        {"type": "image_url", "image_url": {"url": images[0]}},
                    ],
                },
            ]
            raw, _ = await asyncio.wait_for(
                llm.complete_json(messages, require_vision=True, timeout_seconds=2, max_tokens=160),
                timeout=2.5,
            )
            scene = EventSceneContext(
                scene=raw["scene"], visual_fact=raw["visual_fact"], source="vision"
            )
            if scene.scene != "general_chat":
                return scene
            picture = scene
        except (TimeoutError, ValueError, KeyError, TypeError, RuntimeError):
            pass
    if sample:
        return EventSceneContext(
            scene=sample,
            source="sample",
            visual_fact="画面中有珍珠奶茶和一块蛋糕。"
            if sample == "high_sugar_diet"
            else "画面中有排位游戏界面，时间显示凌晨1点45分。",
        )
    for source, content in [("text", text), ("metadata", hints)]:
        for name, pattern in RULES:
            if re.search(pattern, content, re.IGNORECASE):
                return EventSceneContext(
                    scene=name, source=source, visual_fact=picture.visual_fact if picture else ""
                )
    return picture or EventSceneContext(scene="general_chat")


def health_prompt(scene, ctx):
    if not scene:
        return ""
    headings = {
        "high_sugar_diet": "近期身体慢变量与健康目标依据",
        "late_night_gaming": "近期睡眠节律与当下体征依据",
        "academic_checkin": "周期压力和近七日准备依据",
        "exercise_checkin": "活动状态依据",
    }
    lines = []
    if scene.visual_fact:
        lines.append("【客观画面】" + scene.visual_fact)
    if ctx.get("facts"):
        label = "[演示数据]" if ctx.get("is_demo") else ""
        lines.append(
            f"【{headings.get(scene.scene, '当前体征依据')}】{label}" + "；".join(ctx["facts"])
        )
        lines.append("只引用与当下有关的事实，尊重用户选择，不作诊断。")
    return "\n".join(lines)
