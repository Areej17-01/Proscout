import asyncio
import json
import logging
import os
import re
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select

from database.connection import AsyncSessionLocal
from database.models import AgentRun, Lead, LeadProfile

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
PERSONA_CACHE_TTL_SECONDS = 604_800


def clean_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        match = re.search(r"\d+", value)
        if match:
            return int(match.group(0))
    return None


def first_present(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, dict)) and not value:
            continue
        return value
    return None


def as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return [item for item in value if item is not None and item != ""]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    if isinstance(value, dict):
        return [item for item in value.values() if item is not None and item != ""]
    return []


def prompt_value(value: Any) -> str:
    if value is None or value == "":
        return "Unknown"
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def parse_ai_json(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group(0))
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
    return {}


async def redis_client() -> Any | None:
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        await asyncio.wait_for(client.ping(), timeout=1)
        return client
    except Exception as exc:  # noqa: BLE001 - cache must never block persona creation.
        logger.warning("[Persona Builder] Redis unavailable - skipping cache: %s", exc)
        return None


async def close_redis_client(client: Any) -> None:
    close = getattr(client, "aclose", None) or getattr(client, "close", None)
    if close:
        result = close()
        if result is not None:
            await result


async def load_cached_persona(cache_key: str) -> dict[str, Any] | None:
    client = await redis_client()
    if client is None:
        return None
    try:
        cached = await client.get(cache_key)
        if not cached:
            return None
        persona = json.loads(cached)
        return persona if isinstance(persona, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Persona Builder] Redis cache read failed for %s: %s", cache_key, exc)
        return None
    finally:
        await close_redis_client(client)


async def cache_persona(cache_key: str, persona: dict[str, Any]) -> None:
    client = await redis_client()
    if client is None:
        return
    try:
        await client.set(cache_key, json.dumps(persona), ex=PERSONA_CACHE_TTL_SECONDS)
        logger.info("[Persona Builder] Cached 7 days")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Persona Builder] Redis cache write failed for %s: %s", cache_key, exc)
    finally:
        await close_redis_client(client)


async def clear_persona_cache(lead_id: str) -> None:
    client = await redis_client()
    if client is None:
        return
    try:
        await client.delete(f"persona:{lead_id}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Persona Builder] Redis cache delete failed for persona:%s: %s", lead_id, exc)
    finally:
        await close_redis_client(client)


def clean_tavily_result(query_type: str, query: str, item: dict[str, Any]) -> dict[str, Any]:
    return {
        "query_type": query_type,
        "query": query,
        "title": clean_string(item.get("title")),
        "url": clean_string(item.get("url")),
        "summary": clean_string(item.get("content")),
        "published_date": clean_string(item.get("published_date")),
        "score": item.get("score"),
    }


async def tavily_search(query: str, query_type: str) -> tuple[dict[str, Any], int]:
    api_key = os.getenv("TAVILY_API_KEY")
    empty = {"query_type": query_type, "query": query, "answer": None, "results": []}
    if not api_key:
        logger.warning("[Persona Builder] Tavily skipped: TAVILY_API_KEY is not configured")
        return empty, 0

    payload = {
        "query": query,
        "search_depth": "basic",
        "topic": "general",
        "max_results": 5,
        "include_answer": True,
        "include_raw_content": False,
        "include_usage": True,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(TAVILY_SEARCH_URL, json=payload, headers=headers)
        if response.status_code >= 400:
            logger.warning(
                "[Persona Builder] Tavily search failed for query %s: HTTP %s",
                query,
                response.status_code,
            )
            return empty, 0

        payload = response.json()
        results = [
            clean_tavily_result(query_type, query, item)
            for item in payload.get("results") or []
            if isinstance(item, dict)
        ]
        usage = payload.get("usage") or {}
        credits_used = coerce_int(usage.get("credits")) or 1
        return {
            "query_type": query_type,
            "query": query,
            "answer": clean_string(payload.get("answer")),
            "results": results,
            "response_time": payload.get("response_time"),
        }, credits_used
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Persona Builder] Tavily search failed for query %s: %s", query, exc)
        return empty, 0


def format_person_context(searches: list[dict[str, Any]]) -> str | None:
    lines: list[str] = []
    seen_urls: set[str] = set()

    for search in searches:
        answer = clean_string(search.get("answer"))
        if answer:
            lines.append(
                f"- Tavily query: {search.get('query')}\n"
                f"  Summary: {answer}"
            )

        for result in search.get("results") or []:
            url = result.get("url")
            key = str(url or f"{result.get('title')}:{result.get('summary')}").lower()
            if key in seen_urls:
                continue
            seen_urls.add(key)
            parts = [f"- {result.get('title') or 'Untitled result'}"]
            if result.get("published_date"):
                parts.append(f"  Published: {result.get('published_date')}")
            if result.get("summary"):
                parts.append(f"  Summary: {result.get('summary')}")
            if result.get("url"):
                parts.append(f"  URL: {result.get('url')}")
            lines.append("\n".join(parts))

    return "\n".join(lines) if lines else None


async def search_person_context(
    contact_name: str,
    contact_title: str,
    company_name: str,
) -> tuple[str | None, int, int]:
    queries = [
        ("person_general", f"{contact_name} {company_name}"),
        ("person_content", f"{contact_name} {contact_title} {company_name} interview podcast blog"),
    ]
    searches = await asyncio.gather(
        *(tavily_search(query, query_type) for query_type, query in queries)
    )

    search_payloads: list[dict[str, Any]] = []
    credits_used = 0
    result_count = 0
    for search_result, credits in searches:
        search_payloads.append(search_result)
        credits_used += credits
        result_count += len(search_result.get("results") or [])

    logger.info("[Persona Builder] Tavily: %s results", result_count)
    return format_person_context(search_payloads), result_count, credits_used


def minimal_persona(
    contact_name: str,
    contact_title: str,
    company_name: str,
    confidence_note: str,
) -> dict[str, Any]:
    return {
        "persona_summary": (
            f"{contact_name} is a {contact_title} at {company_name}. "
            "The persona is based on available role and company context only."
        ),
        "communication_style": {
            "tone": None,
            "preferred_format": None,
            "message_length": None,
            "best_approach": None,
        },
        "priorities": [],
        "pain_points": [],
        "likely_objections": [],
        "motivation_triggers": [],
        "email_dos": [],
        "email_donts": [],
        "best_subject_line_style": None,
        "ideal_send_time": None,
        "persona_score": {
            "decision_authority": None,
            "pain_intensity": None,
            "budget_likelihood": None,
            "response_likelihood": None,
            "overall_fit": None,
        },
        "recommended_channel": None,
        "outreach_angle": None,
        "confidence_note": confidence_note,
    }


def normalize_persona(
    persona: dict[str, Any],
    contact_name: str,
    contact_title: str,
    company_name: str,
    person_context_found: bool,
) -> dict[str, Any]:
    base = minimal_persona(
        contact_name,
        contact_title,
        company_name,
        "Medium confidence based on title, company profile, and live company signals.",
    )
    merged = {**base, **persona}
    communication_style = merged.get("communication_style")
    if not isinstance(communication_style, dict):
        communication_style = {}
    merged["communication_style"] = {**base["communication_style"], **communication_style}

    score = merged.get("persona_score")
    if not isinstance(score, dict):
        score = {}
    merged["persona_score"] = {**base["persona_score"], **score}
    for key in ("decision_authority", "pain_intensity", "budget_likelihood", "response_likelihood", "overall_fit"):
        value = coerce_int(merged["persona_score"].get(key))
        merged["persona_score"][key] = min(max(value, 1), 10) if value is not None else None

    for key in (
        "priorities",
        "pain_points",
        "likely_objections",
        "motivation_triggers",
        "email_dos",
        "email_donts",
    ):
        merged[key] = as_list(merged.get(key))

    if not clean_string(merged.get("confidence_note")):
        merged["confidence_note"] = (
            "High confidence because public person context was found."
            if person_context_found
            else "Medium confidence because no public person context was found; this is grounded in title and company context."
        )

    merged["person_context_found"] = person_context_found
    merged.setdefault("built_at", datetime.now(UTC).isoformat())
    return merged


async def analyze_persona(
    contact: dict[str, Any],
    company_context: dict[str, Any],
    person_context: str | None,
    person_context_found: bool,
) -> tuple[dict[str, Any], int]:
    api_key = os.getenv("OPENROUTER_API_KEY") or os.getenv("OPEN_ROUTER_API_KEY")
    contact_name = contact["contact_name"]
    contact_title = contact["contact_title"]
    company_name = company_context["company_name"]
    if not api_key:
        logger.warning("[Persona Builder] OpenRouter skipped: OPENROUTER_API_KEY is not configured")
        return (
            normalize_persona(
                minimal_persona(
                    contact_name,
                    contact_title,
                    company_name,
                    "Low confidence because OpenRouter is not configured.",
                ),
                contact_name,
                contact_title,
                company_name,
                person_context_found,
            ),
            0,
        )

    system = (
        "You are an expert sales psychologist and communications strategist. Your job is to build "
        "accurate psychographic profiles of B2B buyers to help sales teams craft perfectly targeted "
        "outreach messages.\n\n"
        "You reason ONLY over data explicitly provided. You do NOT invent facts about the person. "
        "You MAY make reasonable inferences about communication style and priorities based on:\n"
        "- Their job title and seniority level\n"
        "- Their company's industry and growth stage\n"
        "- Their company's recent signals and challenges\n"
        "- Any public statements or content provided\n\n"
        "Return ONLY valid JSON. No markdown. No explanation. No code fences."
    )
    prompt = f"""Build a psychographic sales persona for this B2B buyer:

CONTACT:
Name: {contact_name}
Title: {contact_title}
Email: {contact.get('contact_email') or 'Unknown'}
Company: {company_name}
Industry: {company_context.get('industry') or 'Unknown'}
Company Size: {company_context.get('company_size') or 'Unknown'}
Growth Stage: {company_context.get('growth_stage') or 'Unknown'}
Funding Stage: {company_context.get('funding_stage') or 'Unknown'}

COMPANY CONTEXT (live data):
Tech Stack: {prompt_value(company_context.get('tech_stack'))}
Pain Signals: {prompt_value(company_context.get('pain_signals'))}
Buying Triggers: {prompt_value(company_context.get('buying_triggers'))}
Recent Signals: {prompt_value(company_context.get('recent_signals'))}

PERSON CONTEXT (from web search):
{person_context or 'No public information found'}

Based on ALL of the above, build a complete psychographic profile for outbound sales.

Inferences about communication style and priorities are valid when grounded in:
- Their title and seniority
- Their company stage and industry
- Their company's current challenges
- Any public statements provided above

Do NOT invent specific facts (past employers, degrees, personal details) not provided above.

Return ONLY this JSON:
{{
  "persona_summary": "2-3 sentence summary of who this person is as a buyer and what drives their decisions",
  "communication_style": {{
    "tone": "formal/semi-formal/casual",
    "preferred_format": "data-driven/story-driven/direct/consultative",
    "message_length": "short/medium/long",
    "best_approach": "one sentence on how to open a conversation with this person"
  }},
  "priorities": [
    "what they care about most in their role",
    "second priority",
    "third priority"
  ],
  "pain_points": [
    "specific pain point for THIS person in THIS role at THIS company right now",
    "second pain point",
    "third pain point"
  ],
  "likely_objections": [
    "objection they would raise to cold outreach",
    "second objection",
    "how to handle the main objection"
  ],
  "motivation_triggers": [
    "what would make them respond to an email",
    "second trigger",
    "third trigger"
  ],
  "email_dos": [
    "specific thing to DO in email to this person",
    "second do",
    "third do"
  ],
  "email_donts": [
    "specific thing to AVOID with this person",
    "second dont",
    "third dont"
  ],
  "best_subject_line_style": "description of what subject line style works for this persona e.g. question-based, curiosity-gap, direct value prop",
  "ideal_send_time": "best time to email this type of person e.g. Tuesday-Thursday 8-10am their timezone",
  "persona_score": {{
    "decision_authority": 1-10,
    "pain_intensity": 1-10,
    "budget_likelihood": 1-10,
    "response_likelihood": 1-10,
    "overall_fit": 1-10
  }},
  "recommended_channel": "email/linkedin/both",
  "outreach_angle": "one specific sentence referencing their actual situation that would make this person want to read more. Must reference something real from the context provided - company stage, recent signal, or their role challenge.",
  "confidence_note": "brief note on confidence level - high if person context found, medium if title-based inference only"
}}"""

    payload = {
        "model": os.getenv("OPENROUTER_MODEL") or os.getenv("OPEN_ROUTER_MODEL") or "openai/gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 1800,
        "temperature": 0.25,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(OPENROUTER_URL, json=payload, headers=headers)
        if response.status_code >= 400:
            logger.warning("[Persona Builder] AI persona failed: HTTP %s", response.status_code)
            return (
                normalize_persona(
                    minimal_persona(
                        contact_name,
                        contact_title,
                        company_name,
                        f"Low confidence because OpenRouter returned HTTP {response.status_code}.",
                    ),
                    contact_name,
                    contact_title,
                    company_name,
                    person_context_found,
                ),
                1000,
            )

        content = response.json()["choices"][0]["message"]["content"]
        parsed = parse_ai_json(content)
        if not parsed:
            logger.warning("[Persona Builder] AI persona JSON parse failed")
            return (
                normalize_persona(
                    minimal_persona(
                        contact_name,
                        contact_title,
                        company_name,
                        "Low confidence because AI returned an unparsable persona response.",
                    ),
                    contact_name,
                    contact_title,
                    company_name,
                    person_context_found,
                ),
                1000,
            )

        logger.info("[Persona Builder] AI persona: completed")
        return normalize_persona(parsed, contact_name, contact_title, company_name, person_context_found), 1000
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Persona Builder] AI persona failed: %s", exc)
        return (
            normalize_persona(
                minimal_persona(
                    contact_name,
                    contact_title,
                    company_name,
                    "Low confidence because persona analysis failed before completion.",
                ),
                contact_name,
                contact_title,
                company_name,
                person_context_found,
            ),
            1000,
        )


def persona_overall_fit(persona: dict[str, Any]) -> int | None:
    score = persona.get("persona_score")
    if not isinstance(score, dict):
        return None
    return coerce_int(score.get("overall_fit"))


def agent_output(persona: dict[str, Any], tavily_result_count: int, cache_hit: bool) -> dict[str, Any]:
    return {
        "persona_summary": clean_string(persona.get("persona_summary"))[:100]
        if clean_string(persona.get("persona_summary"))
        else None,
        "overall_fit_score": persona_overall_fit(persona),
        "recommended_channel": persona.get("recommended_channel"),
        "confidence": persona.get("confidence_note"),
        "tavily_results_found": bool(tavily_result_count),
        "tavily_result_count": tavily_result_count,
        "cache_hit": cache_hit,
    }


async def record_agent_run(
    db: Any,
    user_id: UUID,
    lead_id: UUID | None,
    status_value: str,
    started_at: float,
    input_payload: dict[str, Any],
    output_payload: dict[str, Any] | None = None,
    error: str | None = None,
    tokens_used: int | None = None,
) -> None:
    db.add(
        AgentRun(
            user_id=user_id,
            lead_id=lead_id,
            agent_name="persona_builder",
            status=status_value,
            input=input_payload,
            output=output_payload,
            error=error,
            tokens_used=tokens_used,
            duration_ms=int((perf_counter() - started_at) * 1000),
        )
    )


def company_context_from_profile(lead: Lead, raw_enrichment: dict[str, Any]) -> dict[str, Any]:
    recent_signals = first_present(
        raw_enrichment.get("recent_signal_summary"),
        raw_enrichment.get("recent_news_summaries"),
        raw_enrichment.get("recent_news"),
        raw_enrichment.get("hiring_signals"),
        raw_enrichment.get("financial_signals"),
        raw_enrichment.get("product_launches"),
    )
    return {
        "company_name": first_present(raw_enrichment.get("company_name"), lead.company_name, "Unknown company"),
        "industry": first_present(raw_enrichment.get("industry"), lead.industry),
        "company_size": first_present(raw_enrichment.get("company_size"), lead.company_size),
        "growth_stage": raw_enrichment.get("growth_stage"),
        "funding_stage": raw_enrichment.get("funding_stage"),
        "tech_stack": first_present(raw_enrichment.get("tech_stack"), raw_enrichment.get("technologies")),
        "pain_signals": first_present(raw_enrichment.get("pain_signals"), raw_enrichment.get("pain_points")),
        "buying_triggers": raw_enrichment.get("buying_triggers"),
        "recent_signals": recent_signals,
        "ideal_outreach_angle": raw_enrichment.get("ideal_outreach_angle"),
    }


async def save_persona(db: Any, lead: Lead, profile: LeadProfile, persona: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    profile.persona_profile = persona
    lead.status = "ready"
    lead.updated_at = now
    await db.flush()


async def build_persona(lead_id: str, user_id: str) -> dict:
    started_at = perf_counter()
    user_uuid = UUID(str(user_id))
    lead_uuid = UUID(str(lead_id))
    lead_for_run: UUID | None = None
    input_payload: dict[str, Any] = {}

    async with AsyncSessionLocal() as db:
        try:
            lead = await db.scalar(
                select(Lead).where(
                    Lead.id == lead_uuid,
                    Lead.user_id == user_uuid,
                )
            )
            if lead is None:
                raise ValueError("Lead not found")

            lead_for_run = lead.id
            profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
            if profile is None:
                raise ValueError("Lead has not been researched yet. Run Lead Researcher first.")

            contact_name = clean_string(lead.contact_name)
            contact_title = clean_string(lead.contact_title)
            if not contact_name or not contact_title:
                raise ValueError("No contact found for this lead. Lead Researcher must find a contact first.")

            raw_enrichment = profile.raw_enrichment if isinstance(profile.raw_enrichment, dict) else {}
            company_context = company_context_from_profile(lead, raw_enrichment)
            company_name = clean_string(company_context.get("company_name")) or lead.company_name
            input_payload = {
                "contact_name": contact_name,
                "contact_title": contact_title,
                "company": company_name,
            }

            logger.info("[Persona Builder] Starting: %s at %s", contact_name, company_name)
            cache_key = f"persona:{lead.id}"
            cached_persona = await load_cached_persona(cache_key)
            if cached_persona is not None:
                logger.info("[Persona Builder] Cache hit for %s", cache_key)
                persona = normalize_persona(
                    cached_persona,
                    contact_name,
                    contact_title,
                    company_name,
                    bool(cached_persona.get("person_context_found")),
                )
                await save_persona(db, lead, profile, persona)
                await record_agent_run(
                    db,
                    user_uuid,
                    lead.id,
                    "completed",
                    started_at,
                    input_payload,
                    agent_output(persona, 0, cache_hit=True),
                    tokens_used=0,
                )
                await db.commit()
                logger.info("[Persona Builder] Done in %.1fs", perf_counter() - started_at)
                return persona

            person_context, tavily_result_count, tavily_credits_used = await search_person_context(
                contact_name,
                contact_title,
                company_name,
            )
            person_context_found = bool(person_context)
            contact = {
                "contact_name": contact_name,
                "contact_title": contact_title,
                "contact_email": lead.contact_email,
                "contact_linkedin": lead.contact_linkedin,
            }
            persona, ai_tokens = await analyze_persona(
                contact,
                company_context,
                person_context,
                person_context_found,
            )
            persona["built_at"] = datetime.now(UTC).isoformat()
            persona["tavily_results_found"] = tavily_result_count
            persona["tavily_credits_used"] = tavily_credits_used

            await save_persona(db, lead, profile, persona)
            await cache_persona(cache_key, persona)
            await record_agent_run(
                db,
                user_uuid,
                lead.id,
                "completed",
                started_at,
                input_payload,
                agent_output(persona, tavily_result_count, cache_hit=False),
                tokens_used=ai_tokens,
            )
            await db.commit()
            logger.info("[Persona Builder] Done in %.1fs", perf_counter() - started_at)
            return persona
        except Exception as exc:
            await db.rollback()
            if input_payload:
                await record_agent_run(
                    db,
                    user_uuid,
                    lead_for_run,
                    "failed",
                    started_at,
                    input_payload,
                    output_payload=None,
                    error=str(exc),
                    tokens_used=0,
                )
                await db.commit()
            raise
