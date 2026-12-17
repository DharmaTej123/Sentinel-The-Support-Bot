from __future__ import annotations
import time
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from agent_graph.checkpointer import get_checkpointer
from agent_graph.graph import compile_graph
from agent_graph.mcp_client import call_mcp_tool, mcp_session
from agent_graph.state import GraphState
from db.models import AgentRun, Ticket, TicketStatus


def run_ticket_background(ticket_id: str) -> None:
    """Entry point for background execution. Owns its own DB session because the
    request-scoped session is gone by the time this runs off the request path."""
    from db.session import SessionLocal

    db = SessionLocal()
    try:
        run_ticket_through_graph(ticket_id, db)
    except Exception:
        # Surface the failure on the ticket rather than silently swallowing it.
        try:
            ticket = db.get(Ticket, ticket_id)
            if ticket is not None:
                ticket.status = TicketStatus.open
                db.commit()
        finally:
            raise
    finally:
        db.close()


def run_ticket_through_graph(ticket_id: str, db: Session) -> Ticket:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise ValueError(f"Ticket {ticket_id} not found")

    initial_state: GraphState = {"ticket_id": str(ticket.id), "subject": ticket.subject, "body": ticket.body}
    ticket.status = TicketStatus.processing
    ticket.graph_thread_id = str(ticket.id)
    db.commit()

    # Reuse a single MCP connection for every tool call made during this run
    # (retriever search_kb + the post-run message/escalation/status calls).
    with mcp_session():
        with get_checkpointer() as checkpointer:
            graph = compile_graph(checkpointer=checkpointer)
            config = {"configurable": {"thread_id": str(ticket.id)}}
            final_state: GraphState = dict(initial_state)
            last_yield_at = time.monotonic()

            for step in graph.stream(initial_state, config=config, stream_mode="updates"):
                now = time.monotonic()
                elapsed_ms = int((now - last_yield_at) * 1000)
                last_yield_at = now
                for node_name, node_output in step.items():
                    final_state.update(node_output)
                    iteration = final_state.get("revision_count", 0)
                    db.add(AgentRun(
                        # Set per row: the column default (now()) is the transaction start
                        # time, so every step in this run would share one timestamp and
                        # ORDER BY created_at could not recover the pipeline order.
                        created_at=datetime.now(timezone.utc),
                        ticket_id=ticket.id, node_name=node_name, iteration=iteration,
                        input_data={k: v for k, v in final_state.items() if k in ("subject", "body", "category")},
                        output_data=_json_safe(node_output), confidence=node_output.get("confidence"), latency_ms=elapsed_ms,
                    ))
            db.commit()

        ticket.category = final_state.get("category")
        ticket.urgency = final_state.get("urgency")
        ticket.sentiment = final_state.get("sentiment")
        db.commit()

        requires_review = final_state.get("requires_human_review", False)
        draft_text = final_state.get("draft_response", "")

        # meta powers the confidence / revision / sources / escalation chips in the web UI.
        message_meta = {
            "confidence": final_state.get("confidence"),
            "revision_count": final_state.get("revision_count", 0),
            "sources_cited": final_state.get("sources_cited", []),
        }
        if requires_review:
            message_meta["escalation_reason"] = final_state.get("escalation_reason", "")

        call_mcp_tool("post_ticket_message", {
            "ticket_id": str(ticket.id), "sender_type": "ai_agent", "content": draft_text, "meta": message_meta,
        })

        if requires_review:
            call_mcp_tool("create_escalation", {
                "ticket_id": str(ticket.id), "reason": final_state.get("escalation_reason", "unspecified"),
                "draft_response": draft_text, "draft_confidence": final_state.get("confidence"),
                "sources": final_state.get("sources_cited", []),
            })
        else:
            call_mcp_tool("update_ticket_status", {"ticket_id": str(ticket.id), "status": "resolved"})

    db.refresh(ticket)
    return ticket


def _json_safe(node_output: dict) -> dict:
    import json
    return json.loads(json.dumps(node_output, default=str))
