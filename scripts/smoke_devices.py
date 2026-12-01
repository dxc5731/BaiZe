"""设备体系闭环冒烟脚本。

覆盖：
1. provision：错误 X-Provision-Key -> 401，正确 -> 6 位配对码（10 分钟有效）
2. bind：配对码错误 / 过期 -> 400，设备不存在 -> 404，正确 -> 下发设备级 device_key
3. 配对码一次性使用（二次绑定 -> 400）
4. WSS：mock 用设备级 key 连接成功；错误 key 被拒
5. 设备详情：硬件 device_id、在线状态、绑定用户列表
6. 内部指令接口下行 command.display，mock 回 command_ack
7. 解绑 POST /devices/{device_id}/unbind，之后列表与在线查询均 404
8. mock 自带 provision -> bind -> 设备级 key 连接全流程

用法（先执行 alembic upgrade head）：
    python scripts/smoke_devices.py
"""

import asyncio
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8031
BASE = f"http://127.0.0.1:{PORT}"
WS = f"ws://127.0.0.1:{PORT}/api/v1/device/ws"
PROVISION_KEY = "smoke-provision-key"
DEVICE_HW_ID = f"smoke-desk-{int(time.time() * 1000) % 1000000:06d}"
DEVICE_KEY_ENV = "dev-device-key-change-me"


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["DEVICE_PROVISION_KEY"] = PROVISION_KEY
    env["DEVICE_SERVICE_KEY"] = DEVICE_KEY_ENV
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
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
    phone = f"136{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}, phone


def provision(device_id: str, key: str = PROVISION_KEY) -> httpx.Response:
    return httpx.post(
        BASE + "/api/v1/devices/provision",
        json={"device_id": device_id, "name": "冒烟桌搭"},
        headers={"X-Provision-Key": key},
    )


def bind(device_id: str, pair_code: str, headers: dict) -> httpx.Response:
    return httpx.post(
        BASE + "/api/v1/devices/bind",
        json={"device_id": device_id, "pair_code": pair_code, "name": "冒烟桌搭"},
        headers=headers,
    )


def wait_online(headers: dict, device_id: str, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = httpx.get(f"{BASE}/api/v1/devices/{device_id}/online", headers=headers)
        if resp.status_code == 200 and resp.json()["data"]["online"]:
            return True
        time.sleep(0.2)
    return False


def start_mock(*extra: str) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(ROOT / "scripts" / "mock_desk_device.py"),
            "--api-base",
            BASE,
            "--url",
            WS,
            "--provision-key",
            PROVISION_KEY,
            *extra,
        ],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )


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


async def _try_wrong_key(device_id: str, device_key: str) -> bool:
    """错误 key 应在握手阶段被拒；被拒返回 True。"""
    url = f"{WS}?device_id={quote(device_id)}&device_key={quote(device_key)}"
    try:
        async with websockets.connect(url) as ws:
            try:
                await asyncio.wait_for(ws.recv(), timeout=2)
            except Exception:
                pass
        return False
    except Exception:
        return True


def main() -> int:
    server = None
    mock = None
    try:
        server = start_server()
        log("PASS 服务启动")
        headers, phone = register_user()
        log(f"PASS 注册 App 用户 {phone}")

        # 1. provision 鉴权
        resp = provision(DEVICE_HW_ID, key="wrong-key")
        assert resp.status_code == 401, f"错误 provision key 应返回 401，实际 {resp.status_code}"
        log("PASS 错误 X-Provision-Key -> 401")

        resp = provision(DEVICE_HW_ID)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        pair_code = data["pair_code"]
        assert data["device_id"] == DEVICE_HW_ID
        assert len(pair_code) == 6 and pair_code.isdigit(), f"配对码不是 6 位数字：{pair_code}"
        assert data["expires_at"], "缺少 expires_at"
        log(f"PASS provision 返回 6 位配对码 {pair_code} 与 expires_at")

        # 2. bind 错误 / 不存在
        resp = bind(DEVICE_HW_ID, "000000", headers)
        assert resp.status_code == 400, f"错误配对码应返回 400，实际 {resp.status_code} {resp.text}"
        log("PASS 错误配对码 -> 400")

        resp = bind("not-provisioned-device", "123456", headers)
        assert resp.status_code == 404, f"未配对设备应返回 404，实际 {resp.status_code}"
        log("PASS 设备不存在 -> 404")

        # 3. 过期配对码
        expired_id = f"{DEVICE_HW_ID}-expired"
        resp = provision(expired_id)
        assert resp.status_code == 200, resp.text
        expired_code = resp.json()["data"]["pair_code"]
        with sqlite3.connect(BACKEND / "baize.db") as conn:
            conn.execute(
                "UPDATE devices SET pair_code_expires_at = ? WHERE device_id = ?",
                ("2000-01-01 00:00:00.000000", expired_id),
            )
            conn.commit()
        resp = bind(expired_id, expired_code, headers)
        assert resp.status_code == 400, f"过期配对码应返回 400，实际 {resp.status_code} {resp.text}"
        log("PASS 过期配对码 -> 400")

        # 4. 正确绑定，换取设备级 key
        resp = bind(DEVICE_HW_ID, pair_code, headers)
        assert resp.status_code == 200, resp.text
        bind_data = resp.json()["data"]
        device_key = bind_data.get("device_key")
        assert bind_data["already_bound"] is False
        assert device_key and len(device_key) == 64, f"device_key 异常：{device_key}"
        log("PASS bind 成功并一次性返回 64 位设备级 device_key")

        headers2, _ = register_user()
        resp = bind(DEVICE_HW_ID, pair_code, headers2)
        assert resp.status_code == 400, f"配对码应一次性使用，实际 {resp.status_code}"
        log("PASS 配对码一次性使用（二次绑定 -> 400）")

        # 5. mock 用设备级 key 连接
        mock = start_mock("--device-id", DEVICE_HW_ID, "--device-key", device_key, "--duration", "60")
        if not wait_online(headers, DEVICE_HW_ID):
            raise AssertionError("mock 使用设备级 key 未能上线")
        log("PASS mock 使用设备级 device_key 连接 WSS 并上线")

        # 6. 设备详情
        resp = httpx.get(f"{BASE}/api/v1/devices/{DEVICE_HW_ID}", headers=headers)
        assert resp.status_code == 200, resp.text
        detail = resp.json()["data"]
        assert detail["device"]["device_id"] == DEVICE_HW_ID
        assert detail["online"] is True, f"详情在线状态异常：{detail}"
        assert any(u["phone"] == phone for u in detail["bound_users"]), f"绑定用户列表异常：{detail}"
        log("PASS 设备详情返回硬件 device_id / 在线状态 / 绑定用户列表")

        # 7. 下行指令 + ACK
        resp = httpx.post(
            f"{BASE}/api/v1/device-commands/{DEVICE_HW_ID}",
            json={"type": "command.display", "payload": {"state": "smoke", "text": "设备闭环冒烟"}},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        command = resp.json()["data"]
        assert command["sent"] is True and command["command_id"], f"下发失败：{command}"
        log("PASS 内部指令接口下发 command.display")

        mock_output = stop_process(mock)
        mock = None
        if "设备闭环冒烟" not in mock_output or "command_ack" not in mock_output:
            raise AssertionError(f"mock 未收到指令或未回 ACK：\n{mock_output}")
        log("PASS mock 收到 command.display 并回 command_ack")

        # 8. 错误 key 被拒
        if not asyncio.run(_try_wrong_key(DEVICE_HW_ID, "wrong-device-key")):
            raise AssertionError("错误设备 key 未被拒绝")
        log("PASS 错误设备 key 连接被拒")

        # 9. 解绑
        resp = httpx.post(f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/unbind", headers=headers)
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["status"] == "unbound"
        listed = httpx.get(BASE + "/api/v1/devices", headers=headers).json()["data"]
        assert all(d["device_id"] != DEVICE_HW_ID for d in listed), f"解绑后仍在列表：{listed}"
        resp = httpx.get(f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/online", headers=headers)
        assert resp.status_code == 404, f"解绑后在线查询应 404，实际 {resp.status_code}"
        log("PASS 解绑成功，列表与在线查询均不再可见")

        # 10. mock 自带 provision -> bind -> key 连接
        auto = start_mock("--device-id", f"{DEVICE_HW_ID}-auto", "--duration", "6")
        try:
            auto_output, _ = auto.communicate(timeout=40)
        except subprocess.TimeoutExpired:
            auto.kill()
            auto_output, _ = auto.communicate()
        if auto.returncode != 0:
            raise AssertionError(f"mock 自动配对进程退出码 {auto.returncode}：\n{auto_output}")
        if "设备级 device_key" not in auto_output or "command_ack" not in auto_output:
            raise AssertionError(f"mock 自动配对流程失败：\n{auto_output}")
        log("PASS mock 自动 provision -> bind -> 设备级 key 连接")

        log("ALL DEVICE SMOKE PASSED")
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
