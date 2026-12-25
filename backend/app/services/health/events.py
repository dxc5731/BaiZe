from datetime import datetime

import sqlalchemy as sa
from fastapi import HTTPException
from health_kernel.policy import POLICY
from intervention_kernel.outcome import InterventionOutcome
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.models import ActionCard, ActionFeedback, Device, InterventionEvent, UserDevice
from app.models.base import utcnow
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.services.evidence import _lock_owner
from app.workflows.knowledge_loader import load_action_cards

from .schemas import WatchAction
from .store import stable_id


async def bound_owner(db, device):
    owners = list(await db.scalars(sa.select(UserDevice.user_id).filter_by(device_id=device.id)))
    if device.default_user_id in owners:
        return device.default_user_id
    if len(owners) == 1:
        return owners[0]
    raise HTTPException(403, "设备未绑定或未指定默认用户")


def envelope(event):
    return {
        "event_id": event.decision_id,
        "measured_at": event.measured_at.isoformat() if event.measured_at else None,
        "received_at": event.received_at.isoformat() if event.received_at else None,
        "as_of": event.as_of.isoformat() if event.as_of else None,
        "valid_until": event.valid_until.isoformat() if event.valid_until else None,
        "delivery_expires_at": delivery_deadline(event).isoformat() if event.valid_until else None,
        "popup_payload": event.popup_payload,
        "is_demo": event.is_demo,
    }


def delivery_deadline(event: InterventionEvent) -> datetime:
    # For explicit server-side replay, translate the scenario deadline to wall time.
    if event.is_demo and event.measured_at == event.as_of:
        return min(
            event.received_at + (event.valid_until - event.as_of),
            event.received_at + POLICY.delivery_ttl,
        )
    return min(event.valid_until, event.received_at + POLICY.delivery_ttl)


def is_live(event: InterventionEvent, now: datetime) -> bool:
    if (
        not event.should_popup
        or event.status not in {"decided", "sent", "delivered", "shown"}
        or event.deleted_at
    ):
        return False
    if None in (event.measured_at, event.received_at, event.as_of, event.valid_until):
        return False  # Pre-migration pending actions have no defensible measurement deadline.
    age_clock = (
        event.as_of + (now - event.received_at)
        if event.is_demo and event.measured_at == event.as_of
        else now
    )
    return (
        POLICY.classify_time(event.measured_at, age_clock) == "live"
        and age_clock < event.valid_until
        and now < event.received_at + POLICY.delivery_ttl
    )


async def expire_if_needed(db: AsyncSession, event: InterventionEvent) -> bool:
    now = utcnow()
    if is_live(event, now):
        return False
    if event.status in {"decided", "sent", "delivered", "shown"}:
        event.transition("expired", now)
        await db.commit()
    return True


async def publish(db: AsyncSession, event: InterventionEvent) -> None:
    await _lock_owner(db, event.user_id)
    await db.refresh(event)
    if await expire_if_needed(db, event):
        return
    payload = envelope(event)
    devices = list(
        await db.scalars(
            sa.select(Device)
            .join(UserDevice, UserDevice.device_id == Device.id)
            .where(UserDevice.user_id == event.user_id, Device.deleted_at.is_(None))
            .distinct()
        )
    )
    for device in devices:
        if (
            not device_gateway.is_online(device.device_id)
            or device_gateway.health_domain(device.device_id) != event.is_demo
        ):
            continue
        try:
            owner = await bound_owner(db, device)
        except HTTPException:
            continue
        if owner != event.user_id:
            continue
        if await expire_if_needed(db, event):
            return
        ttl = min(30, int((delivery_deadline(event) - utcnow()).total_seconds()))
        if ttl <= 0:
            return
        await device_gateway.send_command(
            device.device_id,
            "command.watch_popup",
            payload,
            priority=event.popup_payload["priority"],
            ttl_seconds=ttl,
        )
        if await expire_if_needed(db, event):
            return
        ttl = min(ttl, int((delivery_deadline(event) - utcnow()).total_seconds()))
        if ttl <= 0:
            return
        color = event.popup_payload["star_color_hex"]
        await device_gateway.send_command(
            device.device_id,
            "command.light",
            {"color": color, "star_color_hex": color},
            ttl_seconds=ttl,
        )
    if await expire_if_needed(db, event):
        return
    await app_gateway.send_to_user(event.user_id, "watch.popup", payload)


async def poll(db: AsyncSession, uid: str, is_demo: bool = False) -> dict | None:
    await _lock_owner(db, uid)
    pending = list(
        await db.scalars(
            sa.select(InterventionEvent)
            .filter_by(user_id=uid, is_demo=is_demo, should_popup=True, deleted_at=None)
            .where(InterventionEvent.status.in_(("decided", "delivered", "shown")))
            .order_by(InterventionEvent.created_at.desc())
            .with_for_update()
        )
    )
    selected = None
    priorities = {"normal": 1, "high": 2, "critical": 3}
    for event in pending:
        now = utcnow()
        if not is_live(event, now):
            event.transition("expired", now)
        elif selected is None or priorities.get(
            event.popup_payload["priority"], 0
        ) > priorities.get(selected.popup_payload["priority"], 0):
            selected = event
    if selected and selected.status == "decided":
        selected.transition("delivered", utcnow())
    await db.commit()
    return envelope(selected) if selected and is_live(selected, utcnow()) else None


async def handle_action(db, uid, event_id: str, data: WatchAction):
    await _lock_owner(db, uid)
    event = await db.scalar(
        sa.select(InterventionEvent)
        .filter_by(user_id=uid, decision_id=event_id, deleted_at=None, should_popup=True)
        .with_for_update()
    )
    if not event:
        raise HTTPException(404, "未找到弹窗")
    if event.status in {"decided", "delivered", "shown"} and await expire_if_needed(db, event):
        raise HTTPException(409, "弹窗已过期")
    action = data.action
    allowed = {b["action"] for b in event.popup_payload["buttons"]}
    complete = action in {
        "completed",
        "breathing_completed",
        "complete_breathing",
        "breathing_complete",
    }
    if action not in allowed and not (complete and "start_breathing" in allowed):
        raise HTTPException(422, "此弹窗不支持该操作")
    now = utcnow()
    feedback = None
    if complete:
        if data.demo_fast_forward and not event.is_demo:
            raise HTTPException(422, "仅演示域允许快进")
        expected = (
            6 if data.demo_fast_forward else event.popup_payload["breathing_guide"]["duration_sec"]
        )
        if data.duration_sec != expected or None in (
            data.pre_hr_bpm,
            data.post_hr_bpm,
        ):
            raise HTTPException(422, f"需要完整的{expected}秒练习记录及前后心率")
        result = {"better": "helpful", "done": "no_effect", "skipped": "no_effect"}.get(
            data.feedback_result, data.feedback_result
        )
        outcome = InterventionOutcome(
            pre_hr_bpm=data.pre_hr_bpm, post_hr_bpm=data.post_hr_bpm, feedback=result
        )
        if event.status == "completed":
            if event.duration_sec != data.duration_sec or (
                event.pre_hr_bpm,
                event.post_hr_bpm,
                event.feedback,
            ) != (
                data.pre_hr_bpm,
                data.post_hr_bpm,
                result,
            ):
                raise HTTPException(409, "练习结果已锁定")
        elif event.status in ("delivered", "shown", "accepted"):
            event.transition("accepted", now)
            event.transition("completed", now, outcome=outcome)
            event.duration_sec = data.duration_sec
            event.transitions[-1]["demo_fast_forward"] = data.demo_fast_forward
            feedback = data.feedback_result
        else:
            raise HTTPException(409, "该弹窗已关闭")
    elif event.status in ("delivered", "shown"):
        target = "accepted" if action == "start_breathing" else "dismissed"
        event.transition(target, now)
        event.transitions[-1]["action"] = action
        if action == "snooze" and event.action_card_code:
            feedback = "skipped"
    elif not (
        event.status == "accepted"
        and action == "start_breathing"
        or event.transitions
        and event.transitions[-1].get("action") == action
    ):
        raise HTTPException(409, "该弹窗已处理")
    try:
        await db.flush()
        if feedback:
            card = await db.scalar(sa.select(ActionCard).filter_by(code=event.action_card_code))
            if card is None:
                seed = next(
                    c
                    for c in load_action_cards(include_watch=True)
                    if c["code"] == event.action_card_code
                )
                card = ActionCard(**seed)
                db.add(card)
                await db.flush()
            db.add(
                ActionFeedback(
                    id=stable_id("feedback", event_id),
                    user_id=uid,
                    is_demo=event.is_demo,
                    action_card_id=card.id,
                    result=feedback,
                )
            )
        await db.commit()
    except StaleDataError as exc:
        await db.rollback()
        raise HTTPException(409, "弹窗已由另一个终端处理") from exc
    result = {
        "event_id": event_id,
        "status": event.status,
        "hr_delta_bpm": event.hr_delta_bpm,
        "weight_delta": event.weight_delta,
        "duration_sec": event.duration_sec,
        "feedback_result": event.feedback,
    }
    if complete:
        result["completion_text"] = (
            f"心率从{event.pre_hr_bpm:g}缓到{event.post_hr_bpm:g}啦，身体稳住了。还紧张的话来首页跟我语音聊聊。"
            if event.hr_delta_bpm > 0
            else "练习结束啦。先坐一会儿，还紧张的话来首页跟我语音聊聊。"
        )
    return result
