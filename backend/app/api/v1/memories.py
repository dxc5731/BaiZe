from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Memory
from app.schemas.common import ApiResponse
from app.schemas.memory import MemoryCreate, MemoryOut, MemoryPatch, MemoryTimelineOut
from app.services.memory_timeline_service import (
    cascade_delete_memory,
    compute_embedding_for_text,
    list_user_timelines,
)

router = APIRouter()


@router.get("", response_model=ApiResponse[list[MemoryOut]])
async def list_memories(
    type: str | None = None,
    status: str = "active",
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Memory).where(Memory.user_id == user.id, Memory.deleted_at.is_(None), Memory.is_demo.is_(False))
    if type:
        stmt = stmt.where(Memory.type == type)
    if status:
        stmt = stmt.where(Memory.status == status)
    stmt = stmt.order_by(Memory.importance.desc(), Memory.created_at.desc())
    result = await db.execute(stmt)
    return ApiResponse(data=[MemoryOut.model_validate(m) for m in result.scalars().all()])


@router.get("/timelines", response_model=ApiResponse[list[MemoryTimelineOut]])
async def get_memory_timelines(
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回基于 THEANINE 关系感知记忆图展开的用户记忆演变时间线（M03-05 透明溯源）。"""
    timelines = await list_user_timelines(db, user.id)
    return ApiResponse(data=[MemoryTimelineOut.model_validate(item) for item in timelines])


@router.post("", response_model=ApiResponse[MemoryOut])
async def create_memory(
    payload: MemoryCreate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    embedding = await compute_embedding_for_text(payload.content)
    memory = Memory(
        user_id=user.id,
        type=payload.type,
        content=payload.content,
        importance=payload.importance,
        evidence=payload.evidence,
        embedding=embedding,
    )
    db.add(memory)
    await db.commit()
    await db.refresh(memory)
    return ApiResponse(data=MemoryOut.model_validate(memory))


@router.patch("/{memory_id}", response_model=ApiResponse[MemoryOut])
async def patch_memory(
    memory_id: str,
    payload: MemoryPatch,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    memory = await db.get(Memory, memory_id)
    if memory is None or memory.user_id != user.id or memory.is_demo or memory.deleted_at is not None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    updates = payload.model_dump(exclude_unset=True)
    if "content" in updates and (updates["content"] is None or not updates["content"].strip()):
        raise HTTPException(422, "记忆内容不能为空")
    if "importance" in updates and updates["importance"] is None:
        raise HTTPException(422, "记忆重要度不能为空")
    if "status" in updates and updates["status"] not in {"active", "archived"}:
        raise HTTPException(422, "记忆状态无效")
    for field, value in updates.items():
        setattr(memory, field, value)
    if "content" in updates and updates["content"]:
        memory.embedding = await compute_embedding_for_text(updates["content"])
    await db.commit()
    await db.refresh(memory)
    return ApiResponse(data=MemoryOut.model_validate(memory))


@router.delete("/{memory_id}", response_model=ApiResponse[dict])
async def delete_memory(
    memory_id: str,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    memory = await db.get(Memory, memory_id)
    if memory is None or memory.user_id != user.id or memory.is_demo or memory.deleted_at is not None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    removed_edges = await cascade_delete_memory(db, user.id, memory)
    await db.commit()
    return ApiResponse(data={"id": memory_id, "status": "deleted", "removed_edges": removed_edges})
