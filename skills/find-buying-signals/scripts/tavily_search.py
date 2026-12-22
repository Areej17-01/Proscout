#!/usr/bin/env python3
"""Run Tavily web searches and save the raw results for verification.

Standard library only. Reads TAVILY_API_KEY from the environment (never printed).
Each basic search costs 1 Tavily credit.

Usage:
  python tavily_search.py --plan plan.json --out results.json [--max-age 60]
  python tavily_search.py --type research --query "Acme Inc news" --out results.json

plan.json: {"queries": [{"type": "funding|hiring|news|research", "query": "..."}]}

Search types (the script, not the model, chooses the Tavily parameters):
  funding  - news from the last month
  news     - news from the last month
  hiring   - job boards only (Greenhouse, Lever, Ashby, Workable, Wellfound), last month
  research - general web search with no time limit (company or person research)

Output: a JSON list of {id, query_type, query, title, url, content, published}
with duplicate URLs removed and results older than --max-age days dropped.
"""
from __future__ import annotations

import argparse
import email.utils
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from urllib.parse import urlparse, urlunparse

TAVILY_URL = "https://api.tavily.com/search"
JOB_BOARDS = [
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "jobs.lever.co",
    "jobs.ashbyhq.com",
    "apply.workable.com",
    "wellfound.com",
]
SEARCH_PARAMS = {
    "funding": {"topic": "news", "time_range": "month"},
    "news": {"topic": "news", "time_range": "month"},
    "hiring": {"topic": "general", "time_range": "month", "include_domains": JOB_BOARDS},
    "research": {"topic": "general"},
}
MAX_QUERY_CHARS = 140
MAX_TOTAL_RESULTS = 30


def canonical_url(url: str) -> str:
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), (parsed.hostname or "").lower(), path, "", parsed.query, ""))


def parse_published(value: object) -> date | None:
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


def search(key: str, query: str, qtype: str, max_results: int) -> list[dict]:
    params = SEARCH_PARAMS[qtype]
    payload = {
        "query": query[:MAX_QUERY_CHARS],
        "topic": params["topic"],
        "search_depth": "basic",
        "max_results": max(1, min(max_results, 20)),
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }
    if "time_range" in params:
        payload["time_range"] = params["time_range"]
    if "include_domains" in params:
        payload["include_domains"] = params["include_domains"]
    if payload["topic"] != "news":
        payload["include_published_date"] = True

    request = urllib.request.Request(
        TAVILY_URL,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.load(response)
            return [r for r in data.get("results") or [] if isinstance(r, dict)]
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                sys.exit(f"Tavily rejected TAVILY_API_KEY (HTTP {exc.code}).")
            if exc.code in (432, 433):
                sys.exit(f"Tavily credit limit reached on your plan (HTTP {exc.code}).")
            if attempt == 1 and (exc.code == 429 or exc.code >= 500):
                time.sleep(2)
                continue
            print(f"warning: search failed for {query!r}: HTTP {exc.code}", file=sys.stderr)
            return []
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 1:
                time.sleep(2)
                continue
            print(f"warning: search failed for {query!r}: {type(exc).__name__}", file=sys.stderr)
            return []
    return []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", help="JSON file with {'queries': [{type, query}]}")
    parser.add_argument("--type", choices=sorted(SEARCH_PARAMS), help="type for a single --query")
    parser.add_argument("--query", help="a single search query")
    parser.add_argument("--out", required=True, help="where to write the results JSON")
    parser.add_argument("--max-results", type=int, default=8, help="results per query (default 8)")
    parser.add_argument("--max-age", type=int, default=60, help="drop results older than N days (default 60)")
    args = parser.parse_args()

    key = (os.getenv("TAVILY_API_KEY") or "").strip()
    if not key:
        sys.exit("TAVILY_API_KEY is not set. Set it, or use your built-in web search instead.")

    if args.plan:
        with open(args.plan, encoding="utf-8") as handle:
            queries = json.load(handle).get("queries") or []
    elif args.query and args.type:
        queries = [{"type": args.type, "query": args.query}]
    else:
        parser.error("give --plan, or --type and --query")

    today = date.today()
    results: list[dict] = []
    seen: set[str] = set()
    stale = 0
    for index, item in enumerate(queries):
        qtype = str(item.get("type") or "").strip().lower()
        query = " ".join(str(item.get("query") or "").replace('"', " ").split())
        if qtype not in SEARCH_PARAMS or len(query) < 3:
            print(f"warning: skipped invalid query {item!r}", file=sys.stderr)
            continue
        if index:
            time.sleep(0.3)
        for raw in search(key, query, qtype, args.max_results):
            url = str(raw.get("url") or "").strip()
            if not url.lower().startswith(("http://", "https://")):
                continue
            canon = canonical_url(url)
            if canon in seen:
                continue
            seen.add(canon)
            published = parse_published(raw.get("published_date"))
            if published and (today - published).days > args.max_age:
                stale += 1
                continue
            results.append({
                "query_type": qtype,
                "query": query,
                "title": str(raw.get("title") or "").strip(),
                "url": url,
                "content": str(raw.get("content") or "").strip(),
                "published": published.isoformat() if published else None,
            })

    results = results[:MAX_TOTAL_RESULTS]
    for number, item in enumerate(results, start=1):
        item["id"] = number
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False, indent=2)
    print(f"{len(results)} results saved to {args.out} ({stale} stale dropped, {len(queries)} searches run)")


if __name__ == "__main__":
    main()
