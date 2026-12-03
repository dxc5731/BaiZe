"""WF2：“四象·二十八星宿”会话关闭凝星归档工作流。

职责边界：
- 100% 无状态：B 只根据完整消息列表和近 5 颗星返回 ``WF2Result``，由 A 侧负责落库 ``stars`` / ``memories`` 与推送通知；
- 价值过滤：访客态、空对话或纯控制短指令返回 ``archived=False``；
- 真实模型接入：配置 API Key 时调用 ``AsyncLLMClient.complete_json`` 并严格校验四象/28 宿/六色与典籍小注；
- 异常兜底：模型超时或 JSON 校验失败时返回规则兜底星（``status="degraded"``），不丢用户凝星体验。
"""

from __future__ import annotations

import json

from pydantic import ValidationError

from app.workflows.contracts import (
    WF2_TIMEOUT_SECONDS,
    EmotionType,
    FourSymbol,
    MemoryItem,
    StarColor,
    StarHost,
    WF2CareDetail,
    WF2Input,
    WF2ProfileClues,
    WF2Result,
    WF2StarPayload,
    WorkflowErrorCode,
    utcnow,
)
from app.workflows.knowledge_loader import get_classic_note, load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError

_CONTROL_ONLY_PHRASES = {
    "在吗",
    "白泽",
    "你好",
    "调小音量",
    "调大音量",
    "闭上眼睛",
    "关闭灵眸",
    "测试",
}


class StarArchiveWorkflow:
    """WF2 凝星归档工作流（支持真实 LLM + 离线确定性规则兜底）。"""

    def __init__(self, llm_client: AsyncLLMClient | None = None) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()

    def _classify_mock(
        self, combined_text: str
    ) -> tuple[FourSymbol, StarHost, StarColor, EmotionType, str, list[str]]:
        if any(k in combined_text for k in ("睡", "失眠", "熬夜", "胃", "累", "疲惫", "喝水", "头痛")):
            return ("xuanwu", "虚", "xuanming", "kong", "bedtime", ["睡眠", "调养"])
        if any(k in combined_text for k in ("加班", "答辩", "考试", "项目", "工作", "论文", "面试")):
            return ("qinglong", "角", "hupo", "si", "work", ["工作学习", "思虑"])
        if any(k in combined_text for k in ("焦虑", "委屈", "难过", "烦", "崩溃", "迷茫")):
            return ("baihu", "参", "shuangyue", "you", "reflection", ["情绪疏导", "倾诉"])
        return ("zhuque", "翼", "wenyu", "he", "daily", ["日常倾谈", "陪伴"])

    def _fallback_star(self, req: WF2Input, user_texts: list[str]) -> WF2StarPayload:
        first = user_texts[0].strip()
        title = (first[:8] + "的倾谈") if len(first) <= 6 else first[:10]
        summary = f"本次倾谈围绕“{first[:40]}”展开，已为你保留这段心境记录，可随时在星野回看或引星续谈。"
        return WF2StarPayload(
            title=title,
            summary=summary,
            four_symbol="xuanwu",
            star_host="壁",
            color="wenyu",
            emotion_type="he",
            scene_tag="daily",
            tags=["倾谈记录"],
            source=req.source,
            star_time=req.client_time or utcnow(),
            classic_note=get_classic_note("xuanwu", "壁", "wenyu"),
            care_note="本次凝星已按温和默认归档保留，建议放松肩颈、喝杯温水休整片刻。",
        )

    async def _run_llm(self, req: WF2Input) -> WF2Result:
        prompt = load_prompt("wf2_star_archive_zh_v1.txt")
        payload = json.dumps(
            {
                "session_id": req.session_id,
                "source": req.source,
                "client_time": (req.client_time or utcnow()).isoformat(),
                "messages": [
                    {"role": m.role, "content": m.content}
                    for m in req.messages[-30:]
                ],
                "recent_stars": [
                    {
                        "title": s.title,
                        "four_symbol": s.four_symbol,
                        "star_host": s.star_host,
                    }
                    for s in req.recent_stars[:5]
                ],
            },
            ensure_ascii=False,
        )
        raw, _ = await self._llm.complete_json(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
            ],
            temperature=0.2,
            max_tokens=1200,
            timeout_seconds=WF2_TIMEOUT_SECONDS,
        )

        archived = bool(raw.get("archived", False))
        if not archived:
            return WF2Result(
                status="ok",
                archived=False,
                reason=str(raw.get("reason") or "insufficient_content"),
                star=None,
                memories=[],
                profile_clues=None,
            )

        raw_star = dict(raw.get("star") or {})
        raw_star.setdefault("source", req.source)
        raw_star.setdefault("star_time", (req.client_time or utcnow()).isoformat())
        star = WF2StarPayload.model_validate(raw_star)
        if not star.classic_note:
            star = star.model_copy(
                update={"classic_note": get_classic_note(star.four_symbol, star.star_host, star.color)}
            )

        memories: list[MemoryItem] = []
        for item in raw.get("memories") or []:
            try:
                mem = MemoryItem.model_validate(
                    {
                        **item,
                        "evidence": item.get("evidence")
                        or {"source": "session", "session_id": req.session_id},
                    }
                )
                if mem.importance >= 0.6:
                    memories.append(mem)
            except (ValidationError, TypeError):
                continue

        clues = None
        if isinstance(raw.get("profile_clues"), dict):
            clues = WF2ProfileClues.model_validate(raw["profile_clues"])

        return WF2Result(
            status="ok",
            archived=True,
            reason=None,
            star=star,
            memories=memories,
            profile_clues=clues,
        )

    async def run(self, req: WF2Input) -> WF2Result:
        """执行凝星归档，永不向外抛未捕获异常。"""
        user_texts = [
            m.content.strip()
            for m in req.messages
            if m.role == "user" and m.content and m.content.strip()
        ]

        if req.is_guest:
            return WF2Result(
                status="ok",
                archived=False,
                reason="guest_session",
                star=None,
                memories=[],
            )

        if not user_texts:
            return WF2Result(
                status="ok",
                archived=False,
                reason="insufficient_content",
                star=None,
                memories=[],
            )

        joined = " ".join(user_texts)
        if len(user_texts) == 1 and (joined in _CONTROL_ONLY_PHRASES or len(joined) <= 3):
            return WF2Result(
                status="ok",
                archived=False,
                reason="control_only",
                star=None,
                memories=[],
            )

        try:
            if self._llm.is_configured:
                return await self._run_llm(req)

            four_symbol, star_host, color, emotion_type, scene_tag, tags = self._classify_mock(joined)
            snippet = user_texts[0][:10]
            title = snippet if 4 <= len(snippet) <= 10 else f"{snippet[:6]}之记"
            if len(title) < 4:
                title = f"今日倾谈·{star_host}宿"
            summary = (
                f"你在本次倾谈中提到“{joined[:60]}”。"
                "这段感受已被细心收进星野，之后随时可以回看重评或发起引星续谈。"
            )
            late_night = bool(req.client_time and (req.client_time.hour >= 23 or req.client_time.hour < 5))
            care_note_text = (
                "建议睡前减少屏幕刺激，配合四七八呼吸（AC-BREATHE-478）与温水放松。"
                if scene_tag == "bedtime"
                else "宜适度离开屏幕起身活动，按揉内关或太冲穴 2 分钟舒展身心。"
            )

            star = WF2StarPayload(
                title=title,
                summary=summary,
                four_symbol=four_symbol,
                star_host=star_host,
                color=color,
                emotion_type=emotion_type,
                scene_tag=scene_tag,
                tags=tags,
                source=req.source,
                star_time=req.client_time or utcnow(),
                classic_note=get_classic_note(four_symbol, star_host, color),
                care_note=care_note_text,
                care_detail=WF2CareDetail(
                    acupoint_code="AC-BREATHE-478" if scene_tag == "bedtime" else None,
                    late_night_flag=late_night,
                ),
            )

            memories: list[MemoryItem] = []
            stress_keywords: list[str] = []
            if any(k in joined for k in ("加班", "失眠", "睡不好", "压力")):
                memories.append(
                    MemoryItem(
                        type="ongoing_stress",
                        content=f"近期存在疲惫或睡眠困扰：{user_texts[0][:30]}",
                        importance=0.7,
                        status="active",
                        evidence={"source": "session", "session_id": req.session_id},
                    )
                )
                stress_keywords.append("睡眠与疲惫")

            return WF2Result(
                status="ok",
                archived=True,
                reason=None,
                star=star,
                memories=memories,
                profile_clues=WF2ProfileClues(
                    stress_keywords=stress_keywords,
                    suggested_ignore_foods=[],
                    habit_clues=[],
                ),
            )
        except Exception as exc:
            err_code: WorkflowErrorCode = (
                exc.code  # type: ignore[assignment]
                if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                else "invalid_output"
                if isinstance(exc, ValidationError)
                else "llm_failed"
            )
            return WF2Result(
                status="degraded",
                archived=True,
                reason="llm_degraded_fallback",
                error_code=err_code,
                star=self._fallback_star(req, user_texts),
                memories=[],
            )


star_archive_workflow = StarArchiveWorkflow()
