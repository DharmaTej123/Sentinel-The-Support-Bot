from __future__ import annotations
import hashlib, math, re
from abc import ABC, abstractmethod
from db.models import EMBEDDING_DIM

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Function words carry no topic. Without removing them, any two English texts share
# "the", "on", "your"..., so an unrelated ticket looked ~30% similar to every KB
# article and passed the semantic distance cut-off.
STOPWORDS = frozenset("""
a about above after again against all am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further
had has have having he her here hers herself him himself his how i if in into is it its itself
just me more most my myself no nor not now of off on once only or other our ours ourselves out
over own same she should so some such than that the their theirs them themselves then there
these they this those through to too under until up very was we were what when where which
while who whom why will with would you your yours yourself yourselves im ive id ill dont cant
wont isnt doesnt didnt please thanks thank hi hello also get got want need like s t
""".split())


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class LocalHashEmbedder(EmbeddingProvider):
    def __init__(self, dim: int = EMBEDDING_DIM):
        self.dim = dim

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = [t for t in _TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]
        if not tokens:
            return vec
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


class VoyageEmbedder(EmbeddingProvider):
    def __init__(self, model: str = "voyage-3-lite"):
        import voyageai
        self._client = voyageai.Client()
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        result = self._client.embed(texts, model=self.model, input_type="document")
        return result.embeddings


def get_embedder() -> EmbeddingProvider:
    from core.config import settings
    if settings.VOYAGE_API_KEY:
        return VoyageEmbedder()
    print("[embeddings] No VOYAGE_API_KEY -- using LocalHashEmbedder (dev-only, not real semantics).")
    return LocalHashEmbedder()
