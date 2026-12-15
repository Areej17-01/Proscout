"""Pipeline API: plan, start, watch, cancel runs and read the agent message log."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.leads import get_current_user
from database.connection import get_db
from database.models import AgentMessage, Lead, PipelineRun, User
from orchestrator import runner
from orchestrator.graph import CHAIN, graph_mermaid
from orchestrator.nodes import STEP_AGENT, STEP_LABEL
from orchestrator.runner import PipelineError

lead_pipeline_router = APIRouter(prefix="/api/v1/leads", tags=["pipeline"])
pipeline_router = APIRouter(prefix="/api/v1/pipeline", tags=["pipeline"])


class RunRequest(BaseModel):
    contact_confirmed: bool = False
    trigger: Literal["manual", "signal", "resume"] = "manual"


class RunStarted(BaseModel):
    run_id: UUID
    status: str = "queued"


class RunStep(BaseModel):
    step: str
    agent: str
    label: str
    status: str
    reason: str | None = None
    error: str | None = None
    summary: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    duration_ms: int | None = None


class RunResponse(BaseModel):
    id: UUID
    lead_id: UUID
    campaign_id: UUID | None
    parent_run_id: UUID | None
    company_name: str | None = None
    contact_name: str | None = None
    trigger: str
    status: str
    start_at: str | None
    current_agent: str | None
    contact_confirmed: bool
    cancel_requested: bool
    steps: list[RunStep]
    input_required: dict[str, Any] | None
    summary: str | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None


class MessagePart(BaseModel):
    kind: str
    text: str | None = None
    data: Any = None


class AgentMessageResponse(BaseModel):
    messageId: UUID
    contextId: str
    taskId: str | None
    role: str
    kind: str
    state: str
    from_agent: str
    to_agent: str
    parts: list[MessagePart]
    metadata: dict[str, Any] | None
    created_at: datetime


class BudgetResponse(BaseModel):
    runs_today: int
    daily_cap: int
    running: int
    max_concurrent: int


def http_error(exc: PipelineError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


def duration_ms(run: PipelineRun) -> int | None:
    if run.started_at and run.finished_at:
        return int((run.finished_at - run.started_at).total_seconds() * 1000)
    return None


def to_run(run: PipelineRun, lead: Lead | None = None) -> RunResponse:
    return RunResponse(
        id=run.id,
        lead_id=run.lead_id,
        campaign_id=run.campaign_id,
        parent_run_id=run.parent_run_id,
        company_name=lead.company_name if lead else None,
        contact_name=lead.contact_name if lead else None,
        trigger=run.trigger,
        status=run.status,
        start_at=run.start_at,
        current_agent=run.current_agent,
        contact_confirmed=bool(run.contact_confirmed),
        cancel_requested=bool(run.cancel_requested),
        steps=[RunStep(**{k: v for k, v in s.items() if k in RunStep.model_fields}) for s in (run.steps or [])],
        input_required=run.input_required,
        summary=run.summary,
        error=run.error,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        duration_ms=duration_ms(run),
    )


async def owned_run(db: AsyncSession, user: User, run_id: UUID) -> tuple[PipelineRun, Lead | None]:
    row = (
        await db.execute(
            select(PipelineRun, Lead)
            .outerjoin(Lead, Lead.id == PipelineRun.lead_id)
            .where(PipelineRun.id == run_id, PipelineRun.user_id == user.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return row[0], row[1]


@lead_pipeline_router.get("/{lead_id}/pipeline/plan")
async def lead_plan(
    lead_id: UUID,
    contact_confirmed: bool = False,
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await runner.plan(user.id, lead_id, contact_confirmed)
    except PipelineError as exc:
        raise http_error(exc) from exc


@lead_pipeline_router.post("/{lead_id}/pipeline/run", status_code=202, response_model=RunStarted)
async def lead_run(
    lead_id: UUID,
    payload: RunRequest | None = None,
    user: User = Depends(get_current_user),
) -> RunStarted:
    payload = payload or RunRequest()
    try:
        run_id = await runner.start_run(user.id, lead_id, payload.trigger, payload.contact_confirmed)
    except PipelineError as exc:
        raise http_error(exc) from exc
    return RunStarted(run_id=run_id)


@pipeline_router.get("/plan")
async def new_lead_plan(user: User = Depends(get_current_user)) -> dict[str, Any]:
    """Plan for a lead that does not exist yet (shown before Approve & run)."""
    return await runner.plan(user.id, None)


@pipeline_router.get("/budget", response_model=BudgetResponse)
async def budget(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> BudgetResponse:
    return BudgetResponse(
        runs_today=await runner.runs_today(db, user.id),
        daily_cap=runner.daily_run_cap(),
        running=await runner.running_count(db, user.id),
        max_concurrent=runner.max_concurrent(),
    )


@pipeline_router.get("/graph")
async def graph(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "mermaid": graph_mermaid(),
        "nodes": [
            {"id": name, "agent": STEP_AGENT.get(name, "orchestrator"), "label": STEP_LABEL.get(name, "Finish")}
            for name in CHAIN
        ],
    }


@pipeline_router.get("/runs", response_model=list[RunResponse])
async def list_runs(
    lead_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[RunResponse]:
    query = (
        select(PipelineRun, Lead)
        .outerjoin(Lead, Lead.id == PipelineRun.lead_id)
        .where(PipelineRun.user_id == user.id)
        .order_by(PipelineRun.created_at.desc())
        .limit(limit)
    )
    if lead_id is not None:
        query = query.where(PipelineRun.lead_id == lead_id)
    rows = (await db.execute(query)).all()
    return [to_run(run, lead) for run, lead in rows]


@pipeline_router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> RunResponse:
    run, lead = await owned_run(db, user, run_id)
    return to_run(run, lead)


@pipeline_router.get("/runs/{run_id}/messages", response_model=list[AgentMessageResponse])
async def run_messages(
    run_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> list[AgentMessageResponse]:
    await owned_run(db, user, run_id)
    messages = (
        await db.scalars(
            select(AgentMessage)
            .where(AgentMessage.run_id == run_id, AgentMessage.user_id == user.id)
            .order_by(AgentMessage.created_at, AgentMessage.id)
        )
    ).all()
    return [
        AgentMessageResponse(
            messageId=m.id,
            contextId=m.context_id,
            taskId=m.task_id,
            role=m.role,
            kind=m.kind,
            state=m.state,
            from_agent=m.from_agent,
            to_agent=m.to_agent,
            parts=m.parts or [],
            metadata=m.meta,
            created_at=m.created_at,
        )
        for m in messages
    ]


@pipeline_router.post("/runs/{run_id}/cancel", response_model=RunResponse)
async def cancel(
    run_id: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> RunResponse:
    try:
        await runner.cancel_run(user.id, run_id)
    except PipelineError as exc:
        raise http_error(exc) from exc
    run, lead = await owned_run(db, user, run_id)
    await db.refresh(run)
    return to_run(run, lead)
