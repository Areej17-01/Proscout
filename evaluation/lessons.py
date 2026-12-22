"""Writing lessons: deterministic suggestions with evidence, approved by a person.

No model writes a lesson. Each suggestion is a fixed template, triggered by a
threshold on the latest writer run or on the loss reports. Approved lessons
reach the writers through get_playbook_context (the playbook channel), so the
writers' code is never edited.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from database.connection import AsyncSessionLocal
from evaluation.models import EvalRun, WritingLesson
from evaluation.rules import RULE_LABELS

MAX_APPROVED = 8
TEXT_MAX = 160
MIN_WRITER_ITEMS = 24
RULE_FAILURE_RATE = 0.25
CRITERION_MEAN = 3.5
LOSS_MIN_REPORTS = 5
LOSS_MIN_COUNT = 5
LOSS_MIN_SHARE = 0.30
REJECT_COOLDOWN = timedelta(days=30)
LIST_CAP = 12

RULE_TEMPLATES = {
    "word_limit": ("do", "Keep emails under 100 words; cut the opening sentence before cutting facts."),
    "no_forbidden_phrases": ("dont", "Avoid stock sales phrases; write like a peer."),
    "no_starts_with_I": ("do", "Open with the prospect's situation, never with I."),
    "no_unverified_claims": ("do", "Use only numbers from the playbook or lead data; otherwise leave numbers out."),
    "mentions_name": ("do", "Mention the company or contact by name in the first two sentences."),
    "subject_len": ("do", "Keep subject lines under 50 characters."),
    "no_banned_claims": ("dont", "Never use claims listed under Never say."),
}
CRITERION_TEMPLATES = {
    "specificity": ("do", "Open with one concrete fact about their company from the research, then connect it to a likely need."),
    "relevance": ("do", "Tie the pitch to the contact's stated priorities, not to our features."),
    "tone_match": ("tone", "Match the persona's tone rules; avoid salesy adjectives."),
    "clarity_brevity": ("do", "One idea per email; remove filler sentences."),
    "cta_quality": ("do", "End with exactly one low-friction question."),
    "naturalness": ("tone", "Write plain sentences; avoid marketing-speak and AI cliches."),
}
LOSS_TEMPLATES = {
    "message_relevance": ("do", "Lead with the prospect's own context before mentioning our product."),
    "timing": ("do", "Offer a lighter first step, a question or a short resource, instead of a call request."),
}
KIND_TO_DIGEST = {"do": "dos", "dont": "donts", "tone": "tone_rules"}


class LessonError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def get_approved_lessons(user_id: Any) -> list[dict[str, str]]:
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(
            select(WritingLesson)
            .where(WritingLesson.user_id == user_id, WritingLesson.status == "approved")
            .order_by(WritingLesson.decided_at, WritingLesson.created_at)
            .limit(MAX_APPROVED)
        )).all()
    return [{"text": r.text, "kind": r.kind} for r in rows]


def apply_lessons(playbook: dict[str, Any] | None, lessons: list[dict[str, str]]) -> dict[str, Any] | None:
    """The playbook context with approved lessons added. Without lessons, the input is returned unchanged."""
    if not lessons:
        return playbook
    if playbook is None:
        digest: dict[str, list[str]] = {"dos": [], "donts": [], "tone_rules": []}
        for lesson in lessons:
            digest[KIND_TO_DIGEST.get(lesson["kind"], "dos")].append(lesson["text"])
        return {"id": None, "title": "Learned guidelines", "digest": digest, "text": ""}
    out = dict(playbook)
    digest = playbook.get("digest") if isinstance(playbook.get("digest"), dict) else None
    if not digest:
        # The writers fall back to the raw text when there is no digest; keep that and append the lessons to it.
        lines = [f"- {l['text']}" for l in lessons]
        out["text"] = (playbook.get("text") or "") + "\n\nLearned guidelines (approved by the user):\n" + "\n".join(lines)
        return out
    digest = dict(digest)
    for lesson in lessons:
        key = KIND_TO_DIGEST.get(lesson["kind"], "dos")
        items = list(digest.get(key) or [])
        if lesson["text"] not in items and len(items) < LIST_CAP:
            items.append(lesson["text"])
        digest[key] = items
    out["digest"] = digest
    return out


# ------------------------------------------------------------------ suggestions


async def _blocked_keys(user_id: UUID) -> set[str]:
    cutoff = datetime.now(UTC) - REJECT_COOLDOWN
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(WritingLesson.template_key, WritingLesson.status, WritingLesson.decided_at).where(
                WritingLesson.user_id == user_id, WritingLesson.template_key.is_not(None)
            )
        )).all()
    return {
        key for key, status, decided in rows
        if status in ("suggested", "approved") or (status == "rejected" and decided and decided >= cutoff)
    }


async def _from_writer_run(user_id: UUID) -> list[dict[str, Any]]:
    async with AsyncSessionLocal() as db:
        run = await db.scalar(
            select(EvalRun)
            .where(EvalRun.user_id == user_id, EvalRun.suite == "writer", EvalRun.status == "completed", EvalRun.n_items >= MIN_WRITER_ITEMS)
            .order_by(EvalRun.finished_at.desc())
            .limit(1)
        )
    if run is None or not run.metrics:
        return []
    out = []
    source = f"eval:{run.id}"
    for rule, block in (run.metrics.get("rules") or {}).items():
        total, failed = block.get("denominator") or 0, block.get("failed") or 0
        if rule in RULE_TEMPLATES and total and failed / total >= RULE_FAILURE_RATE:
            kind, text = RULE_TEMPLATES[rule]
            out.append({
                "template_key": f"rule:{rule}", "kind": kind, "text": text, "source": "eval",
                "evidence": {"source": source, "detail": f"Failed the {RULE_LABELS.get(rule, rule)} rule in {failed} of {total} items ({round(100 * failed / total)}%)"},
            })
    for criterion, block in (run.metrics.get("criteria") or {}).items():
        mean = block.get("mean")
        if criterion in CRITERION_TEMPLATES and mean is not None and mean < CRITERION_MEAN:
            kind, text = CRITERION_TEMPLATES[criterion]
            out.append({
                "template_key": f"criterion:{criterion}", "kind": kind, "text": text, "source": "eval",
                "evidence": {"source": source, "detail": (
                    f"Mean {criterion.replace('_', ' ')} {mean:.2f} (95% CI {block.get('ci_low') or 0:.2f} to {block.get('ci_high') or 0:.2f}) over {block.get('n')} items, below {CRITERION_MEAN}"
                )},
            })
    return out


async def _from_losses(user_id: UUID) -> list[dict[str, Any]]:
    from services.loss_insights import get_loss_insights

    insights = await get_loss_insights(user_id)
    total = insights.get("total") or 0
    reasons = insights.get("by_reason") or []
    if total < LOSS_MIN_REPORTS or not reasons:
        return []
    top = reasons[0]
    key, count = top.get("key"), top.get("count") or 0
    if key not in LOSS_TEMPLATES or count < LOSS_MIN_COUNT or count / total < LOSS_MIN_SHARE:
        return []
    kind, text = LOSS_TEMPLATES[key]
    return [{
        "template_key": f"loss:{key}", "kind": kind, "text": text, "source": "loss_report",
        "evidence": {"source": "loss_reports", "detail": f"{key.replace('_', ' ')} is the top loss reason in {count} of {total} reports ({round(100 * count / total)}%)"},
    }]


async def suggest_lessons(user_id: UUID) -> list[WritingLesson]:
    """Create new suggested lessons. Returns only the ones created now."""
    blocked = await _blocked_keys(user_id)
    candidates = await _from_writer_run(user_id) + await _from_losses(user_id)
    created = []
    async with AsyncSessionLocal() as db:
        for c in candidates:
            if c["template_key"] in blocked:
                continue
            blocked.add(c["template_key"])
            row = WritingLesson(user_id=user_id, status="suggested", **c)
            db.add(row)
            created.append(row)
        await db.commit()
    return created


# ------------------------------------------------------------------ decisions


async def approved_count(db: Any, user_id: UUID) -> int:
    return int(await db.scalar(
        select(func.count(WritingLesson.id)).where(WritingLesson.user_id == user_id, WritingLesson.status == "approved")
    ) or 0)


def clean_text(text: str | None) -> str:
    value = " ".join((text or "").split())
    if not value:
        raise LessonError(422, "Lesson text is required")
    if len(value) > TEXT_MAX:
        raise LessonError(422, f"Keep lessons under {TEXT_MAX} characters")
    return value


async def update_lesson(user_id: UUID, lesson_id: UUID, text: str | None, status: str | None) -> WritingLesson:
    async with AsyncSessionLocal() as db:
        row = await db.scalar(select(WritingLesson).where(WritingLesson.id == lesson_id, WritingLesson.user_id == user_id))
        if row is None:
            raise LessonError(404, "Lesson not found")
        if text is not None:
            row.text = clean_text(text)
        if status is not None:
            if status not in ("approved", "rejected", "retired"):
                raise LessonError(422, "Status must be approved, rejected or retired")
            if status == "approved" and row.status != "approved" and await approved_count(db, user_id) >= MAX_APPROVED:
                raise LessonError(409, "Retire a lesson first")
            row.status, row.decided_at = status, datetime.now(UTC)
        await db.commit()
        return row


async def create_manual(user_id: UUID, text: str, kind: str) -> WritingLesson:
    if kind not in KIND_TO_DIGEST:
        raise LessonError(422, "Kind must be do, dont or tone")
    value = clean_text(text)
    async with AsyncSessionLocal() as db:
        if await approved_count(db, user_id) >= MAX_APPROVED:
            raise LessonError(409, "Retire a lesson first")
        row = WritingLesson(
            user_id=user_id, text=value, kind=kind, status="approved", source="manual",
            evidence={"source": "manual", "detail": "Added by you"}, decided_at=datetime.now(UTC),
        )
        db.add(row)
        await db.commit()
        return row
