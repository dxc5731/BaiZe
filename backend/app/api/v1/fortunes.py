"""每日白泽灵签（按日缓存，接入 WF5 与离线兜底签库）。

- 按东八区本地日期取当日缓存；无缓存时结合用户主导体质倾向、前日星辰情绪色与饮食忌口调用 WF5；
- 真实模型生成记 ``source="baize-wf5"``，离线签库兜底诚实记 ``source="fallback"``；
- 并发插入冲突时捕获 IntegrityError 后重查，保证同一用户当天同一支签。
"""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import DailyFortune, Star, UserConfig, UserProfile
from app.schemas.common import ApiResponse
from app.schemas.fortune import FortuneOut
from app.workflows.extended_contracts import WF5Input
from app.workflows.fortune_workflow import fortune_workflow

router = APIRouter()

# 东八区
CN_TZ = timezone(timedelta(hours=8))

_VALID_TENDENCIES = {
    "pinghe", "qixu", "yangxu", "yinxu", "tanshi", "shire", "xueyu", "qiyu", "tebing",
}
_VALID_COLORS = {"danzhu", "hupo", "shuangyue", "cangdai", "xuanming", "wenyu"}

# 离线国风签库：内容为寓意短句，不含医疗诊断或剂量
SIGN_LIBRARY: list[dict] = [
    {
        "sign_no": "01",
        "sign_title": "青云得路",
        "sign_poem": "青云得路玉堂春，万里东风一片新。",
        "yi": "谋事、远行、会友",
        "ji": "争执、贪多",
        "detail": "今日宜乘势而上，心中所谋如东风相送。把握清晨的光景，诸事顺遂。",
    },
    {
        "sign_no": "02",
        "sign_title": "静水流深",
        "sign_poem": "静水汤汤不显波，深潭之下有龙卧。",
        "yi": "读书、思考、蓄力",
        "ji": "急进、炫耀",
        "detail": "锋芒不必尽露，沉住气便是修行。今日所蓄之力，来日自有回响。",
    },
    {
        "sign_no": "03",
        "sign_title": "月满西楼",
        "sign_poem": "月满西楼桂影浮，清辉照我上高楼。",
        "yi": "团聚、叙旧、赏景",
        "ji": "远行、夜归",
        "detail": "圆月正好，宜与亲近之人共话家常。心头挂念者，今日不妨问一声安好。",
    },
    {
        "sign_no": "04",
        "sign_title": "竹报平安",
        "sign_poem": "疏竹一枝报平安，风过闲庭心自宽。",
        "yi": "安居、休整、写字",
        "ji": "搬迁、奔波",
        "detail": "急事缓办，缓事安心。今日如庭前翠竹，守得住安稳，看得见从容。",
    },
    {
        "sign_no": "05",
        "sign_title": "云开见月",
        "sign_poem": "云散长空月正明，前路从此不须惊。",
        "yi": "决断、启程、言明心意",
        "ji": "迟疑、拖延",
        "detail": "郁结之事迎来转机，宜快刀斩麻。说想说的话，走想走的路，月光自会引路。",
    },
    {
        "sign_no": "06",
        "sign_title": "守拙藏锋",
        "sign_poem": "大巧若拙锋不露，深耕自有岁月酬。",
        "yi": "守成、修艺、倾听",
        "ji": "争锋、冒进",
        "detail": "今日不必事事争先。把功夫下在看不见处，岁月自会把答案还给你。",
    },
    {
        "sign_no": "07",
        "sign_title": "雨润新芽",
        "sign_poem": "夜雨无声润新芽，静待春来发万枝。",
        "yi": "学习、播种、结缘",
        "ji": "催促、求速成",
        "detail": "新起头的事如同破土之芽，宜细心浇灌，不宜拔苗求快。耐心即是运势。",
    },
    {
        "sign_no": "08",
        "sign_title": "风雪夜归",
        "sign_poem": "风雪夜归灯犹在，一盏温茶慰长途。",
        "yi": "归家、休憩、叙话",
        "ji": "夜行、冒险",
        "detail": "纵有风尘仆仆，总有一灯相候。今日宜早点归家，把疲惫交给温热与安眠。",
    },
]


def cn_today():
    """东八区本地日期。"""
    return datetime.now(CN_TZ).date()


def pick_sign(user_id: str, fortune_date) -> dict:
    """sha256(user_id + date) 确定性选签，保证同人同日结果稳定。"""
    digest = hashlib.sha256(f"{user_id}:{fortune_date.isoformat()}".encode("utf-8")).hexdigest()
    return SIGN_LIBRARY[int(digest, 16) % len(SIGN_LIBRARY)]


def _to_out(row: DailyFortune) -> FortuneOut:
    return FortuneOut(
        date=row.fortune_date,
        sign_no=row.sign_no,
        sign_title=row.sign_title,
        sign_poem=row.sign_poem,
        yi=row.yi,
        ji=row.ji,
        detail=row.detail,
        source=row.source,
    )


async def _query_fortune(db: AsyncSession, user_id: str, fortune_date) -> DailyFortune | None:
    return await db.scalar(
        select(DailyFortune).where(
            DailyFortune.user_id == user_id,
            DailyFortune.fortune_date == fortune_date,
            DailyFortune.deleted_at.is_(None),
        )
    )


@router.get("/today", response_model=ApiResponse[FortuneOut])
async def get_today_fortune(
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    fortune_date = cn_today()

    cached = await _query_fortune(db, user.id, fortune_date)
    if cached is not None:
        return ApiResponse(data=_to_out(cached))

    config = await db.get(UserConfig, user.id)
    ignore_foods = list(config.ignore_foods or []) if config is not None else []

    profile = await db.get(UserProfile, user.id)
    primary_tendency = None
    if profile is not None and isinstance(profile.portrait, dict):
        constitution = profile.portrait.get("constitution")
        if isinstance(constitution, dict):
            raw_tendency = str(constitution.get("primary_tendency") or "").strip()
            if raw_tendency in _VALID_TENDENCIES:
                primary_tendency = raw_tendency

    yesterday = fortune_date - timedelta(days=1)
    y_start_utc = datetime(yesterday.year, yesterday.month, yesterday.day, tzinfo=CN_TZ).astimezone(timezone.utc)
    y_end_utc = y_start_utc + timedelta(days=1)
    yesterday_color = None
    recent_star = await db.scalar(
        select(Star)
        .where(
            Star.user_id == user.id,
            Star.is_demo.is_(False),
            Star.deleted_at.is_(None),
            Star.created_at >= y_start_utc,
            Star.created_at < y_end_utc,
        )
        .order_by(Star.created_at.desc())
        .limit(1)
    )
    if recent_star is not None and recent_star.color in _VALID_COLORS:
        yesterday_color = recent_star.color

    wf5 = await fortune_workflow.run(
        WF5Input(
            request_id=str(uuid.uuid4()),
            user_id=user.id,
            fortune_date=fortune_date,
            primary_tendency=primary_tendency,  # type: ignore[arg-type]
            yesterday_color=yesterday_color,  # type: ignore[arg-type]
            ignore_foods=ignore_foods,
            client_time=datetime.now(timezone.utc),
        )
    )
    if wf5.status == "ok":
        # 仅当真实由大模型生成（wf5.source == "wf5"）才标 baize-wf5；离线签库兜底诚实标 fallback
        row = DailyFortune(
            user_id=user.id,
            fortune_date=fortune_date,
            sign_no=wf5.sign_no,
            sign_title=wf5.sign_title,
            sign_poem=wf5.sign_poem,
            yi=wf5.yi,
            ji=wf5.ji,
            detail=wf5.detail,
            source="baize-wf5" if wf5.source == "wf5" else "fallback",
        )
    else:
        # B 降级/异常：回退 A 侧离线签库
        sign = pick_sign(user.id, fortune_date)
        row = DailyFortune(
            user_id=user.id,
            fortune_date=fortune_date,
            sign_no=sign["sign_no"],
            sign_title=sign["sign_title"],
            sign_poem=sign["sign_poem"],
            yi=sign.get("yi"),
            ji=sign.get("ji"),
            detail=sign.get("detail"),
            source="fallback",
        )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        # 并发请求同时落库：唯一约束冲突后回滚重查，保证当天同一支签
        await db.rollback()
        cached = await _query_fortune(db, user.id, fortune_date)
        if cached is None:
            raise HTTPException(status_code=500, detail="灵签缓存写入失败")
        return ApiResponse(data=_to_out(cached))

    await db.refresh(row)
    return ApiResponse(data=_to_out(row))
