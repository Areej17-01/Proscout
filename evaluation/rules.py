"""Deterministic email checks. They run before the judge and override it.

The writers have no forbidden-phrase list of their own, so the list lives here.
"""

from __future__ import annotations

import re
from typing import Any

from services.claim_check import claim_check, claim_corpus

WORD_LIMITS = {"A": 100, "B": 120, "C": 130}
DEFAULT_WORD_LIMIT = 130
SUBJECT_MAX = 50

# Stock sales phrases that make a cold email read like a template. Matched case-insensitively on word boundaries.
FORBIDDEN_PHRASES = (
    "hope this email finds you well",
    "hope this finds you well",
    "hope you are doing well",
    "hope you're doing well",
    "i wanted to reach out",
    "i am reaching out",
    "i'm reaching out",
    "just checking in",
    "just following up",
    "touch base",
    "circle back",
    "synergy",
    "synergies",
    "game-changer",
    "game changer",
    "revolutionary",
    "revolutionize",
    "cutting-edge",
    "best-in-class",
    "world-class",
    "low-hanging fruit",
    "move the needle",
    "no-brainer",
    "act now",
    "limited time",
    "don't miss out",
    "guaranteed",
    "supercharge",
)

RULES = (
    "word_limit",
    "subject_len",
    "no_forbidden_phrases",
    "no_starts_with_I",
    "mentions_name",
    "no_unverified_claims",
    "no_banned_claims",
)
RULE_LABELS = {
    "word_limit": "word limit",
    "subject_len": "subject length",
    "no_forbidden_phrases": "no stock phrases",
    "no_starts_with_I": "does not open with I",
    "mentions_name": "mentions the company or contact",
    "no_unverified_claims": "no unverified statistics",
    "no_banned_claims": "no banned claims",
}

_GREETING = re.compile(r"^(hi|hello|hey|dear|good (morning|afternoon|evening))\b", re.IGNORECASE)
_I_START = re.compile(r"^I(\b|'|’)")


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9][\w'’.-]*", text or ""))


def _first_sentence_line(body: str) -> str:
    lines = [line.strip() for line in (body or "").splitlines() if line.strip()]
    if lines and _GREETING.match(lines[0]) and word_count(lines[0]) <= 6:
        lines = lines[1:]
    return lines[0] if lines else ""


def _phrase_hits(text: str) -> list[str]:
    lowered = (text or "").lower().replace("’", "'")
    return [p for p in FORBIDDEN_PHRASES if re.search(rf"(?<![\w-]){re.escape(p)}(?![\w-])", lowered)]


def case_corpus(ctx: dict[str, Any]) -> str:
    """What an email may cite: enrichment, persona, playbook text and digest, campaign ICP and offer."""
    playbook = ctx.get("playbook") or {}
    campaign = ctx.get("campaign") or {}
    return claim_corpus(
        ctx.get("enrichment"), ctx.get("persona"), ctx.get("lead"),
        playbook.get("text"), playbook.get("digest"),
        campaign.get("icp"), campaign.get("description"),
    )


def check_email_rules(subject: str, body: str, variant: str, ctx: dict[str, Any]) -> dict[str, Any]:
    """{rules: {rule: {passed, detail}}, passed, total, pass_rate, all_passed}."""
    subject, body = subject or "", body or ""
    full = f"{subject}\n{body}"
    rules: dict[str, dict[str, Any]] = {}

    words = word_count(body)
    limit = WORD_LIMITS.get(variant, DEFAULT_WORD_LIMIT)
    rules["word_limit"] = {"passed": words <= limit, "detail": f"{words} words (limit {limit} for variant {variant})"}

    rules["subject_len"] = {"passed": len(subject) <= SUBJECT_MAX, "detail": f"{len(subject)} characters (limit {SUBJECT_MAX})"}

    hits = _phrase_hits(full)
    rules["no_forbidden_phrases"] = {"passed": not hits, "detail": ", ".join(f'"{h}"' for h in hits) or "none found"}

    opening = _first_sentence_line(body)
    starts_i = bool(_I_START.match(opening))
    rules["no_starts_with_I"] = {"passed": not starts_i, "detail": f'Opens with: "{opening[:60]}"' if opening else "empty body"}

    lead = ctx.get("lead") or {}
    names = [n for n in (lead.get("company_name"), lead.get("contact_name")) if n]
    first = (lead.get("contact_name") or "").split()
    if first:
        names.append(first[0])
    lowered = full.lower()
    found = [n for n in names if n.lower() in lowered]
    rules["mentions_name"] = {"passed": bool(found), "detail": f"found: {found[0]}" if found else "no company or contact name"}

    claims = claim_check(full, case_corpus(ctx))
    rules["no_unverified_claims"] = {"passed": not claims, "detail": "; ".join(claims) or "none"}

    digest = (ctx.get("playbook") or {}).get("digest") or {}
    banned = [str(b) for b in digest.get("banned_claims") or [] if str(b).strip()]
    used = [b for b in banned if b.lower() in lowered]
    rules["no_banned_claims"] = {"passed": not used, "detail": ", ".join(f'"{b}"' for b in used) or "none used"}

    passed = sum(1 for r in rules.values() if r["passed"])
    return {
        "rules": rules,
        "passed": passed,
        "total": len(rules),
        "pass_rate": round(passed / len(rules), 4),
        "all_passed": passed == len(rules),
        "word_count": words,
    }
