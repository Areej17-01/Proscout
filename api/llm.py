"""AI provider status. Clerk-authenticated. Keys are never returned.

GET  /api/v1/llm/status
POST /api/v1/llm/test     one tiny call to the active provider
"""

from time import perf_counter
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from api.leads import get_current_user
from database.models import User
from integrations import llm_client

llm_router = APIRouter(prefix="/api/v1/llm", tags=["llm"])

CurrentUser = Annotated[User, Depends(get_current_user)]


@llm_router.get("/status")
async def get_llm_status(_: CurrentUser) -> dict[str, Any]:
    return llm_client.status()


@llm_router.post("/test")
async def test_llm(_: CurrentUser) -> dict[str, Any]:
    started = perf_counter()
    try:
        await llm_client.complete("Return only JSON.", 'Return exactly {"ok": true}', temperature=0, timeout=30)
    except llm_client.LLMError as exc:
        return {"ok": False, "error": str(exc), "seconds": round(perf_counter() - started, 1)}
    return {"ok": True, "error": None, "seconds": round(perf_counter() - started, 1)}
