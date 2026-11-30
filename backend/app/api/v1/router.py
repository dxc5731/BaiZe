from fastapi import APIRouter

from app.api.v1 import auth, messages, sessions, stars

router = APIRouter()

router.include_router(auth.router, prefix="/auth", tags=["auth"])
router.include_router(sessions.router, prefix="/sessions", tags=["sessions"])
router.include_router(messages.router, prefix="/sessions", tags=["messages"])
router.include_router(stars.router, prefix="/stars", tags=["stars"])
