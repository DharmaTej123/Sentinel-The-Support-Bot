from __future__ import annotations
from agent_graph.llm import get_llm_client
from agent_graph.state import GraphState


def reviser_node(state: GraphState) -> dict:
    llm = get_llm_client()
    result = llm.revise(subject=state["subject"], body=state["body"], context_chunks=state.get("retrieved_chunks", []),
                         previous_draft=state["draft_response"], critic_feedback=state.get("critic_feedback", ""))
    return {"draft_response": result.response_text, "confidence": result.confidence,
            "sources_cited": result.sources_cited, "mentions_refund_or_compensation": result.mentions_refund_or_compensation,
            "revision_count": state.get("revision_count", 0) + 1}
