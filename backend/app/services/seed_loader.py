"""动作卡种子启动导入。

启动时扫描 ``action_seed_dir``（默认 ``ai-workflows/seeds/actions``）下的
``*.json`` 文件，幂等 upsert 到 ``action_cards``。目录不存在则记录 no-op；
单个文件/条目非法只 warning 跳过，不阻断启动。
"""

import json
import logging
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.infrastructure.database import AsyncSessionLocal
from app.models.base import ActionCard

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent


def _candidate_dirs(seed_dir: str) -> list[Path]:
    """绝对路径直接使用；相对路径依次尝试 cwd、仓库根、backend 根。"""
    raw = Path(seed_dir).expanduser()
    if raw.is_absolute():
        return [raw]
    return [Path.cwd() / raw, REPO_ROOT / raw, BACKEND_ROOT / raw]


def resolve_seed_dir(seed_dir: str | None = None) -> Path | None:
    """解析种子目录，取第一个存在的目录；都不存在返回 None 并记录日志。"""
    raw = (seed_dir or settings.action_seed_dir or "").strip()
    if not raw:
        logger.info("未配置 ACTION_SEED_DIR，跳过动作卡种子导入")
        return None

    candidates = _candidate_dirs(raw)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except Exception:
            resolved = candidate
        if resolved.is_dir():
            logger.info("动作卡种子目录解析成功：%s", resolved)
            return resolved

    logger.info(
        "动作卡种子目录不存在，跳过导入；已尝试：%s",
        [str(c) for c in candidates],
    )
    return None


async def _upsert_action(db, item: dict) -> None:
    code = item.get("code")
    method = item.get("method")
    if not code or not method:
        logger.warning("种子条目缺少 code / method，跳过：%s", item)
        return

    card = await db.scalar(select(ActionCard).where(ActionCard.code == code))
    if card is None:
        card = ActionCard(code=code, method=method)
        db.add(card)

    if not card.method:
        card.method = method
    for field in (
        "state_label",
        "timing",
        "duration",
        "contraindication",
        "source_ref",
        "category",
        "risk_level",
    ):
        value = item.get(field)
        if value is not None and value != "":
            setattr(card, field, value)


async def _load_file(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except Exception as exc:
        logger.warning("种子文件解析失败，跳过：%s err=%s", path, exc)
        return

    items = data if isinstance(data, list) else [data]
    async with AsyncSessionLocal() as db:
        for item in items:
            if not isinstance(item, dict):
                logger.warning("种子条目不是对象，跳过：file=%s item=%r", path, item)
                continue
            try:
                await _upsert_action(db, item)
            except Exception as exc:
                logger.warning("种子条目 upsert 失败，跳过：file=%s item=%s err=%s", path, item, exc)
                continue
        try:
            await db.commit()
        except Exception as exc:
            logger.warning("种子文件落库失败，跳过：file=%s err=%s", path, exc)
            await db.rollback()


async def load_action_seeds(root: str | None = None) -> int:
    """扫描目录并导入，返回处理的 JSON 文件数；异常不向上抛。

    ``root`` 可显式覆盖种子目录（绝对路径或相对路径）。
    """
    directory = resolve_seed_dir(root)
    if directory is None:
        return 0

    files = sorted(directory.glob("*.json"))
    if not files:
        logger.info("动作卡种子目录为空，跳过导入：%s", directory)
        return 0

    processed = 0
    for path in files:
        try:
            await _load_file(path)
            processed += 1
        except Exception as exc:
            logger.warning("种子文件处理异常，跳过：file=%s err=%s", path, exc)

    logger.info("动作卡种子导入完成：处理 %s / %s 个文件，目录 %s", processed, len(files), directory)
    return processed
