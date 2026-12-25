"""契约 v1 就绪冒烟脚本（不依赖 B 精确契约）。

覆盖：
1. GET /users/me/profile 无记录返回空结构；
2. 发消息的 SSE response_meta 含 7 个默认字段；
3. close 响应含 archived / reason / degraded，旧字段 status / star_id 不变；
4. 重复 close 返回 already_closed 且新字段齐全；
5. GET /stars/{id} 的 StarOut 含 classic_note / care_note（当前为 null）。

用法（先执行 alembic upgrade head）：
    python scripts/smoke_contract_ready.py
"""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8041
BASE = f"http://127.0.0.1:{PORT}"

RESPONSE_META_DEFAULTS = {
    "expression": "calm",
    "action_card_id": None,
    "action_card_code": None,
    "safety_intercepted": False,
    "degraded": False,
    "error_code": None,
    "side_effects": [],
}


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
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


def register() -> dict:
    phone = f"131{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def create_session(headers: dict) -> str:
    resp = httpx.post(BASE + "/api/v1/sessions/", json={"source": "app"}, headers=headers)
    resp.raise_for_status()
    return resp.json()["data"]["id"]


def collect_sse(session_id: str, content: str, headers: dict) -> list[dict]:
    events: list[dict] = []
    event_name: str | None = None
    data_lines: list[str] = []
    with httpx.stream(
        "POST",
        f"{BASE}/api/v1/sessions/{session_id}/messages",
        json={"content": content},
        headers=headers,
        timeout=30,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if line == "":
                if event_name is not None:
                    payload = json.loads("".join(data_lines)) if data_lines else None
                    events.append({"event": event_name, "data": payload})
                event_name, data_lines = None, []
                continue
            if line.startswith("event:"):
                event_name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:"):].strip())
    if event_name is not None:
        payload = json.loads("".join(data_lines)) if data_lines else None
        events.append({"event": event_name, "data": payload})
    return events


def main() -> int:
    server = None
    try:
        server = start_server()
        log("PASS 服务启动")
        headers = register()
        log("PASS 注册用户")

        # 1. 空 profile
        resp = httpx.get(BASE + "/api/v1/users/me/profile", headers=headers)
        resp.raise_for_status()
        profile = resp.json()["data"]
        assert profile == {"portrait": None, "config_suggestions": [], "evidence": []}, profile
        log("PASS 空 profile 返回默认结构")

        # 2. response_meta 默认字段
        session_id = create_session(headers)
        events = collect_sse(session_id, "最近总是睡不好", headers)
        names = [event["event"] for event in events]
        assert names == ["message_start", "text_delta", "response_meta", "message_end"], names
        meta = events[2]["data"]
        for key, expected in RESPONSE_META_DEFAULTS.items():
            assert key in meta, f"response_meta 缺少 {key}：{meta}"
            assert meta[key] == expected, f"response_meta.{key} 默认值异常：{meta[key]!r}"
        log("PASS response_meta 含 7 个默认字段且 SSE 顺序不变")

        # 3. close 新字段
        resp = httpx.post(f"{BASE}/api/v1/sessions/{session_id}/close", headers=headers)
        resp.raise_for_status()
        closed = resp.json()["data"]
        assert closed["status"] == "closed", closed
        assert closed["star_id"], closed
        assert closed["archived"] is True, closed
        assert closed["reason"] is None, closed
        assert closed["degraded"] is False, closed
        star_id = closed["star_id"]
        log("PASS close 响应含 archived/reason/degraded，旧字段 status/star_id 不变")

        # 4. 重复 close
        resp = httpx.post(f"{BASE}/api/v1/sessions/{session_id}/close", headers=headers)
        resp.raise_for_status()
        again = resp.json()["data"]
        assert again["status"] == "already_closed", again
        assert again["archived"] is False, again
        assert again["reason"] is None, again
        assert again["degraded"] is False, again
        log("PASS 重复 close 返回 already_closed 且新字段齐全")

        # 5. StarOut 新字段
        resp = httpx.get(f"{BASE}/api/v1/stars/{star_id}", headers=headers)
        resp.raise_for_status()
        star = resp.json()["data"]
        assert "classic_note" in star, star
        assert "care_note" in star, star
        assert star["classic_note"] is None and star["care_note"] is None, star
        log("PASS StarOut 暴露 classic_note / care_note（当前为 null）")

        log("ALL CONTRACT READY SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
