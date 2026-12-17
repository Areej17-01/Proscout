"""Graph state. Ids and small flags only: every agent persists its own output."""

from __future__ import annotations

from typing import TypedDict


class PipelineState(TypedDict, total=False):
    run_id: str
    user_id: str
    lead_id: str
    campaign_id: str | None
    contact_confirmed: bool
    start_at: str
    halt: bool
    halt_status: str | None
    summary: str | None
    # Set by nodes so later steps can tell what happened earlier in this run.
    researched: bool
    persona_built: bool
