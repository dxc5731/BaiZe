"""WF3：“白泽识人卷”动态身心画像迭代工作流。

职责边界：
- 异步触发，与 WF2 凝星彻底解耦：WF3 失败/超时仅返回 ``status="failed"``，A 侧保留旧画像不覆盖，绝不影响凝星结果；
- 非破坏性配置建议：``config_suggestions`` 为列表，写入 ``user_profiles.config_suggestions``，不自动改写 ``user_configs``。
"""

from app.workflows.contracts import (
    CareNotesFourColumns,
    ConstitutionKey,
    ConstitutionPortrait,
    RhythmSummary,
    StressWordItem,
    WF3ConfigSuggestion,
    WF3EvidenceItem,
    WF3Input,
    WF3Portrait,
    WF3ProfileResult,
    utcnow,
)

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


class ProfileWorkflow:
    """WF3 动态身心画像工作流（当前为契约冻结期确定性 Mock 实现）。"""

    async def run(self, req: WF3Input) -> WF3ProfileResult:
        """执行画像增量平滑迭代，永不向外抛未捕获异常。"""
        try:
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
                        f"正念呼吸后心率平均平复约 {req.rhythm_stats.avg_hr_drop_after_breathing:.1f} BPM"
                        if req.rhythm_stats and req.rhythm_stats.avg_hr_drop_after_breathing is not None
                        else None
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
                            value="gentle",
                            reason="根据初见轻问卷偏好初始化默认陪伴语调",
                            requires_confirm=False,
                        ),
                        WF3ConfigSuggestion(
                            field="empathy_ratio",
                            action="init_if_unset",
                            value=70,
                            reason="根据初见轻问卷作答初始化共情/建议天平",
                            requires_confirm=False,
                        ),
                    ]
                )

            evidence: list[WF3EvidenceItem] = []
            if req.trigger == "onboarding_quiz":
                evidence.append(WF3EvidenceItem(source="quiz", ref=req.request_id))
            elif req.recent_stars:
                evidence.append(WF3EvidenceItem(source="star", ref=req.recent_stars[0].star_id))
            else:
                evidence.append(WF3EvidenceItem(source="session", ref=req.request_id))

            return WF3ProfileResult(
                status="ok",
                error_code=None,
                retryable=False,
                portrait=portrait,
                config_suggestions=suggestions,
                memories=[],
                evidence=evidence,
                updated_at=utcnow(),
            )
        except Exception:
            return WF3ProfileResult(
                status="failed",
                error_code="llm_failed",
                retryable=True,
                portrait=None,
                config_suggestions=[],
                memories=[],
                evidence=[],
                updated_at=utcnow(),
            )


profile_workflow = ProfileWorkflow()
