#!/usr/bin/env python3
"""Optional data-provider enrichment for a company domain.

Standard library only. Uses the user's own keys from the environment (never printed):
  APOLLO_API_KEY   - company firmographics (1 credit per lookup)
  PROSPEO_API_KEY  - decision makers with verified emails (credits per search/enrich)
Either key may be missing; that provider is skipped.

Usage:
  python enrich.py --domain acme.com --out prospects/acme.com/providers.json

Output JSON:
  {"domain": ..., "apollo": {...} | null, "contact": {...} | null,
   "contacts_found": bool, "notes": [...]}

The contact is the highest-priority title (CEO > founder > CRO > VP Sales > ...)
with an email that is VERIFIED and on the company's own domain.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

APOLLO_ORG_ENRICH_URL = "https://api.apollo.io/api/v1/organizations/enrich"
PROSPEO_SEARCH_PERSON_URL = "https://api.prospeo.io/search-person"
PROSPEO_ENRICH_PERSON_URL = "https://api.prospeo.io/enrich-person"
CONTACT_TITLE_PATTERNS = (
    r"\bceo\b|chief executive officer",
    r"co[ -]?founder",
    r"(?<!co[ -])\bfounder\b",
    r"\bcro\b|chief revenue officer",
    r"\bvp\b.*sales|vice president.*sales",
    r"head of sales",
    r"\bvp\b.*marketing|vice president.*marketing",
    r"\bcmo\b|chief marketing officer",
    r"\bcoo\b|chief operating officer",
    r"\bpresident\b",
    r"\bvp\b.*engineering|vice president.*engineering",
    r"\bcto\b|chief technology officer",
)
VERIFIED = {"VERIFIED", "VALID", "DELIVERABLE", "SAFE"}


def clean(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def http_json(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (urllib.error.URLError, TimeoutError, ValueError):
        return 0, None


def employee_range(count: int | None) -> str | None:
    if not count:
        return None
    for upper, label in ((10, "1-10"), (50, "11-50"), (200, "51-200"), (500, "201-500"),
                         (1000, "501-1000"), (5000, "1001-5000"), (10000, "5001-10000")):
        if count <= upper:
            return label
    return "10000+"


def apollo(domain: str, notes: list[str]) -> dict | None:
    key = clean(os.getenv("APOLLO_API_KEY"))
    if not key:
        notes.append("Apollo skipped: APOLLO_API_KEY not set")
        return None
    url = f"{APOLLO_ORG_ENRICH_URL}?{urllib.parse.urlencode({'domain': domain})}"
    status, payload = http_json(url, headers={"X-Api-Key": key, "accept": "application/json"})
    if status != 200 or not isinstance(payload, dict):
        notes.append(f"Apollo lookup failed (HTTP {status})")
        return None
    org = payload.get("organization") or payload.get("org") or payload.get("data")
    if not isinstance(org, dict) or not org:
        notes.append("Apollo returned no organization")
        return None
    funding = org.get("funding") if isinstance(org.get("funding"), dict) else {}
    try:
        employees = int(org.get("estimated_num_employees")) if org.get("estimated_num_employees") else None
    except (TypeError, ValueError):
        employees = None
    return {
        "name": org.get("name"),
        "industry": org.get("industry"),
        "estimated_num_employees": employees,
        "company_size": employee_range(employees),
        "country": org.get("country"),
        "city": org.get("city"),
        "founded_year": org.get("founded_year"),
        "short_description": org.get("short_description"),
        "latest_funding_stage": org.get("latest_funding_stage"),
        "funding_total": funding.get("funding_total") or org.get("funding_total"),
        "estimated_revenue": org.get("estimated_annual_revenue"),
        "technologies": org.get("technology_names") or [],
        "keywords": org.get("keywords") or [],
        "linkedin_url": org.get("linkedin_url"),
    }


def priority(title: str | None) -> int:
    for index, pattern in enumerate(CONTACT_TITLE_PATTERNS):
        if title and re.search(pattern, title, re.IGNORECASE):
            return index
    return len(CONTACT_TITLE_PATTERNS)


def normalize_person(item: dict) -> dict:
    person = item.get("person") if isinstance(item.get("person"), dict) else item
    first, last = clean(person.get("first_name")), clean(person.get("last_name"))
    name = clean(person.get("full_name") or person.get("name")) or " ".join(p for p in (first, last) if p)
    raw_email = person.get("email")
    if isinstance(raw_email, dict):
        email, status = clean(raw_email.get("email")), clean(raw_email.get("status"))
    else:
        email, status = clean(raw_email), clean(person.get("email_status") or person.get("verification_status"))
    return {
        "name": name or None,
        "title": clean(person.get("job_title") or person.get("title") or person.get("headline")),
        "email": email,
        "email_status": status,
        "linkedin": clean(person.get("linkedin_url")),
        "person_id": clean(person.get("person_id") or person.get("id")),
    }


def verified_on_domain(contact: dict, domain: str) -> bool:
    email = contact.get("email") or ""
    status = (contact.get("email_status") or "").upper()
    return bool(email) and email.rpartition("@")[2].lower() == domain.lower() and status in VERIFIED


def prospeo(domain: str, notes: list[str]) -> tuple[dict | None, bool]:
    key = clean(os.getenv("PROSPEO_API_KEY"))
    if not key:
        notes.append("Prospeo skipped: PROSPEO_API_KEY not set")
        return None, False
    headers = {"Content-Type": "application/json", "X-KEY": key}
    status, payload = http_json(
        PROSPEO_SEARCH_PERSON_URL, method="POST", headers=headers,
        body={"page": 1, "filters": {"company": {"websites": {"include": [domain]}}}},
    )
    if status != 200 or not isinstance(payload, dict) or payload.get("error") is True:
        notes.append(f"Prospeo search failed (HTTP {status})")
        return None, False
    contacts = [normalize_person(i) for i in payload.get("results") or [] if isinstance(i, dict)]
    contacts.sort(key=lambda c: priority(c.get("title")))
    for contact in contacts:
        if verified_on_domain(contact, domain):
            return contact, True
        data: dict = {"company_website": domain}
        if contact.get("person_id"):
            data["person_id"] = contact["person_id"]
        elif contact.get("name"):
            data["full_name"] = contact["name"]
            if contact.get("linkedin"):
                data["linkedin_url"] = contact["linkedin"]
        else:
            continue
        status, enriched = http_json(
            PROSPEO_ENRICH_PERSON_URL, method="POST", headers=headers,
            body={"only_verified_email": True, "enrich_mobile": False, "data": data},
        )
        if status != 200 or not isinstance(enriched, dict) or enriched.get("error") is True:
            continue
        person = enriched.get("response") or enriched.get("person") or enriched.get("data") or enriched
        if not isinstance(person, dict):
            continue
        merged = {**contact, **{k: v for k, v in normalize_person(person).items() if v}}
        if merged.get("email") and not merged.get("email_status"):
            merged["email_status"] = "VERIFIED"  # requested only_verified_email
        if verified_on_domain(merged, domain):
            return merged, True
    notes.append("Prospeo found no contact with a verified email on this domain")
    return None, bool(contacts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    domain = re.sub(r"^[a-z]+://", "", args.domain.strip().lower()).split("/")[0]
    domain = domain[4:] if domain.startswith("www.") else domain
    if "." not in domain:
        sys.exit(f"Not a domain: {args.domain}")

    notes: list[str] = []
    company = apollo(domain, notes)
    contact, contacts_found = prospeo(domain, notes)
    if contact:
        contact = {k: contact.get(k) for k in ("name", "title", "email", "linkedin")} | {"verification_status": "VERIFIED"}
    result = {"domain": domain, "apollo": company, "contact": contact, "contacts_found": contacts_found, "notes": notes}

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(f"Saved to {args.out}. Apollo: {'yes' if company else 'no'}; verified contact: {'yes' if contact else 'no'}")
    for note in notes:
        print(f"note: {note}")


if __name__ == "__main__":
    main()
