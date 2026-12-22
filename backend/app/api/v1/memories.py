from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import Memory
from app.schemas.common import ApiResponse
from app.schemas.memory import MemoryCreate, MemoryOut, MemoryPatch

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


@router.post("", response_model=ApiResponse[MemoryOut])
async def create_memory(
    payload: MemoryCreate,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    memory = Memory(
        user_id=user.id,
        type=payload.type,
        content=payload.content,
        importance=payload.importance,
        evidence=payload.evidence,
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
    if memory is None or memory.user_id != user.id or memory.deleted_at is not None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(memory, field, value)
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
    if memory is None or memory.user_id != user.id or memory.deleted_at is not None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    memory.status = "deleted"
    memory.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return ApiResponse(data={"id": memory_id, "status": "deleted"})
