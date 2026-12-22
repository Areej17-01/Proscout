"""Starts, tracks and compares evaluation runs.

A run executes in a background task (references kept in _tasks), always ends
in a terminal status, and records what produced it: generator model, judge
model, a hash of the writer code and a hash of the approved lessons.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update

from database.connection import AsyncSessionLocal
from evaluation import harness, llm
from evaluation.metrics import diff_block, prf
from evaluation.models import (
    LLM_SUITES,
    OPEN_RUN_STATUSES,
    SUITES,
    EvalCase,
    EvalResult,
    EvalRun,
    WritingLesson,
)
from evaluation.suites import claim_guard, reply_intent, writer
from services.memory_service import INTENTS

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
DATASETS = Path(__file__).resolve().parent / "datasets"
SEED_FILES = {"writer": "writer_cases.json", "reply_intent": "reply_cases.json", "claim_guard": "claim_cases.json"}
SUITE_MODULES = {"writer": writer, "reply_intent": reply_intent, "claim_guard": claim_guard}
SUITE_LABELS = {"writer": "Writer quality", "reply_intent": "Reply intent", "claim_guard": "Claim guard"}
WRITER_FILES = (
    "agents/message_writer.py",
    "agents/followup_writer.py",
    "services/notion_playbooks.py",
    "services/claim_check.py",
)
CONFIG_FIELDS = ("model", "judge_model", "writer_hash", "lessons_hash", "git_commit")
CASE_TIE = 0.25  # case-level overall means within this many points count as a tie
CAVEAT = "LLM outputs vary between runs; with few cases only large effects are detectable."

_tasks: set[asyncio.Task] = set()


class EvalError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _int_env(name: str, default: int, low: int = 1, high: int = 1000) -> int:
    try:
        value = int((os.getenv(name) or "").strip() or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def daily_cap() -> int:
    return _int_env("EVAL_DAILY_RUN_CAP", 6, 0, 1000)


def max_writer_cases() -> int:
    return _int_env("EVAL_MAX_WRITER_CASES", 12, 1, 100)


def concurrency() -> int:
    return _int_env("EVAL_CONCURRENCY", 2, 1, 8)


def safe(text: Any) -> str:
    """ASCII-only text for log lines."""
    return str(text).encode("ascii", "replace").decode()[:80]


def check_suite(suite: str) -> str:
    if suite not in SUITES:
        raise EvalError(400, f"Unknown suite. Use one of: {', '.join(SUITES)}")
    return suite


# ------------------------------------------------------------------ attribution


def writer_hash() -> str:
    digest = hashlib.sha256()
    for rel in WRITER_FILES:
        path = ROOT / rel
        digest.update(rel.encode())
        digest.update(path.read_bytes() if path.exists() else b"missing")
    return digest.hexdigest()[:12]


async def approved_lesson_texts(user_id: UUID) -> list[str]:
    async with AsyncSessionLocal() as db:
        return list(await db.scalars(
            select(WritingLesson.text).where(WritingLesson.user_id == user_id, WritingLesson.status == "approved")
        ))


async def lessons_hash(user_id: UUID) -> str:
    texts = sorted(await approved_lesson_texts(user_id))
    return hashlib.sha256("\n".join(texts).encode()).hexdigest()[:12]


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=3, check=False
        )
        return out.stdout.strip() or None if out.returncode == 0 else None
    except Exception:  # noqa: BLE001
        return None


async def run_config(user_id: UUID) -> dict[str, Any]:
    return {
        "model": llm.generator_model(),
        "judge_model": llm.judge_model(),
        "judge_same_as_generator": llm.judge_same_as_generator(),
        "writer_hash": writer_hash(),
        "lessons_hash": await lessons_hash(user_id),
        "git_commit": await asyncio.to_thread(_git_commit),
    }


# ------------------------------------------------------------------ cases


async def seed_cases(user_id: UUID) -> dict[str, int]:
    """Import the seed datasets. Idempotent: a case whose name exists for the suite is skipped."""
    added: dict[str, int] = {}
    async with AsyncSessionLocal() as db:
        for suite, filename in SEED_FILES.items():
            cases = json.loads((DATASETS / filename).read_text(encoding="utf-8"))
            existing = set(await db.scalars(select(EvalCase.name).where(EvalCase.user_id == user_id, EvalCase.suite == suite)))
            new = [c for c in cases if c["name"] not in existing]
            for case in new:
                db.add(EvalCase(
                    user_id=user_id, suite=suite, name=case["name"], source="seed",
                    tags=case.get("tags") or [], input=case["input"], expected=case.get("expected"), active=True,
                ))
            added[suite] = len(new)
        await db.commit()
    return added


async def active_cases(user_id: UUID, suite: str) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(
            select(EvalCase)
            .where(EvalCase.user_id == user_id, EvalCase.suite == suite, EvalCase.active.is_(True))
            .order_by(EvalCase.created_at, EvalCase.name)
        )).all()
    cases = [{"id": r.id, "name": r.name, "input": r.input or {}, "expected": r.expected or {}} for r in rows]
    if suite == "writer":
        cases = cases[: max_writer_cases()]
    elif suite == "reply_intent":
        cases = cases[: reply_intent.MAX_CASES]
    return cases


# ------------------------------------------------------------------ plan and start


async def runs_today(user_id: UUID) -> int:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    async with AsyncSessionLocal() as db:
        return int(await db.scalar(
            select(func.count(EvalRun.id)).where(
                EvalRun.user_id == user_id, EvalRun.suite.in_(LLM_SUITES), EvalRun.created_at >= start
            )
        ) or 0)


async def plan(user_id: UUID, suite: str) -> dict[str, Any]:
    check_suite(suite)
    n = len(await active_cases(user_id, suite))
    calls = n * SUITE_MODULES[suite].CALLS_PER_CASE
    return {
        "suite": suite,
        "n_cases": n,
        "est_llm_calls": calls,
        "runs_today": await runs_today(user_id),
        "daily_cap": daily_cap(),
        "counts_toward_cap": suite in LLM_SUITES,
        "generator_model": llm.generator_model(),
        "judge_model": llm.judge_model() if suite == "writer" else None,
        "judge_same_as_generator": llm.judge_same_as_generator() if suite == "writer" else False,
        "setup_error": llm.judge_setup_error() if suite in LLM_SUITES else None,
        "max_writer_cases": max_writer_cases(),
        "concurrency": concurrency(),
    }


async def start_run(user_id: UUID, suite: str, label: str | None = None) -> UUID:
    check_suite(suite)
    if suite in LLM_SUITES:
        problem = llm.judge_setup_error()
        if problem:
            raise EvalError(400, problem)
        if await runs_today(user_id) >= daily_cap():
            raise EvalError(429, f"Daily evaluation limit reached ({daily_cap()} runs). Raise EVAL_DAILY_RUN_CAP or try tomorrow.")
    async with AsyncSessionLocal() as db:
        open_run = await db.scalar(
            select(EvalRun.id).where(EvalRun.user_id == user_id, EvalRun.suite == suite, EvalRun.status.in_(OPEN_RUN_STATUSES))
        )
    if open_run:
        raise EvalError(409, "A run of this suite is already in progress")
    cases = await active_cases(user_id, suite)
    if not cases:
        raise EvalError(400, "Load the seed cases first")
    config = await run_config(user_id)
    async with AsyncSessionLocal() as db:
        run = EvalRun(
            user_id=user_id, suite=suite, status="queued", label=(label or "").strip()[:120] or None,
            config=config, progress_total=len(cases), n_cases=len(cases),
        )
        db.add(run)
        await db.commit()
        run_id = run.id
    task = asyncio.get_running_loop().create_task(_execute(run_id), name=f"eval-{run_id}")
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return run_id


class RunContext:
    def __init__(self, run: EvalRun, cases: list[dict[str, Any]]) -> None:
        self.run_id = run.id
        self.user_id = run.user_id
        self.suite = run.suite
        self.cases = cases
        self.concurrency = concurrency()
        self.llm_calls = 0
        self.safe = safe

    def add_calls(self, n: int) -> None:
        self.llm_calls += int(n or 0)

    async def cancelled(self) -> bool:
        async with AsyncSessionLocal() as db:
            return bool(await db.scalar(select(EvalRun.cancel_requested).where(EvalRun.id == self.run_id)))

    async def step_done(self) -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(EvalRun).where(EvalRun.id == self.run_id).values(
                    progress_done=EvalRun.progress_done + 1, llm_calls=self.llm_calls
                )
            )
            await db.commit()

    async def save(self, case_id: UUID, item_key: str, **fields: Any) -> None:
        async with AsyncSessionLocal() as db:
            db.add(EvalResult(run_id=self.run_id, case_id=case_id, item_key=item_key, **fields))
            await db.commit()


async def _execute(run_id: UUID) -> None:
    ctx: RunContext | None = None
    status, error = "failed", None
    try:
        async with AsyncSessionLocal() as db:
            run = await db.get(EvalRun, run_id)
            run.status, run.started_at = "running", datetime.now(UTC)
            await db.commit()
            user_id, suite = run.user_id, run.suite
        try:
            await harness.cleanup_orphans()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Eval] orphan cleanup failed: %s", type(exc).__name__)
        cases = await active_cases(user_id, suite)
        ctx = RunContext(run, cases)
        await SUITE_MODULES[suite].execute(ctx)
        status = "canceled" if await ctx.cancelled() else "completed"
    except Exception as exc:  # noqa: BLE001
        status, error = "failed", f"{type(exc).__name__}: {str(exc)[:500]}"
        logger.warning("[Eval] run=%s failed: %s", run_id, type(exc).__name__)
    finally:
        metrics, n_items = None, None
        try:
            async with AsyncSessionLocal() as db:
                suite = (await db.get(EvalRun, run_id)).suite
            results = await result_dicts(run_id)
            metrics = SUITE_MODULES[suite].compute_metrics(results)
            metrics["partial"] = status != "completed"
            n_items = metrics.get("n_items")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Eval] run=%s metrics failed: %s", run_id, type(exc).__name__)
            error = error or f"Could not compute metrics: {type(exc).__name__}"
            if status == "completed":
                status = "failed"
        calls = ctx.llm_calls if ctx else 0
        async with AsyncSessionLocal() as db:
            await db.execute(update(EvalRun).where(EvalRun.id == run_id).values(
                status=status, error=error, metrics=metrics, n_items=n_items, llm_calls=calls,
                finished_at=datetime.now(UTC),
            ))
            await db.commit()
        logger.info("[Eval] run=%s status=%s llm_calls=%s", run_id, status, calls)


async def fail_stale_runs() -> int:
    """At startup: runs left queued or running by a restart are failed, and orphaned fixtures removed."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(EvalRun).where(EvalRun.status.in_(OPEN_RUN_STATUSES)).values(
                status="failed", error="Interrupted by a server restart", finished_at=datetime.now(UTC)
            )
        )
        await db.commit()
    await harness.cleanup_orphans()
    return result.rowcount or 0


async def shutdown_runs() -> None:
    for task in list(_tasks):
        task.cancel()


# ------------------------------------------------------------------ reading


async def owned_run(user_id: UUID, run_id: UUID) -> EvalRun:
    async with AsyncSessionLocal() as db:
        run = await db.scalar(select(EvalRun).where(EvalRun.id == run_id, EvalRun.user_id == user_id))
    if run is None:
        raise EvalError(404, "Run not found")
    return run


async def result_dicts(run_id: UUID) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(EvalResult, EvalCase.name, EvalCase.expected, EvalCase.input)
            .outerjoin(EvalCase, EvalCase.id == EvalResult.case_id)
            .where(EvalResult.run_id == run_id)
            .order_by(EvalResult.created_at)
        )).all()
    return [
        {
            "id": r.id,
            "case_id": r.case_id,
            "case_name": name or "(deleted case)",
            "case_input": case_input or {},
            "expected": expected or {},
            "item_key": r.item_key,
            "output": r.output,
            "rule_results": r.rule_results,
            "judge": r.judge,
            "overall": r.overall,
            "predicted": r.predicted,
            "correct": r.correct,
            "error": r.error,
        }
        for r, name, expected, case_input in rows
    ]


async def baseline_run(user_id: UUID, suite: str) -> EvalRun | None:
    async with AsyncSessionLocal() as db:
        return await db.scalar(
            select(EvalRun).where(EvalRun.user_id == user_id, EvalRun.suite == suite, EvalRun.baseline.is_(True))
        )


async def set_baseline(user_id: UUID, run_id: UUID) -> None:
    run = await owned_run(user_id, run_id)
    if run.status != "completed":
        raise EvalError(400, "Only a completed run can be the baseline")
    async with AsyncSessionLocal() as db:
        await db.execute(update(EvalRun).where(
            EvalRun.user_id == user_id, EvalRun.suite == run.suite, EvalRun.baseline.is_(True)
        ).values(baseline=False))
        await db.execute(update(EvalRun).where(EvalRun.id == run_id).values(baseline=True))
        await db.commit()


async def request_cancel(user_id: UUID, run_id: UUID) -> None:
    run = await owned_run(user_id, run_id)
    if run.status not in OPEN_RUN_STATUSES:
        raise EvalError(409, "This run has already finished")
    async with AsyncSessionLocal() as db:
        await db.execute(update(EvalRun).where(EvalRun.id == run_id).values(cancel_requested=True))
        await db.commit()


def changed_since(run: EvalRun, baseline: EvalRun | None) -> dict[str, bool]:
    if baseline is None or baseline.id == run.id:
        return {"writers_changed_since_baseline": False, "lessons_changed_since_baseline": False}
    a, b = run.config or {}, baseline.config or {}
    return {
        "writers_changed_since_baseline": a.get("writer_hash") != b.get("writer_hash"),
        "lessons_changed_since_baseline": a.get("lessons_hash") != b.get("lessons_hash"),
    }


# ------------------------------------------------------------------ comparison


def _pairs(run_results: list[dict], base_results: list[dict]) -> list[tuple[dict, dict]]:
    base = {(r["case_id"], r["item_key"]): r for r in base_results if r["case_id"]}
    return [(r, base[(r["case_id"], r["item_key"])]) for r in run_results if r["case_id"] and (r["case_id"], r["item_key"]) in base]


def _scores(r: dict) -> dict | None:
    judge = r.get("judge")
    return judge.get("scores") if isinstance(judge, dict) and judge.get("scores") else None


def _compare_writer(pairs: list[tuple[dict, dict]]) -> dict[str, Any]:
    from evaluation.judge import CRITERIA
    from evaluation.rules import RULES

    pairs = [(a, b) for a, b in pairs if a["item_key"] in ("A", "B", "C")]
    judged = [(a, b) for a, b in pairs if _scores(a) and _scores(b)]
    ruled = [(a, b) for a, b in pairs if a.get("rule_results") and b.get("rule_results")]
    criteria = {c: diff_block([_scores(a)[c] - _scores(b)[c] for a, b in judged]) for c in CRITERIA}
    overall = diff_block([a["overall"] - b["overall"] for a, b in judged])

    def rate(items: list[dict], rule: str | None) -> float | None:
        if not items:
            return None
        ok = [i["rule_results"]["all_passed"] if rule is None else i["rule_results"]["rules"].get(rule, {}).get("passed", True) for i in items]
        return round(sum(1 for x in ok if x) / len(ok), 4)

    run_items, base_items = [a for a, _ in ruled], [b for _, b in ruled]
    rules = {
        rule: {"run": rate(run_items, rule), "baseline": rate(base_items, rule)}
        for rule in RULES
    }
    for block in rules.values():
        block["delta"] = None if block["run"] is None else round(block["run"] - block["baseline"], 4)
    all_rules = diff_block([int(a["rule_results"]["all_passed"]) - int(b["rule_results"]["all_passed"]) for a, b in ruled])
    all_rules.update(run=rate(run_items, None), baseline=rate(base_items, None))

    by_case: dict[Any, list[float]] = {}
    for a, b in judged:
        by_case.setdefault(a["case_id"], []).append(a["overall"] - b["overall"])
    case_means = [sum(v) / len(v) for v in by_case.values()]
    return {
        "n_pairs": len(judged),
        "n_rule_pairs": len(ruled),
        "overall": overall,
        "criteria": criteria,
        "rules": rules,
        "all_rules": all_rules,
        "cases": {
            "wins": sum(1 for d in case_means if d > CASE_TIE),
            "losses": sum(1 for d in case_means if d < -CASE_TIE),
            "ties": sum(1 for d in case_means if abs(d) <= CASE_TIE),
            "tie_band": CASE_TIE,
        },
    }


def _compare_reply(pairs: list[tuple[dict, dict]]) -> dict[str, Any]:
    scored = [(a, b) for a, b in pairs if a.get("correct") is not None and b.get("correct") is not None]
    accuracy = diff_block([int(a["correct"]) - int(b["correct"]) for a, b in scored])
    n = len(scored)
    accuracy.update(
        run=round(sum(1 for a, _ in scored if a["correct"]) / n, 4) if n else None,
        baseline=round(sum(1 for _, b in scored if b["correct"]) / n, 4) if n else None,
    )
    labels = [a["expected"].get("intent") for a, _ in scored]
    run_f1 = prf(labels, [(a["predicted"] or {}).get("intent") for a, _ in scored], INTENTS)["macro_f1"]
    base_f1 = prf(labels, [(b["predicted"] or {}).get("intent") for _, b in scored], INTENTS)["macro_f1"]
    return {
        "n_pairs": n,
        "accuracy": accuracy,
        "macro_f1": {
            "run": run_f1, "baseline": base_f1,
            "delta": None if run_f1 is None or base_f1 is None else round(run_f1 - base_f1, 4),
        },
        "flipped_to_correct": sum(1 for a, b in scored if a["correct"] and not b["correct"]),
        "flipped_to_wrong": sum(1 for a, b in scored if b["correct"] and not a["correct"]),
    }


def _compare_claims(pairs: list[tuple[dict, dict]]) -> dict[str, Any]:
    scored = [(a, b) for a, b in pairs if isinstance(a.get("predicted"), dict) and isinstance(b.get("predicted"), dict)]
    diffs = []
    for a, b in scored:
        for planted in a["expected"].get("planted") or []:
            diffs.append(int(planted in a["predicted"]["detected"]) - int(planted in b["predicted"]["detected"]))

    def ratio(side: int, key: str) -> float | None:
        flags = sum(len(p[side]["predicted"]["flags"]) for p in scored)
        planted = sum(len(p[side]["expected"].get("planted") or []) for p in scored)
        if key == "precision":
            true = sum(p[side]["predicted"]["true_flags"] for p in scored)
            return round(true / flags, 4) if flags else None
        found = sum(len(p[side]["predicted"]["detected"]) for p in scored)
        return round(found / planted, 4) if planted else None

    out = {"n_pairs": len(scored), "recall": diff_block(diffs)}
    out["recall"].update(run=ratio(0, "recall"), baseline=ratio(1, "recall"))
    run_p, base_p = ratio(0, "precision"), ratio(1, "precision")
    out["precision"] = {"run": run_p, "baseline": base_p, "delta": None if run_p is None or base_p is None else round(run_p - base_p, 4)}
    return out


async def compare_runs(user_id: UUID, run_id: UUID, baseline_id: UUID | None = None) -> dict[str, Any]:
    run = await owned_run(user_id, run_id)
    if baseline_id:
        base = await owned_run(user_id, baseline_id)
    else:
        base = await baseline_run(user_id, run.suite)
        if base is None:
            raise EvalError(400, "This suite has no baseline yet. Set a run as the baseline first.")
    if base.suite != run.suite:
        raise EvalError(400, "Both runs must be of the same suite")
    if base.id == run.id:
        raise EvalError(400, "Choose a different run to compare against")
    pairs = _pairs(await result_dicts(run.id), await result_dicts(base.id))
    body = {"writer": _compare_writer, "reply_intent": _compare_reply, "claim_guard": _compare_claims}[run.suite](pairs)
    a, b = run.config or {}, base.config or {}
    caveats = [CAVEAT]
    if run.suite == "claim_guard":
        caveats = ["The claim guard is deterministic: any difference comes from a code change, not chance."]
    if body["n_pairs"] < 20 and run.suite != "claim_guard":
        caveats.append(f"Only {body['n_pairs']} paired items: add cases from real leads and replies to detect smaller changes.")
    if run.status != "completed" or base.status != "completed":
        caveats.append("At least one run did not complete, so only the items both runs finished are compared.")
    return {
        "suite": run.suite,
        "run": _run_brief(run),
        "baseline": _run_brief(base),
        "config_diff": [
            {"field": f, "run": a.get(f), "baseline": b.get(f)} for f in CONFIG_FIELDS if a.get(f) != b.get(f)
        ],
        "config": {"run": {f: a.get(f) for f in CONFIG_FIELDS}, "baseline": {f: b.get(f) for f in CONFIG_FIELDS}},
        **body,
        "caveats": caveats,
    }


def _run_brief(run: EvalRun) -> dict[str, Any]:
    return {
        "id": str(run.id), "label": run.label, "status": run.status, "baseline": run.baseline,
        "created_at": run.created_at.isoformat() if run.created_at else None, "n_items": run.n_items,
    }
