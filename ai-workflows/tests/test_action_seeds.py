"""动作卡种子文件格式、边界规范与可选 seed_loader 幂等导入测试。"""

import asyncio
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
SEED_DIR = REPO_ROOT / "ai-workflows" / "seeds" / "actions"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.action import ActionCardOut  # noqa: E402

HAS_AIOSQLITE = importlib.util.find_spec("aiosqlite") is not None

RESERVED_CODES = {
    "AC-WARM-FOOT",
    "AC-BREATHE",
    "AC-STRETCH",
    "AC-SKIP",
    "DEMO-WATER",
    "DEMO-BREATHE",
    "DEMO-STRETCH",
}
VALID_CATEGORIES = {"music", "acupoint", "food", "exercise", "moxibustion"}
VALID_RISK_LEVELS = {"low", "medium", "high"}
SEED_LOADER_FIELDS = {
    "code",
    "state_label",
    "timing",
    "duration",
    "method",
    "contraindication",
    "source_ref",
    "category",
    "risk_level",
}


class ActionSeedTests(unittest.TestCase):
    def _load_all_seed_items(self) -> list[dict]:
        files = sorted(SEED_DIR.glob("*.json"))
        self.assertGreaterEqual(len(files), 1, "种子目录下至少应有一个 JSON 文件")
        items: list[dict] = []
        for path in files:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                items.extend(data)
            else:
                items.append(data)
        return items

    def test_seed_schema_and_boundaries(self) -> None:
        items = self._load_all_seed_items()
        self.assertGreaterEqual(len(items), 8)
        self.assertLessEqual(len(items), 15)

        seen_codes: set[str] = set()
        seen_categories: set[str] = set()
        seen_horizons: set[str] = set()

        for idx, item in enumerate(items):
            # 确保仅使用 seed_loader 支持的字段，无拼写错误
            unknown_keys = set(item.keys()) - SEED_LOADER_FIELDS
            self.assertEqual(unknown_keys, set(), f"条目 #{idx} 含未知字段: {unknown_keys}")

            code = item.get("code", "")
            self.assertTrue(code and len(code) <= 64, f"非法 code: {code!r}")
            self.assertNotIn(code, seen_codes, f"重复 code: {code!r}")
            self.assertNotIn(code, RESERVED_CODES, f"与测试/演示保留 code 冲突: {code!r}")
            seen_codes.add(code)

            # 6 字段完整且符合数据库列宽
            self.assertTrue(item.get("state_label") and len(item["state_label"]) <= 32)
            self.assertTrue(item.get("timing") and len(item["timing"]) <= 64)
            self.assertTrue(item.get("duration") and len(item["duration"]) <= 32)
            self.assertTrue(item.get("method") and len(item["method"]) >= 20)
            self.assertTrue(item.get("contraindication") and len(item["contraindication"]) >= 10)
            self.assertTrue(item.get("source_ref") and len(item["source_ref"]) <= 255)

            category = item.get("category")
            self.assertIn(category, VALID_CATEGORIES, f"非法 category: {category!r}")
            seen_categories.add(category)

            risk_level = item.get("risk_level")
            self.assertIn(risk_level, VALID_RISK_LEVELS, f"非法 risk_level: {risk_level!r}")

            for horizon in ("此刻", "今天", "长期"):
                if horizon in item["timing"]:
                    seen_horizons.add(horizon)

            # 校验与后端 ActionCardOut 响应模型完全兼容
            validated = ActionCardOut.model_validate({"id": f"seed-{idx}", **item})
            self.assertEqual(validated.code, code)

        # WF1 Mock 推荐的呼吸动作卡必须在种子库中存在
        self.assertIn("AC-BREATHE-478", seen_codes)
        # 五大动作类别与三时距均须覆盖
        self.assertEqual(seen_categories, VALID_CATEGORIES)
        self.assertEqual(seen_horizons, {"此刻", "今天", "长期"})

    @unittest.skipUnless(HAS_AIOSQLITE, "未安装 aiosqlite，跳过后端 seed_loader 实库导入测试")
    def test_seed_loader_idempotent_import_into_temp_db(self) -> None:
        from sqlalchemy import func, select
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.models.base import ActionCard, Base
        from app.services import seed_loader

        items = self._load_all_seed_items()

        async def run_import_check() -> tuple[int, int, int]:
            with tempfile.TemporaryDirectory() as tmpdir:
                db_file = Path(tmpdir) / "test_seeds.db"
                engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
                session_factory = async_sessionmaker(engine, expire_on_commit=False)

                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)

                original_factory = seed_loader.AsyncSessionLocal
                seed_loader.AsyncSessionLocal = session_factory
                try:
                    files_1 = await seed_loader.load_action_seeds(str(SEED_DIR))
                    async with session_factory() as db:
                        count_1 = await db.scalar(select(func.count(ActionCard.id)))

                    # 二次导入必须幂等，行数不变
                    files_2 = await seed_loader.load_action_seeds(str(SEED_DIR))
                    async with session_factory() as db:
                        count_2 = await db.scalar(select(func.count(ActionCard.id)))
                finally:
                    seed_loader.AsyncSessionLocal = original_factory
                    await engine.dispose()

                return files_1, int(count_1 or 0), int(count_2 or 0) if files_2 == files_1 else -1

        files_count, count_1, count_2 = asyncio.run(run_import_check())
        self.assertGreaterEqual(files_count, 1)
        self.assertEqual(count_1, len(items))
        self.assertEqual(count_2, len(items))


if __name__ == "__main__":
    unittest.main()
