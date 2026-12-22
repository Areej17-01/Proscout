"""Analytics API (Feature 20). Read-only; every query is scoped to the signed-in user.

The older /api/v1/analytics/summary route (proscout/api/routes/analytics.py) is left as it is.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.leads import get_current_user
from database.connection import get_db
from database.models import Campaign, User
from services.analytics import queries
from services.analytics.demo_seed import DemoExists, remove_demo, seed_demo
from services.analytics.stats import cache
from services.sequence_service import dev_mode

logger = logging.getLogger(__name__)

analytics_router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])
CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


async def scope_params(
    user: CurrentUser,
    db: Db,
    days: Annotated[int, Query(description="7, 30 or 90")] = 30,
    campaign_id: UUID | None = None,
    mode: Annotated[Literal["auto", "all", "live", "test"], Query()] = "auto",
    include_demo: bool = False,
) -> queries.Scope:
    if days not in queries.DAYS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="days must be 7, 30 or 90")
    if campaign_id is not None:
        owned = await db.get(Campaign, campaign_id)
        if owned is None or owned.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    return queries.Scope(user_id=user.id, days=days, campaign_id=campaign_id, mode=mode, include_demo=include_demo)


ScopeDep = Annotated[queries.Scope, Depends(scope_params)]


async def cached(
    endpoint: str,
    key: tuple,
    fresh: bool,
    build: Callable[[], Awaitable[dict[str, Any]]],
    log: str,
) -> dict[str, Any]:
    started = perf_counter()
    hit = None if fresh else cache.get(key)
    result = {**hit, "cached": True} if hit is not None else await build()
    if hit is None:
        cache.set(key, result)
    logger.info("[Analytics] %s %s cached=%s %dms", endpoint, log, hit is not None, (perf_counter() - started) * 1000)
    return result


def _log(scope: queries.Scope) -> str:
    return f"user={scope.user_id} days={scope.days} mode={scope.mode}"


def _endpoint(name: str, fn: Callable[[AsyncSession, queries.Scope], Awaitable[dict[str, Any]]]) -> None:
    async def handler(scope: ScopeDep, db: Db, fresh: bool = False) -> dict[str, Any]:
        return await cached(name, scope.cache_key(name), fresh, lambda: fn(db, scope), _log(scope))

    handler.__name__ = f"analytics_{name}"
    analytics_router.add_api_route(f"/{name}", handler, methods=["GET"], name=f"analytics_{name}")


for _name, _fn in (
    ("overview", queries.overview),
    ("campaigns", queries.campaigns),
    ("messages", queries.messages),
    ("scoring", queries.scoring),
    ("agents", queries.agents),
    ("signals", queries.signals),
):
    _endpoint(_name, _fn)


@analytics_router.get("/activity")
async def analytics_activity(
    user: CurrentUser,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    include_demo: bool = False,
    fresh: bool = False,
) -> dict[str, Any]:
    key = (str(user.id), "activity", limit, include_demo)
    return await cached(
        "activity", key, fresh, lambda: queries.activity(db, user.id, include_demo, limit),
        f"user={user.id} days=- mode=-",
    )


@analytics_router.get("/agent-status")
async def analytics_agent_status(user: CurrentUser, db: Db, include_demo: bool = False) -> dict[str, Any]:
    # Polled every 10 s by the Agents page; not cached so the Running badge is current.
    started = perf_counter()
    result = await queries.agent_status(db, user.id, include_demo)
    logger.info("[Analytics] agent-status user=%s days=- mode=- cached=False %dms", user.id, (perf_counter() - started) * 1000)
    return result


# ------------------------------------------------------------------ dev only


def require_dev() -> None:
    if not dev_mode():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


dev_analytics_router = APIRouter(prefix="/api/v1/dev/analytics", tags=["dev"], dependencies=[Depends(require_dev)])


@dev_analytics_router.post("/demo")
async def add_demo(user: CurrentUser) -> dict[str, Any]:
    try:
        counts = await seed_demo(user.id)
    except DemoExists as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    cache.clear_user(user.id)
    logger.info("[Analytics] demo data added user=%s", user.id)
    return {"added": counts}


@dev_analytics_router.delete("/demo")
async def delete_demo(user: CurrentUser) -> dict[str, Any]:
    counts = await remove_demo(user.id)
    cache.clear_user(user.id)
    logger.info("[Analytics] demo data removed user=%s", user.id)
    return {"removed": counts}
