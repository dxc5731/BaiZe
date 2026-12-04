"""Empathy v15 中文移植内核不变量测试（九维/v10 自杀边界/情境 v6 时间态/K000~K005/fixed_5）。"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.workflows.contracts import HistoryMessage, MemoryItem  # noqa: E402
from app.workflows.empathy_kernel import (  # noqa: E402
    NINE_DIMENSIONS,
    build_evidence_catalog,
    resolve_evidence_ids,
    retrieve_guidance_rules,
    retrieve_relevant_memories,
    searchable_zh,
    should_trigger_fixed5,
    validate_and_apply_fixed5_memories,
    validate_nine_dimensions,
    validate_situation,
)


def _empty_nine_raw() -> dict:
    raw = {dim: {"value": None, "status": "no_evidence", "supports": []} for dim in NINE_DIMENSIONS}
    raw["suicidal_ideation"]["evidence_types"] = []
    return raw


class EmpathyKernelTests(unittest.TestCase):
    def test_evidence_catalog_chinese_splitting_and_strict_resolution(self) -> None:
        msgs = [
            HistoryMessage(role="user", content="最近总是睡不好，但是白天还得硬撑着加班。"),
            HistoryMessage(role="assistant", content="听起来很辛苦，要不要试试休息？"),
            HistoryMessage(role="user", content="我昨天散了会儿步，感觉稍微缓了点。"),
        ]
        catalog = build_evidence_catalog("sess-1", msgs)
        # 仅包含 user 发言，绝不收录 assistant 句子
        self.assertTrue(all(r["message_index"] in {0, 2} for r in catalog))
        quotes = [r["quote"] for r in catalog]
        self.assertTrue(any("睡不好" in q for q in quotes))
        self.assertTrue(any("硬撑着加班" in q for q in quotes))
        self.assertFalse(any("听起来很辛苦" in q for q in quotes))

        with self.assertRaises(ValueError):
            resolve_evidence_ids(["E_NON_EXISTENT"], catalog, required=True)
        with self.assertRaises(ValueError):
            resolve_evidence_ids([catalog[0]["evidence_id"], catalog[0]["evidence_id"]], catalog)

    def test_nine_dimensions_4state_and_v10_suicide_boundary(self) -> None:
        msgs = [
            HistoryMessage(role="user", content="连续一周入睡困难，我特别害怕得绝症会死，我还想好好活着。"),
        ]
        catalog = build_evidence_catalog("sess-v10", msgs)
        eid = catalog[0]["evidence_id"]

        # 1. 正常 measured sleep_disorder + v10 fear_of_death 标注（suicidal_ideation 为 no_evidence/null）
        raw_ok = _empty_nine_raw()
        raw_ok["sleep_disorder"] = {
            "value": 0.65,
            "status": "measured",
            "supports": [{"evidence_id": eid, "role": "current", "reason": "明确提到连续一周入睡困难"}],
        }
        raw_ok["suicidal_ideation"] = {
            "value": None,
            "status": "no_evidence",
            "supports": [],
            "evidence_types": [{"evidence_id": eid, "kind": "fear_of_death"}],
        }
        dims, errors, assessments = validate_nine_dimensions(raw_ok, catalog)
        self.assertEqual(errors, {})
        self.assertEqual(dims["sleep_disorder"]["status"], "measured")
        self.assertEqual(dims["sleep_disorder"]["value"], 0.65)
        self.assertEqual(dims["suicidal_ideation"]["status"], "no_evidence")
        self.assertIsNone(dims["suicidal_ideation"]["value"])
        self.assertEqual(assessments[0]["kind"], "fear_of_death")

        # 2. v10 硬拦截测试：若模型把 fear_of_death 错标成正向 suicidal_ideation，必须报错并置 llm_failed，且不影响兄弟维度
        raw_bad = _empty_nine_raw()
        raw_bad["sleep_disorder"] = raw_ok["sleep_disorder"]
        raw_bad["suicidal_ideation"] = {
            "value": 0.3,
            "status": "measured",
            "supports": [{"evidence_id": eid, "role": "current", "reason": "提到死字"}],
            "evidence_types": [{"evidence_id": eid, "kind": "fear_of_death"}],
        }
        dims2, errors2, _ = validate_nine_dimensions(raw_bad, catalog)
        self.assertIn("suicidal_ideation", errors2)
        self.assertEqual(dims2["suicidal_ideation"]["status"], "llm_failed")
        self.assertIsNone(dims2["suicidal_ideation"]["value"])
        # 兄弟维度 sleep_disorder 必须完整保留
        self.assertEqual(dims2["sleep_disorder"]["status"], "measured")

        # 3. 无证据的 0 分必须被拒绝（measured 0 必须有 denial/recovery 证据）
        raw_zero = _empty_nine_raw()
        raw_zero["fatigue"] = {
            "value": 0.0,
            "status": "measured",
            "supports": [{"evidence_id": eid, "role": "current", "reason": "未提及疲惫"}],
        }
        dims3, errors3, _ = validate_nine_dimensions(raw_zero, catalog)
        self.assertIn("fatigue", errors3)
        self.assertEqual(dims3["fatigue"]["status"], "llm_failed")

    def test_situation_v6_temporal_derivation_and_tried_guard(self) -> None:
        msgs = [
            HistoryMessage(role="user", content="上周开始项目上线压力特别大，每天加班。"),
            HistoryMessage(role="assistant", content="这段时间确实很消耗精力。"),
            HistoryMessage(role="user", content="今晚还是睡不着，你能给我点具体建议吗？我打算明天去跑步。"),
        ]
        catalog = build_evidence_catalog("sess-sit", msgs)
        old_eid = next(r["evidence_id"] for r in catalog if r["message_index"] == 0)
        new_eid = next(r["evidence_id"] for r in catalog if r["message_index"] == 2 and "睡不着" in r["quote"])
        plan_eid = next(r["evidence_id"] for r in catalog if r["message_index"] == 2 and "打算明天去跑步" in r["quote"])

        raw_sit = {
            "fields": {
                "emotion": [
                    {
                        "text": "疲惫焦躁",
                        "evidence_ids": [new_eid],
                        "status": "inferred",
                        "time": "active",
                        "reason": "末轮表达依然睡不着",
                    }
                ],
                "topic": [
                    {
                        "text": "项目加班压力",
                        "evidence_ids": [old_eid],
                        "status": "explicit",
                        "time": "active",
                        "reason": "前序轮次提到的持续压力",
                    },
                    {
                        "text": "夜间失眠",
                        "evidence_ids": [new_eid],
                        "status": "explicit",
                        "time": "active",
                        "reason": "末轮明确表达睡不着",
                    },
                ],
                "need": [
                    {
                        "text": "advice",
                        "evidence_ids": [new_eid],
                        "status": "explicit",
                        "time": "active",
                        "reason": "末轮明确询问具体建议",
                    }
                ],
                "expression_style": [],
                "goal": [
                    {
                        "text": "获得今晚助眠建议",
                        "evidence_ids": [new_eid],
                        "status": "explicit",
                        "time": "active",
                        "reason": "当前单轮请求建议",
                        "goal_scope": "conversational",
                    }
                ],
                "constraints": [],
                "tried": [],
                "unsolved": [
                    {
                        "text": "持续睡不着",
                        "evidence_ids": [new_eid],
                        "status": "explicit",
                        "time": "active",
                        "reason": "末轮明确尚未缓解",
                    }
                ],
            },
            "planned_actions": [
                {
                    "text": "打算明天去跑步",
                    "evidence_ids": [plan_eid],
                    "status": "explicit",
                    "time": "active",
                    "reason": "用户表达未来计划",
                }
            ],
            "preferences": [],
            "response_style": "先简短共情失眠困扰，再给 1~2 条今晚即可执行的放松建议。",
            "should_ask_question": False,
            "question_goal": None,
        }

        validated = validate_situation(raw_sit, catalog, msgs)
        topics = validated["atoms"]["topic"]
        # v6 时间态推导：仅命中旧轮次 -> continuing；命中最新轮次 -> current
        self.assertEqual(topics[0]["time"], "continuing")
        self.assertEqual(topics[1]["time"], "current")
        self.assertEqual(validated["need_code"], "advice")
        self.assertEqual(len(validated["fact_vs_inference"]["facts"]), 2)

        # tried 字段必须拒绝计划性语句“打算明天去跑步”
        bad_sit = dict(raw_sit)
        bad_fields = dict(raw_sit["fields"])
        bad_fields["tried"] = [
            {
                "text": "已经跑步了",
                "evidence_ids": [plan_eid],
                "status": "explicit",
                "time": "active",
                "reason": "误把计划当已完成",
            }
        ]
        bad_sit["fields"] = bad_fields
        with self.assertRaisesRegex(ValueError, "proposed_or_hypothetical_action_is_not_tried"):
            validate_situation(bad_sit, catalog, msgs)

    def test_chinese_guidance_rules_negation_and_scoring(self) -> None:
        # 已解决与不需要建议必须被过滤，最终兜底 K000
        self.assertEqual(searchable_zh("我已经不再失眠了，不需要建议"), "")
        fallback_res = retrieve_guidance_rules("我已经不再失眠了，不需要建议")
        self.assertTrue(fallback_res["fallback_used"])
        self.assertEqual(fallback_res["hits"][0]["id"], "K000")
        self.assertEqual(fallback_res["hits"][0]["score"], 0.4)

        # 否定中的“还没解决”必须保留并命中 K005 + K002（至多 top-2）
        res = retrieve_guidance_rules("项目加班压力还没解决，依然失眠睡不好，白天太累没精神")
        self.assertFalse(res["fallback_used"])
        self.assertLessEqual(len(res["hits"]), 2)
        hit_ids = [h["id"] for h in res["hits"]]
        self.assertIn("K005", hit_ids)
        self.assertGreater(res["hits"][0]["score"], 0.55)

    def test_fixed5_memory_state_machine_and_retrieval(self) -> None:
        # 5 轮对话对触发判断
        pairs_4 = [HistoryMessage(role="user" if i % 2 == 0 else "assistant", content=f"第{i}句") for i in range(8)]
        pairs_5 = [HistoryMessage(role="user" if i % 2 == 0 else "assistant", content=f"第{i}句") for i in range(10)]
        self.assertFalse(should_trigger_fixed5(pairs_4))
        self.assertTrue(should_trigger_fixed5(pairs_5))

        msgs = [
            HistoryMessage(role="user", content="答辩已经结束了，终于不再为此焦虑了；不过最近改成更喜欢晚饭后散步。"),
        ]
        catalog = build_evidence_catalog("sess-m", msgs)
        eid_resolved = next(r["evidence_id"] for r in catalog if "已经结束了" in r["quote"])
        eid_pref = next(r["evidence_id"] for r in catalog if "更喜欢晚饭后散步" in r["quote"])

        existing = [
            MemoryItem(type="ongoing_stress", content="近期毕业答辩压力大", importance=0.8, status="active"),
            MemoryItem(type="explicit_preference", content="喜欢早上喝冰美式", importance=0.7, status="active"),
            MemoryItem(type="ongoing_goal", content="保持每周运动三次", importance=0.75, status="active"),
        ]

        raw_mem = {
            "memories": [
                {
                    "memory_type": "explicit_preference",
                    "content": "喜欢晚饭后散步放松",
                    "importance": 0.72,
                    "evidence_ids": [eid_pref],
                    "persistence_reason": "明确稳定生活偏好",
                },
                {
                    # importance < 0.6 应被静默过滤，不入 active
                    "memory_type": "repeated_event",
                    "content": "偶尔晚起",
                    "importance": 0.4,
                    "evidence_ids": [eid_pref],
                    "persistence_reason": "重要度不足",
                },
            ],
            "state_changes": [
                {
                    "previous_content": "近期毕业答辩压力大",
                    "status": "resolved",
                    "evidence_ids": [eid_resolved],
                    "replacement_content": None,
                    "reason": "用户明确说答辩已经结束不再焦虑",
                }
            ],
        }

        active, archived, errors = validate_and_apply_fixed5_memories(
            raw_mem, existing, catalog, session_id="sess-m"
        )
        self.assertEqual(errors, [])
        # 答辩压力被显式归档
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].content, "近期毕业答辩压力大")
        self.assertEqual(archived[0].status, "archived")
        # 未提及的旧记忆（运动目标、早起冰美式偏好）必须保留，遗漏永不删除！
        active_contents = {m.content for m in active}
        self.assertIn("保持每周运动三次", active_contents)
        self.assertIn("喜欢早上喝冰美式", active_contents)
        self.assertIn("喜欢晚饭后散步放松", active_contents)
        self.assertNotIn("偶尔晚起", active_contents)

        # 相关性检索返回 top-2
        recalled = retrieve_relevant_memories("晚饭后想出去散步", active, limit=2)
        self.assertEqual(len(recalled), 2)
        self.assertEqual(recalled[0].content, "喜欢晚饭后散步放松")


if __name__ == "__main__":
    unittest.main()
