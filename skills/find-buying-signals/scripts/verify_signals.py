#!/usr/bin/env python3
"""Check buying-signal candidates against the saved search results. Trust nothing unchecked.

Standard library only. Mirrors Proscout's Signal Watcher verification.

Usage:
  python verify_signals.py --results results.json --candidates candidates.json \
      --out signals.json [--min-fit 60] [--max-age 60]

candidates.json: {"candidates": [{"result_id": 1, "company_name": "...", "domain": null,
  "signal_type": "funding|hiring|news", "event_summary": "...", "evidence_quote": "...",
  "event_date": null, "fit_score": 0, "fit_reason": "...", "matched_icp_points": ["..."]}]}

A candidate is kept only when:
  - its result_id exists and the evidence_quote appears VERBATIM in that result
  - the quote has no email address or phone number (company-level data only)
  - the company name appears in that result, and it is not just the publisher
  - the event is not older than --max-age days, and fit_score >= --min-fit
A domain is kept only if it literally appears in the result and is not a job board
or the publisher's own domain.

Strength = fit*0.7 + type bonus (funding/hiring 12, news 4) + recency bonus
(<=7 days 10, <=30 days 5), capped at 100; capped at 71 when the date is unknown.
Labels: high >= 72, medium >= 50, else low.
"""
from __future__ import annotations

import argparse
import email.utils
import json
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

QUERY_TYPES = ("funding", "hiring", "news")
JOB_BOARDS = (
    "boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co",
    "jobs.ashbyhq.com", "apply.workable.com", "wellfound.com",
)
TYPE_BONUS = {"funding": 12, "hiring": 12, "news": 4}
MIN_QUOTE_CHARS = 12
CURLY = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
                       "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"'})
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{8,}\d")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def norm_text(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "").translate(CURLY)).strip().lower()


def alnum(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def host_label(host: str) -> str:
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in {"co", "com", "org", "net", "ac", "gov"}:
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else (parts[0] if parts else "")


def is_job_board(host: str) -> bool:
    return any(host == board or host.endswith("." + board) for board in JOB_BOARDS)


def normalize_domain(value: object) -> str | None:
    if not value:
        return None
    domain = str(value).strip().lower()
    domain = re.sub(r"^[a-z][a-z0-9+.-]*://", "", domain)
    domain = domain.split("/")[0].split("?")[0].split("#")[0].split(":")[0].strip(".")
    domain = domain[4:] if domain.startswith("www.") else domain
    return domain if DOMAIN_RE.match(domain) else None


def parse_date(value: object) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        parsed = email.utils.parsedate_to_datetime(text)
        if parsed is not None:
            return parsed.date()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")[:32]).date()
    except ValueError:
        pass
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].strip() or text[:limit]


def name_in_result(name: str, haystack: str) -> bool:
    full = alnum(name)
    if full and full in haystack:
        return True
    tokens = [alnum(t) for t in re.split(r"[\s,]+", name) if len(alnum(t)) >= 4]
    return bool(tokens) and tokens[0] in haystack


def strength(fit: int, signal_type: str, event: date | None, today: date) -> tuple[int, str]:
    recency = 0
    if event is not None:
        age = (today - event).days
        recency = 10 if age <= 7 else 5 if age <= 30 else 0
    final = min(100, round(fit * 0.7 + TYPE_BONUS.get(signal_type, 0) + recency))
    if event is None:
        final = min(final, 71)
    return final, "high" if final >= 72 else "medium" if final >= 50 else "low"


def verify(raw: object, results: dict[int, dict], today: date, min_fit: int, max_age: int):
    if not isinstance(raw, dict):
        return None, "unverifiable"
    try:
        result = results.get(int(raw.get("result_id")))
    except (TypeError, ValueError):
        result = None
    if result is None:
        return None, "unverifiable"

    quote = re.sub(r"\s+", " ", str(raw.get("evidence_quote") or "")).strip().strip("\"'“”‘’ ")
    if len(quote) < MIN_QUOTE_CHARS or norm_text(quote) not in norm_text(result.get("content")):
        return None, "unverifiable"
    if EMAIL_RE.search(quote) or PHONE_RE.search(quote):
        return None, "unverifiable"

    url = str(result.get("url") or "")
    host = host_of(url)
    haystack = alnum(f"{url} {result.get('title')} {result.get('content')}")
    name = re.sub(r"\s+", " ", str(raw.get("company_name") or "")).strip()
    if not name or len(name) > 120 or not name_in_result(name, haystack):
        return None, "unverifiable"
    publisher = alnum(host_label(host))
    if alnum(name) == publisher and (is_job_board(host) or alnum(name) not in alnum(quote)):
        return None, "unverifiable"

    domain = normalize_domain(raw.get("domain"))
    if domain:
        source = f"{url} {result.get('title')} {result.get('content')}".lower()
        publisher_domain = alnum(host_label(domain)) == publisher and publisher not in alnum(name)
        if domain not in source or is_job_board(domain) or publisher_domain:
            domain = None

    signal_type = str(raw.get("signal_type") or "").strip().lower()
    if signal_type not in QUERY_TYPES:
        signal_type = result.get("query_type") if result.get("query_type") in QUERY_TYPES else "news"

    event = parse_date(result.get("published"))
    if event is None:
        model_date = parse_date(raw.get("event_date"))
        if model_date is not None and model_date <= today + timedelta(days=1):
            event = model_date
    if event is not None and (today - event).days > max_age:
        return None, "stale"

    try:
        fit = max(0, min(100, int(round(float(raw.get("fit_score"))))))
    except (TypeError, ValueError):
        fit = 0
    if fit < min_fit:
        return None, "low_fit"

    score, label = strength(fit, signal_type, event, today)
    points = raw.get("matched_icp_points")
    points = [clip(str(p), 120) for p in points if str(p).strip()][:8] if isinstance(points, list) else []
    return {
        "company_name": name,
        "domain": domain,
        "signal_type": signal_type,
        "event_summary": clip(str(raw.get("event_summary") or ""), 160) or clip(quote, 160),
        "evidence_url": url,
        "evidence_quote": clip(quote, 200),
        "event_date": event.isoformat() if event else None,
        "fit_score": fit,
        "fit_reason": clip(str(raw.get("fit_reason") or ""), 160),
        "matched_icp_points": points,
        "strength": score,
        "strength_label": label,
    }, None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", required=True)
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--min-fit", type=int, default=60)
    parser.add_argument("--max-age", type=int, default=60)
    args = parser.parse_args()

    with open(args.results, encoding="utf-8") as handle:
        results = {int(r["id"]): r for r in json.load(handle) if isinstance(r, dict) and "id" in r}
    with open(args.candidates, encoding="utf-8") as handle:
        data = json.load(handle)
    candidates = data.get("candidates") if isinstance(data, dict) else data

    today = date.today()
    kept: list[dict] = []
    seen: set[str] = set()
    dropped = {"unverifiable": 0, "duplicate": 0, "low_fit": 0, "stale": 0}
    for raw in candidates or []:
        verified, reason = verify(raw, results, today, args.min_fit, args.max_age)
        if verified is None:
            dropped[reason] += 1
            continue
        key = verified["domain"] or alnum(verified["company_name"])
        if key in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(key)
        kept.append(verified)

    kept.sort(key=lambda s: s["strength"], reverse=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump({"signals": kept, "dropped": dropped}, handle, ensure_ascii=False, indent=2)
    print(f"{len(kept)} verified signals saved to {args.out}; dropped: {dropped}")


if __name__ == "__main__":
    main()
