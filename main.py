import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from api.campaigns import router as campaigns_router
from api.health import router as health_router
from api.leads import router as leads_router
from api.messages import email_router, lead_messages_router, messages_router, suppressions_router
from api.sequences import (
    followup_messages_router,
    followups_router,
    lead_sequence_router,
    sequences_router,
)
from api.unsubscribe import router as unsubscribe_router
from services.sequence_service import scheduler_enabled
from workers.scheduler import scheduler_loop
from proscout.api.routes import analytics, auth, console

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("Revela API started, database connected")
    scheduler_task = None
    if scheduler_enabled():
        scheduler_task = asyncio.create_task(scheduler_loop(), name="followup-scheduler")
    else:
        logger.info("[Scheduler] disabled (SCHEDULER_ENABLED is not true)")
    yield
    if scheduler_task is not None:
        scheduler_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await scheduler_task


app = FastAPI(title="Revela API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:8000", "http://localhost:8001"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(campaigns_router)
app.include_router(analytics.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(console.router, prefix="/api/v1")
app.include_router(leads_router)
app.include_router(lead_messages_router)
app.include_router(messages_router)
app.include_router(email_router)
app.include_router(suppressions_router)
app.include_router(unsubscribe_router)
app.include_router(lead_sequence_router)
app.include_router(followups_router)
app.include_router(sequences_router)
app.include_router(followup_messages_router)


@app.get("/healthz", tags=["system"])
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "Revela API"}


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/app")


frontend_dir = Path(__file__).resolve().parent / "frontend"
if frontend_dir.exists():
    app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="frontend")
