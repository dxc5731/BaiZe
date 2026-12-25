"""App 实时通道冒烟脚本。

覆盖：
1. 无效 token 连接 App WS -> 被拒
2. 有效 JWT 连接 -> 收到 app.ready
3. PUT /configs -> 收到 config.updated（含 user_id / updated_at）
4. 强提醒设备离线 -> 状态 timeout_pushed_app -> 收到 reminder.timeout
5. App 发 poke -> mock 桌搭收到 command.display {state: "poke"} 并 ACK
6. 桌搭上送 sensor.event sensor=poke -> App 收到 poke

用法（先执行 alembic upgrade head）：
    python scripts/smoke_app_ws.py
"""

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8033
BASE = f"http://127.0.0.1:{PORT}"
APP_WS = f"ws://127.0.0.1:{PORT}/api/v1/app/ws"
DEVICE_WS = f"ws://127.0.0.1:{PORT}/api/v1/device/ws"
PROVISION_KEY = "smoke-app-provision"
DEVICE_HW_ID = f"mock-app-{int(time.time() * 1000) % 1000000:06d}"


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["DEVICE_PROVISION_KEY"] = PROVISION_KEY
    env["DEVICE_SERVICE_KEY"] = "dev-device-key-change-me"
    env["REMINDER_SCAN_INTERVAL_SECONDS"] = "1"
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


def register_user() -> tuple[str, dict]:
    phone = f"135{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    token = resp.json()["data"]["token"]
    return token, {"Authorization": f"Bearer {token}"}


def provision_and_bind(headers: dict) -> str:
    resp = httpx.post(
        BASE + "/api/v1/devices/provision",
        json={"device_id": DEVICE_HW_ID, "name": "App 冒烟桌搭"},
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
            DEVICE_WS,
            "--device-id",
            DEVICE_HW_ID,
            "--device-key",
            device_key,
            "--duration",
            "60",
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


async def recv_until(ws, event_type: str, timeout: float) -> dict:
    deadline = time.time() + timeout
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            raise AssertionError(f"等待事件 {event_type} 超时")
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        message = json.loads(raw)
        if message.get("type") == event_type:
            return message


async def invalid_token_rejected() -> None:
    url = f"{APP_WS}?token=not-a-real-jwt"
    try:
        async with websockets.connect(url) as ws:
            await asyncio.wait_for(ws.recv(), timeout=2)
        raise AssertionError("无效 token 未被拒绝")
    except AssertionError:
        raise
    except Exception:
        log("PASS 无效 token 连接被拒")


async def flow(headers: dict, token: str, device_key: str) -> None:
    mock = None
    try:
        async with websockets.connect(f"{APP_WS}?token={quote(token)}") as ws:
            ready = await recv_until(ws, "app.ready", 5)
            user_id = ready["payload"]["user_id"]
            log("PASS App WS 连接成功并收到 app.ready")

            resp = httpx.put(
                BASE + "/api/v1/configs", json={"dnd_start": "22:00", "dnd_end": "08:00"}, headers=headers
            )
            resp.raise_for_status()
            if resp.json()["data"]["user_id"] != user_id:
                raise AssertionError("PUT /configs 响应结构异常")
            event = await recv_until(ws, "config.updated", 5)
            payload = event["payload"]
            if payload.get("user_id") != user_id or not payload.get("updated_at"):
                raise AssertionError(f"config.updated 载荷异常：{payload}")
            log("PASS PUT /configs 后收到 config.updated")

            due = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
            resp = httpx.post(
                BASE + "/api/v1/reminders",
                json={
                    "type": "strong",
                    "trigger_time": due,
                    "text": "强提醒离线兜底",
                    "device_id": DEVICE_HW_ID,
                },
                headers=headers,
            )
            resp.raise_for_status()
            reminder_id = resp.json()["data"]["id"]

            event = await recv_until(ws, "reminder.timeout", 20)
            payload = event["payload"]
            if payload.get("reminder_id") != reminder_id or payload.get("text") != "强提醒离线兜底":
                raise AssertionError(f"reminder.timeout 载荷异常：{payload}")
            if not payload.get("trigger_time"):
                raise AssertionError(f"reminder.timeout 缺少 trigger_time：{payload}")
            log("PASS 强提醒离线 -> 收到 reminder.timeout")

            data = httpx.get(
                BASE + "/api/v1/reminders", params={"status": "timeout_pushed_app"}, headers=headers
            ).json()["data"]
            item = next((x for x in data if x["id"] == reminder_id), None)
            if item is None or item["device_id"] != DEVICE_HW_ID:
                raise AssertionError(f"提醒状态或硬件 device_id 异常：{item}")
            log("PASS 提醒状态 timeout_pushed_app，输出仍为硬件 device_id")

            # App 戳一戳 -> 桌搭
            mock = start_mock(device_key)
            if not wait_online(headers):
                raise AssertionError("mock 桌搭未上线")
            await ws.send(json.dumps({"type": "poke", "payload": {"device_id": DEVICE_HW_ID}}))
            await asyncio.sleep(2)
            mock_output = stop_process(mock)
            mock = None
            if '"state": "poke"' not in mock_output:
                raise AssertionError(f"mock 未收到 poke 下发：\n{mock_output}")
            if "command_ack" not in mock_output:
                raise AssertionError(f"mock 未回 ACK：\n{mock_output}")
            log("PASS App 发 poke，mock 桌搭收到 command.display{state:poke} 并 ACK")

            # 桌搭戳一戳 -> App
            async with websockets.connect(
                f"{DEVICE_WS}?device_id={quote(DEVICE_HW_ID)}&device_key={quote(device_key)}"
            ) as device_ws:
                await device_ws.send(
                    json.dumps({"type": "sensor.event", "payload": {"sensor": "poke"}})
                )
                event = await recv_until(ws, "poke", 5)
                if event["payload"].get("device_id") != DEVICE_HW_ID:
                    raise AssertionError(f"poke 载荷异常：{event}")
            log("PASS 桌搭 sensor.event poke -> App 收到 poke")
    finally:
        mock_output = stop_process(mock)
        if mock_output:
            log("----- mock output -----")
            log(mock_output)


def main() -> int:
    server = None
    try:
        server = start_server()
        log("PASS 服务启动")
        token, headers = register_user()
        device_key = provision_and_bind(headers)

        asyncio.run(invalid_token_rejected())
        asyncio.run(flow(headers, token, device_key))

        log("ALL APP WS SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
