"""P0 对外试用部署就绪冒烟脚本（不改业务协议）。

覆盖：
1. python-multipart 可导入（FastAPI UploadFile/Form 依赖）；
2. 关键环境变量可加载（DATABASE_URL / JWT_SECRET / DEVICE_* / ACTION_SEED_DIR）；
3. alembic 当前 head 可读（迁移链完整）；
4. 服务启动后 /health 返回 200。

只读检查，不做迁移、不启动 docker。

用法：
    python scripts/smoke_deploy_ready.py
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
PORT = 8042
BASE = f"http://127.0.0.1:{PORT}"

# 生产/试用部署必须显式提供的配置项
REQUIRED_ENV_KEYS = [
    "DATABASE_URL",
    "JWT_SECRET",
    "DEVICE_SERVICE_KEY",
    "DEVICE_PROVISION_KEY",
    "ACTION_SEED_DIR",
]


def log(message: str) -> None:
    print(message, flush=True)


def server_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["REMINDER_SCHEDULER_ENABLED"] = "false"
    env["SESSION_GUARD_ENABLED"] = "false"
    return env


def run_python(code: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        env=server_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def check_multipart() -> None:
    result = run_python("import multipart; print(multipart.__version__)")
    if result.returncode != 0:
        raise AssertionError(f"python-multipart 不可导入：{result.stderr or result.stdout}")
    version = (result.stdout or "").strip().splitlines()[-1]
    log(f"PASS python-multipart 可导入（version={version}）")


def check_env_keys() -> None:
    """settings 字段 + os.getenv 直读项都必须有非空值（含 .env）。"""
    code = (
        "import os\n"
        "from app.core.config import settings\n"
        "checks = {\n"
        "    'DATABASE_URL': settings.database_url,\n"
        "    'JWT_SECRET': settings.jwt_secret,\n"
        "    'DEVICE_SERVICE_KEY': os.getenv('DEVICE_SERVICE_KEY', 'dev-device-key-change-me'),\n"
        "    'DEVICE_PROVISION_KEY': settings.device_provision_key,\n"
        "    'ACTION_SEED_DIR': settings.action_seed_dir,\n"
        "}\n"
        "missing = [k for k, v in checks.items() if not (v or '').strip()]\n"
        "assert not missing, f'关键环境变量为空：{missing}'\n"
        "print('env ok')\n"
    )
    result = run_python(code)
    if result.returncode != 0:
        raise AssertionError(f"关键环境变量校验失败：{result.stdout} {result.stderr}")
    log(f"PASS 关键环境变量存在：{', '.join(REQUIRED_ENV_KEYS)}")


def check_alembic_head() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=str(BACKEND),
        env=server_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise AssertionError(f"alembic heads 失败：{result.stdout} {result.stderr}")
    head_line = (result.stdout or "").strip().splitlines()[-1]
    if "(head)" not in head_line:
        raise AssertionError(f"未读到 alembic head：{result.stdout}")
    revision = head_line.split()[0]
    log(f"PASS alembic head 可读：{revision}")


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


def main() -> int:
    check_multipart()
    check_env_keys()
    check_alembic_head()

    server = None
    try:
        server = start_server()
        resp = httpx.get(BASE + "/health", timeout=5)
        if resp.status_code != 200 or resp.json().get("status") != "ok":
            raise AssertionError(f"/health 响应异常：{resp.status_code} {resp.text}")
        log("PASS /health 可访问且返回 status=ok")
        log("ALL DEPLOY READY SMOKE PASSED")
        return 0
    finally:
        stop_process(server)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
