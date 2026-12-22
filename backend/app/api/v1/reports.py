"""WF6 双风格报告接口：A 侧组装入参、调用无状态工作流并持久化结果。"""

import logging
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models import BodyMeasurement, InterventionEvent, PhysioDailySummary, PhysioSegment
from app.services.health.store import HealthStore, demo_mode
from app.workflows.extended_contracts import WF6BiometricSummary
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


async def _biometrics(db, uid, demo, start, end):
    store = HealthStore(db, uid, demo)
    low, high = (
        await db.execute(
            select(func.min(PhysioSegment.hr_median), func.max(PhysioSegment.hr_median))
            .filter_by(**store.scope, deleted_at=None, activity_state="rest")
            .where(PhysioSegment.start_ts.between(start, end), PhysioSegment.signal_quality_avg >= 0.5)
        )
    ).one()
    count, drop = (
        await db.execute(
            select(func.count(InterventionEvent.decision_id), func.avg(InterventionEvent.hr_delta_bpm))
            .filter_by(
                **store.scope, deleted_at=None, status="completed", action_card_code="AC-BREATHE-60S"
            )
            .where(InterventionEvent.evaluated_at.between(start, end))
        )
    ).one()
    days = list(
        await db.scalars(
            store.query(PhysioDailySummary)
            .where(PhysioDailySummary.wake_at.between(start, end))
            .order_by(PhysioDailySummary.wake_at)
        )
    )
    trend, _ = await store.body(end)
    if low is None and not count and not days and not trend:
        return None
    return WF6BiometricSummary(
        is_demo=demo,
        resting_hr_min_bpm=round(low) if low else None,
        resting_hr_max_bpm=round(high) if high else None,
        breathing_sessions_count=count,
        avg_hr_drop_after_breathing_bpm=drop,
        observed_sleep_days=len(days),
        requested_days=(end.astimezone(CN_TZ).date()-start.astimezone(CN_TZ).date()).days+1,
        avg_sleep_min=sum(d.sleep_min for d in days)/len(days) if len(days)==(end.astimezone(CN_TZ).date()-start.astimezone(CN_TZ).date()).days+1 else None,
        rolling_debt_min=days[-1].rolling_debt_min if days else None,
        delta_14d_kg=trend.delta_14d_kg if trend else None,
    )


async def _build_wf6_input(
    db: AsyncSession,
    *,
    user_id: str,
    style: str,
    period_start: date,
    period_end: date,
    is_demo: bool | None = None,
) -> WF6Input:
    start_utc, end_utc = _period_bounds(period_start, period_end)
    demo = await demo_mode(db, user_id, is_demo)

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
        (
            await db.execute(
                select(Star)
                .where(Star.user_id == user_id, Star.deleted_at.is_(None), Star.is_demo == demo, star_cond)
                .order_by(Star.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    stars = [record for star in star_rows if (record := _star_record(star)) is not None]

    session_times = (
        (
            await db.execute(
                select(ConversationSession.created_at).where(
                    ConversationSession.user_id == user_id,
                    ConversationSession.deleted_at.is_(None),
                    ConversationSession.created_at >= start_utc,
                    ConversationSession.created_at <= end_utc,
                )
            )
        )
        .scalars()
        .all()
    )
    late_night_sessions = 0
    for value in session_times:
        local_hour = _as_aware_utc(value).astimezone(CN_TZ).hour
        if local_hour >= 23 or local_hour < 6:
            late_night_sessions += 1

    profile = None if demo else await db.get(UserProfile, user_id)
    config = await db.get(UserConfig, user_id)

    biometrics = await _biometrics(db, user_id, demo, start_utc, end_utc)
    local_only = False
    if biometrics and not demo:
        for table in (PhysioSegment, PhysioDailySummary, BodyMeasurement, InterventionEvent):
            if await db.scalar(
                select(table.user_id)
                .filter_by(user_id=user_id, is_demo=False, consent_scope="local_only", deleted_at=None)
                .limit(1)
            ):
                local_only = True
                break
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
        biometrics=biometrics,
        local_only=local_only,
        config=_config_snapshot(config),  # type: ignore[arg-type]
        client_time=datetime.now(timezone.utc),
    )


@router.post("", response_model=ApiResponse[ReportOut])
async def create_report(
    payload: ReportCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    demo = await demo_mode(db, current_user.id, payload.is_demo)
    wf_input = await _build_wf6_input(
        db,
        user_id=current_user.id,
        style=payload.style,
        period_start=payload.period_start,
        period_end=payload.period_end,
        is_demo=demo,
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

    row.is_demo = demo
    if wf_input.biometrics:
        target = "medical_data" if payload.style == "medical_reference" else "guofeng_data"
        setattr(
            row,
            target,
            {**(getattr(row, target) or {}), "biometrics": wf_input.biometrics.model_dump(mode="json")},
        )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return ApiResponse(data=_to_out(row))


@router.get("", response_model=ApiResponse[list[ReportListItem]])
async def list_reports(
    is_demo: bool=False,
    period_start: date | None = Query(default=None),
    period_end: date | None = Query(default=None),
    style: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Report).where(
        Report.user_id == current_user.id,
        Report.is_demo == is_demo,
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
    is_demo: bool=False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(Report, report_id)
    if row is None or row.user_id != current_user.id or row.deleted_at is not None or row.is_demo != is_demo:
        raise HTTPException(status_code=404, detail="报告不存在")
    return ApiResponse(data=_to_out(row))
