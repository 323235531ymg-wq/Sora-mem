import asyncio
import os
import shutil
import tempfile
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from app.auth.middleware import AuthMiddleware
from app.database import engine, Base
from app import models
from app import ws
from app.scheduler import (
    catch_up_memory_decay_if_needed,
    recover_memory_sources_on_startup,
    scheduler,
    start_scheduler,
    shutdown_scheduler,
)
from app.routers.diary import recover_diary_generation_tasks_on_startup
from pathlib import Path

# 2026-07-17: on_event("startup"/"shutdown") 已被 FastAPI 弃用，迁移到 lifespan
@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await catch_up_memory_decay_if_needed()
    await recover_memory_sources_on_startup()
    await recover_diary_generation_tasks_on_startup()
    start_scheduler()
    yield
    shutdown_scheduler()


app = FastAPI(
    title="Sora Backend API",
    description="Sora 2.0 - AI companion backend",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(AuthMiddleware)

_default_cors = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173,http://localhost,https://localhost,capacitor://localhost"
_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", _default_cors).split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app.routers import conversations, memories, diary, projects, project_files, tools, admin, push, moments, daily_signals, auth, sync, books, annotations
from app.routers import artifacts as artifacts_router
app.include_router(auth.router)
app.include_router(conversations.router)
app.include_router(memories.router)
app.include_router(diary.router)
app.include_router(projects.router)
app.include_router(project_files.router)
app.include_router(tools.router)
app.include_router(admin.router)
app.include_router(push.router)
app.include_router(moments.router)
app.include_router(daily_signals.router)
app.include_router(sync.router)
app.include_router(artifacts_router.router)
app.include_router(books.router)
app.include_router(annotations.router)
UPLOADS_DIR = Path("/root/sora/backend/uploads")
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")

app.include_router(ws.router)

@app.get("/")
async def root():
    return {"status": "ok", "message": "Sora 2.0 Backend is running 🐆"}

@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.get("/health/ready")
async def readiness():
    checks = {}
    ready = True

    started = perf_counter()
    try:
        async with asyncio.timeout(2):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        checks["database"] = {
            "status": "ok",
            "latency_ms": round((perf_counter() - started) * 1000, 1),
        }
    except Exception:
        ready = False
        checks["database"] = {"status": "error"}

    expected_jobs = {
        "daily_diary",
        "weekly_diary",
        "monthly_diary",
        "yearly_diary",
        "proactive_message",
        "daily_weather_refresh",
        "draft_attachments_cleanup",
        "auth_records_cleanup",
        "moment_image_cleanup",
        "attachment_image_cleanup",
        "artifact_cleanup",
        "memory_decay",
        "memory_embedding_backfill",
        "memory_source_recovery",
        "memory_consolidation_retry",
        "pending_choice_recovery",
    }
    scheduled_jobs = {job.id for job in scheduler.get_jobs()} if scheduler.running else set()
    missing_jobs = sorted(expected_jobs - scheduled_jobs)
    if not scheduler.running or missing_jobs:
        ready = False
    checks["scheduler"] = {
        "status": "ok" if scheduler.running and not missing_jobs else "error",
        "jobs": len(scheduled_jobs),
        "missing_jobs": missing_jobs,
    }

    try:
        with tempfile.NamedTemporaryFile(dir=UPLOADS_DIR, prefix=".health-", delete=True):
            pass
        checks["uploads"] = {"status": "ok"}
    except OSError:
        ready = False
        checks["uploads"] = {"status": "error"}

    disk = shutil.disk_usage("/")
    free_percent = disk.free / disk.total * 100
    disk_ok = disk.free >= 1024**3 and free_percent >= 10
    if not disk_ok:
        ready = False
    checks["disk"] = {
        "status": "ok" if disk_ok else "error",
        "free_gb": round(disk.free / 1024**3, 1),
        "free_percent": round(free_percent, 1),
    }

    payload = {"status": "healthy" if ready else "unhealthy", "checks": checks}
    return JSONResponse(payload, status_code=200 if ready else 503)
