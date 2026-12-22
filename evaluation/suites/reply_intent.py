"""Reply intent accuracy: the real reply classifier on labeled replies.

analyze_reply only reads (the last email sent to the lead, none here) and calls
the model; it writes nothing. One temporary lead serves the whole suite and is
deleted in a finally block.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from evaluation import harness
from evaluation.metrics import confusion_matrix, prf
from services.analytics.stats import rate_block
from services.memory_service import INTENTS, analyze_reply

logger = logging.getLogger(__name__)

MAX_CASES = 60
CALLS_PER_CASE = 1


async def execute(ctx: Any) -> None:
    ids: dict[str, Any] = {"campaign_ids": [], "lead_ids": []}
    try:
        campaign_id = await harness.create_campaign(ctx.user_id, ctx.run_id, {"name": "Reply intent evaluation"})
        ids["campaign_ids"].append(campaign_id)
        lead_id = await harness.create_lead(
            ctx.user_id, campaign_id, {"company_name": "Eval Reply Co", "contact_name": "Eval Contact"}
        )
        ids["lead_ids"].append(lead_id)
        slots = asyncio.Semaphore(ctx.concurrency)

        async def one(case: dict[str, Any]) -> None:
            async with slots:
                try:
                    if await ctx.cancelled():
                        return
                    logger.info("[Eval] run=%s suite=reply_intent case=%s item=case", ctx.run_id, ctx.safe(case["name"]))
                    ctx.add_calls(1)
                    analysis = await analyze_reply(ctx.user_id, lead_id, str(case["input"].get("text") or ""))
                    expected = case.get("expected") or {}
                    predicted = {
                        "intent": analysis.get("intent"),
                        "sentiment": analysis.get("sentiment"),
                        "analysis_failed": bool(analysis.get("analysis_failed")),
                        "summary": analysis.get("summary"),
                    }
                    await ctx.save(
                        case["id"], "case",
                        output={"text": case["input"].get("text")},
                        predicted=predicted,
                        correct=predicted["intent"] == expected.get("intent"),
                        error="analysis_failed" if predicted["analysis_failed"] else None,
                    )
                except Exception as exc:  # noqa: BLE001
                    await ctx.save(case["id"], "case", error=f"{type(exc).__name__}: {str(exc)[:300]}")
                finally:
                    await ctx.step_done()

        await asyncio.gather(*(one(case) for case in ctx.cases[:MAX_CASES]))
    finally:
        await harness.cleanup(ids)


def compute_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [r for r in results if isinstance(r.get("predicted"), dict) and r.get("expected")]
    labels = [r["expected"].get("intent") for r in scored]
    preds = [r["predicted"].get("intent") for r in scored]
    correct = sum(1 for t, p in zip(labels, preds) if t == p)
    report = prf(labels, preds, INTENTS)
    with_sentiment = [r for r in scored if r["expected"].get("sentiment")]
    sentiment_ok = sum(1 for r in with_sentiment if r["predicted"].get("sentiment") == r["expected"]["sentiment"])
    misclassified = [
        {
            "case": r["case_name"],
            "text": (r.get("output") or {}).get("text"),
            "expected": r["expected"].get("intent"),
            "predicted": r["predicted"].get("intent"),
            "analysis_failed": r["predicted"].get("analysis_failed"),
        }
        for r in scored
        if r["predicted"].get("intent") != r["expected"].get("intent")
    ]
    return {
        "n_cases": len(results),
        "n_items": len(scored),
        "errors": sum(1 for r in results if r.get("error") and not isinstance(r.get("predicted"), dict)),
        "analysis_failed": sum(1 for r in scored if r["predicted"].get("analysis_failed")),
        "accuracy": rate_block(correct, len(scored)),
        "macro_f1": report["macro_f1"],
        "per_class": report["per_class"],
        "classes": list(INTENTS),
        "confusion": confusion_matrix(labels, preds, INTENTS),
        "sentiment_accuracy": rate_block(sentiment_ok, len(with_sentiment)),
        "misclassified": misclassified,
    }
