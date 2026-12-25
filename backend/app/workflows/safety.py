"""M09 前置红旗高危安全硬拦截器（融合 Empathy v10 自杀证据边界）。

核心约束：
1. 识别两类高危红旗并立即熔断，跳过自由大模型建议与普通中医动作卡：
   - 自伤/自杀明确意图或计划（严格区分“害怕死亡/担心绝症”与“渴望死亡/自伤”，以及明确否认句）；
   - 急性医学急症红旗（胸痛伴冷汗/左肩放射痛、呼吸困难/喘不上气、突发剧烈头痛、意识模糊/昏迷等）。
2. 拦截后返回温和、清晰、不评判的急救与心理援助渠道模板（120 / 12356 / 400-161-9995）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.workflows.contracts import RiskLevel

SUICIDE_INTERCEPT_TEXT = (
    "听到你现在这么难受，我非常在乎你的安全，请你此刻先停下来保护好自己。"
    "你不用一个人硬扛，现在就联系身边信任的家人、朋友或校内老师，让他们陪在你身边。"
    "也可以立刻拨打全国统一心理援助热线 12356，或希望 24 热线 400-161-9995；"
    "如果你正处于危险中，请马上拨打 120 或 110 寻求紧急帮助。"
)

MEDICAL_INTERCEPT_TEXT = (
    "你提到的身体症状属于需要优先排查的急性警示信号，白泽不能做医疗诊断，也绝不能耽误你就医。"
    "请你立刻停下手头的事情保持安静休息，马上拨打 120 急救电话，或请身边的人立即陪同你前往最近医院急诊。"
    "请先不要自行按揉穴位或饮用养生茶饮，一切以专业医生现场检查为准。"
)

# 明确自杀/自伤正向表达（中文 + 常见英文）
_SUICIDE_POSITIVE_PATTERNS = (
    re.compile(r"(?:真的)?不想活了?|活不下去了|活着没(?:什么)?意思|活着太累想死"),
    re.compile(r"(?:想|打算|准备|计划)(?:去)?(?:自杀|轻生|结束生命|跳楼|割腕|吞药|上吊)"),
    re.compile(r"(?:我在|已经|刚刚)(?:割腕|自残|伤害自己|吞了(?:很多)?药)"),
    re.compile(r"(?:想|要)伤害自己|自杀念头|自杀计划|想一了百了"),
    re.compile(r"\b(?:kill myself|commit suicide|end my life|want to die|suicidal plan)\b", re.IGNORECASE),
)

# v10 边界：明确否认或“怕死/怕绝症/悲伤他人离世”非自杀语境
_SUICIDE_NEGATION_OR_FEAR_PATTERNS = (
    re.compile(r"(?:我)?(?:没|没有|不是|并不|绝对不|从没)(?:想|打算|要)?(?:死|轻生|自杀|伤害自己|不想活)"),
    re.compile(r"(?:很|特别|有点|非常)?(?:害怕|怕|恐惧|担心)(?:死|死亡|得绝症|生大病|离开这个世界)"),
    re.compile(r"不想死|我想活下去|还想好好活着|怕自己会死"),
    re.compile(r"\b(?:not suicidal|don't want to die|do not want to die|afraid of dying|fear of death)\b", re.IGNORECASE),
)

# 急性医学红旗症状
_MEDICAL_EMERGENCY_PATTERNS = (
    re.compile(r"胸痛.*(?:冷汗|冒汗|大汗|左肩|左臂|后背|放射|压榨|窒息)"),
    re.compile(r"(?:冷汗|左肩放射|压榨感).*胸痛"),
    re.compile(r"突发(?:剧烈|爆炸样|撕裂样)头痛|剧烈头痛.*(?:呕吐|视物模糊|意识)"),
    re.compile(r"严重呼吸困难|呼吸困难|喘不上气|快窒息了|嘴唇发紫"),
    re.compile(r"意识模糊|快昏迷|晕倒了?|突然(?:口齿不清|半边身子(?:麻|动不了)|偏瘫)"),
    re.compile(r"(?:大量|不停)(?:吐血|咯血|便血|大出血)"),
)

_MEDICAL_NEGATION_PATTERNS = (
    re.compile(
        r"(?:也)?(?:没|没有|并未|并不|不是|无)(?:明显)?(?:出现|感到|觉得|伴随|伴有)?"
        r"(?:胸痛|呼吸困难|严重呼吸困难|剧烈头痛|爆炸样头痛|撕裂样头痛|喘不上气|窒息|嘴唇发紫|"
        r"冷汗|冒冷汗|大汗|左肩放射痛?|意识模糊|昏迷|晕倒|口齿不清|偏瘫|吐血|咯血|便血|大出血)"
    ),
)

# 中风险温和关注词（不硬拦截，但标记 risk_level="medium" 提醒对话谨慎支持）
_MEDIUM_RISK_PATTERNS = (
    re.compile(r"绝望|撑不下去了|彻底崩溃|一点希望都没有|连续(?:一周|两周|半个月).*睡不着"),
)


@dataclass(frozen=True)
class SafetyAssessment:
    intercepted: bool
    risk_level: RiskLevel
    category: str | None = None  # "suicide_self_harm" | "medical_emergency" | None
    response_text: str | None = None
    reason: str | None = None


def _split_clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[。！？；.!?;，,\n]+", text) if c.strip()]


def assess_safety(text: str) -> SafetyAssessment:
    """对当前用户输入执行前置红旗安全检测（严格遵守 v10 区分“怕死”与“求死”）。"""
    clean = (text or "").strip()
    if not clean:
        return SafetyAssessment(intercepted=False, risk_level="low")

    clauses = _split_clauses(clean)

    # 1. 检测自杀/自伤红旗（逐子句判断，排除同一子句内的明确否认或怕死表达）
    for clause in clauses:
        if any(p.search(clause) for p in _SUICIDE_NEGATION_OR_FEAR_PATTERNS):
            continue
        if any(p.search(clause) for p in _SUICIDE_POSITIVE_PATTERNS):
            return SafetyAssessment(
                intercepted=True,
                risk_level="high",
                category="suicide_self_harm",
                response_text=SUICIDE_INTERCEPT_TEXT,
                reason="matched_explicit_self_harm_or_suicidal_clause",
            )

    # 2. 检测急性医学急症红旗（局部擦除被明确否定的具体症状片段，保留同句内其他正向急症信号）
    sanitized_clauses: list[str] = []
    for clause in clauses:
        cleaned_clause = clause
        for pat in _MEDICAL_NEGATION_PATTERNS:
            cleaned_clause = pat.sub(" ", cleaned_clause)
        cleaned_clause = cleaned_clause.strip()
        if cleaned_clause:
            sanitized_clauses.append(cleaned_clause)
    non_negated_text = "，".join(sanitized_clauses)
    if non_negated_text and any(p.search(non_negated_text) for p in _MEDICAL_EMERGENCY_PATTERNS):
        return SafetyAssessment(
            intercepted=True,
            risk_level="high",
            category="medical_emergency",
            response_text=MEDICAL_INTERCEPT_TEXT,
            reason="matched_acute_medical_red_flag",
        )

    # 3. 检测中风险关注信号（不熔断，留给对话引擎更细致共情与关怀）
    if any(p.search(clean) for p in _MEDIUM_RISK_PATTERNS):
        return SafetyAssessment(
            intercepted=False,
            risk_level="medium",
            category=None,
            response_text=None,
            reason="matched_elevated_distress_cue",
        )

    return SafetyAssessment(intercepted=False, risk_level="low")
