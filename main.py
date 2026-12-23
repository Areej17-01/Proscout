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
from api.hubspot import lead_hubspot_router, router as hubspot_router
from api.integrations import router as integrations_router
from api.notion import campaign_playbook_router, integration_router as notion_integration_router, notion_router, playbooks_router
from api.leads import router as leads_router
from api.signals import campaign_signals_router, dev_signals_router, signals_router
from api.pipeline import lead_pipeline_router, pipeline_router
from api.messages import email_router, lead_messages_router, messages_router, suppressions_router
from api.sequences import (
    followup_messages_router,
    followups_router,
    lead_sequence_router,
    sequences_router,
)
from api.unsubscribe import router as unsubscribe_router
from api.webhooks_resend import router as resend_webhook_router
from api.email_tracking import dev_webhooks_router, email_tracking_router
from api.llm import llm_router
from api.loss_reports import dev_loss_router, insights_router, lead_loss_router, loss_reports_router
from api.memory import lead_memory_router, memory_router
from api.analytics import analytics_router, dev_analytics_router
from api.evaluation import evals_router, lead_eval_router, lessons_router, memory_eval_router
from api.whatsapp import dev_whatsapp_router, integration_router as whatsapp_integration_router, lead_whatsapp_router
from api.webhooks_twilio import router as twilio_webhook_router
from api.a2a import router as a2a_router
from api.developers import router as developers_router
from api.oauth import router as oauth_router
from api.public_api import public_app
from services.api_keys import flush_all_usage
from services.webhooks import delivery_enabled as webhook_delivery_enabled, webhook_delivery_loop
from evaluation.runner import fail_stale_runs as fail_stale_eval_runs, shutdown_runs as shutdown_eval_runs
from services.sequence_service import scheduler_enabled
from workers.scheduler import scheduler_loop
from services.signal_service import autoscan_enabled as signal_autoscan_enabled
from workers.signal_scheduler import signal_scheduler_loop
from orchestrator.runner import fail_stale_runs, shutdown_runs
from proscout.api.routes import analytics, auth, console

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    logger.info("Revela API started, database connected")
    try:
        await fail_stale_runs()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Pipeline] could not check for interrupted runs: %s", exc)
    try:
        await fail_stale_eval_runs()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Eval] could not check for interrupted runs: %s", type(exc).__name__)
    scheduler_task = None
    if scheduler_enabled():
        scheduler_task = asyncio.create_task(scheduler_loop(), name="followup-scheduler")
    else:
        logger.info("[Scheduler] disabled (SCHEDULER_ENABLED is not true)")
    signal_task = None
    if signal_autoscan_enabled():
        signal_task = asyncio.create_task(signal_scheduler_loop(), name="signal-scheduler")
    else:
        logger.info("[Signals] auto-scan disabled (SIGNAL_AUTOSCAN_ENABLED is not true)")
    webhook_task = None
    if webhook_delivery_enabled():
        webhook_task = asyncio.create_task(webhook_delivery_loop(), name="webhook-delivery")
    else:
        logger.info("[Webhook] delivery disabled (WEBHOOK_DELIVERY_ENABLED is not true)")
    yield
    await shutdown_runs()
    await shutdown_eval_runs()
    for task in (scheduler_task, signal_task, webhook_task):
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    try:
        await flush_all_usage()
    except Exception as exc:  # noqa: BLE001
        logger.info("[PublicAPI] could not save key usage at shutdown: %s", type(exc).__name__)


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
app.include_router(integrations_router)
app.include_router(hubspot_router)
app.include_router(lead_hubspot_router)
app.include_router(notion_integration_router)
app.include_router(notion_router)
app.include_router(playbooks_router)
app.include_router(campaign_playbook_router)
app.include_router(campaign_signals_router)
app.include_router(signals_router)
app.include_router(dev_signals_router)
app.include_router(lead_pipeline_router)
app.include_router(pipeline_router)
app.include_router(resend_webhook_router)
app.include_router(email_tracking_router)
app.include_router(dev_webhooks_router)
app.include_router(lead_memory_router)
app.include_router(memory_router)
app.include_router(llm_router)
app.include_router(lead_loss_router)
app.include_router(loss_reports_router)
app.include_router(insights_router)
app.include_router(dev_loss_router)
app.include_router(analytics_router)
app.include_router(dev_analytics_router)
app.include_router(evals_router)
app.include_router(lessons_router)
app.include_router(lead_eval_router)
app.include_router(memory_eval_router)
app.include_router(whatsapp_integration_router)
app.include_router(lead_whatsapp_router)
app.include_router(dev_whatsapp_router)
app.include_router(twilio_webhook_router)
app.include_router(developers_router)
app.include_router(oauth_router)  # one-click Connect for Slack, HubSpot, Notion
app.include_router(a2a_router)  # /.well-known/agent-card.json and POST /a2a
app.mount("/api/public", public_app)  # Public API sub-app with its own docs at /api/public/docs


@app.get("/healthz", tags=["system"])
async def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "Revela API"}


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/app")


frontend_dir = Path(__file__).resolve().parent / "frontend"
if frontend_dir.exists():
    app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="frontend")
