"""Turn a saved loss report into a Notion page (Feature 19)."""

from __future__ import annotations

from typing import Any

from database.models import LossReport, UserIntegration
from integrations.notion_client import NotionClient, NotionError
from services.notion_playbooks import friendly_error, notion_token

TEXT_LIMIT = 2000  # Notion's maximum for one rich text object

FACT_LABELS = (
    ("emails_sent", "Emails sent"),
    ("followups_sent", "Follow-ups sent"),
    ("days_active", "Days active"),
    ("delivered", "Delivered"),
    ("opens", "Opens"),
    ("clicks", "Clicks"),
    ("reply_intent", "Reply intent"),
    ("reply_objection_type", "Objection"),
    ("contact_title_bucket", "Contact level"),
    ("contact_relevance", "Contact relevance"),
    ("contact_fit_score", "Contact fit (of 100)"),
    ("persona_overall_fit", "Persona fit (of 10)"),
    ("signal_type", "Signal"),
    ("industry", "Industry"),
    ("company_size", "Company size"),
)
TRACKING_FACTS = ("delivered", "opens", "clicks")


def reports_page(row: UserIntegration | None) -> dict[str, str] | None:
    """The Notion page chosen for loss reports: {id, title}."""
    page = ((row.config if row else None) or {}).get("reports_page")
    return page if isinstance(page, dict) and page.get("id") else None


def export_error(exc: NotionError) -> str:
    if exc.status == 403:
        return "Notion refused. Give your integration the Insert content capability at notion.so/my-integrations."
    if exc.status == 404:
        return "Notion could not find the loss reports page. Add your integration to it (... > Connections)."
    return friendly_error(exc)


def _block(kind: str, text: str) -> dict[str, Any]:
    parts = [text[i : i + TEXT_LIMIT] for i in range(0, len(text), TEXT_LIMIT)] or [""]
    return {
        "object": "block",
        "type": kind,
        kind: {"rich_text": [{"type": "text", "text": {"content": part}} for part in parts]},
    }


def _plain(value: Any) -> str:
    return str(value).replace("_", " ")


def build_blocks(row: LossReport) -> list[dict[str, Any]]:
    report, facts = row.report or {}, row.facts or {}
    types = {s["id"]: s["type"] for s in report.get("sources") or []}
    blocks: list[dict[str, Any]] = []

    def section(title: str, lines: list[str]) -> None:
        blocks.append(_block("heading_2", title))
        blocks.extend(_block("bulleted_list_item", line) for line in lines or ["Nothing recorded"])

    def cited(key: str, text_key: str = "text") -> list[str]:
        lines = []
        for item in report.get(key) or []:
            kinds = dict.fromkeys(types.get(source_id, "source") for source_id in item["source_ids"])
            lines.append(f"{item[text_key]} (source: {', '.join(kinds)})")
        return lines

    if row.sample:
        blocks.append(_block("paragraph", "SAMPLE REPORT: invented data for testing, not a real deal."))
    blocks += [_block("heading_2", "Summary"), _block("paragraph", row.summary or "No summary")]

    lines = [f"Loss type: {_plain(row.loss_type)}", f"Stall stage: {_plain(row.stall_stage)}"]
    for key, label in FACT_LABELS:
        if key in TRACKING_FACTS and not facts.get("tracking_data"):
            continue  # a zero here would read as "not opened" when nothing was tracked
        if facts.get(key) is not None:
            lines.append(f"{label}: {_plain(facts[key])}")
    if not facts.get("tracking_data"):
        lines.append("Delivery and opens: not tracked")
    if facts.get("send_mode") in ("test", "mixed"):
        lines.append("Emails ran in test mode, so opens and clicks are not the contact's")
    section("What the data shows", lines)

    reasons = [f"{_plain(row.primary_reason)} ({row.confidence} confidence)"]
    if report.get("contributing_factors"):
        reasons.append(f"Contributing: {', '.join(_plain(f) for f in report['contributing_factors'])}")
    section("Primary reason and confidence", reasons)
    section("Evidence", cited("evidence", "claim"))
    section("What worked", cited("what_worked"))
    section("What did not", cited("what_didnt"))
    if report.get("hypotheses"):
        section("Hypotheses (unverified)", report["hypotheses"])
    section("Recommended actions", cited("recommended_actions"))

    again = report.get("reengage") or {}
    if again.get("worth_it"):
        days = again.get("suggested_wait_days")
        lines = [f"Worth trying again{f' in {days} days' if days else ''}"]
        if again.get("angle"):
            lines.append(f"Angle: {again['angle']}")
    else:
        lines = ["Not recommended"]
    section("Re-engage", lines)
    return blocks


async def export_report(integration: UserIntegration, row: LossReport, company: str) -> str:
    """Create the page under the chosen parent and return its URL. Raises NotionError."""
    page = reports_page(integration)
    title = f"{'[Sample] ' if row.sample else ''}Loss report: {company} ({row.analyzed_at:%Y-%m-%d})"
    async with NotionClient(notion_token(integration)) as client:
        created = await client.create_page(page["id"], title, build_blocks(row))
    return created.get("url") or f"https://www.notion.so/{str(created.get('id') or '').replace('-', '')}"
