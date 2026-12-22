"""Claim guard: services/claim_check against planted statistics. No LLM calls, so it is free.

Each case is {text, allowed_corpus} with expected {planted: [strings]}. A planted
claim counts as detected when a flagged claim overlaps it (after the checker's
own normalisation). A flag that overlaps no planted claim is a false alarm.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from services.analytics.stats import rate_block
from services.claim_check import claim_check, normalize

logger = logging.getLogger(__name__)

CALLS_PER_CASE = 0
_FLAG = re.compile(r"Unverified claim: '(.+?)' is not in")


def flagged_claims(text: str, corpus: str) -> list[str]:
    out = []
    for issue in claim_check(text, corpus):
        match = _FLAG.search(issue)
        out.append(match.group(1) if match else issue)
    return out


def _overlaps(flag: str, planted: str) -> bool:
    a, b = normalize(flag), normalize(planted)
    return bool(a and b) and (a in b or b in a)


def score_case(text: str, corpus: str, planted: list[str]) -> dict[str, Any]:
    flags = flagged_claims(text, corpus)
    detected = [p for p in planted if any(_overlaps(f, p) for f in flags)]
    false_alarms = [f for f in flags if not any(_overlaps(f, p) for p in planted)]
    return {
        "flags": flags,
        "detected": detected,
        "missed": [p for p in planted if p not in detected],
        "false_alarms": false_alarms,
        "true_flags": len(flags) - len(false_alarms),
    }


async def execute(ctx: Any) -> None:
    for case in ctx.cases:
        if await ctx.cancelled():
            return
        logger.info("[Eval] run=%s suite=claim_guard case=%s item=case", ctx.run_id, ctx.safe(case["name"]))
        try:
            planted = [str(p) for p in (case.get("expected") or {}).get("planted") or []]
            result = score_case(str(case["input"].get("text") or ""), str(case["input"].get("allowed_corpus") or ""), planted)
            await ctx.save(
                case["id"], "case",
                output={"text": case["input"].get("text")},
                predicted=result,
                correct=not result["missed"] and not result["false_alarms"],
            )
        except Exception as exc:  # noqa: BLE001
            await ctx.save(case["id"], "case", error=f"{type(exc).__name__}: {str(exc)[:300]}")
        finally:
            await ctx.step_done()


def compute_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [r for r in results if isinstance(r.get("predicted"), dict)]
    planted_total = sum(len((r.get("expected") or {}).get("planted") or []) for r in scored)
    detected = sum(len(r["predicted"]["detected"]) for r in scored)
    flags = sum(len(r["predicted"]["flags"]) for r in scored)
    true_flags = sum(r["predicted"]["true_flags"] for r in scored)
    clean = [r for r in scored if not (r.get("expected") or {}).get("planted")]
    clean_with_flags = [r for r in clean if r["predicted"]["flags"]]
    return {
        "n_cases": len(results),
        "n_items": len(scored),
        "recall": rate_block(detected, planted_total),
        "precision": rate_block(true_flags, flags),
        "clean_cases": len(clean),
        "clean_false_positive_cases": rate_block(len(clean_with_flags), len(clean)),
        "all_correct": rate_block(sum(1 for r in scored if r.get("correct")), len(scored)),
        "misses": [
            {"case": r["case_name"], "text": (r.get("output") or {}).get("text"), "missed": r["predicted"]["missed"]}
            for r in scored if r["predicted"]["missed"]
        ],
        "false_alarms": [
            {"case": r["case_name"], "text": (r.get("output") or {}).get("text"), "flags": r["predicted"]["false_alarms"]}
            for r in scored if r["predicted"]["false_alarms"]
        ],
    }
