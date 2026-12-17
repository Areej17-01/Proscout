"""Graph nodes. Each wraps an existing agent without changing it.

The agents persist their own output and write their own AgentRun rows; nodes only
decide whether a step is needed, call the agent with ids, and record the step on
the pipeline_runs row plus A2A-shaped messages on the bus.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, Awaitable, Callable
from uuid import UUID

import httpx
from sqlalchemy import select

from database.connection import AsyncSessionLocal
from database.models import Lead, LeadProfile, Message, PipelineRun
from orchestrator.message_bus import A2ABus, new_task_id
from orchestrator.state import PipelineState

logger = logging.getLogger(__name__)

STEP_ORDER = ("research_company", "find_contacts", "choose_contact", "build_persona", "write_message")
STEP_AGENT = {
    "research_company": "lead_researcher",
    "find_contacts": "contact_finder",
    "choose_contact": "orchestrator",
    "build_persona": "persona_builder",
    "write_message": "message_writer",
}
STEP_LABEL = {
    "research_company": "Research company",
    "find_contacts": "Find contacts",
    "choose_contact": "Choose contact",
    "build_persona": "Build persona",
    "write_message": "Draft emails",
}
TERMINAL_STATUSES = ("input-required", "completed", "failed", "canceled")
ACTIVE_STATUSES = ("queued", "running")
DRAFT_STATUSES = ("draft", "approved")
SENT_STATUSES = ("sent", "delivered", "opened", "clicked", "replied", "bounced")
RETRY_DELAY_SECONDS = 2.0
AUTO_SELECT_MIN_FIT = 70
AUTO_SELECT_MIN_LEAD = 15
ERROR_MAX_CHARS = 300
# The agents raise RuntimeError("... (HTTP 503)") for upstream server errors.
AGENT_HTTP_5XX = re.compile(r"\(HTTP 5\d\d\)")

NO_CONTACT_MESSAGE = (
    "No decision makers found. Add a contact manually or adjust the campaign's target titles."
)
CHOOSE_CONTACT_MESSAGE = "Several plausible contacts. Pick who to reach, then continue."


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_now() -> str:
    return utc_now().isoformat()


def step_timeout_seconds(step: str) -> int:
    if step == "research_company":
        # Same budget as the manual Research button.
        try:
            return max(int(os.getenv("LEAD_RESEARCH_TIMEOUT_SECONDS", "90")), 30)
        except ValueError:
            return 90
    return 120


def empty_steps() -> list[dict[str, Any]]:
    return [
        {
            "step": step,
            "agent": STEP_AGENT[step],
            "label": STEP_LABEL[step],
            "status": "pending",
            "reason": None,
            "error": None,
            "summary": None,
            "started_at": None,
            "finished_at": None,
            "duration_ms": None,
        }
        for step in STEP_ORDER
    ]


# ---------------------------------------------------------------- lead data


def contacts_of(lead: Lead) -> list[dict[str, Any]]:
    """Contacts on the lead. The researcher stores one primary contact today; the
    decision rules below also handle a longer list if one is ever stored."""
    if not (lead.contact_name or "").strip():
        return []
    return [
        {
            "name": lead.contact_name,
            "title": lead.contact_title,
            "has_email": bool(lead.contact_email),
            "fit_score": None,
        }
    ]


async def load_snapshot(db: Any, user_id: UUID, lead_id: UUID) -> dict[str, Any] | None:
    lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
    if lead is None:
        return None
    profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
    raw = profile.raw_enrichment if profile is not None and isinstance(profile.raw_enrichment, dict) else None
    persona = (
        profile.persona_profile if profile is not None and isinstance(profile.persona_profile, dict) else None
    )
    statuses = (
        await db.scalars(
            select(Message.status).where(
                Message.lead_id == lead.id,
                Message.user_id == user_id,
                Message.channel == "email",
                Message.step == 0,
            )
        )
    ).all()
    return {
        "lead": lead,
        "has_profile": bool(raw),
        "has_persona": bool(persona),
        "contacts": contacts_of(lead),
        "drafts": sum(1 for status in statuses if status in DRAFT_STATUSES),
        "sent": any(status in SENT_STATUSES for status in statuses),
    }


def skip_reason(
    step: str, snap: dict[str, Any], *, researched: bool = False, persona_built: bool = False
) -> str | None:
    """Why a step is not needed, or None when it should run."""
    if step == "research_company":
        return "Already researched" if snap["has_profile"] else None
    if step == "find_contacts":
        if snap["contacts"]:
            return "Contacts already found"
        if researched:
            # The researcher already searched Prospeo in this run; don't pay twice.
            return "Research found no contact"
        return None
    if step == "choose_contact":
        return "Contact already chosen" if snap["has_persona"] else None
    if step == "build_persona":
        return "Persona already built" if snap["has_persona"] else None
    if step == "write_message":
        if snap["sent"]:
            return "First email already sent"
        # A persona rebuilt in this run makes older drafts stale, so write again.
        if snap["drafts"] and not persona_built:
            return "Drafts already exist"
        return None
    raise ValueError(f"Unknown step {step}")


def decide_contact(contacts: list[dict[str, Any]], confirmed: bool) -> dict[str, Any]:
    """Plain-code gate before the persona step. Returns action proceed|halt."""
    if not contacts:
        return {"action": "halt", "reason": "no_contact", "message": NO_CONTACT_MESSAGE}
    top = contacts[0]
    if confirmed:
        return {"action": "proceed", "contact": top, "message": f"Continuing with {top['name']} (confirmed by you)"}
    if len(contacts) == 1:
        return {"action": "proceed", "contact": top, "message": f"Continuing with {top['name']}, the only contact"}
    ranked = sorted(contacts, key=lambda c: c.get("fit_score") or 0, reverse=True)
    first, second = ranked[0], ranked[1]
    first_fit, second_fit = first.get("fit_score"), second.get("fit_score") or 0
    if first_fit is not None and first_fit >= AUTO_SELECT_MIN_FIT and first_fit - second_fit >= AUTO_SELECT_MIN_LEAD:
        return {
            "action": "proceed",
            "contact": first,
            "message": f"Auto-selected {first['name']} (fit {first_fit}, clear lead over #2)",
        }
    return {"action": "halt", "reason": "choose_contact", "message": CHOOSE_CONTACT_MESSAGE}


# ---------------------------------------------------------------- run row helpers


async def update_run(
    run_id: UUID,
    step: str | None = None,
    step_fields: dict[str, Any] | None = None,
    **run_fields: Any,
) -> None:
    """Change one step entry and/or run columns. Only changed columns are written,
    so a concurrent cancel request (cancel_requested) is never overwritten."""
    async with AsyncSessionLocal() as db:
        run = await db.get(PipelineRun, run_id)
        if run is None:
            return
        if step and step_fields:
            run.steps = [
                {**entry, **step_fields} if entry.get("step") == step else entry for entry in (run.steps or [])
            ]
        for key, value in run_fields.items():
            setattr(run, key, value)
        if run_fields.get("status") in TERMINAL_STATUSES:
            run.steps = close_open_steps(run.steps)
        await db.commit()


def close_open_steps(steps: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Steps never reached become not_run, in the same write as the terminal status."""
    return [{**entry, "status": "not_run"} if entry.get("status") == "pending" else entry for entry in (steps or [])]


async def restore_lead_status(db: Any, run: PipelineRun) -> None:
    lead = await db.get(Lead, run.lead_id)
    if lead is not None and lead.status == "researching":
        previous = run.previous_lead_status
        lead.status = previous if previous and previous != "researching" else "new"
        lead.updated_at = utc_now()


def error_text(exc: BaseException, step: str) -> str:
    if isinstance(exc, TimeoutError):
        return f"Timed out after {step_timeout_seconds(step)} seconds"
    return (str(exc).strip() or exc.__class__.__name__)[:ERROR_MAX_CHARS]


def is_transient(exc: BaseException) -> bool:
    """Network blips worth one retry. Never ValueError or validation errors."""
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    if isinstance(exc, RuntimeError) and not isinstance(exc, NotImplementedError):
        return bool(AGENT_HTTP_5XX.search(str(exc)))
    return False


async def call_with_retry(step: str, call: Callable[[], Awaitable[Any]]) -> Any:
    timeout = step_timeout_seconds(step)
    try:
        return await asyncio.wait_for(call(), timeout=timeout)
    except Exception as exc:
        if not is_transient(exc):
            raise
        logger.warning("[Pipeline] step=%s transient error, retrying once: %s", step, exc.__class__.__name__)
        await asyncio.sleep(RETRY_DELAY_SECONDS)
        return await asyncio.wait_for(call(), timeout=timeout)


def log_step(step: str, state: str, ms: int) -> None:
    logger.info("[Pipeline] step=%s state=%s %sms", STEP_AGENT[step], state, ms)


# ---------------------------------------------------------------- shared node flow


async def check_cancel(state: PipelineState, step: str) -> dict[str, Any] | None:
    """Cancel between steps: a running agent call is never interrupted."""
    run_id = UUID(state["run_id"])
    async with AsyncSessionLocal() as db:
        run = await db.get(PipelineRun, run_id)
        if run is None:
            return {"halt": True, "halt_status": "failed"}
        if not run.cancel_requested:
            return None
        run.status = "canceled"
        run.current_agent = None
        run.finished_at = utc_now()
        run.summary = f"Canceled before {STEP_LABEL[step].lower()}"
        run.steps = close_open_steps(run.steps)
        await restore_lead_status(db, run)
        await db.commit()
    await A2ABus(state["run_id"], state["user_id"]).send(
        "orchestrator", "user", "agent", "summary", "canceled", f"Run canceled before {STEP_LABEL[step].lower()}"
    )
    return {"halt": True, "halt_status": "canceled"}


async def check_skip(state: PipelineState, step: str) -> tuple[str | None, dict[str, Any] | None]:
    async with AsyncSessionLocal() as db:
        snap = await load_snapshot(db, UUID(state["user_id"]), UUID(state["lead_id"]))
    if snap is None:
        raise ValueError("Lead not found")
    reason = skip_reason(
        step,
        snap,
        researched=bool(state.get("researched")),
        persona_built=bool(state.get("persona_built")),
    )
    return reason, snap


async def record_skip(state: PipelineState, step: str, reason: str) -> None:
    now = iso_now()
    await update_run(
        UUID(state["run_id"]),
        step,
        {"status": "skipped", "reason": reason, "started_at": now, "finished_at": now, "duration_ms": 0},
    )
    await A2ABus(state["run_id"], state["user_id"]).send(
        "orchestrator",
        STEP_AGENT[step],
        "user",
        "task",
        "skipped",
        f"Skipped: {reason}",
        task_id=new_task_id(),
        metadata={"step": step},
    )
    log_step(step, "skipped", 0)


async def fail_step(state: PipelineState, step: str, exc: BaseException, task_id: str, ms: int) -> dict[str, Any]:
    message = error_text(exc, step)
    await update_run(
        UUID(state["run_id"]),
        step,
        {"status": "failed", "error": message, "finished_at": iso_now(), "duration_ms": ms},
    )
    async with AsyncSessionLocal() as db:
        run = await db.get(PipelineRun, UUID(state["run_id"]))
        if run is not None:
            run.status = "failed"
            run.error = f"{STEP_LABEL[step]} failed: {message}"
            run.current_agent = None
            run.finished_at = utc_now()
            run.steps = close_open_steps(run.steps)
            await restore_lead_status(db, run)
            await db.commit()
    await A2ABus(state["run_id"], state["user_id"]).send(
        STEP_AGENT[step],
        "orchestrator",
        "agent",
        "error",
        "failed",
        message,
        data={"error_type": exc.__class__.__name__},
        task_id=task_id,
        metadata={"step": step, "duration_ms": ms},
    )
    log_step(step, "failed", ms)
    return {"halt": True, "halt_status": "failed"}


def agent_node(
    step: str,
    call: Callable[[PipelineState], Awaitable[Any]],
    summarize: Callable[[Any], tuple[str, dict[str, Any]]],
    on_done: dict[str, Any] | None = None,
) -> Callable[[PipelineState], Awaitable[dict[str, Any]]]:
    """Cancel check -> skip check -> task message -> agent call (one retry on
    transient errors) -> result or error message."""
    agent = STEP_AGENT[step]

    async def node(state: PipelineState) -> dict[str, Any]:
        halted = await check_cancel(state, step)
        if halted:
            return halted
        reason, _snap = await check_skip(state, step)
        if reason:
            await record_skip(state, step, reason)
            return {}

        run_id = UUID(state["run_id"])
        bus = A2ABus(state["run_id"], state["user_id"])
        task_id = new_task_id()
        await bus.send(
            "orchestrator",
            agent,
            "user",
            "task",
            "submitted",
            f"{STEP_LABEL[step]} for lead {state['lead_id']}",
            data={"lead_id": state["lead_id"]},
            task_id=task_id,
            metadata={"step": step},
        )
        await update_run(
            run_id, step, {"status": "running", "started_at": iso_now()}, current_agent=agent
        )
        if step == "research_company":
            # Same signal the manual Research button gives the Leads table.
            async with AsyncSessionLocal() as db:
                lead = await db.get(Lead, UUID(state["lead_id"]))
                if lead is not None and lead.status != "researching":
                    lead.status = "researching"
                    lead.updated_at = utc_now()
                    await db.commit()

        started = perf_counter()
        try:
            result = await call_with_retry(step, lambda: call(state))
        except Exception as exc:  # noqa: BLE001
            return await fail_step(state, step, exc, task_id, int((perf_counter() - started) * 1000))

        ms = int((perf_counter() - started) * 1000)
        summary, data = summarize(result)
        await update_run(
            run_id,
            step,
            {"status": "done", "summary": summary, "finished_at": iso_now(), "duration_ms": ms},
            current_agent=None,
        )
        await bus.send(
            agent,
            "orchestrator",
            "agent",
            "result",
            "completed",
            summary,
            data=data,
            task_id=task_id,
            metadata={"step": step, "duration_ms": ms},
        )
        log_step(step, "done", ms)
        return dict(on_done or {})

    node.__name__ = step
    return node


# ---------------------------------------------------------------- agent calls


async def call_research(state: PipelineState) -> dict[str, Any]:
    from agents.lead_researcher import research_lead

    return await research_lead(state["lead_id"], state["user_id"])


async def call_find_contacts(state: PipelineState) -> dict[str, Any]:
    """Second Prospeo search for a lead researched earlier without a contact.
    Uses the researcher's own search function, unchanged."""
    from agents.lead_researcher import (
        cache_profile,
        find_contact_with_prospeo,
        guess_domain,
        normalize_domain,
        normalize_email_value,
    )
    from agents.persona_builder import clear_persona_cache

    user_id, lead_id = UUID(state["user_id"]), UUID(state["lead_id"])
    async with AsyncSessionLocal() as db:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
        if lead is None:
            raise ValueError("Lead not found")
        domain = normalize_domain(lead.company_domain) or guess_domain(lead.company_name)
    if not domain:
        raise ValueError("Lead has no domain to search for contacts")

    contact, _searched, credits = await find_contact_with_prospeo(domain)
    if not contact:
        return {"contacts": [], "prospeo_credits": credits}

    raw: dict[str, Any] | None = None
    async with AsyncSessionLocal() as db:
        lead = await db.scalar(select(Lead).where(Lead.id == lead_id, Lead.user_id == user_id))
        if lead is None:
            raise ValueError("Lead not found")
        email, _ = normalize_email_value(contact.get("email"))
        lead.contact_name = contact.get("name")
        lead.contact_title = contact.get("title")
        lead.contact_email = email
        lead.contact_linkedin = contact.get("linkedin")
        lead.updated_at = utc_now()
        profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
        if profile is not None:
            raw = dict(profile.raw_enrichment) if isinstance(profile.raw_enrichment, dict) else {}
            raw["primary_contact"] = contact
            profile.raw_enrichment = raw
            profile.persona_profile = None  # a persona belongs to one contact
        await db.commit()
    await clear_persona_cache(str(lead_id))
    if raw:
        # Keep the research cache in step, or a cached re-research would drop the contact.
        await cache_profile(f"lead_research:v2:{domain}", raw)
    return {"contacts": [contact], "prospeo_credits": credits}


async def call_persona(state: PipelineState) -> dict[str, Any]:
    from agents.persona_builder import build_persona

    return await build_persona(state["lead_id"], state["user_id"])


async def call_writer(state: PipelineState) -> list[Any]:
    from agents.message_writer import write_email_variants

    return await write_email_variants(state["lead_id"], state["user_id"])


def summarize_research(profile: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    company = profile.get("company_name") or profile.get("domain") or "company"
    industry = profile.get("industry") or "industry unknown"
    size = profile.get("company_size") or "size unknown"
    tools = len(profile.get("tech_stack") or [])
    signals = len(profile.get("recent_news") or [])
    contact = profile.get("primary_contact") if isinstance(profile.get("primary_contact"), dict) else None
    text = f"Researched {company}: {industry}, {size}; {tools} tools, {signals} signals"
    return text, {
        "company": str(company)[:120],
        "tools": tools,
        "signals": signals,
        "contact_found": bool(contact),
        "data_sources": (profile.get("data_sources") or [])[:8],
    }


def summarize_contacts(result: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    contacts = result.get("contacts") or []
    if not contacts:
        return "0 contacts found", {"contacts": 0, "prospeo_credits": result.get("prospeo_credits", 0)}
    top = contacts[0]
    fit = top.get("fit_score")
    text = f"{len(contacts)} contacts; top: {top.get('name')} ({top.get('title') or 'no title'})"
    if fit is not None:
        text += f" fit {fit}"
    return text, {
        "contacts": len(contacts),
        "top": {"name": top.get("name"), "title": top.get("title")},
        "prospeo_credits": result.get("prospeo_credits", 0),
    }


def summarize_persona(persona: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    score = persona.get("persona_score") if isinstance(persona.get("persona_score"), dict) else {}
    fit = score.get("overall_fit")
    channel = persona.get("recommended_channel") or "not set"
    fit_text = f"{fit}/10" if fit is not None else "unknown"
    return f"Persona built; overall fit {fit_text}; channel {channel}", {
        "overall_fit": fit,
        "channel": persona.get("recommended_channel"),
    }


def summarize_writer(messages: list[Any]) -> tuple[str, dict[str, Any]]:
    variants = [getattr(m, "variant", None) for m in messages]
    labels = ", ".join(v for v in variants if v)
    text = f"{len(messages)} email variants drafted" + (f" ({labels})" if labels else "")
    return text, {"variants": len(messages), "message_ids": [str(getattr(m, "id", "")) for m in messages][:3]}


research_company = agent_node(
    "research_company", call_research, summarize_research, on_done={"researched": True}
)
find_contacts = agent_node("find_contacts", call_find_contacts, summarize_contacts)
build_persona = agent_node(
    "build_persona", call_persona, summarize_persona, on_done={"persona_built": True}
)
write_message = agent_node("write_message", call_writer, summarize_writer)


# ---------------------------------------------------------------- decision + finish


async def choose_contact(state: PipelineState) -> dict[str, Any]:
    step = "choose_contact"
    halted = await check_cancel(state, step)
    if halted:
        return halted
    reason, snap = await check_skip(state, step)
    if reason:
        await record_skip(state, step, reason)
        return {}

    run_id = UUID(state["run_id"])
    bus = A2ABus(state["run_id"], state["user_id"])
    contacts = snap["contacts"] if snap else []
    decision = decide_contact(contacts, bool(state.get("contact_confirmed")))
    now = iso_now()
    candidates = [
        {"name": c.get("name"), "title": c.get("title"), "fit_score": c.get("fit_score")} for c in contacts[:5]
    ]

    if decision["action"] == "proceed":
        contact = decision["contact"]
        await update_run(
            run_id,
            step,
            {"status": "done", "summary": decision["message"], "started_at": now, "finished_at": now, "duration_ms": 0},
        )
        await bus.send(
            "orchestrator",
            "persona_builder",
            "agent",
            "handoff",
            "completed",
            decision["message"],
            data={"contact": {"name": contact.get("name"), "title": contact.get("title")}},
            metadata={"step": step},
        )
        log_step(step, "done", 0)
        return {}

    input_required = {
        "reason": decision["reason"],
        "message": decision["message"],
        "candidates": candidates,
        "current_contact": contacts[0]["name"] if contacts else None,
    }
    await update_run(
        run_id,
        step,
        {"status": "input-required", "reason": decision["message"], "started_at": now, "finished_at": now, "duration_ms": 0},
        status="input-required",
        input_required=input_required,
        summary=decision["message"],
        current_agent=None,
        finished_at=utc_now(),
    )
    await bus.send(
        "orchestrator",
        "user",
        "agent",
        "input-required",
        "input-required",
        decision["message"],
        data={"reason": decision["reason"], "candidates": candidates},
        metadata={"step": step},
    )
    log_step(step, "input-required", 0)
    return {"halt": True, "halt_status": "input-required"}


async def finish(state: PipelineState) -> dict[str, Any]:
    """Completed. Never sends and never approves: drafts wait in Messages."""
    async with AsyncSessionLocal() as db:
        snap = await load_snapshot(db, UUID(state["user_id"]), UUID(state["lead_id"]))
    lead = snap["lead"] if snap else None
    contact = (lead.contact_name if lead else None) or "your contact"
    company = (lead.company_name if lead else None) or "this company"
    if snap and snap["sent"] and not snap["drafts"]:
        summary = f"The first email to {contact} at {company} was already sent. Nothing new to review."
    else:
        drafts = snap["drafts"] if snap else 0
        summary = (
            f"Drafts ready for {contact} at {company}: {drafts} email variants. Review and approve in Messages."
        )
    await update_run(
        UUID(state["run_id"]),
        status="completed",
        summary=summary,
        current_agent=None,
        finished_at=utc_now(),
    )
    await A2ABus(state["run_id"], state["user_id"]).send(
        "orchestrator", "user", "agent", "summary", "completed", summary
    )
    return {"summary": summary, "halt_status": "completed"}
