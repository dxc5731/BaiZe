import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from app.api.watch_stage import router as stage_router, ASSETS

from app.api.v1.router import router as api_router
from app.api.v1.uploads import static_router
from app.core.config import settings
from sqlalchemy import inspect, text
from app.infrastructure.database import AsyncSessionLocal, engine
from app.models import Base, MemoryEdge, UserVoiceprint  # noqa: F401  确保模型已注册
from app.services.asr_service import asr_service
from app.services.reminder_scheduler import start_reminder_scheduler, stop_reminder_scheduler
from app.services.seed_loader import load_action_seeds
from app.services.session_guard import start_session_guard, stop_session_guard
from app.services.voiceprint_service import voiceprint_service
from app.workflows.memory_embedding import embedding_service


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.auto_create_tables:
        # 仅本地开发临时兜底；正式流程使用 Alembic 迁移
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    else:
        # 幂等兜底新建声纹特征表与 THEANINE 记忆边表/向量列，保证既有本地数据库重启即可体验
        try:
            def _ensure_incremental_schema(sync_conn):
                UserVoiceprint.__table__.create(sync_conn, checkfirst=True)
                MemoryEdge.__table__.create(sync_conn, checkfirst=True)
                cols = {c["name"] for c in inspect(sync_conn).get_columns("memories")}
                if "embedding" not in cols:
                    sync_conn.execute(text("ALTER TABLE memories ADD COLUMN embedding JSON"))

            async with engine.begin() as conn:
                await conn.run_sync(_ensure_incremental_schema)
        except Exception:
            pass
    start_reminder_scheduler()
    start_session_guard()
    if asr_service.is_model_present():
        asyncio.create_task(asyncio.to_thread(asr_service.ensure_loaded))
    if voiceprint_service.is_model_present():
        asyncio.create_task(asyncio.to_thread(voiceprint_service.ensure_loaded))
    if embedding_service.is_onnx_present():
        asyncio.create_task(asyncio.to_thread(embedding_service._ensure_onnx_loaded))
    try:
        # 动作卡种子导入：异常不得导致应用启动失败
        try:
            await load_action_seeds()
        except Exception:
            app.logger.exception("动作卡种子导入失败，跳过")
    except Exception:
        pass
    try:
        yield
    finally:
        stop_session_guard()
        stop_reminder_scheduler()
        await engine.dispose()


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()] or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 上传文件受控访问：GET /static/{kind}/{filename}（所有者或其绑定设备）
app.include_router(static_router, prefix="/static", tags=["static"])


@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: Exception):
    return JSONResponse(
        status_code=getattr(exc, "status_code", 500),
        content={"code": getattr(exc, "status_code", 500), "data": None, "msg": getattr(exc, "detail", str(exc))},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"code": 422, "data": None, "msg": f"请求参数错误：{exc.errors()}"},
    )


@app.get("/health")
async def health():
    return {"status": "ok"}


app.include_router(api_router, prefix=settings.api_prefix)
app.include_router(stage_router)
app.mount("/demo/watch-assets", StaticFiles(directory=ASSETS.parents[1]), name="watch-assets")
