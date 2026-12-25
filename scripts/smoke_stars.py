"""星域检索与归档闭环冒烟脚本。

覆盖：
1. 凝星（创建会话 -> 关闭生成星）
2. 按 four_symbol / color / emotion_type / scene_tag / is_favorite 筛选
3. 收藏 -> 归档（写 archived_at）-> 默认列表不可见 -> 显式 true 可见
   -> keyword 搜索可见星海星 -> 恢复（archived_at 置空）
4. 重评 -> 重评时间轴按 reviewed_at asc 返回
5. limit/offset 分页、order=asc/desc、start_time/end_time
6. 非本人星 404；软删除星不出现在列表/搜索/时间轴

用法（先执行 alembic upgrade head）：
    python scripts/smoke_stars.py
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
PORT = 8034
BASE = f"http://127.0.0.1:{PORT}"


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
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
    # 持续读走子进程输出，避免 Windows 管道写满导致服务端日志阻塞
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
    phone = f"134{int(time.time() * 1000) % 100000000:08d}"
    resp = httpx.post(BASE + "/api/v1/auth/register", json={"phone": phone, "password": "pass1234"})
    resp.raise_for_status()
    return {"Authorization": f"Bearer {resp.json()['data']['token']}"}


def create_star(headers: dict) -> str:
    resp = httpx.post(BASE + "/api/v1/sessions/", json={"source": "app"}, headers=headers)
    resp.raise_for_status()
    session_id = resp.json()["data"]["id"]
    resp = httpx.post(f"{BASE}/api/v1/sessions/{session_id}/close", headers=headers)
    resp.raise_for_status()
    return resp.json()["data"]["star_id"]


def patch_star(headers: dict, star_id: str, payload: dict) -> dict:
    resp = httpx.patch(f"{BASE}/api/v1/stars/{star_id}", json=payload, headers=headers)
    resp.raise_for_status()
    return resp.json()["data"]


def list_stars(headers: dict, **params) -> list[dict]:
    resp = httpx.get(BASE + "/api/v1/stars", params=params, headers=headers)
    resp.raise_for_status()
    body = resp.json()
    if body.get("code") != 0:
        raise AssertionError(f"列表返回结构异常：{body}")
    return body["data"]


def ids(items: list[dict]) -> list[str]:
    return [item["id"] for item in items]


def archived_at(star_id: str) -> str | None:
    conn = sqlite3.connect(BACKEND / "baize.db")
    try:
        row = conn.execute("SELECT archived_at FROM stars WHERE id = ?", (star_id,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def main() -> int:
    server = None
    try:
        server = start_server()
        log("PASS 服务启动")
        headers = register()
        other_headers = register()
        log("PASS 注册两个用户")

        # 凝星 + 打标
        star1 = create_star(headers)
        patch_star(headers, star1, {"title": "晨间学习", "color": "qinglong", "emotion_type": "nu", "scene_tag": "study"})
        star2 = create_star(headers)
        patch_star(headers, star2, {"title": "星海旧梦", "color": "zhuque", "emotion_type": "xi", "scene_tag": "work"})
        star3 = create_star(headers)
        patch_star(headers, star3, {"title": "夜跑放松", "color": "baihu", "emotion_type": "you", "scene_tag": "rest"})
        log("PASS 凝星三颗并写入四象/颜色/情绪/场景（四象默认 xuanwu）")

        # 筛选
        assert set(ids(list_stars(headers, four_symbol="xuanwu"))) == {star1, star2, star3}
        assert ids(list_stars(headers, color="qinglong")) == [star1]
        assert ids(list_stars(headers, emotion_type="xi")) == [star2]
        assert ids(list_stars(headers, scene_tag="work")) == [star2]
        log("PASS four_symbol / color / emotion_type / scene_tag 筛选")

        # 收藏
        patch_star(headers, star1, {"is_favorite": True})
        favors = ids(list_stars(headers, is_favorite=True))
        assert star1 in favors and star2 not in favors, f"收藏筛选异常：{favors}"
        non_favors = ids(list_stars(headers, is_favorite=False))
        assert star1 not in non_favors and star2 in non_favors, f"未收藏筛选异常：{non_favors}"
        log("PASS 收藏筛选 is_favorite")

        # 归档
        patch_star(headers, star2, {"is_archived_to_sea": True})
        if archived_at(star2) is None:
            raise AssertionError("归档后 archived_at 未写入")
        default_ids = ids(list_stars(headers))
        assert star2 not in default_ids and star1 in default_ids
        assert star2 in ids(list_stars(headers, is_archived_to_sea=True))
        assert star2 not in ids(list_stars(headers, is_archived_to_sea=False))
        log("PASS 归档后默认列表不可见，显式 is_archived_to_sea=true 可见")

        # keyword 搜索默认包含星海
        search_ids = ids(list_stars(headers, keyword="旧梦"))
        assert search_ids == [star2], f"keyword 未搜到星海星：{search_ids}"
        assert star2 not in ids(list_stars(headers, keyword="旧梦", is_archived_to_sea=False))
        log("PASS keyword 搜索可见星海归档星（显式 false 时排除）")

        # 恢复
        patch_star(headers, star2, {"is_archived_to_sea": False})
        if archived_at(star2) is not None:
            raise AssertionError("恢复后 archived_at 未置空")
        assert star2 in ids(list_stars(headers))
        log("PASS 恢复后 archived_at 置空且回到默认列表")

        # 重评时间轴
        for note in ("第一次重评", "第二次重评"):
            resp = httpx.post(
                f"{BASE}/api/v1/stars/{star1}/reviews",
                json={"new_color": "zhuque", "new_emotion_type": "xi", "new_note": note},
                headers=headers,
            )
            resp.raise_for_status()
        resp = httpx.get(f"{BASE}/api/v1/stars/{star1}/reviews", headers=headers)
        resp.raise_for_status()
        timeline = resp.json()["data"]
        assert [r["new_note"] for r in timeline] == ["第一次重评", "第二次重评"], timeline
        times = [r["reviewed_at"] for r in timeline]
        assert times == sorted(times), f"时间轴未按 reviewed_at asc：{times}"
        assert list_stars(headers, color="zhuque") and star1 in ids(list_stars(headers, color="zhuque"))
        log("PASS 重评时间轴按 reviewed_at asc 返回，星色跟随最近重评")

        # 非本人 404
        resp = httpx.get(f"{BASE}/api/v1/stars/{star1}/reviews", headers=other_headers)
        assert resp.status_code == 404, f"非本人时间轴应 404，实际 {resp.status_code}"
        resp = httpx.get(f"{BASE}/api/v1/stars/{star1}", headers=other_headers)
        assert resp.status_code == 404, f"非本人详情应 404，实际 {resp.status_code}"
        log("PASS 非本人星详情/时间轴 -> 404")

        # 软删除
        resp = httpx.delete(f"{BASE}/api/v1/stars/{star3}", headers=headers)
        resp.raise_for_status()
        assert star3 not in ids(list_stars(headers))
        assert star3 not in ids(list_stars(headers, keyword="夜跑"))
        resp = httpx.get(f"{BASE}/api/v1/stars/{star3}/reviews", headers=headers)
        assert resp.status_code == 404, f"软删除星时间轴应 404，实际 {resp.status_code}"
        log("PASS 软删除星不出现在列表/搜索/时间轴")

        # 分页与排序
        page1 = ids(list_stars(headers, limit=1, offset=0))
        page2 = ids(list_stars(headers, limit=1, offset=1))
        assert len(page1) == 1 and len(page2) == 1 and page1 != page2
        asc = list_stars(headers, order="asc", limit=200)
        desc = list_stars(headers, order="desc", limit=200)
        asc_times = [s["created_at"] for s in asc]
        desc_times = [s["created_at"] for s in desc]
        assert asc_times == sorted(asc_times)
        assert desc_times == sorted(desc_times, reverse=True)
        log("PASS limit/offset 分页与 order=asc/desc 排序")

        # 时间过滤
        now = datetime.now(timezone.utc)
        future = (now + timedelta(hours=1)).isoformat()
        past = (now - timedelta(hours=1)).isoformat()
        assert list_stars(headers, start_time=future) == []
        assert list_stars(headers, end_time=past) == []
        window = set(ids(list_stars(headers, start_time=past, end_time=future)))
        assert window == set(ids(list_stars(headers)))
        log("PASS start_time / end_time 过滤 created_at")

        log("ALL STAR SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
