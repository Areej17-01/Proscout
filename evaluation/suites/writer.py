"""Writer quality: the real message writer on temporary fictional leads, then rules, then the judge.

Nothing here sends: write_email_variants only saves drafts, and the fixture
(with those drafts and the writer's agent run) is deleted in a finally block.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Any

from agents.message_writer import write_email_variants
from evaluation import harness, llm
from evaluation.judge import CRITERIA, WOULD_SEND, judge_email
from evaluation.metrics import interval_block
from evaluation.rules import RULES, check_email_rules
from services.analytics.stats import rate_block

logger = logging.getLogger(__name__)

CALLS_PER_CASE = 4  # one writer call and three judge calls (retries are extra)


def case_ctx(case_input: dict[str, Any]) -> dict[str, Any]:
    return {
        "lead": case_input.get("lead") or {},
        "enrichment": case_input.get("enrichment") or {},
        "persona": case_input.get("persona") or {},
        "campaign": case_input.get("campaign") or {},
        "playbook": case_input.get("playbook"),
    }


async def _run_case(ctx: Any, case: dict[str, Any]) -> None:
    ids = None
    try:
        if await ctx.cancelled():
            return
        try:
            ids = await harness.build_writer_fixture(ctx.user_id, ctx.run_id, case["input"])
        except Exception as exc:  # noqa: BLE001
            ids = getattr(exc, "ids", None)
            raise
        ctx.add_calls(1)
        messages = await write_email_variants(str(ids["lead_id"]), str(ids["user_id"]))
        data = case_ctx(case["input"])
        for message in messages:
            key = message.variant or "A"
            logger.info("[Eval] run=%s suite=writer case=%s item=%s", ctx.run_id, ctx.safe(case["name"]), key)
            subject, body = message.subject or "", message.body or ""
            rules = check_email_rules(subject, body, key, data)
            judged = await judge_email(data, subject, body, rules)
            ctx.add_calls(judged.get("calls", 0))
            meta = message.meta or {}
            await ctx.save(
                case["id"], key,
                output={
                    "subject": subject,
                    "body": body,
                    "word_count": rules["word_count"],
                    "writer_gate_passed": meta.get("quality_passed"),
                    "writer_gate_issues": meta.get("quality_issues") or [],
                },
                rule_results=rules,
                judge=judged,
                overall=judged.get("overall"),
                error=judged.get("error"),
            )
    except Exception as exc:  # noqa: BLE001
        await ctx.save(case["id"], "case", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    finally:
        try:
            await harness.cleanup(ids)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Eval] run=%s cleanup failed: %s (cleanup_orphans will retry)", ctx.run_id, type(exc).__name__)
        await ctx.step_done()


async def execute(ctx: Any) -> None:
    slots = asyncio.Semaphore(ctx.concurrency)

    async def guarded(case: dict[str, Any]) -> None:
        async with slots:
            await _run_case(ctx, case)

    await asyncio.gather(*(guarded(case) for case in ctx.cases))


def compute_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    items = [r for r in results if r["item_key"] in ("A", "B", "C")]
    failed_cases = sorted({r["case_name"] for r in results if r["item_key"] == "case"})
    judged = [r for r in items if isinstance(r.get("judge"), dict) and r["judge"].get("scores")]
    with_rules = [r for r in items if isinstance(r.get("rule_results"), dict)]

    per_rule = {}
    for rule in RULES:
        failed = sum(1 for r in with_rules if not r["rule_results"]["rules"].get(rule, {}).get("passed", True))
        block = rate_block(len(with_rules) - failed, len(with_rules))
        per_rule[rule] = {**block, "failed": failed}
    all_passed = sum(1 for r in with_rules if r["rule_results"].get("all_passed"))

    gate_checked = [r for r in with_rules if (r.get("output") or {}).get("writer_gate_passed") is True]
    gate_fn = [r for r in gate_checked if not r["rule_results"].get("all_passed")]

    sends = Counter((r["judge"].get("would_send") or "unknown") for r in judged)
    by_variant = {
        key: interval_block([r["overall"] for r in judged if r["item_key"] == key])
        for key in ("A", "B", "C")
    }
    return {
        "n_cases": len({r["case_id"] for r in results}),
        "n_items": len(items),
        "n_judged": len(judged),
        "judge_failures": len(items) - len(judged),
        "failed_cases": failed_cases,
        "overall": interval_block([r["overall"] for r in judged]),
        "criteria": {c: interval_block([r["judge"]["scores"][c] for r in judged]) for c in CRITERIA},
        "capped_by_rules": sum(1 for r in judged if r["judge"].get("capped_by_rules")),
        "rules": per_rule,
        "all_rules": rate_block(all_passed, len(with_rules)),
        "gate_false_negatives": {
            "count": len(gate_fn),
            "of_gate_passed": len(gate_checked),
            "note": "The writer's own claim check passed but the independent rules failed.",
        },
        "would_send": {k: sends.get(k, 0) for k in (*WOULD_SEND, "unknown") if sends.get(k, 0) or k in WOULD_SEND},
        "by_variant": by_variant,
        "judge_model": llm.judge_model(),
        "judge_same_as_generator": llm.judge_same_as_generator(),
    }
