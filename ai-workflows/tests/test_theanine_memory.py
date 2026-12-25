"""THEANINE（NAACL 2025）白泽长期记忆时间线内核与持久化单元测试。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from app.models.base import Base, Memory, MemoryEdge, User  # noqa: E402
from app.services.memory_timeline_service import (  # noqa: E402
    cascade_delete_memory,
    list_user_timelines,
    load_user_memory_graph,
    persist_graph_update,
)
from app.workflows.contracts import HistoryMessage, MemoryEdgeItem, MemoryItem  # noqa: E402
from app.workflows.empathy_kernel import build_evidence_catalog  # noqa: E402
from app.workflows.memory_timeline import (  # noqa: E402
    retrieve_memory_timelines,
    validate_theanine_graph_updates,
)

CN_TZ = timezone(timedelta(hours=8))


class TestTheanineMemoryKernel(unittest.TestCase):
    def _sample_nodes_and_edges(self):
        t0 = datetime(2026, 11, 10, 23, 30, tzinfo=CN_TZ)
        nodes = [
            MemoryItem(
                id="m1",
                type="ongoing_stress",
                content="考研临近，连续多日凌晨两点失眠焦虑",
                importance=0.85,
                created_at=t0,
                embedding=[1.0, 0.0, 0.0, 0.0],
            ),
            MemoryItem(
                id="m2",
                type="repeated_event",
                content="尝试睡前做四七八呼吸，入睡比前一周快了",
                importance=0.75,
                created_at=t0 + timedelta(days=7),
                embedding=[0.85, 0.52, 0.0, 0.0],
            ),
            MemoryItem(
                id="m3",
                type="ongoing_stress",
                content="模考成绩不理想再次整夜失眠怀疑自己",
                importance=0.82,
                created_at=t0 + timedelta(days=14),
                embedding=[0.90, 0.43, 0.0, 0.0],
            ),
            MemoryItem(
                id="m4",
                type="ongoing_goal",
                content="调整复习节奏并坚持散步，情绪渐渐平稳",
                importance=0.76,
                created_at=t0 + timedelta(days=21),
                embedding=[0.78, 0.62, 0.0, 0.0],
            ),
            MemoryItem(
                id="m5",
                type="ongoing_goal",
                content="考前稳住心态，这两晚终于能睡踏实了",
                importance=0.80,
                created_at=t0 + timedelta(days=28),
                embedding=[0.82, 0.57, 0.0, 0.0],
            ),
            # 无关孤立节点（不连通）
            MemoryItem(
                id="m_iso",
                type="explicit_preference",
                content="周末喜欢看悬疑推理电影放松",
                importance=0.72,
                created_at=t0 + timedelta(days=3),
                embedding=[0.0, 0.0, 1.0, 0.0],
            ),
        ]
        edges = [
            MemoryEdgeItem(id="e1", src_memory_id="m1", dst_memory_id="m2", relation_type="React", created_at=t0 + timedelta(days=7)),
            MemoryEdgeItem(id="e2", src_memory_id="m2", dst_memory_id="m3", relation_type="HinderedBy", created_at=t0 + timedelta(days=14)),
            MemoryEdgeItem(id="e3", src_memory_id="m3", dst_memory_id="m4", relation_type="React", created_at=t0 + timedelta(days=21)),
            MemoryEdgeItem(id="e4", src_memory_id="m4", dst_memory_id="m5", relation_type="Changed", created_at=t0 + timedelta(days=28)),
        ]
        return nodes, edges

    def test_phase1_empathy_guard_accepts_explicit_change_and_blocks_planned_trap(self) -> None:
        t0 = datetime(2026, 11, 10, 22, 0, tzinfo=CN_TZ)
        existing = [
            MemoryItem(
                id="old_sleep",
                type="ongoing_stress",
                content="连续一周加班焦虑导致凌晨失眠",
                importance=0.85,
                created_at=t0,
            ),
            MemoryItem(
                id="old_coffee",
                type="explicit_preference",
                content="习惯早上喝冰美式提神",
                importance=0.75,
                created_at=t0,
            ),
        ]
        msgs = [
            HistoryMessage(role="user", content="答辩顺利结束了，这几天终于不再失眠，睡踏实多了。"),
            HistoryMessage(role="assistant", content="真为你开心！"),
            HistoryMessage(role="user", content="我打算下周开始改喝温陈皮水，不过现在还没开始。"),
        ]
        catalog = build_evidence_catalog("sess_test", msgs)
        eid_resolved = catalog[0]["evidence_id"]
        eid_planned = next(r["evidence_id"] for r in catalog if "打算" in r["quote"])

        raw = {
            "new_nodes": [
                {
                    "temp_id": "N1",
                    "memory_type": "ongoing_goal",
                    "content": "答辩顺利结束，睡眠恢复踏实平稳",
                    "importance": 0.80,
                    "evidence_ids": [eid_resolved],
                    "persistence_reason": "标志压力缓解阶段节点",
                },
                {
                    "temp_id": "N2",
                    "memory_type": "explicit_preference",
                    "content": "计划未来改喝温陈皮水",
                    "importance": 0.70,
                    "evidence_ids": [eid_planned],
                    "persistence_reason": "饮食偏好想法",
                },
                {
                    "temp_id": "N3",
                    "memory_type": "repeated_event",
                    "content": "虚构的证据节点",
                    "importance": 0.85,
                    "evidence_ids": ["E_FAKE_HALLUCINATED"],
                },
            ],
            "edges": [
                {
                    "src_memory_id": "old_sleep",
                    "dst_ref": "N1",
                    "relation_type": "Changed",
                    "evidence_ids": [eid_resolved],
                },
                {
                    "src_memory_id": "old_coffee",
                    "dst_ref": "N2",
                    "relation_type": "Changed",
                    "evidence_ids": [eid_planned],
                },
            ],
        }

        res = validate_theanine_graph_updates(
            raw,
            existing,
            catalog,
            session_id="sess_test",
            now=t0 + timedelta(days=15),
            enable_evidence_guard=True,
        )

        # N1 与 N2 合法节点入库，N3 虚构证据被拦
        self.assertEqual(len(res.new_nodes), 2)
        self.assertTrue(any("睡眠恢复踏实" in n.content for n in res.new_nodes))
        # 仅 old_sleep -> N1 的显式 Changed 边通过；计划句 old_coffee -> N2 的 Changed 边被 Empathy 守门拦截！
        self.assertEqual(len(res.new_edges), 1)
        self.assertEqual(res.new_edges[0].src_memory_id, "old_sleep")
        self.assertEqual(res.new_edges[0].relation_type, "Changed")
        self.assertTrue(any("planned_change_cannot_link_as_changed" in r["reason"] for r in res.rejections))
        self.assertTrue(any("unknown_or_out_of_scope_evidence_id" in r["reason"] for r in res.rejections))

    def test_phase2_bfs_timeline_pruning_and_abstention_gate(self) -> None:
        nodes, edges = self._sample_nodes_and_edges()

        # 1. 相关查询：应命中失眠考研连通分量，并确定性剪枝至 <= 4 个节点（保留最早起因 m1 + 最新 m5），且剔除孤立电影节点 m_iso
        res_hit = retrieve_memory_timelines(
            "明天上考场好紧张，怕又睡不着",
            nodes,
            edges,
            query_embedding=[0.95, 0.31, 0.0, 0.0],
            sim_threshold=0.45,
            max_nodes_per_timeline=4,
            use_vectors=True,
        )
        self.assertFalse(res_hit.abstained)
        self.assertEqual(len(res_hit.timelines), 1)
        tl = res_hit.timelines[0]
        tl_ids = [n.id for n in tl.nodes]
        self.assertEqual(len(tl_ids), 4)
        self.assertEqual(tl_ids[0], "m1")   # 保留最早起因
        self.assertEqual(tl_ids[-1], "m5")  # 保留最新演变
        self.assertNotIn("m_iso", tl_ids)   # 自动剔除无关孤立节点
        self.assertIn("Changed", tl.formatted_text)
        self.assertLess(res_hit.elapsed_ms, 50.0)

        # 2. 无关闲聊：向量正交，门控必须拒召（abstained=True）
        res_abstain = retrieve_memory_timelines(
            "今天食堂的红烧肉真好吃",
            nodes,
            edges,
            query_embedding=[0.0, 0.0, 0.0, 1.0],
            sim_threshold=0.45,
            use_vectors=True,
        )
        self.assertTrue(res_abstain.abstained)
        self.assertEqual(res_abstain.timelines, [])
        self.assertEqual(res_abstain.prompt_block, "")

    def test_db_persistence_timelines_and_cascade_delete(self) -> None:
        async def _run():
            engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

            t0 = datetime(2026, 11, 10, 22, 0, tzinfo=CN_TZ)
            async with SessionLocal() as db:
                user = User(id="u1", phone="13800138000", password_hash="x", nickname="测试主人")
                db.add(user)
                await db.flush()

                m1 = Memory(
                    id="m_old",
                    user_id="u1",
                    type="ongoing_stress",
                    content="连续熬夜复习导致失眠焦虑",
                    importance=0.85,
                    embedding=[1.0, 0.0],
                    status="active",
                    created_at=t0,
                )
                db.add(m1)
                await db.commit()

                # 通过 validate + persist_graph_update 落库新节点与 Changed 边
                msgs = [HistoryMessage(role="user", content="考试结束了，现在终于不再失眠，睡得特别香。")]
                cat = build_evidence_catalog("s2", msgs)
                eid = cat[0]["evidence_id"]
                update = validate_theanine_graph_updates(
                    {
                        "new_nodes": [
                            {
                                "temp_id": "N1",
                                "memory_type": "ongoing_goal",
                                "content": "考试结束，睡眠恢复香甜",
                                "importance": 0.80,
                                "evidence_ids": [eid],
                            }
                        ],
                        "edges": [
                            {
                                "src_memory_id": "m_old",
                                "dst_ref": "N1",
                                "relation_type": "Changed",
                                "evidence_ids": [eid],
                            }
                        ],
                    },
                    [MemoryItem(id="m_old", type="ongoing_stress", content=m1.content, importance=0.85, created_at=t0)],
                    cat,
                    session_id="s2",
                    now=t0 + timedelta(days=10),
                )
                saved_nodes, saved_edges = await persist_graph_update(db, "u1", update)
                await db.commit()
                self.assertEqual(len(saved_nodes), 1)
                self.assertEqual(len(saved_edges), 1)

                # 查询用户时间线视图
                timelines = await list_user_timelines(db, "u1")
                self.assertEqual(len(timelines), 1)
                self.assertEqual(timelines[0]["node_count"], 2)
                self.assertIn("Changed", timelines[0]["formatted_text"])

                # 测试一键级联遗忘：删除旧节点 -> 清向量 + 级联删边
                m_old_row = await db.get(Memory, "m_old")
                assert m_old_row is not None
                removed = await cascade_delete_memory(db, "u1", m_old_row)
                await db.commit()
                self.assertEqual(removed, 1)
                self.assertIsNone(m_old_row.embedding)

                rem_nodes, rem_edges = await load_user_memory_graph(db, "u1")
                self.assertEqual(len(rem_nodes), 1)
                self.assertEqual(len(rem_edges), 0)

            await engine.dispose()

        asyncio.run(_run())

    def test_wf1_timelines_injection_and_guest_isolation(self) -> None:
        from app.workflows.contracts import SpeakerContext, WF1Input  # noqa: PLC0415
        from app.workflows.conversation_workflow import ConversationWorkflow  # noqa: PLC0415
        from app.workflows.llm_client import AsyncLLMClient  # noqa: PLC0415

        nodes, edges = self._sample_nodes_and_edges()
        wf = ConversationWorkflow(llm_client=AsyncLLMClient([]))

        # 主人身份：正常放行且可拼装时间线上下文
        req_owner = WF1Input(
            request_id="req_owner",
            user_id="u1",
            session_id="s1",
            message="明天就要考数学了好紧张",
            memories=nodes,
            memory_edges=edges,
            speaker_context=SpeakerContext(role="owner", display_name="主人", verified_owner=True),
        )
        self.assertFalse(wf._is_privacy_isolated(req_owner))
        tl_res = retrieve_memory_timelines(
            req_owner.message,
            req_owner.memories,
            req_owner.memory_edges,
            query_embedding=[0.95, 0.31, 0.0, 0.0],
            sim_threshold=0.45,
        )
        msgs, _ = wf._compose_llm_messages(req_owner, None, None, timeline_result=tl_res)
        self.assertIn("记忆演变时间线", msgs[0]["content"])
        self.assertIn("Changed", msgs[0]["content"])

        # 访客身份：物理隔离，System Prompt 中绝不出现任何主人记忆
        req_guest = req_owner.model_copy(
            update={"is_guest": True, "speaker_context": SpeakerContext(role="guest")}
        )
        self.assertTrue(wf._is_privacy_isolated(req_guest))
        msgs_guest, _ = wf._compose_llm_messages(req_guest, None, None, timeline_result=tl_res)
        self.assertNotIn("考研临近", msgs_guest[0]["content"])
        self.assertNotIn("记忆演变时间线", msgs_guest[0]["content"])


if __name__ == "__main__":
    unittest.main()
