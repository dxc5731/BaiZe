import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from importlib import import_module

import httpx
import pytest
from app import main
from app.api import deps
from app.api.v1 import app_ws, device_ws, messages, reports, uploads
from app.core.config import settings
from app.services import seed_loader
from app.services.health.context import ASSETS
from app.workflows.llm_client import AsyncLLMClient, ProviderEndpoint
from fastapi.testclient import TestClient
from health_kernel.body_trend import body_trend
from kernel_a.legacy_bridge import nine_dim_to_evidences
from shared.health_models import LOCAL, BodyMeasurementRecord
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

API = "/api/v1"
DEMO = API + "/interventions/demo/linche/"
POLL = API + "/interventions/esp32/poll"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    path = tmp_path / "lab.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    for module in (deps, messages, main, device_ws, app_ws, seed_loader):
        monkeypatch.setattr(module, "AsyncSessionLocal", factory)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(settings, "auto_create_tables", True)
    monkeypatch.setattr(uploads, "UPLOAD_ROOT", tmp_path / "uploads")
    for func in (
        "start_reminder_scheduler",
        "stop_reminder_scheduler",
        "start_session_guard",
        "stop_session_guard",
    ):
        monkeypatch.setattr(main, func, lambda: None)
    monkeypatch.setattr(main.asr_service, "is_model_present", lambda: False)
    monkeypatch.setattr(messages.orchestrator._workflow, "_llm", AsyncLLMClient(providers=[]))
    monkeypatch.setattr(reports.report_workflow, "_llm", AsyncLLMClient(providers=[]))
    with TestClient(main.app, base_url="http://testserver:18473") as client:
        auth = client.post(
            API + "/auth/register", json={"phone": "demo-test", "password": "fixture-secret"}
        ).json()["data"]
        headers = {"Authorization": "Bearer " + auth["token"]}
        pair = client.post(
            API + "/devices/provision",
            headers={"X-Provision-Key": settings.device_provision_key},
            json={"device_id": "watch"},
        ).json()["data"]
        device = client.post(
            API + "/devices/bind",
            headers=headers,
            json={"device_id": "watch", "pair_code": pair["pair_code"]},
        ).json()["data"]
        with sqlite3.connect(path) as sql:
            yield (
                client,
                headers,
                {"X-Device-Id": "watch", "X-Device-Key": device["device_key"]},
                sql,
            )


def upload_turn(client, headers, name):
    image = ASSETS / (name + ".png")
    response = client.post(
        API + "/uploads",
        headers=headers,
        files={"file": ("photo.png", image.read_bytes(), "image/png")},
        data={"kind": "image"},
    )
    upload = response.json()["data"]
    session = client.post(API + "/sessions/", headers=headers, json={}).json()["data"]["id"]
    turn = client.post(
        f"{API}/sessions/{session}/messages",
        headers=headers,
        json={"is_demo": True, "content": "陪我看看这个吧", "attachments": [upload]},
    )
    assert turn.status_code == 200 and "data:image/" not in turn.text
    events = [
        (item.splitlines()[0][7:], json.loads(item.splitlines()[1][6:]))
        for item in turn.text.strip().split("\n\n")
    ]
    text = "".join(data["text"] for kind, data in events if kind == "text_delta")
    meta = dict(events)["response_meta"]
    assert meta["state_snapshot"]["window_7d"]["window"] == "7d"
    assert meta["health_basis"]["evidence_ids"]
    return text, meta


def test_four_stages(lab):
    client, headers, device, sql = lab

    def advance(name, **options):
        resp = client.post(DEMO + name, headers=headers, json=options)
        assert resp.status_code == 200, resp.text[:500]
        return resp.json()["data"]

    seed = advance("seed")
    assert (
        seed["compression_pct"] == round(100 * (1 - seed["segment_count"] / seed["minutes"]), 2)
        and seed["compression_pct"] > 95
    )
    advance("seed")
    overview = client.get(API + "/wearables/overview?is_demo=true", headers=headers).json()["data"]
    assert overview["is_demo"] and overview["body_trend"]["delta_14d_kg"] == 1.8
    assert len(overview["baselines"]) == 24 and overview["sleep"]["avg_sleep_3d_min"] == 288
    for table, count in [
        ("physio_segments", seed["segment_count"]),
        ("body_measurements", 4),
        ("stars", 2),
        ("memories", 3),
    ]:
        assert sql.execute(f"select count(*) from {table} where is_demo").fetchone()[0] == count
    sat = advance("stage_1_jogging")
    assert sat["latest"]["hr"] == 128 and sat["decision"]["suppression_reason"] == "exercise"
    assert client.get(POLL + "?is_demo=true", headers=device).json()["data"] is None
    with (
        client.websocket_connect(
            API + "/device/ws?device_id=watch&is_demo=true", headers=device
        ) as watch,
        client.websocket_connect(API + "/app/ws?is_demo=true", headers=headers) as app,
    ):
        assert app.receive_json()["type"] == "app.ready"
        mon = advance("stage_2_meeting")
        popup = mon["popup_payload"]
        assert (
            mon["latest"]["hr"] == 114
            and "4篇论文" not in popup["primary_text"]
            and popup["title"] == "会前先稳一下"
            and 30 <= len(popup["primary_text"]) <= 35
        )
        assert len(mon["decision"]["competence_evidence_ids"]) == 2
        command = watch.receive_json()
        assert (
            command["type"] == "command.watch_popup"
            and command["payload"]["popup_payload"] == popup
        )
        watch.send_json({"type": "command_ack", "command_id": command["command_id"]})
        assert watch.receive_json()["type"] == "command.light"
        assert app.receive_json()["type"] == "watch.popup"
        eid = mon["event_id"]
        assert client.get(POLL + "?is_demo=true", headers=device).json()["data"]["event_id"] == eid
        assert client.get(POLL + "?is_demo=true", headers=headers).json()["data"]["event_id"] == eid
        watch.send_json(
            {
                "type": "watch.popup_action",
                "payload": {"event_id": eid, "action": "start_breathing"},
            }
        )
        assert watch.receive_json()["payload"]["status"] == "accepted"
        completion = {
            "action": "breathing_completed",
            "pre_hr_bpm": 114,
            "post_hr_bpm": 82,
            "duration_sec": 60,
            "feedback_result": "helpful",
        }
        for _ in range(2):
            reply = client.post(
                f"{API}/interventions/{eid}/action", headers=device, json=completion
            )
            assert reply.json()["data"]["hr_delta_bpm"] == 32
        assert sql.execute("select count(*) from action_feedbacks").fetchone()[0] == 1
        assert client.get(POLL + "?is_demo=true", headers=device).json()["data"] is None
    report = client.post(
        API + "/reports",
        headers=headers,
        json={"is_demo": True, "period_start": "2026-12-05", "period_end": "2026-12-18"},
    ).json()["data"]
    bio = report["medical_data"]["biometrics"]
    assert (
        bio["avg_hr_drop_after_breathing_bpm"] == 32
        and bio["breathing_sessions_count"] == 1
        and bio["is_demo"]
    )
    wed = advance("stage_3_milktea")
    assert wed["body_trend"]["trend"] == "rising"
    text, meta = upload_turn(client, headers, "milktea_cake")
    assert "1.8公斤" in text and "血糖" in text and "控糖" in str(meta["health_basis"])
    assert meta["event_scene"]["scene"] == "high_sugar_diet"
    fri = advance("stage_4_gaming")
    assert (
        fri["passive_decision"]["suppression_reason"] == "sleep_dnd" and fri["latest"]["hr"] == 108
    )
    text, meta = upload_turn(client, headers, "latenight_gaming")
    assert meta["health_basis"]["segment_id"] and meta["health_basis"]["baseline_id"]
    assert len(meta["health_basis"]["evidence_ids"]) >= 8
    assert (
        "108" in text
        and "4.8" in text
        and "睡眠债" not in text
        and "控糖" not in str(meta["health_basis"])
    )
    assert (
        advance("stage_4_gaming", allow_awake_latenight_popup=True)["popup_payload"]["title"]
        == "夜深早点睡啦"
    )
    assert sql.execute("select count(*) from evidence_links").fetchone()[0] > 0
    revoked = client.post(
        API + "/wearables/consent-revoke", headers=headers, json={"is_demo": True}
    ).json()["data"]
    assert revoked["revoked"] > 0
    assert (
        sql.execute("select count(*) from evidence_ledger where status!='revoked'").fetchone()[0]
        == 0
    )
    assert (
        sql.execute("select count(*) from state_snapshots where deleted_at is null").fetchone()[0]
        == 0
    )
    assert client.delete(API + "/wearables/demo-data", headers=headers).status_code == 200
    assert sql.execute("select count(*) from physio_segments").fetchone()[0] == 0
    for table in ("messages", "reports", "action_feedbacks", "memories", "stars"):
        assert sql.execute(f"select count(*) from {table} where is_demo").fetchone()[0] == 0


def test_ingest_both_transports(lab):
    client, headers, device, sql = lab
    at = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=3)
    assert client.get(POLL + "?device_id=watch").status_code == 401
    for i in range(3):
        body = client.post(
            API + "/wearables/body-measurements",
            headers=headers,
            json={
                "measured_at": (at - timedelta(days=2 - i)).isoformat(),
                "weight_kg": 74 + i,
                "height_cm": 180,
            },
        )
        assert body.status_code == 200
    assert body.json()["data"]["trend"] == "rising"
    snapshot = client.post(
        API + "/wearables/snapshot",
        headers=headers,
        json={
            "current_hr": 67,
            "signal_quality": 1,
            "sleep_hours": 5,
            "measured_at": at.isoformat(),
        },
    )
    assert snapshot.json()["data"]["sleep"]["sleep_min"] == 300
    window = {
        "samples": [
            {
                "measured_at": (at + timedelta(minutes=i)).isoformat(),
                "activity_state": "rest",
                "signal_quality": 1,
                "hr": 155,
            }
            for i in (1, 2)
        ]
    }
    with client.websocket_connect(API + "/device/ws?device_id=watch", headers=device) as ws:
        ws.send_json({"type": "sensor.vitals_window", "payload": window})
        cmd = ws.receive_json()
        assert (
            cmd["type"] == "command.watch_popup"
            and cmd["payload"]["popup_payload"]["priority"] == "critical"
        )
        assert ws.receive_json()["type"] == "command.light"
        assert ws.receive_json()["type"] == "watch.ack"
    retry = client.post(API + "/wearables/stream-window", headers=device, json=window)
    assert retry.json()["data"]["duplicate"]
    assert client.delete(API + "/wearables/demo-data", headers=headers).is_success
    assert sql.execute("select count(*) from body_measurements").fetchone()[0] == 3


def test_overlapping_windows_and_device_isolation(lab, monkeypatch):
    client, headers, _, sql = lab
    start = datetime(2026, 12, 15, 12, 0, tzinfo=LOCAL)
    clock = lambda: start + timedelta(minutes=13)
    monkeypatch.setattr("app.services.health.ingestion.utcnow", clock)
    monkeypatch.setattr("app.services.health.events.utcnow", clock)

    def post(device, hr, offset=0):
        samples = [
            {
                "ts": (start + timedelta(minutes=i + offset)).isoformat(),
                "hr": v,
                "rmssd": 16,
                "signal_quality": 1,
                "activity_state": "rest",
            }
            for i, v in enumerate(hr)
        ]
        res = client.post(
            API + "/wearables/stream-window",
            headers=headers,
            json={"samples": samples, "device_id": device},
        )
        assert res.is_success, res.text
        return res.json()["data"]

    assert not post("a", [64, 114, 114, 114, 114, 114])["decision"]["should_popup"]
    assert post("a", [114] * 5, 2)["assessment"] is None
    assert post("b", [70] * 7)["latest"]["hr"] == 70
    assert post("a", [114] * 5, 2)["duplicate"]
    assert sql.execute("select count(distinct device_id) from physio_segments").fetchone()[0] == 2
    assert not post("a", [65, 114, 114, 114, 114, 114], 7)["decision"]["should_popup"]
    assert post("b", [155, 158, 67], 7)["decision"]["route"] == "critical_safety_alert"


def test_watch_feedback_in_wf1(lab, monkeypatch):
    client, headers, _, _ = lab
    stage = client.post(DEMO + "stage_2_meeting", headers=headers).json()["data"]
    assert client.post(
        API + "/interventions/" + stage["event_id"] + "/action",
        headers=headers,
        json={"action": "snooze"},
    ).is_success
    seen = []

    def match(text, *, ignore_foods, feedback_history):
        seen.append(feedback_history)

    monkeypatch.setattr(
        import_module("app.workflows.conversation_workflow"), "match_action_card", match
    )
    assert client.post(DEMO + "stage_3_milktea", headers=headers).is_success
    session = client.post(API + "/sessions/", headers=headers, json={}).json()["data"]["id"]
    url = f"{API}/sessions/{session}/messages"
    for demo in (True, False):
        assert client.post(
            url,
            headers=headers,
            json={"content": "最近有点累", "is_demo": demo, "client_time": "2026-12-15T14:00:00"},
        ).is_success
    assert seen == [[{"code": "AC-BREATHE-60S", "result": "skipped"}], []]
    response = client.post(
        url, headers=headers, json={"content": "想喝奶茶", "is_guest": True, "is_demo": True}
    )
    assert "控糖" not in response.text and "health_basis" not in response.text


def test_vision_timeout_uses_compressed_image_and_personal_prompt(lab, monkeypatch):
    client, headers, _, sql = lab
    calls = []

    def timeout(req):
        calls.append(json.loads(req.content))
        raise httpx.ReadTimeout("offline")

    endpoint = ProviderEndpoint(
        "fixture", "https://model.invalid", "fixture-secret", "vision", supports_vision=True
    )
    llm = AsyncLLMClient(providers=[endpoint], transport=httpx.MockTransport(timeout))
    monkeypatch.setattr(messages.orchestrator._workflow, "_llm", llm)
    assert client.post(DEMO + "stage_3_milktea", headers=headers).is_success
    text, meta = upload_turn(client, headers, "milktea_cake")
    assert "1.8公斤" in text and "血糖" in text and meta["degraded"]
    assert calls[0]["messages"][-1]["content"][-1]["image_url"]["url"].startswith(
        "data:image/jpeg;base64,"
    )
    system = next(c for c in calls if c["stream"])["messages"][0]["content"]
    assert "+1.8" in system and "控糖" in system and "滚动睡眠债" not in system
    other = client.post(
        API + "/auth/register", json={"phone": "other", "password": "fixture-secret"}
    ).json()["data"]
    auth = {"Authorization": "Bearer " + other["token"]}
    sid = client.post(API + "/sessions/", headers=auth, json={}).json()["data"]["id"]
    url = sql.execute("select url from uploaded_files").fetchone()[0]
    assert (
        client.post(
            f"{API}/sessions/{sid}/messages",
            headers=auth,
            json={"content": "看看", "attachments": [url]},
        ).status_code
        == 404
    )


def test_weak_slope_and_diet_signal():
    at = datetime(2026, 12, 1, tzinfo=LOCAL)
    for sign in (1, -1):
        records = [
            BodyMeasurementRecord(
                user_id="u",
                measured_at=at + timedelta(days=day),
                height_cm=180,
                weight_kg=75 + sign * v,
            )
            for day, v in [(0, 0), (1, 0.5), (12, 0.5), (13, 1)]
        ]
        trend = body_trend(records, user_id="u", is_demo=False, as_of=records[-1].measured_at)
        assert (
            trend.delta_14d_kg == sign
            and 0 < trend.slope_kg_per_week * sign <= 0.2
            and trend.trend == "stable"
        )
    (ev,) = nine_dim_to_evidences(
        "u", at.isoformat(), {"appetite_change": {"status": "measured", "severity": 1}}
    )
    assert ev.dimension == "d5" and ev.value["intent"] == "diet_context"


def test_android_snapshot_and_late_sleep_revision(lab):
    client, headers, _, sql = lab
    payload = {
        "data_source": "sandbox_demo",
        "updated_at": "今日 08:30",
        "current_hr": 74,
        "sleep_hours": 6.9,
        "resting_hr": 66,
        "deep_sleep_hours": 1.8,
        "steps": 6840,
        "weight_kg": 56.5,
        "bmi": 20.0,
    }
    result = client.post(API + "/wearables/snapshot", headers=headers, json=payload).json()["data"]
    assert result["is_demo"] and result["facts"] == []
    assert result["degradation_level"] == 4 and result["measured_at"] is None
    assert not result["should_popup"]
    payload["signal_quality"] = 1
    payload["measured_at"] = (datetime.now(LOCAL) - timedelta(minutes=1)).isoformat()
    result = client.post(API + "/wearables/snapshot", headers=headers, json=payload).json()["data"]
    assert result["sleep"]["sleep_min"] == 414
    at = datetime.now(LOCAL).replace(hour=8, minute=30, second=0, microsecond=0)
    at = min(at, datetime.now(LOCAL))
    for days, hours in [(0, 6), (1, 5), (1, 5)]:
        res = client.post(
            API + "/wearables/snapshot",
            headers=headers,
            json={
                "sleep_hours": hours,
                "signal_quality": 1,
                "measured_at": (at - timedelta(days=days)).isoformat(),
            },
        )
        assert res.is_success, res.text
    summary = client.get(API + "/wearables/overview", headers=headers).json()["data"]
    assert not summary["is_demo"] and summary["sleep"]["rolling_debt_min"] == 217.5
    assert (
        sql.execute(
            "select count(*) from evidence_ledger where type='sleep' and status='active' and not is_demo"
        ).fetchone()[0]
        == 2
    )
    assert client.post(API + "/wearables/consent-revoke", headers=headers, json={}).is_success
    assert (
        client.get(API + "/wearables/overview?is_demo=false", headers=headers).json()["data"][
            "sleep"
        ]
        is None
    )
    assert (
        client.get(API + "/wearables/overview?is_demo=true", headers=headers).json()["data"][
            "sleep"
        ]["sleep_min"]
        == 414
    )


def test_round3_moment_routes_to_watch_without_phone_bubble(lab):
    client, headers, device, sql = lab
    assert client.post(DEMO + "seed", headers=headers, json={}).is_success
    image = ASSETS / "milktea_cake.png"
    uploaded = client.post(
        API + "/uploads",
        headers=headers,
        files={"file": ("photo.png", image.read_bytes(), "image/png")},
        data={"kind": "image"},
    ).json()["data"]
    response = client.post(
        API + "/wearables/moment-event",
        headers=headers,
        json={
            "caption": "改代码改得头秃，点杯全糖奶茶配块奶油蛋糕回回血。",
            "attachments": [uploaded],
            "is_demo": True,
            "active_user_moment": True,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["scene"] == "high_sugar_diet" and data["phone_message_created"] is False
    assert data["popup_payload"]["title"] == "甜食浅尝提醒"
    assert 30 <= len(data["popup_payload"]["primary_text"]) <= 35
    assert (
        client.get(POLL + "?is_demo=true", headers=device).json()["data"]["event_id"]
        == data["event_id"]
    )
    acknowledged = client.post(
        API + "/interventions/" + data["event_id"] + "/action",
        headers=device,
        json={"action": "acknowledge"},
    )
    assert acknowledged.status_code == 200 and acknowledged.json()["data"]["status"] == "dismissed"
    assert sql.execute("select count(*) from messages").fetchone()[0] == 0


def test_round3_late_night_moment_and_pairing(lab):
    client, headers, _, _ = lab
    assert client.post(DEMO + "seed", headers=headers, json={}).is_success
    pairing = client.get(API + "/interventions/esp32/pairing-info", headers=headers)
    assert pairing.status_code == 200
    info = pairing.json()["data"]
    assert info["device_id"].startswith("baize-demo-esp32-") and info["device_key"]
    assert info["server_ip"] and info["port"] == 18473
    assert (
        client.get(API + "/interventions/esp32/pairing-info", headers=headers).json()["data"]
        == info
    )
    assert client.get(POLL + "?is_demo=true", headers=info["headers"]).is_success
    image = ASSETS / "latenight_gaming.png"
    uploaded = client.post(
        API + "/uploads",
        headers=headers,
        files={"file": ("gaming.png", image.read_bytes(), "image/png")},
        data={"kind": "image"},
    ).json()["data"]
    response = client.post(
        API + "/wearables/moment-event",
        headers=headers,
        json={
            "caption": "这把逆风翻盘太刺激了，手还在抖，趁手感好再冲一把！",
            "attachments": [uploaded],
            "is_demo": True,
            "active_user_moment": True,
        },
    )
    data = response.json()["data"]
    assert data["popup_payload"]["title"] == "夜深早点睡啦"
    assert 30 <= len(data["popup_payload"]["primary_text"]) <= 35
    assert (
        client.get(POLL + "?is_demo=true", headers=info["headers"]).json()["data"]["event_id"]
        == data["event_id"]
    )
    assert data["popup_payload"]["buttons"][0]["action"] == "acknowledge"


def ask_home(client, headers, question, time=None):
    sid = client.post(API + "/sessions/", headers=headers, json={"source": "app"}).json()["data"][
        "id"
    ]
    response = client.post(
        f"{API}/sessions/{sid}/messages",
        headers=headers,
        json={
            "content": question,
            "trigger_source": "home_voice",
            "is_demo": True,
            "client_time": time,
        },
    )
    assert response.is_success, response.text
    events = [
        (item.splitlines()[0][7:], json.loads(item.splitlines()[1][6:]))
        for item in response.text.strip().split("\n\n")
    ]
    spoken = "".join(data["text"] for kind, data in events if kind == "text_delta")
    from app.workflows.health_voice import speakable

    assert speakable(spoken), spoken
    return spoken, dict(events)["response_meta"]["health_basis"]


def test_round3_home_voice_natural_health_recall(lab):
    client, headers, device, sql = lab
    result = client.post(DEMO + "stage_2_meeting", headers=headers, json={}).json()["data"]
    url = API + "/interventions/" + result["event_id"] + "/action"
    assert client.post(url, headers=device, json={"action": "start_breathing"}).is_success
    completed = client.post(
        url,
        headers=device,
        json={
            "action": "breathing_completed",
            "duration_sec": 60,
            "pre_hr_bpm": 114,
            "post_hr_bpm": 82,
        },
    )
    assert (
        completed.json()["data"]["completion_text"]
        == "心率从114缓到82啦，身体稳住了。还紧张的话来首页跟我语音聊聊。"
    )
    text, basis = ask_home(client, headers, "刚在手表呼完气好点儿了，但马上上台汇报还是心里发虚")
    assert (
        "114" in text and "82" in text and "4篇论文" in text and "周六" in text and "师兄" in text
    )
    assert basis["breathing"]["hr_delta_bpm"] == 32 and len(basis["efforts"]) == 2
    assert sql.execute("select count(*) from messages").fetchone()[0] == 2
    later, basis = ask_home(client, headers, "今天下午困得脑子转不动，好想点杯全糖奶茶提提神啊。")
    assert (
        "1.8公斤" in later and "不到五个小时" in later and basis["breathing"]["hr_delta_bpm"] == 32
    )


def test_sleep_weight_and_summary(lab):
    client, headers, _, _ = lab
    assert client.post(DEMO + "stage_4_gaming", headers=headers).is_success
    text, basis = ask_home(client, headers, "今天下午困得脑子转不动，好想点杯全糖奶茶提提神啊。")
    assert "不到五个小时" in text and "1.8公斤" in text and "血脂" in text
    assert round(basis["sleep"]["rolling_debt_min"]) == 417
    text, basis = ask_home(client, headers, "感觉这一阵子过得挺紧绷的，我最近身体状态怎么样？")
    assert "1.8公斤" in text and "不到五个小时" in text


def test_generic_moment_isolation(lab):
    client, headers, _, sql = lab
    url = API + "/wearables/moment-event"
    for caption in ("窗台的花开了", "下午吃蛋糕"):
        data = client.post(url, headers=headers, json={"caption": caption}).json()["data"]
        assert not data["should_popup"] and not data["is_demo"]
    assert (
        sql.execute("select count(*) from evidence_ledger where type='event_scene'").fetchone()[0]
        == 2
    )
    assert sql.execute("select count(*) from messages").fetchone()[0] == 0
    assert sql.execute("select count(*) from physio_segments").fetchone()[0] == 0


def test_pairing_and_moment_delivery_isolation(lab):
    client, headers, _, sql = lab
    info_url = API + "/interventions/esp32/pairing-info"
    first = client.post(DEMO + "seed", headers=headers, json={}).json()["data"]["pairing"]
    assert client.get(info_url, headers=headers).json()["data"] == first
    assert client.get(info_url, headers=first["headers"]).status_code in (401, 403)
    token = client.post(
        API + "/auth/register", json={"phone": "second-user", "password": "fixture-secret"}
    ).json()["data"]["token"]
    other = client.get(info_url, headers={"Authorization": "Bearer " + token}).json()["data"]
    assert other["device_id"] != first["device_id"] and other["device_key"] != first["device_key"]
    assert (
        client.get(
            POLL, headers={**first["headers"], "X-Device-Key": other["device_key"]}
        ).status_code
        == 401
    )
    with (
        client.websocket_connect(
            API + "/device/ws?device_id=" + first["device_id"], headers=first["headers"]
        ) as watch,
        client.websocket_connect(API + "/app/ws?is_demo=true", headers=headers) as app,
    ):
        assert app.receive_json()["type"] == "app.ready"
        for stage in ("stage_3_milktea", "stage_4_gaming"):
            payload = {"moment_id": stage}
            response = client.post(DEMO + stage, headers=headers, json=payload).json()["data"]
            command = watch.receive_json()
            assert command["type"] == "command.watch_popup"
            assert (
                command["payload"]
                == client.get(POLL + "?is_demo=true", headers=first["headers"]).json()["data"]
            )
            assert (
                client.get(POLL + "?is_demo=true", headers=other["headers"]).json()["data"] is None
            )
            assert app.receive_json()["payload"] == command["payload"]
            assert (
                watch.receive_json()["payload"]["color"]
                == response["popup_payload"]["star_color_hex"]
            )
            eid = response["event_id"]
            retry = client.post(DEMO + stage, headers=headers, json=payload).json()["data"]
            assert retry["duplicate"] and retry["event_id"] == eid
            url = f"{API}/interventions/{eid}/action"
            assert (
                client.post(
                    url, headers=other["headers"], json={"action": "acknowledge"}
                ).status_code
                == 404
            )
            watch.send_json(
                {
                    "type": "watch.popup_action",
                    "payload": {"event_id": eid, "action": "acknowledge"},
                }
            )
            assert watch.receive_json()["payload"]["status"] == "dismissed"
            assert client.post(
                url, headers=first["headers"], json={"action": "acknowledge"}
            ).is_success
            assert (
                client.get(POLL + "?is_demo=true", headers=first["headers"]).json()["data"] is None
            )
    assert sql.execute("select count(*) from messages").fetchone()[0] == 0


def test_passive_or_unrelated_posts_do_not_trigger_care(lab):
    client, headers, device, _ = lab
    client.post(DEMO + "seed", headers=headers).raise_for_status()
    for caption, active in [("游戏排位", False), ("睡不着", True), ("最近在控糖", True)]:
        data = client.post(
            API + "/wearables/moment-event",
            headers=headers,
            json={"is_demo": True, "caption": caption, "active_user_moment": active},
        ).json()["data"]
        assert not data["should_popup"]
        assert client.get(POLL + "?is_demo=true", headers=device).json()["data"] is None
    client.post(DEMO + "stage_3_milktea", headers=headers).raise_for_status()
    client.post(DEMO + "stage_1_jogging", headers=headers).raise_for_status()
    assert client.get(POLL + "?is_demo=true", headers=device).json()["data"] is None


def test_expedited_breathing_marked_and_idempotent(lab):
    client, headers, device, sql = lab
    stage = client.post(DEMO + "stage_2_meeting", headers=headers).json()["data"]
    url = API + "/interventions/" + stage["event_id"] + "/action"
    body = {
        "action": "breathing_completed",
        "duration_sec": 6,
        "pre_hr_bpm": 114,
        "post_hr_bpm": 82,
    }
    assert client.post(url, headers=device, json=body).status_code == 422
    for _ in range(2):
        out = client.post(url, headers=device, json={**body, "demo_fast_forward": True}).json()[
            "data"
        ]
        assert out["hr_delta_bpm"] == 32 and out["duration_sec"] == 6
    assert json.loads(sql.execute("select transitions from intervention_events").fetchone()[0])[-1][
        "demo_fast_forward"
    ]
    assert sql.execute("select count(*) from action_feedbacks").fetchone()[0] == 1


@pytest.mark.parametrize("jargon", [False, True])
def test_home_voice_online_and_split_jargon(lab, monkeypatch, jargon):
    client, headers, _, _ = lab
    client.post(DEMO + "seed", headers=headers).raise_for_status()
    calls = []
    spoken = "今天下午犯困，想喝点甜的也很正常。这三天平均睡不到五小时，这两周体重涨了1.8公斤，你又想稳住血糖和血脂。要不要先靠着椅背闭眼歇一会儿，醒来试试不加糖的茶，看看精神会不会好一点？"

    def respond(request):
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
        calls.append(body["messages"][0]["content"])
        pieces = ['[META] {"expression":"empathetic","emotion_tag":"calm"}\n', spoken[:20]]
        if jargon:
            pieces.extend(["滚动睡眠", "债417分钟"])
        pieces.extend([spoken[20:], "\n[[CMD]] {}"])
        frames = ["data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) for p in pieces]
        return httpx.Response(
            200,
            text="\n\n".join(frames + ["data: [DONE]", ""]),
            headers={"content-type": "text/event-stream"},
        )

    endpoint = ProviderEndpoint("fixture", "https://model.invalid", "fixture-secret", "fixture")
    monkeypatch.setattr(
        messages.orchestrator._workflow,
        "_llm",
        AsyncLLMClient([endpoint], transport=httpx.MockTransport(respond)),
    )
    text, _ = ask_home(client, headers, "下午犯困了想喝全糖奶茶", "2026-12-17T15:30:00+08:00")
    assert calls and "口语" in calls[0] and "1.8" in calls[0]
    if jargon:
        assert "二十分钟" in text and "债" not in text
    else:
        assert text == spoken


@pytest.fixture
def safety_lab(lab, monkeypatch):
    """Advance server time without sleeping or changing the event timestamps."""
    client, headers, _, sql = lab
    clock = [datetime(2026, 12, 16, 12, 0, tzinfo=LOCAL)]
    monkeypatch.setattr("app.services.health.ingestion.utcnow", lambda: clock[0])
    monkeypatch.setattr("app.services.health.events.utcnow", lambda: clock[0])

    def post(*rows, device="watch", target="current_resting_load"):
        response = client.post(
            API + "/wearables/stream-window",
            headers=headers,
            json={"device_id": device, "samples": rows, "target": target},
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]

    def sample(seconds, source, **values):
        return {
            "ts": (clock[0] + timedelta(seconds=seconds)).isoformat(),
            "source_event_id": source,
            "signal_quality": 1,
            "activity_state": "rest",
            **values,
        }

    def poll():
        return client.get(POLL, headers=headers).json()["data"]

    return post, sample, poll, clock, sql


@pytest.mark.parametrize("metric,value", [("hr", 155), ("spo2", 87)])
def test_stage1_e08_single_extreme(safety_lab, metric, value):
    post, sample, poll, _, sql = safety_lab
    result = post(sample(-5, "one", **{metric: value}))
    assert result["gate"]["reason"] == "remeasure_now"
    assert poll()["popup_payload"]["buttons"][0]["action"] == "remeasure"
    assert (
        sql.execute("select count(*) from intervention_events where should_popup").fetchone()[0]
        == 1
    )


def test_stage1_e08_bad_signal_and_e13_coverage(safety_lab):
    post, sample, poll, _, sql = safety_lab
    result = post(sample(-20, "weak", hr=155, signal_quality=0.1), sample(-15, "ok", hr=70))
    assert result["latest"]["hr"] == 70 and result["gate"]["reason"] == "poor_contact"
    assert "佩戴" in poll()["popup_payload"]["primary_text"]
    assert sql.execute("select hr_median,steps_sum from physio_segments").fetchone() == (70, None)
    post(sample(-10, "zero", steps=0), device="pedometer")
    assert sql.execute(
        "select steps_sum from physio_segments where device_id='pedometer'"
    ).fetchone() == (0,)


def test_stage1_e15_order_retry_and_e21_independent(safety_lab):
    post, sample, poll, _, sql = safety_lab
    hr = sample(-70, "h1", hr=155)
    oxygen = sample(-10, "o1", spo2=87)
    result = post(oxygen, hr)
    assert result["decision"]["route"] == "remeasure_now"
    first = poll()["event_id"]
    assert post(hr, oxygen)["duplicate"] and poll()["event_id"] == first
    assert sql.execute("select count(*) from watch_contributions").fetchone()[0] == 2
    result = post(sample(-5, "o2", spo2=87))
    assert result["gate"]["reason"] == "critical"
    assert len(set(result["gate"]["sources"])) == 2
    assert poll()["popup_payload"]["priority"] == "critical"


def test_stage1_e16_revision_only_rebuilds_history(safety_lab):
    post, sample, poll, _, sql = safety_lab
    a, b = sample(-70, "h1", hr=67), sample(-10, "h2", hr=70)
    post(a, b)
    count = sql.execute("select count(*) from intervention_events").fetchone()[0]
    corrected = {**a, "revision": 1, "hr": 155}
    assert post(corrected)["status"] == "history_only" and poll() is None
    assert post(corrected)["duplicate"] and post(a)["duplicate"]
    assert sql.execute("select max(hr_max) from physio_segments").fetchone()[0] == 155
    assert sql.execute("select count(*) from intervention_events").fetchone()[0] == count
    assert sql.execute("select count(*) from watch_contributions").fetchone()[0] == 2


def test_stage1_e17_time_quarantine(safety_lab, lab):
    post, sample, poll, _, sql = safety_lab
    client, headers, *_ = lab
    for data in ({"hr": 155}, {"hr": 155, "updated_at": "2026-12-16T12:00:00"}):
        response = client.post(API + "/wearables/snapshot", json=data, headers=headers)
        assert response.status_code == 200
        result = response.json()["data"]
        assert result["degradation_level"] == 4 and not result["should_popup"]
        assert result["quality_flags"][0]["reason"] == "unknown_event_time"
    invalid = post(sample(86400, "future", hr=155))
    assert invalid["quality_flags"][0]["reason"] == "future_timestamp"
    assert sql.execute("select count(*) from watch_contributions").fetchone()[0] == 0
    old = post(sample(-864060, "old1", hr=155), sample(-864000, "old2", hr=155))
    assert old["status"] == "history_only" and not old["should_popup"]
    assert {f["status"] for f in old["quality_flags"]} == {"stale"}
    assert (
        sql.execute("select count(*) from intervention_events").fetchone()[0] == 0
        and poll() is None
    )
    assert post(sample(-1, "fresh", hr=155))["gate"]["reason"] == "remeasure_now"


def test_stage1_e23_bmi_underflow(lab):
    client, headers, _, sql = lab
    response = client.post(
        API + "/wearables/body-measurements",
        headers=headers,
        json={"measured_at": datetime.now(UTC).isoformat(), "weight_kg": 70, "height_cm": 1e-200},
    )
    assert response.status_code == 200 and response.json()["data"]["bmi"] is None
    assert sql.execute("select weight_kg,height_cm,bmi from body_measurements").fetchone() == (
        70,
        None,
        None,
    )
    assert client.get(POLL, headers=headers).json()["data"] is None


def test_stage1_e25_expiry_without_next_packet(safety_lab):
    post, sample, poll, clock, sql = safety_lab
    result = post(sample(-899, "last", hr=155))
    popup = poll()
    assert popup["event_id"] == result["event_id"]
    clock[0] += timedelta(seconds=1)
    assert poll() is None
    assert sql.execute("select status from intervention_events").fetchone() == ("expired",)


def test_stage1_e25_publish_rechecks_after_commit(safety_lab, lab, monkeypatch):
    from unittest.mock import AsyncMock

    from app.api.v1 import wearables
    from app.services.health import events

    post, sample, poll, clock, sql = safety_lab
    original = wearables.publish
    send = AsyncMock()
    monkeypatch.setattr(events.app_gateway, "send_to_user", send)

    async def delayed(db, event):
        clock[0] += timedelta(minutes=6)
        await original(db, event)

    monkeypatch.setattr(wearables, "publish", delayed)
    result = post(sample(-1, "delayed", hr=155))
    assert not result["should_popup"] and result["popup_payload"] is None
    assert poll() is None and sql.execute("select status from intervention_events").fetchone() == (
        "expired",
    )
    send.assert_not_awaited()


def test_stage1_e15_concurrent_http_and_ws_retry(safety_lab, lab):
    from concurrent.futures import ThreadPoolExecutor

    post, sample, poll, _, sql = safety_lab
    client, _, device, _ = lab
    row = sample(-1, "same", hr=155)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: post(row), range(2)))
    assert sum(bool(result.get("duplicate")) for result in results) == 1
    with client.websocket_connect(API + "/device/ws?device_id=watch", headers=device) as ws:
        ws.send_json({"type": "sensor.vitals_window", "payload": {"samples": [row]}})
        ack = ws.receive_json()
        assert ack["type"] == "watch.ack" and ack["payload"]["event_id"] == poll()["event_id"]
    assert sql.execute("select count(*) from intervention_events").fetchone() == (1,)


def test_stage1_e21_revised_parent_expires_confirmation(safety_lab):
    post, sample, poll, _, sql = safety_lab
    a, b = sample(-70, "p1", spo2=87), sample(-10, "p2", spo2=86)
    post(a)
    post(b)
    assert poll()["popup_payload"]["priority"] == "critical"
    post({**a, "spo2": 98, "revision": 1})
    assert poll() is None
    assert sql.execute(
        "select count(*) from intervention_events where status='expired'"
    ).fetchone() == (2,)


def test_stage1_e25_restart_recovers_acquisition_state(safety_lab, lab, monkeypatch):
    post, sample, poll, _, sql = safety_lab
    first = sample(-62, "before-restart", hr=155)
    event = post(first)["event_id"]
    # Reopen the same SQLite file using a fresh SQLAlchemy engine/session factory.
    path = sql.execute("pragma database_list").fetchone()[2]
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(deps, "AsyncSessionLocal", factory)
    try:
        assert post(first)["event_id"] == event
        assert post(sample(-2, "after-restart", hr=155))["gate"]["reason"] == "critical"
        assert poll()["popup_payload"]["priority"] == "critical"
        assert sql.execute("select count(*) from watch_contributions").fetchone() == (2,)
    finally:
        asyncio.run(engine.dispose())


def test_stage1_e17_future_sibling_and_stale_boundary(safety_lab):
    post, sample, poll, _, sql = safety_lab
    mixed = post(
        sample(86400, "bad-clock", hr=155),
        sample(-900, "stale-boundary", hr=155),
        sample(-850, "live", hr=155),
    )
    assert mixed["gate"]["reason"] == "remeasure_now"
    assert {f["status"] for f in mixed["quality_flags"]} == {"invalid", "stale"}
    assert poll()["popup_payload"]["priority"] == "high"
    assert sql.execute("select count(*) from watch_contributions").fetchone() == (2,)


V2_VALUES = {"hr": 70, "rmssd": 35, "spo2": 98, "steps": 0, "sleep_hours": 7, "weight_kg": 65}


@pytest.mark.parametrize("mask", range(64), ids=lambda mask: f"mask-{mask:06b}")
def test_stage2_all_subsets(safety_lab, mask):
    post, sample, poll, _, sql = safety_lab
    subset = {k: v for i, (k, v) in enumerate(V2_VALUES.items()) if mask & (1 << i)}
    data = post(sample(-1, "mask", **subset))
    assert data["schema_version"] == 2 and data["degradation_level"] == (3 if mask else 4)
    assert {f["metric"]: f["value"] for f in data["facts"]} == subset
    assert all(
        f["device_id"] == "watch" and f["origin"] == "observed" and f["unit"] and f["measured_at"]
        for f in data["facts"]
    )
    assert len(set(data["evidence_ids"])) == len(subset)
    assert sql.execute("select count(*) from health_facts where status='observed'").fetchone()[
        0
    ] == len(subset)
    assert data["assessment"] is data["confidence_pct"] is data["safety_action"] is None
    assert poll() is None


@pytest.mark.parametrize(
    "row,level,reason",
    [
        ({}, 4, None),
        ({"hr": None}, 4, "not_reported"),
        ({"hr": 70, "spo2": 105}, 3, "outside_measurement_domain"),
        ({"hr": "NaN"}, 4, "outside_measurement_domain"),
        ({"hr": -1}, 4, "outside_measurement_domain"),
        ({"hr": "Infinity"}, 4, "outside_measurement_domain"),
        ({"spo2": {"value": 96, "unit": "bpm"}}, 4, "unsupported_unit"),
        (
            {"hr": {"value": 70, "sqi": None}, "spo2": {"value": 99, "sqi": 0.9}},
            3,
            "sqi_not_reported",
        ),
        ({"hr": {"value": 70, "origin": "predicted"}}, 4, "prediction_not_validated"),
        ({"spo2": {"value": 87, "sqi": 0.1}}, 4, "signal_insufficient"),
    ],
)
def test_stage2_e09_e11_e12_e14(safety_lab, row, level, reason):
    post, sample, poll, *_ = safety_lab
    data = post(sample(-1, "qc", activity_state="unknown", **row)) if row else post()
    assert data["degradation_level"] == level and data["assessment"] is None
    if reason:
        assert reason in [flag["reason"] for flag in data["quality_flags"]]
    assert all(f["activity_state"] == "unknown" for f in data["facts"])
    if reason == "signal_insufficient":
        assert data["safety_action"]["action"] == "reacquire" and poll()
    if row.get("spo2") == 105:
        assert [f["value"] for f in data["facts"]] == [70]


def test_stage2_e10_e24_transport_and_scope(lab, safety_lab):
    client, headers, device, sql = lab
    _, sample, _, _, _ = safety_lab

    def submit(**data):
        r = client.post(API + "/wearables/stream-window", headers=headers, json=data)
        assert r.is_success, r.text
        return r.json()["data"]

    row = sample(-2, "same", hr=70)
    assert submit(profile_only=True)["degradation_level"] == 3
    red = submit(symptoms="我现在呼吸困难")
    assert red["degradation_level"] == 4 and red["safety_action"]["action"] == "emergency_help"
    real = submit(samples=[row])
    demo = submit(is_demo=True, samples=[{**row, "hr": 80}])
    guest = submit(is_guest=True, samples=[row])
    assert guest["facts"] == [] and guest["degradation_level"] == 4
    assert real["evidence_ids"] != demo["evidence_ids"] and [f["value"] for f in demo["facts"]] == [
        80
    ]
    with client.websocket_connect(API + "/device/ws?device_id=watch", headers=device) as ws:
        ws.send_json({"type": "sensor.vitals_window", "payload": {"samples": [row]}})
        ack = ws.receive_json()["payload"]
        assert ack["evidence_ids"] == real["evidence_ids"] and ack["degradation_level"] == 3
    assert client.post(API + "/wearables/consent-revoke", headers=headers, json={}).is_success
    assert submit(samples=[row])["reason_codes"] == ["consent_revoked"]
    assert sql.execute("select count(*) from health_facts where not is_demo").fetchone() == (0,)
    assert (
        client.get(API + "/wearables/assessment?is_demo=true", headers=headers).json()["data"][
            "evidence_ids"
        ]
        == demo["evidence_ids"]
    )


def test_stage2_e01_e02_e03_e04_e06_e22_recovery(lab, safety_lab):
    client, headers, _, _ = lab
    post, sample, _, clock, _ = safety_lab
    from functools import partial

    post = partial(post, target="resting_window_summary")
    clock[0] = clock[0].replace(hour=13, minute=10)
    # The reference observations were received before the current window.
    anchor = clock[0]
    weekdays = [i for i in range(1, 20) if (anchor - timedelta(days=i)).weekday() < 5][:7]
    for i, days in enumerate(reversed(weekdays)):
        clock[0] = anchor - timedelta(days=days)
        assert post(sample(-1, f"ref-{i}", hr=65 + i))["assessment"] is None
    clock[0] = anchor
    rows = [sample(-60 * (4 - i) - 1, f"now-{i}", hr=72) for i in range(5)]
    only = post(*rows)
    assert only["degradation_level"] == 2 and only["assessment"]["baseline_days"] == 7
    partial = post(sample(-1, "context", steps=0, spo2=98, sleep_hours=7))
    assert partial["degradation_level"] == 1
    complete = post(sample(-1, "aux", rmssd=35))
    assert complete["degradation_level"] == 0
    assert post(sample(-1, "weight", weight_kg=65))["assessment"] == complete["assessment"]
    assert (
        post(sample(0, "fail", hr={"value": None, "missing_reason": "off_wrist"}, rmssd=35))[
            "degradation_level"
        ]
        == 3
    )
    for i in range(1, 6):
        clock[0] = anchor + timedelta(minutes=i)
        recovered = post(sample(0, f"recovered-{i}", hr=71))
        assert (recovered["assessment"] is not None) == (i == 5)
    assert post(sample(0, "replacement", hr=71), device="replacement")["degradation_level"] == 3
    clock[0] += timedelta(minutes=15)
    read = client.get(API + "/wearables/assessment", headers=headers).json()["data"]
    assert read["degradation_level"] == 3 and read["assessment"] is None


def test_stage2_e05_e26_windows(lab, safety_lab):
    client, headers, _, _ = lab
    _, sample, _, _clock, _ = safety_lab

    def submit(target, rows):
        response = client.post(
            API + "/wearables/stream-window",
            headers=headers,
            json={"samples": rows, "target": target},
        )
        assert response.is_success, response.text
        return response.json()["data"]

    for target, metric in (("sleep_3d", "sleep_hours"), ("weight_14d", "weight_kg")):
        data = submit(target, [sample(-1, "one", **{metric: 7 if metric == "sleep_hours" else 65})])
        assert (
            data["covered_days"] == 1
            and data["degradation_level"] == 3
            and data["assessment"] is None
        )
    data = submit("sleep_3d", [sample(-86400 * i, f"night-{i}", sleep_hours=7 - i) for i in (2, 1)])
    assert data["degradation_level"] == 2 and data["assessment"] == {
        "mean_hours": 6,
        "covered_days": 3,
    }


def test_stage2_conflict_e08_and_expired_quality(safety_lab):
    post, sample, poll, _clock, _ = safety_lab
    result = post(sample(-1, "one", hr=70), sample(-1, "two", hr=155))
    assert result["conflict_status"] == "conflict_unresolved" and result["assessment"] is None
    assert result["safety_action"]["action"] == "remeasure_now" and poll()
    future = post(sample(1000, "bad", hr=250), sample(0, "good", hr=68))
    assert any(f["value"] == 68 for f in future["facts"])


def test_stage2_e22_flat_reference_and_unknown_quality(lab, safety_lab):
    _, sample, _, clock, _ = safety_lab
    client, headers, _, _ = lab
    now = clock[0].replace(hour=13, minute=10)
    clock[0] = now

    def send(rows):
        return client.post(
            API + "/wearables/stream-window", headers=headers, json={"samples": rows}
        ).json()["data"]

    days = [i for i in range(1, 20) if (now - timedelta(days=i)).weekday() < 5][:7]
    for i in days:
        send([sample(-86400 * i, f"flat-{i}", hr=70)])
    data = send([sample(-i * 60, f"recent-{i}", hr=72) for i in range(5)])
    assert "baseline_scale_unavailable" in data["reason_codes"] and data["assessment"] is None
    data = send([{"measured_at": now.isoformat(), "hr": 155, "source_event_id": "unknown"}])
    assert data["quality_flags"][0]["status"] == "quality_unknown" and data["safety_action"] is None


def test_stage2_invalid_revision_withdraws_popup(safety_lab):
    post, sample, poll, _, _ = safety_lab
    first = sample(-1, "one", spo2=87)
    assert post(first)["safety_action"]["action"] == "remeasure_now" and poll()
    revised = post({**first, "revision": 1, "spo2": 105})
    assert revised["facts"] == [] and revised["safety_action"] is None and poll() is None


def test_stage2_wf1_empty_state_and_report_coverage(lab, safety_lab):
    client, headers, _, _ = lab
    post, sample, _, clock, _ = safety_lab
    sid = client.post(API + "/sessions/", headers=headers, json={}).json()["data"]["id"]
    response = client.post(
        f"{API}/sessions/{sid}/messages", headers=headers, json={"content": "我的心率是多少？"}
    )
    assert "当前没有可引用的授权测量记录" in response.text
    post(sample(-1, "night", sleep_hours=7))
    end = clock[0].date()
    start = end - timedelta(days=2)
    response = client.post(
        API + "/reports", headers=headers, json={"period_start": str(start), "period_end": str(end)}
    )
    bio = response.json()["data"]["medical_data"]["biometrics"]
    assert (
        bio["requested_days"] == 3
        and bio["observed_sleep_days"] == 1
        and bio["avg_sleep_min"] is None
    )


def test_stage2_mixed_row_domains_and_read_expiry(lab, safety_lab):
    client, headers, _, sql = lab
    post, sample, _, clock, _ = safety_lab
    data = post(sample(-1, "real", rmssd=35), sample(-1, "sandbox", is_demo=True, hr=155))
    assert [f["metric"] for f in data["facts"]] == ["rmssd"] and data["safety_action"] is None
    assert sql.execute("select count(*) from health_facts").fetchone() == (1,)
    clock[0] += timedelta(minutes=15)
    data = client.get(API + "/wearables/assessment", headers=headers).json()["data"]
    assert data["degradation_level"] == 4 and data["quality_flags"][0]["status"] == "stale"
