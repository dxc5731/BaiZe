"""导出 OpenAPI 到 docs/api/openapi.json，供 B/C 对接使用。

用法：
    python scripts/export_openapi.py
"""

import json
import os
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
ROOT = SCRIPTS_DIR.parent
BACKEND = ROOT / "backend"
OUTPUT = ROOT / "docs" / "api" / "openapi.json"


def main() -> int:
    # 避免导出时启动后台任务
    os.environ.setdefault("REMINDER_SCHEDULER_ENABLED", "false")
    os.environ.setdefault("SESSION_GUARD_ENABLED", "false")
    sys.path.insert(0, str(BACKEND))

    from app.main import app  # noqa: E402  需先设置 sys.path

    schema = app.openapi()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(schema, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"OpenAPI 已导出：{OUTPUT}")
    print(f"路径数量：{len(schema.get('paths', {}))}")
    print(f"文件大小：{OUTPUT.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    sys.exit(main())
