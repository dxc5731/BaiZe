"""WF6：双风格身心健康报告生成工作流（融合 Specialized-Health 医学清洗/校验/模板渲染）。

支持两大输出风格（严格结构化 JSON + 已质控 Markdown 报告）：
1. ``medical_reference``（严谨医学/心理参考版：《阶段性身心状态与日常养生倾向客观评估参考》）：
   - 彻底剥离瑞兽修辞，医生/心理咨询师可读；
   - 复用 Specialized-Health 的危险医学表述自动清洗、工程词清除、困扰同义词归一化与 6 章节质控校验；
   - 无实测生理/九维数据时诚实标注“当前周期资料不足”，绝不伪造数值。
2. ``guofeng_scroll``（国风意象典藏版：《白泽灵犀手札·个人星象与五志调养长卷》）：
   - 温润典雅新中式长卷，同时输出 WebView 可视化图表数据（六色丝带、九宫花瓣、四象统计、心率平复涟漪）
     与避开忌口的节气本草茶方、核心守护穴位卡。
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.workflows.contracts import RiskLevel, WorkflowErrorCode, utcnow
from app.workflows.extended_contracts import (
    WF6_TIMEOUT_SECONDS,
    ReportDataGap,
    WF6EvidenceRef,
    WF6GuardianAcupointCard,
    WF6GuofengReportData,
    WF6Input,
    WF6MedicalReportData,
    WF6ReportResult,
    WF6RiskAssessment,
    WF6SeasonalTeaCard,
    WF6ValidationMeta,
)
from app.workflows.knowledge_loader import get_solar_term, load_knowledge_json, load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError
from app.workflows.report_sanitizer import (
    CONSTITUTION_LABELS_ZH,
    NINE_DIM_LABELS_ZH,
    dedupe_sentences,
    extract_concern_keywords,
    sanitize_report_json,
    sanitize_report_text,
    validate_report_markdown,
)

_FOUR_SYMBOL_ZH = {
    "qinglong": "东方苍龙",
    "zhuque": "南方朱雀",
    "baihu": "西方白虎",
    "xuanwu": "北方玄武",
}

_COLOR_ZH = {
    "danzhu": "丹朱色（喜）",
    "hupo": "琥珀黄（思）",
    "shuangyue": "霜月白（忧）",
    "cangdai": "苍黛青（怒）",
    "xuanming": "玄冥蓝（恐）",
    "wenyu": "温玉莹（和）",
}

_INSUFFICIENT_TEXT = "当前统计周期资料不足，需结合线下访谈或后续持续记录进一步评估。"


class ReportWorkflow:
    """WF6 双风格身心健康报告引擎（100% 无状态）。"""

    def __init__(self, llm_client: AsyncLLMClient | None = None) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()

    def _compute_stats(self, req: WF6Input) -> dict[str, Any]:
        symbol_counts = Counter(s.four_symbol for s in req.stars if s.four_symbol)
        color_counts = Counter(s.color for s in req.stars if s.color)
        emotion_counts = Counter(s.emotion_type for s in req.stars if s.emotion_type)

        combined_text = " ".join(
            f"{s.title} {s.summary} {' '.join(s.tags)}" for s in req.stars
        )
        concerns = extract_concern_keywords(combined_text)

        total_sessions = max(req.total_sessions, len(req.stars))
        late_ratio = round(req.late_night_sessions / total_sessions, 3) if total_sessions > 0 else 0.0

        # 检查九维文本观测中是否存在显著已测量项或安全风险
        measured_dims: list[tuple[str, float]] = []
        high_risk_flag = False
        if isinstance(req.nine_dimensions_summary, dict):
            for dim, info in req.nine_dimensions_summary.items():
                if isinstance(info, dict) and info.get("status") == "measured" and isinstance(info.get("value"), (int, float)):
                    val = float(info["value"])
                    measured_dims.append((dim, val))
                    if dim == "suicidal_ideation" and val > 0:
                        high_risk_flag = True

        if "安全风险" in concerns:
            high_risk_flag = True

        dominant_symbol = symbol_counts.most_common(1)[0][0] if symbol_counts else "xuanwu"
        dominant_color = color_counts.most_common(1)[0][0] if color_counts else "wenyu"

        return {
            "star_count": len(req.stars),
            "total_sessions": total_sessions,
            "late_night_sessions": req.late_night_sessions,
            "late_night_ratio": late_ratio,
            "four_symbol_counts": dict(symbol_counts),
            "color_counts": dict(color_counts),
            "emotion_counts": dict(emotion_counts),
            "dominant_symbol": dominant_symbol,
            "dominant_color": dominant_color,
            "normalized_concerns": concerns,
            "measured_nine_dims": measured_dims,
            "high_risk_flag": high_risk_flag,
        }

    def _build_physiological_text(self, req: WF6Input) -> str:
        bio = req.biometrics
        if bio is None:
            return f"硬件生理实测与呼吸干预记录：{_INSUFFICIENT_TEXT}"
        parts: list[str] = []
        if bio.resting_hr_min_bpm is not None and bio.resting_hr_max_bpm is not None:
            parts.append(f"周期内实测静息心率区间为 {bio.resting_hr_min_bpm}~{bio.resting_hr_max_bpm} BPM")
        if bio.avg_spo2_pct is not None:
            parts.append(f"血氧饱和度均值约为 {bio.avg_spo2_pct:.1f}%")
        if bio.breathing_sessions_count > 0:
            if bio.avg_hr_drop_after_breathing_bpm is not None:
                parts.append(
                    f"共完成 {bio.breathing_sessions_count} 次正念呼吸训练，训练后心率平均下降约 {bio.avg_hr_drop_after_breathing_bpm:.1f} BPM"
                )
            else:
                parts.append(f"共完成 {bio.breathing_sessions_count} 次正念呼吸训练")
        if bio.avg_temperature_c is not None or bio.avg_humidity_pct is not None:
            env = []
            if bio.avg_temperature_c is not None:
                env.append(f"均温 {bio.avg_temperature_c:.1f}℃")
            if bio.avg_humidity_pct is not None:
                env.append(f"均湿 {bio.avg_humidity_pct:.0f}%")
            parts.append("桌面微环境记录：" + "、".join(env))
        if not parts:
            return f"硬件生理实测与呼吸干预记录：{_INSUFFICIENT_TEXT}"
        return "；".join(parts) + "。（注：以上为非医疗级消费传感器记录，仅作趋势参考。）"

    def _build_medical_offline(self, req: WF6Input, stats: dict[str, Any]) -> WF6MedicalReportData:
        concerns = stats["normalized_concerns"] or (["日常倾谈记录较少"] if not req.stars else ["一般日常情绪与起居波动"])

        # 日常养生倾向 + 九维特征总结
        const_parts: list[str] = []
        if req.portrait is not None:
            c = req.portrait.constitution
            primary_zh = CONSTITUTION_LABELS_ZH.get(c.primary_tendency, c.primary_tendency)
            sec_zh = [CONSTITUTION_LABELS_ZH.get(k, k) for k in c.secondary_tendencies]
            const_parts.append(
                f"当前日常养生倾向以{primary_zh}为主（{c.scores.get(c.primary_tendency, 0)} 分）"
                + (f"，兼见{'、'.join(sec_zh)}" if sec_zh else "")
                + "。"
            )
            const_parts.append(sanitize_report_text(c.summary_text))
        else:
            const_parts.append(f"日常养生倾向基线：{_INSUFFICIENT_TEXT}")

        if stats["measured_nine_dims"]:
            dim_desc = "、".join(
                f"{NINE_DIM_LABELS_ZH.get(d, d)}（文本观察值 {v:.2f}）"
                for d, v in stats["measured_nine_dims"]
            )
            const_parts.append(f"九维文本观察线索（非诊断量表）：{dim_desc}。")

        # 情绪与应激评估
        if stats["color_counts"]:
            color_desc = "、".join(
                f"{_COLOR_ZH.get(k, k)} {v} 次" for k, v in stats["color_counts"].items()
            )
            emo_text = (
                f"本周期（{req.period_start} 至 {req.period_end}）共归档 {stats['star_count']} 颗记忆星辰，"
                f"情绪色分布为：{color_desc}；核心困扰集中在{'、'.join(concerns[:4])}。"
            )
            if stats["late_night_sessions"] > 0:
                emo_text += f"周期内记录深夜（23:30 后）交互 {stats['late_night_sessions']} 次（占比 {stats['late_night_ratio'] * 100:.1f}%）。"
        else:
            emo_text = _INSUFFICIENT_TEXT

        # 风险评估
        overall_risk: RiskLevel = "low"
        if stats["high_risk_flag"]:
            overall_risk = "high"
            self_harm_note = "周期文本或九维观测中出现安全风险相关线索，建议立即由专业人员介入面对面评估与安全确认。"
            pro_eval = True
            risk_reason = "检测到显性安全风险关键词或高危九维观测线索。"
        elif len(stats["normalized_concerns"]) >= 3 or stats["late_night_sessions"] >= 4:
            overall_risk = "medium"
            self_harm_note = "周期文本中未见明确自伤或自杀计划表达；因存在多项持续困扰或频繁晚睡，仍建议结合面对面沟通确认。"
            pro_eval = True
            risk_reason = f"多项困扰并存（{'、'.join(concerns[:4])}），建议持续跟踪并视情况预约专业支持。"
        else:
            self_harm_note = "周期现有文本记录中未见明确自伤或自杀风险表达；如近况有变化请及时向信任的人或专业机构求助。"
            pro_eval = False
            risk_reason = "现有记录以轻度日常波动为主，暂未见明显急性高危线索。"

        suggestions = [
            "保持相对规律的作息与睡前放松流程，持续记录睡眠与情绪起伏，便于复盘趋势。",
            "若相关睡眠困扰、情绪低落或躯体不适持续超过两周或明显影响学习工作，建议携带本参考记录前往正规医院或心理咨询中心进行专业评估。",
        ]
        if overall_risk == "high":
            suggestions.insert(
                0,
                "【优先安全提示】如当前存在伤害自己的想法或急性躯体不适，请立即联系身边信任的人，并拨打全国心理援助热线 12356 或急救电话 120。",
            )

        evidence = [
            WF6EvidenceRef(
                ref=s.star_id,
                summary=sanitize_report_text(f"《{s.title}》：{s.summary}", max_chars=80),
            )
            for s in req.stars[:6]
        ]

        return WF6MedicalReportData(
            period_overview={
                "period_start": req.period_start.isoformat(),
                "period_end": req.period_end.isoformat(),
                "archived_stars": stats["star_count"],
                "total_sessions": stats["total_sessions"],
                "late_night_sessions": stats["late_night_sessions"],
                "late_night_ratio": stats["late_night_ratio"],
            },
            chief_concerns=concerns[:6],
            constitution_summary=dedupe_sentences(" ".join(const_parts)),
            emotion_stress_assessment=dedupe_sentences(emo_text),
            physiological_record=self._build_physiological_text(req),
            risk_assessment=WF6RiskAssessment(
                overall_risk_level=overall_risk,
                self_harm_risk_note=self_harm_note,
                professional_evaluation_recommended=pro_eval,
                risk_reasoning=risk_reason,
            ),
            care_and_followup_suggestions=suggestions,
            evidence_summary=evidence,
        )

    def _render_medical_markdown(self, req: WF6Input, data: WF6MedicalReportData) -> str:
        ov = data.period_overview
        concerns_md = "\n".join(f"- {c}" for c in data.chief_concerns) or f"- {_INSUFFICIENT_TEXT}"
        sugg_md = "\n".join(f"- {s}" for s in data.care_and_followup_suggestions)
        ev_md = (
            "\n".join(f"- `{e.ref}`：{e.summary}" for e in data.evidence_summary)
            if data.evidence_summary
            else f"- {_INSUFFICIENT_TEXT}"
        )

        return (
            f"# {data.report_title}\n\n"
            f"> 报告性质：{data.disclaimer}\n\n"
            f"## 一、周期客观概览\n\n"
            f"| 项目 | 记录 |\n"
            f"| --- | --- |\n"
            f"| 统计周期 | {req.period_start} 至 {req.period_end} |\n"
            f"| 归档倾谈星辰数 | {ov.get('archived_stars', len(req.stars))} 颗 |\n"
            f"| 有效交互会话数 | {ov.get('total_sessions', req.total_sessions)} 次 |\n"
            f"| 深夜交互频次（23:30 后） | {ov.get('late_night_sessions', req.late_night_sessions)} 次（占比 {ov.get('late_night_ratio', 0) * 100:.1f}%） |\n\n"
            f"## 二、日常养生倾向与特征参考\n\n"
            f"{data.constitution_summary}\n\n"
            f"主要关注困扰归一化标签：\n{concerns_md}\n\n"
            f"## 三、情绪与心理应激客观评估\n\n"
            f"{data.emotion_stress_assessment}\n\n"
            f"周期证据摘录：\n{ev_md}\n\n"
            f"## 四、硬件生理实测与呼吸干预记录\n\n"
            f"{data.physiological_record}\n\n"
            f"## 五、风险评估与后续建议\n\n"
            f"- 综合风险等级：{data.risk_assessment.overall_risk_level}\n"
            f"- 是否建议专业人员进一步评估：{'是' if data.risk_assessment.professional_evaluation_recommended else '暂按常规持续观察'}\n"
            f"- 自伤 / 安全风险说明：{data.risk_assessment.self_harm_risk_note}\n"
            f"- 风险判断依据：{data.risk_assessment.risk_reasoning}\n\n"
            f"后续支持与沟通建议：\n{sugg_md}\n\n"
            f"## 六、报告局限性与临床免责声明\n\n"
            f"1. {data.disclaimer}\n"
            f"2. 本报告基于有限时间窗口内的自述文本与日常设备记录自动整理，可能存在信息不全或语境偏差，不能替代面对面医学或心理专业评估。\n"
            f"3. 若出现明确自伤、自杀、他伤或急性躯体急症，请立即联系当地紧急医疗（120）或全国心理援助热线（12356）。\n"
        )

    def _build_guofeng_chart_data(self, req: WF6Input, stats: dict[str, Any]) -> dict[str, Any]:
        return {
            "six_color_ribbon": [
                {"color": color, "label": _COLOR_ZH.get(color, color), "count": stats["color_counts"].get(color, 0)}
                for color in ("danzhu", "hupo", "shuangyue", "cangdai", "xuanming", "wenyu")
            ],
            "four_symbol_counts": [
                {"four_symbol": sym, "label": _FOUR_SYMBOL_ZH.get(sym, sym), "count": stats["four_symbol_counts"].get(sym, 0)}
                for sym in ("qinglong", "zhuque", "baihu", "xuanwu")
            ],
            "constitution_petals": (
                req.portrait.constitution.scores if req.portrait is not None else {}
            ),
            "breathing_hr_ripple": {
                "sessions": req.biometrics.breathing_sessions_count if req.biometrics else 0,
                "avg_drop_bpm": req.biometrics.avg_hr_drop_after_breathing_bpm if req.biometrics else None,
            },
        }

    def _build_guofeng_offline(self, req: WF6Input, stats: dict[str, Any]) -> WF6GuofengReportData:
        dt = datetime(req.period_end.year, req.period_end.month, req.period_end.day, tzinfo=timezone.utc)
        solar_term = get_solar_term(req.client_time or dt)
        dom_sym_zh = _FOUR_SYMBOL_ZH.get(stats["dominant_symbol"], "北方玄武")
        dom_color_zh = _COLOR_ZH.get(stats["dominant_color"], "温玉莹（和）")

        ignore_foods = set(req.config.ignore_foods if req.config else [])
        if "陈皮" in ignore_foods:
            tea_card = WF6SeasonalTeaCard(
                name="温润炒麦芽清饮",
                ingredients="家常炒麦芽少许、温热水冲泡",
                note="顺应节气温饮舒缓；如对谷物麦芽敏感请替换为温白开水。",
            )
        else:
            tea_card = WF6SeasonalTeaCard(
                name="陈皮温水慢饮",
                ingredients="日常食用级陈皮 1~2 小瓣、温热水冲泡 3~5 分钟",
                note="仅作日常风味温饮，非药用方剂；柑橘过敏或胃酸反流者慎饮。",
            )

        acu_card = WF6GuardianAcupointCard(
            name="内关穴（GB/T 12346-2021）",
            location_brief="腕掌侧横纹正中向上约三横指（2 寸）、两筋之间",
            method_brief="指腹轻柔按揉双侧各 1~2 分钟，以微酸胀为度；皮肤破损或急性胸痛时勿按。",
        )

        poetry = (
            f"自 {req.period_start} 至 {req.period_end}，正值{solar_term}时节，你的星野共点亮 {stats['star_count']} 颗记忆微光。"
            f"此间以{dom_sym_zh}星域最为明朗，心境底色多见{dom_color_zh}。"
            "起伏本是人间常态，无论是深夜思虑还是偶得清欢，每一颗落入星图的微光都在见证你一步步安顿自己。"
        )
        letter = (
            f"见字如晤。这一段日子你走得很认真，有时夜深仍挂念手头的事，也有时刻悄悄把自己哄回了安稳。"
            f"{solar_term}风起，愿你在忙碌间隙记得添衣、喝温水，睡前留几分钟慢慢呼吸。"
            "不必事事追求满分，往前走也好、歇一歇也好，白泽都在桌边替你守着灯火。"
        )

        return WF6GuofengReportData(
            scroll_title=f"{solar_term} · 白泽灵犀调养长卷",
            seal_phrase="守心安澜",
            solar_term=solar_term,
            starfield_poetry=poetry,
            chart_data=self._build_guofeng_chart_data(req, stats),
            seasonal_tea_card=tea_card,
            guardian_acupoint_card=acu_card,
            baize_letter=letter,
        )

    def _render_guofeng_markdown(self, req: WF6Input, data: WF6GuofengReportData) -> str:
        return (
            f"# {data.scroll_title}\n\n"
            f"> 印鉴：**{data.seal_phrase}** ｜ 节气：{data.solar_term} ｜ 周期：{req.period_start} 至 {req.period_end}\n\n"
            f"## 一、星空巡礼意象解读\n\n"
            f"{data.starfield_poetry}\n\n"
            f"## 二、节气本草与守护穴位卡\n\n"
            f"### 当季温饮：{data.seasonal_tea_card.name}\n"
            f"- 食材配料：{data.seasonal_tea_card.ingredients}\n"
            f"- 温饮提示：{data.seasonal_tea_card.note}\n\n"
            f"### 核心守护穴位：{data.guardian_acupoint_card.name}\n"
            f"- 定位参考：{data.guardian_acupoint_card.location_brief}\n"
            f"- 轻揉方法：{data.guardian_acupoint_card.method_brief}\n\n"
            f"## 三、白泽手书寄语\n\n"
            f"{data.baize_letter}\n\n"
            f"## 四、温和边界声明\n\n"
            f"{data.disclaimer}\n"
        )

    def _compute_data_gaps_and_sources(
        self, req: WF6Input, stats: dict[str, Any]
    ) -> tuple[list[ReportDataGap], dict[str, Any]]:
        gaps: list[ReportDataGap] = []
        if not req.stars:
            gaps.append("no_stars")
        if req.portrait is None:
            gaps.append("no_portrait")
        if not stats["measured_nine_dims"]:
            gaps.append("no_nine_dimensions")

        bio = req.biometrics
        has_bio_metrics = bool(
            bio is not None
            and any(
                val is not None
                for val in (
                    bio.resting_hr_min_bpm,
                    bio.resting_hr_max_bpm,
                    bio.avg_spo2_pct,
                    bio.avg_temperature_c,
                    bio.avg_humidity_pct,
                )
            )
        )
        if not has_bio_metrics:
            gaps.append("no_biometrics")

        has_breathing = bool(bio is not None and bio.breathing_sessions_count > 0)
        if not has_breathing:
            gaps.append("no_breathing_records")

        sources: dict[str, Any] = {
            "period_start": req.period_start.isoformat(),
            "period_end": req.period_end.isoformat(),
            "stars_count": len(req.stars),
            "star_ids": [s.star_id for s in req.stars],
            "total_sessions": stats["total_sessions"],
            "has_portrait": req.portrait is not None,
            "has_nine_dimensions": bool(stats["measured_nine_dims"]),
            "has_biometrics": has_bio_metrics,
            "has_breathing_records": has_breathing,
        }
        return gaps, sources

    async def run(self, req: WF6Input) -> WF6ReportResult:
        """生成双风格身心健康报告并执行强制医学清洗与质控校验，永不向外抛未捕获异常。"""
        stats = self._compute_stats(req)
        has_evidence = bool(req.stars)
        data_gaps, data_sources = self._compute_data_gaps_and_sources(req, stats)

        if req.style == "medical_reference":
            return await self._run_medical(req, stats, has_evidence, data_gaps, data_sources)
        return await self._run_guofeng(req, stats, has_evidence, data_gaps, data_sources)

    async def _run_medical(
        self,
        req: WF6Input,
        stats: dict[str, Any],
        has_evidence: bool,
        data_gaps: list[ReportDataGap],
        data_sources: dict[str, Any],
    ) -> WF6ReportResult:
        status = "ok"
        error_code: WorkflowErrorCode | None = None
        data: WF6MedicalReportData

        if self._llm.is_configured:
            try:
                prompt = load_prompt("wf6_medical_report_zh_v1.txt")
                payload = json.dumps(
                    {
                        "period_start": req.period_start.isoformat(),
                        "period_end": req.period_end.isoformat(),
                        "stats": stats,
                        "data_gaps": data_gaps,
                        "stars": [s.model_dump(mode="json") for s in req.stars[:20]],
                        "portrait": req.portrait.model_dump(mode="json") if req.portrait else None,
                        "biometrics": req.biometrics.model_dump(mode="json") if req.biometrics else None,
                    },
                    ensure_ascii=False,
                )
                raw, _ = await self._llm.complete_json(
                    [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
                    ],
                    temperature=0.2,
                    max_tokens=1800,
                    timeout_seconds=WF6_TIMEOUT_SECONDS,
                )
                sanitized_raw = sanitize_report_json(raw)
                sanitized_raw["period_overview"] = {
                    "period_start": req.period_start.isoformat(),
                    "period_end": req.period_end.isoformat(),
                    "archived_stars": stats["star_count"],
                    "total_sessions": stats["total_sessions"],
                    "late_night_sessions": stats["late_night_sessions"],
                    "late_night_ratio": stats["late_night_ratio"],
                }
                data = WF6MedicalReportData.model_validate(sanitized_raw)
                if req.biometrics and (
                    req.biometrics.breathing_sessions_count > 0
                    or req.biometrics.resting_hr_min_bpm is not None
                ):
                    det_phys = self._build_physiological_text(req)
                    if "正念呼吸训练" not in data.physiological_record or "BPM" not in data.physiological_record:
                        data = data.model_copy(update={"physiological_record": det_phys})
            except Exception as exc:
                status = "degraded"
                error_code = (
                    exc.code  # type: ignore[assignment]
                    if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                    else "invalid_output"
                    if isinstance(exc, ValidationError)
                    else "llm_failed"
                )
                data = self._build_medical_offline(req, stats)
        else:
            data = self._build_medical_offline(req, stats)

        # 终极清洗与质控校验（移植自 Specialized-Health ReportValidationService）
        cleaned_data = WF6MedicalReportData.model_validate(sanitize_report_json(data.model_dump(mode="json")))
        markdown = sanitize_report_text(
            self._render_medical_markdown(req, cleaned_data),
            strip_tech_words=True,
        )
        check = validate_report_markdown(markdown, style="medical_reference", has_evidence=has_evidence)

        return WF6ReportResult(
            status=status,  # type: ignore[arg-type]
            style="medical_reference",
            period_start=req.period_start,
            period_end=req.period_end,
            medical_data=cleaned_data,
            guofeng_data=None,
            markdown_report=markdown,
            data_gaps=data_gaps,
            data_sources=data_sources,
            validation=WF6ValidationMeta(
                passed=check.passed,
                errors=check.errors,
                warnings=check.warnings,
            ),
            error_code=error_code,
            generated_at=utcnow(),
        )

    async def _run_guofeng(
        self,
        req: WF6Input,
        stats: dict[str, Any],
        has_evidence: bool,
        data_gaps: list[ReportDataGap],
        data_sources: dict[str, Any],
    ) -> WF6ReportResult:
        status = "ok"
        error_code: WorkflowErrorCode | None = None
        dt = datetime(req.period_end.year, req.period_end.month, req.period_end.day, tzinfo=timezone.utc)
        solar_term = get_solar_term(req.client_time or dt)
        chart_data = self._build_guofeng_chart_data(req, stats)

        if self._llm.is_configured:
            try:
                prompt = load_prompt("wf6_guofeng_report_zh_v1.txt")
                payload = json.dumps(
                    {
                        "period_start": req.period_start.isoformat(),
                        "period_end": req.period_end.isoformat(),
                        "solar_term": solar_term,
                        "stats": stats,
                        "data_gaps": data_gaps,
                        "ignore_foods": req.config.ignore_foods if req.config else [],
                        "stars": [s.model_dump(mode="json") for s in req.stars[:15]],
                    },
                    ensure_ascii=False,
                )
                raw, _ = await self._llm.complete_json(
                    [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
                    ],
                    temperature=0.6,
                    max_tokens=1500,
                    timeout_seconds=WF6_TIMEOUT_SECONDS,
                )
                sanitized_raw = sanitize_report_json(raw)
                sanitized_raw["solar_term"] = solar_term
                sanitized_raw["chart_data"] = chart_data
                data = WF6GuofengReportData.model_validate(sanitized_raw)
            except Exception as exc:
                status = "degraded"
                error_code = (
                    exc.code  # type: ignore[assignment]
                    if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                    else "invalid_output"
                    if isinstance(exc, ValidationError)
                    else "llm_failed"
                )
                data = self._build_guofeng_offline(req, stats)
        else:
            data = self._build_guofeng_offline(req, stats)

        cleaned_data = WF6GuofengReportData.model_validate(sanitize_report_json(data.model_dump(mode="json")))
        markdown = sanitize_report_text(
            self._render_guofeng_markdown(req, cleaned_data),
            strip_tech_words=True,
        )
        check = validate_report_markdown(markdown, style="guofeng_scroll", has_evidence=has_evidence)

        return WF6ReportResult(
            status=status,  # type: ignore[arg-type]
            style="guofeng_scroll",
            period_start=req.period_start,
            period_end=req.period_end,
            medical_data=None,
            guofeng_data=cleaned_data,
            markdown_report=markdown,
            data_gaps=data_gaps,
            data_sources=data_sources,
            validation=WF6ValidationMeta(
                passed=check.passed,
                errors=check.errors,
                warnings=check.warnings,
            ),
            error_code=error_code,
            generated_at=utcnow(),
        )


report_workflow = ReportWorkflow()
