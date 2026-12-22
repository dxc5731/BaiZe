"""跨端统一相册聚合接口（App 随记 + 嵌入式桌搭灵眸抓拍/留影/归档）。

职责：
1. 严格隔离访客态（GUEST_SYSTEM_USER_ID）与非本人附件，仅返回当前登录主理人本人的干净照片；
2. 自动剔除 L2 早期历史动态调试拼图（collage_* / temporal_collage*）及声纹人脸认主底库样本（owner_face*）；
3. 支持两类嵌入式照片即时入册：
   - 显式拍照/高清定格/灵境实景快照（moment_hd_* / hd_turn_* / snapshot_*）：上传即入册，无需等待会话闭合凝星；
   - 日常对话与顺毛陪伴干净原图（rep_clean_t* / rep_t* / silent_t*）：剔除 0 有效汉字底噪误唤醒，
     每个有效会话精选至多 2 张代表原图（无声顺毛每日精选至多 1 张），既保证开口即见、又不刷屏；
4. 统一按东八区（UTC+8）切分归属日期 ``day``，并自动附带星辰标题或当轮对话摘录作为默认配文。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.base import ConversationSession, Message, Star, UploadedFile, User
from app.schemas.album import AlbumPhotoOut
from app.schemas.common import ApiResponse
from app.workflows.star_archive_workflow import count_substantive_user_hanzi

router = APIRouter()

GUEST_SYSTEM_USER_ID = "00000000-0000-0000-0000-000000000000"
_CN_TZ = timezone(timedelta(hours=8))

_EXCLUDED_NON_ALBUM_NAME_RE = re.compile(
    r"(?:^|[/_-])(?:collage|temporal_collage|owner_face|face_sample|biometric_face|voiceprint)",
    re.IGNORECASE,
)
_HD_WRAPPER_RE = re.compile(r"^（高清定格回传：(.+?)）$")


def is_clean_user_facing_photo_name(original_name: str | None) -> bool:
    name = (original_name or "").strip()
    if not name:
        return True
    return _EXCLUDED_NON_ALBUM_NAME_RE.search(name) is None


def classify_uploaded_photo_role(
    original_name: str | None,
    attachment_meta: dict[str, Any] | None = None,
    session_source: str | None = None,
) -> str:
    meta = attachment_meta or {}
    explicit_role = str(meta.get("photo_role") or "").strip().lower()
    if explicit_role in {"album_moment", "hd_capture", "device_snapshot", "silent_comfort", "turn_context", "diary"}:
        return explicit_role
    if session_source == "diary":
        return "diary"
    lower_name = (original_name or "").strip().lower()
    if lower_name.startswith("moment_hd"):
        return "album_moment"
    if lower_name.startswith("hd_turn") or lower_name.startswith("hd_") or bool(meta.get("is_hd_capture")):
        return "hd_capture"
    if lower_name.startswith("snapshot_"):
        return "device_snapshot"
    if lower_name.startswith("silent_") or str(meta.get("anchor") or "").lower() == "silent":
        return "silent_comfort"
    if lower_name.startswith(("rep_clean_", "rep_t", "t0", "t1", "t2", "t3")):
        return "turn_context"
    if session_source == "device":
        return "turn_context"
    return "app_upload"


def _to_cn_day(dt: datetime | None) -> str:
    if dt is None:
        dt = datetime.now(_CN_TZ)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_CN_TZ).strftime("%Y-%m-%d")


def _clean_message_excerpt(raw_content: str | None) -> str:
    txt = (raw_content or "").strip()
    if not txt or txt in {"[无声抚摸互动]", "[无声互动]"}:
        return ""
    m = _HD_WRAPPER_RE.match(txt)
    if m:
        txt = m.group(1).strip()
    first_line = next((ln.strip() for ln in txt.splitlines() if ln.strip()), "")
    return first_line[:48]


def _build_default_caption(
    *,
    role: str,
    star: Star | None,
    message_excerpt: str,
) -> str:
    if star is not None and (star.title or "").strip():
        st_title = star.title.strip()
        if message_excerpt and message_excerpt not in st_title:
            return f"{st_title} · {message_excerpt}"[:56]
        return st_title[:56]
    if role == "album_moment":
        return f"白泽留影 · {message_excerpt}"[:56] if message_excerpt else "白泽灵眸 · 桌搭高清留影"
    if role == "hd_capture":
        return f"高清定格 · {message_excerpt}"[:56] if message_excerpt else "白泽灵眸 · 高清定格"
    if role == "device_snapshot":
        return "灵境桌搭 · 实景画面"
    if role == "silent_comfort":
        return "无声顺毛 · 白泽温柔陪伴"
    if message_excerpt:
        return message_excerpt[:56]
    return "白泽灵眸 · 陪伴掠影"


async def collect_clean_star_scene_images(
    db: AsyncSession,
    stars: list[Star],
    *,
    max_per_star: int = 4,
) -> dict[str, list[str]]:
    """为一组 Star 批量提取干净无调试水印的关联图片 URL 列表（供 StarOut.scene_images 与相册共享）。"""
    session_ids = [s.session_id for s in stars if s.session_id]
    if not session_ids:
        return {}

    msg_rows = (
        await db.execute(
            select(Message.session_id, Message.attachments)
            .where(
                Message.session_id.in_(session_ids),
                Message.role == "user",
                Message.attachments.is_not(None),
            )
            .order_by(Message.created_at.asc())
        )
    ).all()

    candidate_urls_by_sid: dict[str, list[str]] = {}
    all_urls: set[str] = set()
    for sid, attachments in msg_rows:
        if not isinstance(attachments, list):
            continue
        bucket = candidate_urls_by_sid.setdefault(sid, [])
        for item in attachments:
            url = item.get("url") if isinstance(item, dict) else (item if isinstance(item, str) else None)
            if isinstance(url, str) and url.startswith("/static/image/") and url not in bucket:
                bucket.append(url)
                all_urls.add(url)

    if not all_urls:
        return {}

    file_rows = (
        await db.execute(
            select(UploadedFile.url, UploadedFile.original_name).where(
                UploadedFile.url.in_(all_urls),
                UploadedFile.deleted_at.is_(None),
            )
        )
    ).all()
    clean_urls = {
        url for url, orig_name in file_rows if is_clean_user_facing_photo_name(orig_name)
    }

    out: dict[str, list[str]] = {}
    for star in stars:
        if not star.session_id:
            continue
        urls = [u for u in candidate_urls_by_sid.get(star.session_id, []) if u in clean_urls]
        if urls:
            out[star.id] = urls[:max_per_star]
    return out


@router.get("/photos", response_model=ApiResponse[list[AlbumPhotoOut]])
async def list_album_photos(
    limit: int = Query(120, ge=1, le=300),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[list[AlbumPhotoOut]]:
    if not user.id or user.id == GUEST_SYSTEM_USER_ID:
        return ApiResponse(data=[])

    # 1. 查询当前主理人全部未删除的图片附件
    upload_rows = (
        await db.execute(
            select(UploadedFile)
            .where(
                UploadedFile.user_id == user.id,
                UploadedFile.kind == "image",
                UploadedFile.deleted_at.is_(None),
            )
            .order_by(UploadedFile.created_at.asc())
        )
    ).scalars().all()

    clean_uploads = [u for u in upload_rows if is_clean_user_facing_photo_name(u.original_name)]
    if not clean_uploads:
        return ApiResponse(data=[])

    upload_by_url: dict[str, UploadedFile] = {u.url: u for u in clean_uploads}

    # 2. 查询用户的全部会话、星辰（含已归入星海的星辰，确保移入星海后相册照片绝不丢失）与带附件/文本的用户消息
    star_rows = (
        await db.execute(
            select(Star).where(Star.user_id == user.id, Star.deleted_at.is_(None))
        )
    ).scalars().all()
    star_by_session: dict[str, Star] = {
        s.session_id: s for s in star_rows if s.session_id
    }

    session_rows = (
        await db.execute(
            select(ConversationSession).where(
                ConversationSession.user_id == user.id,
                ConversationSession.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    session_by_id: dict[str, ConversationSession] = {s.id: s for s in session_rows}

    msg_rows = (
        await db.execute(
            select(Message)
            .where(Message.user_id == user.id, Message.role == "user")
            .order_by(Message.created_at.asc())
        )
    ).scalars().all()

    # 统计每个会话的有效汉字总量，用于区分真实对话 vs 0字误唤醒底噪
    session_hanzi: dict[str, int] = {}
    url_binding: dict[str, tuple[Message, dict[str, Any]]] = {}
    for m in msg_rows:
        session_hanzi[m.session_id] = session_hanzi.get(m.session_id, 0) + count_substantive_user_hanzi(
            m.content
        )
        if not isinstance(m.attachments, list):
            continue
        for item in m.attachments:
            if isinstance(item, dict):
                u = item.get("url")
                meta = item
            elif isinstance(item, str):
                u = item
                meta = {"url": item}
            else:
                continue
            if isinstance(u, str) and u in upload_by_url and u not in url_binding:
                url_binding[u] = (m, meta)

    # 3. 逐张判定收录与去刷屏精选
    #    - moment_hd / hd_capture / device_snapshot / diary：100% 即时收录
    #    - turn_context：仅收录有效对话（已凝星 或 会话有效汉字 >= 2），且单会话最多精选 2 张（首帧 + 最新帧）
    #    - silent_comfort：按东八区自然日每日最多精选最新 1 张
    turn_context_by_session: dict[str, list[AlbumPhotoOut]] = {}
    silent_by_day: dict[str, AlbumPhotoOut] = {}
    selected: list[AlbumPhotoOut] = []

    for up in clean_uploads:
        bound = url_binding.get(up.url)
        msg = bound[0] if bound else None
        meta = bound[1] if bound else {}
        sess = session_by_id.get(msg.session_id) if msg is not None else None
        sess_source = sess.source if sess is not None else None
        star = star_by_session.get(sess.id) if sess is not None else None

        role = classify_uploaded_photo_role(up.original_name, meta, sess_source)
        # 未绑定到任何消息的纯独立上传：仅收录显式设备快照/高清留影（避免 App 聊天草稿未发出的孤儿图混入）
        if msg is None and role not in {"album_moment", "hd_capture", "device_snapshot"}:
            continue
        # App 端普通聊天发图由客户端「伴聊已发送图片」开关控制，不冒充桌搭归档；随记与设备端全量打通
        if sess_source in {"app", "user"} and role == "app_upload" and star is None:
            continue

        ref_time = (star.star_time if star and star.star_time else None) or (
            msg.created_at if msg is not None else up.created_at
        )
        day_str = _to_cn_day(ref_time)
        source_label = "随记" if (role == "diary" or sess_source == "diary") else "桌搭归档"
        excerpt = _clean_message_excerpt(msg.content if msg is not None else None)
        caption = _build_default_caption(role=role, star=star, message_excerpt=excerpt)

        item = AlbumPhotoOut(
            id=up.id,
            url=up.url,
            day=day_str,
            created_at=ref_time,
            source=source_label,
            photo_role=role,
            caption=caption,
            star_id=star.id if star is not None else None,
            star_title=star.title if star is not None else None,
            session_id=sess.id if sess is not None else None,
        )

        if role in {"album_moment", "hd_capture", "device_snapshot", "diary"}:
            selected.append(item)
        elif role == "silent_comfort":
            silent_by_day[day_str] = item  # 保留当日最新 1 张顺毛陪伴定格
        elif role == "turn_context":
            sid = sess.id if sess is not None else ""
            tot_hz = session_hanzi.get(sid, 0)
            if star is not None or tot_hz >= 2:
                turn_context_by_session.setdefault(sid or up.id, []).append(item)

    for _sid, group in turn_context_by_session.items():
        if len(group) <= 2:
            selected.extend(group)
        else:
            # 保留首张破冰帧与最后一张定格帧，避免长对话刷屏
            selected.append(group[0])
            selected.append(group[-1])

    selected.extend(silent_by_day.values())
    selected.sort(key=lambda x: x.created_at)
    if len(selected) > limit:
        selected = selected[-limit:]
    return ApiResponse(data=selected)
