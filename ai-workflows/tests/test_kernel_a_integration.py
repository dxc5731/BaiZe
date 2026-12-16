"""WF1 主仓工作流与算法协作 A 侧内核（kernel_a）端到端集成验收测试。"""

from __future__ import annotations

import asyncio
import unittest

from app.workflows.contracts import DeviceContext, MultimodalInput, WF1Input, WF1ResponseMetaEvent, WF1TextDeltaEvent
from app.workflows.conversation_workflow import ConversationWorkflow
from app.workflows.llm_client import AsyncLLMClient


def _collect_events(workflow: ConversationWorkflow, req: WF1Input):
    async def _run():
        return [ev async for ev in workflow.stream(req)]

    return asyncio.run(_run())


class KernelAWorkflowIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        # 强制离线模式（零外部 API Key），纯测主链路集成
        self.wf = ConversationWorkflow(llm_client=AsyncLLMClient(providers=[]))

    def test_wf1_emits_6d_state_snapshot_on_multimodal_turn(self) -> None:
        req = WF1Input(
            request_id="req_ka_normal",
            user_id="u_ka_1",
            session_id="sess_ka_1",
            message="明天答辩有点紧张，心慌慌的",
            device_context=DeviceContext(device_id="dev_1", online=True, heart_rate_bpm=112),
            multimodal=MultimodalInput(paralinguistic_tag="tense"),
        )
        events = _collect_events(self.wf, req)
        meta = next(e for e in events if isinstance(e, WF1ResponseMetaEvent))
        self.assertIsNotNone(meta.state_snapshot)
        snap = meta.state_snapshot or {}
        self.assertEqual(snap["user_id"], "u_ka_1")
        self.assertEqual(snap["risk_level"], "normal")
        self.assertTrue(snap["readiness"]["d1"])
        self.assertTrue(snap["readiness"]["d2"])
        self.assertEqual(snap["d2"]["label"], "high_load")
        self.assertEqual(meta.conflict_policy, "normal")

    def test_wf1_mind_body_conflict_triggers_ask_only_clarification(self) -> None:
        req = WF1Input(
            request_id="req_ka_conflict",
            user_id="u_ka_2",
            session_id="sess_ka_2",
            message="我没事，挺好的，不用担心",
            device_context=DeviceContext(device_id="dev_2", online=True, heart_rate_bpm=116),
        )
        events = _collect_events(self.wf, req)
        text = "".join(e.text for e in events if isinstance(e, WF1TextDeltaEvent))
        meta = next(e for e in events if isinstance(e, WF1ResponseMetaEvent))

        self.assertEqual(meta.conflict_policy, "ask_only_no_verdict")
        self.assertIsNotNone(meta.state_snapshot)
        snap = meta.state_snapshot or {}
        self.assertFalse(snap["readiness"]["d1"])
        self.assertFalse(snap["readiness"]["d2"])
        self.assertEqual(snap["d1"]["label"], "conflict_ask_only")
        # 离线回复遵循“只发问不裁决”，以温和澄清问句回应
        self.assertIn("心率", text)
        self.assertIn("？", text)

    def test_wf1_physio_critical_triggers_medical_circuit_breaker(self) -> None:
        req = WF1Input(
            request_id="req_ka_physio_crit",
            user_id="u_ka_3",
            session_id="sess_ka_3",
            message="刚刚感觉有点头晕",
            device_context=DeviceContext(device_id="dev_3", online=True, heart_rate_bpm=158, spo2_pct=88),
        )
        events = _collect_events(self.wf, req)
        text = "".join(e.text for e in events if isinstance(e, WF1TextDeltaEvent))
        meta = next(e for e in events if isinstance(e, WF1ResponseMetaEvent))

        self.assertTrue(meta.safety_intercepted)
        self.assertEqual(meta.risk_level, "high")
        self.assertEqual(meta.conflict_policy, "crisis_circuit_breaker")
        self.assertIsNotNone(meta.state_snapshot)
        self.assertEqual((meta.state_snapshot or {})["risk_level"], "critical")
        self.assertIn("120", text)

    def test_wf1_physio_warning_upgrades_legacy_risk_level(self) -> None:
        req = WF1Input(
            request_id="req_ka_warn",
            user_id="u_ka_4",
            session_id="sess_ka_4",
            message="今天有点累",
            device_context=DeviceContext(device_id="dev_4", online=True, heart_rate_bpm=135),
        )
        events = _collect_events(self.wf, req)
        meta = next(e for e in events if isinstance(e, WF1ResponseMetaEvent))

        self.assertFalse(meta.safety_intercepted)
        self.assertEqual(meta.risk_level, "medium")
        self.assertEqual((meta.state_snapshot or {})["risk_level"], "warning")


if __name__ == "__main__":
    unittest.main()
