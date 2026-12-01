from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "BaiZe Backend"
    api_prefix: str = "/api/v1"

    database_url: str = "sqlite+aiosqlite:///./baize.db"
    auto_create_tables: bool = False

    jwt_secret: str = "dev-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expires_minutes: int = 10080

    cors_origins: str = "*"

    # 提醒调度器
    reminder_scheduler_enabled: bool = True
    reminder_scan_interval_seconds: int = 30

    # 设备配对：设备侧调用 /devices/provision 时通过 X-Provision-Key 校验
    device_provision_key: str = "dev-provision-key-change-me"

    # 硬件孤儿会话巡检
    session_guard_enabled: bool = True
    session_guard_interval_seconds: int = 60
    device_session_timeout_minutes: int = 12

    # 动作卡种子 JSON 目录（相对于仓库根）；启动时扫描 *.json 幂等 upsert
    action_seed_dir: str = "ai-workflows/seeds/actions"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
