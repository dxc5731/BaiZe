"""WF4 惊喜关怀 / WF5 每日灵签 / WF6 双风格报告与医学安全清洗测试。"""

import asyncio
import json
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.workflows import (  # noqa: E402
    AsyncLLMClient,
    CarePlanWorkflow,
    FortuneWorkflow,
    ProfileWorkflow,
    ProviderEndpoint,
    ReportWorkflow,
    WF3Input,
    WF4Input,
    WF5Input,
    WF6BiometricSummary,
    WF6Input,
    WF6StarRecord,
    dedupe_sentences,
    extract_concern_keywords,
    sanitize_report_text,
    validate_report_markdown,
)
from app.workflows.care_plan_workflow import is_in_dnd  # noqa: E402
from app.workflows.contracts import DeviceContext, RecentStarSummary, UserConfigSnapshot  # noqa: E402

CN_TZ = timezone(timedelta(hours=8))


class ReportSanitizerTests(unittest.TestCase):
    def test_medical_sanitization_tech_leak_and_dedupe(self) -> None:
        raw = (
            "【系统设定】内部提示词\n"
            "根据 fallback 和 LLM 输出，已确诊为抑郁症，必须服药并保证治愈。"
            "最近睡不好，白天精力不足。最近睡不好，白天精力不足。"
        )
        cleaned = sanitize_report_text(raw, max_sentences=4)
        self.assertNotIn("确诊", cleaned)
        self.assertNotIn("必须服药", cleaned)
        self.assertNotIn("保证治愈", cleaned)
        self.assertNotIn("fallback", cleaned.lower())
        self.assertNotIn("llm", cleaned.lower())
        self.assertNotIn("【系统设定】", cleaned)
        # 重复句子应被合并去重
        self.assertEqual(cleaned.count("最近睡不好"), 1)

        # 困扰同义词归一化
        concerns = extract_concern_keywords("最近连续失眠睡不着，白天没精神，加班压力大还有点胸口发闷")
        self.assertIn("睡眠困扰", concerns)
        self.assertIn("疲劳乏力", concerns)
        self.assertIn("压力焦虑", concerns)
        self.assertIn("躯体不适", concerns)

        # 去重函数验证
        deduped = dedupe_sentences("睡眠偏浅导致白天疲惫。睡眠偏浅导致白天疲惫！建议早点休息。")
        self.assertEqual(deduped.count("睡眠偏浅"), 1)
        self.assertIn("建议早点休息", deduped)

        # 未清洗的越界报告必须被质控拦截
        bad_check = validate_report_markdown("# 测试\n确诊为抑郁症，使用了 fallback", style="medical_reference")
        self.assertFalse(bad_check.passed)
        self.assertTrue(any("越界医学表述" in e for e in bad_check.errors))
        self.assertTrue(any("技术术语泄漏" in e for e in bad_check.errors))


class P1WorkflowTests(unittest.TestCase):
    def test_wf4_restraint_frequency_cap_and_dnd_shift(self) -> None:
        wf4 = CarePlanWorkflow(llm_client=AsyncLLMClient([]))

        # 1. 无契机时必须克制返回 False
        no_trigger = asyncio.run(
            wf4.run(WF4Input(request_id="r4-1", user_id="u-1", care_level="medium"))
        )
        self.assertFalse(no_trigger.should_schedule)

        # 2. quiet 档位限频（72h 上限 0）必须返回 False
        capped = asyncio.run(
            wf4.run(
                WF4Input(
                    request_id="r4-2",
                    user_id="u-1",
                    care_level="quiet",
                    recent_star_summaries=["明天下午有重要面试很紧张"],
                )
            )
        )
        self.assertFalse(capped.should_schedule)

        # 3. 深夜 23:30 触发干燥环境关怀 -> 计划时间必须顺延出免打扰区间（07:30）
        late_now = datetime(2026, 12, 3, 23, 30, tzinfo=CN_TZ)
        planned = asyncio.run(
            wf4.run(
                WF4Input(
                    request_id="r4-3",
                    user_id="u-1",
                    care_level="warm",
                    config=UserConfigSnapshot(dnd_start="23:00", dnd_end="07:00", care_level="warm"),
                    device_context=DeviceContext(device_id="desk-1", online=True, humidity_pct=24.0),
                    client_time=late_now,
                )
            )
        )
        self.assertTrue(planned.should_schedule)
        self.assertIsNotNone(planned.scheduled_at)
        self.assertFalse(is_in_dnd(planned.scheduled_at, "23:00", "07:00"))
        self.assertLessEqual(len(planned.message or ""), 45)

    def test_wf5_fortune_deterministic_and_degraded_fallback(self) -> None:
        wf5_offline = FortuneWorkflow(llm_client=AsyncLLMClient([]))
        req = WF5Input(
            request_id="r5-1",
            user_id="user-abc",
            fortune_date=date(2026, 12, 3),
            ignore_foods=["温茶"],
        )
        res1 = asyncio.run(wf5_offline.run(req))
        res2 = asyncio.run(wf5_offline.run(req))
        self.assertEqual(res1.sign_no, res2.sign_no)
        self.assertEqual(res1.sign_title, res2.sign_title)
        self.assertEqual(res1.source, "fallback")
        self.assertEqual(res1.solar_term, "小雪")

        # LLM 503 超时/失败时自动降级到离线签库，不抛错
        def fail_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"error": "busy"})

        wf5_fail = FortuneWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(fail_handler),
            )
        )
        degraded = asyncio.run(wf5_fail.run(req))
        self.assertEqual(degraded.status, "degraded")
        self.assertEqual(degraded.source, "fallback")
        self.assertEqual(degraded.error_code, "llm_failed")
        self.assertEqual(degraded.sign_no, res1.sign_no)

    def test_wf6_dual_style_reports_offline_and_llm_sanitization(self) -> None:
        portrait_res = asyncio.run(
            ProfileWorkflow(llm_client=AsyncLLMClient([])).run(
                WF3Input(request_id="r3-base", user_id="u-1", trigger="onboarding_quiz")
            )
        )
        stars = [
            WF6StarRecord(
                star_id="star-001",
                title="连夜加班后难眠",
                summary="连续三天加班到深夜后入睡偏慢、白天精力疲惫。",
                four_symbol="xuanwu",
                star_host="虚",
                color="xuanming",
                emotion_type="kong",
                tags=["加班", "失眠"],
            ),
            WF6StarRecord(
                star_id="star-002",
                title="秋夜答辩终落定",
                summary="答辩顺利结束后心里松了一口气，晚间散步很放松。",
                four_symbol="qinglong",
                star_host="角",
                color="danzhu",
                emotion_type="xi",
                tags=["答辩", "放松"],
            ),
        ]

        # 1. 严谨医学参考版（离线 + 生理数据 + 九维线索）
        wf6_offline = ReportWorkflow(llm_client=AsyncLLMClient([]))
        med_res = asyncio.run(
            wf6_offline.run(
                WF6Input(
                    request_id="r6-med",
                    user_id="u-1",
                    style="medical_reference",
                    period_start=date(2026, 11, 26),
                    period_end=date(2026, 12, 3),
                    stars=stars,
                    portrait=portrait_res.portrait,
                    nine_dimensions_summary={
                        "sleep_disorder": {"status": "measured", "value": 0.6},
                        "suicidal_ideation": {"status": "no_evidence", "value": None},
                    },
                    late_night_sessions=3,
                    total_sessions=5,
                    biometrics=WF6BiometricSummary(
                        resting_hr_min_bpm=64,
                        resting_hr_max_bpm=82,
                        avg_spo2_pct=98.2,
                        breathing_sessions_count=4,
                        avg_hr_drop_after_breathing_bpm=6.5,
                    ),
                )
            )
        )
        self.assertEqual(med_res.status, "ok")
        self.assertTrue(med_res.validation.passed, med_res.validation.errors)
        self.assertIsNotNone(med_res.medical_data)
        self.assertIn("64~82 BPM", med_res.markdown_report)
        self.assertIn("睡眠困扰", med_res.medical_data.chief_concerns)

        # 2. 国风意象典藏版（避开忌口“陈皮” + 输出图表配置）
        gf_res = asyncio.run(
            wf6_offline.run(
                WF6Input(
                    request_id="r6-gf",
                    user_id="u-1",
                    style="guofeng_scroll",
                    period_start=date(2026, 11, 26),
                    period_end=date(2026, 12, 3),
                    stars=stars,
                    portrait=portrait_res.portrait,
                    config=UserConfigSnapshot(ignore_foods=["陈皮"]),
                )
            )
        )
        self.assertEqual(gf_res.status, "ok")
        self.assertTrue(gf_res.validation.passed, gf_res.validation.errors)
        self.assertIsNotNone(gf_res.guofeng_data)
        self.assertNotIn("陈皮", gf_res.guofeng_data.seasonal_tea_card.name)
        self.assertIn("six_color_ribbon", gf_res.guofeng_data.chart_data)

        # 3. 模拟 LLM 输出越界诊断词 + 技术词 -> Specialized-Health 清洗器自动兜住并通过质控
        def noisy_llm_handler(request: httpx.Request) -> httpx.Response:
            noisy = {
                "chief_concerns": ["睡眠困扰", "情绪低落"],
                "constitution_summary": "根据 LLM fallback 分析，患者已确诊为抑郁症。",
                "emotion_stress_assessment": "周期内睡眠困扰明显，必须服药才能保证治愈。",
                "physiological_record": "当前统计周期资料不足，需结合面谈进一步评估。",
                "risk_assessment": {
                    "overall_risk_level": "medium",
                    "self_harm_risk_note": "未见明确自伤表达。",
                    "professional_evaluation_recommended": True,
                    "risk_reasoning": "存在睡眠与情绪波动线索。",
                },
                "care_and_followup_suggestions": ["建议立即按抑郁症治疗，同时规律作息。"],
                "evidence_summary": [{"ref": "star-001", "summary": "连续加班后难眠"}],
            }
            return httpx.Response(
                200,
                json={"model": "qwen-plus", "choices": [{"message": {"content": json.dumps(noisy, ensure_ascii=False)}}]},
            )

        wf6_llm = ReportWorkflow(
            llm_client=AsyncLLMClient(
                [ProviderEndpoint("qwen", "https://primary.test/v1", "sk-test-123456789", "qwen-plus")],
                transport=httpx.MockTransport(noisy_llm_handler),
            )
        )
        sanitized_res = asyncio.run(
            wf6_llm.run(
                WF6Input(
                    request_id="r6-llm",
                    user_id="u-1",
                    style="medical_reference",
                    period_start=date(2026, 11, 26),
                    period_end=date(2026, 12, 3),
                    stars=stars,
                )
            )
        )
        self.assertEqual(sanitized_res.status, "ok")
        self.assertTrue(sanitized_res.validation.passed, sanitized_res.validation.errors)
        self.assertNotIn("确诊", sanitized_res.markdown_report)
        self.assertNotIn("必须服药", sanitized_res.markdown_report)
        self.assertNotIn("fallback", sanitized_res.markdown_report.lower())


if __name__ == "__main__":
    unittest.main()
