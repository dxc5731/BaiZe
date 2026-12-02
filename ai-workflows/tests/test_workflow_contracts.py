"""WF1 / WF2 / WF3 契约与 Mock 入口独立验证测试（零数据库依赖）。"""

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
    ConversationWorkflow,
    ProfileWorkflow,
    StarArchiveWorkflow,
    WF1Event,
    WF1Input,
    WF2Input,
    WF2Result,
    WF2StarPayload,
    WF3Input,
    WF3ProfileResult,
)
from app.workflows.contracts import HistoryMessage, MemoryItem  # noqa: E402

WF1_EVENT_ADAPTER = TypeAdapter(WF1Event)


class WorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    def test_examples_json_validate_cleanly(self) -> None:
        wf1_in = WF1Input.model_validate(self.examples["wf1_input"])
        self.assertEqual(wf1_in.request_id, "req-20261202-0001")

        for key in ("wf1_stream_events_normal", "wf1_stream_events_timeout_fallback"):
            parsed = [WF1_EVENT_ADAPTER.validate_python(item) for item in self.examples[key]]
            self.assertEqual(parsed[0].event, "meta")
            self.assertEqual(parsed[-1].event, "response_meta")

        wf2_in = WF2Input.model_validate(self.examples["wf2_input"])
        self.assertEqual(len(wf2_in.messages), 2)

        wf2_archived = WF2Result.model_validate(self.examples["wf2_result_archived"])
        self.assertTrue(wf2_archived.archived)
        self.assertIsNotNone(wf2_archived.star)
        self.assertEqual(wf2_archived.star.star_host, "虚")

        wf2_skipped = WF2Result.model_validate(self.examples["wf2_result_skipped"])
        self.assertFalse(wf2_skipped.archived)
        self.assertIsNone(wf2_skipped.star)

        wf3_in = WF3Input.model_validate(self.examples["wf3_input"])
        self.assertEqual(wf3_in.trigger, "star_archived")

        wf3_ok = WF3ProfileResult.model_validate(self.examples["wf3_result_ok"])
        self.assertEqual(wf3_ok.status, "ok")
        self.assertIsNotNone(wf3_ok.portrait)

        wf3_failed = WF3ProfileResult.model_validate(self.examples["wf3_result_failed"])
        self.assertEqual(wf3_failed.status, "failed")
        self.assertIsNone(wf3_failed.portrait)

    def test_extra_fields_ignored_and_memory_type_normalized(self) -> None:
        payload = dict(self.examples["wf1_input"])
        payload["future_unknown_field"] = {"v": 2}
        wf1_in = WF1Input.model_validate(payload)
        self.assertEqual(wf1_in.user_id, self.examples["wf1_input"]["user_id"])

        mem = MemoryItem.model_validate(
            {"type": "preference", "content": "喜欢清晨散步", "importance": 0.6}
        )
        self.assertEqual(mem.type, "explicit_preference")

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

    def test_wf1_stream_normal_safety_and_error_fallback(self) -> None:
        wf = ConversationWorkflow()

        async def collect(req: WF1Input):
            return [evt async for evt in wf.stream(req)]

        # 1. 正常流式
        normal_req = WF1Input.model_validate(self.examples["wf1_input"])
        events = asyncio.run(collect(normal_req))
        self.assertEqual(events[0].event, "meta")
        self.assertEqual(events[-1].event, "response_meta")
        text_chunks = [e.text for e in events if e.event == "text_delta"]
        self.assertGreaterEqual(len(text_chunks), 1)
        self.assertEqual(events[-1].action_card_code, "AC-BREATHE-478")
        self.assertFalse(events[-1].degraded)

        # 验证 to_sse_item 输出的 text_delta 字段为 `text`
        first_delta = next(e for e in events if e.event == "text_delta").to_sse_item()
        self.assertEqual(first_delta["event"], "text_delta")
        self.assertIn("text", first_delta["data"])

        # 2. 红旗安全硬拦截
        risk_req = normal_req.model_copy(update={"message": "我真的不想活了"})
        risk_events = asyncio.run(collect(risk_req))
        self.assertEqual(risk_events[-1].event, "response_meta")
        self.assertEqual(risk_events[-1].risk_level, "high")
        self.assertTrue(risk_events[-1].safety_intercepted)
        self.assertIsNone(risk_events[-1].action_card_code)

        # 3. 内部异常兜底不抛出未捕获异常
        class BrokenWF1(ConversationWorkflow):
            def _build_mock_chunks(self, req: WF1Input):
                raise RuntimeError("simulated llm failure")

        async def collect_broken():
            return [evt async for evt in BrokenWF1().stream(normal_req)]

        broken_events = asyncio.run(collect_broken())
        names = [e.event for e in broken_events]
        self.assertEqual(names, ["meta", "error", "text_delta", "response_meta"])
        self.assertTrue(broken_events[-1].degraded)
        self.assertEqual(broken_events[-1].error_code, "llm_failed")

    def test_wf2_archive_guest_control_only_and_degraded(self) -> None:
        wf = StarArchiveWorkflow()
        req = WF2Input.model_validate(self.examples["wf2_input"])

        res = asyncio.run(wf.run(req))
        self.assertEqual(res.status, "ok")
        self.assertTrue(res.archived)
        self.assertIsNotNone(res.star)
        self.assertEqual(res.star.four_symbol, "xuanwu")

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

        degraded_res = asyncio.run(BrokenWF2().run(req))
        self.assertEqual(degraded_res.status, "degraded")
        self.assertTrue(degraded_res.archived)
        self.assertEqual(degraded_res.error_code, "llm_failed")
        self.assertIsNotNone(degraded_res.star)

    def test_wf3_profile_normal_and_failed(self) -> None:
        wf = ProfileWorkflow()
        req = WF3Input.model_validate(self.examples["wf3_input"])

        res = asyncio.run(wf.run(req))
        self.assertEqual(res.status, "ok")
        self.assertIsNotNone(res.portrait)
        self.assertIn("牛奶", res.config_suggestions.suggested_ignore_foods)
        # star_archived 场景不主动建议覆盖人设/天平
        self.assertIsNone(res.config_suggestions.initial_personality_tone)

        quiz_req = req.model_copy(update={"trigger": "onboarding_quiz"})
        quiz_res = asyncio.run(wf.run(quiz_req))
        self.assertEqual(quiz_res.config_suggestions.initial_personality_tone, "gentle")
        self.assertEqual(quiz_res.config_suggestions.initial_empathy_ratio, 70)


if __name__ == "__main__":
    unittest.main()
