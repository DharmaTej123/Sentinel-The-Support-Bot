"""Test-only: exercise the escalation router's KB-match rules directly."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "apps" / "api"), str(ROOT)]

from agent_graph.nodes.escalation_router import escalation_router_node as route

base = {"category": "technical", "critic_passed": True, "confidence": 0.9, "draft_response": "ok"}
cases = [
    ("strong semantic 0.70", base, [{"semantic_distance": 0.70, "lexical_rank": None}], False),
    ("weak semantic 0.81", base, [{"semantic_distance": 0.81, "lexical_rank": None}], True),
    ("weak semantic + lexical hit", base, [{"semantic_distance": 0.81, "lexical_rank": 1}], False),
    ("lexical only", base, [{"semantic_distance": None, "lexical_rank": 2}], False),
    ("no chunks", base, [], True),
    ("category other, strong match", {**base, "category": "other"},
     [{"semantic_distance": 0.5, "lexical_rank": 1}], True),
]
ok = True
for label, state, chunks, expect_review in cases:
    out = route({**state, "retrieved_chunks": chunks})
    passed = out["requires_human_review"] == expect_review
    ok &= passed
    print(f"[{'PASS' if passed else 'FAIL'}] {label:30} review={out['requires_human_review']} reason={out['escalation_reason']!r}")
sys.exit(0 if ok else 1)
