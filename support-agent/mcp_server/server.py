"""MCP server exposing the Retriever (hybrid RAG search) and ticket-CRUD layer
as real MCP tools. Run standalone: python mcp_server/server.py
"""
# No `from __future__ import annotations` here: FastMCP inspects tool parameter
# annotations at runtime (issubclass checks), and string annotations crash it.
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT))

from mcp.server.fastmcp import FastMCP
from db.models import Escalation, EscalationStatus, Message, MessageSender, Ticket, TicketStatus
from db.session import SessionLocal
from rag.hybrid_search import hybrid_search

# In mcp 1.9.x, host/port/stateless_http are server settings, not run() arguments.
mcp = FastMCP(name="sentinel-support-tools", host="127.0.0.1", port=8100, stateless_http=True)


@mcp.tool()
def search_kb(query: str, top_k: int = 4) -> list[dict]:
    """Search the support knowledge base using hybrid retrieval (pgvector cosine
    similarity + Postgres full-text search, fused with Reciprocal Rank Fusion)."""
    db = SessionLocal()
    try:
        results = hybrid_search(db, query, top_k=top_k)
        return [{"chunk_id": r.chunk_id, "content": r.content, "document_title": r.document_title,
                  "source_path": r.source_path, "category": r.category,
                  "relevance_score": round(r.rrf_score, 4),
                  "semantic_distance": None if r.semantic_distance is None else round(r.semantic_distance, 4),
                  "lexical_rank": r.lexical_rank} for r in results]
    finally:
        db.close()


@mcp.tool()
def get_ticket(ticket_id: str) -> dict:
    """Fetch a support ticket by id, including its full message thread."""
    db = SessionLocal()
    try:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            return {"error": f"Ticket {ticket_id} not found"}
        return {"id": str(ticket.id), "subject": ticket.subject, "body": ticket.body,
                "category": ticket.category, "urgency": ticket.urgency, "sentiment": ticket.sentiment,
                "status": ticket.status.value,
                "messages": [{"sender_type": m.sender_type.value, "content": m.content, "created_at": m.created_at.isoformat()}
                             for m in sorted(ticket.messages, key=lambda m: m.created_at)]}
    finally:
        db.close()


@mcp.tool()
def post_ticket_message(ticket_id: str, sender_type: str, content: str, meta: dict | None = None) -> dict:
    """Append a message to a ticket's thread. sender_type: ai_agent, human_agent, or system.
    meta: optional JSON details shown in the UI (confidence, revision_count, sources_cited, escalation_reason)."""
    if sender_type not in ("ai_agent", "human_agent", "system"):
        return {"error": "sender_type must be ai_agent, human_agent, or system"}
    db = SessionLocal()
    try:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            return {"error": f"Ticket {ticket_id} not found"}
        message = Message(ticket_id=ticket.id, sender_type=MessageSender(sender_type), content=content, meta=meta)
        db.add(message); db.commit(); db.refresh(message)
        return {"message_id": str(message.id), "status": "posted"}
    finally:
        db.close()


@mcp.tool()
def update_ticket_status(ticket_id: str, status: str) -> dict:
    """Update a ticket's status: open, processing, pending_review, resolved, rejected."""
    valid_statuses = {s.value for s in TicketStatus}
    if status not in valid_statuses:
        return {"error": f"status must be one of {sorted(valid_statuses)}"}
    db = SessionLocal()
    try:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            return {"error": f"Ticket {ticket_id} not found"}
        ticket.status = TicketStatus(status)
        db.commit()
        return {"ticket_id": ticket_id, "status": status}
    finally:
        db.close()


@mcp.tool()
def create_escalation(ticket_id: str, reason: str, draft_response: str,
                      draft_confidence: float | None = None, sources: list | None = None) -> dict:
    """Log an escalation for a ticket that needs human review. Sets status to pending_review.
    sources: optional list of KB sources cited in the draft, surfaced to the human reviewer."""
    db = SessionLocal()
    try:
        ticket = db.get(Ticket, ticket_id)
        if ticket is None:
            return {"error": f"Ticket {ticket_id} not found"}
        escalation = Escalation(ticket_id=ticket.id, reason=reason, draft_response=draft_response,
                                draft_confidence=draft_confidence, sources=sources)
        db.add(escalation)
        ticket.status = TicketStatus.pending_review
        db.commit(); db.refresh(escalation)
        return {"escalation_id": str(escalation.id), "status": "pending"}
    finally:
        db.close()


@mcp.tool()
def list_pending_escalations() -> list[dict]:
    """List all escalations currently awaiting human review."""
    db = SessionLocal()
    try:
        rows = (db.query(Escalation, Ticket).join(Ticket, Ticket.id == Escalation.ticket_id)
                .filter(Escalation.status == EscalationStatus.pending).order_by(Escalation.created_at.asc()).all())
        return [{"escalation_id": str(esc.id), "ticket_id": str(esc.ticket_id), "ticket_subject": ticket.subject,
                  "reason": esc.reason, "draft_confidence": esc.draft_confidence} for esc, ticket in rows]
    finally:
        db.close()


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
