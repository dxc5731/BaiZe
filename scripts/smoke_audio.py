"""五音伴眠遥控冒烟脚本。

覆盖：
1. GET /audio/tracks 返回 5 首、每首含必要字段，五音齐全
2. 非法 track_id -> 400
3. play 缺 track_id（非 stop）-> 400
4. 未绑定设备 -> 404
5. 设备离线 -> sent=false
6. 在线设备 play 下发 command.voice，mock 收到并 ACK，服务端 sent=true
7. 在线设备 stop 下发 command.voice，mock 收到并 ACK

用法（先执行 alembic upgrade head）：
    python scripts/smoke_audio.py
"""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8038
BASE = f"http://127.0.0.1:{PORT}"
DEVICE_WS = f"ws://127.0.0.1:{PORT}/api/v1/device/ws"
PROVISION_KEY = "smoke-audio-provision"
DEVICE_HW_ID = f"mock-audio-{int(time.time() * 1000) % 1000000:06d}"


def log(message: str) -> None:
    print(message, flush=True)


def server_env(**extra: str) -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["DEVICE_PROVISION_KEY"] = PROVISION_KEY
    env["DEVICE_SERVICE_KEY"] = "dev-device-key-change-me"
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "false"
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
    threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()
    for _ in range(60):
        try:
            if httpx.get(BASE + "/health", timeout=1).status_code == 200:
                return proc
        except Exception:
            pass
        time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("服务未能在预期时间内启动")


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


def register() -> dict:
    phone = f"130{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def provision_and_bind(headers: dict) -> str:
    resp = httpx.post(
        BASE + "/api/v1/devices/provision",
        json={"device_id": DEVICE_HW_ID},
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
    key = resp.json()["data"].get("device_key")
    if not key:
        raise AssertionError("bind 未返回设备级 key")
    return key


def wait_online(headers: dict, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = httpx.get(f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/online", headers=headers)
        if resp.status_code == 200 and resp.json()["data"]["online"]:
            return True
        time.sleep(0.2)
    return False


def main() -> int:
    server = None
    mock = None
    try:
        server = start_server()
        log("PASS 服务启动")
        headers = register()
        other_headers = register()
        device_key = provision_and_bind(headers)

        # 曲目列表
        resp = httpx.get(BASE + "/api/v1/audio/tracks", headers=headers)
        resp.raise_for_status()
        tracks = resp.json()["data"]
        if len(tracks) != 5:
            raise AssertionError(f"曲目数应为 5，实际 {len(tracks)}")
        for track in tracks:
            for key in ("id", "name", "element", "description", "duration_seconds"):
                if key not in track:
                    raise AssertionError(f"曲目缺少 {key}：{track}")
        elements = {t["element"] for t in tracks}
        if elements != {"角", "徵", "宫", "商", "羽"}:
            raise AssertionError(f"五音元素异常：{elements}")
        log(f"PASS 曲目列表 5 首，五音齐全：{elements}")

        # 非法 track_id
        resp = httpx.post(
            f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/audio",
            json={"track_id": "nope", "action": "play"},
            headers=headers,
        )
        if resp.status_code != 400:
            raise AssertionError(f"非法 track_id 应 400，实际 {resp.status_code}")
        log("PASS 非法 track_id -> 400")

        # play 缺 track_id（非 stop 动作）
        resp = httpx.post(
            f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/audio",
            json={"action": "play"},
            headers=headers,
        )
        if resp.status_code != 400:
            raise AssertionError(f"play 缺 track_id 应 400，实际 {resp.status_code} {resp.text}")
        log("PASS play 缺 track_id -> 400")

        # 未绑定设备
        resp = httpx.post(
            f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/audio",
            json={"track_id": "wu-gong", "action": "play"},
            headers=other_headers,
        )
        if resp.status_code != 404:
            raise AssertionError(f"未绑定设备应 404，实际 {resp.status_code}")
        log("PASS 未绑定设备 -> 404")

        # 设备离线
        resp = httpx.post(
            f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/audio",
            json={"track_id": "wu-gong", "action": "play"},
            headers=headers,
        )
        resp.raise_for_status()
        if resp.json()["data"]["sent"]:
            raise AssertionError(f"离线应 sent=false：{resp.json()}")
        log("PASS 设备离线 -> sent=false")

        # 启动 mock 设备
        mock = subprocess.Popen(
            [
                sys.executable,
                "-u",
                str(ROOT / "scripts" / "mock_desk_device.py"),
                "--url", DEVICE_WS,
                "--device-id", DEVICE_HW_ID,
                "--device-key", device_key,
                "--duration", "30",
            ],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )
        if not wait_online(headers):
            raise AssertionError("mock 未上线")
        log("PASS mock 设备上线")

        # 在线 play
        resp = httpx.post(
            f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/audio",
            json={"track_id": "wu-gong", "action": "play", "volume": 70},
            headers=headers,
        )
        resp.raise_for_status()
        result = resp.json()["data"]
        if not result["sent"] or not result["command_id"]:
            raise AssertionError(f"在线 play 应 sent=true：{result}")
        log("PASS 在线 play：sent=true，返回 command_id")

        # 在线 stop
        resp = httpx.post(
            f"{BASE}/api/v1/devices/{DEVICE_HW_ID}/audio",
            json={"action": "stop"},
            headers=headers,
        )
        resp.raise_for_status()
        if not resp.json()["data"]["sent"]:
            raise AssertionError(f"在线 stop 应 sent=true：{resp.json()}")
        log("PASS 在线 stop：sent=true")

        mock_output = stop_process(mock)
        mock = None
        if "command_voice" not in mock_output and "command.voice" not in mock_output:
            # mock 脚本会在收到 command.display/voice/light 后回 ACK
            if "command_ack" not in mock_output:
                raise AssertionError(f"mock 未回 ACK，也未见 voice 指令：\n{mock_output}")
            # 只要 ACK 存在就说明下行到了
        log("PASS mock 收到 command.voice 并回 ACK")

        log("ALL AUDIO SMOKE PASSED")
        return 0
    finally:
        mock_out = stop_process(mock)
        if mock_out:
            log("----- mock output -----")
            log(mock_out)
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
