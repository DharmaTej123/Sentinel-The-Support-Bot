from __future__ import annotations
import json, sys, time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT))

from agent_graph.service import run_ticket_through_graph
from db.models import AgentRun, EvalResult, Ticket, TicketStatus, User
from db.session import SessionLocal

TEST_TICKETS_PATH = Path(__file__).resolve().parent / "test_tickets.jsonl"
EVAL_USER_EMAIL = "eval-harness@internal.test"


def get_or_create_eval_user(db) -> User:
    user = db.query(User).filter(User.email == EVAL_USER_EMAIL).first()
    if user:
        return user
    user = User(email=EVAL_USER_EMAIL, hashed_password="not-a-real-hash", full_name="Eval Harness")
    db.add(user); db.commit(); db.refresh(user)
    return user


def load_test_tickets() -> list[dict]:
    with open(TEST_TICKETS_PATH) as f:
        return [json.loads(line) for line in f if line.strip()]


def run() -> None:
    run_label = f"eval_{int(time.time())}"
    db = SessionLocal()
    eval_user = get_or_create_eval_user(db)
    cases = load_test_tickets()
    rows = []

    for case in cases:
        ticket = Ticket(user_id=eval_user.id, subject=case["subject"], body=case["body"])
        db.add(ticket); db.commit(); db.refresh(ticket)
        ticket = run_ticket_through_graph(str(ticket.id), db)

        category_correct = ticket.category == case["expected_category"]
        actual_escalated = ticket.status == TicketStatus.pending_review
        escalation_correct = actual_escalated == case["expect_escalation"]

        latency_rows = db.query(AgentRun).filter(AgentRun.ticket_id == ticket.id).with_entities(AgentRun.latency_ms).all()
        total_latency_ms = sum(l[0] or 0 for l in latency_rows)

        db.add(EvalResult(run_label=run_label, ticket_id=ticket.id, metric_name="category_correct", metric_value=float(category_correct)))
        db.add(EvalResult(run_label=run_label, ticket_id=ticket.id, metric_name="escalation_correct", metric_value=float(escalation_correct)))
        db.add(EvalResult(run_label=run_label, ticket_id=ticket.id, metric_name="total_latency_ms", metric_value=float(total_latency_ms)))
        db.commit()

        rows.append({"subject": case["subject"][:40], "expected_category": case["expected_category"],
                      "actual_category": ticket.category, "category_ok": category_correct,
                      "expect_escalation": case["expect_escalation"], "actual_escalation": actual_escalated,
                      "escalation_ok": escalation_correct, "latency_ms": total_latency_ms})

    n = len(rows)
    category_accuracy = sum(r["category_ok"] for r in rows) / n
    tp = sum(1 for r in rows if r["expect_escalation"] and r["actual_escalation"])
    fp = sum(1 for r in rows if not r["expect_escalation"] and r["actual_escalation"])
    fn = sum(1 for r in rows if r["expect_escalation"] and not r["actual_escalation"])
    precision = tp / (tp + fp) if (tp + fp) else float("nan")
    recall = tp / (tp + fn) if (tp + fn) else float("nan")
    avg_latency = sum(r["latency_ms"] for r in rows) / n

    for name, value in [("category_accuracy", category_accuracy), ("escalation_precision", precision),
                         ("escalation_recall", recall), ("avg_latency_ms", avg_latency)]:
        db.add(EvalResult(run_label=run_label, ticket_id=None, metric_name=name, metric_value=value))
    db.commit(); db.close()

    print(f"\nEval run: {run_label}  ({n} tickets)")
    print(f"category_accuracy:    {category_accuracy:.2%}")
    print(f"escalation_precision: {precision:.2%}")
    print(f"escalation_recall:    {recall:.2%}")
    print(f"avg_latency_ms:       {avg_latency:.0f}")


if __name__ == "__main__":
    run()
