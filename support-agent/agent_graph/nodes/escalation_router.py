from __future__ import annotations
from agent_graph.guardrails.refund_guardrail import contains_unauthorized_refund_commitment
from agent_graph.state import GraphState

# "other" means the classifier could not place the ticket in any supported area, which
# usually means it is out of scope for the knowledge base (e.g. a physical-goods order).
HARD_ESCALATE_CATEGORIES = {"refund", "legal", "other"}
CONFIDENCE_THRESHOLD = 0.6
# A KB match only counts as real if some chunk is this close to the query (cosine
# distance) or matched full-text search. Retrieval keeps chunks up to 0.82 as context;
# this stricter bar decides whether the answer may be auto-sent. Calibrated on
# eval/test_tickets.jsonl with LocalHashEmbedder (weakest in-scope best match 0.784,
# out-of-scope 0.833+). Recalibrate when switching to real embeddings.
STRONG_MATCH_MAX_DISTANCE = 0.80


def _has_strong_kb_match(chunks: list[dict]) -> bool:
    for c in chunks:
        if c.get("lexical_rank") is not None:
            return True
        d = c.get("semantic_distance")
        if d is not None and d <= STRONG_MATCH_MAX_DISTANCE:
            return True
    return False


def escalation_router_node(state: GraphState) -> dict:
    reasons: list[str] = []
    category = state.get("category")
    if category in HARD_ESCALATE_CATEGORIES:
        reasons.append(f"category={category}")
    if not state.get("critic_passed", False):
        reasons.append("critic_did_not_pass_after_max_revisions")
    confidence = state.get("confidence", 0.0)
    if confidence < CONFIDENCE_THRESHOLD:
        reasons.append(f"low_confidence={confidence:.2f}")
    chunks = state.get("retrieved_chunks") or []
    if not chunks:
        reasons.append("no_relevant_kb_content_found")
    elif not _has_strong_kb_match(chunks):
        reasons.append("weak_kb_match")
    if contains_unauthorized_refund_commitment(state.get("draft_response", "")):
        reasons.append("hard_guardrail:unauthorized_refund_commitment")
    return {"requires_human_review": bool(reasons), "escalation_reason": "; ".join(reasons)}
