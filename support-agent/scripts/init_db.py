"""One-shot database setup: pgvector extension, app tables, LangGraph checkpoint tables.

Safe to re-run. Usage (from the repo root): python scripts/init_db.py
"""
from __future__ import annotations
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text

from agent_graph.checkpointer import setup_checkpointer_tables
from db import models  # noqa: F401  (registers the tables on Base.metadata)
from db.session import Base, engine


def main() -> None:
    # The kb_chunks.embedding column needs the extension before the table can exist.
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    print("pgvector extension ready")

    Base.metadata.create_all(engine)
    print("application tables ready")

    setup_checkpointer_tables()
    print("LangGraph checkpoint tables ready")


if __name__ == "__main__":
    main()
