"""WF1 / WF2 / WF3 契约 v1 与 Mock 入口独立验证测试（零数据库依赖）。"""

import asyncio
import json
import sys
import unittest
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
EXAMPLES_PATH = REPO_ROOT / "ai-workflows" / "contracts" / "examples.json"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.workflows import (  # noqa: E402
    CONTRACT_VERSION,
    AsyncLLMClient,
    ConversationWorkflow,
    ProfileWorkflow,
    StarArchiveWorkflow,
    WF1Event,
    WF1Input,
    WF1SideEffect,
    WF2Input,
    WF2Result,
    WF2StarPayload,
    WF3Input,
    WF3ProfileResult,
)
from app.workflows.contracts import HistoryMessage, MemoryItem  # noqa: E402

WF1_EVENT_ADAPTER = TypeAdapter(WF1Event)
WF1_SIDE_EFFECT_LIST_ADAPTER = TypeAdapter(list[WF1SideEffect])


class WorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    def test_examples_json_validate_cleanly(self) -> None:
        self.assertEqual(self.examples["contract_version"], CONTRACT_VERSION)

        # 最小必填 WF1Input 与全量 WF1Input
        wf1_min = WF1Input.model_validate(self.examples["wf1_input_minimal"])
        self.assertEqual(wf1_min.channel, "app")
        self.assertEqual(wf1_min.history, [])

        wf1_in = WF1Input.model_validate(self.examples["wf1_input"])
        self.assertEqual(wf1_in.request_id, "req-20261202-0001")

        # 全部 5 类 side_effects 示例校验
        side_effects = WF1_SIDE_EFFECT_LIST_ADAPTER.validate_python(
            self.examples["wf1_side_effects_all_types"]
        )
        self.assertEqual(
            [e.type for e in side_effects],
            [
                "rename_wake_word",
                "create_reminder",
                "set_vision_privacy",
                "play_audio",
                "request_hd_capture",
            ],
        )

        # 正常流与首字前降级流：以 response_meta 收尾，且绝不同时出现 error
        for key in ("wf1_stream_events_normal", "wf1_stream_events_timeout_fallback"):
            parsed = [WF1_EVENT_ADAPTER.validate_python(item) for item in self.examples[key]]
            names = [e.event for e in parsed]
            self.assertEqual(names[0], "meta")
            self.assertEqual(names[-1], "response_meta")
            self.assertNotIn("error", names)

        # 流式中途报错：以 error 收尾，且绝不出现 response_meta
        mid_err = [
            WF1_EVENT_ADAPTER.validate_python(item)
            for item in self.examples["wf1_stream_events_midstream_error"]
        ]
        mid_names = [e.event for e in mid_err]
        self.assertEqual(mid_names, ["meta", "text_delta", "error"])
        self.assertNotIn("response_meta", mid_names)
        self.assertTrue(mid_err[-1].partial)

        # WF2
        wf2_in = WF2Input.model_validate(self.examples["wf2_input"])
        self.assertEqual(len(wf2_in.messages), 2)

        wf2_archived = WF2Result.model_validate(self.examples["wf2_result_archived"])
        self.assertTrue(wf2_archived.archived)
        self.assertIsNotNone(wf2_archived.star)
        self.assertEqual(wf2_archived.star.star_host, "虚")
        self.assertIsInstance(wf2_archived.star.classic_note, str)
        self.assertIsInstance(wf2_archived.star.care_note, str)
        self.assertEqual(len(wf2_archived.memories), 1)

        wf2_skipped = WF2Result.model_validate(self.examples["wf2_result_skipped"])
        self.assertFalse(wf2_skipped.archived)
        self.assertIsNone(wf2_skipped.star)

        # WF3（含 {trigger, quiz} 透传与 list 形式 config_suggestions）
        wf3_quiz = WF3Input.model_validate(self.examples["wf3_input_onboarding_quiz"])
        self.assertEqual(wf3_quiz.trigger, "onboarding_quiz")
        self.assertIsInstance(wf3_quiz.quiz, dict)

        wf3_in = WF3Input.model_validate(self.examples["wf3_input"])
        self.assertEqual(wf3_in.trigger, "star_archived")

        wf3_ok = WF3ProfileResult.model_validate(self.examples["wf3_result_ok"])
        self.assertEqual(wf3_ok.status, "ok")
        self.assertIsNotNone(wf3_ok.portrait)
        self.assertIsInstance(wf3_ok.config_suggestions, list)
        self.assertEqual(wf3_ok.config_suggestions[0].field, "ignore_foods")

        wf3_failed = WF3ProfileResult.model_validate(self.examples["wf3_result_failed"])
        self.assertEqual(wf3_failed.status, "failed")
        self.assertIsNone(wf3_failed.portrait)
        self.assertEqual(wf3_failed.config_suggestions, [])

    def test_extra_fields_ignored_and_aliases_work(self) -> None:
        payload = dict(self.examples["wf1_input"])
        payload["future_unknown_field"] = {"v": 2}
        wf1_in = WF1Input.model_validate(payload)
        self.assertEqual(wf1_in.user_id, self.examples["wf1_input"]["user_id"])

        mem = MemoryItem.model_validate(
            {"type": "preference", "content": "喜欢清晨散步", "importance": 0.6}
        )
        self.assertEqual(mem.type, "explicit_preference")

        # WF2Result 兼容旧别名 memory_updates -> memories
        wf2_alias = dict(self.examples["wf2_result_archived"])
        wf2_alias["memory_updates"] = wf2_alias.pop("memories")
        parsed = WF2Result.model_validate(wf2_alias)
        self.assertEqual(len(parsed.memories), 1)

    def test_wf2_star_host_must_match_four_symbol(self) -> None:
        bad_star = dict(self.examples["wf2_result_archived"]["star"])
        bad_star["four_symbol"] = "xuanwu"
        bad_star["star_host"] = "角"  # 角属苍龙，不属玄武
        with self.assertRaises(ValidationError):
            WF2StarPayload.model_validate(bad_star)

    def test_wf1_backward_compat_generate(self) -> None:
        wf = ConversationWorkflow()
        reply = asyncio.run(wf.generate("今天有点累"))
        self.assertEqual(reply.text, wf.mock_reply("今天有点累"))
        self.assertEqual(reply.emotion, "calm")

    def test_wf1_stream_normal_safety_fallback_and_midstream_error(self) -> None:
        offline = AsyncLLMClient([])
        wf = ConversationWorkflow(llm_client=offline)

        async def collect(workflow: ConversationWorkflow, req: WF1Input):
            return [evt async for evt in workflow.stream(req)]

        # 1. 正常流式 + to_sse_item 返回 dict 结构验证
        normal_req = WF1Input.model_validate(self.examples["wf1_input"])
        events = asyncio.run(collect(wf, normal_req))
        self.assertEqual(events[0].event, "meta")
        self.assertEqual(events[-1].event, "response_meta")
        self.assertIsInstance(events[-1].side_effects, list)
        self.assertEqual(events[-1].action_card_code, "AC-BREATHE-478")

        sse_item = next(e for e in events if e.event == "text_delta").to_sse_item()
        self.assertIsInstance(sse_item, dict)
        self.assertEqual(set(sse_item.keys()), {"event", "data"})
        self.assertEqual(sse_item["event"], "text_delta")
        self.assertIn("text", sse_item["data"])
        self.assertNotIn("event", sse_item["data"])

        # 2. 红旗安全硬拦截
        risk_req = normal_req.model_copy(update={"message": "我真的不想活了"})
        risk_events = asyncio.run(collect(wf, risk_req))
        self.assertEqual(risk_events[-1].event, "response_meta")
        self.assertEqual(risk_events[-1].risk_level, "high")
        self.assertTrue(risk_events[-1].safety_intercepted)
        self.assertIsNone(risk_events[-1].action_card_code)

        # 3. 首字前失败：不发 error，直接兜底 text_delta + response_meta(degraded=True)
        class PreTextBrokenWF1(ConversationWorkflow):
            def _build_mock_chunks(self, req: WF1Input):
                raise RuntimeError("pre-text llm failure")

        pre_events = asyncio.run(collect(PreTextBrokenWF1(llm_client=offline), normal_req))
        self.assertEqual([e.event for e in pre_events], ["meta", "text_delta", "response_meta"])
        self.assertTrue(pre_events[-1].degraded)
        self.assertEqual(pre_events[-1].error_code, "llm_failed")

        # 4. 流式中途失败：仅发 error(partial=True)，绝不同时发 response_meta
        class MidStreamBrokenWF1(ConversationWorkflow):
            async def _iter_text_chunks(self, chunks: list[str]):
                yield chunks[0]
                raise RuntimeError("mid-stream disconnect")

        mid_events = asyncio.run(collect(MidStreamBrokenWF1(llm_client=offline), normal_req))
        self.assertEqual([e.event for e in mid_events], ["meta", "text_delta", "error"])
        self.assertTrue(mid_events[-1].partial)
        self.assertFalse(mid_events[-1].retryable)

    def test_wf2_archive_guest_control_only_and_degraded(self) -> None:
        offline = AsyncLLMClient([])
        wf = StarArchiveWorkflow(llm_client=offline)
        req = WF2Input.model_validate(self.examples["wf2_input"])

        res = asyncio.run(wf.run(req))
        self.assertEqual(res.status, "ok")
        self.assertTrue(res.archived)
        self.assertIsNotNone(res.star)
        self.assertEqual(res.star.four_symbol, "xuanwu")
        self.assertIsInstance(res.star.care_note, str)
        self.assertEqual(len(res.memories), 1)

        guest_res = asyncio.run(wf.run(req.model_copy(update={"is_guest": True})))
        self.assertFalse(guest_res.archived)
        self.assertEqual(guest_res.reason, "guest_session")

        short_req = req.model_copy(
            update={"messages": [HistoryMessage(role="user", content="调小音量")]}
        )
        short_res = asyncio.run(wf.run(short_req))
        self.assertFalse(short_res.archived)
        self.assertEqual(short_res.reason, "control_only")

        class BrokenWF2(StarArchiveWorkflow):
            def _classify_mock(self, combined_text: str):
                raise RuntimeError("simulated wf2 llm error")

        degraded_res = asyncio.run(BrokenWF2(llm_client=offline).run(req))
        self.assertEqual(degraded_res.status, "degraded")
        self.assertTrue(degraded_res.archived)
        self.assertEqual(degraded_res.error_code, "llm_failed")
        self.assertIsInstance(degraded_res.star.care_note, str)

    def test_wf3_profile_normal_and_onboarding_quiz(self) -> None:
        wf = ProfileWorkflow(llm_client=AsyncLLMClient([]))
        req = WF3Input.model_validate(self.examples["wf3_input"])

        res = asyncio.run(wf.run(req))
        self.assertEqual(res.status, "ok")
        self.assertIsNotNone(res.portrait)
        self.assertIsInstance(res.config_suggestions, list)
        self.assertEqual(res.config_suggestions[0].field, "ignore_foods")
        self.assertEqual(res.config_suggestions[0].value, "牛奶")

        quiz_req = WF3Input.model_validate(self.examples["wf3_input_onboarding_quiz"])
        quiz_res = asyncio.run(wf.run(quiz_req))
        fields = [s.field for s in quiz_res.config_suggestions]
        self.assertIn("personality_tone", fields)
        self.assertIn("empathy_ratio", fields)


if __name__ == "__main__":
    unittest.main()
