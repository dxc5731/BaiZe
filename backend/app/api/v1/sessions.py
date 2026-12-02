from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import ConversationSession, Star
from app.schemas.common import ApiResponse
from app.schemas.session import SessionCreate, SessionOut

router = APIRouter()


@router.post("/", response_model=ApiResponse[SessionOut])
async def create_session(payload: SessionCreate, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    existing = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.user_id == user.id,
            ConversationSession.status == "active_draft",
        )
    )
    if existing:
        return ApiResponse(data=SessionOut.model_validate(existing))
    session = ConversationSession(user_id=user.id, source=payload.source)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return ApiResponse(data=SessionOut.model_validate(session))


@router.get("/current", response_model=ApiResponse[SessionOut | None])
async def current_session(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    session = await db.scalar(
        select(ConversationSession).where(
            ConversationSession.user_id == user.id,
            ConversationSession.status == "active_draft",
        )
    )
    return ApiResponse(data=SessionOut.model_validate(session) if session else None)


@router.post("/{session_id}/close", response_model=ApiResponse[dict])
async def close_session(
    session_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(ConversationSession, session_id)
    if session is None or session.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    if session.status == "closed":
        # 已是闭合态：不重复凝星，但保持响应字段结构一致（加法字段）
        return ApiResponse(
            data={
                "status": "already_closed",
                "archived": False,
                "reason": None,
                "degraded": False,
            }
        )

    session.status = "closed"
    session.closed_at = datetime.now(timezone.utc)

    # Mock 凝星：生成一颗星，后续接入工作流 2 后替换为真实摘要与四象
    star = Star(
        user_id=user.id,
        session_id=session.id,
        title=f"{session.created_at:%m-%d %H:%M} 的倾谈",
        summary=(
            "本次对话已结束，内容已保留。你可以在【星野】中回看，并随时选择引星续谈。"
        ),
        four_symbol="xuanwu",
        color="xuanming",
        emotion_type="he",
    )
    db.add(star)
    await db.commit()
    await db.refresh(star)

    return ApiResponse(
        data={
            "status": "closed",
            "star_id": star.id,
            # 契约加法字段：当前 Mock 恒为「已归档、非降级、无失败原因」，
            # 接入 WF2 后由真实结果填充。
            "archived": True,
            "reason": None,
            "degraded": False,
        }
    )
