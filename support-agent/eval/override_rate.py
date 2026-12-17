from __future__ import annotations
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT))

import time
from db.models import AgentRun, EvalResult, Ticket, TicketStatus
from db.session import SessionLocal
from agent_graph.llm import get_llm_client


def audit_auto_sent_tickets(sample_size: int = 20) -> None:
    run_label = f"override_audit_{int(time.time())}"
    db = SessionLocal()
    llm = get_llm_client()

    tickets = (db.query(Ticket).filter(Ticket.status == TicketStatus.resolved)
               .order_by(Ticket.created_at.desc()).limit(sample_size).all())

    print(f"Auditing {len(tickets)} auto-sent ticket(s) against a fresh critic pass...\n")
    if not tickets:
        print("No auto-sent (resolved) tickets to audit yet.")
        db.close()
        return

    flagged = 0
    for ticket in tickets:
        retriever_run = (db.query(AgentRun).filter(AgentRun.ticket_id == ticket.id, AgentRun.node_name == "retriever")
                          .order_by(AgentRun.created_at.asc()).first())
        final_response_run = (db.query(AgentRun).filter(AgentRun.ticket_id == ticket.id, AgentRun.node_name.in_(["responder", "reviser"]))
                               .order_by(AgentRun.created_at.desc()).first())
        if not retriever_run or not final_response_run:
            continue

        context_chunks = retriever_run.output_data.get("retrieved_chunks", [])
        draft = final_response_run.output_data.get("draft_response", "")

        recheck = llm.critique(subject=ticket.subject, body=ticket.body, draft_response=draft, context_chunks=context_chunks)
        would_flag = not recheck.passed
        flagged += would_flag

        db.add(EvalResult(run_label=run_label, ticket_id=ticket.id, metric_name="override_audit_flagged", metric_value=float(would_flag)))
        marker = "FLAGGED" if would_flag else "ok"
        print(f"  [{marker:>7}] {ticket.subject[:50]:<50} {recheck.feedback[:60]}")

    override_rate = flagged / len(tickets)
    db.add(EvalResult(run_label=run_label, ticket_id=None, metric_name="override_rate", metric_value=override_rate))
    db.commit(); db.close()

    print(f"\nrun_label: {run_label}")
    print(f"override_rate: {override_rate:.1%}  ({flagged}/{len(tickets)} auto-sent tickets flagged on re-check)")
    print("\nCaveat: this is a critic-self-consistency proxy, not a real human override rate.")


if __name__ == "__main__":
    audit_auto_sent_tickets()
