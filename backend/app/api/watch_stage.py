from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.services.health.context import ASSETS

router = APIRouter()


@router.get("/demo/watch-stage", include_in_schema=False)
async def watch_stage():
    return FileResponse(ASSETS.parents[1] / "index.html", headers={"Cache-Control": "no-store"})


@router.get("/demo/showcase", include_in_schema=False)
async def showcase():
    return FileResponse(ASSETS.parents[1] / "showcase.html", headers={"Cache-Control": "no-store"})
