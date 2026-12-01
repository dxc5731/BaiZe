"""串行执行 scripts/smoke_*.py，汇总 PASS / FAIL。

- 自动发现同目录下 smoke_*.py（排除自身，避免递归）；
- 统一设置 PYTHONPATH=backend；
- 复用 smoke_seed_loader.cleanup_fixtures() 在跑前 / 跑后清理测试夹具；
- 任一脚本失败则整体返回非 0。

用法（仓库根目录或 scripts 目录均可）：
    python scripts/smoke_all.py
"""

import os
import subprocess
import sys
import time
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
BACKEND = ROOT / "backend"
SELF_NAME = Path(__file__).name


def smoke_scripts() -> list[Path]:
    return sorted(p for p in SCRIPTS_DIR.glob("smoke_*.py") if p.name != SELF_NAME)


def cleanup_seed_fixtures(stage: str) -> None:
    """通过 smoke_seed_loader.cleanup_fixtures() 清理 action_cards 测试夹具。"""
    code = (
        "import asyncio, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
        "from smoke_seed_loader import cleanup_fixtures\n"
        "print(asyncio.run(cleanup_fixtures()))\n"
    )
    env = os.environ.copy()
    parts = [str(BACKEND), str(SCRIPTS_DIR)]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode == 0:
        removed = (result.stdout or "").strip().splitlines()[-1:] or ["0"]
        print(f"[ prep ] {stage}已清理测试夹具 {removed[0]} 条（action_cards）", flush=True)
    else:
        print(
            f"[ warn ] {stage}清理测试夹具失败：{(result.stderr or result.stdout or '').strip()}",
            flush=True,
        )


def run_one(script: Path, env: dict) -> tuple[bool, float, str]:
    started = time.time()
    result = subprocess.run(
        [sys.executable, "-u", str(script)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.time() - started
    output = (result.stdout or "") + (result.stderr or "")
    return result.returncode == 0, elapsed, output


def main() -> int:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{BACKEND}{os.pathsep}{existing}" if existing else str(BACKEND)

    scripts = smoke_scripts()
    if not scripts:
        print("未找到 smoke_*.py 脚本", flush=True)
        return 1

    results: list[tuple[str, bool, float, str]] = []
    cleanup_seed_fixtures("跑前")
    try:
        for script in scripts:
            if script.name == "smoke_seed_loader.py":
                cleanup_seed_fixtures("运行 smoke_seed_loader 前")
            print(f"[ RUN  ] {script.name}", flush=True)
            ok, elapsed, output = run_one(script, env)
            status = "PASS" if ok else "FAIL"
            print(f"[ {status} ] {script.name} ({elapsed:.1f}s)", flush=True)
            if not ok:
                print("----- output -----", flush=True)
                print(output.rstrip(), flush=True)
                print("----- end -----", flush=True)
            results.append((script.name, ok, elapsed, output))
    finally:
        cleanup_seed_fixtures("跑后")

    failed = [name for name, ok, _, _ in results if not ok]
    total_time = sum(elapsed for _, _, elapsed, _ in results)
    print("", flush=True)
    print("===== 冒烟汇总 =====", flush=True)
    for name, ok, elapsed, _ in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  ({elapsed:.1f}s)", flush=True)
    print(f"共 {len(results)} 个脚本，PASS {len(results) - len(failed)}，FAIL {len(failed)}，总耗时 {total_time:.1f}s", flush=True)
    if failed:
        print(f"失败脚本：{', '.join(failed)}", flush=True)
        return 1
    print("ALL SMOKE PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
