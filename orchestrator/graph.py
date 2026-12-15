"""The LangGraph graph: a conditional entry picks the first step needed, then
research_company -> find_contacts -> choose_contact -> build_persona ->
write_message -> finish, with a conditional edge to END after every node when
state.halt is set. No checkpointer: resume is a new run (see runner.py)."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from orchestrator import nodes
from orchestrator.state import PipelineState

CHAIN = (*nodes.STEP_ORDER, "finish")
NODE_FUNCTIONS = {
    "research_company": nodes.research_company,
    "find_contacts": nodes.find_contacts,
    "choose_contact": nodes.choose_contact,
    "build_persona": nodes.build_persona,
    "write_message": nodes.write_message,
    "finish": nodes.finish,
}


def route_start(state: PipelineState) -> str:
    """Conditional entry. runner.execute_run inspects the lead's data just before
    invoking and puts the first needed step in state.start_at."""
    start = state.get("start_at")
    return start if start in CHAIN else "finish"


def halt_or(next_node: str) -> Callable[[PipelineState], str]:
    def route(state: PipelineState) -> str:
        return END if state.get("halt") else next_node

    route.__name__ = f"halt_or_{next_node}"
    return route


def build_graph() -> Any:
    graph = StateGraph(PipelineState)
    for name in CHAIN:
        graph.add_node(name, NODE_FUNCTIONS[name])
    # path_map lists the reachable targets so draw_mermaid() draws real edges.
    graph.add_conditional_edges(START, route_start, {name: name for name in CHAIN})
    for current, following in zip(CHAIN, CHAIN[1:]):
        graph.add_conditional_edges(current, halt_or(following), {following: following, END: END})
    graph.add_edge("finish", END)
    return graph.compile()


@lru_cache(maxsize=1)
def compiled_graph() -> Any:
    return build_graph()


def graph_mermaid() -> str:
    return compiled_graph().get_graph().draw_mermaid()
