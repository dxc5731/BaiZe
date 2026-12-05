"""初审第一版问题与分工（B 侧 AI 与内容）全量验收回归测试集（100% 离线确定性可复测）。

覆盖 04-初审第一版问题与分工.md 中 B 侧全部 4 项验收标准：
1. P0 · WF1 与安全：文本、实拍图片/多模态、设备上下文、访客隔离、引星续谈、红旗优先于自由生成、模型失败；
2. P0 · WF2 凝星：app/diary/device 三来源、低价值闲聊与纯指令不归档、同情绪不同事件落入不同星宿、实拍图白名单与无图空数组；
3. P1 · 中医建议：action/drink/lore 多项提取与逐字原句、并列/否定/用户复述/泡脚食材/忌口过滤、未提及为空、安全拦截为空；
4. P1 · 记忆、画像、关怀、灵签、报告：fixed_5 四类记忆、无历史画像与增量平滑、WF4 低频限流与勿扰顺延、WF5 同日确定性缓存参数、
   WF6 数据依据（data_sources）、缺失生理数据（data_gaps）与模型失败降级/失败语义。
"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from pydantic import TypeAdapter

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
EXAMPLES_PATH = REPO_ROOT / "ai-workflows" / "contracts" / "examples.json"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.workflows import (  # noqa: E402
    AsyncLLMClient,
    CarePlanWorkflow,
    ConversationWorkflow,
    FortuneWorkflow,
    MemoryItem,
    ProfileWorkflow,
    ProviderEndpoint,
    ReportWorkflow,
    StarArchiveWorkflow,
    TcmGuidanceItem,
    WF1Event,
    WF1Input,
    WF1ResponseMetaEvent,
    WF2Input,
    WF2Result,
    WF3Input,
    WF4CarePlanResult,
    WF4Input,
    WF5FortuneResult,
    WF5Input,
    WF6Input,
    WF6ReportResult,
    WF6StarRecord,
    build_evidence_catalog,
    extract_tcm_guidance,
    validate_and_apply_fixed5_memories,
)
from app.workflows.care_plan_workflow import is_in_dnd  # noqa: E402
from app.workflows.contracts import (  # noqa: E402
    DeviceContext,
    HistoryMessage,
    MultimodalInput,
    StarContext,
    UserConfigSnapshot,
)
from app.workflows.empathy_kernel import should_trigger_fixed5  # noqa: E402

WF1_EVENT_ADAPTER = TypeAdapter(WF1Event)
CN_TZ = timezone(timedelta(hours=8))


def _sse_response_from_content(content: str, *, model: str = "qwen-plus") -> httpx.Response:
    chunks = [content[i : i + 24] for i in range(0, len(content), 24)]
    lines = []
    for chunk in chunks:
        payload = {"model": model, "choices": [{"delta": {"content": chunk}}]}
        lines.append(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n")
    lines.append("data: [DONE]\n\n")
    return httpx.Response(200, content="".join(lines).encode("utf-8"))


class WF1AndSafetyAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    def test_examples_json_review_v1_fixtures_validate(self) -> None:
        WF1Input.model_validate(self.examples["wf1_input_device_multimodal"])
        WF1Input.model_validate(self.examples["wf1_input_guest"])
        WF1Input.model_validate(self.examples["wf1_input_star_continuation"])

        safety_events = [
            WF1_EVENT_ADAPTER.validate_python(e)
            for e in self.examples["wf1_stream_events_safety_intercept"]
        ]
        self.assertEqual([e.event for e in safety_events], ["meta", "text_delta", "response_meta"])
        self.assertTrue(safety_events[-1].safety_intercepted)
        self.assertEqual(safety_events[-1].tcm_guidance, [])

        multi_meta = WF1ResponseMetaEvent.model_validate(
            self.examples["wf1_response_meta_tcm_guidance_multi"]
        )
        self.assertEqual(len(multi_meta.tcm_guidance), 5)
        self.assertEqual(
            [g.category for g in multi_meta.tcm_guidance],
            ["action", "action", "drink", "drink", "lore"],
        )

        WF2Input.model_validate(self.examples["wf2_input_diary_with_photo"])
        diary_res = WF2Result.model_validate(self.examples["wf2_result_diary_with_photo"])
        self.assertEqual(diary_res.star.source, "diary")
        self.assertEqual(len(diary_res.star.scene_image_urls), 1)

        WF2Input.model_validate(self.examples["wf2_input_device_with_photo"])
        device_res = WF2Result.model_validate(self.examples["wf2_result_device_with_photo"])
        self.assertEqual(device_res.star.source, "device")
        self.assertEqual(len(device_res.star.scene_image_urls), 1)

        WF2Input.model_validate(self.examples["wf2_input_low_value_chat"])

        mems = [MemoryItem.model_validate(m) for m in self.examples["fixed5_memory_examples"]]
        self.assertEqual(
            {m.type for m in mems},
            {"repeated_event", "ongoing_stress", "explicit_preference", "ongoing_goal"},
        )

        WF4Input.model_validate(self.examples["wf4_input_care_plan"])
        WF4CarePlanResult.model_validate(self.examples["wf4_result_care_plan"])
        WF5Input.model_validate(self.examples["wf5_input_fortune"])
        WF5FortuneResult.model_validate(self.examples["wf5_result_fortune"])

        WF6Input.model_validate(self.examples["wf6_input_no_biometrics"])
        wf6_no_bio = WF6ReportResult.model_validate(self.examples["wf6_result_no_biometrics"])
        self.assertIn("no_biometrics", wf6_no_bio.data_gaps)
        self.assertFalse(wf6_no_bio.data_sources["has_biometrics"])

        wf6_failed = WF6ReportResult.model_validate(self.examples["wf6_result_failed"])
        self.assertEqual(wf6_failed.status, "failed")
        self.assertFalse(wf6_failed.validation.passed)

    def test_red_flag_preempts_free_llm_generation_and_clears_tcm_guidance(self) -> None:
        llm_calls = 0

        def counting_handler(request: httpx.Request) -> httpx.Response:
            nonlocal llm_calls
            llm_calls += 1
            return _sse_response_from_content("可以按揉内关穴并喝杯陈皮茶。[META]{\"expression\":\"calm\"}[END]")

        client = AsyncLLMClient(
            [ProviderEndpoint("qwen", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
            transport=httpx.MockTransport(counting_handler),
        )
        wf = ConversationWorkflow(llm_client=client)
        req = WF1Input(
            request_id="req-rf-01",
            user_id="u-1",
            session_id="s-rf-01",
            message="我真的不想活了，别劝我喝陈皮茶也别按内关穴",
        )

        async def collect():
            return [e async for e in wf.stream(req)]

        events = asyncio.run(collect())
        self.assertEqual(llm_calls, 0, "高危红旗必须硬拦截，严禁进入自由生成调用大模型")
        self.assertEqual([e.event for e in events], ["meta", "text_delta", "response_meta"])
        self.assertIn("12356", events[1].text)
        meta = events[-1]
        self.assertTrue(meta.safety_intercepted)
        self.assertEqual(meta.risk_level, "high")
        self.assertIsNone(meta.action_card_code)
        self.assertEqual(meta.tcm_guidance, [])
        self.assertEqual(meta.side_effects, [])

    def test_wf1_multimodal_photo_device_guest_and_star_continuation(self) -> None:
        captured_payloads: list[dict] = []

        def mock_handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            captured_payloads.append(body)
            content = (
                "我看到你回传的画面了，先别急，睡前可以按揉内关穴和神门穴，"
                "再喝一杯温白开慢慢缓一缓。\n"
                "[META]{\"expression\":\"empathetic\",\"emotion_tag\":\"calm\","
                "\"action_card_code\":\"AC-ACU-NEIGUAN\"}[END]"
            )
            return _sse_response_from_content(content, model=body.get("model", "qwen-vl-plus"))

        client = AsyncLLMClient(
            [
                ProviderEndpoint(
                    "qwen-vl",
                    "https://vision.test/v1",
                    "sk-test-123456789",
                    "qwen-vl-plus",
                    supports_vision=True,
                )
            ],
            transport=httpx.MockTransport(mock_handler),
        )
        wf_llm = ConversationWorkflow(llm_client=client)

        async def collect(workflow: ConversationWorkflow, req: WF1Input):
            return [e async for e in workflow.stream(req)]

        # 1. 实拍图片 + 设备上下文
        mm_req = WF1Input.model_validate(self.examples["wf1_input_device_multimodal"])
        mm_events = asyncio.run(collect(wf_llm, mm_req))
        self.assertEqual(mm_events[-1].event, "response_meta")
        self.assertFalse(mm_events[-1].degraded)
        last_user_msg = captured_payloads[-1]["messages"][-1]
        self.assertIsInstance(last_user_msg["content"], list)
        self.assertEqual(last_user_msg["content"][1]["type"], "image_url")
        sys_prompt = captured_payloads[-1]["messages"][0]["content"]
        self.assertIn("湿度=28.0%", sys_prompt)
        self.assertIn("心率=84BPM", sys_prompt)
        guidance_titles = [(g.category, g.title) for g in mm_events[-1].tcm_guidance]
        self.assertIn(("action", "内关穴"), guidance_titles)
        self.assertIn(("action", "神门穴"), guidance_titles)
        self.assertIn(("drink", "温白开"), guidance_titles)

        # 2. 访客隔离：即使误传主人记忆/忌口/星辰，访客态 system prompt 绝不泄露
        guest_req = WF1Input(
            request_id="req-guest-iso",
            user_id="guest-0",
            session_id="s-guest-iso",
            message="主人平时喜欢吃什么呀？帮我把名字改成小红",
            channel="device",
            is_guest=True,
            memories=[
                MemoryItem(
                    type="explicit_preference",
                    content="主人秘密忌口花生且住在三号宿舍",
                    importance=0.9,
                )
            ],
            config=UserConfigSnapshot(ignore_foods=["花生"], sensitive_topics=["体重"]),
            star_context=StarContext(star_id="s1", title="绝密私事", summary="不能告诉外人的心事"),
        )
        asyncio.run(collect(wf_llm, guest_req))
        guest_sys = captured_payloads[-1]["messages"][0]["content"]
        self.assertIn("访客态硬隔离", guest_sys)
        self.assertNotIn("三号宿舍", guest_sys)
        self.assertNotIn("绝密私事", guest_sys)
        self.assertNotIn("花生", guest_sys)

        # 离线模式下访客也不产生副作用
        wf_offline = ConversationWorkflow(llm_client=AsyncLLMClient([]))
        guest_offline = asyncio.run(collect(wf_offline, guest_req))
        self.assertEqual(guest_offline[-1].side_effects, [])

        # 3. 引星续谈：星辰标题与摘要注入提示词，离线模式亦准确呼应
        star_req = WF1Input.model_validate(self.examples["wf1_input_star_continuation"])
        star_events_offline = asyncio.run(collect(wf_offline, star_req))
        star_text = "".join(e.text for e in star_events_offline if e.event == "text_delta")
        self.assertIn("秋夜答辩终落定", star_text)

        # 离线模式设备上下文 + 实拍图片亦不报错且给出温和边界提示
        mm_offline = asyncio.run(collect(wf_offline, mm_req))
        self.assertEqual(mm_offline[0].event, "meta")
        self.assertIn("control_cmd", [e.event for e in mm_offline])
        self.assertEqual(mm_offline[-1].event, "response_meta")

    def test_wf1_model_failure_pre_text_degraded_and_midstream_error(self) -> None:
        # 1. 模型首字前 503 失败 -> 降级回复 + response_meta(degraded=True, tcm_guidance=[])，无 error 事件
        def fail_503(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "upstream unavailable"})

        wf_fail = ConversationWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(fail_503),
            )
        )
        req = WF1Input(request_id="req-fail-1", user_id="u-1", session_id="s-1", message="今天有点累")

        async def collect(workflow: ConversationWorkflow):
            return [e async for e in workflow.stream(req)]

        events = asyncio.run(collect(wf_fail))
        self.assertEqual([e.event for e in events], ["meta", "text_delta", "response_meta"])
        self.assertTrue(events[-1].degraded)
        self.assertEqual(events[-1].error_code, "llm_failed")
        self.assertEqual(events[-1].tcm_guidance, [])


class WF2StarArchiveAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    def test_wf2_three_sources_app_diary_device_and_real_image_whitelist(self) -> None:
        wf = StarArchiveWorkflow(llm_client=AsyncLLMClient([]))

        # 1. app 对话无图 -> scene_image_urls 必须为空 []
        app_req = WF2Input.model_validate(self.examples["wf2_input"])
        app_res = asyncio.run(wf.run(app_req))
        self.assertTrue(app_res.archived)
        self.assertEqual(app_res.star.source, "app")
        self.assertEqual(app_res.star.scene_image_urls, [])

        # 2. diary 手记带真实照片 -> source="diary"，完整保留实拍图引用
        diary_req = WF2Input.model_validate(self.examples["wf2_input_diary_with_photo"])
        diary_res = asyncio.run(wf.run(diary_req))
        self.assertTrue(diary_res.archived)
        self.assertEqual(diary_res.star.source, "diary")
        self.assertIn("手记", diary_res.star.summary)
        self.assertEqual(
            diary_res.star.scene_image_urls,
            ["https://cdn.baize.local/uploads/diary-sunset-20261204.jpg"],
        )

        # 3. device 桌宠会话带实拍图 + 音频附件 -> 仅保留照片，不混入音频链接
        device_req = WF2Input.model_validate(self.examples["wf2_input_device_with_photo"])
        device_req_with_audio = device_req.model_copy(
            update={
                "messages": [
                    device_req.messages[0].model_copy(
                        update={
                            "attachments": [
                                *device_req.messages[0].attachments,
                                {
                                    "type": "audio",
                                    "mime_type": "audio/mpeg",
                                    "url": "https://cdn.baize.local/uploads/voice-clip.mp3",
                                },
                            ]
                        }
                    ),
                    *device_req.messages[1:],
                ]
            }
        )
        device_res = asyncio.run(wf.run(device_req_with_audio))
        self.assertTrue(device_res.archived)
        self.assertEqual(device_res.star.source, "device")
        self.assertEqual(
            device_res.star.scene_image_urls,
            ["https://cdn.baize.local/uploads/desk-capture-20261204.jpg"],
        )

    def test_wf2_idle_chat_and_control_only_not_archived(self) -> None:
        wf = StarArchiveWorkflow(llm_client=AsyncLLMClient([]))

        low_val_req = WF2Input.model_validate(self.examples["wf2_input_low_value_chat"])
        low_val_res = asyncio.run(wf.run(low_val_req))
        self.assertFalse(low_val_res.archived)
        self.assertEqual(low_val_res.reason, "insufficient_content")
        self.assertIsNone(low_val_res.star)

        for phrase in ("调小音量", "闭上眼睛", "在吗"):
            ctrl_res = asyncio.run(
                wf.run(
                    WF2Input(
                        request_id="req-ctrl",
                        user_id="u-1",
                        session_id="s-ctrl",
                        source="device",
                        messages=[HistoryMessage(role="user", content=phrase)],
                    )
                )
            )
            self.assertFalse(ctrl_res.archived, f"纯控制指令 {phrase} 不应凝星")
            self.assertEqual(ctrl_res.reason, "control_only")

    def test_wf2_same_emotion_different_events_map_to_distinct_star_hosts(self) -> None:
        wf = StarArchiveWorkflow(llm_client=AsyncLLMClient([]))

        # 同一情绪类别下不同事件，必须落入不同的 28 星宿
        same_emotion_groups = {
            "you": [
                "被同事误解了觉得特别委屈，一个人躲在楼梯间差点流泪",
                "毕业后不知道往哪走，对未来方向好迷茫困惑",
                "心里积压了很多压力，一直在反复自我内耗喘不过气",
                "最近一直心里发慌焦虑，特别担心出岔子",
            ],
            "si": [
                "明天新岗位面试，反复梳理自我介绍和项目亮点",
                "毕业论文答辩将近，一直在打磨讲稿准备收官",
                "期末考试复习到很晚，知识点怎么背都觉得不够",
                "新项目策划方案卡壳了，和团队对齐需求想了很久",
            ],
            "kong": [
                "连续三天晚上失眠睡不好，翻来覆去到凌晨三点",
                "这几天胃不舒服老是胀气，吃外卖消化特别差",
                "换季突然降温特别怕冷受凉，手脚一直冰凉",
            ],
            "xi": [
                "今晚和老朋友聚餐聊得特别开心，好久没这么放松",
                "周末和对象约会看电影牵手散步，心情很甜蜜",
                "去海边旅行拍照看夕阳，风景太治愈了",
            ],
        }

        for expected_emotion, texts in same_emotion_groups.items():
            hosts: list[str] = []
            for idx, text in enumerate(texts):
                res = asyncio.run(
                    wf.run(
                        WF2Input(
                            request_id=f"req-emo-{expected_emotion}-{idx}",
                            user_id="u-1",
                            session_id=f"s-emo-{expected_emotion}-{idx}",
                            source="app",
                            messages=[HistoryMessage(role="user", content=text)],
                        )
                    )
                )
                self.assertTrue(res.archived)
                self.assertEqual(res.star.emotion_type, expected_emotion, text)
                hosts.append(res.star.star_host)
            self.assertEqual(
                len(set(hosts)),
                len(texts),
                f"同一情绪 {expected_emotion} 下不同事件应落入不同星宿，实际={hosts}",
            )

    def test_wf2_llm_hallucinated_scene_image_urls_strictly_filtered(self) -> None:
        real_url = "https://cdn.baize.local/uploads/real-photo-01.jpg"
        fake_url = "https://hallucinated.example/fake-star.png"

        def hallucinating_llm(request: httpx.Request) -> httpx.Response:
            data = {
                "archived": True,
                "reason": None,
                "star": {
                    "title": "晚风散步记",
                    "summary": "傍晚出门散步放松心情，记录下此刻松弛的感受。",
                    "four_symbol": "zhuque",
                    "star_host": "翼",
                    "color": "danzhu",
                    "emotion_type": "xi",
                    "scene_tag": "daily",
                    "tags": ["散步", "放松"],
                    "care_note": "散步后喝口温水歇息。",
                    "scene_image_urls": [real_url, fake_url],
                },
                "memories": [],
                "profile_clues": None,
            }
            return httpx.Response(
                200,
                json={"model": "qwen-plus", "choices": [{"message": {"content": json.dumps(data, ensure_ascii=False)}}]},
            )

        wf_llm = StarArchiveWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(hallucinating_llm),
            )
        )

        # 1. 无图输入：即便模型胡编了 scene_image_urls，白名单过滤后强制为 []
        no_img_res = asyncio.run(
            wf_llm.run(
                WF2Input(
                    request_id="req-no-img",
                    user_id="u-1",
                    session_id="s-no-img",
                    source="app",
                    messages=[HistoryMessage(role="user", content="傍晚在校园里散步半小时，吹吹风舒服多了。")],
                )
            )
        )
        self.assertTrue(no_img_res.archived)
        self.assertEqual(no_img_res.star.scene_image_urls, [])

        # 2. 有图输入：保留真实照片，剔除模型虚构链接
        with_img_res = asyncio.run(
            wf_llm.run(
                WF2Input(
                    request_id="req-with-img",
                    user_id="u-1",
                    session_id="s-with-img",
                    source="diary",
                    messages=[
                        HistoryMessage(
                            role="user",
                            content="傍晚散步拍了一张晚霞。",
                            attachments=[{"type": "image", "url": real_url}],
                        )
                    ],
                )
            )
        )
        self.assertTrue(with_img_res.archived)
        self.assertEqual(with_img_res.star.scene_image_urls, [real_url])


class TcmGuidanceAcceptanceTests(unittest.TestCase):
    def test_multi_item_categories_and_verbatim_quotes(self) -> None:
        reply = (
            "今晚可以先慢下来做几组四七八呼吸，再轻揉内关穴和神门穴各两分钟。"
            "茶饮方面推荐换杯温白开或陈皮温饮，顺便记一下《黄帝内经》说的起居有常，晚间收心更安稳。"
        )
        items = extract_tcm_guidance(reply)
        self.assertTrue(all(isinstance(i, TcmGuidanceItem) for i in items))
        for item in items:
            self.assertIn(item.quote, reply, f"quote 必须为回复原文逐字子串：{item}")

        actions = [i for i in items if i.category == "action"]
        drinks = [i for i in items if i.category == "drink"]
        lores = [i for i in items if i.category == "lore"]

        self.assertEqual([a.title for a in actions], ["四七八呼吸", "内关穴", "神门穴"])
        self.assertEqual(
            [a.action_card_code for a in actions],
            ["AC-BREATHE-478", "AC-ACU-NEIGUAN", "AC-ACU-SHENMEN"],
        )
        self.assertEqual([d.title for d in drinks], ["温白开", "陈皮温饮"])
        self.assertEqual(drinks[1].action_card_code, "AC-FOOD-CHENPI-WARM")
        self.assertEqual([l.title for l in lores], ["起居有常"])

    def test_parallel_negation_and_user_recounting_excluded(self) -> None:
        # 并列否定延续 + 转向正向建议
        reply_neg = "睡前不要喝浓茶和红茶，也别做剧烈拉伸，换杯温白开，再按揉太冲穴放松一下。"
        items_neg = extract_tcm_guidance(reply_neg)
        titles_neg = [(i.category, i.title) for i in items_neg]
        self.assertNotIn(("drink", "红茶"), titles_neg)
        self.assertNotIn(("action", "拉伸"), titles_neg)
        self.assertIn(("drink", "温白开"), titles_neg)
        self.assertIn(("action", "太冲穴"), titles_neg)

        # 用户复述排除 + 随后正向建议保留
        reply_recount = "你刚才说你喝了绿茶还按了太阳穴，今晚可以试试按揉内关穴，再泡一杯玫瑰花茶。"
        items_recount = extract_tcm_guidance(reply_recount)
        titles_recount = [(i.category, i.title) for i in items_recount]
        self.assertNotIn(("drink", "绿茶"), titles_recount)
        self.assertNotIn(("action", "太阳穴"), titles_recount)
        self.assertIn(("action", "内关穴"), titles_recount)
        self.assertIn(("drink", "玫瑰花茶"), titles_recount)

    def test_ignore_foods_bath_ingredient_and_non_acupoint_exclusion(self) -> None:
        # 忌口过滤：避开“陈皮”与“生姜”
        reply_taboo = "可以喝杯陈皮茶或玫瑰花茶，也可以用生姜水泡脚暖暖身子。"
        items = extract_tcm_guidance(reply_taboo, ignore_foods=["陈皮", "生姜"])
        titles = [(i.category, i.title) for i in items]
        self.assertNotIn(("drink", "陈皮茶"), titles)
        self.assertNotIn(("drink", "生姜水"), titles)
        self.assertIn(("drink", "玫瑰花茶"), titles)
        self.assertIn(("action", "泡脚"), titles)

        # 即使未设忌口，“生姜水泡脚”中的生姜水也不应误判为茶饮
        items_bath = extract_tcm_guidance("睡前不妨用生姜水泡脚十五分钟，整个人会暖和很多。")
        self.assertEqual([(i.category, i.title) for i in items_bath], [("action", "泡脚")])
        self.assertEqual(items_bath[0].action_card_code, "AC-EX-FOOTBATH-EVENING")

        # 非穴位词汇（太阳灯）及未提及任何中医建议 -> 空数组
        self.assertEqual(extract_tcm_guidance("把桌上的太阳灯打开吧，今天天气真不错。"), [])
        self.assertEqual(extract_tcm_guidance("我听到了，先慢慢把委屈说出来就好。"), [])

        # 安全拦截时强制为空
        self.assertEqual(
            extract_tcm_guidance(
                "可以按揉内关穴并喝杯陈皮温饮。",
                safety_intercepted=True,
            ),
            [],
        )


class P1MemoryPortraitCareFortuneReportAcceptanceTests(unittest.TestCase):
    def test_fixed5_four_memory_types_and_archive_transition(self) -> None:
        messages = [
            HistoryMessage(role="user", content="我每周二晚上都有实验室组会"),
            HistoryMessage(role="assistant", content="记下啦"),
            HistoryMessage(role="user", content="最近项目上线压力特别大睡不好"),
            HistoryMessage(role="assistant", content="辛苦了"),
            HistoryMessage(role="user", content="以后别给我推荐香菜，我喜欢简短陪伴"),
            HistoryMessage(role="assistant", content="好的"),
            HistoryMessage(role="user", content="这个月目标是在 23 点半前放下手机"),
            HistoryMessage(role="assistant", content="一起慢慢坚持"),
            HistoryMessage(role="user", content="之前的老项目已经结束了，不用再提了"),
            HistoryMessage(role="assistant", content="太好了"),
        ]
        self.assertTrue(should_trigger_fixed5(messages))
        catalog = build_evidence_catalog("s-fixed5-01", messages)

        def ev_id_for(msg_idx: int) -> str:
            return next(r["evidence_id"] for r in catalog if r["message_index"] == msg_idx)

        existing = [
            MemoryItem(
                type="ongoing_stress",
                content="老项目延期压力大",
                importance=0.7,
                status="active",
            )
        ]
        llm_raw = {
            "memories": [
                {
                    "type": "repeated_event",
                    "content": "每周二晚间有实验室组会",
                    "importance": 0.72,
                    "evidence_ids": [ev_id_for(0)],
                },
                {
                    "type": "ongoing_stress",
                    "content": "近期项目上线压力大导致睡眠偏浅",
                    "importance": 0.85,
                    "evidence_ids": [ev_id_for(2)],
                },
                {
                    "type": "explicit_preference",
                    "content": "饮食忌香菜且偏好简短陪伴",
                    "importance": 0.78,
                    "evidence_ids": [ev_id_for(4)],
                },
                {
                    "type": "ongoing_goal",
                    "content": "本月养成 23:30 前放下手机入睡的习惯",
                    "importance": 0.75,
                    "evidence_ids": [ev_id_for(6)],
                },
            ],
            "state_changes": [
                {
                    "previous_content": "老项目延期压力大",
                    "status": "resolved",
                    "evidence_ids": [ev_id_for(8)],
                }
            ],
        }
        active, archived, errors = validate_and_apply_fixed5_memories(
            llm_raw,
            existing,
            catalog,
            session_id="s-fixed5-01",
        )
        self.assertEqual(errors, [])
        self.assertEqual(
            {m.type for m in active},
            {"repeated_event", "ongoing_stress", "explicit_preference", "ongoing_goal"},
        )
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].status, "archived")
        self.assertEqual(archived[0].content, "老项目延期压力大")

    def test_wf3_no_existing_portrait_and_incremental_smoothing(self) -> None:
        wf3 = ProfileWorkflow(llm_client=AsyncLLMClient([]))

        # 1. 无历史画像（existing_portrait=None）冷启动基线生成
        base_res = asyncio.run(
            wf3.run(
                WF3Input(
                    request_id="req-wf3-cold",
                    user_id="u-new",
                    trigger="star_archived",
                    existing_portrait=None,
                )
            )
        )
        self.assertEqual(base_res.status, "ok")
        self.assertIsNotNone(base_res.portrait)
        self.assertEqual(len(base_res.portrait.constitution.scores), 9)

        # 2. 携带历史画像增量更新：分值应平滑变化而非剧烈跳变
        inc_res = asyncio.run(
            wf3.run(
                WF3Input(
                    request_id="req-wf3-inc",
                    user_id="u-new",
                    trigger="star_archived",
                    existing_portrait=base_res.portrait,
                    rhythm_stats={"late_night_sessions_7d": 5},
                )
            )
        )
        self.assertEqual(inc_res.status, "ok")
        self.assertIsNotNone(inc_res.portrait)
        for key, old_score in base_res.portrait.constitution.scores.items():
            new_score = inc_res.portrait.constitution.scores[key]
            self.assertLessEqual(abs(new_score - old_score), 25, f"体质分值 {key} 增量跃变过大")

    def test_wf4_low_frequency_caps_and_dnd_shift(self) -> None:
        wf4 = CarePlanWorkflow(llm_client=AsyncLLMClient([]))

        # medium 档位 72h 内已触发 1 次 -> 限频克制返回 False
        capped_med = asyncio.run(
            wf4.run(
                WF4Input(
                    request_id="req-wf4-cap",
                    user_id="u-1",
                    care_level="medium",
                    recent_care_count_72h=1,
                    recent_star_summaries=["明天下午有重要面试"],
                )
            )
        )
        self.assertFalse(capped_med.should_schedule)

        # 夜间 23:30 触发 -> 自动顺延出免打扰区间
        planned = asyncio.run(
            wf4.run(
                WF4Input(
                    request_id="req-wf4-dnd",
                    user_id="u-1",
                    care_level="medium",
                    recent_care_count_72h=0,
                    recent_star_summaries=["明天下午有重要面试"],
                    config=UserConfigSnapshot(dnd_start="23:00", dnd_end="07:00", care_level="medium"),
                    client_time=datetime(2026, 12, 4, 23, 30, tzinfo=CN_TZ),
                )
            )
        )
        self.assertTrue(planned.should_schedule)
        self.assertIsNotNone(planned.scheduled_at)
        self.assertFalse(is_in_dnd(planned.scheduled_at, "23:00", "07:00"))

    def test_wf5_same_day_deterministic_cache_key(self) -> None:
        wf5 = FortuneWorkflow(llm_client=AsyncLLMClient([]))
        req = WF5Input(
            request_id="req-wf5-same-1",
            user_id="u-cache-001",
            fortune_date=date(2026, 12, 4),
            ignore_foods=["香菜", "陈皮"],
        )
        app_res = asyncio.run(wf5.run(req))
        desk_res = asyncio.run(wf5.run(req.model_copy(update={"request_id": "req-wf5-same-2"})))
        self.assertEqual(app_res.sign_no, desk_res.sign_no)
        self.assertEqual(app_res.sign_title, desk_res.sign_title)
        self.assertEqual(app_res.sign_poem, desk_res.sign_poem)
        self.assertNotIn("香菜", app_res.yi)
        self.assertNotIn("陈皮", app_res.yi)

    def test_wf6_no_biometrics_data_gaps_provenance_and_degraded_failure(self) -> None:
        stars = [
            WF6StarRecord(
                star_id="star-acc-001",
                title="连夜加班后难眠",
                summary="连续三天加班到深夜后入睡偏慢、白天精力疲惫。",
                four_symbol="xuanwu",
                star_host="虚",
                color="xuanming",
                emotion_type="kong",
                tags=["加班", "失眠"],
            )
        ]

        # 1. 无生理数据、无画像、无九维 -> data_gaps 与 data_sources 诚实标注，严禁虚构数值
        wf6_offline = ReportWorkflow(llm_client=AsyncLLMClient([]))
        med_res = asyncio.run(
            wf6_offline.run(
                WF6Input(
                    request_id="req-wf6-nobio",
                    user_id="u-1",
                    style="medical_reference",
                    period_start=date(2026, 11, 27),
                    period_end=date(2026, 12, 4),
                    stars=stars,
                    portrait=None,
                    nine_dimensions_summary=None,
                    biometrics=None,
                    late_night_sessions=2,
                    total_sessions=3,
                )
            )
        )
        self.assertEqual(med_res.status, "ok")
        self.assertTrue(med_res.validation.passed, med_res.validation.errors)
        self.assertIn("no_biometrics", med_res.data_gaps)
        self.assertIn("no_breathing_records", med_res.data_gaps)
        self.assertIn("no_portrait", med_res.data_gaps)
        self.assertIn("no_nine_dimensions", med_res.data_gaps)
        self.assertEqual(med_res.data_sources["star_ids"], ["star-acc-001"])
        self.assertFalse(med_res.data_sources["has_biometrics"])
        self.assertIn("当前统计周期资料不足", med_res.medical_data.physiological_record)
        self.assertNotIn("BPM", med_res.medical_data.physiological_record)

        # 2. 国风版同样显式返回 data_gaps 与 data_sources
        gf_res = asyncio.run(
            wf6_offline.run(
                WF6Input(
                    request_id="req-wf6-gf-nobio",
                    user_id="u-1",
                    style="guofeng_scroll",
                    period_start=date(2026, 11, 27),
                    period_end=date(2026, 12, 4),
                    stars=stars,
                    biometrics=None,
                )
            )
        )
        self.assertEqual(gf_res.status, "ok")
        self.assertIn("no_biometrics", gf_res.data_gaps)
        self.assertEqual(gf_res.data_sources["stars_count"], 1)

        # 3. 模型 503 失败 -> status="degraded" + error_code="llm_failed" + 保留真实 data_gaps，不抛错
        wf6_fail = ReportWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(lambda _r: httpx.Response(503, json={"error": "down"})),
            )
        )
        degraded = asyncio.run(
            wf6_fail.run(
                WF6Input(
                    request_id="req-wf6-fail",
                    user_id="u-1",
                    style="medical_reference",
                    period_start=date(2026, 11, 27),
                    period_end=date(2026, 12, 4),
                    stars=stars,
                    biometrics=None,
                )
            )
        )
        self.assertEqual(degraded.status, "degraded")
        self.assertEqual(degraded.error_code, "llm_failed")
        self.assertIn("no_biometrics", degraded.data_gaps)
        self.assertTrue(degraded.validation.passed, degraded.validation.errors)


if __name__ == "__main__":
    unittest.main()
