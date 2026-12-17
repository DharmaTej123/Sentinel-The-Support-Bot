from __future__ import annotations
from agent_graph.llm import get_llm_client
from agent_graph.state import GraphState


def critic_node(state: GraphState) -> dict:
    llm = get_llm_client()
    result = llm.critique(subject=state["subject"], body=state["body"], draft_response=state["draft_response"],
                           context_chunks=state.get("retrieved_chunks", []))
    return {"critic_passed": result.passed, "critic_feedback": result.feedback}
