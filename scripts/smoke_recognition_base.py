"""设备认主底库同步冒烟脚本。

覆盖：
1. PUT /users/me/samples 写入 / 非法 URL 422 / 显式 null 清空
2. GET /users/me/samples 读回
3. GET /devices/{device_id}/recognition-base：
   - 正确 X-Device-Key 返回绑定用户样本，无样本用户不返回
   - 错误 key 401；设备级密钥未配置时回退 DEVICE_SERVICE_KEY
   - 设备不存在 404

用法（先执行 alembic upgrade head）：
    python scripts/smoke_recognition_base.py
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
PORT = 8037
BASE = f"http://127.0.0.1:{PORT}"
PROVISION_KEY = "smoke-recognition-provision"
DEVICE_HW_ID = f"mock-recog-{int(time.time() * 1000) % 1000000:06d}"
FALLBACK_DEVICE_ID = f"mock-recog-fb-{int(time.time() * 1000) % 1000000:06d}"
DEVICE_KEY_ENV = "dev-device-key-change-me"


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["DEVICE_PROVISION_KEY"] = PROVISION_KEY
    env["DEVICE_SERVICE_KEY"] = DEVICE_KEY_ENV
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "false"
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


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    proc.terminate()
    try:
        proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()


def register() -> tuple[dict, str]:
    phone = f"131{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    data = resp.json()["data"]
    return {"Authorization": f"Bearer {data['token']}"}, data["user"]["id"]


def provision(device_id: str) -> str:
    resp = httpx.post(
        BASE + "/api/v1/devices/provision",
        json={"device_id": device_id},
        headers={"X-Provision-Key": PROVISION_KEY},
    )
    resp.raise_for_status()
    return resp.json()["data"]["pair_code"]


def bind(headers: dict, device_id: str) -> str | None:
    resp = httpx.post(
        BASE + "/api/v1/devices/bind",
        json={"device_id": device_id, "pair_code": provision(device_id)},
        headers=headers,
    )
    resp.raise_for_status()
    return resp.json()["data"].get("device_key")


def samples_url() -> str:
    return f"{BASE}/api/v1/users/me/samples"


def recognition_base(device_id: str, key: str | None) -> httpx.Response:
    headers = {"X-Device-Key": key} if key else {}
    return httpx.get(f"{BASE}/api/v1/devices/{device_id}/recognition-base", headers=headers)


def main() -> int:
    server = None
    try:
        server = start_server()
        log("PASS 服务启动")
        u1_headers, u1_id = register()
        u2_headers, u2_id = register()
        u3_headers, u3_id = register()

        device_key = bind(u1_headers, DEVICE_HW_ID)
        if not device_key or len(device_key) != 64:
            raise AssertionError(f"bind 未返回设备级 key：{device_key}")
        bind(u2_headers, DEVICE_HW_ID)
        bind(u3_headers, DEVICE_HW_ID)
        log("PASS 三个用户依次绑定同一设备（首个绑定换取设备级 key）")

        # 样本写入与 URL 校验
        resp = httpx.put(
            samples_url(),
            json={"face_image_url": "/static/face/u1.jpg", "voiceprint_url": "/static/voice/u1.wav"},
            headers=u1_headers,
        )
        resp.raise_for_status()
        if resp.json()["data"] != {
            "face_image_url": "/static/face/u1.jpg",
            "voiceprint_url": "/static/voice/u1.wav",
        }:
            raise AssertionError(f"PUT 样本返回异常：{resp.text}")
        log("PASS PUT 样本成功（/static/ URL）")

        resp = httpx.put(
            samples_url(), json={"voiceprint_url": "https://cdn.example.com/v2.wav"}, headers=u2_headers
        )
        resp.raise_for_status()
        log("PASS https URL 样本写入")

        for bad in ("ftp://x/y", "abc", "/" + "a" * 260):
            resp = httpx.put(samples_url(), json={"face_image_url": bad}, headers=u1_headers)
            if resp.status_code != 422:
                raise AssertionError(
                    f"非法 URL {bad[:20]} 应 422，实际 {resp.status_code} {resp.text}"
                )
        log("PASS 非法 URL（非 /static 与 http(s)、超长）-> 422")

        resp = httpx.get(samples_url(), headers=u1_headers)
        resp.raise_for_status()
        data = resp.json()["data"]
        if data["face_image_url"] != "/static/face/u1.jpg":
            raise AssertionError(f"GET 样本不一致：{data}")
        log("PASS GET /users/me/samples 读回一致")

        # 显式 null 清空
        resp = httpx.put(samples_url(), json={"face_image_url": None}, headers=u1_headers)
        resp.raise_for_status()
        data = resp.json()["data"]
        if data["face_image_url"] is not None or data["voiceprint_url"] != "/static/voice/u1.wav":
            raise AssertionError(f"null 清空异常：{data}")
        httpx.put(
            samples_url(), json={"face_image_url": "/static/face/u1-back.jpg"}, headers=u1_headers
        ).raise_for_status()
        log("PASS 显式 null 清空单个样本字段，另一字段保留")

        # recognition-base：正确 key
        resp = recognition_base(DEVICE_HW_ID, device_key)
        resp.raise_for_status()
        entries = {e["user_id"]: e for e in resp.json()["data"]}
        if set(entries) != {u1_id, u2_id}:
            raise AssertionError(f"底库用户集合异常：{entries}")
        if entries[u1_id]["face_image_url"] != "/static/face/u1-back.jpg":
            raise AssertionError(f"u1 样本缺失：{entries}")
        if entries[u2_id]["voiceprint_url"] != "https://cdn.example.com/v2.wav":
            raise AssertionError(f"u2 样本缺失：{entries}")
        log("PASS 正确设备 key 返回 2 个有样本的绑定用户，无样本用户被排除")

        # 错误 / 缺失 key
        resp = recognition_base(DEVICE_HW_ID, "wrong-key")
        if resp.status_code != 401:
            raise AssertionError(f"错误 key 应 401，实际 {resp.status_code}")
        resp = recognition_base(DEVICE_HW_ID, None)
        if resp.status_code != 401:
            raise AssertionError(f"缺失 key 应 401，实际 {resp.status_code}")
        log("PASS 错误/缺失 X-Device-Key -> 401")

        # 设备不存在
        resp = recognition_base("missing-device", device_key)
        if resp.status_code != 404:
            raise AssertionError(f"设备不存在应 404，实际 {resp.status_code}")
        log("PASS 设备不存在 -> 404")

        # 设备级密钥未配置：回退 DEVICE_SERVICE_KEY
        httpx.post(
            BASE + "/api/v1/devices/provision",
            json={"device_id": FALLBACK_DEVICE_ID},
            headers={"X-Provision-Key": PROVISION_KEY},
        ).raise_for_status()
        resp = recognition_base(FALLBACK_DEVICE_ID, DEVICE_KEY_ENV)
        resp.raise_for_status()
        if resp.json()["data"] != []:
            raise AssertionError(f"无绑定设备底库应为空：{resp.text}")
        resp = recognition_base(FALLBACK_DEVICE_ID, "not-the-service-key")
        if resp.status_code != 401:
            raise AssertionError(f"回退模式下错误 key 应 401，实际 {resp.status_code}")
        log("PASS 未配置设备级密钥时回退 DEVICE_SERVICE_KEY：正确 key 200，错误 key 401")

        log("ALL RECOGNITION BASE SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
