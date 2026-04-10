from __future__ import annotations

from langgraph.graph import END, StateGraph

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


def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("router_node", router_node)
    graph.add_node("kg_retriever_node", kg_retriever_node)
    graph.add_node("post_kg_router_node", post_kg_router_node)
    graph.add_node("llm_node", llm_node)
    graph.add_node("synthesiser_node", synthesiser_node)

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
