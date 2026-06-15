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
APOLLO_PEOPLE_SEARCH_URL = "https://api.apollo.io/api/v1/mixed_people/api_search"
CLEARBIT_AUTOCOMPLETE_URL = "https://autocomplete.clearbit.com/v1/companies/suggest"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
PROSPEO_ENRICH_PERSON_URL = "https://api.prospeo.io/enrich-person"
PROSPEO_SEARCH_PERSON_URL = "https://api.prospeo.io/search-person"
TAVILY_SEARCH_URL = "https://api.tavily.com/search"
CACHE_TTL_SECONDS = 2_592_000
CONTACT_TITLES = [
    "CEO",
    "Co-Founder",
    "Founder",
    "VP Sales",
    "Head of Sales",
    "VP Marketing",
    "CMO",
    "CTO",
    "VP Engineering",
    "COO",
    "President",
]


def clean_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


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
        domain = cache_key.removeprefix("lead_research:")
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


def apollo_auth_headers(api_key: str, mode: str) -> dict[str, str]:
    headers = {"accept": "application/json"}
    if mode == "bearer":
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["x-api-key"] = api_key
    return headers


async def enrich_company_with_apollo(
    domain: str,
    company_name: str | None = None,
) -> tuple[dict[str, Any], bool, int]:
    data = empty_apollo_data()
    api_key = os.getenv("APOLLO_API_KEY")
    if not api_key:
        logger.warning("[Lead Researcher] Apollo skipped: APOLLO_API_KEY is not configured")
        return data, False, 0

    try:
        params = {
            "domain": domain,
            "website": f"https://{domain}",
        }
        if company_name:
            params["name"] = company_name
        response: httpx.Response | None = None
        async with httpx.AsyncClient(timeout=10.0) as client:
            for auth_mode in ("bearer", "x-api-key"):
                response = await client.get(
                    APOLLO_ORG_ENRICH_URL,
                    params=params,
                    headers=apollo_auth_headers(api_key, auth_mode),
                )
                if response.status_code != 401:
                    break
                logger.warning(
                    "[Lead Researcher] Apollo enrichment auth failed for %s with %s auth",
                    domain,
                    auth_mode,
                )
        if response is None:
            return data, False, 0
        credits_used = 1
        if response.status_code == 429:
            logger.warning("[Lead Researcher] Apollo monthly limit reached - using AI-only enrichment")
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

        funding = org.get("funding") or {}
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


def normalize_apollo_contact(item: dict[str, Any]) -> dict[str, Any]:
    first_name = clean_string(item.get("first_name"))
    last_name = clean_string(item.get("last_name") or item.get("last_name_obfuscated"))
    name = clean_string(item.get("name")) or " ".join(
        part for part in (first_name, last_name) if part
    ).strip()
    email = clean_string(item.get("email"))
    if not email and item.get("has_email") is True:
        email = None
    return {
        "name": name or clean_string(item.get("email")) or "Unknown contact",
        "title": clean_string(item.get("title")),
        "email": email,
        "linkedin": clean_string(item.get("linkedin_url")),
        "seniority": clean_string(item.get("seniority")),
        "department": clean_string(item.get("department") or item.get("function")),
        "apollo_id": clean_string(item.get("id")),
        "has_email": item.get("has_email"),
    }


def apollo_contact_priority(contact: dict[str, Any], index: int) -> tuple[int, int]:
    seniority = str(contact.get("seniority") or "").lower()
    has_email = bool(contact.get("email"))
    if has_email and seniority in {"c_suite", "founder"}:
        return (0, index)
    if has_email and seniority == "vp":
        return (1, index)
    if has_email:
        return (2, index)
    if seniority in {"c_suite", "founder"}:
        return (3, index)
    return (4, index)


async def find_contacts_with_apollo(
    domain: str,
    organization_id: str | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool, int]:
    api_key = os.getenv("APOLLO_API_KEY")
    if not api_key or not organization_id:
        return None, [], False, 0

    try:
        query_params: list[tuple[str, str | int | bool]] = [
            ("page", 1),
            ("per_page", 5),
            ("include_similar_titles", True),
            ("q_organization_domains_list[]", domain),
            ("organization_ids[]", organization_id),
        ]
        query_params.extend(("person_titles[]", title) for title in CONTACT_TITLES)
        query_params.extend(
            ("person_seniorities[]", seniority)
            for seniority in ("owner", "founder", "c_suite", "vp", "head")
        )
        response: httpx.Response | None = None
        async with httpx.AsyncClient(timeout=10.0) as client:
            for auth_mode in ("bearer", "x-api-key"):
                headers = apollo_auth_headers(api_key, auth_mode)
                headers["Content-Type"] = "application/json"
                response = await client.post(
                    APOLLO_PEOPLE_SEARCH_URL,
                    headers=headers,
                    params=query_params,
                )
                if response.status_code != 401:
                    break
                logger.warning(
                    "[Lead Researcher] Apollo contacts auth failed for %s with %s auth",
                    domain,
                    auth_mode,
                )
        if response is None:
            return None, [], False, 0
        credits_used = 0
        if response.status_code == 429:
            logger.warning("[Lead Researcher] Apollo monthly limit reached - using AI-only enrichment")
            return None, [], False, credits_used
        if response.status_code == 403:
            logger.warning(
                "[Lead Researcher] Apollo contacts require a master API key for %s - %s",
                domain,
                apollo_error_detail(response),
            )
            return None, [], False, credits_used
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Apollo contacts failed for %s: HTTP %s - %s",
                domain,
                response.status_code,
                apollo_error_detail(response),
            )
            return None, [], False, credits_used

        raw = response.json()
        raw_people = raw.get("people") or raw.get("contacts") or raw.get("mixed_people") or []
        contacts = [
            normalize_apollo_contact(item)
            for item in raw_people
            if isinstance(item, dict)
        ]
        ranked = [
            contact
            for _, contact in sorted(
                enumerate(contacts),
                key=lambda pair: apollo_contact_priority(pair[1], pair[0]),
            )
        ][:3]
        primary = ranked[0] if ranked else None
        additional = ranked[1:3]
        logger.info("[Lead Researcher] Apollo contacts: %s found", len(ranked))
        return primary, additional, bool(ranked), credits_used
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Apollo contacts failed for %s: %s", domain, exc)
        return None, [], False, 1


def prospeo_headers(api_key: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-KEY": api_key,
    }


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
        "email_status": email_details.get("status") if email_details else None,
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


def prospeo_contact_priority(contact: dict[str, Any], index: int) -> tuple[int, int]:
    title = str(contact.get("title") or "").lower()
    seniority = str(contact.get("seniority") or "").lower()
    has_email = bool(contact.get("email"))
    is_founder = "founder" in title or seniority == "founder"
    is_c_suite = any(term in title for term in ("ceo", "chief", "president")) or seniority in {
        "c_suite",
        "owner",
    }
    is_vp = "vp " in f"{title} " or "vice president" in title or seniority == "vp"
    is_head = title.startswith("head of") or seniority == "head"
    is_growth_sales = any(term in title for term in ("sales", "growth", "revenue", "marketing", "gtm"))
    if has_email and (is_founder or is_c_suite):
        return (0, index)
    if has_email and (is_vp or is_head) and is_growth_sales:
        return (1, index)
    if has_email:
        return (2, index)
    if is_founder or is_c_suite:
        return (3, index)
    if (is_vp or is_head) and is_growth_sales:
        return (4, index)
    return (5, index)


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
        return merged, 1 if merged.get("email") else 0
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Prospeo enrich-person failed for %s: %s", domain, exc)
        return None, 0


async def find_contacts_with_prospeo(
    domain: str,
    company_name: str | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool, int]:
    api_key = os.getenv("PROSPEO_API_KEY")
    if not api_key:
        logger.warning("[Lead Researcher] Prospeo skipped: PROSPEO_API_KEY is not configured")
        return None, [], False, 0

    payload = {
        "page": 1,
        "filters": {
            "company": {
                "websites": {"include": [domain]},
            }
        },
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
            return None, [], False, 0
        if response.status_code >= 400:
            logger.warning(
                "[Lead Researcher] Prospeo search-person failed for %s: HTTP %s - %s",
                domain,
                response.status_code,
                prospeo_error_detail(response),
            )
            return None, [], False, 0

        response_payload = response.json()
        if response_payload.get("error") is True:
            logger.warning(
                "[Lead Researcher] Prospeo search-person failed for %s: %s",
                domain,
                response_payload.get("error_message") or response_payload.get("error_code") or response_payload,
            )
            return None, [], False, 0

        raw_results = response_payload.get("results") or []
        contacts = [
            normalize_prospeo_contact(item)
            for item in raw_results
            if isinstance(item, dict)
        ]
        ranked = [
            contact
            for _, contact in sorted(
                enumerate(contacts),
                key=lambda pair: prospeo_contact_priority(pair[1], pair[0]),
            )
        ][:5]
        credits_used = 0 if response_payload.get("free") is True or not ranked else 1

        enriched_by_id: dict[str, dict[str, Any]] = {}
        email_contact: dict[str, Any] | None = None
        for contact in ranked[:3]:
            enriched, enrich_credits = await enrich_person_with_prospeo(contact, domain)
            credits_used += enrich_credits
            if enriched:
                key = clean_string(enriched.get("prospeo_person_id")) or clean_string(enriched.get("name"))
                if key:
                    enriched_by_id[key] = enriched
                if enriched.get("email") and email_contact is None:
                    email_contact = enriched
                    break

        merged_ranked: list[dict[str, Any]] = []
        for contact in ranked:
            key = clean_string(contact.get("prospeo_person_id")) or clean_string(contact.get("name"))
            merged_ranked.append(enriched_by_id.get(key, contact) if key else contact)

        if email_contact:
            merged_ranked = [
                email_contact,
                *[
                    contact
                    for contact in merged_ranked
                    if (contact.get("prospeo_person_id"), contact.get("name"))
                    != (email_contact.get("prospeo_person_id"), email_contact.get("name"))
                ],
            ]

        primary = merged_ranked[0] if merged_ranked else None
        additional = merged_ranked[1:3]
        logger.info(
            "[Lead Researcher] Prospeo contacts: %s found, %s credits used",
            len(merged_ranked),
            credits_used,
        )
        return primary, additional, bool(merged_ranked), credits_used
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] Prospeo search-person failed for %s: %s", domain, exc)
        return None, [], False, 0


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
        ("hiring_financials", f"{subject} hiring layoffs funding 2026"),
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
    cached_profile: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], int]:
    api_key = os.getenv("OPENROUTER_API_KEY") or os.getenv("OPEN_ROUTER_API_KEY")
    if not api_key:
        logger.warning("[Lead Researcher] AI enrichment skipped: OPENROUTER_API_KEY is not configured")
        return {}, 0

    known = cached_profile or apollo_data
    if recent_news is None and cached_profile:
        recent_news = cached_profile.get("recent_news")
    apollo_name = known.get("company_name") or known.get("name")
    apollo_industry = known.get("industry")
    apollo_employees = (
        known.get("estimated_num_employees")
        or known.get("company_size")
        or known.get("company_size_range")
    )
    apollo_country = known.get("country")
    apollo_city = known.get("city")
    apollo_technologies = known.get("tech_stack") or known.get("technologies")
    apollo_funding_stage = known.get("funding_stage") or known.get("latest_funding_stage")
    apollo_description = known.get("description") or known.get("short_description")
    apollo_keywords = known.get("keywords")
    recent_news_context = format_recent_news_for_prompt(recent_news)

    system = (
        "You are a senior B2B sales research analyst at a top sales intelligence firm. "
        "Your job is to produce accurate, actionable company research profiles for outbound "
        "sales teams. You have deep knowledge of companies, industries, and B2B buying patterns. "
        "Respond with ONLY valid JSON. No markdown. No explanation. No code fences."
    )
    prompt = f"""Produce a complete B2B sales research profile for outbound sales targeting.

Company domain: {domain}

LIVE DATA FROM APOLLO:
Known company name: {apollo_name or 'Unknown'}
Known industry: {apollo_industry or 'Unknown'}
Known employee count: {apollo_employees or 'Unknown'}
Known location: {apollo_country or 'Unknown'}, {apollo_city or 'Unknown'}
Known tech stack: {apollo_technologies or 'Unknown'}
Known funding stage: {apollo_funding_stage or 'Unknown'}
Known description: {apollo_description or 'Unknown'}
Known keywords: {apollo_keywords or 'Unknown'}

RECENT NEWS FROM TAVILY LIVE WEB SEARCH:
{recent_news_context}

Using your knowledge of this company and domain, produce the most accurate and complete
profile possible. Treat LIVE DATA and RECENT NEWS as higher priority than your training
memory. Pain signals, buying triggers, and the outreach angle must reference recent real
events where available: funding, hiring, layoffs, product launches, partnerships,
acquisitions, market expansion, leadership changes, and financial signals.

Return ONLY this JSON:
{{
  "company_name": "official company name",
  "industry": "specific industry vertical e.g. 'B2B SaaS - Sales Intelligence' not just 'Software'",
  "company_size": "employee range e.g. '1000-5000'",
  "country": "country name",
  "city": "headquarters city",
  "description": "3 sentence company description: what they do, who their customers are, and what makes them notable",
  "business_model": "B2B/B2C/B2B2C/marketplace",
  "growth_stage": "startup/growth/scale/enterprise",
  "funding_stage": "bootstrapped/seed/series-a/series-b/series-c/public/acquired",
  "estimated_revenue": "revenue range if known e.g. '$10M-$50M ARR' or 'Unknown'",
  "tech_stack": ["list of tools and technologies they use"],
  "pain_signals": [
    "specific pain point a sales rep could reference in an email to this type of company",
    "another specific pain point",
    "a third pain point"
  ],
  "buying_triggers": [
    "recent event or situation that would make them buy now",
    "another buying trigger tied to live context"
  ],
  "ideal_outreach_angle": "one sentence on the best angle for cold outreach to this specific company",
  "company_linkedin": "linkedin.com/company/x or null",
  "recent_signal_summary": "2 sentence summary of the most important timely signal from RECENT NEWS",
  "hiring_signals": [
    "hiring growth/cuts/department signal from RECENT NEWS, or Unknown"
  ],
  "leadership_changes": [
    "recent CEO/CTO/executive change from RECENT NEWS, or Unknown"
  ],
  "financial_signals": [
    "recent revenue/funding/layoff/cost-cutting/spending signal from RECENT NEWS, or Unknown"
  ],
  "product_launches": [
    "recent launch/partnership/acquisition/market expansion from RECENT NEWS, or Unknown"
  ],
  "recent_news_references": [
    {{
      "title": "source title from RECENT NEWS",
      "url": "source URL",
      "why_it_matters": "why this source changes the outreach angle"
    }}
  ],
  "notable_facts": [
    "interesting fact about this company relevant to sales outreach",
    "another notable fact"
  ]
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
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(OPENROUTER_URL, json=payload, headers=headers)
        if response.status_code >= 400:
            logger.warning("[Lead Researcher] AI enrichment failed for %s: HTTP %s", domain, response.status_code)
            return {}, 1000
        content = response.json()["choices"][0]["message"]["content"]
        parsed = parse_ai_json(content)
        logger.info("[Lead Researcher] AI enrichment completed for %s", domain)
        return parsed, 1000
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Lead Researcher] AI enrichment failed for %s: %s", domain, exc)
        return {}, 1000


def needs_ai_refresh(profile: dict[str, Any]) -> bool:
    return not list_from_unknown(profile.get("pain_signals")) or not list_from_unknown(
        profile.get("buying_triggers")
    )


def merge_cached_profile(domain: str, cached_profile: dict[str, Any], ai_data: dict[str, Any]) -> dict[str, Any]:
    if not ai_data:
        return cached_profile
    profile = {**cached_profile}
    profile["pain_signals"] = list_from_unknown(
        first_present(profile.get("pain_signals"), ai_data.get("pain_signals"))
    )
    profile["buying_triggers"] = list_from_unknown(
        first_present(profile.get("buying_triggers"), ai_data.get("buying_triggers"))
    )
    for key in (
        "business_model",
        "growth_stage",
        "estimated_revenue",
        "ideal_outreach_angle",
        "recent_signal_summary",
        "notable_facts",
    ):
        profile[key] = first_present(profile.get(key), ai_data.get(key))
    for key in (
        "hiring_signals",
        "leadership_changes",
        "financial_signals",
        "product_launches",
        "recent_news_references",
    ):
        profile[key] = list_from_items(first_present(profile.get(key), ai_data.get(key)))
    profile["tech_stack"] = unique_list(
        list_from_unknown(profile.get("tech_stack")),
        list_from_unknown(ai_data.get("tech_stack")),
    )
    profile["data_sources"] = unique_list(
        list_from_unknown(profile.get("data_sources")),
        ["ai"],
    )
    profile.setdefault("company_name", domain)
    return profile


def build_profile(
    lead: Lead,
    domain: str,
    apollo_data: dict[str, Any],
    clearbit_data: dict[str, Any],
    recent_news: dict[str, Any],
    ai_data: dict[str, Any],
    primary_contact: dict[str, Any] | None,
    additional_contacts: list[dict[str, Any]],
    data_sources: list[str],
    apollo_credits_used: int,
    prospeo_credits_used: int,
    tavily_credits_used: int,
) -> dict[str, Any]:
    apollo_tech = list_from_unknown(apollo_data.get("technologies"))
    ai_tech = list_from_unknown(ai_data.get("tech_stack"))
    tech_stack = unique_list(apollo_tech, ai_tech)
    sources = data_sources or ["ai_only"]

    return {
        "company_name": first_present(
            apollo_data.get("name"),
            ai_data.get("company_name"),
            clearbit_data.get("name"),
            lead.company_name,
            domain,
        ),
        "industry": first_present(apollo_data.get("industry"), ai_data.get("industry"), lead.industry),
        "company_size": first_present(
            apollo_data.get("company_size"),
            ai_data.get("company_size"),
            lead.company_size,
        ),
        "country": first_present(apollo_data.get("country"), ai_data.get("country"), lead.country),
        "city": first_present(apollo_data.get("city"), ai_data.get("city")),
        "description": first_present(apollo_data.get("short_description"), ai_data.get("description")),
        "business_model": first_present(ai_data.get("business_model")),
        "growth_stage": first_present(ai_data.get("growth_stage")),
        "funding_stage": first_present(
            apollo_data.get("latest_funding_stage"),
            ai_data.get("funding_stage"),
        ),
        "estimated_revenue": first_present(ai_data.get("estimated_revenue")),
        "tech_stack": tech_stack,
        "pain_signals": list_from_unknown(ai_data.get("pain_signals")),
        "buying_triggers": list_from_unknown(ai_data.get("buying_triggers")),
        "ideal_outreach_angle": first_present(ai_data.get("ideal_outreach_angle")),
        "recent_signal_summary": first_present(ai_data.get("recent_signal_summary")),
        "hiring_signals": list_from_unknown(ai_data.get("hiring_signals")),
        "leadership_changes": list_from_unknown(ai_data.get("leadership_changes")),
        "financial_signals": list_from_unknown(ai_data.get("financial_signals")),
        "product_launches": list_from_unknown(ai_data.get("product_launches")),
        "recent_news_references": list_from_items(ai_data.get("recent_news_references")),
        "company_linkedin": first_present(
            apollo_data.get("linkedin_url"),
            ai_data.get("company_linkedin"),
        ),
        "company_twitter": apollo_data.get("twitter_url"),
        "company_facebook": apollo_data.get("facebook_url"),
        "notable_facts": list_from_unknown(ai_data.get("notable_facts")),
        "founded_year": first_present(apollo_data.get("founded_year"), ai_data.get("founded_year")),
        "funding_total": apollo_data.get("funding_total"),
        "keywords": list_from_unknown(apollo_data.get("keywords")),
        "alexa_ranking": apollo_data.get("alexa_ranking"),
        "clearbit_logo": clearbit_data.get("logo"),
        "recent_news": recent_news.get("events") or [],
        "recent_news_summaries": recent_news.get("summaries") or [],
        "tavily_queries": recent_news.get("queries") or [],
        "domain": domain,
        "primary_contact": primary_contact,
        "additional_contacts": additional_contacts[:2],
        "data_sources": sources,
        "apollo_credits_used": apollo_credits_used,
        "prospeo_credits_used": prospeo_credits_used,
        "tavily_credits_used": tavily_credits_used,
        "enriched_at": datetime.now(UTC).isoformat(),
        "cache_ttl_days": 30,
    }


async def save_enrichment(db: Any, lead: Lead, profile: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    lead.company_name = clean_string(profile.get("company_name")) or lead.company_name
    lead.company_size = clean_string(profile.get("company_size")) or lead.company_size
    lead.industry = clean_string(profile.get("industry")) or lead.industry
    lead.country = clean_string(profile.get("country")) or lead.country
    lead.status = "ready"
    lead.updated_at = now

    primary_contact = profile.get("primary_contact")
    if isinstance(primary_contact, dict):
        contact_email, _ = normalize_email_value(primary_contact.get("email"))
        lead.contact_name = clean_string(primary_contact.get("name")) or lead.contact_name
        lead.contact_title = clean_string(primary_contact.get("title")) or lead.contact_title
        lead.contact_email = contact_email or lead.contact_email
        lead.contact_linkedin = clean_string(primary_contact.get("linkedin")) or lead.contact_linkedin

    lead_profile = await db.scalar(select(LeadProfile).where(LeadProfile.lead_id == lead.id))
    if lead_profile is None:
        lead_profile = LeadProfile(lead_id=lead.id)
        db.add(lead_profile)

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
            cache_key = f"lead_research:{domain}"
            logger.info("[Lead Researcher] Starting: %s", domain)

            cached_profile = await load_cached_profile(cache_key)
            if cached_profile is not None:
                logger.info("[Lead Researcher] Cache hit for %s - skipping all API calls", domain)
                profile = cached_profile
                if needs_ai_refresh(cached_profile):
                    ai_data, ai_tokens = await enrich_with_ai(
                        domain,
                        empty_apollo_data(),
                        cached_profile=cached_profile,
                    )
                    profile = merge_cached_profile(domain, cached_profile, ai_data)
                await save_enrichment(db, lead, profile)
                await record_agent_run(
                    db,
                    user_uuid,
                    lead.id,
                    "completed",
                    started_at,
                    input_payload,
                    agent_output(profile, cache_hit=True),
                    tokens_used=ai_tokens,
                )
                await db.commit()
                return profile

            logger.info("[Lead Researcher] Cache miss - calling Apollo")
            apollo_data, apollo_used, org_credits = await enrich_company_with_apollo(
                domain,
                clean_string(lead.company_name),
            )
            apollo_credits_used = org_credits

            primary_contact = None
            additional_contacts: list[dict[str, Any]] = []
            contacts_used = False
            prospeo_used = False
            prospeo_credits_used = 0
            if apollo_data.get("org_id"):
                primary_contact, additional_contacts, contacts_used, people_credits = await find_contacts_with_apollo(
                    domain,
                    clean_string(apollo_data.get("org_id")),
                )
                apollo_credits_used += people_credits
            else:
                logger.info("[Lead Researcher] Apollo contacts skipped: no organization id")

            clearbit_data: dict[str, Any] = {}
            clearbit_used = False
            if not apollo_data.get("name"):
                clearbit_data, clearbit_used = await enrich_company_with_clearbit(domain)

            company_for_search = first_present(
                apollo_data.get("name"),
                clearbit_data.get("name"),
                lead.company_name,
                domain,
            )
            if primary_contact is None or not primary_contact.get("email"):
                (
                    prospeo_primary_contact,
                    prospeo_additional_contacts,
                    prospeo_used,
                    prospeo_credits_used,
                ) = await find_contacts_with_prospeo(
                    domain,
                    clean_string(company_for_search),
                )
                if prospeo_primary_contact is not None:
                    primary_contact = prospeo_primary_contact
                    additional_contacts = prospeo_additional_contacts

            recent_news, tavily_used, tavily_credits_used = await search_recent_company_signals(
                clean_string(company_for_search),
                domain,
            )

            ai_data, ai_tokens = await enrich_with_ai(domain, apollo_data, recent_news)

            data_sources: list[str] = []
            if apollo_used or contacts_used:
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
                additional_contacts,
                data_sources,
                apollo_credits_used,
                prospeo_credits_used,
                tavily_credits_used,
            )
            await save_enrichment(db, lead, profile)
            if apollo_credits_used > 0 or prospeo_credits_used > 0 or tavily_credits_used > 0:
                await cache_profile(cache_key, profile)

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
