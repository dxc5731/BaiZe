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
from app.workflows.memory_timeline import TimelineRetrievalResult, retrieve_memory_timelines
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
from app.workflows.visual_context_workflow import extract_scene, health_prompt
from app.workflows.health_voice import VOICE_RULES, speakable, spoken_health_reply

FALLBACK_REPLY_TEXT = "我这会儿有点卡住，先陪你慢慢缓一缓，等一下再接着聊好吗？"
_CN_TZ = timezone(timedelta(hours=8))

# 离线模式口头改名 / 口头提醒提取正则（用于零 Key 联调完整覆盖全部 5 类 side_effects）
_RENAME_RE = re.compile(
    r"(?:以后|今后)?(?:我)?(?:叫你|喊你|称呼你)[“\"「]?([\u4e00-\u9fffA-Za-z0-9]{1,8}?)[”\"」]?(?:吧|哦|呀|啊|好不好|好吗|行吗|行不行|你就|[，。！？,.]|$)"
)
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
        if not text:
            return "我在的，慢慢说，不着急。"
        return f"我听到了：{text}。这些感觉很真实，你想再跟我说说看吗？"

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

        rename_m = _RENAME_RE.search(text)
        if rename_m:
            new_name = rename_m.group(1).strip()
            if new_name and new_name not in {"你", "我", "他", "她"}:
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

    @staticmethod
    def _effective_speaker_role(req: WF1Input) -> str:
        """统一解析说话人身份：guest | uncertain | owner | unknown。"""
        if req.is_guest:
            return "guest"
        if req.speaker_context is not None and req.speaker_context.role in {"owner", "uncertain", "guest"}:
            return req.speaker_context.role
        return "unknown"

    @classmethod
    def _is_privacy_isolated(cls, req: WF1Input) -> bool:
        """陌生访客或声纹灰区待确认时，强制执行隐私读写硬隔离。"""
        return cls._effective_speaker_role(req) in {"guest", "uncertain"}

    async def classify_scene(self, text, images, hints, sample):
        return await extract_scene(self._llm, text, images, hints, sample)

    def _build_mock_chunks(self, req: WF1Input) -> tuple[list[str], str, str, str | None]:
        """离线模式回复生成（覆盖 5 大情境、声纹身份隔离并结合 12 张中医动作卡匹配）。"""
        text = (req.message or "").strip()
        speaker_role = self._effective_speaker_role(req)
        if speaker_role == "guest":
            return (
                ["你好呀新朋友，我是白泽。", "今天很高兴认识你！不用拘束，我们可以聊点轻松的话题～"],
                "happy",
                "calm",
                None,
            )
        if speaker_role == "uncertain":
            owner_call = (req.speaker_context.display_name if req.speaker_context and req.speaker_context.display_name else "主人")
            return (
                [
                    "我听到你的声音啦，不过刚才声音稍微有点远或和平常不太一样。",
                    f"先确认一下，请问是{owner_call}本人吗？",
                ],
                "calm",
                "calm",
                None,
            )

        health_reply = spoken_health_reply(req)
        if health_reply:
            return re.split(r"(?<=[。！？])", health_reply), "empathetic", "calm", None
        if req.trigger_source == "silent_comfort" and not text:
            return (
                ["我在呢，不用急着开口。", "先慢慢呼一口气，我安静陪着你。"],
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
        ignore_foods = req.config.ignore_foods if req.config else []
        matched = match_action_card(text, ignore_foods=ignore_foods, feedback_history=req.feedback_history)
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
        timeline_result: TimelineRetrievalResult | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        """组装 LLM 对话消息，返回 ``(messages, has_images)``。"""
        system_base = load_prompt("wf1_baize_system_zh_v1.txt")
        solar_term = get_solar_term(req.client_time)

        speaker_role = self._effective_speaker_role(req)
        privacy_isolated = self._is_privacy_isolated(req)
        context_lines = [
            f"【当前通道与情境】channel={req.channel}, is_guest={req.is_guest}, speaker_role={speaker_role}, trigger_source={req.trigger_source}, 节气={solar_term}",
        ]
        if req.trigger_source == "home_voice" or req.health_context.get("facts"):
            context_lines.append(VOICE_RULES)
        elif req.trigger_source == "voice_companion":
            context_lines.append(
                "【语音伴聊模式】用户正通过实时语音与白泽面对面聊天：回复严格控制在 25~65 字（1~3 句自然口语），"
                "直觉共情、像贴身小灵兽说话，并在首行 [META] 精准匹配 expression（获奖/取得好成绩值得称赞或需要打气鼓励用 encourage、普通开心用 happy、难过用 sad、共情安慰用 empathetic）。"
            )
        if req.client_time:
            context_lines.append(f"【当前客户端时间】{req.client_time.isoformat()}")

        # 第二道防串人锁：Prompt 显式说话人身份卡
        if speaker_role == "guest":
            context_lines.append(
                "【说话人声纹未匹配·陌生访客硬隔离】当前说话人不是账号主人，而是来访的新朋友/陌生访客。"
                "请礼貌热情地以白泽身份交流，切勿把对方当成主人称呼；严禁透露或猜测任何主人的姓名、记忆、星辰、画像、日程或忌口。"
            )
        elif speaker_role == "uncertain":
            owner_call = (
                req.speaker_context.display_name
                if req.speaker_context and req.speaker_context.display_name
                else "主人"
            )
            sim_pct = (
                f"{int(round(req.speaker_context.confidence * 100))}%"
                if req.speaker_context and req.speaker_context.confidence is not None
                else "待确认"
            )
            context_lines.append(
                f"【说话人声纹灰区·隐私保护核实】当前声音与主人声纹处于边界区间（相似度={sim_pct}），暂未完全确认为{owner_call}本人。"
                f"严禁透露任何主人的私密记忆、健康档案、星辰或个人习惯；请先自然友好地回应对方这句话，并在句尾温和轻声确认一句对方是否是{owner_call}本人。"
            )
        else:
            if speaker_role == "owner" and req.speaker_context is not None:
                owner_call = req.speaker_context.display_name or "主人"
                sim_pct = (
                    f"{int(round(req.speaker_context.confidence * 100))}%"
                    if req.speaker_context.confidence is not None
                    else "已核验"
                )
                context_lines.append(
                    f"【说话人声纹已核验·主人本人】已确认当前对话对象为主人「{owner_call}」（声纹相似度={sim_pct}），"
                    "可自然亲切称呼对方并正常结合主人长期记忆与偏好陪伴回应。"
                )
            if req.config:
                context_lines.append(
                    f"【个性化设置】人设={req.config.personality_tone or 'gentle'}, "
                    f"感性共情比例={req.config.empathy_ratio if req.config.empathy_ratio is not None else 70}%, "
                    f"唤醒词={req.config.wake_word or '白泽'}, "
                    f"饮食忌口={req.config.ignore_foods}, 敏感雷区={req.config.sensitive_topics}"
                )
            if req.star_context:
                context_lines.append(
                    f"【引星续谈上下文】标题={req.star_context.title}，摘要={req.star_context.summary}"
                )
            if req.portrait_summary and isinstance(req.portrait_summary, dict):
                portrait_parts: list[str] = []
                primary = str(req.portrait_summary.get("primary_tendency") or "").strip()
                if primary:
                    portrait_parts.append(f"倾向={primary}")
                mood_note = str(req.portrait_summary.get("mood_summary") or "").strip()
                if mood_note:
                    portrait_parts.append(f"近期心境={mood_note[:40]}")
                stressors = [
                    str(s).strip()
                    for s in (req.portrait_summary.get("stressors") or [])[:3]
                    if str(s).strip()
                ]
                if stressors:
                    portrait_parts.append(f"主要压力源={'、'.join(stressors)}")
                rhythm_note = str(req.portrait_summary.get("rhythm_note") or "").strip()
                if rhythm_note:
                    portrait_parts.append(f"节律={rhythm_note[:24]}")
                if portrait_parts:
                    context_lines.append(
                        "【用户身心画像参考（日常养生倾向，非临床诊断）】" + "；".join(portrait_parts)[:120]
                    )
            scene_prompt = health_prompt(req.event_scene, req.health_context)
            if scene_prompt:
                context_lines.append(scene_prompt)
            if req.device_context:
                env_parts = []
                if req.device_context.temperature_c is not None:
                    env_parts.append(f"温度={req.device_context.temperature_c}℃")
                if req.device_context.humidity_pct is not None:
                    env_parts.append(f"湿度={req.device_context.humidity_pct}%")
                if req.device_context.heart_rate_bpm is not None and not req.health_context.get("personal_hr_rest"):
                    env_parts.append(f"心率={req.device_context.heart_rate_bpm}BPM")
                if env_parts:
                    context_lines.append("【桌面微环境与生理快照】" + "，".join(env_parts))
            if req.multimodal:
                if req.multimodal.paralinguistic_tag:
                    context_lines.append(f"【副语言线索】{req.multimodal.paralinguistic_tag}")
                if req.multimodal.is_hd_capture:
                    context_lines.append(
                        "【情境 D · 高清定格图回传】用户刚回传高清画面，请结合画面细节给出温和日常观察与取穴/起居参考，绝不做医学诊断。"
                    )
            if timeline_result is not None and timeline_result.prompt_block:
                context_lines.append(timeline_result.prompt_block)
            if analysis:
                if timeline_result is None and analysis.relevant_memories:
                    mem_text = "；".join(f"[{m.type}]{m.content}" for m in analysis.relevant_memories)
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
                    f"【候选动作卡（仅合适时推荐，填入 action_card_code）】"
                    f"code={candidate_card['code']}，适用={candidate_card.get('state_label')}，"
                    f"做法={candidate_card.get('method')}，禁忌={candidate_card.get('contraindication')}"
                )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_base + "\n\n" + "\n".join(context_lines)}
        ]

        history_window = [] if privacy_isolated else req.history[-12:]
        for item in history_window:
            if item.role == "assistant" and not item.content.lstrip().startswith("[META]"):
                # 历史助手消息落库时已剥离 [META]，回灌上下文时补回微标签示例，防止多轮后大模型忘记输出 [META]
                hist_emo = item.emotion_tag or "calm"
                hist_expr = _emotion_tag_to_expression(hist_emo)
                meta_prefix = json.dumps(
                    {"expression": hist_expr, "emotion_tag": hist_emo, "action_card_code": None},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                messages.append({"role": "assistant", "content": f"[META] {meta_prefix}\n{item.content}"})
            else:
                messages.append({"role": item.role, "content": item.content})

        user_content = (req.message or "").strip() or "（用户安静地轻抚了屏幕，没有说话）"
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
        if self._is_privacy_isolated(req) or not self._llm.is_configured:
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

    async def stream(self, req: WF1Input) -> AsyncIterator[WF1Event]:
        """正式流式入口（严格遵守 ``contract-v1`` 与 ``sse-events.md`` 互斥约束）。"""
        emitted_text = False
        snapshot_bundle = None
        yield WF1MetaEvent(
            request_id=req.request_id,
            session_id=req.session_id,
            model=self.model_name,
        )

        try:
            clean_text = (req.message or "").strip()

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
                    side_effects=[],
                    state_snapshot=crit_bundle.snapshot_dict if crit_bundle else None,
                    conflict_policy=crit_bundle.conflict_policy if crit_bundle else "crisis_circuit_breaker",
                )
                return

            # 2. 组装本轮完整消息列表（访客态或声纹待确认时强制隔离主人历史记忆与画像）
            privacy_isolated = self._is_privacy_isolated(req)
            full_messages = [] if privacy_isolated else list(req.history)

            health_query = req.health_context.get("overview") or any(word in clean_text for word in ("我的心率", "我的血氧", "我的体重", "我的睡眠", "我的体征", "最近身体"))
            if health_query and (req.is_guest or not req.health_context.get("facts")):
                yield WF1TextDeltaEvent(request_id=req.request_id, text="当前没有可引用的授权测量记录，暂时无法评估。可在佩戴稳定后重新采集。")
                yield WF1ResponseMetaEvent(request_id=req.request_id,session_id=req.session_id,expression="calm",emotion_tag="calm",risk_level="low",side_effects=[])
                return

            if clean_text:
                full_messages.append(HistoryMessage(role="user", content=clean_text))

            analysis: EmpathyContextAnalysis | None = None
            if not privacy_isolated:
                analysis = await analyze_conversation_context(
                    req.session_id,
                    full_messages,
                    clean_text,
                    req.memories,
                    llm_client=self._llm if self._enable_llm_analysis and not req.health_context.get("local_only") else None,
                    timeout_seconds=8.0,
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
                    side_effects=[],
                    state_snapshot=snapshot_bundle.snapshot_dict,
                    conflict_policy="crisis_circuit_breaker",
                )
                return

            risk_rank = {"low": 0, "medium": 1, "high": 2}
            effective_risk = safety.risk_level
            if snapshot_bundle is not None and risk_rank[snapshot_bundle.risk_level_legacy] > risk_rank[effective_risk]:
                effective_risk = snapshot_bundle.risk_level_legacy

            # 3A. 真实大模型流式分支（带多模态视觉路由 + 三段式协议实时拆包）
            # 隐私红线：若当前轮依赖 local_only 未授权出端生理事实（健康问询/场景事实），保持本地离线推理绝不外发；
            # 若仅是日常陪伴对话（不引用本地生理事实），剥离敏感生理字段后正常走云端 LLM 与 THEANINE 长期记忆。
            active_chat = req.trigger_source in {"home_voice", "voice_companion", "chat"}
            is_local_only = bool(req.health_context.get("local_only"))
            requires_local_health_grounding = is_local_only and bool(
                health_query
                or req.health_context.get("facts")
                or (req.event_scene is not None and req.event_scene.scene != "general_chat")
            )
            if self._llm.is_configured and not requires_local_health_grounding:
                cloud_req = req
                if is_local_only:
                    sanitized_device = (
                        req.device_context.model_copy(update={"heart_rate_bpm": None, "spo2_pct": None})
                        if req.device_context is not None
                        else None
                    )
                    cloud_req = req.model_copy(update={"health_context": {}, "device_context": sanitized_device})
                validate_speech = cloud_req.trigger_source == "home_voice" or (active_chat and bool(cloud_req.health_context.get("facts")))
                pending_speech = []
                ignore_foods = [] if privacy_isolated or not cloud_req.config else cloud_req.config.ignore_foods
                candidate_card = None if privacy_isolated else match_action_card(
                    clean_text, ignore_foods=ignore_foods, feedback_history=cloud_req.feedback_history
                )
                # Phase II（THEANINE）：毫秒级向量门控召回 + BFS 连通分量展开 + 确定性 ≤4 节点剪枝（0 额外在线 LLM 延迟）
                timeline_result: TimelineRetrievalResult | None = None
                if not privacy_isolated and cloud_req.memories:
                    query_for_mem = clean_text
                    if len(query_for_mem) <= 8:
                        prev_user = next((m.content for m in reversed(cloud_req.history) if m.role == "user" and m.content.strip()), "")
                        if prev_user:
                            query_for_mem = f"{prev_user} {query_for_mem}"
                    timeline_result = await asyncio.to_thread(
                        retrieve_memory_timelines, query_for_mem,
                        cloud_req.memories,
                        cloud_req.memory_edges,
                    )

                llm_messages, has_images = self._compose_llm_messages(
                    cloud_req,
                    analysis,
                    candidate_card,
                    snapshot_bundle=snapshot_bundle,
                    timeline_result=timeline_result,
                )

                parser = ThreePartStreamParser(valid_action_codes=get_valid_action_codes())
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

                async for raw_delta, _actual_model in self._llm.stream_chat(
                    llm_messages,
                    temperature=0.4,
                    max_tokens=1024,
                    first_token_timeout=WF1_FIRST_TOKEN_TIMEOUT_SECONDS,
                    total_timeout=WF1_TOTAL_TIMEOUT_SECONDS,
                    require_vision=has_images,
                ):
                    spoken_list = parser.feed(raw_delta)
                    if parser.header_done and not hint_emitted:
                        hint_emitted = True
                        eff_expr, eff_emo = resolve_effective_expression()
                        parser.result.expression = eff_expr  # type: ignore[assignment]
                        parser.result.emotion_tag = eff_emo
                        yield WF1ExpressionHintEvent(
                            request_id=req.request_id,
                            expression=eff_expr,  # type: ignore[arg-type]
                            emotion_tag=eff_emo,
                        )
                    for spoken in spoken_list:
                        if validate_speech:
                            pending_speech.append(spoken)
                            continue
                        emitted_text = True
                        yield WF1TextDeltaEvent(request_id=req.request_id, text=spoken)

                for tail in parser.finalize():
                    if not hint_emitted:
                        hint_emitted = True
                        eff_expr, eff_emo = resolve_effective_expression()
                        parser.result.expression = eff_expr  # type: ignore[assignment]
                        parser.result.emotion_tag = eff_emo
                        yield WF1ExpressionHintEvent(
                            request_id=req.request_id,
                            expression=eff_expr,  # type: ignore[arg-type]
                            emotion_tag=eff_emo,
                        )
                    if validate_speech:
                        pending_speech.append(tail)
                        continue
                    emitted_text = True
                    yield WF1TextDeltaEvent(request_id=req.request_id, text=tail)

                # Check the complete utterance before any split technical token reaches TTS.
                if validate_speech:
                    speech = "".join(pending_speech).strip()
                    if not speakable(speech):
                        raise LLMError("invalid_output", "语音正文未通过口语校验", retryable=False)
                    async for chunk in self._iter_text_chunks(re.split(r"(?<=[。！？])", speech)):
                        emitted_text = True
                        yield WF1TextDeltaEvent(request_id=req.request_id, text=chunk)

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

                # 长期记忆 Phase I 建图已彻底解耦至 A 侧后台异步任务（messages.py / sessions.py），主链路 0 阻塞
                effective_side_effects = [] if privacy_isolated else parsed.side_effects

                yield WF1ResponseMetaEvent(
                    request_id=req.request_id,
                    session_id=req.session_id,
                    expression=parsed.expression,
                    action_card_id=None,
                    action_card_code=None if privacy_isolated else parsed.action_card_code,
                    emotion_tag=parsed.emotion_tag,
                    risk_level=effective_risk,
                    safety_intercepted=False,
                    degraded=False,
                    memory_updates=[],
                    side_effects=effective_side_effects,
                    state_snapshot=snapshot_bundle.snapshot_dict if snapshot_bundle else None,
                    conflict_policy=snapshot_bundle.conflict_policy if snapshot_bundle else None,
                )
                return

            # 3B. 离线内核模式（未配置 API Key 时无缝支持本地联调与测试）
            chunks, expression, emotion_tag, action_card_code = self._build_mock_chunks(req)
            # 若 A 侧多源冲突检出“只发问不裁决”，离线模式同样遵循温和澄清提问
            if (
                not privacy_isolated
                and snapshot_bundle is not None
                and snapshot_bundle.conflict_policy == "ask_only_no_verdict"
                and snapshot_bundle.suggested_questions
            ):
                chunks = [snapshot_bundle.suggested_questions[0]]
                expression = "empathetic"
                emotion_tag = "uncertain"
                action_card_code = None
            offline_effects = [] if privacy_isolated else self._build_offline_side_effects(req, clean_text)

            if req.device_context and req.device_context.online and req.channel == "device":
                yield WF1ControlCmdEvent(
                    request_id=req.request_id,
                    command_type="command.display",
                    payload={"state": expression, "text": "我在听"},
                    ttl_seconds=30,
                )

            if req.trigger_source in {"voice_companion", "home_voice"}:
                yield WF1ExpressionHintEvent(
                    request_id=req.request_id,
                    expression=expression,  # type: ignore[arg-type]
                    emotion_tag=emotion_tag,
                )

            async for chunk in self._iter_text_chunks(chunks):
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=chunk)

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
                reply = spoken_health_reply(req) or FALLBACK_REPLY_TEXT
                if snapshot_bundle and snapshot_bundle.conflict_policy == "ask_only_no_verdict" and snapshot_bundle.suggested_questions:
                    reply = snapshot_bundle.suggested_questions[0]
                for sentence in re.findall(r"[^。！？]+[。！？]?",reply):
                    yield WF1TextDeltaEvent(request_id=req.request_id, text=sentence)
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
                    state_snapshot=snapshot_bundle.snapshot_dict if snapshot_bundle else None,
                    conflict_policy=snapshot_bundle.conflict_policy if snapshot_bundle else None,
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
