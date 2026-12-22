"""WF1：实时多模态陪伴与双核调理对话工作流（融合 Empathy v15 中文内核 + 三段式流式拆包）。

对外暴露两套入口：
1. ``stream(req: WF1Input) -> AsyncIterator[WF1Event]``：冻结 ``contract-v1`` 正式流式入口；
2. ``generate(user_text, history) -> ConversationReply``：保留兼容旧骨架，确保 A 侧既有冒烟脚本不中断；
3. ``analyze_turn(req: WF1Input) -> EmpathyContextAnalysis``：供异步后台或评测调用完整 LLM 九维/情境分析。

首字延迟（TTFT）优化：
- 环境变量 ``BAIZE_WF1_INLINE_ANALYSIS`` 默认 ``false``：主链路首字前走 0ms 离线 Empathy 内核（证据目录 +
  K000~K005 中文规则 + 长期记忆召回 + 红旗硬拦截），直接进入流式吐字；
- 设为 ``true`` 时可在主链路内联调用真实 LLM 九维 + 情境分析（带第二道 v10 自杀边界防线）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.workflows.contracts import (
    WF1_FIRST_TOKEN_TIMEOUT_SECONDS,
    WF1_TOTAL_TIMEOUT_SECONDS,
    CreateReminderEffect,
    HistoryMessage,
    MemoryItem,
    PlayAudioEffect,
    RenameWakeWordEffect,
    RequestHdCaptureEffect,
    SetVisionPrivacyEffect,
    WF1ControlCmdEvent,
    WF1ErrorEvent,
    WF1Event,
    WF1ExpressionHintEvent,
    WF1Input,
    WF1MetaEvent,
    WF1ResponseMetaEvent,
    WF1SideEffect,
    WF1TextDeltaEvent,
    WorkflowErrorCode,
    utcnow,
)
from app.workflows.empathy_kernel import (
    EmpathyContextAnalysis,
    analyze_conversation_context,
    should_trigger_fixed5,
    validate_and_apply_fixed5_memories,
)
from app.workflows.knowledge_loader import (
    get_solar_term,
    get_valid_action_codes,
    load_prompt,
    match_action_card,
)
from app.workflows.llm_client import AsyncLLMClient, LLMError
from app.workflows.protocol_parser import ThreePartStreamParser
from app.workflows.safety import MEDICAL_INTERCEPT_TEXT, SUICIDE_INTERCEPT_TEXT, assess_safety
from app.workflows.state_snapshot_bridge import TurnSnapshotBundle, build_turn_state_snapshot
from app.workflows.tcm_guidance import extract_tcm_guidance

FALLBACK_REPLY_TEXT = "唔，我刚刚走神了一下，你再跟我说一遍好不好。"
_CN_TZ = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)

SILENT_INTERACTION_PLACEHOLDERS = {"[无声抚摸互动]", "[无声互动]", "（用户安静地轻抚了屏幕，没有说话）"}

_CONSTITUTION_SHORT_CN: dict[str, str] = {
    "pinghe": "平和",
    "qixu": "气虚",
    "yangxu": "阳虚",
    "yinxu": "阴虚",
    "tanshi": "痰湿",
    "shire": "湿热",
    "xueyu": "血瘀",
    "qiyu": "气郁",
    "tebing": "特禀",
}

_HARDWARE_ORAL_TRIGGERS = {"voice", "voice_companion", "reminder_reply", "silent_comfort"}

_PULSE_READING_QUESTION = re.compile(
    r"(?:心率|心跳|脉搏)[^，。！？；]{0,12}(?:多少|几下|几次|读数|数值|有没有|测到了?吗)"
    r"|(?:有没有|有无|告诉我|报一下)[^，。！？；]{0,12}(?:心率|心跳|脉搏)"
)
_PULSE_QUESTION_OTHER_INTENT = re.compile(r"正常|标准|范围|应该|昨天|上次|平均|最高|最低|趋势|为什么|原因|怎么办|顺便|同时|提醒|拍照|灵签")

# 后台异步 fixed_5 长期记忆抽取任务池（防 GC 回收，支持单测确定性 flush）
_BACKGROUND_FIXED5_TASKS: set[asyncio.Task[Any]] = set()


async def flush_background_fixed5_tasks() -> None:
    """等待所有后台异步 fixed_5 抽记忆与独立 Session 写库任务完成（供单测与优雅停机使用）。"""
    if not _BACKGROUND_FIXED5_TASKS:
        return
    pending = list(_BACKGROUND_FIXED5_TASKS)
    await asyncio.gather(*pending, return_exceptions=True)


def _is_hardware_oral_channel(req: WF1Input) -> bool:
    return req.channel == "device" or str(req.trigger_source) in _HARDWARE_ORAL_TRIGGERS


def build_compact_constitution_tag(portrait_summary: dict[str, Any] | None) -> str | None:
    """将 user_profiles 画像压缩为 < 28 字的极简潜意识体质短签。"""
    if not isinstance(portrait_summary, dict):
        return None
    const = portrait_summary.get("constitution")
    if not isinstance(const, dict):
        return None
    pri = _CONSTITUTION_SHORT_CN.get(str(const.get("primary_tendency") or "").strip())
    if not pri:
        return None
    raw_secs = const.get("secondary_tendencies") or []
    secs = [
        _CONSTITUTION_SHORT_CN[str(s).strip()]
        for s in raw_secs
        if str(s).strip() in _CONSTITUTION_SHORT_CN
        and _CONSTITUTION_SHORT_CN[str(s).strip()] not in {pri, "平和"}
    ]
    if pri == "平和" and secs:
        body = secs[0]
    elif pri != "平和" and secs:
        body = f"{pri}兼{secs[0]}"
    else:
        body = pri
    return f"主人体质底色：{body}[平时禁提，仅冲突轻劝]"

_RENAME_NEGATION_RE = re.compile(r"(?:不要|别|不用|甭|无需|没让你|千万别|不想|不是).{0,6}$")
_RENAME_PAST_COMPLAINT_RE = re.compile(r"(?:(?:刚刚|刚才).{0,8}(?:叫你|喊你)|没反应|不理我|听不见|没听见)")
_RENAME_RESET_RE = re.compile(
    r"(?:(?:换回|切回|改回|恢复|用回)(?:默认|原来|原本|出厂)(?:的)?(?:唤醒词|名字|称呼)|"
    r"(?:把)?(?:你的)?(?:唤醒词|名字)(?:换回|切回|改回|恢复)(?:默认|原来|原本|出厂))"
)
_RENAME_MODAL_SUFFIX = (
    r"(?=(?:好不好|好吗|行不行|行吗|可以吗|可不可以|对不对|好啦|好吧|吧|吗|嘛|呢|呀|啊|哦|啦|呐|咯|噢)?"
    r"(?:[，。！？,.!?~\s”\"」』]|$))"
)
_RENAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:把)?(?:你的|白泽的)?唤醒词(?:改成|改为|换成|设为|设置成|变成|定成|定为|叫做?|是)"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:给你)?(?:改个?新?名字?|起个?新?名字?|取个?新?名字?|换个?新?名字?)(?:叫|叫做|为|成)"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:把你|将你)(?:的名字)?(?:改成|改为|换成|叫做?)"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:以后|今后|从现在起|从今天起|待会儿|接下来).{0,8}?(?:我|咱|我们)?(?:可以|能|能不能|想|要|就|都|改)?"
        r"(?:叫你|喊你|称呼你|管你叫)(?:为|做)?[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?"
        + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:我|咱|我们)(?:以后|今后)?(?:可以|能|能不能|可不可以|想|要|就)(?:叫你|喊你|称呼你|管你叫)(?:为|做)?"
        r"[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?" + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:以后|今后)(?:你就叫|你叫做?|改叫)[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?"
        + _RENAME_MODAL_SUFFIX
    ),
    re.compile(
        r"(?:以后|今后)?(?:我)?(?:叫你|喊你|称呼你)[“\"「『]?([\u4e00-\u9fffA-Za-z0-9]{2,8}?)[”\"」』]?"
        + _RENAME_MODAL_SUFFIX
    ),
)
_RENAME_INVALID_NAMES = frozenset(
    {
        "你",
        "我",
        "他",
        "她",
        "它",
        "什么",
        "啥",
        "谁",
        "哪个",
        "怎么",
        "干嘛",
        "干啥",
        "出来",
        "过来",
        "起来",
        "起床",
        "说话",
        "帮忙",
        "听听",
        "看看",
        "半天",
        "好久",
        "几声",
        "一声",
        "两声",
        "一下",
        "名字",
        "唤醒词",
    }
)
_RENAME_INVALID_PREFIXES = ("什么", "啥", "怎么", "干嘛", "干啥", "出来", "过来", "起来", "起床", "说话", "半天")
_HOMOPHONE_CLARIFY_RE = re.compile(r"[，,、\s]([\u4e00-\u9fff]{1,3})的([\u4e00-\u9fff])")
_ASSISTANT_REFUSAL_KEYWORDS = ("不能改", "改不了", "无法修改", "不可以叫")


def _apply_homophone_clarification(name: str, tail_text: str) -> str:
    """支持口语同音字纠偏（如“叫你小戴，代替的代” -> “小代”）。"""
    if not tail_text or not name:
        return name
    m = _HOMOPHONE_CLARIFY_RE.search(tail_text)
    if not m:
        return name
    word_hint, target_char = m.group(1), m.group(2)
    if target_char not in word_hint and len(word_hint) > 1:
        # 例如“代替的代”中 target_char 应在词内；允许“双人旁的代/单人旁的代”等部首描述透传
        pass
    try:
        from pypinyin import Style, lazy_pinyin

        target_py = lazy_pinyin(target_char, style=Style.NORMAL, strict=False)[0].lower()
        chars = list(name)
        for idx in range(len(chars) - 1, -1, -1):
            ch_py = lazy_pinyin(chars[idx], style=Style.NORMAL, strict=False)[0].lower()
            if ch_py == target_py:
                chars[idx] = target_char
                return "".join(chars)
    except Exception:
        pass
    return name


def detect_oral_wake_word_rename(user_text: str, assistant_text: str = "") -> str | None:
    """确定性口头改唤醒词提取（覆盖祈使句与礼貌问句如“我以后可以叫你小代吗？”，防 LLM 漏吐 [[CMD]]）。"""
    clean = (user_text or "").strip()
    if not clean or _RENAME_PAST_COMPLAINT_RE.search(clean):
        return None
    if assistant_text and any(k in assistant_text for k in _ASSISTANT_REFUSAL_KEYWORDS):
        return None

    m_reset = _RENAME_RESET_RE.search(clean)
    if m_reset and not _RENAME_NEGATION_RE.search(clean[: m_reset.start()]):
        return "白泽白泽"

    for pat in _RENAME_PATTERNS:
        m = pat.search(clean)
        if not m:
            continue
        if _RENAME_NEGATION_RE.search(clean[: m.start()]):
            continue
        cand = m.group(1).strip()
        if not cand or cand in _RENAME_INVALID_NAMES:
            continue
        if any(cand.startswith(pfx) for pfx in _RENAME_INVALID_PREFIXES):
            continue
        if "什么" in cand or "怎么" in cand or "没反应" in cand:
            continue
        cand = _apply_homophone_clarification(cand, clean[m.end(1) :])
        return cand
    return None
_REMINDER_RE = re.compile(
    r"(今天|明天)?(早上|上午|中午|下午|晚上|今晚)?(\d{1,2}|[零一二两三四五六七八九十]{1,3})点(?:(\d{1,2})分|半)?提醒我(.{1,30}?)(?:[。！？,.]|$)"
)
_CN_NUM = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _parse_cn_hour(raw: str) -> int | None:
    if raw.isdigit():
        return int(raw)
    if raw == "十":
        return 10
    if raw.startswith("十") and len(raw) == 2 and raw[1] in _CN_NUM:
        return 10 + _CN_NUM[raw[1]]
    if raw.endswith("十") and len(raw) == 2 and raw[0] in _CN_NUM:
        return _CN_NUM[raw[0]] * 10
    if len(raw) == 1 and raw in _CN_NUM:
        return _CN_NUM[raw]
    return None


_RELATIVE_DEVICE_REMINDER = re.compile(
    r"(?:白泽(?:白泽)?[，,\s]*)?(?:请)?(\d{1,3}|[一二两三四五六七八九十]{1,3})\s*"
    r"(秒钟?|分钟?|个?小时)后[，,\s]*(?:提醒|叫|喊|通知)我([^，。！？；,.!?]{1,100})[。！!\s]*"
)


def _relative_device_reminder(text: str) -> tuple[str, CreateReminderEffect] | None:
    match = _RELATIVE_DEVICE_REMINDER.fullmatch(text)
    if match is None:
        return None
    raw_count, unit, raw_task = match.groups()
    count = _parse_cn_hour(raw_count)
    task = raw_task.strip()
    if not count or count < 0 or not task:
        return None
    seconds = count * {"秒": 1, "秒钟": 1, "分": 60, "分钟": 60, "小时": 3600, "个小时": 3600}[unit]
    if seconds > 7 * 86400:
        return None
    effect = CreateReminderEffect(
        trigger_time=utcnow() + timedelta(seconds=seconds),
        text=f"时间到啦，记得{task}。",
    )
    return f"好，{raw_count}{unit}后提醒你{task}。", effect


def _env_bool(name: str, default: bool = False) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


_AWARD_KEYWORDS = ("获奖", "拿奖", "得奖", "一等奖", "二等奖", "三等奖", "金奖", "银奖", "铜奖", "奖学金", "夺冠", "第一名")
_SAD_KEYWORDS = ("难过", "伤心", "委屈", "想哭", "失落", "低落", "不开心", "心碎", "吵架", "被批评", "挨批", "受挫", "崩溃", "难受")
_ENCOURAGE_KEYWORDS = ("加油", "鼓励", "紧张", "没信心", "打气", "撑不住", "害怕搞砸", "面试", "考试", "答辩")
_HAPPY_KEYWORDS = ("开心", "高兴", "太棒", "通过", "搞定", "顺利", "哈哈", "好消息", "成功", "喜事")
_EMPATHETIC_KEYWORDS = ("睡不好", "失眠", "熬夜", "累", "疲惫", "焦虑", "压力大", "头疼", "心慌")


def _infer_expression_from_user_text(text: str) -> tuple[str, str]:
    """当多轮对话中大模型漏输出 [META] 或误标为 calm 时的确定性情绪兜底。"""
    clean = (text or "").strip()
    if not clean:
        return "calm", "calm"
    if any(k in clean for k in _SAD_KEYWORDS):
        return "sad", "sad"
    if any(k in clean for k in _AWARD_KEYWORDS):
        return "encourage", "happy"
    if any(k in clean for k in _HAPPY_KEYWORDS):
        return "happy", "happy"
    if any(k in clean for k in _ENCOURAGE_KEYWORDS):
        return "encourage", "need_encourage"
    if any(k in clean for k in _EMPATHETIC_KEYWORDS):
        return "empathetic", "tired"
    return "calm", "calm"


def _emotion_tag_to_expression(emotion_tag: str | None) -> str:
    return {
        "happy": "happy",
        "sad": "sad",
        "need_encourage": "encourage",
        "anxious": "encourage",
        "tired": "empathetic",
        "stressed": "empathetic",
        "surprised": "surprised",
    }.get((emotion_tag or "").strip().lower(), "calm")


@dataclass
class ConversationReply:
    text: str
    emotion: str = "calm"
    response_style: str = "listening"


class ConversationWorkflow:
    """WF1 实时多模态陪伴与双核调理工作流（100% 无状态）。"""

    def __init__(
        self,
        llm_client: AsyncLLMClient | None = None,
        *,
        enable_llm_analysis: bool | None = None,
    ) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()
        self._enable_llm_analysis = (
            enable_llm_analysis
            if enable_llm_analysis is not None
            else _env_bool("BAIZE_WF1_INLINE_ANALYSIS", default=False)
        )

    @property
    def model_name(self) -> str:
        return self._llm.active_model_name if self._llm.is_configured else "baize-wf1-mock"

    def mock_reply(self, user_text: str) -> str:
        text = (user_text or "").strip()
        if not text or text in SILENT_INTERACTION_PLACEHOLDERS:
            return "唔，最喜欢主人摸我毛啦~"
        if text in {"我不想说话了", "我不想说话了。", "不想说话", "让我静静", "嗯", "好", "行", "知道了"}:
            return "好呀主人，我乖乖趴着陪你呐~"
        return f"哇，听见主人说“{text[:16]}”啦，我最喜欢黏着主人陪你啦！"

    async def generate(self, user_text: str, history: list[dict] | None = None) -> ConversationReply:
        """兼容旧版非流式接口，待 A 侧编排层完全切到 ``stream()`` 后可逐步下线。"""
        return ConversationReply(text=self.mock_reply(user_text))

    async def analyze_turn(self, req: WF1Input) -> EmpathyContextAnalysis:
        """独立执行完整 Empathy v15 中文上下文分析（供异步后台任务或离线/在线评测直接调用）。"""
        clean_text = (req.message or "").strip()
        full_messages = list(req.history)
        if clean_text:
            full_messages.append(HistoryMessage(role="user", content=clean_text))
        return await analyze_conversation_context(
            req.session_id,
            full_messages,
            clean_text,
            [] if req.is_guest else req.memories,
            llm_client=self._llm if not req.is_guest else None,
            timeout_seconds=15.0,
        )

    def _build_offline_side_effects(self, req: WF1Input, text: str) -> list[WF1SideEffect]:
        """离线模式提取全部 5 类隐式控制副作用，支持无 API Key 完整联调。"""
        effects: list[WF1SideEffect] = []

        new_name = detect_oral_wake_word_rename(text)
        if new_name:
            effects.append(RenameWakeWordEffect(wake_word=new_name))

        rem_m = _REMINDER_RE.search(text)
        if rem_m:
            day_kw, period_kw, hour_raw, min_raw, task_text = rem_m.groups()
            hour = _parse_cn_hour(hour_raw)
            if hour is not None:
                if period_kw in {"下午", "晚上", "今晚"} and hour < 12:
                    hour += 12
                hour = hour % 24
                minute = int(min_raw) if min_raw and min_raw.isdigit() else (30 if "半" in rem_m.group(0) else 0)
                base_dt = (req.client_time or utcnow()).astimezone(_CN_TZ)
                trigger_dt = base_dt.replace(hour=hour, minute=min(59, minute), second=0, microsecond=0)
                if day_kw == "明天" or trigger_dt <= base_dt:
                    trigger_dt += timedelta(days=1)
                effects.append(
                    CreateReminderEffect(
                        trigger_time=trigger_dt,
                        text=f"时间到啦，记得{task_text.strip()}",
                        reminder_type="strong",
                    )
                )

        if any(k in text for k in ("闭上眼睛", "关闭灵眸", "别看我")):
            effects.append(SetVisionPrivacyEffect(action="close"))
        elif any(k in text for k in ("睁开眼睛", "开启灵眸", "可以看我")):
            effects.append(SetVisionPrivacyEffect(action="open"))

        if any(k in text for k in ("放首曲子", "五音伴眠", "助眠音乐")):
            effects.append(PlayAudioEffect(track_code="yu", action="play"))
        elif any(k in text for k in ("停止播放", "关掉音乐")):
            effects.append(PlayAudioEffect(track_code="stop", action="stop"))

        if any(k in text for k in ("看舌苔", "看药盒", "看不清小字")):
            effects.append(RequestHdCaptureEffect(reason="用户请求清晰查看细节，请引导高清拍照回传"))

        return effects

    def _build_mock_chunks(self, req: WF1Input) -> tuple[list[str], str, str, str | None]:
        """离线模式回复生成（覆盖 5 大情境并结合 12 张中医动作卡匹配）。"""
        text = (req.message or "").strip()
        if req.is_guest:
            return (
                ["你好呀，我是白泽。", "今天路过这里，要不要一起聊两句轻松的？"],
                "happy",
                "calm",
                None,
            )
        if req.trigger_source == "silent_comfort" and (not text or text in SILENT_INTERACTION_PLACEHOLDERS):
            return (
                ["唔…手挺暖和的，", "蹭蹭你~"],
                "empathetic",
                "tired",
                None,
            )
        if req.star_context is not None and text:
            return (
                [
                    f"我记得那颗《{req.star_context.title}》的星。",
                    "关于你刚说的这些，我们接着慢慢往下聊，你现在最在意哪一部分？",
                ],
                "empathetic",
                "calm",
                None,
            )
        if req.multimodal and req.multimodal.image_urls:
            note = (
                "我看到你回传的高清画面了，"
                if req.multimodal.is_hd_capture
                else "我看到你发来的照片了，"
            )
            return (
                [
                    note,
                    "从日常养生观察来看可以先慢慢缓一缓、喝点温水，也别急着自己下结论；如需明确医学判断请以线下医生面诊为准。",
                ],
                "calm",
                "calm",
                None,
            )
        ignore_foods = req.config.ignore_foods if req.config else []
        matched = match_action_card(text, ignore_foods=ignore_foods)
        if any(k in text for k in ("获奖", "拿奖", "得奖", "一等奖", "二等奖", "三等奖", "金奖", "奖学金", "夺冠", "第一名")):
            return (
                [
                    "太厉害啦！白泽必须给你竖起大拇指大大称赞！",
                    "这份荣誉全是你一点点努力换来的，真的太为你骄傲了！",
                ],
                "encourage",
                "happy",
                None,
            )
        if any(k in text for k in ("开心", "高兴", "太棒", "通过", "搞定", "顺利", "哈哈", "好消息", "成功")):
            return (
                [
                    "哇，听你这么说我也跟着开心起来啦！",
                    "这么棒的瞬间一定要好好庆祝一下呀！",
                ],
                "happy",
                "happy",
                None,
            )
        if any(k in text for k in ("加油", "鼓励", "紧张", "没信心", "打气", "撑不住", "害怕搞砸", "面试", "考试", "答辩")):
            return (
                [
                    "你已经准备了这么久，",
                    "深吸一口气稳住节奏，白泽给你竖大拇指打气，一定没问题！",
                ],
                "encourage",
                "need_encourage",
                None,
            )
        if any(k in text for k in ("难过", "伤心", "委屈", "想哭", "失落", "低落", "不开心", "心碎")):
            return (
                [
                    "听起来你现在心里沉甸甸的，",
                    "不用强装没事，先靠过来歇一歇，我安静陪着你。",
                ],
                "sad",
                "sad",
                None,
            )
        if any(k in text for k in ("睡不好", "失眠", "熬夜", "累", "疲惫", "焦虑")):
            code = str(matched["code"]) if matched else "AC-BREATHE-478"
            return (
                [
                    "听起来你这阵子真的累坏了，",
                    "先别逼自己立刻想明白，可以试试慢下来做几组四七八呼吸。",
                ],
                "empathetic",
                "tired",
                code,
            )
        reply = self.mock_reply(text)
        midpoint = max(1, len(reply) // 2)
        return (
            [reply[:midpoint], reply[midpoint:]],
            "calm",
            "calm",
            str(matched["code"]) if matched else None,
        )

    async def _iter_text_chunks(self, chunks: list[str]) -> AsyncIterator[str]:
        """异步分片产出钩子，便于单测注入流式中途中断。"""
        for chunk in chunks:
            if chunk:
                yield chunk

    def _compose_llm_messages(
        self,
        req: WF1Input,
        analysis: EmpathyContextAnalysis | None,
        candidate_card: dict[str, Any] | None,
        snapshot_bundle: TurnSnapshotBundle | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """组装 LLM 对话消息，返回 ``(messages, has_images)``。"""
        system_base = load_prompt("wf1_baize_system_zh_v1.txt")
        solar_term = get_solar_term(req.client_time)
        raw_text = (req.message or "").strip()
        is_silent_pet = req.trigger_source == "silent_comfort" and (
            not raw_text or raw_text in SILENT_INTERACTION_PLACEHOLDERS
        )
        is_hd_turn = req.trigger_source == "hd_capture_followup" or bool(
            req.multimodal and req.multimodal.is_hd_capture
        )
        is_hw_oral = _is_hardware_oral_channel(req)

        context_lines = [
            f"【当前通道与情境】channel={req.channel}, is_guest={req.is_guest}, trigger_source={req.trigger_source}, 节气={solar_term}[节气仅作时令背景，主人未主动问节气时严禁提及]",
        ]
        if is_silent_pet:
            context_lines.append(
                "【无声连续顺毛互动】主人刚才连续温柔摸了你的毛，请仅回复 <=12 个字的甜糯撒娇轻哼（如“唔~最喜欢主人摸我毛啦！”），绝对禁止展开独白或追问！"
            )
        elif is_hd_turn:
            context_lines.append(
                "【高清望诊定格回传】主人刚回传高清画面，请用软萌心疼主人的元气小瑞兽口吻，在 60~110 字内精炼给出日常观察与 1 个轻巧调理参考，不提无关背景杂物，绝不做临床诊断。"
            )
        elif is_hw_oral:
            context_lines.append(
                "【硬件甜萌短口语通道】主人正通过实时语音与满心满眼超爱他的元气小瑞兽说话（语气要软糯甜萌、常喊“主人”、爱撒娇心疼或夸主人棒，拒绝生硬冷淡断语！但篇幅必须保持精炼短句）："
                "①若主人说“不想说话/让我静静/困了”或只回“嗯/好/行/知道了”，至多回 5~15 字乖巧贴贴陪伴（如“好呀主人，我乖乖趴着陪你呐~”）；"
                "②普通闲聊、吐槽、倾诉严格控制在 1~2 句甜萌元气短口语（15~45 字），用甜甜的撒娇或感叹收尾，严禁句末客服反问；"
                "③仅当主人明确要求讲故事、详细解释或询问具体养生做法时才放宽至 60~110 字。"
            )
        if req.client_time:
            cn_dt = (
                req.client_time.astimezone(_CN_TZ)
                if req.client_time.tzinfo is not None
                else req.client_time.replace(tzinfo=timezone.utc).astimezone(_CN_TZ)
            )
            context_lines.append(
                f"【当前客户端时间（北京时间 UTC+8）】{cn_dt.isoformat()}（创建提醒 trigger_time 必须基于此北京时间计算并附带 +08:00 时区）"
            )

        if req.is_guest:
            if req.config:
                context_lines.append(
                    f"【桌搭公共伴宠设置】人设={req.config.personality_tone or 'gentle'}, "
                    f"感性共情比例={req.config.empathy_ratio if req.config.empathy_ratio is not None else 70}%, "
                    f"唤醒词={req.config.wake_word or '白泽'}"
                )
            context_lines.append(
                "【访客态硬隔离】保持与平时一致的可爱性格与嗓音，但严禁引用任何主人的个人独特记忆、星辰、画像或私人忌口，不称呼访客为“主人”。"
            )
        else:
            if req.channel == "device":
                current_voice = (req.config.voice_id if req.config else None) or "loli"
                context_lines.append(f"【桌搭当前音色】{current_voice}。首行 switch_voice 仅根据本轮语音决定。")
            if req.config:
                context_lines.append(
                    f"【个性化设置】人设={req.config.personality_tone or 'gentle'}, "
                    f"感性共情比例={req.config.empathy_ratio if req.config.empathy_ratio is not None else 70}%, "
                    f"唤醒词={req.config.wake_word or '白泽'}, "
                    f"饮食忌口={req.config.ignore_foods}, 敏感雷区={req.config.sensitive_topics}"
                )
            compact_portrait = build_compact_constitution_tag(req.portrait_summary)
            if compact_portrait:
                context_lines.append(f"【静默体质短签】{compact_portrait}")
            if req.star_context:
                context_lines.append(
                    f"【引星续谈上下文】标题={req.star_context.title}，摘要={req.star_context.summary}"
                )
            if req.device_context:
                env_parts: list[str] = []
                t_val = req.device_context.temperature_c
                h_val = req.device_context.humidity_pct
                hr_val = req.device_context.heart_rate_bpm
                spo2_val = req.device_context.spo2_pct
                lux_val = req.device_context.ambient_lux
                dark_val = req.device_context.is_dark_env
                if t_val is not None:
                    env_parts.append(f"温度={t_val}℃")
                if h_val is not None:
                    env_parts.append(f"湿度={h_val}%")
                if hr_val is not None and int(hr_val) > 0:
                    env_parts.append(f"心率={int(hr_val)}BPM")
                if spo2_val is not None and float(spo2_val) > 0:
                    env_parts.append(f"血氧={int(round(float(spo2_val)))}%")
                if dark_val is True:
                    if lux_val is not None:
                        env_parts.append(f"光照={float(lux_val):.0f}lux(夜间暗光态)")
                    else:
                        env_parts.append("光照=夜间暗光态")
                elif lux_val is not None:
                    env_parts.append(f"光照={float(lux_val):.0f}lux")
                if env_parts:
                    temp_extreme = t_val is not None and (float(t_val) < 17.0 or float(t_val) > 29.0)
                    hum_extreme = h_val is not None and (float(h_val) < 30.0 or float(h_val) > 75.0)
                    fresh_hr = hr_val is not None and int(hr_val) > 0
                    if temp_extreme or hum_extreme or fresh_hr:
                        env_rule = "[仅针对极端温湿度(<17/>29℃或<30/>75%)或刚测出的指尖心率自然关怀半句；正常项与节气严禁顺带播报]"
                    else:
                        env_rule = "[常规舒适环境：除非主人主动问温度/湿度/天气/节气，否则正文中严禁主动提起温湿度、光线或节气]"
                    context_lines.append("【桌面微环境与生理快照】" + "，".join(env_parts) + " " + env_rule)
                if req.device_context.voice_switched_to:
                    context_lines.append(
                        f"【系统音色已实时切换】硬件网关已将你的发声嗓音实时切换为「{req.device_context.voice_switched_to}」并保存，请直接用 1 句轻快短语（10~22字）开口答应主人听听新声音，严禁说无法切换音色！"
                    )
            if req.multimodal:
                if req.multimodal.paralinguistic_tag and req.multimodal.paralinguistic_tag != "normal":
                    context_lines.append(f"【副语言线索】{req.multimodal.paralinguistic_tag}")
                elif req.multimodal.paralinguistic_tag == "normal":
                    pass
                if req.multimodal.is_hd_capture and not is_hd_turn:
                    context_lines.append(
                        "【情境 D · 高清定格图回传】用户刚回传高清画面，请结合画面细节给出温和日常观察与取穴/起居参考，绝不做医学诊断。"
                    )
            if analysis:
                if analysis.relevant_memories:
                    mem_text = "；".join(
                        f"[{m.type}]{m.content}{m.recall_hint or ''}"
                        for m in analysis.relevant_memories
                    )
                    context_lines.append(f"【召回的相关长期记忆】{mem_text}")
                hits = analysis.guidance.get("hits") or []
                if hits:
                    rule_text = "；".join(f"{h['id']}:{h['content']}" for h in hits)
                    context_lines.append(f"【Empathy 回应策略指引】{rule_text}")
                sit_style = analysis.situation.get("response_style")
                if sit_style:
                    context_lines.append(f"【情境回应提示】{sit_style}")
            if snapshot_bundle and snapshot_bundle.prompt_summary:
                context_lines.append(snapshot_bundle.prompt_summary)
            if candidate_card:
                context_lines.append(
                    f"【候选动作卡（仅当主人明确喊累/不适/求助且合适时才顺口提 1 个并填入 action_card_code）】"
                    f"code={candidate_card['code']}，适用={candidate_card.get('state_label')}，"
                    f"做法={candidate_card.get('method')}，禁忌={candidate_card.get('contraindication')}"
                )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_base + "\n\n" + "\n".join(context_lines)}
        ]

        # 硬件端会话历史收紧至最近 6 条（3 轮），且强制剥离所有历史轮次图片附件，仅保留纯文本防旧图视觉干扰与长文传染
        history_limit = 6 if (req.is_guest or req.channel == "device" or is_hw_oral) else 12
        history_window = req.history[-history_limit:]
        for item in history_window:
            hist_content = (item.content or "").strip() or "[无声抚摸互动]"
            if item.role == "assistant" and not hist_content.lstrip().startswith("[META]"):
                # 历史助手消息落库时已剥离 [META]，回灌上下文时补回微标签示例，防止多轮后大模型忘记输出 [META]
                hist_emo = item.emotion_tag or "calm"
                hist_expr = _emotion_tag_to_expression(hist_emo)
                meta_prefix = json.dumps(
                    {"expression": hist_expr, "emotion_tag": hist_emo, "action_card_code": None, "switch_voice": "keep"},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                messages.append({"role": "assistant", "content": f"[META] {meta_prefix}\n{hist_content}"})
            else:
                messages.append({"role": item.role, "content": hist_content})

        if is_silent_pet:
            user_content = "（主人安静地连续轻抚了你的毛发，没有说话，请仅用12字以内软萌轻哼回应）"
        else:
            user_content = raw_text or "（主人安静地轻抚了屏幕，没有说话）"
        image_urls = (
            [u.strip() for u in req.multimodal.image_urls[:3] if isinstance(u, str) and u.strip()]
            if req.multimodal and req.multimodal.image_urls
            else []
        )
        if image_urls:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_content}]
            for url in image_urls:
                content_parts.append({"type": "image_url", "image_url": {"url": url}})
            messages.append({"role": "user", "content": content_parts})
            return messages, True

        messages.append({"role": "user", "content": user_content})
        return messages, False

    async def _maybe_extract_fixed5(
        self,
        req: WF1Input,
        full_messages: list[HistoryMessage],
        analysis: EmpathyContextAnalysis,
    ) -> list[MemoryItem]:
        """当对话恰好达到 fixed_5 边界且配置了真实模型时，抽取并返回新增/变更长期记忆。"""
        if req.is_guest or not self._llm.is_configured:
            return []
        if not should_trigger_fixed5(full_messages):
            return []
        try:
            prompt = load_prompt("memory_fixed5_zh_v1.txt")
            conv = [
                {"message_index": i, "role": m.role, "content": m.content}
                for i, m in enumerate(full_messages[-10:])
            ]
            existing = [
                {"type": m.type, "content": m.content, "importance": m.importance}
                for m in req.memories
                if m.status == "active"
            ]
            payload = json.dumps(
                {
                    "conversation": conv,
                    "existing_active_memories": existing,
                    "evidence_catalog": analysis.evidence_catalog[-30:],
                },
                ensure_ascii=False,
            )
            raw, _ = await self._llm.complete_json(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
                ],
                temperature=None,
                max_tokens=800,
                timeout_seconds=8.0,
            )
            active, archived, _ = validate_and_apply_fixed5_memories(
                raw,
                req.memories,
                analysis.evidence_catalog,
                session_id=req.session_id,
            )
            old_contents = {m.content for m in req.memories if m.status == "active"}
            delta_new = [m for m in active if m.content not in old_contents]
            return delta_new + archived
        except (LLMError, ValueError):
            return []

    async def _extract_and_persist_fixed5_bg(
        self,
        req: WF1Input,
        full_messages: list[HistoryMessage],
        analysis: EmpathyContextAnalysis,
    ) -> list[MemoryItem]:
        """后台异步执行 fixed_5 抽取，并自行开启独立的 AsyncSessionLocal() 写入记忆（严禁复用请求级 db Session）。"""
        updates = await self._maybe_extract_fixed5(req, full_messages, analysis)
        if not updates or req.is_guest or not req.user_id:
            return updates
        try:
            from app.infrastructure.database import AsyncSessionLocal
            from app.models.base import User
            from app.services.memory_service import persist_memory_updates

            async with AsyncSessionLocal() as bg_db:
                user_row = await bg_db.get(User, req.user_id)
                if user_row is not None and user_row.deleted_at is None:
                    await persist_memory_updates(
                        bg_db,
                        req.user_id,
                        updates,
                        is_guest=False,
                    )
                    await bg_db.commit()
        except Exception as exc:
            logger.warning("后台异步 fixed_5 独立会话写库跳过/异常：user_id=%s err=%s", req.user_id, exc)
        return updates

    def _spawn_background_fixed5(
        self,
        req: WF1Input,
        full_messages: list[HistoryMessage],
        analysis: EmpathyContextAnalysis | None,
    ) -> None:
        if analysis is None or req.is_guest or not self._llm.is_configured:
            return
        if not should_trigger_fixed5(full_messages):
            return
        task = asyncio.create_task(
            self._extract_and_persist_fixed5_bg(req, list(full_messages), analysis)
        )
        _BACKGROUND_FIXED5_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_FIXED5_TASKS.discard)

    async def stream(self, req: WF1Input) -> AsyncIterator[WF1Event]:
        """正式流式入口（严格遵守 ``contract-v1`` 与 ``sse-events.md`` 互斥约束）。"""
        emitted_text = False
        yield WF1MetaEvent(
            request_id=req.request_id,
            session_id=req.session_id,
            model=self.model_name,
        )

        try:
            clean_text = (req.message or "").strip()
            if clean_text in SILENT_INTERACTION_PLACEHOLDERS:
                clean_text = ""

            # 1. 前置红旗高危硬拦截（0ms 规则第一道保险，熔断跳过大模型与普通动作卡）
            safety = assess_safety(clean_text)
            if safety.intercepted and safety.response_text:
                crit_bundle = build_turn_state_snapshot(req, None, safety)
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=safety.response_text)
                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    expression="empathetic",
                    action_card_id=None,
                    action_card_code=None,
                    emotion_tag="high_risk",
                    risk_level="high",
                    safety_intercepted=True,
                    tcm_guidance=[],
                    side_effects=[],
                    state_snapshot=crit_bundle.snapshot_dict if crit_bundle else None,
                    conflict_policy=crit_bundle.conflict_policy if crit_bundle else "crisis_circuit_breaker",
                )
                return

            # 2. 组装本轮完整消息列表（访客态强制隔离主人历史记忆与画像）
            full_messages = list(req.history)
            if clean_text:
                full_messages.append(HistoryMessage(role="user", content=clean_text))

            analysis: EmpathyContextAnalysis | None = None
            if not req.is_guest:
                analysis = await analyze_conversation_context(
                    req.session_id,
                    full_messages,
                    clean_text,
                    req.memories,
                    llm_client=self._llm if self._enable_llm_analysis else None,
                    timeout_seconds=8.0,
                    reference_time=req.client_time,
                )
                # 第二道保险：若开启内联九维分析且校验出明确正向自杀意念，同样硬拦截熔断
                suic = analysis.nine_dimensions.get("suicidal_ideation") or {}
                if suic.get("status") == "measured" and isinstance(suic.get("value"), (int, float)) and suic["value"] > 0:
                    suic_bundle = build_turn_state_snapshot(req, analysis, safety)
                    emitted_text = True
                    yield WF1TextDeltaEvent(request_id=req.request_id, text=SUICIDE_INTERCEPT_TEXT)
                    yield WF1ResponseMetaEvent(
                        request_id=req.request_id,
                        session_id=req.session_id,
                        expression="empathetic",
                        action_card_id=None,
                        action_card_code=None,
                        emotion_tag="high_risk",
                        risk_level="high",
                        safety_intercepted=True,
                        tcm_guidance=[],
                        side_effects=[],
                        state_snapshot=suic_bundle.snapshot_dict if suic_bundle else None,
                        conflict_policy="crisis_circuit_breaker",
                    )
                    return

            # 2.5 调用 A 侧六维证据融合内核（0ms 无状态快照 + 多源冲突判定 + 体征极值安全阀）
            snapshot_bundle = build_turn_state_snapshot(req, analysis, safety)
            if snapshot_bundle is not None and snapshot_bundle.is_physio_critical:
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=MEDICAL_INTERCEPT_TEXT)
                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    expression="empathetic",
                    action_card_id=None,
                    action_card_code=None,
                    emotion_tag="high_risk",
                    risk_level="high",
                    safety_intercepted=True,
                    tcm_guidance=[],
                    side_effects=[],
                    state_snapshot=snapshot_bundle.snapshot_dict,
                    conflict_policy="crisis_circuit_breaker",
                )
                return

            risk_rank = {"low": 0, "medium": 1, "high": 2}
            effective_risk = safety.risk_level
            if snapshot_bundle is not None and risk_rank[snapshot_bundle.risk_level_legacy] > risk_rank[effective_risk]:
                effective_risk = snapshot_bundle.risk_level_legacy

            # 直接读数必须来自当轮设备遥测，避免模型复述对话里的旧数值。
            if (
                req.channel == "device"
                and _PULSE_READING_QUESTION.search(clean_text)
                and not _PULSE_QUESTION_OTHER_INTENT.search(clean_text)
            ):
                bpm = req.device_context.heart_rate_bpm if req.device_context else None
                if bpm is not None and bpm > 0:
                    reply = f"设备刚测到的心率是每分钟 {bpm} 次。"
                else:
                    reply = "设备目前没有有效心率读数。把手指轻放在探脉窗上，等读数稳定再问我吧。"
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=reply)
                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    risk_level=effective_risk,
                    state_snapshot=snapshot_bundle.snapshot_dict if snapshot_bundle else None,
                    conflict_policy=snapshot_bundle.conflict_policy if snapshot_bundle else None,
                )
                return

            # 清楚的相对时间约定按服务端当前时间计算，避免模型沿用历史时间。
            if req.channel == "device" and not req.is_guest and (reminder := _relative_device_reminder(clean_text)):
                reply, effect = reminder
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=reply)
                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    risk_level=effective_risk,
                    side_effects=[effect],
                    state_snapshot=snapshot_bundle.snapshot_dict if snapshot_bundle else None,
                    conflict_policy=snapshot_bundle.conflict_policy if snapshot_bundle else None,
                )
                return

            # 3A. 真实大模型流式分支（带多模态视觉路由 + 三段式协议实时拆包）
            if self._llm.is_configured:
                ignore_foods = [] if req.is_guest or not req.config else req.config.ignore_foods
                candidate_card = None if req.is_guest else match_action_card(clean_text, ignore_foods=ignore_foods)
                llm_messages, has_images = self._compose_llm_messages(
                    req, analysis, candidate_card, snapshot_bundle=snapshot_bundle
                )

                parser = ThreePartStreamParser(valid_action_codes=get_valid_action_codes())
                reply_chunks: list[str] = []
                hint_emitted = False

                def resolve_effective_expression() -> tuple[str, str]:
                    expr = parser.result.expression
                    emo = parser.result.emotion_tag
                    fb_expr, fb_emo = _infer_expression_from_user_text(clean_text)
                    # 获奖称赞优先升级为 encourage（竖大拇指）
                    if any(k in clean_text for k in _AWARD_KEYWORDS) and not any(k in clean_text for k in _SAD_KEYWORDS):
                        return "encourage", (emo if emo != "calm" else "happy")
                    if not parser.header_parsed or expr == "calm":
                        if fb_expr != "calm":
                            return fb_expr, fb_emo
                    return expr, emo

                def build_speech_hint() -> WF1ExpressionHintEvent:
                    eff_expr, eff_emo = resolve_effective_expression()
                    parser.result.expression = eff_expr  # type: ignore[assignment]
                    parser.result.emotion_tag = eff_emo
                    can_switch = (
                        req.channel == "device" and not req.is_guest and clean_text
                        and req.trigger_source in {"chat", "voice_companion", "reminder_reply"}
                        and not (req.device_context and req.device_context.voice_switched_to)
                    )
                    return WF1ExpressionHintEvent(
                        request_id=req.request_id,
                        expression=eff_expr,  # type: ignore[arg-type]
                        emotion_tag=eff_emo,
                        switch_voice=parser.result.switch_voice if can_switch else "keep",
                    )

                is_hw_channel = req.channel == "device" or _is_hardware_oral_channel(req)
                effective_max_tokens = 380 if is_hw_channel else 900
                async for raw_delta, _actual_model in self._llm.stream_chat(
                    llm_messages,
                    temperature=0.70,
                    max_tokens=effective_max_tokens,
                    first_token_timeout=WF1_FIRST_TOKEN_TIMEOUT_SECONDS,
                    total_timeout=WF1_TOTAL_TIMEOUT_SECONDS,
                    require_vision=has_images,
                ):
                    spoken_list = parser.feed(raw_delta)
                    if parser.header_done and not hint_emitted:
                        hint_emitted = True
                        yield build_speech_hint()
                    for spoken in spoken_list:
                        emitted_text = True
                        reply_chunks.append(spoken)
                        yield WF1TextDeltaEvent(request_id=req.request_id, text=spoken)

                for tail in parser.finalize():
                    if not hint_emitted:
                        hint_emitted = True
                        yield build_speech_hint()
                    emitted_text = True
                    reply_chunks.append(tail)
                    yield WF1TextDeltaEvent(request_id=req.request_id, text=tail)

                if not emitted_text:
                    raise LLMError("invalid_output", "流式回复解析后正文为空", retryable=True)

                parsed = parser.result
                if (
                    parsed.control_cmd is not None
                    and req.device_context is not None
                    and req.device_context.online
                ):
                    yield WF1ControlCmdEvent(
                        request_id=req.request_id,
                        command_type=parsed.control_cmd.command_type,
                        payload=parsed.control_cmd.payload,
                        ttl_seconds=parsed.control_cmd.ttl_seconds,
                        priority=parsed.control_cmd.priority,  # type: ignore[arg-type]
                    )

                # 第 5/10/15 轮 fixed_5 长期记忆抽取彻底后台异步化（补入当轮最新 assistant 回复后判定满 5 对，自行开启独立 AsyncSessionLocal，0ms 阻塞尾包）
                full_reply_text = "".join(reply_chunks)
                if not req.is_guest and not any(
                    getattr(fx, "type", None) == "rename_wake_word" for fx in parsed.side_effects
                ):
                    fallback_wake = detect_oral_wake_word_rename(clean_text, full_reply_text)
                    if fallback_wake:
                        parsed.side_effects.append(RenameWakeWordEffect(wake_word=fallback_wake))
                        logger.info(
                            "WF1 云端确定性补齐口头改唤醒词 side_effect：session_id=%s wake_word=%s",
                            req.session_id,
                            fallback_wake,
                        )
                completed_messages = list(full_messages) + [
                    HistoryMessage(role="assistant", content=full_reply_text)
                ]
                self._spawn_background_fixed5(req, completed_messages, analysis)
                tcm_guidance = extract_tcm_guidance(
                    full_reply_text,
                    user_text=clean_text,
                    ignore_foods=ignore_foods,
                    safety_intercepted=False,
                    recommended_action_card_code=parsed.action_card_code,
                )

                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    expression=parsed.expression,
                    action_card_id=None,
                    action_card_code=parsed.action_card_code,
                    emotion_tag=parsed.emotion_tag,
                    risk_level=effective_risk,
                    safety_intercepted=False,
                    degraded=False,
                    memory_updates=[],
                    tcm_guidance=tcm_guidance,
                    side_effects=parsed.side_effects,
                    state_snapshot=snapshot_bundle.snapshot_dict if snapshot_bundle else None,
                    conflict_policy=snapshot_bundle.conflict_policy if snapshot_bundle else None,
                )
                return

            # 3B. 离线内核模式（未配置 API Key 时无缝支持本地联调与测试）
            chunks, expression, emotion_tag, action_card_code = self._build_mock_chunks(req)
            # 若 A 侧多源冲突检出“只发问不裁决”，离线模式同样遵循温和澄清提问
            if (
                not req.is_guest
                and snapshot_bundle is not None
                and snapshot_bundle.conflict_policy == "ask_only_no_verdict"
                and snapshot_bundle.suggested_questions
            ):
                chunks = [snapshot_bundle.suggested_questions[0]]
                expression = "empathetic"
                emotion_tag = "uncertain"
                action_card_code = None
            offline_effects = [] if req.is_guest else self._build_offline_side_effects(req, clean_text)
            ignore_foods = [] if req.is_guest or not req.config else req.config.ignore_foods

            if req.device_context and req.device_context.online and req.channel == "device":
                yield WF1ControlCmdEvent(
                    request_id=req.request_id,
                    command_type="command.display",
                    payload={"state": expression, "text": "我在听"},
                    ttl_seconds=30,
                )

            offline_reply_chunks: list[str] = []
            if req.trigger_source == "voice_companion":
                yield WF1ExpressionHintEvent(
                    request_id=req.request_id,
                    expression=expression,  # type: ignore[arg-type]
                    emotion_tag=emotion_tag,
                )
            async for chunk in self._iter_text_chunks(chunks):
                emitted_text = True
                offline_reply_chunks.append(chunk)
                yield WF1TextDeltaEvent(request_id=req.request_id, text=chunk)

            tcm_guidance = extract_tcm_guidance(
                "".join(offline_reply_chunks),
                user_text=clean_text,
                ignore_foods=ignore_foods,
                safety_intercepted=False,
                recommended_action_card_code=action_card_code,
            )

            yield WF1ResponseMetaEvent(
                request_id=req.request_id,
                session_id=req.session_id,
                expression=expression,  # type: ignore[arg-type]
                action_card_id=None,
                action_card_code=action_card_code,
                emotion_tag=emotion_tag,
                risk_level=effective_risk,
                safety_intercepted=False,
                degraded=False,
                memory_updates=[],
                tcm_guidance=tcm_guidance,
                side_effects=offline_effects,
                state_snapshot=snapshot_bundle.snapshot_dict if snapshot_bundle else None,
                conflict_policy=snapshot_bundle.conflict_policy if snapshot_bundle else None,
            )
        except Exception as exc:
            err_code: WorkflowErrorCode = (
                exc.code  # type: ignore[assignment]
                if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                else "llm_failed"
            )
            if not emitted_text:
                yield WF1TextDeltaEvent(request_id=req.request_id, text=FALLBACK_REPLY_TEXT)
                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    expression="calm",
                    action_card_id=None,
                    action_card_code=None,
                    emotion_tag="calm",
                    risk_level="low",
                    degraded=True,
                    error_code=err_code,
                    tcm_guidance=[],
                    side_effects=[],
                )
            else:
                yield WF1ErrorEvent(
                    request_id=req.request_id,
                    code=err_code,
                    message="工作流中途中断，未完成生成",
                    retryable=False,
                    partial=True,
                )


conversation_workflow = ConversationWorkflow()
