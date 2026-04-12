from __future__ import annotations

from langgraph.graph import END, StateGraph

from config import get_settings
from monitoring.sampler import take_snapshot
from nodes.kg_retriever import kg_retriever_node
from nodes.llm_node import llm_node
from nodes.post_kg_router import post_kg_router_node
from nodes.router import router_node
from nodes.synthesiser import synthesiser_node
from state import AgentState


def _route_after_post_kg(state: AgentState) -> str:
    route = state.get("route_taken", "kg_only")
    if route == "kg_plus_llm":
        return "llm_node"
    return "synthesiser_node"


def _with_demo_monitor(node_name: str, fn):
    """Pre/post sampling around each node; appends to monitor_trace."""

    def wrapped(state: AgentState) -> dict:
        settings = get_settings()
        if not settings.demo_monitoring_enabled:
            return fn(state)
        gids = settings.demo_gpu_indices()
        trace = list(state.get("monitor_trace") or [])
        trace.append({"phase": f"pre_{node_name}", "sample": take_snapshot(gids)})
        inner: AgentState = {**state, "monitor_trace": trace}
        out = fn(inner)
        merged: dict = {**inner, **out}
        trace2 = list(merged.get("monitor_trace") or trace)
        trace2.append({"phase": f"post_{node_name}", "sample": take_snapshot(gids)})
        return {**out, "monitor_trace": trace2}

    return wrapped


def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("router_node", _with_demo_monitor("router_node", router_node))
    graph.add_node("kg_retriever_node", _with_demo_monitor("kg_retriever_node", kg_retriever_node))
    graph.add_node("post_kg_router_node", _with_demo_monitor("post_kg_router_node", post_kg_router_node))
    graph.add_node("llm_node", _with_demo_monitor("llm_node", llm_node))
    graph.add_node("synthesiser_node", _with_demo_monitor("synthesiser_node", synthesiser_node))

    graph.set_entry_point("router_node")
    graph.add_edge("router_node", "kg_retriever_node")
    graph.add_edge("kg_retriever_node", "post_kg_router_node")
    graph.add_conditional_edges(
        "post_kg_router_node",
        _route_after_post_kg,
        {"llm_node": "llm_node", "synthesiser_node": "synthesiser_node"},
    )
    graph.add_edge("llm_node", "synthesiser_node")
    graph.add_edge("synthesiser_node", END)
    return graph.compile()
