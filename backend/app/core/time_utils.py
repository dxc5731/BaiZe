"""跨数据库时间转换工具。

约定：无时区输入一律按 UTC 处理。
- SQLite：``DateTime`` 按 naive UTC 字符串存储，返回 naive UTC；
- PostgreSQL：``timestamptz`` 直接返回 aware UTC。
"""

from datetime import datetime, timezone


def to_aware_utc(value: datetime) -> datetime:
    """无时区按 UTC 处理，统一转成 aware UTC。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def to_db_datetime(value: datetime, dialect_name: str | None) -> datetime:
    """把入参转换为目标数据库方言可直接比较的 UTC 时间。"""
    aware = to_aware_utc(value)
    if (dialect_name or "").lower().startswith("postgresql"):
        return aware
    return aware.replace(tzinfo=None)
