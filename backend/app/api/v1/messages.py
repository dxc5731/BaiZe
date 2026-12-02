import json
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import ConversationSession, Message, User
from app.schemas.common import ApiResponse
from app.schemas.message import MessageOut, SendMessageRequest
from app.services.workflow_orchestrator import orchestrator

router = APIRouter()


def sse_event(event: str, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def default_response_meta() -> dict[str, Any]:
    """response_meta 默认字段（契约加法）；返回新对象避免跨请求共享。"""
    return {
        "expression": "calm",
        "action_card_id": None,
        "action_card_code": None,
        "safety_intercepted": False,
        "degraded": False,
        "error_code": None,
        "side_effects": [],
    }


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

    # 取历史消息（不含本次输入），交给编排层作为上下文
    history_rows = await db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at.desc())
        .limit(20)
    )
    history = [
        {
            "role": message.role,
            "content": message.content,
            "created_at": message.created_at.isoformat() if message.created_at else None,
        }
        for message in reversed(history_rows.scalars().all())
    ]

    # 保存用户消息
    user_message = Message(
        session_id=session_id,
        user_id=current_user.id,
        role="user",
        content=payload.content,
    )
    db.add(user_message)
    # 写消息即刷新会话最后活动时间，供硬件孤儿会话巡检使用
    session.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user_message)

    # 先预留助手消息 id，再由编排层流式产出；全文生成后再落库，避免首字卡顿。
    assistant_id = str(uuid.uuid4())

    async def event_stream():
        full_chunks: list[str] = []
        response_meta: dict[str, Any] = default_response_meta()
        yield sse_event("message_start", {"assistant_message_id": assistant_id})

        async for item in orchestrator.stream_reply(session, payload.content, history):
            event = item.get("event")
            data = item.get("data") or {}
            if event == "text_delta":
                text = str(data.get("text") or "")
                if text:
                    full_chunks.append(text)
                yield sse_event("text_delta", data)
            elif event == "response_meta":
                # 先铺默认字段，再透传编排层返回的字段（只增不改）
                response_meta.update(data)
            else:
                yield sse_event(str(event), data)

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
            target_session = await session_db.get(ConversationSession, session_id)
            if target_session is not None:
                target_session.updated_at = datetime.now(timezone.utc)
            await session_db.commit()
            await session_db.refresh(assistant_message)

        yield sse_event("response_meta", response_meta)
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
