from __future__ import annotations
from contextlib import contextmanager
from langgraph.checkpoint.postgres import PostgresSaver


def _psycopg_conn_string() -> str:
    from core.config import settings
    return settings.DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")


@contextmanager
def get_checkpointer():
    with PostgresSaver.from_conn_string(_psycopg_conn_string()) as saver:
        yield saver


def setup_checkpointer_tables() -> None:
    with get_checkpointer() as saver:
        saver.setup()
