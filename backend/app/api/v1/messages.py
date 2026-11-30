import asyncio
import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.security import create_access_token
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import ConversationSession, Message, User
from app.schemas.common import ApiResponse
from app.schemas.message import MessageOut, SendMessageRequest
from app.workflows.conversation_workflow import ConversationWorkflow

router = APIRouter()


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

    # 先预留助手消息 id，再按分段流式返回；全文生成后再落库，避免首字卡顿。
    assistant_id = str(uuid.uuid4())
    chunks = [reply_text[i : i + 6] for i in range(0, len(reply_text), 6)] or [""]

    async def event_stream():
        full_chunks: list[str] = []
        yield sse_event("message_start", {"assistant_message_id": assistant_id})
        for chunk in chunks:
            full_chunks.append(chunk)
            yield sse_event("text_delta", {"text": chunk})
            await asyncio.sleep(0.04)

        final_text = "".join(full_chunks)

        # 等到全部内容推送完毕后，再落助手消息（生产环境替换为真实 LLM 流式边收边落库）
        async with AsyncSessionLocal() as session_db:
            assistant_message = Message(
                id=assistant_id,
                session_id=session_id,
                user_id=current_user.id,
                role="assistant",
                content=final_text,
            )
            session_db.add(assistant_message)
            await session_db.commit()
            await session_db.refresh(assistant_message)

        yield sse_event("response_meta", {"expression": "calm", "action_card_id": None})
        yield sse_event("message_end", {"assistant_message_id": assistant_id})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/{session_id}/messages", response_model=ApiResponse[list[MessageOut]])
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
    return ApiResponse(data=[MessageOut.model_validate(m) for m in messages])
