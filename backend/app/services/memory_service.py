"""长期记忆落库与 active 上限维护（A 侧共享服务）。

供 ``messages.py``（WF1 每轮 memory_updates）与 ``sessions.py``（WF2 闭合凝星 memories）复用：
- 访客不落库；
- 已存在记忆支持把 status 更新为 archived（superseded / resolved），并刷新证据与重要度；
- 新记忆仅以 active 落库；
- 单用户 active 记忆超过上限时，按重要度/更新时间把多余低优先级旧项温和归档。
"""

import logging
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import Memory
from app.workflows import MemoryItem
from app.workflows.empathy_kernel import is_config_command_memory

logger = logging.getLogger(__name__)

_MEMORY_ITEM_ADAPTER = TypeAdapter(MemoryItem)

# fixed_5 设计的长期记忆槽位上限
DEFAULT_MAX_ACTIVE = 5


async def persist_memory_updates(
    db: AsyncSession,
    user_id: str,
    raw_updates: list[Any],
    *,
    is_guest: bool,
    max_active: int = DEFAULT_MAX_ACTIVE,
) -> None:
    if is_guest:
        return

    for raw in raw_updates or []:
        try:
            item = _MEMORY_ITEM_ADAPTER.validate_python(raw)
        except ValidationError:
            logger.warning("跳过未通过契约校验的 memory_update：%s", raw)
            continue

        existing_row = await db.scalar(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.type == item.type,
                Memory.content == item.content,
                Memory.deleted_at.is_(None),
            )
        )
        if existing_row is None and item.status == "archived":
            existing_row = await db.scalar(
                select(Memory).where(
                    Memory.user_id == user_id,
                    Memory.content == item.content,
                    Memory.deleted_at.is_(None),
                )
            )
        if existing_row is not None:
            # 关键修复：B 侧对已被取代/已解决的旧记忆返回 status="archived"，必须同步落库
            if item.status != existing_row.status:
                existing_row.status = item.status
            if item.evidence:
                existing_row.evidence = item.evidence
            existing_row.importance = max(existing_row.importance, item.importance)
            continue

        # 拦截“改唤醒词/改称呼/换音色”等配置语句，严禁占用 5 个长期记忆槽位
        if is_config_command_memory(item.content):
            logger.info("拦截配置类伪长期记忆落库：user_id=%s content=%s", user_id, item.content)
            continue

        # 仅新增 active 记忆；archived 的新内容无对应旧行时无需新增
        if item.status == "active":
            db.add(
                Memory(
                    user_id=user_id,
                    type=item.type,
                    content=item.content,
                    importance=item.importance,
                    evidence=item.evidence,
                    status="active",
                )
            )

    await db.flush()

    # 维护单用户 active 记忆不超过 max_active，超额低优先级旧项转 archived
    active_rows = (
        await db.execute(
            select(Memory)
            .where(
                Memory.user_id == user_id,
                Memory.status == "active",
                Memory.deleted_at.is_(None),
            )
            .order_by(Memory.importance.desc(), Memory.updated_at.desc())
        )
    ).scalars().all()
    for overflow_row in active_rows[max_active:]:
        overflow_row.status = "archived"
