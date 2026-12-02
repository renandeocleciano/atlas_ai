from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker


@lru_cache(maxsize=4)
def get_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)


@lru_cache(maxsize=4)
def get_sessionmaker(url: str) -> sessionmaker[Session]:
    return sessionmaker(get_engine(url), expire_on_commit=False)


@contextmanager
def session_scope(url: str, *, statement_timeout_ms: int | None = None) -> Iterator[Session]:
    """A transaction. Commits on success, rolls back on error.

    ``statement_timeout_ms`` bounds every statement in the transaction (``SET LOCAL``), which is
    how tool queries are kept from running away.
    """
    session = get_sessionmaker(url)()
    try:
        if statement_timeout_ms is not None:
            session.execute(text(f"SET LOCAL statement_timeout = {int(statement_timeout_ms)}"))
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def psycopg_url(sqlalchemy_url: str) -> str:
    """Convert a SQLAlchemy URL to the libpq form LangGraph's checkpointer expects."""
    return sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://", 1)
