"""静态知识包加载、二十四节气纯函数、初见问卷计分与中医动作卡三时距反馈匹配。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.workflows.contracts import ConstitutionKey, FourSymbol, StarColor, StarHost

REPO_ROOT = Path(__file__).resolve().parents[3]
AI_WORKFLOWS_DIR = REPO_ROOT / "ai-workflows"
PROMPTS_DIR = AI_WORKFLOWS_DIR / "prompts"
KNOWLEDGE_DIR = AI_WORKFLOWS_DIR / "seeds" / "knowledge"
ACTIONS_DIR = AI_WORKFLOWS_DIR / "seeds" / "actions"

_TZ_CN = timezone(timedelta(hours=8))

# 二十四节气标准代码、中文名称、兜底近似日期与 21 世纪寿星天文历 C 常数（与 Android SolarTermCalculator / L1 / L2 完全对齐）
_SOLAR_TERMS_TABLE: tuple[tuple[int, int, str, str, float], ...] = (
    (1, 5, "xiaohan", "小寒", 5.4055),
    (1, 20, "dahan", "大寒", 20.12),
    (2, 4, "lichun", "立春", 3.87),
    (2, 19, "yushui", "雨水", 18.73),
    (3, 5, "jingzhe", "惊蛰", 5.63),
    (3, 20, "chunfen", "春分", 20.646),
    (4, 4, "qingming", "清明", 4.81),
    (4, 20, "guyu", "谷雨", 20.1),
    (5, 5, "lixia", "立夏", 5.52),
    (5, 21, "xiaoman", "小满", 21.04),
    (6, 5, "mangzhong", "芒种", 5.678),
    (6, 21, "xiazhi", "夏至", 21.37),
    (7, 7, "xiaoshu", "小暑", 7.108),
    (7, 22, "dashu", "大暑", 22.83),
    (8, 7, "liqiu", "立秋", 7.5),
    (8, 23, "chushu", "处暑", 23.13),
    (9, 7, "bailu", "白露", 7.646),
    (9, 23, "qiufen", "秋分", 23.042),
    (10, 8, "hanlu", "寒露", 8.318),
    (10, 23, "shuangjiang", "霜降", 23.438),
    (11, 7, "lidong", "立冬", 7.438),
    (11, 22, "xiaoxue", "小雪", 22.36),
    (12, 7, "daxue", "大雪", 7.18),
    (12, 21, "dongzhi", "冬至", 21.94),
)

_SOLAR_TERMS: tuple[tuple[int, int, str], ...] = tuple(
    (m, d, name) for m, d, _code, name, _c in _SOLAR_TERMS_TABLE
)
SOLAR_TERM_CODE_TO_NAME: dict[str, str] = {code: name for _m, _d, code, name, _c in _SOLAR_TERMS_TABLE}
SOLAR_TERM_NAME_TO_CODE: dict[str, str] = {name: code for _m, _d, code, name, _c in _SOLAR_TERMS_TABLE}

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


def _term_day_of_month(year: int, term_index: int) -> int:
    if 2001 <= year <= 2099:
        y = year % 100
        return int(y * 0.2422 + _SOLAR_TERMS_TABLE[term_index][4]) - (y - 1) // 4
    return _SOLAR_TERMS_TABLE[term_index][1]


def _resolve_solar_term_index(dt: datetime | None = None) -> int:
    if dt is None:
        target = datetime.now(_TZ_CN)
    elif dt.tzinfo is not None:
        target = dt.astimezone(_TZ_CN)
    else:
        target = dt
    year, month, day = target.year, target.month, target.day
    idx1 = (month - 1) * 2
    idx2 = idx1 + 1
    d1 = _term_day_of_month(year, idx1)
    d2 = _term_day_of_month(year, idx2)
    if day >= d2:
        return idx2
    if day >= d1:
        return idx1
    return (idx1 + 23) % 24


def get_solar_term(dt: datetime | None = None) -> str:
    """根据东八区真实日期返回所属二十四节气中文名称（21 世纪寿星天文历公式）。"""
    return _SOLAR_TERMS_TABLE[_resolve_solar_term_index(dt)][3]


def get_solar_term_code(dt: datetime | None = None) -> str:
    """根据东八区真实日期返回所属二十四节气拼音标准枚举代码（如 ``daxue`` / ``dongzhi``）。"""
    return _SOLAR_TERMS_TABLE[_resolve_solar_term_index(dt)][2]


def normalize_solar_term_code(raw: Any) -> str | None:
    """将客户端传入的拼音枚举码或中文节气名规范化为标准 code；非法/空值返回 ``None``。"""
    if not isinstance(raw, str):
        return None
    s = raw.strip().lower()
    if not s:
        return None
    if s in SOLAR_TERM_CODE_TO_NAME:
        return s
    return SOLAR_TERM_NAME_TO_CODE.get(raw.strip())


@lru_cache(maxsize=16)
def load_prompt(filename: str) -> str:
    path = PROMPTS_DIR / filename
    return path.read_text(encoding="utf-8").strip()


@lru_cache(maxsize=8)
def load_knowledge_json(filename: str) -> dict[str, Any]:
    path = KNOWLEDGE_DIR / filename
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_action_cards() -> list[dict[str, Any]]:
    if not ACTIONS_DIR.is_dir():
        return []
    cards: list[dict[str, Any]] = []
    for path in sorted(ACTIONS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            cards.extend(c for c in data if isinstance(c, dict))
        elif isinstance(data, dict):
            cards.append(data)
    return cards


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
        if res == "better":
            feedback_weights[code] = feedback_weights.get(code, 0.0) + 0.6
        elif res == "done":
            feedback_weights[code] = feedback_weights.get(code, 0.0) + 0.2
        elif res == "skipped":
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
