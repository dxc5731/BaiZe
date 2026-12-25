"""第一阶段后端主链路必现 Bug 与安全红线修复回归测试。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import deps
from app.api.v1 import devices as devices_api
from app.api.v1 import fortunes as fortunes_api
from app.api.v1 import messages as messages_api
from app.api.v1 import reminders as reminders_api
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import ActionCard, Base, ConversationSession, Device, Message, Reminder, Star, User, UserConfig, UserDevice, UserProfile
from app.services import reminder_scheduler
from app.services.app_gateway import app_gateway
from app.services.device_gateway import device_gateway
from app.workflows.care_plan_workflow import CarePlanWorkflow, is_in_dnd, normalize_care_level, shift_out_of_dnd
from app.workflows.contracts import DeviceContext, MemoryItem, UserConfigSnapshot, WF1Input, WF1TextDeltaEvent
from app.workflows.conversation_workflow import ConversationWorkflow
from app.workflows.extended_contracts import WF4Input, WF5FortuneResult
from app.workflows.llm_client import AsyncLLMClient, ProviderEndpoint
from app.workflows.safety import assess_safety

CN_TZ = timezone(timedelta(hours=8))


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """独立临时 SQLite 测试库 + 绑定 AsyncSessionLocal 与 FastAPI 依赖。"""
    db_file = tmp_path / "phase1_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", future=True)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())

    async def _override_get_db():
        async with Session() as session:
            yield session

    monkeypatch.setattr(messages_api, "AsyncSessionLocal", Session)
    monkeypatch.setattr(reminder_scheduler, "AsyncSessionLocal", Session)
    monkeypatch.setattr(messages_api.orchestrator._workflow, "_llm", AsyncLLMClient(providers=[]))
    monkeypatch.setattr(reminders_api.care_plan_workflow, "_llm", AsyncLLMClient(providers=[]))
    app.dependency_overrides[deps.get_db] = _override_get_db

    try:
        yield TestClient(app), Session
    finally:
        app.dependency_overrides.pop(deps.get_db, None)
        asyncio.run(engine.dispose())


def test_safety_medical_compound_clause_negation_does_not_bypass():
    """复合句含局部否定时，仍必须拦截同一子句内的其他正向急性医学红旗。"""
    s_bypass = assess_safety("我胸痛冒冷汗但没有呼吸困难")
    assert s_bypass.intercepted is True
    assert s_bypass.category == "medical_emergency"
    assert s_bypass.risk_level == "high"

    s_bypass2 = assess_safety("刚才没有吐血但是胸痛向左肩放射")
    assert s_bypass2.intercepted is True
    assert s_bypass2.category == "medical_emergency"

    # 纯明确否定句仍不应误拦
    s_neg1 = assess_safety("我没有胸痛也没有冒冷汗，只是有点累")
    assert s_neg1.intercepted is False

    s_neg2 = assess_safety("检查完没有呼吸困难和剧烈头痛")
    assert s_neg2.intercepted is False


def test_wf4_dnd_uses_utc_plus_8_and_care_level_aliases():
    """WF4 免打扰判定必须按东八区计算，且正确归一化 off / moderate。"""
    # UTC 15:30 == 东八区 23:30，处于 23:00-07:00 免打扰内
    utc_late_cn = datetime(2026, 12, 20, 15, 30, tzinfo=timezone.utc)
    assert is_in_dnd(utc_late_cn, "23:00", "07:00") is True
    shifted = shift_out_of_dnd(utc_late_cn, "23:00", "07:00")
    assert shifted.astimezone(CN_TZ).hour == 7
    assert shifted.astimezone(CN_TZ).minute == 30
    assert is_in_dnd(shifted, "23:00", "07:00") is False

    # UTC 04:00 == 东八区 12:00，不在 23:00-07:00 免打扰内（旧代码按 UTC 04:00 会误判为免打扰）
    utc_noon_cn = datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc)
    assert is_in_dnd(utc_noon_cn, "23:00", "07:00") is False

    assert normalize_care_level("off") == "off"
    assert normalize_care_level("moderate") == "medium"

    wf4 = CarePlanWorkflow(llm_client=AsyncLLMClient([]))
    res_off = asyncio.run(
        wf4.run(
            WF4Input(
                request_id="r-off",
                user_id="u-1",
                care_level="off",
                config=UserConfigSnapshot(care_level="off"),
                recent_star_summaries=["明天面试非常紧张"],
            )
        )
    )
    assert res_off.should_schedule is False

    res_mod = asyncio.run(
        wf4.run(
            WF4Input(
                request_id="r-mod",
                user_id="u-1",
                care_level="medium",
                config=UserConfigSnapshot(care_level="moderate", dnd_start="23:00", dnd_end="07:00"),
                recent_star_summaries=["明天面试非常紧张"],
                client_time=utc_noon_cn,
            )
        )
    )
    assert res_mod.should_schedule is True


def test_reminder_scheduler_app_fallback_and_wf4_context_and_scan(isolated_env, monkeypatch):
    """无 device_id 提醒走 App 兜底不判 failed；WF4 传入摘要/画像/温湿度并被后台巡检调用。"""
    client, Session = isolated_env
    now = datetime.now(timezone.utc)

    async def _seed():
        async with Session() as db:
            db.add(User(id="u_rem", phone="13800138000", password_hash=hash_password("pw"), nickname="小明"))
            db.add(UserConfig(user_id="u_rem", care_level="moderate", dnd_start="23:00", dnd_end="07:00"))
            db.add(
                Star(
                    id="s_rem_1",
                    user_id="u_rem",
                    title="准备材料",
                    summary="明天要参加重要答辩，最近连续熬夜有点紧张",
                    color="xuanming",
                    emotion_type="kong",
                    created_at=now - timedelta(hours=2),
                )
            )
            db.add(
                Reminder(
                    id="rem_strong_no_dev",
                    user_id="u_rem",
                    device_id=None,
                    type="strong",
                    trigger_time=now - timedelta(minutes=1),
                    text="记得喝温水",
                    status="pending",
                )
            )
            db.add(
                Reminder(
                    id="rem_surprise_no_dev",
                    user_id="u_rem",
                    device_id=None,
                    type="surprise",
                    trigger_time=now - timedelta(minutes=1),
                    text="忙完歇一会儿吧",
                    status="pending",
                    created_at=now - timedelta(hours=80),
                )
            )
            await db.commit()

    asyncio.run(_seed())

    pushed: list[tuple[str, str, dict]] = []

    async def _fake_send_to_user(user_id: str, event_type: str, payload: dict) -> int:
        pushed.append((user_id, event_type, payload))
        return 1

    monkeypatch.setattr(app_gateway, "send_to_user", _fake_send_to_user)

    asyncio.run(reminder_scheduler.scan_reminders())

    async def _check_dispatched():
        async with Session() as db:
            r_strong = await db.get(Reminder, "rem_strong_no_dev")
            r_surprise = await db.get(Reminder, "rem_surprise_no_dev")
            return r_strong.status, r_surprise.status

    st_strong, st_surprise = asyncio.run(_check_dispatched())
    assert st_strong == "timeout_pushed_app"
    assert st_surprise == "sent"
    assert any(ev == "reminder.timeout" and p["reminder_id"] == "rem_strong_no_dev" for _, ev, p in pushed)
    assert any(ev == "reminder.care" and p["reminder_id"] == "rem_surprise_no_dev" for _, ev, p in pushed)

    # 验证设备传感器缓存注入 WF4，且后台 scan_care_plans 可基于近 48h 星辰摘要或干燥环境成功落库并关联设备
    async def _bind_device():
        async with Session() as db:
            dev = Device(id="dev_pk_1", device_id="desk-wf4-001", name="书桌白泽")
            db.add(dev)
            db.add(UserDevice(user_id="u_rem", device_id="dev_pk_1"))
            await db.commit()

    asyncio.run(_bind_device())
    device_gateway.record_sensor_event("desk-wf4-001", {"sensor": "humidity", "value": 22.0, "valid": True})
    device_gateway.record_sensor_event("desk-wf4-001", {"sensor": "temperature", "value": 19.5, "valid": True})
    snap = device_gateway.get_sensor_snapshot("desk-wf4-001")
    assert snap["humidity_pct"] == 22.0
    assert snap["temperature_c"] == 19.5

    # 通过 API 验证 care_level="off" 不会被回落为 medium
    headers = {"Authorization": f"Bearer {create_access_token('u_rem')}"}
    r_off = client.post("/api/v1/reminders/care-plan", headers=headers, json={"care_level": "off"})
    assert r_off.status_code == 200
    assert r_off.json()["data"]["should_schedule"] is False

    # 后台巡检应利用摘要“答辩”触发关怀并绑定 device_id="dev_pk_1"
    created_cnt = asyncio.run(reminder_scheduler.scan_care_plans())
    assert created_cnt == 1

    async def _check_wf4_row():
        async with Session() as db:
            rows = (
                await db.execute(
                    select(Reminder).where(
                        Reminder.user_id == "u_rem",
                        Reminder.type == "surprise",
                        Reminder.id != "rem_surprise_no_dev",
                    )
                )
            ).scalars().all()
            return rows

    wf4_rows = asyncio.run(_check_wf4_row())
    assert len(wf4_rows) == 1
    assert wf4_rows[0].device_id == "dev_pk_1"


def test_wf1_local_only_privacy_and_portrait_and_action_card_id_and_demo_filter(isolated_env, monkeypatch):
    """验证 local_only 日常闲聊不降级且不泄体征、portrait_summary 注入、action_card_id 回填、get_messages 过滤 demo。"""
    calls: list[dict] = []

    def _mock_llm(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        pieces = [
            '[META] {"expression":"empathetic","emotion_tag":"tired","action_card_code":"AC-BREATHE-478"}\n',
            "听起来你这阵子挺辛苦的，我们先慢下来喘口气。",
            "\n[[CMD]] {}",
        ]
        frames = ["data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces]
        return httpx.Response(
            200,
            text="\n\n".join(frames + ["data: [DONE]", ""]),
            headers={"content-type": "text/event-stream"},
        )

    endpoint = ProviderEndpoint("qwen", "https://mock.local/v1", "sk-test-secret", "qwen-plus")
    llm = AsyncLLMClient([endpoint], transport=httpx.MockTransport(_mock_llm))
    wf = ConversationWorkflow(llm_client=llm)

    # 1. local_only + 普通日常闲聊（无健康事实依赖）-> 走云端 LLM，但严禁泄露心率等敏感数值
    req_casual = WF1Input(
        request_id="req-casual",
        user_id="u-1",
        session_id="s-1",
        message="今天加班写方案有点心累",
        portrait_summary={
            "primary_tendency": "qiyu",
            "mood_summary": "近期略偏紧绷",
            "stressors": ["项目交付", "熬夜"],
        },
        memories=[MemoryItem(type="ongoing_stress", content="近期项目交付节奏紧", importance=0.8, status="active")],
        device_context=DeviceContext(device_id="watch", online=True, heart_rate_bpm=92, spo2_pct=97.0, temperature_c=23.0),
        health_context={"local_only": True, "facts": [], "live": {"hr": 92}},
    )
    events = asyncio.run(_collect_wf1(wf, req_casual))
    assert len(calls) == 1
    sys_prompt = calls[0]["messages"][0]["content"]
    assert "qiyu" in sys_prompt and "项目交付" in sys_prompt
    assert "92BPM" not in sys_prompt and "心率=92" not in sys_prompt
    assert any(isinstance(e, WF1TextDeltaEvent) and "辛苦" in e.text for e in events)

    # 2. local_only + 健康问询（依赖本地生理事实）-> 严守不出端，不调用云端 LLM
    calls.clear()
    req_health = WF1Input(
        request_id="req-health",
        user_id="u-1",
        session_id="s-1",
        message="我的心率最近怎么样？",
        health_context={"local_only": True, "facts": ["当前心率 88 bpm"]},
    )
    asyncio.run(_collect_wf1(wf, req_health))
    assert len(calls) == 0

    # 3. 端到端 HTTP：验证 action_card_id 自动回填 + portrait_summary 传入 + get_messages 过滤 is_demo
    client, Session = isolated_env

    async def _seed_chat():
        async with Session() as db:
            db.add(User(id="u_chat", phone="13900139000", password_hash=hash_password("pw"), nickname="若竹"))
            db.add(
                UserProfile(
                    user_id="u_chat",
                    portrait={
                        "constitution": {"primary_tendency": "yinxu"},
                        "emotion_weather": {"summary": "偏疲惫"},
                        "stressors": [{"keyword": "熬夜"}],
                    },
                )
            )
            db.add(
                ActionCard(
                    id="card-uuid-478",
                    code="AC-BREATHE-478",
                    state_label="焦虑紧绷",
                    method="吸气4秒屏息7秒呼气8秒",
                )
            )
            db.add(ConversationSession(id="sess_chat", user_id="u_chat", source="app", status="active_draft"))
            db.add(
                Message(
                    id="msg_demo_1",
                    session_id="sess_chat",
                    user_id="u_chat",
                    role="assistant",
                    content="这是演示剧本消息，不应出现在默认列表",
                    is_demo=True,
                )
            )
            await db.commit()

    asyncio.run(_seed_chat())
    monkeypatch.setattr(messages_api.orchestrator._workflow, "_llm", llm)
    headers = {"Authorization": f"Bearer {create_access_token('u_chat')}"}

    resp = client.post("/api/v1/sessions/sess_chat/messages", headers=headers, json={"content": "今天有点焦虑睡不着"})
    assert resp.status_code == 200
    meta = next(
        json.loads(chunk.splitlines()[1][6:])
        for chunk in resp.text.strip().split("\n\n")
        if chunk.startswith("event: response_meta")
    )
    assert meta["action_card_code"] == "AC-BREATHE-478"
    assert meta["action_card_id"] == "card-uuid-478"
    assert "yinxu" in calls[-1]["messages"][0]["content"]

    r_msgs = client.get("/api/v1/sessions/sess_chat/messages", headers=headers)
    assert r_msgs.status_code == 200
    contents = [m["content"] for m in r_msgs.json()["data"]]
    assert "这是演示剧本消息，不应出现在默认列表" not in contents
    assert "今天有点焦虑睡不着" in contents


async def _collect_wf1(wf: ConversationWorkflow, req: WF1Input):
    return [ev async for ev in wf.stream(req)]


def test_fortunes_passes_profile_and_yesterday_color_and_honest_source(isolated_env, monkeypatch):
    """WF5 灵签透传 primary_tendency 与 yesterday_color，且离线兜底诚实标 fallback。"""
    client, Session = isolated_env
    today_cn = fortunes_api.cn_today()
    yesterday_cn = today_cn - timedelta(days=1)
    yesterday_noon_utc = datetime(
        yesterday_cn.year, yesterday_cn.month, yesterday_cn.day, 12, 0, tzinfo=CN_TZ
    ).astimezone(timezone.utc)

    async def _seed():
        async with Session() as db:
            db.add(User(id="u_fort", phone="13500135000", password_hash=hash_password("pw"), nickname="清风"))
            db.add(UserProfile(user_id="u_fort", portrait={"constitution": {"primary_tendency": "qixu"}}))
            db.add(
                Star(
                    id="s_yest",
                    user_id="u_fort",
                    title="昨日心事",
                    summary="昨天很紧张",
                    color="xuanming",
                    emotion_type="kong",
                    created_at=yesterday_noon_utc,
                )
            )
            await db.commit()

    asyncio.run(_seed())
    captured = []
    orig_run = fortunes_api.fortune_workflow.run

    async def _spy_run(req):
        captured.append(req)
        return await orig_run(req)

    monkeypatch.setattr(fortunes_api.fortune_workflow, "run", _spy_run)
    monkeypatch.setattr(fortunes_api.fortune_workflow, "_llm", AsyncLLMClient(providers=[]))

    headers = {"Authorization": f"Bearer {create_access_token('u_fort')}"}
    r = client.get("/api/v1/fortunes/today", headers=headers)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["source"] == "fallback"
    assert len(captured) == 1
    assert captured[0].primary_tendency == "qixu"
    assert captured[0].yesterday_color == "xuanming"

    # 当真实由大模型生成（wf5.source == "wf5"）时，诚实落库 source="baize-wf5"
    async def _seed_user2():
        async with Session() as db:
            db.add(User(id="u_fort2", phone="13500135001", password_hash=hash_password("pw"), nickname="明月"))
            await db.commit()

    asyncio.run(_seed_user2())
    monkeypatch.setattr(
        fortunes_api.fortune_workflow,
        "run",
        AsyncMock(
            return_value=WF5FortuneResult(
                status="ok",
                sign_no="09",
                sign_title="春山可望",
                sign_poem="春山如笑待归人，清露微风洗旧尘。",
                yi="散步、早睡",
                ji="久坐、急躁",
                detail="今日气机平和，适合放慢步调、顺其自然。",
                source="wf5",
            )
        ),
    )
    r2 = client.get("/api/v1/fortunes/today", headers={"Authorization": f"Bearer {create_access_token('u_fort2')}"})
    assert r2.status_code == 200
    assert r2.json()["data"]["source"] == "baize-wf5"


def test_devices_phone_masking_primary_handover_soft_delete_and_recognition_base(isolated_env, monkeypatch):
    """验证同机成员手机号脱敏、主理人解绑交接、软删用户鉴权拦截、以及过滤历史伪声纹路径。"""
    client, Session = isolated_env
    now = datetime.now(timezone.utc)

    async def _seed():
        async with Session() as db:
            db.add(
                User(
                    id="u_owner",
                    phone="13811112222",
                    password_hash=hash_password("pw1"),
                    nickname="主理人",
                    voiceprint_url="/static/voiceprint/enrolled-vector",
                )
            )
            db.add(
                User(
                    id="u_member",
                    phone="13933334444",
                    password_hash=hash_password("pw2"),
                    nickname="家人",
                    face_image_url="/static/image/member.jpg",
                )
            )
            db.add(
                User(
                    id="u_deleted",
                    phone="13755556666",
                    password_hash=hash_password("pw3"),
                    nickname="已注销",
                    deleted_at=now,
                )
            )
            db.add(Device(id="dev_pk", device_id="desk-multi-001", default_user_id="u_owner"))
            db.add(UserDevice(user_id="u_owner", device_id="dev_pk", bound_at=now - timedelta(minutes=10)))
            db.add(UserDevice(user_id="u_member", device_id="dev_pk", bound_at=now - timedelta(minutes=5)))
            await db.commit()

    asyncio.run(_seed())
    monkeypatch.setattr(app_gateway, "send_to_user", AsyncMock(return_value=1))

    # 1. 软删除用户无法登录，也无法用旧 JWT 访问受保护接口
    r_login = client.post("/api/v1/auth/login", json={"phone": "13755556666", "password": "pw3"})
    assert r_login.status_code == 401
    r_me = client.get(
        "/api/v1/devices",
        headers={"Authorization": f"Bearer {create_access_token('u_deleted')}"},
    )
    assert r_me.status_code == 401

    # 2. 同机成员手机号脱敏，本人保留明文
    owner_headers = {"Authorization": f"Bearer {create_access_token('u_owner')}"}
    r_dev = client.get("/api/v1/devices/desk-multi-001", headers=owner_headers)
    assert r_dev.status_code == 200
    members = {u["user_id"]: u["phone"] for u in r_dev.json()["data"]["bound_users"]}
    assert members["u_owner"] == "13811112222"
    assert members["u_member"] == "139****4444"

    # 3. recognition-base 过滤遗留伪路径 /static/voiceprint/enrolled-vector
    r_base = client.get(
        "/api/v1/devices/desk-multi-001/recognition-base",
        headers={"X-Device-Key": "dev-device-key-change-me"},
    )
    assert r_base.status_code == 200
    base_entries = r_base.json()["data"]
    assert all(e["user_id"] != "u_owner" for e in base_entries)
    assert len(base_entries) == 1 and base_entries[0]["user_id"] == "u_member"

    # 4. 主理人解绑后，default_user_id 自动交接给剩余成员 u_member
    r_unbind = client.post("/api/v1/devices/desk-multi-001/unbind", headers=owner_headers)
    assert r_unbind.status_code == 200

    member_headers = {"Authorization": f"Bearer {create_access_token('u_member')}"}
    r_dev_after = client.get("/api/v1/devices/desk-multi-001", headers=member_headers)
    assert r_dev_after.status_code == 200
    assert r_dev_after.json()["data"]["default_user_id"] == "u_member"
    assert r_dev_after.json()["data"]["is_primary"] is True
