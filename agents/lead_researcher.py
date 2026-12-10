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

APOLLO_ORG_ENRICH_URL = "https://api.apollo.io/api/v1/organizations/enrich"
CLEARBIT_AUTOCOMPLETE_URL = "https://autocomplete.clearbit.com/v1/companies/suggest"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
PROSPEO_ENRICH_PERSON_URL = "https://api.prospeo.io/enrich-person"
PROSPEO_SEARCH_PERSON_URL = "https://api.prospeo.io/search-person"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
CACHE_TTL_SECONDS = 2_592_000
CONTACT_TITLE_PATTERNS = (
    (r"\bceo\b|chief executive officer",),
    (r"co[ -]?founder",),
    (r"(?<!co[ -])\bfounder\b",),
    (r"\bcro\b|chief revenue officer",),
    (r"\bvp\b.*sales|vice president.*sales",),
    (r"head of sales",),
    (r"\bvp\b.*marketing|vice president.*marketing",),
    (r"\bcmo\b|chief marketing officer",),
    (r"\bcoo\b|chief operating officer",),
    (r"\bpresident\b",),
    (r"\bvp\b.*engineering|vice president.*engineering",),
    (r"\bcto\b|chief technology officer",),
)
VERIFIED_EMAIL_STATUSES = {"VERIFIED", "VALID", "DELIVERABLE", "SAFE"}


def clean_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def inferred_value(value: Any) -> str | None:
    text = clean_string(value)
    if text and text.lower() not in {"unknown", "n/a", "not available", "null", "none"}:
        return text
    return None


def inferred_list(value: Any) -> list[str]:
    return [item for item in list_from_unknown(value) if inferred_value(item)]


def normalize_domain(value: str | None) -> str | None:
    if not value:
        return None
    domain = value.strip().lower()
    domain = domain.removeprefix("https://").removeprefix("http://").removeprefix("www.")
    domain = domain.split("/")[0].strip("/")
    return domain or None


def guess_domain(company_name: str | None) -> str | None:
    name = clean_string(company_name)
    if not name:
        return None
    if "." in name and " " not in name:
        return normalize_domain(name)
    slug = re.sub(r"[^a-z0-9]+", "", name.lower())
    return f"{slug}.com" if slug else None


def coerce_int(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        digits = re.sub(r"[^\d]", "", value)
        if digits:
            return int(digits)
    return None


def employee_range(value: Any) -> str | None:
    count = coerce_int(value)
    if count is None:
        return clean_string(value)
    if count <= 10:
        return "1-10"
    if count <= 50:
        return "11-50"
    if count <= 200:
        return "51-200"
    if count <= 500:
        return "201-500"
    if count <= 1000:
        return "501-1000"
    if count <= 5000:
        return "1000-5000"
    if count <= 10000:
        return "5000-10000"
    return "10000+"


def list_from_unknown(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def list_from_items(value: Any) -> list[Any]:
    if isinstance(value, list):
        return [item for item in value if item is not None and item != ""]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def unique_list(*groups: list[str]) -> list[str]:
    seen: set[str] = set()
    values: list[str] = []
    for group in groups:
        for item in group:
            normalized = item.strip()
            key = normalized.lower()
            if not normalized or key in seen:
                continue
            seen.add(key)
            values.append(normalized)
    return values


def first_present(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, list) and not value:
            continue
        return value
    return None


def empty_apollo_data() -> dict[str, Any]:
    return {
        "org_id": None,
        "name": None,
        "estimated_num_employees": None,
        "company_size": None,
        "industry": None,
        "country": None,
        "city": None,
        "linkedin_url": None,
        "twitter_url": None,
        "facebook_url": None,
        "short_description": None,
        "funding_total": None,
        "estimated_revenue": None,
        "latest_funding_stage": None,
        "founded_year": None,
        "technologies": [],
        "keywords": [],
        "alexa_ranking": None,
    }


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
    except Exception as exc:  # noqa: BLE001 - Redis must never block lead research.
        logger.warning("Redis unavailable - skipping cache: %s", exc)
        return None


async def close_redis_client(client: Any) -> None:
    close = getattr(client, "aclose", None) or getattr(client, "close", None)
    if close:
        result = close()
        if result is not None:
            await result


async def load_cached_profile(cache_key: str) -> dict[str, Any] | None:
    client = await redis_client()
    if client is None:
        return None
    try:
        cached = await client.get(cache_key)
        if not cached:
            return None
        return json.loads(cached)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Redis cache read failed for %s: %s", cache_key, exc)
        return None
    finally:
        await close_redis_client(client)


async def cache_profile(cache_key: str, profile: dict[str, Any]) -> None:
    client = await redis_client()
    if client is None:
        return
    try:
        await client.set(cache_key, json.dumps(profile), ex=CACHE_TTL_SECONDS)
        domain = cache_key.removeprefix("lead_research:v2:")
        logger.info(
            "[Lead Researcher] Cached enrichment for %s - won't use Apollo credits again for 30 days",
            domain,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Redis cache write failed for %s: %s", cache_key, exc)
    finally:
        await close_redis_client(client)


def apollo_payload_org(payload: dict[str, Any]) -> dict[str, Any] | None:
    org = payload.get("organization") or payload.get("org") or payload.get("data") or payload
    return org if isinstance(org, dict) else None


def apollo_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        detail = payload.get("error") or payload.get("message") or payload.get("detail") or payload
        return str(detail)[:300]
    except Exception:  # noqa: BLE001
        return response.text[:300]




async def enrich_company_with_apollo(
    domain: str,
) -> tuple[dict[str, Any], bool, int]:
    data = empty_apollo_data()
    api_key = os.getenv("APOLLO_API_KEY")
    if not api_key:
        logger.warning("[Lead Researcher] Apollo skipped: APOLLO_API_KEY is not configured")
        return data, False, 0

    try:
        # Apollo requires API keys in this header even for GET enrichment requests.
        params = {"domain": domain}
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                APOLLO_ORG_ENRICH_URL,
                params=params,
                headers={"X-Api-Key": api_key, "accept": "application/json"},
            )
        credits_used = 1
        if response.status_code == 429:
            logger.warning("[Lead Researcher] Apollo limit reached for %s", domain)
            return data, False, credits_used
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Apollo enrichment failed for %s: HTTP %s - %s",
                domain,
                response.status_code,
                apollo_error_detail(response),
            )
            return data, False, credits_used

        payload = response.json()
        org = apollo_payload_org(payload)
        if not org:
            logger.warning("[Lead Researcher] Apollo enrichment failed for %s: empty organization", domain)
            return data, False, credits_used

        funding = org.get("funding")
        if not isinstance(funding, dict):
            funding = {}
        technologies = list_from_unknown(org.get("technology_names"))
        keywords = list_from_unknown(org.get("keywords"))
        employee_count = coerce_int(org.get("estimated_num_employees"))
        data.update(
            {
                "org_id": org.get("id") or org.get("organization_id"),
                "name": org.get("name"),
                "estimated_num_employees": employee_count,
                "company_size": employee_range(employee_count),
                "industry": org.get("industry"),
                "country": org.get("country"),
                "city": org.get("city"),
                "linkedin_url": org.get("linkedin_url"),
                "twitter_url": org.get("twitter_url"),
                "facebook_url": org.get("facebook_url"),
                "short_description": org.get("short_description"),
                "funding_total": funding.get("funding_total") or org.get("funding_total"),
                "estimated_revenue": org.get("estimated_annual_revenue"),
                "latest_funding_stage": org.get("latest_funding_stage"),
                "founded_year": org.get("founded_year"),
                "technologies": technologies,
                "keywords": keywords,
                "alexa_ranking": org.get("alexa_ranking"),
            }
        )
        has_data = any(value for key, value in data.items() if key != "org_id")
        logger.info(
            "[Lead Researcher] Apollo: %s, %s employees",
            data.get("name") or domain,
            data.get("estimated_num_employees") or "unknown",
        )
        return data, has_data, credits_used
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Apollo enrichment failed for %s: %s", domain, exc)
        return data, False, 1




def prospeo_headers(api_key: str) -> dict[str, str]:
    return {"Content-Type": "application/json", "X-KEY": api_key}


def prospeo_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        detail = payload.get("error_message") or payload.get("error_code") or payload.get("message") or payload
        return str(detail)[:300]
    except Exception:  # noqa: BLE001
        return response.text[:300]


def prospeo_person_payload(payload: dict[str, Any]) -> dict[str, Any] | None:
    person = payload.get("response") or payload.get("person") or payload.get("data") or payload
    return person if isinstance(person, dict) else None


def normalize_email_value(value: Any) -> tuple[str | None, dict[str, Any] | None]:
    if isinstance(value, dict):
        return clean_string(value.get("email")), {
            "status": clean_string(value.get("status")),
            "revealed": value.get("revealed"),
            "verification_method": clean_string(value.get("verification_method")),
            "email_mx_provider": clean_string(value.get("email_mx_provider")),
            "raw": value,
        }
    return clean_string(value), None


def normalize_prospeo_contact(item: dict[str, Any]) -> dict[str, Any]:
    person = item.get("person") if isinstance(item.get("person"), dict) else item
    company = item.get("company") if isinstance(item.get("company"), dict) else {}
    first_name = clean_string(person.get("first_name"))
    last_name = clean_string(person.get("last_name"))
    full_name = clean_string(person.get("full_name") or person.get("name"))
    name = full_name or " ".join(part for part in (first_name, last_name) if part).strip()
    title = clean_string(
        person.get("job_title")
        or person.get("title")
        or person.get("headline")
        or person.get("current_title")
    )
    email, email_details = normalize_email_value(person.get("email"))

    return {
        "name": name or "Unknown contact",
        "title": title,
        "email": email,
        "email_status": (
            (email_details or {}).get("status")
            or clean_string(person.get("email_status") or person.get("verification_status"))
        ),
        "email_revealed": email_details.get("revealed") if email_details else None,
        "verification_method": email_details.get("verification_method") if email_details else None,
        "email_mx_provider": email_details.get("email_mx_provider") if email_details else None,
        "email_details": email_details,
        "linkedin": clean_string(person.get("linkedin_url")),
        "seniority": clean_string(person.get("seniority")),
        "department": clean_string(person.get("department")),
        "source": "prospeo",
        "prospeo_person_id": clean_string(person.get("person_id") or person.get("id")),
        "company_name": clean_string(company.get("name") or person.get("company_name")),
    }


def contact_title_priority(contact: dict[str, Any]) -> int:
    title = clean_string(contact.get("title")) or ""
    for index, patterns in enumerate(CONTACT_TITLE_PATTERNS):
        if any(re.search(pattern, title, re.IGNORECASE) for pattern in patterns):
            return index
    return len(CONTACT_TITLE_PATTERNS)


def verified_domain_email(contact: dict[str, Any], domain: str) -> bool:
    email = clean_string(contact.get("email"))
    status = clean_string(contact.get("verification_status") or contact.get("email_status"))
    return bool(
        email
        and email.rpartition("@")[2].lower() == domain.lower()
        and status
        and status.upper() in VERIFIED_EMAIL_STATUSES
    )


def public_contact(contact: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": contact.get("name"),
        "title": contact.get("title"),
        "email": contact.get("email"),
        "linkedin": contact.get("linkedin"),
        "verification_status": "VERIFIED",
    }


async def enrich_person_with_prospeo(contact: dict[str, Any], domain: str) -> tuple[dict[str, Any] | None, int]:
    api_key = os.getenv("PROSPEO_API_KEY")
    if not api_key:
        return None, 0

    person_id = clean_string(contact.get("prospeo_person_id"))
    data: dict[str, Any] = {"company_website": domain}
    if person_id:
        data["person_id"] = person_id
    else:
        name = clean_string(contact.get("name"))
        if name:
            data["full_name"] = name
        if contact.get("linkedin"):
            data["linkedin_url"] = contact.get("linkedin")
    if not any(key in data for key in ("person_id", "full_name", "linkedin_url")):
        return None, 0

    payload = {
        "only_verified_email": True,
        "enrich_mobile": False,
        "data": data,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                PROSPEO_ENRICH_PERSON_URL,
                json=payload,
                headers=prospeo_headers(api_key),
            )
        if response.status_code == 429:
            logger.warning("[Lead Researcher] Prospeo rate limit hit while enriching %s", domain)
            return None, 0
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Prospeo enrich-person failed for %s: HTTP %s - %s",
                domain,
                response.status_code,
                prospeo_error_detail(response),
            )
            return None, 0

        response_payload = response.json()
        if response_payload.get("error") is True:
            logger.warning(
                "[Lead Researcher] Prospeo enrich-person failed for %s: %s",
                domain,
                response_payload.get("error_message") or response_payload.get("error_code") or response_payload,
            )
            return None, 0

        person = prospeo_person_payload(response_payload)
        if not person:
            return None, 0
        enriched = normalize_prospeo_contact(person)
        merged = {**contact, **{key: value for key, value in enriched.items() if value}}
        if enriched.get("email"):
            # The request uses only_verified_email=True; Prospeo can omit the status label.
            merged["email_status"] = enriched.get("email_status") or "VERIFIED"
        return merged, 1 if merged.get("email") else 0
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Prospeo enrich-person failed for %s: %s", domain, exc)
        return None, 0


async def find_contact_with_prospeo(domain: str) -> tuple[dict[str, Any] | None, bool, int]:
    api_key = os.getenv("PROSPEO_API_KEY")
    if not api_key:
        logger.warning("[Lead Researcher] Prospeo skipped: PROSPEO_API_KEY is not configured")
        return None, False, 0

    payload = {
        "page": 1,
        "filters": {"company": {"websites": {"include": [domain]}}},
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                PROSPEO_SEARCH_PERSON_URL,
                json=payload,
                headers=prospeo_headers(api_key),
            )
        if response.status_code == 429:
            logger.warning("[Lead Researcher] Prospeo rate limit hit while searching %s", domain)
            return None, False, 0
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Prospeo search-person failed for %s: HTTP %s - %s",
                domain,
                response.status_code,
                prospeo_error_detail(response),
            )
            return None, False, 0

        response_payload = response.json()
        if response_payload.get("error") is True:
            logger.warning("[Lead Researcher] Prospeo search-person failed for %s", domain)
            return None, False, 0

        contacts = [
            normalize_prospeo_contact(item)
            for item in (response_payload.get("results") or [])
            if isinstance(item, dict)
        ]
        credits_used = 0 if response_payload.get("free") is True or not contacts else 1
        candidates: list[dict[str, Any]] = []
        seen: set[int] = set()
        for priority in range(len(CONTACT_TITLE_PATTERNS) + 1):
            for index, contact in enumerate(contacts):
                if index not in seen and contact_title_priority(contact) == priority:
                    candidates.append(contact)
                    seen.add(index)

        for contact in candidates:
            if verified_domain_email(contact, domain):
                return public_contact(contact), True, credits_used
            enriched, enrich_credits = await enrich_person_with_prospeo(contact, domain)
            credits_used += enrich_credits
            if enriched and verified_domain_email(enriched, domain):
                return public_contact(enriched), True, credits_used

        logger.info("[Lead Researcher] Prospeo found no verified contact for %s", domain)
        return None, bool(contacts), credits_used
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Prospeo search-person failed for %s: %s", domain, exc)
        return None, False, 0


async def enrich_company_with_clearbit(domain: str) -> tuple[dict[str, Any], bool]:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(CLEARBIT_AUTOCOMPLETE_URL, params={"query": domain})
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Clearbit fallback failed for %s: HTTP %s",
                domain,
                response.status_code,
            )
            return {}, False

        results = response.json()
        if not isinstance(results, list) or not results:
            return {}, False
        company = results[0]
        if not isinstance(company, dict):
            return {}, False
        return {
            "name": company.get("name"),
            "domain": company.get("domain"),
            "logo": company.get("logo"),
        }, bool(company.get("name"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Clearbit fallback failed for %s: %s", domain, exc)
        return {}, False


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
    if not api_key:
        logger.warning("[Lead Researcher] Tavily skipped: TAVILY_API_KEY is not configured")
        return {"query_type": query_type, "query": query, "answer": None, "results": []}, 0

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
        if response.status_code == 429:
            logger.warning("[Lead Researcher] Tavily rate limit hit for query: %s", query)
            return {"query_type": query_type, "query": query, "answer": None, "results": []}, 0
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Tavily search failed for query %s: HTTP %s",
                query,
                response.status_code,
            )
            return {"query_type": query_type, "query": query, "answer": None, "results": []}, 0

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
        logger.warning("[Lead Researcher] Tavily search failed for query %s: %s", query, exc)
        return {"query_type": query_type, "query": query, "answer": None, "results": []}, 0


async def search_recent_company_signals(company_name: str | None, domain: str) -> tuple[dict[str, Any], bool, int]:
    subject = first_present(company_name, domain)
    queries = [
        ("recent_news", f"{subject} news 2025 2026"),
        ("hiring_financials", f"{subject} hiring funding layoffs 2026"),
    ]
    searches = await asyncio.gather(
        *(tavily_search(query, query_type) for query_type, query in queries)
    )

    answers: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    credits_used = 0
    for search_result, credits in searches:
        credits_used += credits
        if search_result.get("answer"):
            answers.append(
                {
                    "query_type": search_result.get("query_type"),
                    "query": search_result.get("query"),
                    "summary": search_result.get("answer"),
                }
            )
        for event in search_result.get("results") or []:
            url = event.get("url")
            key = str(url or f"{event.get('title')}:{event.get('summary')}").lower()
            if key in seen_urls:
                continue
            seen_urls.add(key)
            events.append(event)

    recent_news = {
        "queries": [{"type": query_type, "query": query} for query_type, query in queries],
        "summaries": answers,
        "events": events[:8],
        "searched_at": datetime.now(UTC).isoformat(),
    }
    logger.info(
        "[Lead Researcher] Tavily: %s recent events found, %s credits used",
        len(recent_news["events"]),
        credits_used,
    )
    return recent_news, bool(answers or events), credits_used


def parse_ai_json(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                return {}
    return {}


def known_location(apollo_data: dict[str, Any]) -> str:
    return ", ".join(
        str(value)
        for value in (apollo_data.get("country"), apollo_data.get("city"))
        if value
    )


def format_recent_news_for_prompt(recent_news: dict[str, Any] | None) -> str:
    if not recent_news:
        return "No recent live search results available."

    lines: list[str] = []
    for summary in recent_news.get("summaries") or []:
        lines.append(
            f"- Tavily query: {summary.get('query')}\n"
            f"  Summary: {summary.get('summary')}"
        )

    for event in (recent_news.get("events") or [])[:8]:
        parts = [
            f"- {event.get('title') or 'Untitled result'}",
            f"  Type: {event.get('query_type') or 'recent_news'}",
        ]
        if event.get("published_date"):
            parts.append(f"  Published: {event.get('published_date')}")
        if event.get("summary"):
            parts.append(f"  Summary: {event.get('summary')}")
        if event.get("url"):
            parts.append(f"  URL: {event.get('url')}")
        lines.append("\n".join(parts))

    return "\n".join(lines) if lines else "No recent live search results available."


async def enrich_with_ai(
    domain: str,
    apollo_data: dict[str, Any],
    recent_news: dict[str, Any] | None = None,
    clearbit_data: dict[str, Any] | None = None,
    primary_contact: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], int]:
    api_key = os.getenv("OPENROUTER_API_KEY") or os.getenv("OPEN_ROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OpenRouter key is not configured")

    system = (
        "You analyze B2B company research. Use only the supplied live data. "
        "Never invent company facts, contacts, funding, technology, or news. "
        "Mark pain signals, buying triggers, and outreach angles as inferences. "
        "For unknown scalar fields return JSON null; for unknown lists return []. "
        "Return valid JSON only."
    )
    prompt = f"""Reason over the evidence below for {domain}.

LIVE DATA FROM APOLLO (unknown fields are null):
{json.dumps(apollo_data, default=str)}

PROSPEO VERIFIED CONTACT:
{json.dumps(primary_contact, default=str)}

CLEARBIT FALLBACK:
{json.dumps(clearbit_data, default=str)}

RECENT NEWS FROM TAVILY:
{format_recent_news_for_prompt(recent_news)}

Do not use memory or outside knowledge. Do not fill null Apollo fields with guesses.
Pain signals and buying triggers are inferences, not established facts.
Only mention a specific recent event if it appears in RECENT NEWS.
If the supplied evidence is insufficient for an inference, return null or [].

Return this JSON object:
{{
  "pain_signals": [],
  "buying_triggers": [],
  "ideal_outreach_angle": null,
  "business_model": null,
  "growth_stage": null,
  "recent_signal_summary": null,
  "hiring_signals": [],
  "leadership_changes": [],
  "financial_signals": [],
  "product_launches": [],
  "recent_news_references": [],
  "data_confidence": {{
    "pain_signals": "inferred or unknown",
    "buying_triggers": "inferred or unknown",
    "ideal_outreach_angle": "inferred or unknown",
    "business_model": "inferred or unknown",
    "growth_stage": "inferred or unknown"
  }}
}}"""

    payload = {
        "model": os.getenv("OPENROUTER_MODEL") or os.getenv("OPEN_ROUTER_MODEL") or "openai/gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 1400,
        "temperature": 0.35,
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(OPENROUTER_URL, json=payload, headers=headers)
        if response.status_code == 429:
            raise RuntimeError("OpenRouter rate limit reached; retry research later")
        if response.status_code == 401:
            raise RuntimeError("OpenRouter key was rejected (HTTP 401)")
        if response.status_code >= 400:
            raise RuntimeError(f"OpenRouter research failed (HTTP {response.status_code})")
        content = response.json()["choices"][0]["message"]["content"]
        parsed = parse_ai_json(content)
        if not parsed:
            raise RuntimeError("OpenRouter returned invalid research JSON")
        logger.info("[Lead Researcher] AI enrichment completed for %s", domain)
        return parsed, 1000
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] AI enrichment failed for %s: %s", domain, exc)
        raise


def build_profile(
    lead: Lead,
    domain: str,
    apollo_data: dict[str, Any],
    clearbit_data: dict[str, Any],
    recent_news: dict[str, Any],
    ai_data: dict[str, Any],
    primary_contact: dict[str, Any] | None,
    data_sources: list[str],
    apollo_credits_used: int,
    prospeo_credits_used: int,
    tavily_credits_used: int,
) -> dict[str, Any]:
    tech_stack = list_from_unknown(apollo_data.get("technologies"))
    news_available = bool(recent_news.get("events") or recent_news.get("summaries"))
    ai_confidence = ai_data.get("data_confidence")
    if not isinstance(ai_confidence, dict):
        ai_confidence = {}
    data_confidence = {
        "company_name": (
            "apollo" if apollo_data.get("name") else "clearbit" if clearbit_data.get("name") else "unknown"
        ),
        "company_size": "apollo" if apollo_data.get("company_size") else "unknown",
        "industry": "apollo" if apollo_data.get("industry") else "unknown",
        "country": "apollo" if apollo_data.get("country") else "unknown",
        "city": "apollo" if apollo_data.get("city") else "unknown",
        "description": "apollo" if apollo_data.get("short_description") else "unknown",
        "funding_stage": "apollo" if apollo_data.get("latest_funding_stage") else "unknown",
        "founded_year": "apollo" if apollo_data.get("founded_year") else "unknown",
        "employee_count": "apollo" if apollo_data.get("estimated_num_employees") else "unknown",
        "estimated_revenue": "apollo" if apollo_data.get("estimated_revenue") else "unknown",
        "company_linkedin": "apollo" if apollo_data.get("linkedin_url") else "unknown",
        "tech_stack": "apollo" if tech_stack else "unknown",
        "primary_contact": "prospeo" if primary_contact else "unknown",
        "recent_news": "tavily" if news_available else "unknown",
    }
    for field in ("pain_signals", "buying_triggers", "ideal_outreach_angle", "business_model", "growth_stage"):
        value = ai_data.get(field)
        present = bool(inferred_list(value)) if isinstance(value, list) else bool(inferred_value(value))
        data_confidence[field] = clean_string(ai_confidence.get(field)) if present else "unknown"
        if not data_confidence[field]:
            data_confidence[field] = "inferred" if present else "unknown"

    return {
        "company_name": first_present(
            apollo_data.get("name"),
            clearbit_data.get("name"),
            lead.company_name,
            domain,
        ),
        "industry": first_present(apollo_data.get("industry"), lead.industry),
        "company_size": first_present(
            apollo_data.get("company_size"),
            lead.company_size,
        ),
        "country": first_present(apollo_data.get("country"), lead.country),
        "city": apollo_data.get("city"),
        "description": apollo_data.get("short_description"),
        "business_model": inferred_value(ai_data.get("business_model")),
        "growth_stage": inferred_value(ai_data.get("growth_stage")),
        "funding_stage": apollo_data.get("latest_funding_stage"),
        "estimated_revenue": apollo_data.get("estimated_revenue"),
        "employee_count": apollo_data.get("estimated_num_employees"),
        "tech_stack": tech_stack,
        "pain_signals": inferred_list(ai_data.get("pain_signals")),
        "buying_triggers": inferred_list(ai_data.get("buying_triggers")),
        "ideal_outreach_angle": inferred_value(ai_data.get("ideal_outreach_angle")),
        "recent_signal_summary": inferred_value(ai_data.get("recent_signal_summary")) if news_available else None,
        "hiring_signals": inferred_list(ai_data.get("hiring_signals")) if news_available else [],
        "leadership_changes": inferred_list(ai_data.get("leadership_changes")) if news_available else [],
        "financial_signals": inferred_list(ai_data.get("financial_signals")) if news_available else [],
        "product_launches": inferred_list(ai_data.get("product_launches")) if news_available else [],
        "recent_news_references": [
            {"title": event.get("title"), "url": event.get("url")}
            for event in (recent_news.get("events") or [])
            if isinstance(event, dict)
        ],
        "company_linkedin": apollo_data.get("linkedin_url"),
        "company_twitter": apollo_data.get("twitter_url"),
        "company_facebook": apollo_data.get("facebook_url"),
        "notable_facts": [],
        "founded_year": apollo_data.get("founded_year"),
        "funding_total": apollo_data.get("funding_total"),
        "keywords": list_from_unknown(apollo_data.get("keywords")),
        "alexa_ranking": apollo_data.get("alexa_ranking"),
        "clearbit_logo": clearbit_data.get("logo"),
        "recent_news": recent_news.get("events") or [],
        "recent_news_summaries": recent_news.get("summaries") or [],
        "tavily_queries": recent_news.get("queries") or [],
        "domain": domain,
        "primary_contact": primary_contact,
        "data_confidence": data_confidence,
        "data_sources": data_sources,
        "apollo_credits_used": apollo_credits_used,
        "prospeo_credits_used": prospeo_credits_used,
        "tavily_credits_used": tavily_credits_used,
        "enriched_at": datetime.now(UTC).isoformat(),
        "cache_ttl_days": 30,
    }


async def save_enrichment(db: Any, lead: Lead, profile: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    lead.company_name = clean_string(profile.get("company_name")) or lead.company_name
    lead.company_size = clean_string(profile.get("company_size"))
    lead.industry = clean_string(profile.get("industry"))
    lead.country = clean_string(profile.get("country"))
    lead.status = "ready"
    lead.updated_at = now

    primary_contact = profile.get("primary_contact")
    previous_contact = lead.contact_email or lead.contact_name
    if isinstance(primary_contact, dict):
        contact_email, _ = normalize_email_value(primary_contact.get("email"))
        lead.contact_name = clean_string(primary_contact.get("name"))
        lead.contact_title = clean_string(primary_contact.get("title"))
        lead.contact_email = contact_email
        lead.contact_linkedin = clean_string(primary_contact.get("linkedin"))
    else:
        lead.contact_name = None
        lead.contact_title = None
        lead.contact_email = None
        lead.contact_linkedin = None

    lead_profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
    if lead_profile is None:
        lead_profile = LeadProfile(lead_id=lead.id)
        db.add(lead_profile)
    if previous_contact and previous_contact != (lead.contact_email or lead.contact_name):
        lead_profile.persona_profile = None

    lead_profile.raw_enrichment = profile
    lead_profile.tech_stack = profile.get("tech_stack") or []
    lead_profile.pain_signals = profile.get("pain_signals") or []
    lead_profile.cached_at = now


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
    duration_ms = int((perf_counter() - started_at) * 1000)
    db.add(
        AgentRun(
            user_id=user_id,
            lead_id=lead_id,
            agent_name="lead_researcher",
            status=status_value,
            input=input_payload,
            output=output_payload,
            error=error,
            tokens_used=tokens_used,
            duration_ms=duration_ms,
        )
    )


def agent_output(profile: dict[str, Any], cache_hit: bool) -> dict[str, Any]:
    return {
        "company_name": profile.get("company_name"),
        "contacts_found": 1 if profile.get("primary_contact") else 0,
        "data_sources": profile.get("data_sources") or [],
        "apollo_credits_used": 0 if cache_hit else profile.get("apollo_credits_used") or 0,
        "prospeo_credits_used": 0 if cache_hit else profile.get("prospeo_credits_used") or 0,
        "tavily_credits_used": 0 if cache_hit else profile.get("tavily_credits_used") or 0,
        "recent_events_found": len(profile.get("recent_news") or []),
        "cache_hit": cache_hit,
    }


async def research_lead(lead_id: str, user_id: str) -> dict:
    started_at = perf_counter()
    user_uuid = UUID(str(user_id))
    lead_uuid = UUID(str(lead_id))
    lead_for_run: UUID | None = None
    input_payload: dict[str, Any] = {}
    ai_tokens = 0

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
            domain = normalize_domain(lead.company_domain) or guess_domain(lead.company_name)
            if not domain:
                raise ValueError("Lead has no domain or name to research")

            input_payload = {"domain": domain}
            # Ignore entries made by the abandoned multi-contact implementation.
            cache_key = f"lead_research:v2:{domain}"
            logger.info("[Lead Researcher] Starting: %s", domain)

            cached_profile = await load_cached_profile(cache_key)
            if cached_profile is not None:
                logger.info("[Lead Researcher] Cache hit for %s - skipping all API calls", domain)
                await save_enrichment(db, lead, cached_profile)
                await record_agent_run(
                    db,
                    user_uuid,
                    lead.id,
                    "completed",
                    started_at,
                    input_payload,
                    agent_output(cached_profile, cache_hit=True),
                    tokens_used=0,
                )
                await db.commit()
                return cached_profile

            apollo_data, apollo_used, apollo_credits_used = await enrich_company_with_apollo(domain)
            primary_contact, prospeo_used, prospeo_credits_used = await find_contact_with_prospeo(domain)

            company_for_search = first_present(apollo_data.get("name"), lead.company_name, domain)
            recent_news, tavily_used, tavily_credits_used = await search_recent_company_signals(
                clean_string(company_for_search),
                domain,
            )

            clearbit_data: dict[str, Any] = {}
            clearbit_used = False
            if not apollo_data.get("name"):
                clearbit_data, clearbit_used = await enrich_company_with_clearbit(domain)

            ai_data, ai_tokens = await enrich_with_ai(
                domain, apollo_data, recent_news, clearbit_data, primary_contact
            )

            data_sources: list[str] = []
            if apollo_used:
                data_sources.append("apollo")
            if prospeo_used:
                data_sources.append("prospeo")
            if clearbit_used:
                data_sources.append("clearbit")
            if tavily_used:
                data_sources.append("tavily")
            if ai_data:
                data_sources.append("ai")
            if not data_sources and ai_tokens:
                data_sources.append("ai_only")

            profile = build_profile(
                lead,
                domain,
                apollo_data,
                clearbit_data,
                recent_news,
                ai_data,
                primary_contact,
                data_sources,
                apollo_credits_used,
                prospeo_credits_used,
                tavily_credits_used,
            )
            await save_enrichment(db, lead, profile)
            await record_agent_run(
                db,
                user_uuid,
                lead.id,
                "completed",
                started_at,
                input_payload,
                agent_output(profile, cache_hit=False),
                tokens_used=ai_tokens,
            )
            await db.commit()
            await cache_profile(cache_key, profile)
            logger.info(
                "[Lead Researcher] Done in %.1fs - %s Apollo, %s Prospeo, %s Tavily credits used",
                perf_counter() - started_at,
                apollo_credits_used,
                prospeo_credits_used,
                tavily_credits_used,
            )
            return profile
        except Exception as exc:
            await db.rollback()
            logger.exception("[Lead Researcher] Failed for %s: %s", lead_id, exc)
            try:
                await record_agent_run(
                    db,
                    user_uuid,
                    lead_for_run,
                    "failed",
                    started_at,
                    input_payload or {"domain": None},
                    output_payload=None,
                    error=str(exc),
                    tokens_used=ai_tokens,
                )
                await db.commit()
            except Exception:  # noqa: BLE001
                await db.rollback()
                logger.exception("[Lead Researcher] Failed to record AgentRun")
            raise
