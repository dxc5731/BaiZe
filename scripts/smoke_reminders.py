"""提醒系统最小闭环冒烟脚本。

覆盖：
1. provision -> bind，拿到设备级 device_key
2. 用硬件 device_id 创建提醒；GET / reminders 返回硬件 device_id（数据库仍是 devices.id UUID）
3. 到期提醒由调度器下发 command.display，mock 收到并 ACK，状态 -> sent
4. 未绑定设备 / 不存在设备创建提醒 -> 404
5. PATCH 改时间/文案；PATCH /status 仅允许 cancelled；/cancel 取消
6. 调度器开关关闭时不启动、免打扰跨午夜判断

用法（先执行 alembic upgrade head）：
    python scripts/smoke_reminders.py
"""

import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8030
BASE = f"http://127.0.0.1:{PORT}"
WS = f"ws://127.0.0.1:{PORT}/api/v1/device/ws"
PROVISION_KEY = "smoke-reminder-provision"
DEVICE_HW_ID = f"mock-reminder-{int(time.time() * 1000) % 1000000:06d}"


def log(message: str) -> None:
    print(message, flush=True)


def server_env(**extra: str) -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["REMINDER_SCAN_INTERVAL_SECONDS"] = "1"
    env["DEVICE_PROVISION_KEY"] = PROVISION_KEY
    env["DEVICE_SERVICE_KEY"] = "dev-device-key-change-me"
    env.update(extra)
    return env


def start_server() -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(BACKEND),
        env=server_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    for _ in range(60):
        try:
            if httpx.get(BASE + "/health", timeout=1).status_code == 200:
                return proc
        except Exception:
            pass
        time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("服务未能在预期时间内启动")


def register_user() -> tuple[dict, str]:
    phone = f"137{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}, phone


def provision_and_bind(headers: dict) -> str:
    resp = httpx.post(
        BASE + "/api/v1/devices/provision",
        json={"device_id": DEVICE_HW_ID, "name": "提醒冒烟桌搭"},
        headers={"X-Provision-Key": PROVISION_KEY},
    )
    resp.raise_for_status()
    pair_code = resp.json()["data"]["pair_code"]

    resp = httpx.post(
        BASE + "/api/v1/devices/bind",
        json={"device_id": DEVICE_HW_ID, "pair_code": pair_code},
        headers=headers,
    )
    resp.raise_for_status()
    device_key = resp.json()["data"].get("device_key")
    if not device_key:
        raise AssertionError("bind 未返回设备级 device_key")
    log("PASS provision -> bind，获取设备级 device_key")
    return device_key


def start_mock(device_key: str) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(ROOT / "scripts" / "mock_desk_device.py"),
            "--url",
            WS,
            "--device-id",
            DEVICE_HW_ID,
            "--device-key",
            device_key,
            "--duration",
            "180",
        ],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )


def wait_online(headers: dict, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = httpx.get(f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/online", headers=headers)
        if resp.status_code == 200 and resp.json()["data"]["online"]:
            return True
        time.sleep(0.2)
    return False


def stop_process(proc: subprocess.Popen | None) -> str:
    if proc is None:
        return ""
    proc.terminate()
    try:
        output, _ = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        output, _ = proc.communicate()
    return output or ""


def check_scheduler_disabled() -> None:
    code = (
        "from app.services.reminder_scheduler import start_reminder_scheduler;"
        "assert start_reminder_scheduler() is None;"
        "print('disabled scheduler not started')"
    )
    env = server_env(REMINDER_SCHEDULER_ENABLED="false")
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(BACKEND), env=env, capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise AssertionError(f"关闭开关后调度器仍启动：{result.stdout} {result.stderr}")
    log("PASS reminder_scheduler_enabled=false 时调度器未启动")


def check_dnd_helper() -> None:
    code = (
        "from datetime import datetime;"
        "from app.services.reminder_scheduler import in_dnd;"
        "assert in_dnd(datetime(2026,1,1,23,0), '22:00', '08:00');"
        "assert in_dnd(datetime(2026,1,1,7,0), '22:00', '08:00');"
        "assert not in_dnd(datetime(2026,1,1,12,0), '22:00', '08:00');"
        "print('dnd ok')"
    )
    env = server_env()
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(BACKEND), env=env, capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise AssertionError(f"免打扰跨午夜判断失败：{result.stdout} {result.stderr}")
    log("PASS 免打扰跨午夜判断")


def assert_stored_uuid(reminder_id: str) -> None:
    """数据库 Reminder.device_id 必须是 devices.id(UUID)，而不是硬件 device_id。"""
    with sqlite3.connect(BACKEND / "baize.db") as conn:
        stored = conn.execute(
            "SELECT device_id FROM reminders WHERE id = ?", (reminder_id,)
        ).fetchone()
        device_pk = conn.execute(
            "SELECT id FROM devices WHERE device_id = ?", (DEVICE_HW_ID,)
        ).fetchone()
    if stored is None or device_pk is None:
        raise AssertionError("数据库中未找到提醒或设备记录")
    if stored[0] != device_pk[0]:
        raise AssertionError(f"Reminder.device_id 未存 devices.id：{stored[0]} vs {device_pk[0]}")
    if stored[0] == DEVICE_HW_ID:
        raise AssertionError("Reminder.device_id 不应存硬件 device_id")
    log("PASS 数据库 Reminder.device_id 为 devices.id(UUID)")


def create_reminder(headers: dict, trigger_time: str, text: str) -> httpx.Response:
    return httpx.post(
        f"{BASE}/api/v1/reminders",
        json={
            "type": "strong",
            "trigger_time": trigger_time,
            "text": text,
            "device_id": DEVICE_HW_ID,
        },
        headers=headers,
    )


def main() -> int:
    check_scheduler_disabled()
    check_dnd_helper()

    server = None
    mock = None
    try:
        server = start_server()
        log("PASS 服务启动（调度器间隔 1s）")
        headers, _ = register_user()
        device_key = provision_and_bind(headers)

        mock = start_mock(device_key)
        if not wait_online(headers):
            raise AssertionError("mock 设备未上线")
        log("PASS mock 使用设备级 key 上线")

        # 未绑定 / 不存在设备 -> 404
        headers2, _ = register_user()
        resp = create_reminder(headers2, datetime.now(timezone.utc).isoformat(), "未绑定")
        if resp.status_code != 404:
            raise AssertionError(f"未绑定设备应 404，实际 {resp.status_code} {resp.text}")
        resp = httpx.post(
            f"{BASE}/api/v1/reminders",
            json={
                "type": "strong",
                "trigger_time": datetime.now(timezone.utc).isoformat(),
                "text": "不存在设备",
                "device_id": "missing-device-xyz",
            },
            headers=headers,
        )
        if resp.status_code != 404:
            raise AssertionError(f"不存在设备应 404，实际 {resp.status_code} {resp.text}")
        log("PASS 未绑定 / 不存在设备创建提醒 -> 404")

        # 到期提醒
        due = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
        resp = create_reminder(headers, due, "该泡脚啦")
        resp.raise_for_status()
        created = resp.json()["data"]
        reminder_id = created["id"]
        if created["device_id"] != DEVICE_HW_ID:
            raise AssertionError(f"创建返回 device_id 不是硬件 id：{created}")
        log("PASS 用硬件 device_id 创建提醒，返回值亦为硬件 device_id")
        assert_stored_uuid(reminder_id)

        deadline = time.time() + 15
        sent_item = None
        while time.time() < deadline:
            data = httpx.get(f"{BASE}/api/v1/reminders", params={"status": "sent"}, headers=headers).json()["data"]
            sent_item = next((item for item in data if item["id"] == reminder_id), None)
            if sent_item is not None:
                break
            time.sleep(0.3)
        if sent_item is None:
            raise AssertionError("到期提醒未被调度下发")
        if sent_item["device_id"] != DEVICE_HW_ID:
            raise AssertionError(f"GET /reminders 返回的 device_id 不是硬件 id：{sent_item}")
        log("PASS 到期提醒状态 -> sent，GET /reminders 返回硬件 device_id")

        mock_output = stop_process(mock)
        mock = None
        if '"state": "reminder"' not in mock_output or "该泡脚啦" not in mock_output:
            raise AssertionError(f"mock 未收到提醒指令：\n{mock_output}")
        if "command_ack" not in mock_output:
            raise AssertionError(f"mock 未回 ACK：\n{mock_output}")
        log("PASS mock 收到 command.display 并回 command_ack")

        # PATCH 改时间/文案
        future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        resp = create_reminder(headers, future, "原本文案")
        resp.raise_for_status()
        future_id = resp.json()["data"]["id"]

        resp = httpx.patch(
            f"{BASE}/api/v1/reminders/{future_id}",
            json={"trigger_time": "2026-12-01T10:30:00+08:00", "text": "改期后的文案"},
            headers=headers,
        )
        resp.raise_for_status()
        updated = resp.json()["data"]
        if updated["text"] != "改期后的文案" or updated["device_id"] != DEVICE_HW_ID:
            raise AssertionError(f"PATCH 返回异常：{updated}")
        log("PASS PATCH 修改时间与文案，返回硬件 device_id")

        # PATCH /status 仅允许 cancelled
        resp = httpx.patch(
            f"{BASE}/api/v1/reminders/{future_id}/status",
            json={"status": "sent"},
            headers=headers,
        )
        if resp.status_code != 400:
            raise AssertionError(f"PATCH status=sent 应 400，实际 {resp.status_code} {resp.text}")
        log("PASS PATCH /status 非 cancelled -> 400")

        resp = httpx.patch(
            f"{BASE}/api/v1/reminders/{future_id}/status",
            json={"status": "cancelled"},
            headers=headers,
        )
        resp.raise_for_status()
        if resp.json()["data"]["status"] != "cancelled":
            raise AssertionError(f"PATCH status=cancelled 异常：{resp.text}")
        log("PASS PATCH /status cancelled -> 已取消")

        # /cancel 路径
        resp = create_reminder(
            headers, (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(), "待取消"
        )
        resp.raise_for_status()
        cancel_id = resp.json()["data"]["id"]
        resp = httpx.post(f"{BASE}/api/v1/reminders/{cancel_id}/cancel", headers=headers)
        resp.raise_for_status()
        if resp.json()["data"]["status"] != "cancelled":
            raise AssertionError(f"取消返回异常：{resp.text}")
        cancelled = httpx.get(f"{BASE}/api/v1/reminders", params={"status": "cancelled"}, headers=headers).json()["data"]
        match = next((item for item in cancelled if item["id"] == cancel_id), None)
        if match is None or match["device_id"] != DEVICE_HW_ID:
            raise AssertionError(f"取消列表异常：{cancelled}")
        log("PASS /cancel 取消提醒，列表返回硬件 device_id")

        log("ALL REMINDER SMOKE PASSED")
        return 0
    finally:
        mock_output = stop_process(mock)
        if mock_output:
            log("----- mock output -----")
            log(mock_output)
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
