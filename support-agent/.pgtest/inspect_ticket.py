"""Test-only: show how the pipeline handled the most recent ticket matching a phrase."""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT))

import psycopg
from db.session import SessionLocal
from rag.hybrid_search import _lexical_candidates, _semantic_candidates
from rag.embeddings import get_embedder

DSN = "postgresql://support:support@127.0.0.1:5432/support_agent"
phrase = sys.argv[1] if len(sys.argv) > 1 else "iphone"

with psycopg.connect(DSN) as conn:
    row = conn.execute(
        "SELECT id, subject, body, category, urgency, status FROM tickets "
        "WHERE subject ILIKE %s OR body ILIKE %s ORDER BY created_at DESC LIMIT 1",
        (f"%{phrase}%", f"%{phrase}%")).fetchone()
    if not row:
        sys.exit(f"no ticket matching {phrase!r}")
    tid, subject, body, category, urgency, status = row
    print(f"ticket {tid}\n  subject: {subject}\n  body: {body}\n  category={category} urgency={urgency} status={status}")
    for node, out in conn.execute(
            "SELECT node_name, output_data FROM agent_runs WHERE ticket_id=%s ORDER BY created_at", (tid,)):
        if node == "retriever":
            out = {"retrieved": [(c["document_title"], c["rrf_score"]) for c in out.get("retrieved_chunks", [])]}
        elif node in ("responder", "reviser"):
            out = {k: out.get(k) for k in ("confidence", "sources_cited")}
        print(f"  {node}: {json.dumps(out, default=str)[:300]}")
    esc = conn.execute("SELECT reason FROM escalations WHERE ticket_id=%s", (tid,)).fetchone()
    print(f"  escalation: {esc[0] if esc else 'none (auto-sent to customer)'}")

query = f"{subject}\n\n{body}"
db = SessionLocal()
emb = get_embedder().embed([query])[0]
literal = "[" + ",".join(f"{x:.8f}" for x in emb) + "]"
from sqlalchemy import text
rows = db.execute(text(
    "SELECT d.title, c.embedding <=> (:e)::vector AS dist FROM kb_chunks c JOIN kb_documents d ON d.id=c.document_id "
    "ORDER BY dist LIMIT 4"), {"e": literal}).fetchall()
print("  semantic distances (pass if <= 0.82):", [(t, round(d, 3)) for t, d in rows])
print("  lexical matches:", len(_lexical_candidates(db, query, 20)))
db.close()
