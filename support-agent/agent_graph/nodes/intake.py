from __future__ import annotations
from agent_graph.llm import get_llm_client
from agent_graph.state import GraphState


def intake_node(state: GraphState) -> dict:
    llm = get_llm_client()
    result = llm.classify(subject=state["subject"], body=state["body"])
    return {"category": result.category, "urgency": result.urgency, "sentiment": result.sentiment}
