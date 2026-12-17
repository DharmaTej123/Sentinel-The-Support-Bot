"""Test-only: compare best-match cosine distances for in-domain vs out-of-domain tickets,
with the current LocalHashEmbedder and with an optional stopword list."""
import json, math, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT))

import rag.embeddings as E
from rag.ingest import parse_doc, KB_DOCS_DIR

docs = [parse_doc(p) for p in sorted(KB_DOCS_DIR.glob("*.md"))]
tickets = [json.loads(l) for l in (ROOT / "eval" / "test_tickets.jsonl").read_text().splitlines() if l.strip()]
tickets.append({"subject": "Received damaged Item",
                "body": "I ordered iphone 16 on your site on 10th of december but the mobile received is in broken condition",
                "expected_category": "OUT-OF-DOMAIN", "expect_escalation": True})


def dist(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)); nb = math.sqrt(sum(y * y for y in b))
    return 1.0 - dot / (na * nb) if na and nb else 1.0


def run(label, embedder):
    doc_vecs = embedder.embed([body for _, _, body in docs])
    print(f"\n== {label}")
    for t in tickets:
        q = embedder.embed([f"{t['subject']}\n\n{t['body']}"])[0]
        ranked = sorted(((dist(q, v), docs[i][0]) for i, v in enumerate(doc_vecs)))
        d, title = ranked[0]
        tag = "OOD " if t["expected_category"] in ("other", "OUT-OF-DOMAIN") else "    "
        print(f"  {tag}{d:.3f}  {t['subject'][:38]:<38} -> {title[:45]}")


run("current embedder", E.LocalHashEmbedder())
if hasattr(E, "STOPWORDS"):
    run("embedder with stopwords (module default)", E.LocalHashEmbedder())
