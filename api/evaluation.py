"""Evaluation framework API (Feature 21). Clerk-authenticated, everything scoped to the user.

GET    /api/v1/evals/overview
POST   /api/v1/evals/seed
GET    /api/v1/evals/cases            PATCH/DELETE /api/v1/evals/cases/{id}
POST   /api/v1/leads/{lead_id}/eval-case
POST   /api/v1/memory/{item_id}/eval-case
GET    /api/v1/evals/plan
POST   /api/v1/evals/runs             GET /api/v1/evals/runs, /runs/{id}, /runs/{id}/results
POST   /api/v1/evals/runs/{id}/cancel, /runs/{id}/baseline      PATCH /api/v1/evals/runs/{id}
GET    /api/v1/evals/compare
GET    /api/v1/evals/calibration/queue, /calibration/stats     POST /calibration/ratings
GET    /api/v1/lessons                POST /api/v1/lessons/suggest, /api/v1/lessons    PATCH /api/v1/lessons/{id}
"""

from __future__ import annotations

import hashlib
import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from api.leads import get_current_user
from database.connection import AsyncSessionLocal
from database.models import Campaign, CampaignPlaybook, Lead, LeadProfile, MemoryItem, Playbook, User
from evaluation import llm, runner
from evaluation.harness import EVAL_PREFIX, LEAD_FIELDS
from evaluation.lessons import LessonError, MAX_APPROVED, create_manual, suggest_lessons, update_lesson
from evaluation.metrics import bootstrap_mean_ci, mae, spearman, spearman_ci
from evaluation.models import CASE_SOURCES, SUITES, EvalCase, EvalHumanRating, EvalResult, EvalRun, WritingLesson
from evaluation.runner import EvalError
from services.analytics.stats import rate_block
from services.memory_service import INTENTS, SENTIMENTS

logger = logging.getLogger(__name__)

evals_router = APIRouter(prefix="/api/v1/evals", tags=["evaluation"])
lessons_router = APIRouter(prefix="/api/v1/lessons", tags=["evaluation"])
lead_eval_router = APIRouter(prefix="/api/v1/leads", tags=["evaluation"])
memory_eval_router = APIRouter(prefix="/api/v1/memory", tags=["evaluation"])

CurrentUser = Annotated[User, Depends(get_current_user)]
CALIBRATED_N = 10
CALIBRATION_CAVEAT = (
    "Agreement between you and the judge on your own emails. With few ratings the interval is wide; "
    "a low rho means the judge's scores should not be trusted yet."
)
RECENT_WRITER_RUNS = 5


def _raise(exc: EvalError | LessonError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


# ------------------------------------------------------------------ serializers


def _key_metrics(run: EvalRun) -> dict[str, Any]:
    m = run.metrics or {}
    if run.suite == "writer":
        return {"overall": m.get("overall"), "all_rules": m.get("all_rules")}
    if run.suite == "reply_intent":
        return {"accuracy": m.get("accuracy"), "macro_f1": m.get("macro_f1")}
    return {"recall": m.get("recall"), "precision": m.get("precision")}


def _run_out(run: EvalRun, baseline: EvalRun | None = None, full: bool = False) -> dict[str, Any]:
    out = {
        "id": str(run.id),
        "suite": run.suite,
        "status": run.status,
        "label": run.label,
        "baseline": run.baseline,
        "config": run.config or {},
        "progress_done": run.progress_done,
        "progress_total": run.progress_total,
        "n_cases": run.n_cases,
        "n_items": run.n_items,
        "llm_calls": run.llm_calls,
        "cancel_requested": run.cancel_requested,
        "error": run.error,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "key_metrics": _key_metrics(run),
        **runner.changed_since(run, baseline),
    }
    if full:
        out["metrics"] = run.metrics
    return out


def _case_out(case: EvalCase) -> dict[str, Any]:
    return {
        "id": str(case.id), "suite": case.suite, "name": case.name, "source": case.source,
        "tags": case.tags or [], "active": case.active, "input": case.input, "expected": case.expected,
        "created_at": _iso(case.created_at),
    }


def _lesson_out(row: WritingLesson) -> dict[str, Any]:
    return {
        "id": str(row.id), "text": row.text, "kind": row.kind, "status": row.status, "source": row.source,
        "template_key": row.template_key, "evidence": row.evidence or {},
        "created_at": _iso(row.created_at), "decided_at": _iso(row.decided_at),
    }


# ------------------------------------------------------------------ overview and cases


@evals_router.get("/overview")
async def overview(user: CurrentUser) -> dict[str, Any]:
    suites = []
    async with AsyncSessionLocal() as db:
        counts = dict((await db.execute(
            select(EvalCase.suite, func.count(EvalCase.id))
            .where(EvalCase.user_id == user.id, EvalCase.active.is_(True))
            .group_by(EvalCase.suite)
        )).all())
        for suite in SUITES:
            last = await db.scalar(
                select(EvalRun).where(EvalRun.user_id == user.id, EvalRun.suite == suite)
                .order_by(EvalRun.created_at.desc()).limit(1)
            )
            base = await db.scalar(
                select(EvalRun).where(EvalRun.user_id == user.id, EvalRun.suite == suite, EvalRun.baseline.is_(True))
            )
            suites.append({
                "suite": suite,
                "label": runner.SUITE_LABELS[suite],
                "cases_active": int(counts.get(suite, 0)),
                "last_run": _run_out(last, base) if last else None,
                "baseline_run": _run_out(base) if base else None,
            })
    return {
        "suites": suites,
        "generator_model": llm.generator_model(),
        "judge_model": llm.judge_model(),
        "judge_same_as_generator": llm.judge_same_as_generator(),
        "judge_setup_error": llm.judge_setup_error(),
        "runs_today": await runner.runs_today(user.id),
        "daily_cap": runner.daily_cap(),
        "max_lessons": MAX_APPROVED,
    }


@evals_router.post("/seed")
async def seed(user: CurrentUser) -> dict[str, Any]:
    added = await runner.seed_cases(user.id)
    return {"added": added, "total_added": sum(added.values())}


@evals_router.get("/cases")
async def list_cases(
    user: CurrentUser,
    suite: str | None = None,
    source: str | None = None,
    active: bool | None = None,
) -> dict[str, Any]:
    query = select(EvalCase).where(EvalCase.user_id == user.id)
    if suite:
        query = query.where(EvalCase.suite == suite)
    if source:
        query = query.where(EvalCase.source == source)
    if active is not None:
        query = query.where(EvalCase.active.is_(active))
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(query.order_by(EvalCase.suite, EvalCase.created_at, EvalCase.name))).all()
    return {"items": [_case_out(r) for r in rows], "total": len(rows)}


class CasePatch(BaseModel):
    active: bool | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    tags: list[str] | None = None
    expected: dict[str, Any] | None = None


async def _owned_case(db: Any, user_id: UUID, case_id: UUID) -> EvalCase:
    row = await db.scalar(select(EvalCase).where(EvalCase.id == case_id, EvalCase.user_id == user_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Case not found")
    return row


@evals_router.patch("/cases/{case_id}")
async def patch_case(case_id: UUID, body: CasePatch, user: CurrentUser) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        row = await _owned_case(db, user.id, case_id)
        for field in ("active", "name", "tags", "expected"):
            value = getattr(body, field)
            if value is not None:
                setattr(row, field, value.strip() if isinstance(value, str) else value)
        try:
            await db.commit()
        except IntegrityError:
            raise HTTPException(status_code=409, detail="A case with this name already exists in the suite") from None
        return _case_out(row)


@evals_router.delete("/cases/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_case(case_id: UUID, user: CurrentUser) -> None:
    async with AsyncSessionLocal() as db:
        row = await _owned_case(db, user.id, case_id)
        await db.delete(row)
        await db.commit()


async def _unique_name(db: Any, user_id: UUID, suite: str, base: str) -> str:
    base = base[:180]
    names = set(await db.scalars(
        select(EvalCase.name).where(EvalCase.user_id == user_id, EvalCase.suite == suite, EvalCase.name.like(f"{base}%"))
    ))
    if base not in names:
        return base
    n = 2
    while f"{base} ({n})" in names:
        n += 1
    return f"{base} ({n})"


@lead_eval_router.post("/{lead_id}/eval-case", status_code=status.HTTP_201_CREATED)
async def lead_eval_case(lead_id: UUID, user: CurrentUser) -> dict[str, Any]:
    """Snapshot a real lead as a writer case. The contact's email address is not copied."""
    async with AsyncSessionLocal() as db:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user.id))
        if lead is None:
            raise HTTPException(status_code=404, detail="Lead not found")
        profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
        persona = profile.persona_profile if profile and isinstance(profile.persona_profile, dict) else None
        if not profile or not persona:
            raise HTTPException(status_code=400, detail="This lead needs research and a persona before it can be an evaluation case")
        if not lead.contact_name:
            raise HTTPException(status_code=400, detail="This lead has no contact yet")
        campaign = await db.get(Campaign, lead.campaign_id) if lead.campaign_id else None
        playbook = None
        if campaign:
            book = await db.scalar(
                select(Playbook).join(CampaignPlaybook, CampaignPlaybook.playbook_id == Playbook.id)
                .where(CampaignPlaybook.campaign_id == campaign.id, Playbook.user_id == user.id)
            )
            if book and (book.content_text or book.digest):
                playbook = {"title": book.title, "digest": book.digest, "text": (book.content_text or "")[:12000]}
        case_input = {
            "lead": {key: getattr(lead, key) for key in LEAD_FIELDS},
            "enrichment": profile.raw_enrichment or {},
            "persona": persona,
            "tech_stack": profile.tech_stack or [],
            "pain_signals": profile.pain_signals or [],
            "campaign": {
                "name": campaign.name if campaign else None,
                "icp": campaign.icp_description if campaign else None,
                "description": campaign.description if campaign else None,
                "target_titles": [],
            },
            "playbook": playbook,
        }
        name = await _unique_name(db, user.id, "writer", f"{lead.company_name} - {lead.contact_title or 'contact'}")
        row = EvalCase(
            user_id=user.id, suite="writer", name=name, source="lead_snapshot",
            tags=["snapshot", (lead.industry or "unknown").lower()[:40]], input=case_input, expected=None,
        )
        db.add(row)
        await db.commit()
        return _case_out(row)


class ReplyCaseBody(BaseModel):
    label_intent: str
    label_sentiment: str | None = None


@memory_eval_router.post("/{item_id}/eval-case", status_code=status.HTTP_201_CREATED)
async def memory_eval_case(item_id: UUID, body: ReplyCaseBody, user: CurrentUser) -> dict[str, Any]:
    """A reply_intent case from a logged reply, labeled by the user (their label is the ground truth)."""
    if body.label_intent not in INTENTS:
        raise HTTPException(status_code=422, detail=f"Intent must be one of: {', '.join(INTENTS)}")
    if body.label_sentiment and body.label_sentiment not in SENTIMENTS:
        raise HTTPException(status_code=422, detail=f"Sentiment must be one of: {', '.join(SENTIMENTS)}")
    async with AsyncSessionLocal() as db:
        item = await db.scalar(select(MemoryItem).where(MemoryItem.id == item_id, MemoryItem.user_id == user.id))
        if item is None:
            raise HTTPException(status_code=404, detail="Memory item not found")
        if item.kind != "reply":
            raise HTTPException(status_code=400, detail="Only replies can become reply intent cases")
        expected = {"intent": body.label_intent}
        if body.label_sentiment:
            expected["sentiment"] = body.label_sentiment
        model_intent = (item.meta or {}).get("intent")
        name = await _unique_name(db, user.id, "reply_intent", f"reply {str(item.id)[:8]}")
        row = EvalCase(
            user_id=user.id, suite="reply_intent", name=name, source="reply_log",
            tags=["real_reply"] + (["model_disagreed"] if model_intent and model_intent != body.label_intent else []),
            input={"text": item.text}, expected=expected,
        )
        db.add(row)
        await db.commit()
        return _case_out(row)


# ------------------------------------------------------------------ runs


@evals_router.get("/plan")
async def get_plan(user: CurrentUser, suite: str = Query(...)) -> dict[str, Any]:
    try:
        return await runner.plan(user.id, suite)
    except EvalError as exc:
        _raise(exc)


class RunBody(BaseModel):
    suite: str
    label: str | None = Field(default=None, max_length=120)


@evals_router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_run(body: RunBody, user: CurrentUser) -> dict[str, Any]:
    try:
        run_id = await runner.start_run(user.id, body.suite, body.label)
    except EvalError as exc:
        _raise(exc)
    return {"run_id": str(run_id)}


@evals_router.get("/runs")
async def list_runs(
    user: CurrentUser, suite: str | None = None, limit: int = Query(default=30, ge=1, le=100)
) -> dict[str, Any]:
    query = select(EvalRun).where(EvalRun.user_id == user.id)
    if suite:
        query = query.where(EvalRun.suite == suite)
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(query.order_by(EvalRun.created_at.desc()).limit(limit))).all()
        bases = {
            r.suite: r for r in (await db.scalars(
                select(EvalRun).where(EvalRun.user_id == user.id, EvalRun.baseline.is_(True))
            )).all()
        }
    return {"items": [_run_out(r, bases.get(r.suite)) for r in rows]}


@evals_router.get("/runs/{run_id}")
async def get_run(run_id: UUID, user: CurrentUser) -> dict[str, Any]:
    try:
        run = await runner.owned_run(user.id, run_id)
    except EvalError as exc:
        _raise(exc)
    base = await runner.baseline_run(user.id, run.suite)
    return _run_out(run, base, full=True)


def _result_out(r: dict[str, Any], suite: str) -> dict[str, Any]:
    out = {
        "id": str(r["id"]), "case_id": str(r["case_id"]) if r["case_id"] else None, "case_name": r["case_name"],
        "item_key": r["item_key"], "output": r["output"], "error": r["error"],
        "predicted": r["predicted"], "correct": r["correct"], "expected": r["expected"],
    }
    if suite == "writer":
        rules = r.get("rule_results") or {}
        out.update(
            rule_results=rules, judge=r["judge"], overall=r["overall"],
            gate_false_negative=bool((r.get("output") or {}).get("writer_gate_passed") is True and rules and not rules.get("all_passed")),
        )
    return out


@evals_router.get("/runs/{run_id}/results")
async def run_results(
    run_id: UUID,
    user: CurrentUser,
    worst: str = Query(default="all", pattern="^(5|all)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    try:
        run = await runner.owned_run(user.id, run_id)
    except EvalError as exc:
        _raise(exc)
    results = await runner.result_dicts(run.id)
    if worst == "5":
        if run.suite == "writer":
            ranked = [r for r in results if r["overall"] is not None]
            ranked.sort(key=lambda r: (r["overall"], (r.get("rule_results") or {}).get("passed", 0)))
            results = ranked[:5]
        else:
            results = [r for r in results if r["correct"] is False][:5]
        return {"items": [_result_out(r, run.suite) for r in results], "total": len(results)}
    page = results[offset: offset + limit]
    return {"items": [_result_out(r, run.suite) for r in page], "total": len(results)}


@evals_router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: UUID, user: CurrentUser) -> dict[str, Any]:
    try:
        await runner.request_cancel(user.id, run_id)
    except EvalError as exc:
        _raise(exc)
    return {"cancel_requested": True}


@evals_router.post("/runs/{run_id}/baseline")
async def baseline(run_id: UUID, user: CurrentUser) -> dict[str, Any]:
    try:
        await runner.set_baseline(user.id, run_id)
    except EvalError as exc:
        _raise(exc)
    return {"baseline": True}


class RunPatch(BaseModel):
    label: str | None = Field(default=None, max_length=120)


@evals_router.patch("/runs/{run_id}")
async def patch_run(run_id: UUID, body: RunPatch, user: CurrentUser) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        run = await db.scalar(select(EvalRun).where(EvalRun.id == run_id, EvalRun.user_id == user.id))
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        run.label = (body.label or "").strip() or None
        await db.commit()
        return _run_out(run)


@evals_router.get("/compare")
async def compare(user: CurrentUser, run: UUID = Query(...), baseline: UUID | None = None) -> dict[str, Any]:
    try:
        return await runner.compare_runs(user.id, run, baseline)
    except EvalError as exc:
        _raise(exc)


# ------------------------------------------------------------------ calibration


def _brief(case_input: dict[str, Any]) -> dict[str, Any]:
    lead = case_input.get("lead") or {}
    raw = case_input.get("enrichment") or {}
    persona = case_input.get("persona") or {}
    style = persona.get("communication_style") if isinstance(persona.get("communication_style"), dict) else {}
    campaign = case_input.get("campaign") or {}
    return {
        "company": lead.get("company_name"),
        "industry": raw.get("industry") or lead.get("industry"),
        "company_size": raw.get("company_size") or lead.get("company_size"),
        "contact_title": lead.get("contact_title"),
        "summary": raw.get("company_summary"),
        "signal": raw.get("recent_signal_summary"),
        "persona_tone": style.get("tone"),
        "email_donts": persona.get("email_donts") or [],
        "offer": campaign.get("description"),
        "has_playbook": bool(case_input.get("playbook")),
    }


@evals_router.get("/calibration/queue")
async def calibration_queue(user: CurrentUser, limit: int = Query(default=5, ge=1, le=20)) -> dict[str, Any]:
    """Unrated writer outputs in a stable shuffled order. Blind: never includes the judge's scores."""
    async with AsyncSessionLocal() as db:
        run_ids = list(await db.scalars(
            select(EvalRun.id).where(EvalRun.user_id == user.id, EvalRun.suite == "writer", EvalRun.status.in_(("completed", "canceled")))
            .order_by(EvalRun.created_at.desc()).limit(RECENT_WRITER_RUNS)
        ))
        if not run_ids:
            return {"items": [], "remaining": 0}
        rated = select(EvalHumanRating.result_id).where(EvalHumanRating.user_id == user.id)
        rows = (await db.execute(
            select(EvalResult.id, EvalResult.item_key, EvalResult.output, EvalCase.input)
            .join(EvalCase, EvalCase.id == EvalResult.case_id)
            .where(EvalResult.run_id.in_(run_ids), EvalResult.overall.is_not(None), EvalResult.id.not_in(rated))
        )).all()
    salt = str(user.id)
    rows = sorted(rows, key=lambda r: hashlib.sha256(f"{salt}:{r.id}".encode()).hexdigest())
    return {
        "items": [
            {
                "result_id": str(r.id),
                "brief": _brief(r.input or {}),
                "subject": (r.output or {}).get("subject"),
                "body": (r.output or {}).get("body"),
            }
            for r in rows[:limit]
        ],
        "remaining": len(rows),
    }


class RatingBody(BaseModel):
    result_id: UUID
    overall: int = Field(ge=1, le=5)
    would_send: Literal["yes", "edit", "no"]
    notes: str | None = Field(default=None, max_length=1000)


@evals_router.post("/calibration/ratings", status_code=status.HTTP_201_CREATED)
async def rate(body: RatingBody, user: CurrentUser) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        owned = await db.scalar(
            select(EvalResult.id).join(EvalRun, EvalRun.id == EvalResult.run_id)
            .where(EvalResult.id == body.result_id, EvalRun.user_id == user.id, EvalRun.suite == "writer")
        )
        if owned is None:
            raise HTTPException(status_code=404, detail="Result not found")
        await db.execute(delete(EvalHumanRating).where(
            EvalHumanRating.user_id == user.id, EvalHumanRating.result_id == body.result_id
        ))
        db.add(EvalHumanRating(
            user_id=user.id, result_id=body.result_id, overall=body.overall,
            would_send=body.would_send, notes=(body.notes or "").strip() or None,
        ))
        await db.commit()
    return {"saved": True}


@evals_router.get("/calibration/stats")
async def calibration_stats(user: CurrentUser) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(EvalHumanRating.overall, EvalHumanRating.would_send, EvalResult.overall, EvalResult.judge)
            .join(EvalResult, EvalResult.id == EvalHumanRating.result_id)
            .where(EvalHumanRating.user_id == user.id, EvalResult.overall.is_not(None))
        )).all()
    human = [float(r[0]) for r in rows]
    judge = [float(r[2]) for r in rows]
    send_pairs = [(r[1], (r[3] or {}).get("would_send")) for r in rows if (r[3] or {}).get("would_send")]
    rho = spearman(human, judge)
    low, high = spearman_ci(human, judge)
    error = mae(human, judge)
    models = sorted({(r[3] or {}).get("judge_model") for r in rows if (r[3] or {}).get("judge_model")})
    _, h_low, h_high = bootstrap_mean_ci(human)
    return {
        "n": len(rows),
        "spearman": None if rho is None else round(rho, 3),
        "spearman_ci": [None if low is None else round(low, 3), None if high is None else round(high, 3)],
        "mae": None if error is None else round(error, 3),
        "send_agreement": rate_block(sum(1 for h, j in send_pairs if h == j), len(send_pairs), low_n=CALIBRATED_N),
        "human_mean": round(sum(human) / len(human), 3) if human else None,
        "judge_mean": round(sum(judge) / len(judge), 3) if judge else None,
        "judge_model": models[-1] if len(models) == 1 else (models or [llm.judge_model()])[-1],
        "judge_models_rated": models,
        "calibrated": len(rows) >= CALIBRATED_N and rho is not None,
        "min_ratings": CALIBRATED_N,
        "caveat": CALIBRATION_CAVEAT,
    }


# ------------------------------------------------------------------ lessons


@lessons_router.get("")
async def list_lessons(user: CurrentUser, status_filter: str | None = Query(default=None, alias="status")) -> dict[str, Any]:
    query = select(WritingLesson).where(WritingLesson.user_id == user.id)
    if status_filter:
        query = query.where(WritingLesson.status == status_filter)
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(query.order_by(WritingLesson.created_at.desc()))).all()
    approved = sum(1 for r in rows if r.status == "approved") if not status_filter or status_filter == "approved" else None
    return {"items": [_lesson_out(r) for r in rows], "approved": approved, "max_approved": MAX_APPROVED}


@lessons_router.post("/suggest")
async def suggest(user: CurrentUser) -> dict[str, Any]:
    created = await suggest_lessons(user.id)
    return {"items": [_lesson_out(r) for r in created], "created": len(created)}


class LessonPatch(BaseModel):
    text: str | None = Field(default=None, max_length=400)
    status: Literal["approved", "rejected", "retired"] | None = None


@lessons_router.patch("/{lesson_id}")
async def patch_lesson(lesson_id: UUID, body: LessonPatch, user: CurrentUser) -> dict[str, Any]:
    try:
        return _lesson_out(await update_lesson(user.id, lesson_id, body.text, body.status))
    except LessonError as exc:
        _raise(exc)


class LessonBody(BaseModel):
    text: str = Field(max_length=400)
    kind: Literal["do", "dont", "tone"]


@lessons_router.post("", status_code=status.HTTP_201_CREATED)
async def create_lesson(body: LessonBody, user: CurrentUser) -> dict[str, Any]:
    try:
        return _lesson_out(await create_manual(user.id, body.text, body.kind))
    except LessonError as exc:
        _raise(exc)


__all__ = ["evals_router", "lessons_router", "lead_eval_router", "memory_eval_router", "CASE_SOURCES", "EVAL_PREFIX"]
