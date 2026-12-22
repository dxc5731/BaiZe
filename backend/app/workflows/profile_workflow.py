"""WF3：“白泽识人卷”动态身心画像迭代工作流。

职责边界：
- 异步触发，与 WF2 凝星彻底解耦：WF3 失败/超时仅返回 ``status="failed"``，A 侧保留旧画像不覆盖，绝不影响凝星结果；
- 初见轻问卷采用确定性映射（``score_onboarding_quiz``），快速稳定建基线；
- 归档后增量平滑迭代：接入真实 LLM 时对九种养生倾向分值强制限制单次变动不超过 ±5 分，避免剧烈跳变；
- 非破坏性配置建议：``config_suggestions`` 为列表，写入 ``user_profiles.config_suggestions``，不自动改写 ``user_configs``。
"""

from __future__ import annotations

import json

from pydantic import ValidationError

from app.workflows.contracts import (
    WF3_TIMEOUT_SECONDS,
    CareNotesFourColumns,
    ConstitutionKey,
    ConstitutionPortrait,
    MemoryItem,
    RhythmSummary,
    StressWordItem,
    WF3ConfigSuggestion,
    WF3EvidenceItem,
    WF3Input,
    WF3Portrait,
    WF3ProfileResult,
    WorkflowErrorCode,
    utcnow,
)
from app.workflows.knowledge_loader import load_prompt, score_onboarding_quiz
from app.workflows.llm_client import AsyncLLMClient, LLMError

_DEFAULT_SCORES: dict[ConstitutionKey, int] = {
    "pinghe": 68,
    "qixu": 48,
    "yangxu": 36,
    "yinxu": 42,
    "tanshi": 34,
    "shire": 30,
    "xueyu": 28,
    "qiyu": 52,
    "tebing": 20,
}

_MAX_SINGLE_STEP_DRIFT = 5


def _clamp_incremental_scores(
    existing: dict[ConstitutionKey, int] | None,
    candidate: dict[ConstitutionKey, int],
) -> dict[ConstitutionKey, int]:
    """当已有画像时，限制单次迭代各倾向分值变动幅度不超过 ±5 分。"""
    if existing is None:
        return {k: max(0, min(100, int(v))) for k, v in candidate.items()}
    smoothed: dict[ConstitutionKey, int] = {}
    for k, old_val in existing.items():
        new_val = int(candidate.get(k, old_val))
        delta = max(-_MAX_SINGLE_STEP_DRIFT, min(_MAX_SINGLE_STEP_DRIFT, new_val - old_val))
        smoothed[k] = max(0, min(100, old_val + delta))
    return smoothed


class ProfileWorkflow:
    """WF3 动态身心画像工作流（支持初见问卷计分 + 真实 LLM 平滑迭代 + 离线确定性兜底）。"""

    def __init__(self, llm_client: AsyncLLMClient | None = None) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()

    @staticmethod
    def _format_breathing_effect_note(req: WF3Input) -> str | None:
        rs = req.rhythm_stats
        if rs is None:
            return None
        if rs.breathing_sessions_7d > 0 and rs.avg_hr_drop_after_breathing is not None:
            return (
                f"近 7 天完成 {rs.breathing_sessions_7d} 次正念呼吸训练，"
                f"正念呼吸后心率平均平复约 {rs.avg_hr_drop_after_breathing:.1f} BPM"
            )
        if rs.avg_hr_drop_after_breathing is not None:
            return f"正念呼吸后心率平均平复约 {rs.avg_hr_drop_after_breathing:.1f} BPM"
        if rs.breathing_sessions_7d > 0:
            return f"近 7 天共完成 {rs.breathing_sessions_7d} 次正念呼吸训练"
        return None

    def _build_evidence(self, req: WF3Input) -> list[WF3EvidenceItem]:
        if req.trigger == "onboarding_quiz":
            return [WF3EvidenceItem(source="quiz", ref=req.request_id)]
        if req.trigger == "biometric_sync":
            return [WF3EvidenceItem(source="biometric", ref=req.request_id)]
        if req.recent_stars:
            return [WF3EvidenceItem(source="star", ref=req.recent_stars[0].star_id)]
        return [WF3EvidenceItem(source="session", ref=req.request_id)]

    async def _run_llm(self, req: WF3Input) -> WF3ProfileResult:
        prompt = load_prompt("wf3_portrait_zh_v1.txt")
        payload = json.dumps(
            {
                "trigger": req.trigger,
                "existing_portrait": (
                    req.existing_portrait.model_dump(mode="json")
                    if req.existing_portrait is not None
                    else None
                ),
                "recent_stars": [s.model_dump(mode="json") for s in req.recent_stars[:15]],
                "new_star": req.new_star.model_dump(mode="json") if req.new_star else None,
                "new_clues": req.new_clues.model_dump(mode="json") if req.new_clues else None,
                "current_config": req.current_config.model_dump(mode="json") if req.current_config else None,
                "rhythm_stats": req.rhythm_stats.model_dump(mode="json") if req.rhythm_stats else None,
            },
            ensure_ascii=False,
        )
        raw, _ = await self._llm.complete_json(
            [
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": (
                        "请输出顶层为字典（JSON Object，含 portrait / config_suggestions / memories 键，禁止输出 JSON 数组或 JSON Patch）的完整画像结果。\n"
                        f"INPUT_JSON:\n{payload}"
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=1500,
            timeout_seconds=WF3_TIMEOUT_SECONDS,
        )

        portrait = WF3Portrait.model_validate(raw["portrait"])
        measured_note = self._format_breathing_effect_note(req)
        if measured_note and (
            not portrait.rhythm.breathing_effect_note
            or "正念呼吸训练" not in portrait.rhythm.breathing_effect_note
            or "BPM" not in portrait.rhythm.breathing_effect_note
        ):
            portrait = portrait.model_copy(
                update={
                    "rhythm": portrait.rhythm.model_copy(
                        update={"breathing_effect_note": measured_note}
                    )
                }
            )
        if req.existing_portrait is not None:
            smoothed_scores = _clamp_incremental_scores(
                req.existing_portrait.constitution.scores,
                portrait.constitution.scores,
            )
            ranked = sorted(smoothed_scores.items(), key=lambda kv: kv[1], reverse=True)
            portrait = portrait.model_copy(
                update={
                    "constitution": portrait.constitution.model_copy(
                        update={
                            "scores": smoothed_scores,
                            "primary_tendency": ranked[0][0],
                            "secondary_tendencies": [k for k, v in ranked[1:3] if v >= 45],
                        }
                    )
                }
            )

        suggestions: list[WF3ConfigSuggestion] = []
        for item in raw.get("config_suggestions") or []:
            try:
                suggestions.append(WF3ConfigSuggestion.model_validate(item))
            except ValidationError:
                continue

        memories: list[MemoryItem] = []
        for item in raw.get("memories") or []:
            try:
                mem = MemoryItem.model_validate(item)
                if mem.importance >= 0.6:
                    memories.append(mem)
            except ValidationError:
                continue

        return WF3ProfileResult(
            status="ok",
            error_code=None,
            retryable=False,
            portrait=portrait,
            config_suggestions=suggestions,
            memories=memories,
            evidence=self._build_evidence(req),
            updated_at=utcnow(),
        )

    async def run(self, req: WF3Input) -> WF3ProfileResult:
        """执行画像增量平滑迭代，永不向外抛未捕获异常。"""
        try:
            # 非初见问卷且已配置真实大模型：优先走 LLM 平滑迭代；若上游模型偶发格式抖动则平滑回退确定性规则
            if req.trigger != "onboarding_quiz" and self._llm.is_configured:
                try:
                    return await self._run_llm(req)
                except Exception:
                    pass

            # 初见轻问卷：使用确定性规则计分建立可靠初始基线
            quiz_tone: str | None = None
            quiz_ratio: int | None = None
            if req.trigger == "onboarding_quiz":
                scores, quiz_tone, quiz_ratio = score_onboarding_quiz(req.quiz)
            else:
                scores = dict(
                    req.existing_portrait.constitution.scores
                    if req.existing_portrait is not None
                    else _DEFAULT_SCORES
                )

            # 按新星情绪做温和增量平滑（单次变动不超过 3 分，防止剧烈跳变）
            if req.new_star is not None:
                if req.new_star.emotion_type in ("you", "nu", "si"):
                    scores["qiyu"] = min(100, scores["qiyu"] + 3)
                elif req.new_star.emotion_type == "kong":
                    scores["yinxu"] = min(100, scores["yinxu"] + 2)
                elif req.new_star.emotion_type == "he":
                    scores["pinghe"] = min(100, scores["pinghe"] + 2)

            if req.rhythm_stats and req.rhythm_stats.late_night_sessions_7d >= 2:
                scores["yinxu"] = min(100, scores["yinxu"] + 3)
                scores["qixu"] = min(100, scores["qixu"] + 2)

            ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
            primary = ranked[0][0]
            secondary = [k for k, v in ranked[1:3] if v >= 45]

            stress_words: list[StressWordItem] = []
            if req.new_clues and req.new_clues.stress_keywords:
                for idx, word in enumerate(req.new_clues.stress_keywords[:5]):
                    stress_words.append(
                        StressWordItem(
                            word=word,
                            weight=max(40, 85 - idx * 10),
                            four_symbol=req.new_star.four_symbol if req.new_star else "xuanwu",
                        )
                    )
            elif req.existing_portrait and req.existing_portrait.stress_wordcloud:
                stress_words = list(req.existing_portrait.stress_wordcloud)
            else:
                stress_words = [
                    StressWordItem(word="作息节律", weight=65, four_symbol="xuanwu"),
                ]

            late_nights = req.rhythm_stats.late_night_sessions_7d if req.rhythm_stats else 0
            rhythm_score = max(35, min(95, 82 - late_nights * 8))

            ignore_foods = set(req.current_config.ignore_foods if req.current_config else [])
            if req.trigger == "onboarding_quiz" and isinstance(req.quiz, dict):
                quiz_ignored = req.quiz.get("q4_ignore_foods") or req.quiz.get("ignore_foods")
                if isinstance(quiz_ignored, list):
                    ignore_foods.update(str(x).strip() for x in quiz_ignored if str(x).strip())

            tea = "陈皮温水慢饮" if "陈皮" not in ignore_foods else "温润白开水"
            diet = "三餐温热规律，晚间少生冷油腻"
            if ignore_foods:
                diet += f"（已避开：{'、'.join(sorted(ignore_foods))}）"

            portrait = WF3Portrait(
                constitution=ConstitutionPortrait(
                    scores=scores,
                    primary_tendency=primary,
                    secondary_tendencies=secondary,
                    summary_text="整体呈日常气郁与偏倦养生倾向参考，适合通过规律起居与缓和呼吸舒展身心。",
                ),
                emotion_weather="近期思虑与疲惫略有起伏，放慢节奏、留出睡前缓冲会更安稳。",
                stress_wordcloud=stress_words,
                rhythm=RhythmSummary(
                    score=rhythm_score,
                    comment="近一周存在少量晚睡波动，建议睡前 30 分钟减少屏幕刺激。",
                    breathing_effect_note=(
                        (
                            f"近 7 天完成 {req.rhythm_stats.breathing_sessions_7d} 次正念呼吸训练，"
                            f"正念呼吸后心率平均平复约 {req.rhythm_stats.avg_hr_drop_after_breathing:.1f} BPM"
                        )
                        if (
                            req.rhythm_stats
                            and req.rhythm_stats.breathing_sessions_7d > 0
                            and req.rhythm_stats.avg_hr_drop_after_breathing is not None
                        )
                        else (
                            f"正念呼吸后心率平均平复约 {req.rhythm_stats.avg_hr_drop_after_breathing:.1f} BPM"
                            if req.rhythm_stats and req.rhythm_stats.avg_hr_drop_after_breathing is not None
                            else (
                                f"近 7 天共完成 {req.rhythm_stats.breathing_sessions_7d} 次正念呼吸训练"
                                if req.rhythm_stats and req.rhythm_stats.breathing_sessions_7d > 0
                                else None
                            )
                        )
                    ),
                ),
                care_notes=CareNotesFourColumns(
                    tea=tea,
                    diet=diet,
                    acupoint="内关穴、太冲穴轻揉各 2 分钟（以微酸胀为度，皮肤破损处勿按）",
                    routine="晚间 23:00 前进入放松流程，可配合 4 组四七八呼吸助眠",
                ),
            )

            suggestions: list[WF3ConfigSuggestion] = []
            for food in req.new_clues.suggested_ignore_foods if req.new_clues else []:
                if food not in ignore_foods:
                    suggestions.append(
                        WF3ConfigSuggestion(
                            field="ignore_foods",
                            action="append",
                            value=food,
                            reason="从近期对话线索中识别到疑似不适食材，建议确认后加入忌口清单",
                            requires_confirm=True,
                        )
                    )

            if req.trigger == "onboarding_quiz":
                suggestions.extend(
                    [
                        WF3ConfigSuggestion(
                            field="personality_tone",
                            action="init_if_unset",
                            value=quiz_tone or "gentle",
                            reason="根据初见轻问卷偏好初始化默认陪伴语调",
                            requires_confirm=False,
                        ),
                        WF3ConfigSuggestion(
                            field="empathy_ratio",
                            action="init_if_unset",
                            value=quiz_ratio if quiz_ratio is not None else 70,
                            reason="根据初见轻问卷作答初始化共情/建议天平",
                            requires_confirm=False,
                        ),
                    ]
                )

            return WF3ProfileResult(
                status="ok",
                error_code=None,
                retryable=False,
                portrait=portrait,
                config_suggestions=suggestions,
                memories=[],
                evidence=self._build_evidence(req),
                updated_at=utcnow(),
            )
        except Exception as exc:
            err_code: WorkflowErrorCode = (
                exc.code  # type: ignore[assignment]
                if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                else "invalid_output"
                if isinstance(exc, ValidationError)
                else "llm_failed"
            )
            return WF3ProfileResult(
                status="failed",
                error_code=err_code,
                retryable=True,
                portrait=None,
                config_suggestions=[],
                memories=[],
                evidence=[],
                updated_at=utcnow(),
            )


profile_workflow = ProfileWorkflow()
