"""A2A-shaped messages between agents, persisted to agent_messages.

Inside one app the agents are Python functions, so these are A2A-shaped records,
not network calls: role, parts, messageId/taskId/contextId and the A2A task
states. context_id is the run id. Messages carry ids and short summaries only,
never full profiles or email bodies, and each stays under 2 KB.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID, uuid4

from database.connection import AsyncSessionLocal
from database.models import AgentMessage

logger = logging.getLogger(__name__)

AGENTS = ("orchestrator", "lead_researcher", "contact_finder", "persona_builder", "message_writer")
ROLES = ("user", "agent")
KINDS = ("task", "result", "handoff", "error", "input-required", "summary")
STATES = ("submitted", "working", "input-required", "completed", "failed", "canceled", "skipped")
MAX_MESSAGE_BYTES = 2048
TEXT_MAX_CHARS = 600


def _size(parts: list[dict[str, Any]], metadata: dict[str, Any] | None) -> int:
    return len(json.dumps({"parts": parts, "metadata": metadata}, default=str).encode("utf-8"))


def build_parts(
    text: str, data: dict[str, Any] | None, metadata: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Text part plus an optional data part, shrunk until the message fits in 2 KB."""
    text = (text or "").strip()[:TEXT_MAX_CHARS]
    parts: list[dict[str, Any]] = [{"kind": "text", "text": text}]
    if data:
        parts.append({"kind": "data", "data": data})
    if _size(parts, metadata) > MAX_MESSAGE_BYTES and data:
        parts[1] = {"kind": "data", "data": {"truncated": True}}
    if _size(parts, metadata) > MAX_MESSAGE_BYTES:
        metadata = {"truncated": True}
    while _size(parts, metadata) > MAX_MESSAGE_BYTES and len(parts[0]["text"]) > 40:
        parts[0]["text"] = parts[0]["text"][: len(parts[0]["text"]) // 2]
    return parts, metadata


def new_task_id() -> str:
    return str(uuid4())


class A2ABus:
    def __init__(self, run_id: UUID | str, user_id: UUID | str) -> None:
        self.run_id = UUID(str(run_id))
        self.user_id = UUID(str(user_id))
        self.context_id = str(self.run_id)

    async def send(
        self,
        from_agent: str,
        to_agent: str,
        role: str,
        kind: str,
        state: str,
        text: str,
        data: dict[str, Any] | None = None,
        task_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str | None:
        """Persist one message and return its messageId. A failed write is logged,
        never raised: the run row, not this log, is the source of truth."""
        if role not in ROLES or kind not in KINDS or state not in STATES:
            raise ValueError(f"Invalid A2A message: role={role} kind={kind} state={state}")
        parts, metadata = build_parts(text, data, metadata)
        try:
            async with AsyncSessionLocal() as db:
                message = AgentMessage(
                    user_id=self.user_id,
                    run_id=self.run_id,
                    context_id=self.context_id,
                    task_id=task_id,
                    from_agent=from_agent,
                    to_agent=to_agent,
                    role=role,
                    kind=kind,
                    state=state,
                    parts=parts,
                    meta=metadata,
                )
                db.add(message)
                await db.commit()
                return str(message.id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Pipeline] could not save agent message for run=%s: %s", self.run_id, exc)
            return None
