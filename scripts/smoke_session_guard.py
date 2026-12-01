"""硬件孤儿会话巡检 + 时间兼容冒烟脚本。

覆盖：
1. time_utils：sqlite -> naive UTC，postgresql -> aware UTC
2. 13 分钟前的 device 会话被闭合（closed_at 写入）
3. 30 分钟前的 app 会话不受影响
4. 5 分钟前的 device 会话未超时，保持 active_draft
5. SESSION_GUARD_ENABLED=false 时不启动巡检

用法（先执行 alembic upgrade head）：
    python scripts/smoke_session_guard.py
"""

import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DB_PATH = BACKEND / "baize.db"
PORT = 8035
BASE = f"http://127.0.0.1:{PORT}"


def log(message: str) -> None:
    print(message, flush=True)


def server_env(**extra: str) -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "true"
    env["SESSION_GUARD_INTERVAL_SECONDS"] = "1"
    env["DEVICE_SESSION_TIMEOUT_MINUTES"] = "12"
    env.update(extra)
    return env


def run_python(code: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def check_time_utils() -> None:
    code = (
        "from datetime import datetime, timedelta, timezone;"
        "from app.core.time_utils import to_db_datetime;"
        "naive = datetime(2026, 1, 1, 8, 30);"
        "s = to_db_datetime(naive, 'sqlite');"
        "assert s.tzinfo is None, s;"
        "p = to_db_datetime(naive, 'postgresql');"
        "assert p.tzinfo is not None and p.utcoffset().total_seconds() == 0, p;"
        "aware = datetime(2026, 1, 1, 16, 30, tzinfo=timezone(timedelta(hours=8)));"
        "assert to_db_datetime(aware, 'postgresql').hour == 8;"
        "assert to_db_datetime(aware, 'sqlite').hour == 8 and to_db_datetime(aware, 'sqlite').tzinfo is None;"
        "print('time_utils ok')"
    )
    result = run_python(code, server_env())
    if result.returncode != 0:
        raise AssertionError(f"time_utils 校验失败：{result.stdout} {result.stderr}")
    log("PASS time_utils：sqlite -> naive UTC，postgresql -> aware UTC")


def check_guard_disabled() -> None:
    code = (
        "from app.services.session_guard import start_session_guard;"
        "assert start_session_guard() is None;"
        "print('guard disabled')"
    )
    result = run_python(code, server_env(SESSION_GUARD_ENABLED="false"))
    if result.returncode != 0:
        raise AssertionError(f"关闭开关后巡检仍启动：{result.stdout} {result.stderr}")
    log("PASS SESSION_GUARD_ENABLED=false 时巡检未启动")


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
    phone = f"133{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def create_session(headers: dict, source: str) -> str:
    resp = httpx.post(BASE + "/api/v1/sessions/", json={"source": source}, headers=headers)
    resp.raise_for_status()
    return resp.json()["data"]["id"]


def backdate(session_id: str, minutes: int) -> None:
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S.%f")
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
        conn.commit()
    finally:
        conn.close()


def session_state(session_id: str) -> tuple[str | None, str | None]:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        row = conn.execute(
            "SELECT status, closed_at FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
    finally:
        conn.close()
    return (row[0], row[1]) if row else (None, None)


def wait_closed(session_id: str, timeout: float = 15.0) -> tuple[str | None, str | None]:
    deadline = time.time() + timeout
    state = session_state(session_id)
    while time.time() < deadline:
        state = session_state(session_id)
        if state[0] == "closed":
            return state
        time.sleep(0.3)
    return state


def main() -> int:
    check_time_utils()
    check_guard_disabled()

    server = None
    try:
        server = start_server()
        log("PASS 服务启动（巡检间隔 1s，超时 12 分钟）")

        device_headers = register()
        app_headers = register()
        recent_headers = register()
        device_session = create_session(device_headers, "device")
        app_session = create_session(app_headers, "app")
        recent_session = create_session(recent_headers, "device")

        backdate(device_session, 13)
        backdate(app_session, 30)
        backdate(recent_session, 5)
        log("PASS 创建 device(13min) / app(30min) / device(5min) 三个会话")

        state = wait_closed(device_session)
        if state[0] != "closed" or state[1] is None:
            raise AssertionError(f"13 分钟前的 device 会话未被闭合：{state}")
        log("PASS 13 分钟前的 device 会话被闭合且写入 closed_at")

        time.sleep(2.5)
        app_state = session_state(app_session)
        if app_state[0] != "active_draft":
            raise AssertionError(f"app 会话不应被巡检影响：{app_state}")
        recent_state = session_state(recent_session)
        if recent_state[0] != "active_draft":
            raise AssertionError(f"5 分钟前的 device 会话不应被闭合：{recent_state}")
        log("PASS app 会话与未超时 device 会话保持 active_draft")

        current = httpx.get(BASE + "/api/v1/sessions/current", headers=device_headers)
        current.raise_for_status()
        if current.json()["data"] is not None:
            raise AssertionError(f"闭合后 current 应为空：{current.text}")
        log("PASS 闭合后 GET /sessions/current 为空")

        log("ALL SESSION GUARD SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
