from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from proscout.api.routes import analytics, auth, campaigns, console, leads
from proscout.api.webhooks import calendly, fireflies, gmail, hubspot, whatsapp
from proscout.core.config import get_settings
from proscout.core.logger import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging("DEBUG" if settings.debug else "INFO")

    app = FastAPI(
        title=settings.app_name,
        description="Autonomous multi-agent GTM intelligence system.",
        version="0.1.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/healthz", tags=["system"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    @app.get("/", include_in_schema=False)
    async def root() -> RedirectResponse:
        return RedirectResponse(url="/app")

    app.include_router(campaigns.router, prefix=settings.api_prefix)
    app.include_router(leads.router, prefix=settings.api_prefix)
    app.include_router(analytics.router, prefix=settings.api_prefix)
    app.include_router(auth.router, prefix=settings.api_prefix)
    app.include_router(console.router, prefix=settings.api_prefix)
    app.include_router(hubspot.router, prefix=settings.api_prefix)
    app.include_router(calendly.router, prefix=settings.api_prefix)
    app.include_router(whatsapp.router, prefix=settings.api_prefix)
    app.include_router(gmail.router, prefix=settings.api_prefix)
    app.include_router(fireflies.router, prefix=settings.api_prefix)

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.exists():
        app.mount("/app", StaticFiles(directory=frontend_dir, html=True), name="frontend")

    return app


app = create_app()
