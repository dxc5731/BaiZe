from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import ActionCard, ActionFeedback, Star
from app.schemas.action import ActionCardOut, ActionFeedbackCreate, ActionFeedbackOut
from app.schemas.common import ApiResponse

router = APIRouter()


@router.get("", response_model=ApiResponse[list[ActionCardOut]])
async def list_actions(
    state_label: str | None = None,
    category: str | None = None,
    risk_level: str | None = None,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ActionCard).where(ActionCard.deleted_at.is_(None))
    if state_label:
        stmt = stmt.where(ActionCard.state_label == state_label)
    if category:
        stmt = stmt.where(ActionCard.category == category)
    if risk_level:
        stmt = stmt.where(ActionCard.risk_level == risk_level)
    stmt = stmt.order_by(ActionCard.category.asc(), ActionCard.code.asc())
    result = await db.execute(stmt)
    return ApiResponse(data=[ActionCardOut.model_validate(card) for card in result.scalars().all()])


@router.post("/{action_id}/feedback", response_model=ApiResponse[ActionFeedbackOut])
async def submit_action_feedback(
    action_id: str,
    payload: ActionFeedbackCreate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    card = await db.get(ActionCard, action_id)
    if card is None or card.deleted_at is not None:
        raise HTTPException(status_code=404, detail="动作卡不存在")

    if payload.star_id:
        star = await db.get(Star, payload.star_id)
        if star is None or star.user_id != user.id or star.deleted_at is not None:
            raise HTTPException(status_code=404, detail="星不存在")

    feedback = ActionFeedback(
        user_id=user.id,
        action_card_id=card.id,
        star_id=payload.star_id,
        result=payload.result,
    )
    db.add(feedback)
    await db.commit()
    await db.refresh(feedback)
    return ApiResponse(data=ActionFeedbackOut.model_validate(feedback))
