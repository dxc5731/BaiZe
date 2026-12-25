from fastapi import APIRouter

from app.api.v1 import (
    actions,
    app_ws,
    asr,
    audio,
    auth,
    configs,
    device_commands,
    device_ws,
    devices,
    diaries,
    film,
    fortunes,
    memories,
    messages,
    photos,
    reminders,
    reports,
    sessions,
    stars,
    uploads,
    users,
    voiceprint,
    wearables,
)
from app.api.v1.fortunes import get_today_fortune
from app.schemas.common import ApiResponse
from app.schemas.fortune import FortuneOut

router = APIRouter()
router.include_router(wearables.router, tags=["wearables"])
router.include_router(photos.router, prefix="/photos", tags=["photos"])

router.include_router(auth.router, prefix="/auth", tags=["auth"])
router.include_router(sessions.router, prefix="/sessions", tags=["sessions"])
router.include_router(messages.router, prefix="/sessions", tags=["messages"])
router.include_router(diaries.router, prefix="/diaries", tags=["diaries"])
router.include_router(film.router, prefix="/diary", tags=["diaries"])
router.include_router(stars.router, prefix="/stars", tags=["stars"])
router.include_router(memories.router, prefix="/memories", tags=["memories"])
router.include_router(configs.router, prefix="/configs", tags=["configs"])
router.include_router(devices.router, prefix="/devices", tags=["devices"])
router.include_router(reminders.router, prefix="/reminders", tags=["reminders"])
router.include_router(fortunes.router, prefix="/fortunes", tags=["fortunes"])
router.include_router(reports.router, prefix="/reports", tags=["reports"])
router.include_router(users.router, prefix="/users", tags=["users"])
# audio 路由直接挂载根 api_router，因为同时包含 /audio/tracks 与 /devices/{device_id}/audio
router.include_router(audio.router)
router.include_router(actions.router, prefix="/actions", tags=["actions"])
router.include_router(uploads.router, prefix="/uploads", tags=["uploads"])
router.include_router(asr.router, prefix="/asr", tags=["asr"])
router.include_router(voiceprint.router, prefix="/voiceprint", tags=["voiceprint"])

# 兼容旧客户端的顶层路径 GET /api/v1/daily-lot，与 /fortunes/today 等价
router.add_api_route(
    "/daily-lot",
    get_today_fortune,
    methods=["GET"],
    response_model=ApiResponse[FortuneOut],
    tags=["fortunes"],
    name="get_daily_lot_legacy",
)
router.include_router(device_ws.router, prefix="/device", tags=["device-ws"])
router.include_router(app_ws.router, prefix="/app", tags=["app-ws"])
router.include_router(device_commands.router, tags=["device-commands"])
