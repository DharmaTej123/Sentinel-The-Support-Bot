from __future__ import annotations
from langgraph.graph import END, StateGraph
from agent_graph.nodes.critic import critic_node
from agent_graph.nodes.escalation_router import escalation_router_node
from agent_graph.nodes.intake import intake_node
from agent_graph.nodes.responder import responder_node
from agent_graph.nodes.retriever import retriever_node
from agent_graph.nodes.reviser import reviser_node
from agent_graph.state import GraphState

MAX_REVISIONS = 2


def _route_after_critic(state: GraphState) -> str:
    if state.get("critic_passed"):
        return "settle"
    if state.get("revision_count", 0) >= MAX_REVISIONS:
        return "settle"
    return "revise"


def build_graph():
    graph = StateGraph(GraphState)
    graph.add_node("intake", intake_node)
    graph.add_node("retriever", retriever_node)
    graph.add_node("responder", responder_node)
    graph.add_node("critic", critic_node)
    graph.add_node("reviser", reviser_node)
    graph.add_node("escalation_router", escalation_router_node)
    graph.set_entry_point("intake")
    graph.add_edge("intake", "retriever")
    graph.add_edge("retriever", "responder")
    graph.add_edge("responder", "critic")
    graph.add_conditional_edges("critic", _route_after_critic, {"settle": "escalation_router", "revise": "reviser"})
    graph.add_edge("reviser", "critic")
    graph.add_edge("escalation_router", END)
    return graph


def compile_graph(checkpointer=None):
    return build_graph().compile(checkpointer=checkpointer)
