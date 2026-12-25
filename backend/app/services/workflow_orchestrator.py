"""A 侧工作流编排：把 B 的 WF1 流式事件映射为既有 SSE 事件。

B 侧 ``ConversationWorkflow.stream(WF1Input)`` 是唯一正式入口（100% 无状态）：
- ``meta`` 仅用于 A 侧链路追踪，不下发给客户端；
- ``text_delta`` / ``control_cmd`` / ``response_meta`` / ``error`` 原样转成
  ``{"event": ..., "data": ...}`` 交给 ``messages.py`` 做 SSE 与设备网关分发；
- 入参构造严格按 ``contract-v1``，不向 B 传未声明字段；
- 构造或流式过程中的异常在此兜底，保证 messages.py 的 SSE 序列完整。
"""

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.models.base import ConversationSession
from app.workflows import ConversationWorkflow, MemoryEdgeItem, MemoryItem, WF1Input

logger = logging.getLogger(__name__)

FALLBACK_TEXT = "我这会儿有点卡住，先陪你缓一缓。"

_MEMORY_ADAPTER = TypeAdapter(MemoryItem)
_MEMORY_EDGE_ADAPTER = TypeAdapter(MemoryEdgeItem)


class WorkflowOrchestrator:
    """把 B 的工作流流式输出映射为既有 SSE 事件字典。"""

    def __init__(self, workflow: ConversationWorkflow | None = None) -> None:
        self._workflow = workflow or ConversationWorkflow()

    @staticmethod
    def _degraded_meta() -> dict[str, Any]:
        return {
            "expression": "calm",
            "action_card_id": None,
            "action_card_code": None,
            "emotion_tag": "calm",
            "risk_level": "low",
            "safety_intercepted": False,
            "degraded": True,
            "error_code": "llm_failed",
            "side_effects": [],
        }

    @staticmethod
    def _safe_memories(items: list[dict[str, Any]] | None) -> list[MemoryItem]:
        """逐条校验长期记忆，脏数据跳过而不是拖垮整轮对话。"""
        memories: list[MemoryItem] = []
        for item in items or []:
            try:
                memories.append(_MEMORY_ADAPTER.validate_python(item))
            except ValidationError:
                logger.warning("跳过无法通过契约校验的长期记忆：%s", item)
        return memories

    @staticmethod
    def _safe_memory_edges(items: list[dict[str, Any]] | None) -> list[MemoryEdgeItem]:
        edges: list[MemoryEdgeItem] = []
        for item in items or []:
            try:
                edges.append(_MEMORY_EDGE_ADAPTER.validate_python(item))
            except ValidationError:
                logger.warning("跳过无法通过契约校验的记忆关系边：%s", item)
        return edges

    @staticmethod
    def _multimodal_from_attachments(
        attachments: list[dict[str, Any]] | None,
    ) -> dict[str, Any] | None:
        """把 A 侧通用附件映射为 WF1 多模态入参（仅取图片 URL 与高清标记）。"""
        if not attachments:
            return None

        image_urls: list[str] = []
        is_hd_capture = False
        for item in attachments:
            if not isinstance(item, dict):
                continue
            url = item.get("url") or item.get("image_url")
            mime = str(
                item.get("mime_type") or item.get("content_type") or item.get("type") or ""
            )
            if isinstance(url, str) and url.strip() and ("image" in mime or not mime):
                image_urls.append(url.strip())
            if bool(item.get("is_hd_capture")) or mime == "hd_capture":
                is_hd_capture = True

        if not image_urls and not is_hd_capture:
            return None
        return {"image_urls": image_urls, "is_hd_capture": is_hd_capture}

    async def classify_scene(self, text, images, hints, sample):
        return await self._workflow.classify_scene(text, images, hints, sample)

    async def stream_reply(
        self,
        session: ConversationSession,
        user_text: str,
        history: list[dict[str, Any]] | None = None,
        *,
        request_id: str | None = None,
        user_id: str | None = None,
        channel: str | None = None,
        is_guest: bool = False,
        trigger_source: str | None = None,
        memories: list[dict[str, Any]] | None = None,
        memory_edges: list[dict[str, Any]] | None = None,
        config: dict[str, Any] | None = None,
        device_context: dict[str, Any] | None = None,
        star_context: dict[str, Any] | None = None,
        portrait_summary: dict[str, Any] | None = None,
        multimodal: dict[str, Any] | None = None,
        speaker_context: dict[str, Any] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        client_time: datetime | None = None,
        event_scene=None,
        health_context: dict[str, Any] | None = None,
        feedback_history: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """产出 ``{"event": ..., "data": ...}``，事件名与 B 契约保持一致。"""
        resolved_channel = channel or getattr(session, "source", "app")
        if resolved_channel not in {"app", "device"}:
            resolved_channel = "app"

        emitted_text = False
        try:
            req = WF1Input(
                request_id=request_id or str(uuid.uuid4()),
                user_id=user_id or session.user_id,
                session_id=session.id,
                message=user_text or "",
                channel=resolved_channel,
                is_guest=bool(is_guest),
                trigger_source=trigger_source or "chat",
                history=history or [],
                memories=self._safe_memories(memories),
                memory_edges=self._safe_memory_edges(memory_edges),
                config=config,
                device_context=device_context,
                star_context=star_context,
                portrait_summary=portrait_summary,
                multimodal=multimodal
                or self._multimodal_from_attachments(attachments),
                speaker_context=speaker_context,
                client_time=client_time or datetime.now(timezone.utc),
                event_scene=event_scene,
                health_context=health_context or {},
                feedback_history=feedback_history or [],
            )

            async for event in self._workflow.stream(req):
                item = event.to_sse_item()
                if item["event"] == "text_delta" and (item.get("data") or {}).get("text"):
                    emitted_text = True
                yield item
        except Exception:
            logger.exception(
                "WF1 流式生成失败，使用兜底回复：session_id=%s",
                getattr(session, "id", None),
            )
            if not emitted_text:
                yield {"event": "text_delta", "data": {"text": FALLBACK_TEXT}}
                yield {"event": "response_meta", "data": self._degraded_meta()}
            else:
                yield {
                    "event": "error",
                    "data": {
                        "code": "llm_failed",
                        "message": "工作流中途中断，未完成生成",
                        "retryable": False,
                        "partial": True,
                    },
                }


orchestrator = WorkflowOrchestrator()
