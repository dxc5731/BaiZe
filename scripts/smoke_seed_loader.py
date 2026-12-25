"""动作卡种子启动导入冒烟脚本。

覆盖：
1. 临时目录放合法 JSON（单个对象 + 数组 + 非法文件 + 缺字段条目），启动导入成功
2. 同一 code 再次导入：行数不变，更新生效（duration 覆盖）
3. 非法文件 / 缺 code / 缺 method 条目被跳过
4. 目录不存在时启动不报错，动作卡数保持原值
5. 无论成功失败，结束时删除本脚本写入的固定测试 code

用法（先执行 alembic upgrade head）：
    python scripts/smoke_seed_loader.py
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DB_PATH = BACKEND / "baize.db"
PORT = 8039
BASE = f"http://127.0.0.1:{PORT}"

# 本脚本固定使用的测试 code，结束时会全部清理
SEED_FIXTURE_CODES = ("AC-WARM-FOOT", "AC-BREATHE", "AC-STRETCH", "AC-SKIP")


def log(message: str) -> None:
    print(message, flush=True)


async def cleanup_fixtures() -> int:
    """删除本脚本写入的固定测试 code，返回删除行数。"""
    if not DB_PATH.exists():
        return 0
    # 通过 AsyncSessionLocal 清理；固定指向 backend/baize.db，避免受 cwd 影响
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH.as_posix()}"
    from sqlalchemy import delete

    from app.infrastructure.database import AsyncSessionLocal
    from app.models.base import ActionCard

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            delete(ActionCard).where(ActionCard.code.in_(SEED_FIXTURE_CODES))
        )
        await db.commit()
        return max(result.rowcount or 0, 0)


def cleanup_fixtures_sync() -> int:
    return asyncio.run(cleanup_fixtures())


def run_code(code: str, action_seed_dir: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "false"
    env["ACTION_SEED_DIR"] = action_seed_dir
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def action_card_count() -> int:
    import sqlite3

    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        return conn.execute("SELECT COUNT(*) FROM action_cards WHERE deleted_at IS NULL").fetchone()[0]
    finally:
        conn.close()


def read_duration(code: str) -> str | None:
    import sqlite3

    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        row = conn.execute("SELECT duration FROM action_cards WHERE code = ?", (code,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def start_server(env: dict) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(BACKEND),
        env=env,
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
    stop_process(proc)
    raise RuntimeError("服务未能在预期时间内启动")


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def write_seed_files(dir_path: Path, breathe_duration: str = "4 分钟") -> None:
    (dir_path / "warm-foot.json").write_text(
        json.dumps(
            {
                "code": "AC-WARM-FOOT",
                "method": "温水泡脚 15 分钟",
                "state_label": "放松",
                "duration": "15 分钟",
                "timing": "睡前",
                "risk_level": "low",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (dir_path / "breaths.json").write_text(
        json.dumps(
            [
                {"code": "AC-BREATHE", "method": "四七八呼吸", "duration": breathe_duration},
                {"code": "AC-STRETCH", "method": "肩颈拉伸", "category": "放松", "risk_level": "low"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # 非法 JSON —— 应被跳过
    (dir_path / "bad.json").write_text("{not-valid-json", encoding="utf-8")
    # 缺少 code 字段 —— 条目级跳过
    (dir_path / "missing-code.json").write_text(
        json.dumps({"method": "没有 code 的条目"}, ensure_ascii=False),
        encoding="utf-8",
    )
    # 数组中有一个条目缺少 method —— 该条目跳过
    (dir_path / "mixed.json").write_text(
        json.dumps(
            [
                {"code": "AC-SKIP", "method": "会被保留"},
                {"code": "AC-NO-METHOD"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def base_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "false"
    return env


def main() -> int:
    proc: subprocess.Popen | None = None
    tmp: str | None = None
    try:
        # 清理历史残留，保证首次导入新增数确定
        removed = cleanup_fixtures_sync()
        log(f"PASS 已清理历史测试夹具（{removed} 条）")

        # 目录不存在时启动不报错
        result = run_code("import app.main; print('import ok')", "ai-workflows/seeds/actions")
        if result.returncode != 0:
            raise AssertionError(f"目录不存在启动失败：{result.stdout} {result.stderr}")
        log("PASS 默认目录不存在时启动不报错")

        tmp = tempfile.mkdtemp(prefix="baize-seeds-")
        dir_path = Path(tmp) / "actions"
        dir_path.mkdir(parents=True)
        write_seed_files(dir_path)

        env = base_env()
        env["ACTION_SEED_DIR"] = str(dir_path)

        initial = action_card_count()
        proc = start_server(env)

        # 预期：AC-WARM-FOOT + AC-BREATHE + AC-STRETCH + AC-SKIP = 4
        after_first = action_card_count()
        expected_added = 4
        if after_first - initial != expected_added:
            raise AssertionError(
                f"首次导入应有 {expected_added} 条新增，实际 {after_first - initial}"
                f"（initial={initial}, after={after_first}）"
            )
        log(f"PASS 首次导入 {expected_added} 条，非法文件 / 缺 code / 缺 method 条目均被跳过")

        if read_duration("AC-BREATHE") != "4 分钟":
            raise AssertionError(f"首次导入后 AC-BREATHE duration 异常：{read_duration('AC-BREATHE')}")

        # 第二次导入：同一 code 更新 duration
        write_seed_files(dir_path, breathe_duration="5 分钟")
        stop_process(proc)
        proc = start_server(env)

        after_second = action_card_count()
        if after_second != after_first:
            raise AssertionError(f"二次导入行数变化：{after_first} -> {after_second}（应为幂等）")
        if read_duration("AC-BREATHE") != "5 分钟":
            raise AssertionError(
                f"二次导入后 AC-BREATHE duration 应更新为 5 分钟，实际 {read_duration('AC-BREATHE')}"
            )
        log("PASS 二次导入幂等：行数不变，duration 从 4 分钟更新为 5 分钟")

        # 目录被删：不应报错，行数不变
        stop_process(proc)
        proc = None
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = None
        proc = start_server(env)

        after_missing = action_card_count()
        if after_missing != after_second:
            raise AssertionError(f"目录被删后行数变化：{after_second} -> {after_missing}")
        log("PASS 目录被删后启动正常 no-op，行数不变")

        log("ALL SEED LOADER SMOKE PASSED")
        return 0
    finally:
        stop_process(proc)
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            removed = cleanup_fixtures_sync()
            log(f"PASS 已清理测试夹具（{removed} 条）")
        except Exception as exc:  # 清理失败不改变冒烟结论，但要明确提示
            log(f"[warn] 清理测试夹具失败：{exc}")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
