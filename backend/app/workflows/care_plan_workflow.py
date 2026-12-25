"""WF4：“惊喜式”自主智能关怀规划工作流（后台低频调度·克制原则）。

核心规则：
1. 宁缺毋滥：按关怀档位限频（quiet 72h=0 次 / medium 72h<=1 次 / warm 72h<=2 次），
   无明确 48h 挂怀契机或极端环境线索时直接返回 ``should_schedule=False``；
2. 硬避夜间免打扰：校验并修正计划触发时间，绝不落入 ``dnd_start ~ dnd_end``；
3. 45 字以内温和口语，不含 Markdown/Emoji 或诊断表述。
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone

from pydantic import ValidationError

from app.workflows.contracts import WorkflowErrorCode, utcnow
from app.workflows.extended_contracts import (
    WF4_TIMEOUT_SECONDS,
    WF4CarePlanResult,
    WF4Input,
)
from app.workflows.knowledge_loader import get_solar_term, load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError
from app.workflows.protocol_parser import sanitize_spoken_chunk

LOCAL_TZ = timezone(timedelta(hours=8))

_MAX_CARE_PER_72H = {
    "off": 0,
    "quiet": 0,
    "medium": 1,
    "warm": 2,
}

_CARE_LEVEL_ALIASES = {
    "off": "off",
    "quiet": "quiet",
    "medium": "medium",
    "moderate": "medium",
    "warm": "warm",
}


def normalize_care_level(value: str | None, default: str = "medium") -> str:
    if not value:
        return default
    return _CARE_LEVEL_ALIASES.get(str(value).strip().lower(), default)


def _to_local_dt(target: datetime) -> datetime:
    """将带时区时间统一转为东八区本地时间；无时区时间默认视为东八区本地时间。"""
    if target.tzinfo is not None:
        return target.astimezone(LOCAL_TZ)
    return target.replace(tzinfo=LOCAL_TZ)

_TRIGGER_KEYWORDS = ("面试", "答辩", "考试", "汇报", "失眠", "睡不好", "熬夜", "疲惫", "加班", "胃")


def _parse_hhmm(value: str | None, fallback: time) -> time:
    if not value:
        return fallback
    try:
        parts = value.strip().split(":")
        return time(hour=int(parts[0]), minute=int(parts[1]))
    except (ValueError, IndexError):
        return fallback


def is_in_dnd(target: datetime, dnd_start: str | None, dnd_end: str | None) -> bool:
    """判断时间点（按东八区本地时间）是否处于夜间或跨午夜免打扰区间。"""
    start_t = _parse_hhmm(dnd_start, time(23, 0))
    end_t = _parse_hhmm(dnd_end, time(7, 0))
    local_target = _to_local_dt(target)
    cur = local_target.timetz().replace(tzinfo=None)
    if start_t == end_t:
        return False
    if start_t < end_t:
        return start_t <= cur < end_t
    return cur >= start_t or cur < end_t


def shift_out_of_dnd(target: datetime, dnd_start: str | None, dnd_end: str | None) -> datetime:
    """若计划时间（按东八区本地时间）落在免打扰时段，自动顺延到免打扰结束后 30 分钟。"""
    local_target = _to_local_dt(target)
    if not is_in_dnd(local_target, dnd_start, dnd_end):
        return target
    end_t = _parse_hhmm(dnd_end, time(7, 0))
    candidate = local_target.replace(hour=end_t.hour, minute=end_t.minute, second=0, microsecond=0) + timedelta(minutes=30)
    if candidate <= local_target:
        candidate += timedelta(days=1)
    return candidate if target.tzinfo is not None else candidate.replace(tzinfo=None)


class CarePlanWorkflow:
    """WF4 惊喜式自主关怀规划引擎（100% 无状态）。"""

    def __init__(self, llm_client: AsyncLLMClient | None = None) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()

    def _detect_trigger(self, req: WF4Input) -> tuple[str | None, str]:
        """检测是否存在明确契机，返回 ``(trigger_kind, detail)``。"""
        star_texts = [s.title for s in req.recent_stars_48h] + list(req.recent_star_summaries)
        joined = " ".join(star_texts)
        for kw in _TRIGGER_KEYWORDS:
            if kw in joined:
                return ("emotional_followup", f"近 48 小时提及“{kw}”相关挂怀")

        if req.device_context:
            if req.device_context.humidity_pct is not None and req.device_context.humidity_pct < 30.0:
                return ("dry_env", f"桌面实测湿度偏低（{req.device_context.humidity_pct:.0f}%）")
            if req.device_context.temperature_c is not None and req.device_context.temperature_c < 14.0:
                return ("cold_env", f"桌面实测室温偏凉（{req.device_context.temperature_c:.1f}℃）")

        return (None, "近 48 小时无明确关怀契机")

    def _offline_plan(self, req: WF4Input, trigger_kind: str, detail: str) -> WF4CarePlanResult:
        now = req.client_time or utcnow()
        dnd_start = req.config.dnd_start if req.config else "23:00"
        dnd_end = req.config.dnd_end if req.config else "07:00"
        scheduled = shift_out_of_dnd(now + timedelta(hours=1), dnd_start, dnd_end)

        if trigger_kind == "dry_env":
            msg = "屋里有点干啦，记得喝几口温水润润喉，白泽在桌边陪着你。"
            expr = "calm"
        elif trigger_kind == "cold_env":
            msg = "室内有点凉，披件外衣护好脖颈，喝杯热饮暖暖手吧。"
            expr = "empathetic"
        else:
            msg = "这两天辛苦啦，忙完手头这一小段记得起身喝口温水缓口气。"
            expr = "empathetic"

        return WF4CarePlanResult(
            status="ok",
            should_schedule=True,
            scheduled_at=scheduled,
            message=msg[:45],
            expression=expr,  # type: ignore[arg-type]
            reason=detail,
        )

    async def run(self, req: WF4Input) -> WF4CarePlanResult:
        """评估并规划自主关怀提醒，永不向外抛未捕获异常。"""
        raw_level = req.config.care_level if (req.config and req.config.care_level) else req.care_level
        care_level = normalize_care_level(raw_level, default=normalize_care_level(req.care_level, default="medium"))
        max_allowed = _MAX_CARE_PER_72H.get(care_level, 1)
        if req.recent_care_count_72h >= max_allowed:
            return WF4CarePlanResult(
                status="ok",
                should_schedule=False,
                scheduled_at=None,
                message=None,
                expression="calm",
                reason=f"受 {care_level} 档位 72 小时限频保护（已触发 {req.recent_care_count_72h} 次）",
            )

        trigger_kind, detail = self._detect_trigger(req)
        if trigger_kind is None:
            return WF4CarePlanResult(
                status="ok",
                should_schedule=False,
                scheduled_at=None,
                message=None,
                expression="calm",
                reason=detail,
            )

        if not self._llm.is_configured:
            return self._offline_plan(req, trigger_kind, detail)

        dnd_start = req.config.dnd_start if req.config else "23:00"
        dnd_end = req.config.dnd_end if req.config else "07:00"
        now = req.client_time or utcnow()

        try:
            prompt = load_prompt("wf4_care_plan_zh_v1.txt")
            payload = json.dumps(
                {
                    "current_time": now.isoformat(),
                    "solar_term": get_solar_term(now),
                    "care_level": care_level,
                    "dnd_start": dnd_start,
                    "dnd_end": dnd_end,
                    "trigger_hint": detail,
                    "recent_stars_48h": [s.model_dump(mode="json") for s in req.recent_stars_48h[:5]],
                    "recent_star_summaries": req.recent_star_summaries[:5],
                    "device_context": req.device_context.model_dump(mode="json") if req.device_context else None,
                    "personality_tone": req.config.personality_tone if req.config else "gentle",
                },
                ensure_ascii=False,
            )
            raw, _ = await self._llm.complete_json(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
                ],
                temperature=0.4,
                max_tokens=400,
                timeout_seconds=WF4_TIMEOUT_SECONDS,
            )
            result = WF4CarePlanResult.model_validate(raw)
            if not result.should_schedule:
                return result.model_copy(update={"scheduled_at": None, "message": None})

            clean_msg = sanitize_spoken_chunk(result.message or "").strip()[:45]
            if not clean_msg:
                return self._offline_plan(req, trigger_kind, detail)

            safe_time = shift_out_of_dnd(result.scheduled_at or (now + timedelta(hours=1)), dnd_start, dnd_end)
            return result.model_copy(update={"scheduled_at": safe_time, "message": clean_msg})
        except Exception as exc:
            err_code: WorkflowErrorCode = (
                exc.code  # type: ignore[assignment]
                if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                else "invalid_output"
                if isinstance(exc, ValidationError)
                else "llm_failed"
            )
            # 克制原则：自主关怀失败时宁可跳过不打扰，绝不抛错影响调度器
            return WF4CarePlanResult(
                status="failed",
                should_schedule=False,
                scheduled_at=None,
                message=None,
                expression="calm",
                reason="关怀规划模型调用失败，按克制原则跳过本次埋设",
                error_code=err_code,
            )


care_plan_workflow = CarePlanWorkflow()
