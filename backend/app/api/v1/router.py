# BaiZe Watch Mode wiring v1
from fastapi import APIRouter

from app.api.v1 import (
    actions,
    album,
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
    gateway,
    gateway_watch,
    interventions,
    memories,
    messages,
    reminders,
    reports,
    sessions,
    stars,
    uploads,
    users,
)

router = APIRouter()

router.include_router(auth.router, prefix="/auth", tags=["auth"])
router.include_router(sessions.router, prefix="/sessions", tags=["sessions"])
router.include_router(messages.router, prefix="/sessions", tags=["messages"])
router.include_router(diaries.router, prefix="/diaries", tags=["diaries"])
router.include_router(film.router, prefix="/diary", tags=["diaries"])
router.include_router(album.router, prefix="/album", tags=["album"])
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
router.include_router(device_ws.router, prefix="/device", tags=["device-ws"])
router.include_router(app_ws.router, prefix="/app", tags=["app-ws"])
router.include_router(device_commands.router, tags=["device-commands"])
router.include_router(gateway.router, prefix="/gateway", tags=["gateway"])
router.include_router(gateway_watch.router, prefix="/gateway", tags=["gateway-watch"])
router.include_router(interventions.router, prefix="/interventions", tags=["interventions"])
