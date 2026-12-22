"""Plan, start and execute pipeline runs in the background.

Resume is done through pipeline_runs, not a LangGraph checkpointer: a paused run
ends with status input-required, and Continue starts a new run (trigger resume,
parent_run_id set) whose smart start skips everything already done.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, time
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from database.connection import AsyncSessionLocal
from database.models import Lead, PipelineRun
from orchestrator import nodes
from orchestrator.graph import compiled_graph
from orchestrator.state import PipelineState
from services.webhooks import emit_pipeline_event_bg

logger = logging.getLogger(__name__)

TRIGGERS = ("manual", "signal", "resume", "api", "a2a")  # api/a2a: Public API (Feature 23)
CREDIT_KEYS = ("apollo", "prospeo", "tavily", "openrouter_calls")
# "Up to" estimates per step. The researcher also searches Prospeo for a contact,
# so its Prospeo cost sits on the research step and find_contacts is skipped then.
STEP_CREDITS = {
    "research_company": {"apollo": 1, "prospeo": 3, "tavily": 2, "openrouter_calls": 1},
    "find_contacts": {"prospeo": 3},
    "choose_contact": {},
    "build_persona": {"tavily": 2, "openrouter_calls": 1},
    "write_message": {"openrouter_calls": 1},
}

_tasks: set[asyncio.Task] = set()
_user_locks: dict[UUID, asyncio.Lock] = {}


class PipelineError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(int(os.getenv(name, str(default))), minimum)
    except ValueError:
        return default


def daily_run_cap() -> int:
    return _env_int("PIPELINE_DAILY_RUN_CAP", 10)


def max_concurrent() -> int:
    return _env_int("PIPELINE_MAX_CONCURRENT", 2)


def utc_midnight() -> datetime:
    return datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)


async def runs_today(db: Any, user_id: UUID) -> int:
    return int(
        await db.scalar(
            select(func.count(PipelineRun.id)).where(
                PipelineRun.user_id == user_id, PipelineRun.created_at >= utc_midnight()
            )
        )
        or 0
    )


async def running_count(db: Any, user_id: UUID) -> int:
    return int(
        await db.scalar(
            select(func.count(PipelineRun.id)).where(
                PipelineRun.user_id == user_id, PipelineRun.status.in_(nodes.ACTIVE_STATUSES)
            )
        )
        or 0
    )


async def cache_exists(key: str) -> bool:
    """True when the agent's Redis cache already holds this key (no API spend)."""
    from agents.lead_researcher import close_redis_client, redis_client

    client = await redis_client()
    if client is None:
        return False
    try:
        return bool(await client.exists(key))
    except Exception:  # noqa: BLE001
        return False
    finally:
        await close_redis_client(client)


# ---------------------------------------------------------------- planning


def plan_steps(
    snap: dict[str, Any] | None, *, research_cached: bool = False, persona_cached: bool = False
) -> list[dict[str, Any]]:
    """snap=None plans for a brand-new lead (used before Approve & run)."""
    fresh = snap is None
    research_runs = fresh or not snap["has_profile"]
    steps: list[dict[str, Any]] = []
    for step in nodes.STEP_ORDER:
        if fresh:
            reason = "Handled during research" if step == "find_contacts" else None
        elif step == "find_contacts" and research_runs:
            reason = "Handled during research"
        else:
            reason = nodes.skip_reason(step, snap)
        credits = {key: 0 for key in CREDIT_KEYS}
        cached = (step == "research_company" and research_cached) or (step == "build_persona" and persona_cached)
        if reason is None and not cached:
            credits.update(STEP_CREDITS[step])
        steps.append(
            {
                "step": step,
                "agent": nodes.STEP_AGENT[step],
                "label": nodes.STEP_LABEL[step],
                "will_run": reason is None,
                "skip_reason": reason,
                "cached": cached and reason is None,
                "est_credits": credits,
            }
        )
    return steps


def plan_summary(steps: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {key: sum(s["est_credits"][key] for s in steps) for key in CREDIT_KEYS}
    start = next((s["step"] for s in steps if s["will_run"]), None)
    nothing = start is None
    writer = next(s for s in steps if s["step"] == "write_message")
    reason = None
    if nothing:
        reason = (
            "Nothing to run: the first email was already sent"
            if writer["skip_reason"] == "First email already sent"
            else "Nothing to run: drafts already exist"
        )
    return {"totals": totals, "start_at": start, "nothing_to_run": nothing, "nothing_reason": reason}


async def plan(user_id: UUID, lead_id: UUID | None, contact_confirmed: bool = False) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        snap = None
        if lead_id is not None:
            snap = await nodes.load_snapshot(db, user_id, lead_id)
            if snap is None:
                raise PipelineError(404, "Lead not found")
        used = await runs_today(db, user_id)
        running = await running_count(db, user_id)
        domain = None
        if snap is not None:
            from agents.lead_researcher import guess_domain, normalize_domain

            lead = snap["lead"]
            domain = normalize_domain(lead.company_domain) or guess_domain(lead.company_name)
    research_cached = bool(snap and not snap["has_profile"] and domain and await cache_exists(f"lead_research:v2:{domain}"))
    persona_cached = bool(snap and not snap["has_persona"] and await cache_exists(f"persona:{lead_id}"))
    steps = plan_steps(snap, research_cached=research_cached, persona_cached=persona_cached)
    return {
        "lead_id": str(lead_id) if lead_id else None,
        "contact_confirmed": contact_confirmed,
        "steps": steps,
        **plan_summary(steps),
        "runs_today": used,
        "daily_cap": daily_run_cap(),
        "running": running,
        "max_concurrent": max_concurrent(),
        "estimate_note": "Estimates are upper bounds (up to); cached data costs nothing.",
    }


# ---------------------------------------------------------------- start


async def start_run(
    user_id: UUID,
    lead_id: UUID,
    trigger: str = "manual",
    contact_confirmed: bool = False,
    parent_run_id: UUID | None = None,
) -> UUID:
    if trigger not in TRIGGERS:
        raise PipelineError(400, f"trigger must be one of {', '.join(TRIGGERS)}")
    lock = _user_locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        async with AsyncSessionLocal() as db:
            snap = await nodes.load_snapshot(db, user_id, lead_id)
            if snap is None:
                raise PipelineError(404, "Lead not found")
            lead: Lead = snap["lead"]
            active = await db.scalar(
                select(PipelineRun.id).where(
                    PipelineRun.lead_id == lead_id,
                    PipelineRun.user_id == user_id,
                    PipelineRun.status.in_(nodes.ACTIVE_STATUSES),
                ).limit(1)
            )
            if active is not None:
                raise PipelineError(409, "A pipeline run is already in progress for this lead")
            if lead.status == "researching":
                raise PipelineError(409, "This lead is being researched right now. Try again when it finishes.")
            summary = plan_summary(plan_steps(snap))
            if summary["nothing_to_run"]:
                raise PipelineError(409, summary["nothing_reason"])
            used, cap = await runs_today(db, user_id), daily_run_cap()
            if used >= cap:
                raise PipelineError(429, f"Daily pipeline run limit reached ({used} of {cap})")
            running, limit = await running_count(db, user_id), max_concurrent()
            if running >= limit:
                raise PipelineError(
                    429, f"{running} pipeline runs are already in progress (limit {limit}). Wait for one to finish."
                )
            if trigger == "resume" and parent_run_id is None:
                parent_run_id = await db.scalar(
                    select(PipelineRun.id)
                    .where(PipelineRun.lead_id == lead_id, PipelineRun.user_id == user_id)
                    .order_by(PipelineRun.created_at.desc())
                    .limit(1)
                )
            run = PipelineRun(
                user_id=user_id,
                lead_id=lead_id,
                campaign_id=lead.campaign_id,
                parent_run_id=parent_run_id,
                trigger=trigger,
                status="queued",
                start_at=summary["start_at"],
                contact_confirmed=bool(contact_confirmed),
                previous_lead_status=lead.status,
                steps=nodes.empty_steps(),
            )
            db.add(run)
            await db.commit()
            run_id = run.id

    task = asyncio.create_task(execute_run(run_id), name=f"pipeline-{run_id}")
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return run_id


# ---------------------------------------------------------------- execute


async def finalize_run(run_id: UUID, error_if_open: str) -> str | None:
    """Every run ends terminal with finished_at; leftover steps are closed out."""
    async with AsyncSessionLocal() as db:
        run = await db.get(PipelineRun, run_id)
        if run is None:
            return None
        if run.status in nodes.ACTIVE_STATUSES:
            run.status = "failed"
            run.error = run.error or error_if_open
            await nodes.restore_lead_status(db, run)
        closed = []
        for entry in run.steps or []:
            if entry.get("status") == "running":
                entry = {**entry, "status": "failed", "error": run.error or error_if_open, "finished_at": nodes.iso_now()}
            elif entry.get("status") == "pending":
                entry = {**entry, "status": "not_run"}
            closed.append(entry)
        run.steps = closed
        run.current_agent = None
        run.finished_at = run.finished_at or nodes.utc_now()
        await db.commit()
        status = run.status
    logger.info("[Pipeline] run=%s status=%s", run_id, status)
    emit_pipeline_event_bg(run_id, status)  # webhooks: pipeline.completed|failed|input_required
    return status


async def execute_run(run_id: UUID) -> None:
    try:
        async with AsyncSessionLocal() as db:
            run = await db.get(PipelineRun, run_id)
            if run is None or run.status != "queued":
                return
            if run.cancel_requested:
                run.status = "canceled"
                run.summary = "Canceled before it started"
                await db.commit()
                await finalize_run(run_id, "Canceled")
                return
            snap = await nodes.load_snapshot(db, run.user_id, run.lead_id)
            if snap is None:
                run.status = "failed"
                run.error = "Lead not found"
                await db.commit()
                await finalize_run(run_id, "Lead not found")
                return
            # Smart start on the data as it is now, not as it was when queued.
            steps = plan_steps(snap)
            start = plan_summary(steps)["start_at"] or "finish"
            run.status = "running"
            run.started_at = nodes.utc_now()
            run.start_at = start
            await db.commit()
            state: PipelineState = {
                "run_id": str(run.id),
                "user_id": str(run.user_id),
                "lead_id": str(run.lead_id),
                "campaign_id": str(run.campaign_id) if run.campaign_id else None,
                "contact_confirmed": bool(run.contact_confirmed),
                "start_at": start,
                "halt": False,
                "halt_status": None,
                "summary": None,
            }
        logger.info("[Pipeline] run=%s start_at=%s", run_id, start)
        for entry in steps:
            if entry["step"] == start:
                break
            await nodes.record_skip(state, entry["step"], entry["skip_reason"] or "Not needed")
        await compiled_graph().ainvoke(state, {"recursion_limit": 30})
    except asyncio.CancelledError:
        await asyncio.shield(finalize_run(run_id, "Interrupted by a server restart"))
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("[Pipeline] run=%s unexpected error", run_id)
        await finalize_run(run_id, f"Unexpected error: {exc.__class__.__name__}")
        return
    await finalize_run(run_id, "Pipeline stopped before finishing")


async def fail_stale_runs() -> int:
    """Startup hook: runs left queued/running by a previous process cannot resume."""
    async with AsyncSessionLocal() as db:
        ids = (
            await db.scalars(select(PipelineRun.id).where(PipelineRun.status.in_(nodes.ACTIVE_STATUSES)))
        ).all()
    for run_id in ids:
        await finalize_run(run_id, "Interrupted by a server restart")
    if ids:
        logger.info("[Pipeline] marked %s interrupted runs as failed", len(ids))
    return len(ids)


async def cancel_run(user_id: UUID, run_id: UUID) -> None:
    async with AsyncSessionLocal() as db:
        run = await db.scalar(select(PipelineRun).where(PipelineRun.id == run_id, PipelineRun.user_id == user_id))
        if run is None:
            raise PipelineError(404, "Run not found")
        if run.status not in nodes.ACTIVE_STATUSES:
            raise PipelineError(409, "This run already finished")
        run.cancel_requested = True
        await db.commit()


async def shutdown_runs() -> None:
    """App shutdown: cancel in-flight runs; execute_run marks each one failed."""
    tasks = list(_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
