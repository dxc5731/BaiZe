"""WF5：“每日白泽灵签”生成工作流（对齐后端 daily_fortunes 表，含 16 支离线兜底签库）。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from pydantic import ValidationError

from app.workflows.contracts import WorkflowErrorCode
from app.workflows.extended_contracts import (
    WF5_TIMEOUT_SECONDS,
    WF5FortuneResult,
    WF5Input,
)
from app.workflows.knowledge_loader import get_solar_term, load_knowledge_json, load_prompt
from app.workflows.llm_client import AsyncLLMClient, LLMError
from app.workflows.report_sanitizer import sanitize_report_text


class FortuneWorkflow:
    """WF5 每日白泽灵签引擎（失败时无感降级至确定性离线签库，永不失败）。"""

    def __init__(self, llm_client: AsyncLLMClient | None = None) -> None:
        self._llm = llm_client if llm_client is not None else AsyncLLMClient()

    def pick_offline_sign(self, req: WF5Input, *, degraded: bool = False, error_code: WorkflowErrorCode | None = None) -> WF5FortuneResult:
        """基于 sha256(user_id + fortune_date) 确定性抽取离线签，确保同人同日双端一致。"""
        lib = load_knowledge_json("daily_fortunes_fallback.json")
        signs: list[dict] = lib.get("signs") or []
        ignored = [f.strip() for f in req.ignore_foods if f and f.strip()]

        # 尽量过滤触及忌口食材的签文
        eligible = [
            s for s in signs
            if not any(food in f"{s.get('yi', '')} {s.get('detail', '')}" for food in ignored)
        ] or signs

        digest = hashlib.sha256(f"{req.user_id}:{req.fortune_date.isoformat()}".encode("utf-8")).hexdigest()
        chosen = eligible[int(digest, 16) % len(eligible)]
        dt = datetime(req.fortune_date.year, req.fortune_date.month, req.fortune_date.day, tzinfo=timezone.utc)
        solar_term = get_solar_term(req.client_time or dt)

        return WF5FortuneResult(
            status="degraded" if degraded else "ok",
            sign_no=str(chosen["sign_no"]),
            sign_title=str(chosen["sign_title"]),
            sign_poem=str(chosen["sign_poem"]),
            yi=str(chosen["yi"]),
            ji=str(chosen["ji"]),
            detail=str(chosen["detail"]),
            source="fallback",
            solar_term=solar_term,
            error_code=error_code,
        )

    async def run(self, req: WF5Input) -> WF5FortuneResult:
        """生成当日白泽灵签，未配置模型或超时时透明回退至离线签库。"""
        if not self._llm.is_configured:
            return self.pick_offline_sign(req, degraded=False)

        dt = datetime(req.fortune_date.year, req.fortune_date.month, req.fortune_date.day, tzinfo=timezone.utc)
        solar_term = get_solar_term(req.client_time or dt)

        try:
            prompt = load_prompt("wf5_fortune_zh_v1.txt")
            payload = json.dumps(
                {
                    "fortune_date": req.fortune_date.isoformat(),
                    "solar_term": solar_term,
                    "primary_tendency": req.primary_tendency,
                    "yesterday_color": req.yesterday_color,
                    "ignore_foods": req.ignore_foods,
                },
                ensure_ascii=False,
            )
            raw, _ = await self._llm.complete_json(
                [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"INPUT_JSON:\n{payload}"},
                ],
                temperature=0.6,
                max_tokens=500,
                timeout_seconds=WF5_TIMEOUT_SECONDS,
            )
            # 对生成文本做医学安全边界清洗
            cleaned = {
                "sign_no": str(raw.get("sign_no") or "01").strip()[:16],
                "sign_title": sanitize_report_text(raw.get("sign_title"))[:64],
                "sign_poem": sanitize_report_text(raw.get("sign_poem")),
                "yi": sanitize_report_text(raw.get("yi"))[:255],
                "ji": sanitize_report_text(raw.get("ji"))[:255],
                "detail": sanitize_report_text(raw.get("detail")),
                "source": "wf5",
                "solar_term": solar_term,
                "status": "ok",
            }
            # 校验未在推荐“宜”中触及忌口（detail 中若前面 8 字内含“避/忌/少食/勿/远离”等回避语境则放行）
            for food in req.ignore_foods:
                if not food:
                    continue
                if food in cleaned["yi"]:
                    raise ValueError(f"fortune_violates_ignore_food_in_yi:{food}")
                detail_text = cleaned["detail"]
                idx = detail_text.find(food)
                while idx != -1:
                    window = detail_text[max(0, idx - 8):idx]
                    if not any(kw in window for kw in ("避", "忌", "少食", "勿", "不吃", "不饮", "远离", "慎")):
                        raise ValueError(f"fortune_violates_ignore_food_in_detail:{food}")
                    idx = detail_text.find(food, idx + len(food))
            return WF5FortuneResult.model_validate(cleaned)
        except Exception as exc:
            err_code: WorkflowErrorCode = (
                exc.code  # type: ignore[assignment]
                if isinstance(exc, LLMError) and exc.code in {"wf_timeout", "llm_failed", "invalid_output"}
                else "invalid_output"
                if isinstance(exc, (ValidationError, ValueError))
                else "llm_failed"
            )
            return self.pick_offline_sign(req, degraded=True, error_code=err_code)


fortune_workflow = FortuneWorkflow()
