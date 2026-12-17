from __future__ import annotations
import re, sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
sys.path.insert(0, str(API_DIR))
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import func

from db.models import KBChunk, KBDocument
from db.session import SessionLocal
from rag.chunking import chunk_text
from rag.embeddings import get_embedder

KB_DOCS_DIR = Path(__file__).resolve().parent / "kb_docs"
FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.DOTALL)


def parse_doc(path: Path) -> tuple[str, str, str]:
    raw = path.read_text(encoding="utf-8")
    match = FRONTMATTER_RE.match(raw)
    if not match:
        raise ValueError(f"{path.name}: missing frontmatter block")
    frontmatter, body = match.groups()
    meta = {}
    for line in frontmatter.strip().splitlines():
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta.get("title", path.stem), meta.get("category", "uncategorized"), body.strip()


def ingest() -> None:
    embedder = get_embedder()
    db = SessionLocal()
    try:
        doc_paths = sorted(KB_DOCS_DIR.glob("*.md"))
        if not doc_paths:
            print(f"No .md files found in {KB_DOCS_DIR}")
            return
        print("Clearing existing KB data...")
        db.query(KBChunk).delete()
        db.query(KBDocument).delete()
        db.commit()
        total_chunks = 0
        for path in doc_paths:
            title, category, body = parse_doc(path)
            doc = KBDocument(title=title, category=category, source_path=f"rag/kb_docs/{path.name}", content=body)
            db.add(doc); db.flush()
            pieces = chunk_text(body)
            embeddings = embedder.embed(pieces)
            for idx, (piece, vector) in enumerate(zip(pieces, embeddings)):
                # content_tsv is a plain column, not a generated one, so fill it here;
                # without it the full-text half of hybrid search matches nothing.
                db.add(KBChunk(document_id=doc.id, chunk_index=idx, content=piece, embedding=vector,
                               content_tsv=func.to_tsvector("english", piece)))
            total_chunks += len(pieces)
            print(f"  {path.name}: '{title}' [{category}] -> {len(pieces)} chunk(s)")
        db.commit()
        print(f"\nIngested {len(doc_paths)} documents, {total_chunks} chunks.")
    finally:
        db.close()


if __name__ == "__main__":
    ingest()
