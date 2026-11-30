import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.security import create_access_token
from app.models.base import ConversationSession, Message, User
from app.schemas.message import MessageOut, SendMessageRequest
from app.workflows.conversation_workflow import ConversationWorkflow

router = APIRouter()

MOCK_REPLY_TEMPLATE = "我听到了：{content}。这些感觉很真实，你想再跟我说说看吗？"


def sse_event(event: str, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


@router.post("/{session_id}/messages")
async def send_message(
    session_id: str,
    payload: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    if session.status != "active_draft":
        raise HTTPException(status_code=400, detail="会话已结束，请新建会话")

    # 保存用户消息
    user_message = Message(
        session_id=session_id,
        user_id=current_user.id,
        role="user",
        content=payload.content,
    )
    db.add(user_message)
    await db.commit()
    await db.refresh(user_message)

    # 生成 Mock 回复（后续接入 AI 工作流）
    workflow = ConversationWorkflow()
    reply_text = workflow.mock_reply(payload.content)

    # 先保存助手消息，再按分段流式返回
    assistant_message = Message(
        session_id=session_id,
        user_id=current_user.id,
        role="assistant",
        content=reply_text,
    )
    db.add(assistant_message)
    await db.commit()
    await db.refresh(assistant_message)

    chunks = [reply_text[i : i + 6] for i in range(0, len(reply_text), 6)] or [""]

    async def event_stream():
        yield sse_event("message_start", {"message_id": assistant_message.id})
        for chunk in chunks:
            yield sse_event("text_delta", {"text": chunk})
            await asyncio.sleep(0.04)
        yield sse_event("message_end", {"message_id": assistant_message.id})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/{session_id}/messages", response_model=list[MessageOut])
async def get_messages(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    result = await db.execute(
        select(Message).where(Message.session_id == session_id).order_by(Message.created_at.asc())
    )
    messages = result.scalars().all()
    return [MessageOut.model_validate(m) for m in messages]
