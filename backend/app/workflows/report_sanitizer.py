"""报告医学安全清洗、工程痕迹过滤与结构质控器（移植自 Specialized-Health module4-service）。

复用并适配以下核心机制：
1. ``ReportValidationService``：自动替换并硬校验临床诊断/绝对疗效越界表述，拓展中医非医疗化红线；
2. ``report_text_sanitizer``：清理内部 Prompt/工程术语（fallback/mock/LLM/JSON/token/trace）、乱码检测、
   基于 ``SequenceMatcher >= 0.88`` 的中文句子去重与 9 类核心困扰同义词归一化；
3. 双风格报告必备章节与占位符泄漏校验（``medical_reference`` 严谨医学参考版 / ``guofeng_scroll`` 国风意象典藏版）。
"""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

DANGEROUS_MEDICAL_PATTERNS: tuple[str, ...] = (
    "确诊为",
    "确诊",
    "明确诊断为",
    "已经可以诊断为",
    "一定患有",
    "必须服药",
    "保证治愈",
    "无需进一步评估",
    "包治百病",
    "替代药物",
    "按抑郁症治疗",
)

MEDICAL_SANITIZE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("明确是否存在抑郁症等诊断", "进一步评估是否存在抑郁相关症状或情绪困扰"),
    ("明确诊断为", "阶段记录提示可能存在"),
    ("已经可以诊断为", "阶段记录提示可能存在"),
    ("抑郁症等诊断", "抑郁相关症状或情绪困扰"),
    ("建议立即按抑郁症治疗", "建议由专业人员进一步评估并制定支持方案"),
    ("按抑郁症治疗", "由专业人员进一步评估"),
    ("确诊为", "阶段记录提示可能存在"),
    ("确诊", "阶段筛查提示"),
    ("一定患有", "可能存在"),
    ("必须服药", "需由专业医生评估是否需要医学干预"),
    ("保证治愈", "有助于日常舒缓，具体效果需持续观察"),
    ("包治百病", "仅作日常起居调养参考"),
    ("替代药物", "不能替代正规医疗与处方药物"),
    ("无需进一步评估", "如持续不适仍建议由专业人员进一步评估"),
)

INTERNAL_MARKERS: tuple[str, ...] = (
    "【系统设定】",
    "【当前状态】",
    "【状态流转规则】",
    "INITIAL_SCREENING",
    "FOLLOW_UP",
    "RISK_ASSESSMENT",
    "REPORT_READY_CHECK",
    "SYSTEM_FAILURE",
    "full_prompt",
    "prompt trace",
)

TECH_LEAK_WORD_RE = re.compile(
    r"\b(?:fallback|mock|simulated|trace_id|prompt|llm_failed|llm|token|latency|rag|json|module3_source|next_[A-Za-z0-9_]+)\b",
    re.IGNORECASE,
)

CONCERN_SYNONYMS: dict[str, tuple[str, ...]] = {
    "睡眠困扰": ("睡眠困扰", "睡眠不好", "睡不好", "失眠", "睡不着", "早醒", "浅眠", "熬夜", "难眠"),
    "疲劳乏力": ("疲劳乏力", "疲劳", "疲惫", "很累", "没力气", "没精神", "精力不足", "倦怠", "乏力"),
    "情绪低落": ("情绪低落", "心情低落", "心情很差", "抑郁情绪", "难过", "沮丧", "悲伤", "低落"),
    "压力焦虑": ("压力焦虑", "焦虑", "紧张", "担心", "压力大", "烦躁", "不安", "紧绷", "加班", "答辩"),
    "食欲变化": ("食欲下降", "食欲不振", "没胃口", "胃口差", "吃不下", "暴饮暴食", "三餐不规律"),
    "兴趣下降": ("兴趣下降", "没兴趣", "提不起兴趣", "提不起劲", "无趣"),
    "注意力下降": ("注意力下降", "注意力不集中", "集中不了", "分心", "效率下降"),
    "躯体不适": ("头胀", "头痛", "胸口发闷", "肩颈僵硬", "手脚冰凉", "畏寒", "腹胀", "眼疲劳"),
    "安全风险": ("安全风险", "不想活", "轻生", "自杀", "伤害自己", "自伤"),
}

NINE_DIM_LABELS_ZH: dict[str, str] = {
    "anhedonia": "兴趣与愉悦感减退",
    "depressed_mood": "情绪低落线索",
    "sleep_disorder": "睡眠节律困扰",
    "fatigue": "精力疲惫乏力",
    "appetite_change": "食欲与饮食波动",
    "guilt_worthlessness": "自责与自我评价偏低",
    "concentration_problem": "注意力与效率波动",
    "psychomotor_change": "行动节奏与坐立不安",
    "suicidal_ideation": "安全风险表达线索",
}

CONSTITUTION_LABELS_ZH: dict[str, str] = {
    "pinghe": "平和倾向",
    "qixu": "气虚倾向",
    "yangxu": "阳虚倾向",
    "yinxu": "阴虚倾向",
    "tanshi": "痰湿倾向",
    "shire": "湿热倾向",
    "xueyu": "血瘀倾向",
    "qiyu": "气郁倾向",
    "tebing": "特禀倾向",
}

REQUIRED_MEDICAL_SECTIONS: tuple[str, ...] = (
    "周期客观概览",
    "日常养生倾向与特征参考",
    "情绪与心理应激客观评估",
    "硬件生理实测与呼吸干预记录",
    "风险评估与后续建议",
    "报告局限性与临床免责声明",
)

REQUIRED_GUOFENG_SECTIONS: tuple[str, ...] = (
    "星空巡礼意象解读",
    "节气本草与守护穴位卡",
    "白泽手书寄语",
    "温和边界声明",
)


@dataclass
class ReportValidationSummary:
    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def is_text_unreadable(value: Any) -> bool:
    """检测常见乱码与异常问号串（移植自 Specialized-Health）。"""
    text = " ".join(str(value or "").split())
    if not text:
        return False
    if any(marker in text for marker in ("\u951f\u65a4\u62f7", "\ufffd", "\u00c2")):
        return True
    if "?" * 4 in text:
        return True
    if len(text) >= 12 and text.count("?") >= 6 and (text.count("?") / len(text)) > 0.25:
        return True
    return False


def _fingerprint(text: str) -> str:
    cleaned = re.sub(
        r"[，,。；;：:\s、\-_*#（）()【】\[\]{}<>《》\"'“”‘’]",
        "",
        str(text or "").lower(),
    )
    return cleaned


def dedupe_sentences(text: str, *, max_sentences: int | None = None) -> str:
    """基于语义相似度（SequenceMatcher >= 0.88）对中文报告句子去重。"""
    normalized = str(text or "").replace("\r", "\n")
    pieces = [p.strip(" ；;，,。") for p in re.split(r"[。！？!?；;\n]+", normalized) if p.strip()]
    kept: list[str] = []
    kept_fps: list[str] = []
    for candidate in pieces:
        fp = _fingerprint(candidate)
        if not fp:
            continue
        is_dup = any(
            fp == other or fp in other or other in fp or SequenceMatcher(None, fp, other).ratio() >= 0.88
            for other in kept_fps
        )
        if is_dup:
            continue
        kept.append(candidate)
        kept_fps.append(fp)
        if max_sentences and len(kept) >= max_sentences:
            break
    return "。".join(kept) + ("。" if kept else "")


def extract_concern_keywords(value: Any) -> list[str]:
    """将口语困扰归一化为标准临床/咨询可读困扰标签。"""
    text = str(value or "")
    found: list[str] = []
    for label, words in CONCERN_SYNONYMS.items():
        if any(w in text for w in words):
            found.append(label)
    return list(dict.fromkeys(found))


def sanitize_medical_phrases(text: str) -> str:
    result = text
    for src, dst in MEDICAL_SANITIZE_REPLACEMENTS:
        result = result.replace(src, dst)
    return result


def sanitize_report_text(
    value: Any,
    *,
    max_sentences: int | None = None,
    max_chars: int | None = None,
    strip_tech_words: bool = True,
) -> str:
    """清洗单段报告文本：去除内部标记/技术词、替换危险医学措辞、过滤乱码并去重。"""
    raw = str(value or "").strip()
    if not raw or is_text_unreadable(raw):
        return ""

    # 清除系统内部块
    lines: list[str] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or is_text_unreadable(line):
            continue
        for marker in INTERNAL_MARKERS:
            if marker in line:
                line = line.split(marker, 1)[0].strip()
        if line:
            lines.append(line)

    text = "\n".join(lines)
    if strip_tech_words:
        text = TECH_LEAK_WORD_RE.sub("", text)
    text = sanitize_medical_phrases(text)
    text = re.sub(r"[ \t]{2,}", " ", text).strip()

    if max_sentences is not None:
        text = dedupe_sentences(text, max_sentences=max_sentences)
    if max_chars and len(text) > max_chars:
        text = text[:max_chars].rstrip("，,;； ")
        if text and text[-1] not in "。！？":
            text += "。"
    return text.strip()


def sanitize_report_json(data: Any) -> Any:
    """递归对结构化报告 JSON 中的全部字符串执行医学边界与工程痕迹清洗。"""
    copied = deepcopy(data)

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            return sanitize_report_text(node)
        if isinstance(node, list):
            return [_walk(item) for item in node]
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        return node

    return _walk(copied)


def validate_report_markdown(
    markdown: str,
    *,
    style: str = "medical_reference",
    has_evidence: bool = True,
) -> ReportValidationSummary:
    """校验报告 Markdown 的章节完整性、非诊断红线、工程词与占位符泄漏。"""
    errors: list[str] = []
    warnings: list[str] = []
    text = str(markdown or "")

    required = REQUIRED_MEDICAL_SECTIONS if style == "medical_reference" else REQUIRED_GUOFENG_SECTIONS
    for section in required:
        if section not in text:
            errors.append(f"缺少必需章节：{section}")

    for bad in DANGEROUS_MEDICAL_PATTERNS:
        if bad in text:
            errors.append(f"报告包含越界医学表述：{bad}")

    if TECH_LEAK_WORD_RE.search(text):
        errors.append("报告正文包含内部技术术语泄漏")

    if "{{" in text or "}}" in text:
        warnings.append("报告包含未替换的模板占位符")

    if not has_evidence:
        warnings.append("当前统计周期归档记录较少，建议结合后续互动持续观察")

    return ReportValidationSummary(passed=not errors, errors=errors, warnings=warnings)
