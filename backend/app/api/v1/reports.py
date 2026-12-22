"""WF6 双风格报告接口：A 侧组装入参、调用无状态工作流并持久化结果。"""

import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.api.v1.gateway import build_wf6_biometric_summary
from app.models.base import ConversationSession, Report, Star, User, UserConfig, UserProfile
from app.schemas.common import ApiResponse
from app.schemas.report import ReportCreateRequest, ReportListItem, ReportOut
from app.workflows import (
    WF3Portrait,
    WF6Input,
    WF6StarRecord,
    report_workflow,
)

logger = logging.getLogger(__name__)

router = APIRouter()

CN_TZ = timezone(timedelta(hours=8))

_FOUR_SYMBOLS = {"qinglong", "zhuque", "baihu", "xuanwu"}
_STAR_COLORS = {"danzhu", "hupo", "shuangyue", "cangdai", "xuanming", "wenyu"}
_EMOTION_TYPES = {"xi", "si", "you", "nu", "kong", "he"}

_PORTRAIT_ADAPTER = TypeAdapter(WF3Portrait)


def _period_bounds(period_start: date, period_end: date) -> tuple[datetime, datetime]:
    """东八区自然日区间 -> UTC。"""
    start = datetime.combine(period_start, time.min, tzinfo=CN_TZ).astimezone(timezone.utc)
    end = datetime.combine(period_end, time.max, tzinfo=CN_TZ).astimezone(timezone.utc)
    return start, end


def _as_aware_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _star_record(star: Star) -> WF6StarRecord | None:
    data: dict[str, Any] = {
        "star_id": star.id,
        "title": star.title,
        "summary": star.summary,
        "four_symbol": star.four_symbol if star.four_symbol in _FOUR_SYMBOLS else None,
        "star_host": star.star_host,
        "color": star.color if star.color in _STAR_COLORS else None,
        "emotion_type": star.emotion_type if star.emotion_type in _EMOTION_TYPES else None,
        "tags": list(star.tags or []),
        "star_time": star.star_time,
    }
    try:
        return WF6StarRecord.model_validate(data)
    except ValidationError:
        logger.warning("跳过无法映射到 WF6StarRecord 的星：star_id=%s", star.id)
        return None


def _portrait(profile: UserProfile | None) -> WF3Portrait | None:
    if profile is None or not isinstance(profile.portrait, dict):
        return None
    try:
        return _PORTRAIT_ADAPTER.validate_python(profile.portrait)
    except ValidationError:
        logger.warning("用户画像未通过 WF3Portrait 校验，本次报告不注入画像：user_id=%s", profile.user_id)
        return None


def _config_snapshot(config: UserConfig | None) -> dict[str, Any] | None:
    if config is None:
        return None
    return {
        "personality_tone": config.personality_tone,
        "empathy_ratio": config.empathy_ratio,
        "wake_word": config.wake_word,
        "ignore_foods": list(config.ignore_foods or []),
        "sensitive_topics": list(config.sensitive_topics or []),
        "care_level": config.care_level,
        "dnd_start": config.dnd_start,
        "dnd_end": config.dnd_end,
        "dark_avoid": config.dark_avoid,
        "vision_privacy": config.vision_privacy,
        "skin_id": config.skin_id,
        "voice_id": config.voice_id,
    }


def _to_out(row: Report) -> ReportOut:
    out = ReportOut.model_validate(row)
    out.report_id = row.id
    return out


def _to_list_item(row: Report) -> ReportListItem:
    item = ReportListItem.model_validate(row)
    item.report_id = row.id
    return item


async def _build_wf6_input(
    db: AsyncSession,
    *,
    user_id: str,
    style: str,
    period_start: date,
    period_end: date,
) -> WF6Input:
    start_utc, end_utc = _period_bounds(period_start, period_end)

    star_cond = or_(
        and_(
            Star.star_time.is_not(None),
            Star.star_time >= start_utc,
            Star.star_time <= end_utc,
        ),
        and_(
            Star.star_time.is_(None),
            Star.created_at >= start_utc,
            Star.created_at <= end_utc,
        ),
    )
    star_rows = (
        await db.execute(
            select(Star)
            .where(Star.user_id == user_id, Star.deleted_at.is_(None), star_cond)
            .order_by(Star.created_at.asc())
        )
    ).scalars().all()
    stars = [record for star in star_rows if (record := _star_record(star)) is not None]

    session_times = (
        await db.execute(
            select(ConversationSession.created_at).where(
                ConversationSession.user_id == user_id,
                ConversationSession.deleted_at.is_(None),
                ConversationSession.created_at >= start_utc,
                ConversationSession.created_at <= end_utc,
            )
        )
    ).scalars().all()
    late_night_sessions = 0
    for value in session_times:
        local_hour = _as_aware_utc(value).astimezone(CN_TZ).hour
        if local_hour >= 23 or local_hour < 6:
            late_night_sessions += 1

    profile = await db.get(UserProfile, user_id)
    config = await db.get(UserConfig, user_id)
    biometrics_summary = await build_wf6_biometric_summary(
        db,
        user_id=user_id,
        start_utc=start_utc,
        end_utc=end_utc,
    )

    return WF6Input(
        request_id=str(uuid.uuid4()),
        user_id=user_id,
        style=style,  # type: ignore[arg-type]
        period_start=period_start,
        period_end=period_end,
        stars=stars,
        portrait=_portrait(profile),
        nine_dimensions_summary=None,
        late_night_sessions=late_night_sessions,
        total_sessions=len(session_times),
        biometrics=biometrics_summary,
        config=_config_snapshot(config),  # type: ignore[arg-type]
        client_time=datetime.now(timezone.utc),
    )


@router.post("", response_model=ApiResponse[ReportOut])
async def create_report(
    payload: ReportCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wf_input = await _build_wf6_input(
        db,
        user_id=current_user.id,
        style=payload.style,
        period_start=payload.period_start,
        period_end=payload.period_end,
    )

    try:
        result = await report_workflow.run(wf_input)
        row = Report(
            user_id=current_user.id,
            style=result.style,
            period_start=result.period_start,
            period_end=result.period_end,
            status=result.status,
            markdown_report=result.markdown_report,
            medical_data=result.medical_data.model_dump(mode="json") if result.medical_data else None,
            guofeng_data=result.guofeng_data.model_dump(mode="json") if result.guofeng_data else None,
            validation=result.validation.model_dump(mode="json"),
            error_code=result.error_code,
            generated_at=result.generated_at,
        )
    except Exception as exc:  # 工作流永不抛出；兜底避免报告接口 500
        logger.exception("WF6 报告生成异常：user_id=%s style=%s", current_user.id, payload.style)
        row = Report(
            user_id=current_user.id,
            style=payload.style,
            period_start=payload.period_start,
            period_end=payload.period_end,
            status="failed",
            markdown_report="",
            medical_data=None,
            guofeng_data=None,
            validation={"passed": False, "errors": [str(exc)], "warnings": []},
            error_code="llm_failed",
            generated_at=datetime.now(timezone.utc),
        )

    db.add(row)
    await db.commit()
    await db.refresh(row)
    return ApiResponse(data=_to_out(row))


@router.get("", response_model=ApiResponse[list[ReportListItem]])
async def list_reports(
    period_start: date | None = Query(default=None),
    period_end: date | None = Query(default=None),
    style: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Report).where(
        Report.user_id == current_user.id,
        Report.deleted_at.is_(None),
    )
    # 周期过滤采用“与查询区间有交集”，便于拿到跨边界报告
    if period_start is not None:
        stmt = stmt.where(Report.period_end >= period_start)
    if period_end is not None:
        stmt = stmt.where(Report.period_start <= period_end)
    if style:
        stmt = stmt.where(Report.style == style)
    stmt = stmt.order_by(Report.created_at.desc()).limit(limit)

    rows = (await db.execute(stmt)).scalars().all()
    return ApiResponse(data=[_to_list_item(row) for row in rows])


@router.get("/{report_id}", response_model=ApiResponse[ReportOut])
async def get_report(
    report_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(Report, report_id)
    if row is None or row.user_id != current_user.id or row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="报告不存在")
    return ApiResponse(data=_to_out(row))
