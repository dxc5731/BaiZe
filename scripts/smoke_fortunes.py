"""每日灵签按日缓存冒烟脚本。

覆盖：
1. pick_sign 单测：同人同日确定性、跨日期/跨用户结果分布
2. 同一用户同一天两次 GET /fortunes/today 返回同一支签，数据库仅一行
3. 响应结构 {date, sign_no, sign_title, sign_poem, yi, ji, detail, source}
4. 并发请求（10 连发）不产生重复行，全部返回同一支签

用法（先执行 alembic upgrade head）：
    python scripts/smoke_fortunes.py
"""

import os
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PORT = 8036
BASE = f"http://127.0.0.1:{PORT}"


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


def check_pick_sign() -> None:
    code = (
        "from datetime import date, timedelta;"
        "from app.api.v1.fortunes import pick_sign, SIGN_LIBRARY;"
        "assert len(SIGN_LIBRARY) >= 8, len(SIGN_LIBRARY);"
        "d = date(2026, 12, 1);"
        "assert pick_sign('user-a', d) == pick_sign('user-a', d);"
        "dates = {pick_sign('user-a', d + timedelta(days=k))['sign_no'] for k in range(8)};"
        "assert len(dates) > 1, dates;"
        "cross = {pick_sign(f'user-{i}', d)['sign_no'] for i in range(8)};"
        "assert len(cross) > 1, cross;"
        "print('pick_sign ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        env=server_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        raise AssertionError(f"pick_sign 校验失败：{result.stdout} {result.stderr}")
    log("PASS 离线签库 >= 8 支，选签同人同日确定、跨日期/跨用户可不同")


def register() -> tuple[dict, str]:
    phone = f"132{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    data = resp.json()["data"]
    return {"Authorization": f"Bearer {data['token']}"}, data["user"]["id"]


def db_rows(user_id: str) -> list[tuple]:
    conn = sqlite3.connect(BACKEND / "baize.db", timeout=15)
    try:
        return conn.execute(
            "SELECT sign_no, fortune_date, source FROM daily_fortunes WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    finally:
        conn.close()


def main() -> int:
    check_pick_sign()

    server = None
    try:
        server = start_server()
        log("PASS 服务启动")
        headers, user_id = register()

        first = httpx.get(BASE + "/api/v1/fortunes/today", headers=headers)
        first.raise_for_status()
        body = first.json()
        if body.get("code") != 0:
            raise AssertionError(f"响应结构异常：{body}")
        data = body["data"]
        for key in ("date", "sign_no", "sign_title", "sign_poem", "yi", "ji", "detail", "source"):
            if key not in data:
                raise AssertionError(f"响应缺少字段 {key}：{data}")
        if data["source"] != "fallback":
            raise AssertionError(f"首次生成 source 应为 fallback：{data}")
        if data["date"] != date.today().isoformat():
            raise AssertionError(f"返回日期异常：{data['date']}")
        log(f"PASS 首次取签：第{data['sign_no']}签「{data['sign_title']}」，source=fallback")

        second = httpx.get(BASE + "/api/v1/fortunes/today", headers=headers)
        second.raise_for_status()
        again = second.json()["data"]
        if again["sign_no"] != data["sign_no"] or again["sign_title"] != data["sign_title"]:
            raise AssertionError(f"两次取签不一致：{data} vs {again}")
        log("PASS 第二次取签返回同一支签")

        rows = db_rows(user_id)
        if len(rows) != 1:
            raise AssertionError(f"缓存应只有一行，实际 {len(rows)}：{rows}")
        if rows[0][0] != data["sign_no"] or rows[0][2] != "fallback":
            raise AssertionError(f"缓存行内容异常：{rows}")
        log("PASS 数据库仅一行缓存，sign_no 与返回一致")

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(
                pool.map(
                    lambda _: httpx.get(BASE + "/api/v1/fortunes/today", headers=headers).json()["data"],
                    range(10),
                )
            )
        if any(r["sign_no"] != data["sign_no"] for r in results):
            raise AssertionError(f"并发取签结果不一致：{results}")
        if len(db_rows(user_id)) != 1:
            raise AssertionError("并发后缓存行数超过 1")
        log("PASS 并发 10 连发均返回同一支签，缓存仍为一行")

        log("ALL FORTUNE SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
