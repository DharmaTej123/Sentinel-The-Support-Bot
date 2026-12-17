from __future__ import annotations
import re
from abc import ABC, abstractmethod
from rag.hybrid_search import RetrievedChunk

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class RerankerProvider(ABC):
    @abstractmethod
    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]: ...


class LocalOverlapReranker(RerankerProvider):
    def _tokens(self, text: str) -> set[str]:
        return set(_TOKEN_RE.findall(text.lower()))

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        query_tokens = self._tokens(query)
        if not query_tokens:
            return chunks[:top_k]
        scored = []
        for chunk in chunks:
            chunk_tokens = self._tokens(chunk.content)
            if not chunk_tokens:
                score = 0.0
            else:
                intersection = len(query_tokens & chunk_tokens)
                union = len(query_tokens | chunk_tokens)
                score = intersection / union if union else 0.0
            chunk.rerank_score = score
            scored.append(chunk)
        scored.sort(key=lambda c: c.rerank_score, reverse=True)
        return scored[:top_k]


class VoyageReranker(RerankerProvider):
    def __init__(self, model: str = "rerank-2-lite"):
        import voyageai
        self._client = voyageai.Client()
        self.model = model

    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        if not chunks:
            return []
        documents = [c.content for c in chunks]
        result = self._client.rerank(query=query, documents=documents, model=self.model, top_k=top_k)
        reranked = []
        for item in result.results:
            chunk = chunks[item.index]
            chunk.rerank_score = item.relevance_score
            reranked.append(chunk)
        return reranked


def get_reranker() -> RerankerProvider:
    from core.config import settings
    if settings.VOYAGE_API_KEY:
        return VoyageReranker()
    print("[rerank] No VOYAGE_API_KEY -- using LocalOverlapReranker (dev-only, lexical overlap).")
    return LocalOverlapReranker()


def hybrid_search_with_rerank(db, query: str, top_k: int = 4, initial_pool: int = 12) -> list[RetrievedChunk]:
    from rag.hybrid_search import hybrid_search
    candidates = hybrid_search(db, query, top_k=initial_pool)
    if not candidates:
        return []
    reranker = get_reranker()
    return reranker.rerank(query, candidates, top_k=top_k)
