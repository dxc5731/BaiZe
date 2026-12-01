"""P0-3 工作流编排骨架（WF1 最小对接）。

评估结论：B 侧公开入口 ``ConversationWorkflow.generate(user_text, history)`` 存在，
为非流式生成，可包装为单个 ``text_delta``。本轮只做最小骨架，不猜契约：

- 不向 B 传入未声明的字段（画像 / 配置 / 设备上下文暂不传，记录为后续缺口）；
- 事件名与 messages.py 现有 SSE 完全一致；
- 生成异常时给出兜底文本，保证 SSE 序列完整。
"""

import logging
from collections.abc import AsyncIterator
from typing import Any

from app.models.base import ConversationSession
from app.workflows.conversation_workflow import ConversationWorkflow

logger = logging.getLogger(__name__)

FALLBACK_TEXT = "我这会儿有点卡住，先陪你缓一缓。"


class WorkflowOrchestrator:
    """把 B 的工作流输出映射为既有 SSE 事件。"""

    def __init__(self, workflow: ConversationWorkflow | None = None) -> None:
        self._workflow = workflow or ConversationWorkflow()

    async def stream_reply(
        self,
        session: ConversationSession,
        user_text: str,
        history: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """产出 ``{"event": ..., "data": ...}``。

        B 当前只有非流式 ``generate``，因此整段回复作为单个 ``text_delta`` 下发，
        不伪造多段流。
        """
        try:
            reply = await self._workflow.generate(user_text, history or [])
            text = (reply.text or "").strip() or FALLBACK_TEXT
            emotion = (reply.emotion or "calm").strip() or "calm"
            yield {"event": "text_delta", "data": {"text": text}}
            yield {
                "event": "response_meta",
                "data": {"expression": emotion, "action_card_id": None},
            }
        except Exception:
            logger.exception(
                "WF1 生成失败，使用兜底回复：session_id=%s",
                getattr(session, "id", None),
            )
            yield {"event": "text_delta", "data": {"text": FALLBACK_TEXT}}
            yield {
                "event": "response_meta",
                "data": {"expression": "calm", "action_card_id": None},
            }


orchestrator = WorkflowOrchestrator()
