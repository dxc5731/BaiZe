from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
WS_DIR = BASE_DIR.parent
REPO_ROOT = WS_DIR.parent

# 依次按优先级加载可选 .env（不覆盖外部已显式注入的进程环境变量）
for _env_candidate in (
    BASE_DIR / ".env",
    WS_DIR / ".env",
    REPO_ROOT / ".env",
):
    if _env_candidate.is_file():
        load_dotenv(_env_candidate, override=False)

ASSETS_DIR = BASE_DIR / "assets"
MODELS_DIR = BASE_DIR / "models"
DEBUG_DIR = BASE_DIR


@dataclass(frozen=True)
class GatewayConfig:
    host: str = os.getenv("BAIZE_L2_HOST", "0.0.0.0")
    port: int = int(os.getenv("BAIZE_L2_PORT", "8765"))
    sample_rate: int = 16000
    channels: int = 1
    frame_duration_ms: int = 60
    opus_bitrate: int = 24000

    # TTS 与跨轮智能视觉配置（默认元气软萌少女音 zh-CN-XiaoyiNeural）
    tts_voice: str = os.getenv("BAIZE_TTS_VOICE", "zh-CN-XiaoyiNeural")
    edge_tts_timeout_sec: float = float(os.getenv("BAIZE_TTS_TIMEOUT", "4.5"))
    prebuffer_frames: int = 3
    vision_send_mode: str = os.getenv("BAIZE_VISION_SEND_MODE", "smart_diff").strip().lower()

    # SenseVoice-Small 本地离线 ONNX 配置（契约定案 2：双工作线程隔离）
    sensevoice_model_dir: Path = Path(
        os.getenv("BAIZE_SENSEVOICE_DIR", str(MODELS_DIR / "sensevoice-small-int8"))
    )
    onnx_max_workers: int = int(os.getenv("BAIZE_ONNX_MAX_WORKERS", "2"))
    onnx_intra_threads: int = int(os.getenv("BAIZE_ONNX_INTRA_THREADS", "2"))

    # 第 3 层后端网关连接配置
    l3_base_url: str = os.getenv("BAIZE_L3_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    l3_device_key: str = os.getenv(
        "BAIZE_L3_DEVICE_KEY",
        os.getenv("DEVICE_SERVICE_KEY", "dev-device-key-change-me"),
    )
    l3_provision_key: str = os.getenv(
        "BAIZE_L3_PROVISION_KEY",
        os.getenv("DEVICE_PROVISION_KEY", "dev-provision-key-change-me"),
    )
    default_device_id: str = os.getenv("BAIZE_DEFAULT_DEVICE_ID", "")
    credentials_file: Path = Path(
        os.getenv(
            "BAIZE_CREDENTIALS_FILE",
            str(WS_DIR / ".runtime" / "device_credentials.json"),
        )
    )
    default_owner_user_id: str = os.getenv(
        "BAIZE_DEFAULT_USER_ID",
        "",
    )
    l3_connect_timeout_sec: float = float(os.getenv("BAIZE_L3_CONNECT_TIMEOUT", "3.0"))
    l3_stream_timeout_sec: float = float(os.getenv("BAIZE_L3_STREAM_TIMEOUT", "35.0"))
    session_idle_close_sec: float = float(os.getenv("BAIZE_SESSION_IDLE_CLOSE_SEC", "180.0"))
    control_dedup_ttl_sec: float = 5.0
    reminder_retry_sec: float = float(os.getenv("BAIZE_REMINDER_RETRY_SEC", "180.0"))
    reminder_max_retries: int = int(os.getenv("BAIZE_REMINDER_MAX_RETRIES", "2"))
    reminder_reply_window_sec: int = int(os.getenv("BAIZE_REMINDER_REPLY_SEC", "15"))

    # 调试录音、视觉落盘与离线兜底音频路径
    debug_capture_enabled: bool = os.getenv("BAIZE_ENABLE_DEBUG_CAPTURE") == "1"
    debug_last_uplink_wav: Path = DEBUG_DIR / "debug_last_uplink.wav"
    debug_vision_dir: Path = DEBUG_DIR / "debug_vision"
    eres2net_model_dir: Path = Path(
        os.getenv("BAIZE_ERES2NET_DIR", str(MODELS_DIR / "3dspeaker-eres2net"))
    )
    insightface_model_dir: Path = Path(
        os.getenv("BAIZE_INSIGHTFACE_DIR", str(MODELS_DIR / "insightface-buffalo-s"))
    )
    fallback_greeting_wav: Path = ASSETS_DIR / "fallback_greeting_16k.wav"
    fallback_short_wav: Path = ASSETS_DIR / "fallback_short_16k.wav"

    @property
    def frame_samples(self) -> int:
        return self.sample_rate * self.frame_duration_ms // 1000


settings = GatewayConfig()
