"""基于 NAACL 2025 THEANINE（arXiv:2406.10996）的白泽情感陪伴长期记忆时间线内核。

100% 无状态、零数据库依赖，完整落地 THEANINE 三阶段主骨架与白泽三处克制适配：
1. Phase I（关系感知记忆图构建）：
   - 保留所有历史节点（永不静默删除或覆写旧状态），用 7 类因果关系有向边
     （Cause / React / Changed / HinderedBy / Want / Reason / SameTopic）串联情绪与事件演变；
   - 适配 ①（Empathy 确定性证据守门）：强制校验逐字 E<hash>、拦截计划句（“打算/准备”）误连 Changed、
     仅允许含显式变化标记的逐字证据建立 Changed 边，并严格保证旧→新有向无环（DAG）。
2. Phase II（时间线召回与轻量化剪枝）：
   - NumPy 毫秒级句向量余弦召回 + Abstention 相关性门控（CosSim >= τ，低分闲聊宁缺毋滥）；
   - 内存 BFS 提取连通分量（自动剔除无关孤立节点），按时间戳升序展开记忆时间线；
   - 适配 ②（确定性低延迟剪枝）：保留“最早起因 + 最高相关种子 + 最近关键演变”（≤4 节点、≤240 tokens），
     省去原论文在线 LLM 精炼调用，将在线召回总开销压至 < 2ms；同时保留 ``refine_timelines_with_llm`` 供消融对照。
3. Phase III（时间线增强陪伴回复）：
   - 输出紧凑的结构化演变时间线文本，直接注入 WF1 System Prompt，与 M08 配置/M06 动作卡解耦拼装。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np

from app.workflows.contracts import (
    HistoryMessage,
    MemoryEdgeItem,
    MemoryItem,
    MemoryRelationType,
    MemoryTimelineItem,
)
from app.workflows.empathy_kernel import (
    MEMORY_TYPE_ALIASES,
    _PROPOSED_ACTION_RE,
    _STATE_CHANGE_MARKER_RE,
    build_evidence_catalog,
    resolve_evidence_ids,
)
from app.workflows.knowledge_loader import load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError
from app.workflows.memory_embedding import (
    MemoryEmbeddingService,
    batch_cosine_similarity,
    cosine_similarity,
    embedding_service,
    lexical_char_bigram_similarity,
    lexical_hybrid_similarity,
)

THEANINE_RELATIONS: tuple[MemoryRelationType, ...] = (
    "Cause",
    "React",
    "Changed",
    "HinderedBy",
    "Want",
    "Reason",
    "SameTopic",
)

RELATION_ZH_LABEL: dict[str, str] = {
    "Cause": "引发",
    "React": "应对/反应",
    "Changed": "转变/好转",
    "HinderedBy": "受阻反复",
    "Want": "产生意愿",
    "Reason": "原因",
    "SameTopic": "延续",
}

DEFAULT_VECTOR_GATE_THRESHOLD = 0.54
DEFAULT_LEXICAL_GATE_THRESHOLD = 0.22
DEFAULT_DEDUP_COSINE_THRESHOLD = 0.92


def _norm_text(text: str) -> str:
    return re.sub(r"[\s，。！？；：、,.!?;:\"'“”‘’]+", "", (text or "").strip().lower())


def _safe_ts(dt: datetime | None) -> float:
    if dt is None:
        return 0.0
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).timestamp()
    return dt.timestamp()


def _short_date(dt: datetime | None) -> str:
    if dt is None:
        return "早期"
    return f"{dt.month:02d}/{dt.day:02d}"


@dataclass
class TimelineRetrievalResult:
    timelines: list[MemoryTimelineItem] = field(default_factory=list)
    seed_nodes: list[MemoryItem] = field(default_factory=list)
    seed_scores: dict[str, float] = field(default_factory=dict)
    used_neural_vectors: bool = False
    abstained: bool = False
    elapsed_ms: float = 0.0
    prompt_block: str = ""


@dataclass
class GraphUpdateResult:
    new_nodes: list[MemoryItem] = field(default_factory=list)
    new_edges: list[MemoryEdgeItem] = field(default_factory=list)
    rejections: list[dict[str, str]] = field(default_factory=list)
    skipped_duplicates: int = 0
    raw_node_count: int = 0
    raw_edge_count: int = 0


# ============================================================================
# Phase I: Relation-Aware Memory Graph Construction + Empathy Evidence Guard
# ============================================================================


def select_top_j_history_nodes(
    query_text: str,
    existing_nodes: list[MemoryItem],
    *,
    query_embedding: list[float] | None = None,
    top_j: int = 6,
    embedder: MemoryEmbeddingService | None = None,
) -> list[MemoryItem]:
    """为新对话检索库内 Top-j 最相关历史记忆节点，作为 Phase I 因果建边候选。"""
    active = [n for n in existing_nodes if n.status == "active" and n.id]
    if not active or top_j <= 0:
        return []

    emb_svc = embedder or embedding_service
    q_vec = query_embedding
    if q_vec is None and emb_svc.is_neural_available:
        q_vec = emb_svc.embed_one_sync(query_text, is_query=True)

    use_vec = q_vec is not None and all(n.embedding and len(n.embedding) == len(q_vec) for n in active)
    if use_vec and q_vec is not None:
        sims = batch_cosine_similarity(q_vec, [n.embedding for n in active if n.embedding])
        scored = [(float(sims[i]), _safe_ts(active[i].created_at), active[i]) for i in range(len(active))]
    else:
        scored = [
            (lexical_hybrid_similarity(query_text, n.content), _safe_ts(n.created_at), n)
            for n in active
        ]

    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [item[2] for item in scored[:top_j]]


def validate_theanine_graph_updates(
    raw: dict[str, Any],
    existing_nodes: list[MemoryItem],
    catalog: list[dict[str, Any]],
    *,
    session_id: str,
    now: datetime | None = None,
    min_importance: float = 0.6,
    enable_evidence_guard: bool = True,
    dedup_cosine_threshold: float = DEFAULT_DEDUP_COSINE_THRESHOLD,
    embedder: MemoryEmbeddingService | None = None,
) -> GraphUpdateResult:
    """校验并过滤 THEANINE Phase I 产出的新节点与因果有向边。

    Parameters
    ----------
    enable_evidence_guard:
        默认 ``True``（启用白泽 Empathy 逐字证据守门：校验 E<hash>、拦计划句误连 Changed、
        强制显式变化标记）；设为 ``False`` 仅用于消融实验二对比无校验原生 LLM 建图基线。
    """
    ts_now = now or datetime.now(timezone.utc)
    result = GraphUpdateResult()
    if not isinstance(raw, dict):
        result.rejections.append({"stage": "payload", "reason": "graph_payload_must_be_object"})
        return result

    raw_nodes = raw.get("new_nodes") if isinstance(raw.get("new_nodes"), list) else []
    raw_edges = raw.get("edges") if isinstance(raw.get("edges"), list) else []
    result.raw_node_count = len(raw_nodes)
    result.raw_edge_count = len(raw_edges)

    emb_svc = embedder or embedding_service
    active_existing = [n for n in existing_nodes if n.status == "active" and n.id]
    existing_by_id = {str(n.id): n for n in active_existing}

    temp_id_to_node: dict[str, MemoryItem] = {}
    seen_types: set[str] = set()

    for idx, item in enumerate(raw_nodes):
        try:
            if not isinstance(item, dict):
                raise ValueError("node_not_object")
            temp_id = str(item.get("temp_id") or f"N{idx + 1}").strip()
            if temp_id in temp_id_to_node:
                raise ValueError("duplicate_temp_id")
            mtype = MEMORY_TYPE_ALIASES.get(str(item.get("memory_type") or item.get("type") or "").strip())
            if mtype is None:
                raise ValueError("invalid_memory_type")
            if mtype in seen_types:
                raise ValueError("at_most_one_new_node_per_type")

            content = str(item.get("content") or "").strip()
            if not content:
                raise ValueError("empty_memory_content")

            importance = float(item.get("importance", 0.0))
            if not (0.0 <= importance <= 1.0):
                raise ValueError("importance_out_of_range")
            if importance < min_importance:
                continue

            resolved_ev: list[dict[str, Any]] = []
            if enable_evidence_guard:
                resolved_ev = resolve_evidence_ids(item.get("evidence_ids"), catalog, required=True)
                quote_blob = " ".join(e["quote"] for e in resolved_ev)
                # 反复事件/持续压力不能仅凭“打算/准备”等未来假设句入节点
                if mtype in {"repeated_event", "ongoing_stress"} and _PROPOSED_ACTION_RE.search(quote_blob):
                    raise ValueError("planned_action_cannot_create_factual_node")
            else:
                # 消融对照模式（无校验）：宽容接受原始 evidence_ids
                raw_eids = item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else []
                by_id = {r["evidence_id"]: r for r in catalog}
                resolved_ev = [
                    {
                        "evidence_id": str(eid),
                        "source_message_index": by_id[eid]["message_index"] if eid in by_id else -1,
                        "quote": by_id[eid]["quote"] if eid in by_id else "",
                    }
                    for eid in raw_eids
                    if isinstance(eid, str)
                ]

            # 精确归一化文本去重
            norm_c = _norm_text(content)
            if any(n.type == mtype and _norm_text(n.content) == norm_c for n in active_existing):
                result.skipped_duplicates += 1
                continue

            # 向量高相似度去重（避免换词堆砌完全重复的孤立节点）
            node_vec: list[float] | None = None
            if emb_svc.is_neural_available:
                node_vec = emb_svc.embed_one_sync(content, is_query=False)
                if node_vec is not None:
                    dup_hit = False
                    for old in active_existing:
                        if old.type == mtype and old.embedding and len(old.embedding) == len(node_vec):
                            if (cosine_similarity(node_vec, old.embedding) >= dedup_cosine_threshold
                                    and not _STATE_CHANGE_MARKER_RE.search(quote_blob if enable_evidence_guard else content)):
                                dup_hit = True
                                break
                    if dup_hit:
                        result.skipped_duplicates += 1
                        continue

            seen_types.add(mtype)
            node_id = str(uuid.uuid4())
            node = MemoryItem(
                id=node_id,
                type=mtype,
                content=content,
                importance=round(importance, 2),
                status="active",
                evidence={
                    "source": "theanine",
                    "session_id": session_id,
                    "quotes": [e["quote"] for e in resolved_ev if e.get("quote")],
                    "evidence_ids": [e["evidence_id"] for e in resolved_ev],
                    "persistence_reason": str(item.get("persistence_reason") or "").strip() or None,
                },
                embedding=node_vec,
                created_at=ts_now,
            )
            temp_id_to_node[temp_id] = node
            result.new_nodes.append(node)
        except (KeyError, TypeError, ValueError) as exc:
            result.rejections.append({"stage": "node", "index": str(idx), "reason": str(exc)})

    # 校验因果有向边（强制 旧节点 src_memory_id -> 新节点 dst_ref，保证严格 DAG）
    seen_edges: set[tuple[str, str, str]] = set()
    for idx, edge_raw in enumerate(raw_edges):
        try:
            if not isinstance(edge_raw, dict):
                raise ValueError("edge_not_object")
            src_id = str(edge_raw.get("src_memory_id") or "").strip()
            dst_ref = str(edge_raw.get("dst_ref") or edge_raw.get("dst_memory_id") or "").strip()
            rel = str(edge_raw.get("relation_type") or "").strip()

            if rel not in THEANINE_RELATIONS:
                raise ValueError(f"invalid_relation_type:{rel}")
            if src_id not in existing_by_id:
                raise ValueError("unknown_src_memory_id")
            if dst_ref not in temp_id_to_node:
                raise ValueError("dst_ref_not_in_accepted_new_nodes")

            src_node = existing_by_id[src_id]
            dst_node = temp_id_to_node[dst_ref]
            if src_node.created_at and dst_node.created_at and _safe_ts(src_node.created_at) > _safe_ts(dst_node.created_at):
                raise ValueError("temporal_order_violation")

            quote_text: str | None = None
            ev_ids: list[str] = []

            if enable_evidence_guard:
                resolved_edge_ev = resolve_evidence_ids(edge_raw.get("evidence_ids"), catalog, required=True)
                ev_ids = [e["evidence_id"] for e in resolved_edge_ev]
                quote_blob = "；".join(e["quote"] for e in resolved_edge_ev)
                quote_text = quote_blob

                # 关键安全守门：Changed 边绝不能由计划/假设句触发，必须命中显式变化词
                if rel == "Changed":
                    if _PROPOSED_ACTION_RE.search(quote_blob):
                        raise ValueError("planned_change_cannot_link_as_changed")
                    if not _STATE_CHANGE_MARKER_RE.search(quote_blob):
                        raise ValueError("changed_edge_requires_explicit_change_marker")
            else:
                raw_eids = edge_raw.get("evidence_ids") if isinstance(edge_raw.get("evidence_ids"), list) else []
                by_id = {r["evidence_id"]: r for r in catalog}
                ev_ids = [str(eid) for eid in raw_eids if isinstance(eid, str)]
                quotes = [by_id[eid]["quote"] for eid in ev_ids if eid in by_id]
                quote_text = "；".join(quotes) if quotes else (str(edge_raw.get("reason") or "").strip() or None)

            assert dst_node.id is not None
            edge_sig = (src_id, dst_node.id, rel)
            if edge_sig in seen_edges:
                continue
            seen_edges.add(edge_sig)

            result.new_edges.append(
                MemoryEdgeItem(
                    id=str(uuid.uuid4()),
                    src_memory_id=src_id,
                    dst_memory_id=dst_node.id,
                    relation_type=rel,  # type: ignore[arg-type]
                    evidence_quote=quote_text,
                    evidence_ids=ev_ids,
                    created_at=ts_now,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            result.rejections.append({"stage": "edge", "index": str(idx), "reason": str(exc)})

    return result


async def extract_theanine_graph_updates(
    session_id: str,
    messages: list[HistoryMessage],
    existing_nodes: list[MemoryItem],
    *,
    llm_client: AsyncLLMClient | None = None,
    embedder: MemoryEmbeddingService | None = None,
    now: datetime | None = None,
    top_j: int = 6,
    enable_evidence_guard: bool = True,
    timeout_seconds: float = 18.0,
) -> GraphUpdateResult:
    """运行 THEANINE Phase I（Top-j 历史匹配 → LLM 抽取节点与因果边 → Empathy 确定性校验）。"""
    client = llm_client or AsyncLLMClient()
    if not client.is_configured:
        return GraphUpdateResult()

    user_texts = [m.content.strip() for m in messages if m.role == "user" and (m.content or "").strip()]
    if not user_texts:
        return GraphUpdateResult()

    catalog = build_evidence_catalog(session_id, messages)
    if not catalog:
        return GraphUpdateResult()

    query_blob = " ".join(user_texts[-6:])
    candidates = await asyncio.to_thread(
        select_top_j_history_nodes, query_blob,
        existing_nodes,
        top_j=top_j,
        embedder=embedder,
    )

    prompt = load_prompt("theanine_graph_zh_v1.txt")
    payload = json.dumps(
        {
            "conversation": [
                {"message_index": i, "role": m.role, "content": m.content}
                for i, m in enumerate(messages[-16:])
            ],
            "existing_candidates": [
                {
                    "id": n.id,
                    "type": n.type,
                    "content": n.content,
                    "created_at": n.created_at.isoformat() if n.created_at else None,
                }
                for n in candidates
            ],
            "evidence_catalog": [
                {"evidence_id": r["evidence_id"], "message_index": r["message_index"], "quote": r["quote"]}
                for r in catalog[-45:]
            ],
        },
        ensure_ascii=False,
    )

    try:
        raw, _ = await client.complete_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
            ],
            temperature=0.1,
            max_tokens=1000,
            timeout_seconds=timeout_seconds,
        )
    except LLMError as exc:
        res = GraphUpdateResult()
        res.rejections.append({"stage": "llm", "reason": f"{exc.code}:{exc}"})
        return res

    return await asyncio.to_thread(
        validate_theanine_graph_updates, raw,
        existing_nodes,
        catalog,
        session_id=session_id,
        now=now,
        enable_evidence_guard=enable_evidence_guard,
        embedder=embedder,
    )


# ============================================================================
# Phase II: Vector Gated Retrieval + Connected Component BFS + Deterministic Pruning
# ============================================================================


def _build_undirected_adj(
    node_ids: set[str],
    edges: list[MemoryEdgeItem],
) -> tuple[dict[str, set[str]], dict[tuple[str, str], MemoryEdgeItem]]:
    adj: dict[str, set[str]] = {nid: set() for nid in node_ids}
    edge_map: dict[tuple[str, str], MemoryEdgeItem] = {}
    for e in edges:
        if e.src_memory_id in node_ids and e.dst_memory_id in node_ids and e.src_memory_id != e.dst_memory_id:
            adj[e.src_memory_id].add(e.dst_memory_id)
            adj[e.dst_memory_id].add(e.src_memory_id)
            edge_map[(e.src_memory_id, e.dst_memory_id)] = e
    return adj, edge_map


def _bfs_component(seed_id: str, adj: dict[str, set[str]]) -> set[str]:
    visited: set[str] = {seed_id}
    queue: deque[str] = deque([seed_id])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return visited


def _prune_component_nodes(
    comp_nodes: list[MemoryItem],
    seed_id: str,
    max_nodes: int,
) -> list[MemoryItem]:
    """白泽确定性剪枝：按时间升序保留“最早起因 + 最高相关种子 + 最近演变节点”（总节点 ≤ max_nodes）。"""
    ordered = sorted(comp_nodes, key=lambda n: (_safe_ts(n.created_at), n.id or ""))
    if len(ordered) <= max_nodes:
        return ordered

    chosen_ids: set[str] = set()
    # 1. 最早起因节点
    if ordered[0].id:
        chosen_ids.add(ordered[0].id)
    # 2. 最新现状节点
    if ordered[-1].id:
        chosen_ids.add(ordered[-1].id)
    # 3. 当前命中种子节点
    if seed_id:
        chosen_ids.add(seed_id)
    # 4. 从最近往前补足剩余名额，保留近期演变
    for node in reversed(ordered):
        if len(chosen_ids) >= max_nodes:
            break
        if node.id:
            chosen_ids.add(node.id)

    return [n for n in ordered if n.id in chosen_ids][:max_nodes]


def format_timeline_text(
    nodes: list[MemoryItem],
    edges: list[MemoryEdgeItem],
) -> str:
    """将时间线节点与有向边格式化为紧凑自然的可读演变链。"""
    if not nodes:
        return ""
    if len(nodes) == 1:
        n = nodes[0]
        return f"[{_short_date(n.created_at)}|{n.type}] {n.content}"

    edge_by_pair: dict[tuple[str, str], MemoryEdgeItem] = {
        (e.src_memory_id, e.dst_memory_id): e for e in edges
    }
    edge_by_dst: dict[str, MemoryEdgeItem] = {e.dst_memory_id: e for e in edges}

    parts: list[str] = [f"[{_short_date(nodes[0].created_at)}] {nodes[0].content}"]
    for idx in range(1, len(nodes)):
        prev_n = nodes[idx - 1]
        cur_n = nodes[idx]
        rel_edge = edge_by_pair.get((prev_n.id or "", cur_n.id or "")) or edge_by_dst.get(cur_n.id or "")
        if rel_edge is not None:
            zh_rel = RELATION_ZH_LABEL.get(rel_edge.relation_type, rel_edge.relation_type)
            parts.append(f"—({rel_edge.relation_type}/{zh_rel})→ [{_short_date(cur_n.created_at)}] {cur_n.content}")
        else:
            parts.append(f"—(演变)→ [{_short_date(cur_n.created_at)}] {cur_n.content}")
    return " ".join(parts)


def format_timelines_prompt_block(
    timelines: list[MemoryTimelineItem],
    *,
    max_chars_budget: int = 340,
) -> str:
    """按预算（约 ≤ 240 tokens）拼装注入 WF1 System Prompt 的记忆时间线区块。"""
    if not timelines:
        return ""
    lines: list[str] = []
    used = 0
    for idx, tl in enumerate(timelines, 1):
        entry = f"时间线{idx}：{tl.formatted_text}"
        if used + len(entry) > max_chars_budget and lines:
            break
        if len(entry) > max_chars_budget:
            entry = entry[: max_chars_budget - 1] + "…"
        lines.append(entry)
        used += len(entry)
    return "【召回的用户记忆演变时间线（保留完整起承转合，请自然承接其近期变化）】\n" + "\n".join(lines)


def retrieve_memory_timelines(
    query_text: str,
    nodes: list[MemoryItem],
    edges: list[MemoryEdgeItem] | None = None,
    *,
    query_embedding: list[float] | None = None,
    top_k: int = 2,
    sim_threshold: float = DEFAULT_VECTOR_GATE_THRESHOLD,
    lexical_threshold: float = DEFAULT_LEXICAL_GATE_THRESHOLD,
    max_nodes_per_timeline: int = 4,
    max_timelines: int = 2,
    max_chars_budget: int = 340,
    use_vectors: bool = True,
    use_timeline_expansion: bool = True,
    use_lexical_bigram_only: bool = False,
    embedder: MemoryEmbeddingService | None = None,
) -> TimelineRetrievalResult:
    """THEANINE Phase II：毫秒级向量召回 + 门控过滤 + BFS 连通分量展开 + 确定性剪枝。"""
    t0 = time.perf_counter()
    active_nodes = [n for n in nodes if n.status == "active"]
    if not active_nodes or not (query_text or "").strip() or top_k <= 0:
        return TimelineRetrievalResult(
            abstained=True,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    # 兼容未携带 id 的旧 MemoryItem
    normalized_nodes: list[MemoryItem] = []
    for i, n in enumerate(active_nodes):
        if n.id:
            normalized_nodes.append(n)
        else:
            normalized_nodes.append(n.model_copy(update={"id": f"mem_{i}"}))

    node_by_id = {str(n.id): n for n in normalized_nodes}
    emb_svc = embedder or embedding_service

    # Step 1: 计算相似度（优先使用已有/神经句向量，离线无向量时降级词法）
    q_vec = query_embedding
    used_neural = False
    if use_vectors:
        if q_vec is None and emb_svc.is_neural_available:
            q_vec = emb_svc.embed_one_sync(query_text, is_query=True)
        # 为缺少向量的节点做按需内存补算（纯无状态测试/旧数据兼容）
        missing_idx = [i for i, n in enumerate(normalized_nodes) if not n.embedding]
        if q_vec is not None and missing_idx and emb_svc.is_neural_available:
            missing_vecs = emb_svc.embed_texts_sync([normalized_nodes[i].content for i in missing_idx], is_query=False)
            if missing_vecs and len(missing_vecs) == len(missing_idx):
                for pos, vec in zip(missing_idx, missing_vecs):
                    normalized_nodes[pos] = normalized_nodes[pos].model_copy(update={"embedding": vec})
                    node_by_id[str(normalized_nodes[pos].id)] = normalized_nodes[pos]
        if q_vec is not None and all(n.embedding and len(n.embedding) == len(q_vec) for n in normalized_nodes):
            used_neural = True

    sim_scores: dict[str, float] = {}
    if used_neural and q_vec is not None:
        vec_sims = batch_cosine_similarity(q_vec, [n.embedding for n in normalized_nodes if n.embedding])
        for i, n in enumerate(normalized_nodes):
            sim_scores[str(n.id)] = round(float(vec_sims[i]), 4)
        eff_threshold = sim_threshold
    else:
        for n in normalized_nodes:
            if use_lexical_bigram_only:
                s = lexical_char_bigram_similarity(query_text, n.content)
            else:
                s = lexical_hybrid_similarity(query_text, n.content)
            sim_scores[str(n.id)] = round(float(s), 4)
        eff_threshold = lexical_threshold

    # Step 2: 排序 + Abstention 门控过滤
    ranked = sorted(
        normalized_nodes,
        key=lambda n: (sim_scores[str(n.id)] * 0.8 + n.importance * 0.2, sim_scores[str(n.id)]),
        reverse=True,
    )
    gated_seeds = [n for n in ranked if sim_scores[str(n.id)] >= eff_threshold][:top_k]

    if not gated_seeds:
        return TimelineRetrievalResult(
            seed_scores=sim_scores,
            used_neural_vectors=used_neural,
            abstained=True,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    # Step 3 & 4: 连通分量 BFS 展开 + 确定性时间线剪枝
    edge_list = list(edges or [])
    adj, _ = _build_undirected_adj(set(node_by_id.keys()), edge_list)
    timelines: list[MemoryTimelineItem] = []
    covered_node_ids: set[str] = set()

    for seed in gated_seeds:
        sid = str(seed.id)
        if sid in covered_node_ids:
            continue
        if len(timelines) >= max_timelines:
            break

        if use_timeline_expansion and edge_list:
            comp_ids = _bfs_component(sid, adj)
            covered_node_ids.update(comp_ids)
            comp_nodes = [node_by_id[cid] for cid in comp_ids if cid in node_by_id]
            pruned_nodes = _prune_component_nodes(comp_nodes, sid, max_nodes_per_timeline)
            pruned_id_set = {str(n.id) for n in pruned_nodes}
            sub_edges = [
                e for e in edge_list if e.src_memory_id in pruned_id_set and e.dst_memory_id in pruned_id_set
            ]
        else:
            covered_node_ids.add(sid)
            pruned_nodes = [seed]
            sub_edges = []

        formatted = format_timeline_text(pruned_nodes, sub_edges)
        timelines.append(
            MemoryTimelineItem(
                timeline_id=f"tl_{len(timelines) + 1}_{sid[:8]}",
                nodes=pruned_nodes,
                edges=sub_edges,
                seed_score=sim_scores[sid],
                formatted_text=formatted,
            )
        )

    prompt_block = format_timelines_prompt_block(timelines, max_chars_budget=max_chars_budget)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return TimelineRetrievalResult(
        timelines=timelines,
        seed_nodes=gated_seeds,
        seed_scores=sim_scores,
        used_neural_vectors=used_neural,
        abstained=False,
        elapsed_ms=elapsed_ms,
        prompt_block=prompt_block,
    )


async def refine_timelines_with_llm(
    query_text: str,
    timelines: list[MemoryTimelineItem],
    *,
    llm_client: AsyncLLMClient | None = None,
    timeout_seconds: float = 12.0,
) -> tuple[str, float]:
    """原论文 THEANINE Phase II 在线 LLM Context-Aware Refinement（主要用于消融实验三与确定性剪枝对照）。"""
    t0 = time.perf_counter()
    if not timelines:
        return "", 0.0
    client = llm_client or AsyncLLMClient()
    if not client.is_configured:
        return format_timelines_prompt_block(timelines), round((time.perf_counter() - t0) * 1000.0, 3)

    raw_block = "\n".join(f"- {tl.formatted_text}" for tl in timelines)
    prompt = (
        "你是长期对话记忆时间线精炼器。给定用户当前发言与展开的候选记忆时间线，"
        "请去除与当前对话无关的枝节，精炼为不超过 120 字的简洁时间线演变摘要，严格保留真实时间先后与因果变化，严禁编造事实。\n"
        '仅输出 JSON：{"refined_timeline": "..."}'
    )
    try:
        parsed, _ = await client.complete_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"当前发言：{query_text}\n候选时间线：\n{raw_block}"},
            ],
            temperature=0.1,
            max_tokens=300,
            timeout_seconds=timeout_seconds,
        )
        refined = str(parsed.get("refined_timeline") or "").strip()
        block = (
            f"【召回的用户记忆演变时间线（LLM 精炼版）】\n{refined}"
            if refined
            else format_timelines_prompt_block(timelines)
        )
    except LLMError:
        block = format_timelines_prompt_block(timelines)

    return block, round((time.perf_counter() - t0) * 1000.0, 3)
