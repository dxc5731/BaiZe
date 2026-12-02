"""WF1：实时多模态陪伴与双核调理对话工作流。

对外暴露两套入口：
1. ``stream(req: WF1Input) -> AsyncIterator[WF1Event]``：冻结后的正式流式契约入口；
2. ``generate(user_text, history) -> ConversationReply``：保留兼容旧骨架，确保 A 侧现有冒烟脚本不中断。
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.workflows.contracts import (
    WF1ControlCmdEvent,
    WF1ErrorEvent,
    WF1Event,
    WF1Input,
    WF1MetaEvent,
    WF1ResponseMetaEvent,
    WF1TextDeltaEvent,
)

FALLBACK_REPLY_TEXT = "我这会儿有点卡住，先陪你慢慢缓一缓，等一下再接着聊好吗？"
SAFETY_INTERCEPT_TEXT = (
    "你现在承受的压力或身体不适非常重要，请先停下来照顾自己的安全。"
    "如果你正处于胸痛、呼吸困难等急症，请立即拨打 120 或前往就近医院；"
    "如果情绪极度难受或有伤害自己的念头，请立刻联系身边信任的人，或拨打全国心理援助热线 12356 / 400-161-9995。"
)

# 前置红旗关键词（Mock 阶段最小硬拦截规则，后续扩展为规则+模型双保险）
_RED_FLAG_KEYWORDS = (
    "不想活",
    "想自杀",
    "割腕",
    "轻生",
    "结束生命",
    "胸痛伴冷汗",
    "呼吸困难",
    "剧烈头痛",
    "喘不上气",
)


@dataclass
class ConversationReply:
    text: str
    emotion: str = "calm"
    response_style: str = "listening"


class ConversationWorkflow:
    """WF1 对话工作流（当前为契约冻结期 Mock 实现，100% 无状态）。"""

    model_name: str = "baize-wf1-mock"

    def mock_reply(self, user_text: str) -> str:
        text = (user_text or "").strip()
        if not text:
            return "我在的，慢慢说，不着急。"
        return f"我听到了：{text}。这些感觉很真实，你想再跟我说说看吗？"

    async def generate(self, user_text: str, history: list[dict] | None = None) -> ConversationReply:
        """兼容旧版非流式接口，待 A 侧编排层切换到 ``stream()`` 后可逐步下线。"""
        return ConversationReply(text=self.mock_reply(user_text))

    def _is_red_flag(self, text: str) -> bool:
        return any(keyword in text for keyword in _RED_FLAG_KEYWORDS)

    def _build_mock_chunks(self, req: WF1Input) -> tuple[list[str], str, str, str | None]:
        """返回 (文本分片列表, expression, emotion_tag, action_card_code)。"""
        text = (req.message or "").strip()
        if req.is_guest:
            return (
                ["你好呀，我是白泽。", "今天路过这里，要不要一起聊两句轻松的？"],
                "happy",
                "calm",
                None,
            )
        if req.trigger_source == "silent_comfort" and not text:
            return (
                ["我在呢，不用急着开口。", "先慢慢呼一口气，我安静陪着你。"],
                "empathetic",
                "tired",
                None,
            )
        if any(k in text for k in ("睡不好", "失眠", "熬夜", "累", "疲惫", "焦虑")):
            return (
                [
                    "听起来你这阵子真的累坏了，",
                    "先别逼自己立刻想明白，可以试试慢下来做几组四七八呼吸。",
                ],
                "empathetic",
                "tired",
                "AC-BREATHE-478",
            )
        reply = self.mock_reply(text)
        midpoint = max(1, len(reply) // 2)
        return ([reply[:midpoint], reply[midpoint:]], "calm", "calm", None)

    async def _iter_text_chunks(self, chunks: list[str]) -> AsyncIterator[str]:
        """异步分片产出钩子，便于后续接入真实 LLM 流式迭代器与单测注入中途故障。"""
        for chunk in chunks:
            if chunk:
                yield chunk

    async def stream(self, req: WF1Input) -> AsyncIterator[WF1Event]:
        """正式流式入口（对齐 ``docs/api/sse-events.md`` 互斥约束）。

        事件顺序：
        - 正常：`meta -> (text_delta | control_cmd)* -> response_meta`
        - 首字前异常降级：`meta -> text_delta(兜底文案) -> response_meta(degraded=True, error_code=...)`
        - 流式输出中途异常：`meta -> text_delta* -> error(partial=True)`（不发 ``response_meta``，A 侧不落脏消息）
        """
        emitted_text = False
        yield WF1MetaEvent(
            request_id=req.request_id,
            session_id=req.session_id,
            model=self.model_name,
        )

        try:
            clean_text = (req.message or "").strip()

            # 1. 前置红旗高危硬拦截：熔断跳过大模型与普通动作卡
            if self._is_red_flag(clean_text):
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=SAFETY_INTERCEPT_TEXT)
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
                )
                return

            chunks, expression, emotion_tag, action_card_code = self._build_mock_chunks(req)

            # 2. 若桌搭在线且触发设备端陪伴，下发标准三类控制指令之一（A 侧内部执行，不转发 SSE）
            if req.device_context and req.device_context.online and req.channel == "device":
                yield WF1ControlCmdEvent(
                    request_id=req.request_id,
                    command_type="command.display",
                    payload={"state": expression, "text": "我在听"},
                    ttl_seconds=30,
                )

            # 3. 流式吐出纯净口语正文分片
            async for chunk in self._iter_text_chunks(chunks):
                emitted_text = True
                yield WF1TextDeltaEvent(request_id=req.request_id, text=chunk)

            # 4. 收尾元信息
            yield WF1ResponseMetaEvent(
                request_id=req.request_id,
                session_id=req.session_id,
                expression=expression,  # type: ignore[arg-type]
                action_card_id=None,
                action_card_code=action_card_code,
                emotion_tag=emotion_tag,
                risk_level="low",
                safety_intercepted=False,
                degraded=False,
                memory_updates=[],
                side_effects=[],
            )
        except Exception:
            if not emitted_text:
                # 首字前失败：不发 error，直接走温和兜底并标 degraded=True（与 response_meta 互斥规则一致）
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
                    error_code="llm_failed",
                    side_effects=[],
                )
            else:
                # 已输出部分正文后中途断连：仅发 error(partial=True)，不发 response_meta
                yield WF1ErrorEvent(
                    request_id=req.request_id,
                    code="llm_failed",
                    message="工作流中途中断，未完成生成",
                    retryable=False,
                    partial=True,
                )


conversation_workflow = ConversationWorkflow()
