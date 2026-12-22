"""静态知识包加载、二十四节气纯函数、初见问卷计分与中医动作卡三时距反馈匹配。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from app.workflows.algorithm_path import workflows_root
from app.workflows.contracts import ConstitutionKey, FourSymbol, StarColor, StarHost

AI_WORKFLOWS_DIR = workflows_root(__file__)
PROMPTS_DIR = AI_WORKFLOWS_DIR / "prompts"
KNOWLEDGE_DIR = AI_WORKFLOWS_DIR / "seeds" / "knowledge"
ACTIONS_DIR = AI_WORKFLOWS_DIR / "seeds" / "actions"

# 二十四节气近似公历日期区间（东八区日常养生参考，无第三方依赖）
_SOLAR_TERMS: tuple[tuple[int, int, str], ...] = (
    (1, 5, "小寒"),
    (1, 20, "大寒"),
    (2, 4, "立春"),
    (2, 19, "雨水"),
    (3, 5, "惊蛰"),
    (3, 20, "春分"),
    (4, 4, "清明"),
    (4, 20, "谷雨"),
    (5, 5, "立夏"),
    (5, 21, "小满"),
    (6, 5, "芒种"),
    (6, 21, "夏至"),
    (7, 7, "小暑"),
    (7, 22, "大暑"),
    (8, 7, "立秋"),
    (8, 23, "处暑"),
    (9, 7, "白露"),
    (9, 23, "秋分"),
    (10, 8, "寒露"),
    (10, 23, "霜降"),
    (11, 7, "立冬"),
    (11, 22, "小雪"),
    (12, 7, "大雪"),
    (12, 21, "冬至"),
)

_ACTION_KEYWORD_MAP: dict[str, tuple[str, ...]] = {
    "AC-BREATHE-478": ("焦虑", "紧张", "心跳", "睡不好", "失眠", "睡不着", "慌", "紧绷"),
    "AC-ACU-NEIGUAN": ("胸闷", "心烦", "紧张", "答辩", "面试", "心跳快", "心慌"),
    "AC-ACU-SHENMEN": ("失眠", "思虑", "睡前", "多梦", "早醒", "脑子停不下来"),
    "AC-ACU-TAICHONG": ("生气", "烦躁", "委屈", "郁闷", "压力", "憋屈", "叹气"),
    "AC-ACU-ZUSANLI": ("累", "疲惫", "乏力", "没精神", "困倦", "胃", "消化"),
    "AC-ACU-TAIYANG": ("眼疲劳", "头胀", "头痛", "盯屏幕", "看电脑", "用眼"),
    "AC-EX-BADUANJIN-SHUANGSHOU": ("久坐", "肩颈", "僵硬", "腰酸", "午后困"),
    "AC-EX-FOOTBATH-EVENING": ("手脚冰凉", "怕冷", "熬夜", "放松", "泡脚"),
    "AC-FOOD-CHENPI-WARM": ("腹胀", "滞闷", "没胃口", "口淡", "喝点什么"),
    "AC-FOOD-PORRIDGE-ROUTINE": ("熬夜", "三餐不规律", "吃什么", "晚饭", "养胃"),
    "AC-MUSIC-WUYIN-JUE": ("音乐", "放首曲子", "助眠", "安静", "心情低落", "睡前"),
}


def get_solar_term(dt: datetime | None = None) -> str:
    """根据日期返回所属二十四节气名称。"""
    target = dt or datetime.now(timezone.utc)
    md = (target.month, target.day)
    current = "冬至"
    for month, day, name in _SOLAR_TERMS:
        if md >= (month, day):
            current = name
        else:
            break
    return current


@lru_cache(maxsize=16)
def load_prompt(filename: str) -> str:
    path = PROMPTS_DIR / filename
    return path.read_text(encoding="utf-8").strip()


@lru_cache(maxsize=8)
def load_knowledge_json(filename: str) -> dict[str, Any]:
    path = KNOWLEDGE_DIR / filename
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=2)
def load_action_cards(*, include_watch: bool = False) -> list[dict[str, Any]]:
    if not ACTIONS_DIR.is_dir():
        return []
    cards: list[dict[str, Any]] = []
    for path in sorted(ACTIONS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            cards.extend(c for c in data if isinstance(c, dict))
        elif isinstance(data, dict):
            cards.append(data)
    # WF1 普通对话不推荐仅供手表本地渲染的微动作。
    if include_watch:
        return cards
    return [card for card in cards if card.get("code") != "AC-BREATHE-60S"]


def get_valid_action_codes() -> set[str]:
    return {str(card["code"]) for card in load_action_cards() if card.get("code")}


def get_classic_note(four_symbol: FourSymbol, star_host: StarHost, color: StarColor) -> str:
    """组合 28 星宿与六色典籍文化小注。"""
    data = load_knowledge_json("star_mansions_and_colors.json")
    color_info = data["six_colors"].get(color, {})
    color_note = color_info.get("classic_note", "")
    host_note = ""
    symbol_info = data["four_symbols"].get(four_symbol, {})
    for entry in symbol_info.get("hosts", []):
        if entry.get("host") == star_host:
            title = entry.get("title") or f"{star_host}宿"
            note = entry.get("note", "")
            host_note = f"【{title}】{note}" if note else f"【{title}】"
            break
    if host_note and color_note:
        return f"{host_note} {color_note}"
    return color_note or host_note


def match_action_card(
    user_text: str,
    *,
    horizon: str | None = None,
    ignore_foods: list[str] | None = None,
    feedback_history: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """结合状态关键词、三时距（此刻/今天/长期）、忌口与历史反馈权重匹配最合适的一张动作卡。

    反馈调权（M06）：
    - ``better``：+0.6 升权；
    - ``done``：+0.2 轻升权；
    - ``skipped``：每次 -0.5 降权，避免反复推荐用户跳过的动作；
    - 艾灸科普卡仅在用户明确提到“艾灸/温灸”时才匹配，不默认主动推荐。
    """
    text = (user_text or "").strip()
    if not text:
        return None

    cards = load_action_cards()
    if not cards:
        return None

    ignored = [f.strip() for f in (ignore_foods or []) if f and f.strip()]
    feedback_weights: dict[str, float] = {}
    for fb in feedback_history or []:
        code = fb.get("action_card_code") or fb.get("code")
        res = fb.get("result")
        if not code:
            continue
        if res in {"better", "helpful"}:
            feedback_weights[code] = feedback_weights.get(code, 0.0) + 0.6
        elif res == "done":
            feedback_weights[code] = feedback_weights.get(code, 0.0) + 0.2
        elif res in {"skipped", "unwell", "no_effect"}:
            feedback_weights[code] = feedback_weights.get(code, 0.0) - 0.5

    best_card: dict[str, Any] | None = None
    best_score = 0.0

    for card in cards:
        code = str(card.get("code") or "")
        category = card.get("category")

        # 艾灸仅作了解层，仅在用户主动提及艾灸/温灸时匹配
        if category == "moxibustion" and not any(k in text for k in ("艾灸", "温灸")):
            continue

        # 严格避开用户忌口食材
        if category == "food" and ignored:
            card_blob = f"{card.get('method', '')} {card.get('contraindication', '')}"
            if any(food in card_blob for food in ignored):
                continue

        keywords = _ACTION_KEYWORD_MAP.get(code, ())
        hits = sum(1 for kw in keywords if kw in text)
        if category == "moxibustion" and any(k in text for k in ("艾灸", "温灸")):
            hits = max(hits, 2)
        if hits == 0:
            continue

        score = float(hits)
        if horizon and horizon in str(card.get("timing") or ""):
            score += 0.4
        score += feedback_weights.get(code, 0.0)

        if score > best_score:
            best_score = score
            best_card = card

    return best_card


def score_onboarding_quiz(
    quiz_answers: dict[str, Any] | None,
) -> tuple[dict[ConstitutionKey, int], str | None, int | None]:
    """根据初见轻问卷作答，确定性计算初始九种养生倾向基线与初始人设/天平。"""
    base_scores: dict[ConstitutionKey, int] = {
        "pinghe": 62,
        "qixu": 42,
        "yangxu": 38,
        "yinxu": 40,
        "tanshi": 35,
        "shire": 32,
        "xueyu": 30,
        "qiyu": 44,
        "tebing": 22,
    }
    if not quiz_answers:
        return base_scores, "gentle", 70

    quiz_def = load_knowledge_json("onboarding_quiz.json")
    option_lookup: dict[str, dict[str, dict[str, Any]]] = {}
    for q in quiz_def.get("questions", []):
        option_lookup[q["id"]] = {opt["value"]: opt for opt in q.get("options", [])}

    tone: str | None = None
    empathy_ratio: int | None = None

    for q_id, answer in quiz_answers.items():
        if not isinstance(answer, str):
            continue
        opt = option_lookup.get(q_id, {}).get(answer)
        if opt is None:
            # 容忍不同问题 ID 前缀，按选项 value 兜底匹配
            for opts in option_lookup.values():
                if answer in opts:
                    opt = opts[answer]
                    break
        if not opt:
            continue
        for k, delta in (opt.get("constitution_delta") or {}).items():
            if k in base_scores:
                base_scores[k] = max(0, min(100, base_scores[k] + int(delta)))
        if opt.get("personality_tone"):
            tone = str(opt["personality_tone"])
        if opt.get("empathy_ratio") is not None:
            empathy_ratio = int(opt["empathy_ratio"])

    return base_scores, tone or "gentle", empathy_ratio if empathy_ratio is not None else 70
