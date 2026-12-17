from __future__ import annotations
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text
from sqlalchemy.orm import Session
from rag.embeddings import get_embedder

RRF_K = 60
MAX_SEMANTIC_DISTANCE = 0.82
MIN_LEXICAL_RANK_SCORE = 0.01


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    document_title: str
    source_path: str
    category: str
    content: str
    rrf_score: float
    semantic_rank: int | None
    lexical_rank: int | None
    # Cosine distance to the query (0 = identical). None when the chunk was found only
    # by full-text search. RRF scores are rank-based and say nothing about relevance,
    # so this is what the escalation router uses to judge whether a match is real.
    semantic_distance: float | None = None
    rerank_score: float | None = None


def _semantic_candidates(db: Session, query_embedding: list[float], top_k: int) -> list[tuple[str, float]]:
    """Return (chunk_id, cosine_distance) pairs within MAX_SEMANTIC_DISTANCE, nearest first."""
    embedding_literal = "[" + ",".join(f"{x:.8f}" for x in query_embedding) + "]"
    rows = db.execute(text("""
        SELECT id, (embedding <=> (:embedding)::vector) AS distance
        FROM kb_chunks ORDER BY embedding <=> (:embedding)::vector LIMIT :top_k
    """), {"embedding": embedding_literal, "top_k": top_k}).fetchall()
    return [(str(r[0]), float(r[1])) for r in rows if r[1] <= MAX_SEMANTIC_DISTANCE]


def _lexical_candidates(db: Session, query: str, top_k: int) -> list[str]:
    # websearch_to_tsquery already handles multi-term queries (implicit AND, with
    # quoting/OR syntax understood). Normalize whitespace/newlines from the
    # "subject\n\nbody" query into spaces and pass it through directly.
    normalized_query = " ".join(query.split())
    rows = db.execute(text("""
        SELECT id, ts_rank(content_tsv, websearch_to_tsquery('english', :query)) AS rank
        FROM kb_chunks WHERE content_tsv @@ websearch_to_tsquery('english', :query)
        ORDER BY rank DESC LIMIT :top_k
    """), {"query": normalized_query, "top_k": top_k}).fetchall()
    return [str(r[0]) for r in rows if r[1] >= MIN_LEXICAL_RANK_SCORE]


def hybrid_search(db: Session, query: str, top_k: int = 5, candidate_pool: int = 20) -> list[RetrievedChunk]:
    embedder = get_embedder()
    query_embedding = embedder.embed([query])[0]
    semantic_hits = _semantic_candidates(db, query_embedding, candidate_pool)
    semantic_ids = [cid for cid, _ in semantic_hits]
    semantic_distance = dict(semantic_hits)
    lexical_ids = _lexical_candidates(db, query, candidate_pool)
    semantic_rank = {cid: i + 1 for i, cid in enumerate(semantic_ids)}
    lexical_rank = {cid: i + 1 for i, cid in enumerate(lexical_ids)}
    all_ids = set(semantic_ids) | set(lexical_ids)
    if not all_ids:
        return []
    scored = []
    for cid in all_ids:
        s_rank = semantic_rank.get(cid)
        l_rank = lexical_rank.get(cid)
        rrf = (1 / (RRF_K + s_rank) if s_rank else 0) + (1 / (RRF_K + l_rank) if l_rank else 0)
        scored.append((cid, rrf, s_rank, l_rank))
    scored.sort(key=lambda x: x[1], reverse=True)
    top_ids = [s[0] for s in scored[:top_k]]
    rows = db.execute(text("""
        SELECT c.id, c.document_id, c.content, d.title, d.source_path, d.category
        FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id WHERE c.id = ANY(:ids)
    """), {"ids": top_ids}).fetchall()
    row_by_id = {str(r[0]): r for r in rows}
    results = []
    for cid, rrf, s_rank, l_rank in scored[:top_k]:
        row = row_by_id.get(cid)
        if not row:
            continue
        results.append(RetrievedChunk(chunk_id=cid, document_id=str(row[1]), content=row[2],
                                       document_title=row[3], source_path=row[4], category=row[5],
                                       rrf_score=rrf, semantic_rank=s_rank, lexical_rank=l_rank,
                                       semantic_distance=semantic_distance.get(cid)))
    return results
