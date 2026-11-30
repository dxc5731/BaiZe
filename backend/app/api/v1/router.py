from fastapi import APIRouter

from app.api.v1 import auth, configs, devices, memories, messages, reminders, sessions, stars

router = APIRouter()

router.include_router(auth.router, prefix="/auth", tags=["auth"])
router.include_router(sessions.router, prefix="/sessions", tags=["sessions"])
router.include_router(messages.router, prefix="/sessions", tags=["messages"])
router.include_router(stars.router, prefix="/stars", tags=["stars"])
router.include_router(memories.router, prefix="/memories", tags=["memories"])
router.include_router(configs.router, prefix="/configs", tags=["configs"])
router.include_router(devices.router, prefix="/devices", tags=["devices"])
router.include_router(reminders.router, prefix="/reminders", tags=["reminders"])
