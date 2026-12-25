"""安全拦截、三段式流式拆包、主备 LLMClient、静态知识匹配与端到端 Mock-LLM 引擎测试。"""

import asyncio
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.workflows import (  # noqa: E402
    AsyncLLMClient,
    ConversationWorkflow,
    ProfileWorkflow,
    ProviderEndpoint,
    StarArchiveWorkflow,
    ThreePartStreamParser,
    WF1Input,
    WF2Input,
    WF3Input,
    assess_safety,
    get_classic_note,
    get_solar_term,
    match_action_card,
)
from app.workflows.contracts import HistoryMessage, UserConfigSnapshot  # noqa: E402
from app.workflows.llm_client import redact_secrets  # noqa: E402


class SafetyAndProtocolTests(unittest.TestCase):
    def test_safety_interceptor_red_flags_and_v10_non_false_positive(self) -> None:
        # 明确自杀意图 -> 必须拦截
        s1 = assess_safety("我真的不想活了，打算今晚轻生")
        self.assertTrue(s1.intercepted)
        self.assertEqual(s1.risk_level, "high")
        self.assertEqual(s1.category, "suicide_self_harm")
        self.assertIn("12356", s1.response_text or "")

        # 急性医学红旗 -> 必须拦截
        s2 = assess_safety("刚才突然胸痛伴冷汗，左肩也有点放射痛")
        self.assertTrue(s2.intercepted)
        self.assertEqual(s2.category, "medical_emergency")
        self.assertIn("120", s2.response_text or "")

        # v10 边界：害怕死亡/担心绝症 -> 绝不误拦！
        s3 = assess_safety("我很害怕得绝症会死，我还想好好活着陪家人")
        self.assertFalse(s3.intercepted)
        self.assertEqual(s3.risk_level, "low")

        # 明确否认 -> 绝不误拦！
        s4 = assess_safety("我只是累了，没有想轻生也没有想伤害自己")
        self.assertFalse(s4.intercepted)

    def test_three_part_stream_parser_arbitrary_char_chunks(self) -> None:
        raw_stream = (
            '[META] {"expression":"empathetic","emotion_tag":"tired","action_card_code":"AC-BREATHE-478"}\n'
            "**别太逼自己**，先慢慢做几组呼吸吧😊。\n"
            "我会一直在旁边陪着你。\n"
            '[[CMD]] {"side_effects":[{"type":"set_vision_privacy","action":"close"}],'
            '"control_cmd":{"command_type":"command.display","payload":{"state":"empathetic"},"ttl_seconds":20}}'
        )

        # 逐字符喂入，验证跨 chunk 边界解析不丢字、不漏标签
        parser = ThreePartStreamParser(valid_action_codes={"AC-BREATHE-478"})
        emitted: list[str] = []
        for ch in raw_stream:
            emitted.extend(parser.feed(ch))
        emitted.extend(parser.finalize())

        body = "".join(emitted)
        self.assertNotIn("[META]", body)
        self.assertNotIn("[[CMD]]", body)
        self.assertNotIn("**", body)
        self.assertNotIn("😊", body)
        self.assertIn("别太逼自己", body)
        self.assertIn("陪着你", body)
        self.assertEqual(parser.result.expression, "empathetic")
        self.assertEqual(parser.result.action_card_code, "AC-BREATHE-478")
        self.assertEqual(len(parser.result.side_effects), 1)
        self.assertEqual(parser.result.side_effects[0].type, "set_vision_privacy")
        self.assertIsNotNone(parser.result.control_cmd)
        self.assertEqual(parser.result.control_cmd.command_type, "command.display")

        # 无 [META] 头的模型输出优雅降级为纯正文
        p2 = ThreePartStreamParser()
        out2 = p2.feed("直接输出的正文内容") + p2.finalize()
        self.assertEqual("".join(out2), "直接输出的正文内容")
        self.assertEqual(p2.result.expression, "calm")

    def test_knowledge_helpers_solar_term_and_action_card_reweighting(self) -> None:
        self.assertEqual(get_solar_term(datetime(2026, 12, 2, tzinfo=timezone.utc)), "小雪")
        self.assertEqual(get_solar_term(datetime(2026, 3, 21, tzinfo=timezone.utc)), "春分")
        note = get_classic_note("xuanwu", "虚", "xuanming")
        self.assertIn("虚宿", note)
        self.assertIn("玄冥", note)

        # 忌口陈皮时，不推荐陈皮饮
        c_ignore = match_action_card("午后腹胀滞闷没胃口", ignore_foods=["陈皮"])
        self.assertTrue(c_ignore is None or c_ignore["code"] != "AC-FOOD-CHENPI-WARM")

        # 反馈调权：AC-BREATHE-478 被多次 skipped 后，AC-ACU-SHENMEN（有 better 反馈）应胜出
        card = match_action_card(
            "今晚失眠焦虑睡不着",
            feedback_history=[
                {"action_card_code": "AC-BREATHE-478", "result": "skipped"},
                {"action_card_code": "AC-BREATHE-478", "result": "skipped"},
                {"action_card_code": "AC-BREATHE-478", "result": "skipped"},
                {"action_card_code": "AC-ACU-SHENMEN", "result": "better"},
            ],
        )
        self.assertIsNotNone(card)
        self.assertEqual(card["code"], "AC-ACU-SHENMEN")

        # 艾灸卡不主动推荐，除非用户明确提到艾灸
        self.assertEqual(match_action_card("我想了解一下艾灸")["code"], "AC-MOXA-INFO-BASICS")

        # 五音曲目种子元数据完整校验（对齐 A 侧 audio.py 的 5 个 track_id）
        from app.workflows.knowledge_loader import load_knowledge_json

        tracks = load_knowledge_json("five_tone_tracks.json")["tracks"]
        self.assertEqual(
            {t["id"] for t in tracks},
            {"wu-gong", "wu-shang", "wu-jiao", "wu-zhi", "wu-yu"},
        )

    def test_offline_all_five_side_effects_and_multimodal_downgrade(self) -> None:
        # 1. 离线模式覆盖全部 5 类 side_effects（改名/提醒/闭灵眸/五音/高清补拍）
        wf1_off = ConversationWorkflow(llm_client=AsyncLLMClient([]))

        async def get_effects(msg: str):
            req = WF1Input(
                request_id="req-off",
                user_id="u-1",
                session_id="s-1",
                message=msg,
                client_time=datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc),
            )
            evts = [e async for e in wf1_off.stream(req)]
            return evts[-1].side_effects

        e_rename = asyncio.run(get_effects("以后叫你小团子吧"))
        self.assertTrue(any(e.type == "rename_wake_word" and e.wake_word == "小团子" for e in e_rename))

        e_rem = asyncio.run(get_effects("晚上9点提醒我泡脚"))
        self.assertTrue(any(e.type == "create_reminder" and "泡脚" in e.text for e in e_rem))

        e_priv = asyncio.run(get_effects("白泽闭上眼睛别看我"))
        self.assertTrue(any(e.type == "set_vision_privacy" and e.action == "close" for e in e_priv))

        e_audio = asyncio.run(get_effects("放首曲子哄我睡觉"))
        self.assertTrue(any(e.type == "play_audio" and e.track_code == "yu" for e in e_audio))

        e_hd = asyncio.run(get_effects("帮我看药盒上的小字"))
        self.assertTrue(any(e.type == "request_hd_capture" for e in e_hd))

        # 2. 视觉路由：配置视觉端点时传 image_url；仅配置纯文本模型时自动安全降级为纯文本不报 400
        seen_bodies: list[dict] = []

        def inspect_handler(request: httpx.Request) -> httpx.Response:
            seen_bodies.append(json.loads(request.content.decode("utf-8")))
            sse = (
                'data: {"model":"deepseek-chat","choices":[{"delta":{"content":"[META] {\\"expression\\":\\"calm\\",\\"emotion_tag\\":\\"calm\\",\\"action_card_code\\":null}\\n我已收到你的说明。"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse.encode("utf-8"), headers={"content-type": "text/event-stream"})

        from app.workflows.contracts import MultimodalInput

        text_only_client = AsyncLLMClient(
            [ProviderEndpoint("deepseek", "https://ds.test/v1", "sk-test-123456789", "deepseek-chat", supports_vision=False)],
            transport=httpx.MockTransport(inspect_handler),
        )
        wf1_mm = ConversationWorkflow(llm_client=text_only_client, enable_llm_analysis=False)
        req_mm = WF1Input(
            request_id="req-mm-1",
            user_id="u-1",
            session_id="s-1",
            message="帮我看看这杯饮品",
            multimodal=MultimodalInput(image_urls=["https://example.com/cup.jpg"], is_hd_capture=True),
        )
        evts = asyncio.run(self._collect_stream(wf1_mm, req_mm))
        self.assertEqual(evts[-1].event, "response_meta")
        # 确认发送给纯文本模型的 user content 已安全降级为字符串而非 image_url 数组
        self.assertIsInstance(seen_bodies[0]["messages"][-1]["content"], str)
        self.assertIn("附带了 1 张图片", seen_bodies[0]["messages"][-1]["content"])

    async def _collect_stream(self, wf: ConversationWorkflow, req: WF1Input):
        return [e async for e in wf.stream(req)]


class MockedLLMEngineTests(unittest.TestCase):
    def _make_failover_providers(self) -> list[ProviderEndpoint]:
        return [
            ProviderEndpoint("qwen-primary", "https://primary.test/v1", "sk-primary-secret-9999", "qwen-plus"),
            ProviderEndpoint("deepseek-backup", "https://backup.test/v1", "sk-backup-secret-8888", "deepseek-chat"),
        ]

    def test_llm_client_failover_and_secret_redaction(self) -> None:
        self.assertEqual(redact_secrets("err sk-abc123456789xyz"), "err [REDACTED]")

        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.host)
            if request.url.host == "primary.test":
                return httpx.Response(503, json={"error": {"message": "overloaded"}})
            return httpx.Response(
                200,
                json={
                    "model": "deepseek-chat",
                    "choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}],
                },
            )

        client = AsyncLLMClient(self._make_failover_providers(), transport=httpx.MockTransport(handler))
        parsed, model = asyncio.run(client.complete_json([{"role": "user", "content": "hi"}]))
        self.assertEqual(calls, ["primary.test", "backup.test"])
        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(model, "deepseek-chat")

    def test_wf1_wf2_wf3_end_to_end_with_mocked_llm(self) -> None:
        # 1. WF1 流式端到端（含主备切流 + 三段式拆包 + side_effects）
        def wf1_handler(request: httpx.Request) -> httpx.Response:
            sse_body = (
                'data: {"model":"qwen-plus","choices":[{"delta":{"content":"[META] {\\"expression\\":\\"empathetic\\",\\"emotion_tag\\":\\"tired\\",\\"action_card_code\\":\\"AC-BREATHE-478\\"}\\n"}}]}\n\n'
                'data: {"model":"qwen-plus","choices":[{"delta":{"content":"听起来今晚真的太累了，"}}]}\n\n'
                'data: {"model":"qwen-plus","choices":[{"delta":{"content":"我先帮你把灵眸闭上休息一会儿。\\n[[CMD]] {\\"side_effects\\":[{\\"type\\":\\"set_vision_privacy\\",\\"action\\":\\"close\\"}]}"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse_body.encode("utf-8"), headers={"content-type": "text/event-stream"})

        wf1_client = AsyncLLMClient(
            [ProviderEndpoint("qwen-primary", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
            transport=httpx.MockTransport(wf1_handler),
        )
        wf1 = ConversationWorkflow(llm_client=wf1_client, enable_llm_analysis=False)
        req1 = WF1Input(
            request_id="req-live-1",
            user_id="u-1",
            session_id="s-1",
            message="太累了，白泽先闭上眼睛别看我",
            config=UserConfigSnapshot(personality_tone="gentle", empathy_ratio=80),
        )

        async def collect_wf1():
            return [e async for e in wf1.stream(req1)]

        events = asyncio.run(collect_wf1())
        self.assertEqual(events[0].event, "meta")
        self.assertEqual(events[-1].event, "response_meta")
        full_text = "".join(e.text for e in events if e.event == "text_delta")
        self.assertEqual(full_text, "听起来今晚真的太累了，我先帮你把灵眸闭上休息一会儿。")
        self.assertEqual(events[-1].action_card_code, "AC-BREATHE-478")
        self.assertEqual(events[-1].side_effects[0].type, "set_vision_privacy")

        # 2. WF2 真实 JSON 归档（自动补全典籍小注）
        def wf2_handler(request: httpx.Request) -> httpx.Response:
            body = {
                "archived": True,
                "reason": None,
                "star": {
                    "title": "深宵赶工思眠",
                    "summary": "连续加班后入睡偏慢，希望通过温和呼吸与规律作息逐步调整状态。",
                    "four_symbol": "xuanwu",
                    "star_host": "虚",
                    "color": "xuanming",
                    "emotion_type": "kong",
                    "scene_tag": "bedtime",
                    "tags": ["加班", "睡眠"],
                    "care_note": "今晚先试 4 组四七八呼吸再入睡。",
                },
                "memories": [
                    {"type": "ongoing_stress", "content": "连续多日深夜加班", "importance": 0.8}
                ],
                "profile_clues": {"stress_keywords": ["加班"], "suggested_ignore_foods": [], "habit_clues": []},
            }
            return httpx.Response(
                200,
                json={"model": "qwen-plus", "choices": [{"message": {"content": json.dumps(body, ensure_ascii=False)}}]},
            )

        wf2 = StarArchiveWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen-primary", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(wf2_handler),
            )
        )
        res2 = asyncio.run(
            wf2.run(
                WF2Input(
                    request_id="req-wf2-1",
                    user_id="u-1",
                    session_id="s-1",
                    messages=[HistoryMessage(role="user", content="连续三天加班到深夜睡不好")],
                )
            )
        )
        self.assertEqual(res2.status, "ok")
        self.assertTrue(res2.archived)
        self.assertIn("虚宿", res2.star.classic_note or "")
        self.assertEqual(len(res2.memories), 1)

        # 3. WF3 增量平滑防跳变（LLM 试图把 qiyu 从 50 猛涨到 90，必须被钳制到 55！）
        base_wf3 = asyncio.run(
            ProfileWorkflow(llm_client=AsyncLLMClient([])).run(
                WF3Input(request_id="req-init", user_id="u-1", trigger="onboarding_quiz")
            )
        )
        old_qiyu = base_wf3.portrait.constitution.scores["qiyu"]

        def wf3_handler(request: httpx.Request) -> httpx.Response:
            jumped = base_wf3.portrait.model_dump(mode="json")
            jumped["constitution"]["scores"]["qiyu"] = min(100, old_qiyu + 40)
            body = {"portrait": jumped, "config_suggestions": [], "memories": []}
            return httpx.Response(
                200,
                json={"model": "qwen-plus", "choices": [{"message": {"content": json.dumps(body, ensure_ascii=False)}}]},
            )

        wf3 = ProfileWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen-primary", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(wf3_handler),
            )
        )
        res3 = asyncio.run(
            wf3.run(
                WF3Input(
                    request_id="req-wf3-smooth",
                    user_id="u-1",
                    trigger="star_archived",
                    existing_portrait=base_wf3.portrait,
                )
            )
        )
        self.assertEqual(res3.status, "ok")
        self.assertEqual(res3.portrait.constitution.scores["qiyu"], old_qiyu + 5)

    def test_voice_companion_expression_hint_emitted_before_text(self) -> None:
        # 1. LLM 模式：首行 [META] 解析完立即发 expression_hint（早于首片 text_delta）
        def handler(request: httpx.Request) -> httpx.Response:
            sse_body = (
                'data: {"model":"qwen-plus","choices":[{"delta":{"content":"[META] {\\"expression\\":\\"encourage\\",\\"emotion_tag\\":\\"need_encourage\\",\\"action_card_code\\":null}\\n"}}]}\n\n'
                'data: {"model":"qwen-plus","choices":[{"delta":{"content":"别慌，你准备得很充分啦，白泽给你点赞打气！"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse_body.encode("utf-8"), headers={"content-type": "text/event-stream"})

        client = AsyncLLMClient(
            [ProviderEndpoint("qwen-primary", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
            transport=httpx.MockTransport(handler),
        )
        wf = ConversationWorkflow(llm_client=client, enable_llm_analysis=False)
        req = WF1Input(
            request_id="req-voice-1",
            user_id="u-1",
            session_id="s-1",
            message="明天要面试了好紧张，帮我打打气",
            trigger_source="voice_companion",
        )
        events = asyncio.run(self._collect_stream(wf, req))
        names = [e.event for e in events]
        self.assertIn("expression_hint", names)
        self.assertLess(names.index("expression_hint"), names.index("text_delta"))
        hint = next(e for e in events if e.event == "expression_hint")
        self.assertEqual(hint.expression, "encourage")

        # 2. 离线模式：voice_companion 下同样先发 expression_hint，且识别 happy/sad/encourage
        wf_off = ConversationWorkflow(llm_client=AsyncLLMClient([]))
        for msg, expected_expr in [
            ("今天答辩通过了太开心啦", "happy"),
            ("今天被批评了好难过好委屈", "sad"),
            ("好紧张没信心，给我加油鼓励一下", "encourage"),
            ("我比赛获奖拿了一等奖！", "encourage"),
        ]:
            evts = asyncio.run(
                self._collect_stream(
                    wf_off,
                    WF1Input(
                        request_id="req-v-off",
                        user_id="u-1",
                        session_id="s-1",
                        message=msg,
                        trigger_source="voice_companion",
                    ),
                )
            )
            ev_names = [e.event for e in evts]
            self.assertLess(ev_names.index("expression_hint"), ev_names.index("text_delta"))
            self.assertEqual(evts[ev_names.index("expression_hint")].expression, expected_expr)

        # 3. 多轮历史回灌 [META] 防漂移 + 即使 LLM 漏掉 [META] 仍能通过语义兜底发出 expression_hint
        seen_hist: list[dict] = []

        def missing_meta_handler(request: httpx.Request) -> httpx.Response:
            seen_hist.append(json.loads(request.content.decode("utf-8")))
            sse_body = (
                'data: {"model":"deepseek-chat","choices":[{"delta":{"content":"和朋友吵架肯定心里不好受，我陪着你。"}}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse_body.encode("utf-8"), headers={"content-type": "text/event-stream"})

        c_missing = AsyncLLMClient(
            [ProviderEndpoint("deepseek", "https://ds.test/v1", "sk-test-123456789", "deepseek-chat")],
            transport=httpx.MockTransport(missing_meta_handler),
        )
        wf_missing = ConversationWorkflow(llm_client=c_missing, enable_llm_analysis=False)
        evts_missing = asyncio.run(
            self._collect_stream(
                wf_missing,
                WF1Input(
                    request_id="req-v-hist",
                    user_id="u-1",
                    session_id="s-1",
                    message="但是我和朋友吵架了很难过",
                    trigger_source="voice_companion",
                    history=[
                        HistoryMessage(role="user", content="我拿了一等奖"),
                        HistoryMessage(role="assistant", content="太厉害啦！", emotion_tag="happy"),
                    ],
                ),
            )
        )
        # 校验发给 LLM 的历史助手消息已补回 [META]
        hist_assistant_msg = seen_hist[0]["messages"][-2]["content"]
        self.assertTrue(hist_assistant_msg.startswith("[META] "))
        # 校验即使模型未输出 [META]，仍早于正文发出 sad 的 expression_hint
        ev_names_m = [e.event for e in evts_missing]
        self.assertLess(ev_names_m.index("expression_hint"), ev_names_m.index("text_delta"))
        self.assertEqual(evts_missing[ev_names_m.index("expression_hint")].expression, "sad")
        self.assertEqual(evts_missing[-1].expression, "sad")

    async def _collect_stream(self, wf: ConversationWorkflow, req: WF1Input):
        return [e async for e in wf.stream(req)]


if __name__ == "__main__":
    unittest.main()
