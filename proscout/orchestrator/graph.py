from proscout.orchestrator.state import PipelineState

PIPELINE_STEPS = [
    "signal_watcher",
    "lead_researcher",
    "persona_builder",
    "channel_router",
    "message_writer",
    "outreach_executor",
    "followup_scheduler",
    "crm_logger",
]


def create_pipeline_plan() -> list[str]:
    """Return the intended graph order until LangGraph nodes are wired."""
    return PIPELINE_STEPS.copy()


async def run_placeholder_pipeline(state: PipelineState) -> PipelineState:
    state["errors"] = []
    return state

