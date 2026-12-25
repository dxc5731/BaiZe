"""A 侧 THEANINE 长期记忆图持久化与异步构建服务（连接数据库与无状态 workflows.memory_timeline）。

职责：
1. 读取用户记忆图 G=(V, E)（memories + memory_edges），过滤软删除与非活跃节点；
2. 后台异步执行 THEANINE Phase I（满 5 轮或 WF2 凝星闭合触发），主链路 0 阻塞；
3. 级联遗忘删除（软删除节点、清空 embedding 并清理所有关联 memory_edges）；
4. 面向 App M03-05 记忆管理页输出按连通分量展开的记忆演变时间线视图。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.database import AsyncSessionLocal
from app.models.base import Memory, MemoryEdge
from app.services.evidence import _lock_owner
from app.workflows.contracts import HistoryMessage, MemoryEdgeItem, MemoryItem
from app.workflows.empathy_kernel import build_evidence_catalog
from app.workflows.safety import assess_safety
from app.workflows.llm_client import AsyncLLMClient
from app.workflows.memory_embedding import embedding_service
from app.workflows.memory_timeline import (
    GraphUpdateResult,
    _bfs_component,
    _build_undirected_adj,
    _safe_ts,
    extract_theanine_graph_updates,
    format_timeline_text,
    validate_theanine_graph_updates,
)

logger = logging.getLogger(__name__)


def memory_row_to_dict(row: Memory) -> dict[str, Any]:
    return {
        "id": row.id,
        "type": row.type,
        "content": row.content,
        "importance": row.importance,
        "status": row.status,
        "evidence": row.evidence,
        "embedding": row.embedding,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def edge_row_to_dict(row: MemoryEdge) -> dict[str, Any]:
    return {
        "id": row.id,
        "src_memory_id": row.src_memory_id,
        "dst_memory_id": row.dst_memory_id,
        "relation_type": row.relation_type,
        "evidence_quote": row.evidence_quote,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def memory_row_to_item(row: Memory) -> MemoryItem:
    return MemoryItem(
        id=row.id,
        type=row.type,  # type: ignore[arg-type]
        content=row.content,
        importance=row.importance,
        status=row.status if row.status in {"active", "archived"} else "active",  # type: ignore[arg-type]
        evidence=row.evidence,
        embedding=row.embedding,
        created_at=row.created_at,
    )


def edge_row_to_item(row: MemoryEdge) -> MemoryEdgeItem:
    return MemoryEdgeItem(
        id=row.id,
        src_memory_id=row.src_memory_id,
        dst_memory_id=row.dst_memory_id,
        relation_type=row.relation_type,  # type: ignore[arg-type]
        evidence_quote=row.evidence_quote,
        created_at=row.created_at,
    )


async def load_user_memory_graph(
    db: AsyncSession,
    user_id: str,
    *,
    limit_nodes: int = 120,
    is_demo: bool = False,
) -> tuple[list[Memory], list[MemoryEdge]]:
    """加载用户当前活跃的记忆节点与关联有向边。"""
    node_rows = list(
        (
            await db.execute(
                select(Memory)
                .where(
                    Memory.user_id == user_id,
                    Memory.is_demo == is_demo,
                    Memory.status == "active",
                    Memory.deleted_at.is_(None),
                )
                .order_by(Memory.created_at.desc())
                .limit(limit_nodes)
            )
        )
        .scalars()
        .all()
    )
    if not node_rows:
        return [], []

    node_ids = {m.id for m in node_rows}
    edge_rows = list(
        (
            await db.execute(
                select(MemoryEdge)
                .where(
                    MemoryEdge.user_id == user_id,
                    MemoryEdge.src_memory_id.in_(node_ids),
                    MemoryEdge.dst_memory_id.in_(node_ids),
                )
                .order_by(MemoryEdge.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return node_rows, edge_rows


async def persist_graph_update(
    db: AsyncSession,
    user_id: str,
    update: GraphUpdateResult,
) -> tuple[list[Memory], list[MemoryEdge]]:
    """将通过 Empathy 校验的新节点与因果有向边以单事务落库（绝不删旧节点）。"""
    saved_nodes: list[Memory] = []
    saved_edges: list[MemoryEdge] = []

    await _lock_owner(db, user_id)
    active = list(await db.scalars(select(Memory).where(
        Memory.user_id == user_id, Memory.is_demo.is_(False),
        Memory.deleted_at.is_(None), Memory.status == "active",
    )))
    keys = {(row.type, row.content.casefold().strip()) for row in active}
    allowed_ids = {row.id for row in active}
    for node in update.new_nodes:
        key = (node.type, node.content.casefold().strip())
        if key in keys:
            continue
        keys.add(key)
        allowed_ids.add(node.id)
        row = Memory(
            id=node.id,
            user_id=user_id,
            type=node.type,
            content=node.content,
            importance=node.importance,
            evidence=node.evidence,
            embedding=node.embedding,
            status="active",
            created_at=node.created_at or datetime.now(timezone.utc),
        )
        db.add(row)
        saved_nodes.append(row)

    if saved_nodes:
        await db.flush()

    for edge in update.new_edges:
        if not {edge.src_memory_id, edge.dst_memory_id} <= allowed_ids:
            continue
        exists = await db.scalar(
            select(MemoryEdge.id).where(
                MemoryEdge.src_memory_id == edge.src_memory_id,
                MemoryEdge.dst_memory_id == edge.dst_memory_id,
                MemoryEdge.relation_type == edge.relation_type,
            )
        )
        if exists is not None:
            continue
        erow = MemoryEdge(
            id=edge.id,
            user_id=user_id,
            src_memory_id=edge.src_memory_id,
            dst_memory_id=edge.dst_memory_id,
            relation_type=edge.relation_type,
            evidence_quote=edge.evidence_quote,
        )
        db.add(erow)
        saved_edges.append(erow)

    return saved_nodes, saved_edges


async def run_async_memory_graph_update(
    user_id: str,
    session_id: str,
    messages: list[dict[str, Any]],
    *,
    trigger_source: str = "fixed5",
    llm_client: AsyncLLMClient | None = None,
    fallback_memories: list[MemoryItem] | None = None,
) -> GraphUpdateResult:
    """后台异步执行 THEANINE Phase I 节点抽取、因果建边与事务落库（主链路 0 阻塞）。"""
    try:
        history_msgs = [
            HistoryMessage(
                role="user" if m.get("role") == "user" else "assistant",
                content=str(m.get("content") or ""),
            )
            for m in messages
            if (m.get("content") or "").strip()
        ]
        if not any(m.role == "user" for m in history_msgs) or any(
            m.get("memory_excluded") for m in messages
        ) or any(assess_safety(m.content).intercepted for m in history_msgs if m.role == "user"):
            return GraphUpdateResult()

        async with AsyncSessionLocal() as db:
            node_rows, _ = await load_user_memory_graph(db, user_id)
            existing_items = [memory_row_to_item(r) for r in node_rows]

            update = await extract_theanine_graph_updates(
                session_id=session_id,
                messages=history_msgs,
                existing_nodes=existing_items,
                llm_client=llm_client,
                now=datetime.now(timezone.utc),
            )
            if not update.raw_node_count and fallback_memories:
                catalog = build_evidence_catalog(session_id, history_msgs)
                candidates = []
                for item in fallback_memories:
                    ids = (item.evidence or {}).get("evidence_ids")
                    if not ids:
                        evidence = max((e for e in catalog if len(e["quote"]) >= 8 and e["quote"] in item.content),
                                       key=lambda e: len(e["quote"]), default=None)
                        ids = [evidence["evidence_id"]] if evidence else []
                    if ids:
                        candidates.append({**item.model_dump(), "evidence_ids": ids})
                update = await asyncio.to_thread(
                    validate_theanine_graph_updates, {"new_nodes": candidates}, existing_items,
                    catalog, session_id=session_id,
                )
            if update.new_nodes or update.new_edges:
                for node in update.new_nodes:
                    if isinstance(node.evidence, dict):
                        node.evidence["trigger_source"] = trigger_source
                await persist_graph_update(db, user_id, update)
                await db.commit()
                logger.info(
                    "THEANINE 异步建图完成：user_id=%s session_id=%s trigger=%s +%d节点 +%d边 拦截=%d",
                    user_id,
                    session_id,
                    trigger_source,
                    len(update.new_nodes),
                    len(update.new_edges),
                    len(update.rejections),
                )
            return update
    except Exception:
        logger.exception("THEANINE 异步记忆建图失败：user_id=%s session_id=%s", user_id, session_id)
        return GraphUpdateResult()


async def cascade_delete_memory(db: AsyncSession, user_id: str, memory: Memory) -> int:
    """用户主动遗忘某记忆节点：软删除 + 清空向量 + 级联清理关联边。"""
    await _lock_owner(db, user_id)
    memory.status = "deleted"
    memory.deleted_at = datetime.now(timezone.utc)
    memory.embedding = None

    del_result = await db.execute(
        delete(MemoryEdge).where(
            MemoryEdge.user_id == user_id,
            or_(
                MemoryEdge.src_memory_id == memory.id,
                MemoryEdge.dst_memory_id == memory.id,
            ),
        )
    )
    return int(del_result.rowcount or 0)


async def list_user_timelines(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    """面向 App M03-05 记忆管理页，返回按连通分量组织的全量记忆演变时间线列表。"""
    node_rows, edge_rows = await load_user_memory_graph(db, user_id, limit_nodes=200)
    if not node_rows:
        return []

    items = [memory_row_to_item(r) for r in node_rows]
    edges = [edge_row_to_item(r) for r in edge_rows]
    item_by_id = {str(n.id): n for n in items if n.id}
    adj, _ = _build_undirected_adj(set(item_by_id.keys()), edges)

    visited: set[str] = set()
    timelines: list[dict[str, Any]] = []
    # 按最新节点时间倒序展示时间线
    for node in sorted(items, key=lambda n: _safe_ts(n.created_at), reverse=True):
        nid = str(node.id)
        if nid in visited:
            continue
        comp_ids = _bfs_component(nid, adj)
        visited.update(comp_ids)
        comp_nodes = sorted(
            [item_by_id[cid] for cid in comp_ids if cid in item_by_id],
            key=lambda n: (_safe_ts(n.created_at), n.id or ""),
        )
        comp_edges = [
            e for e in edges if e.src_memory_id in comp_ids and e.dst_memory_id in comp_ids
        ]
        timelines.append(
            {
                "timeline_id": f"tl_{comp_nodes[0].id[:8]}" if comp_nodes and comp_nodes[0].id else "tl",
                "node_count": len(comp_nodes),
                "latest_at": comp_nodes[-1].created_at.isoformat() if comp_nodes and comp_nodes[-1].created_at else None,
                "formatted_text": format_timeline_text(comp_nodes, comp_edges),
                "nodes": [
                    {
                        "id": n.id,
                        "type": n.type,
                        "content": n.content,
                        "importance": n.importance,
                        "status": n.status,
                        "evidence": n.evidence,
                        "created_at": n.created_at.isoformat() if n.created_at else None,
                    }
                    for n in comp_nodes
                ],
                "edges": [
                    {
                        "id": e.id,
                        "src_memory_id": e.src_memory_id,
                        "dst_memory_id": e.dst_memory_id,
                        "relation_type": e.relation_type,
                        "evidence_quote": e.evidence_quote,
                        "created_at": e.created_at.isoformat() if e.created_at else None,
                    }
                    for e in comp_edges
                ],
            }
        )

    return timelines


async def compute_embedding_for_text(text: str) -> list[float] | None:
    return await embedding_service.embed_one(text, is_query=False)
