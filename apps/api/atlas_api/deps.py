from __future__ import annotations

import secrets
from collections.abc import Iterator
from functools import lru_cache

from fastapi import Header, HTTPException
from sqlalchemy.orm import Session

from atlas.bootstrap import Container
from atlas.infrastructure.db import get_sessionmaker
from atlas.shared.config import get_settings


@lru_cache(maxsize=1)
def get_container() -> Container:
    return Container(get_settings())


def db_session() -> Iterator[Session]:
    session = get_sessionmaker(get_container().settings.database_url)()
    try:
        yield session
    finally:
        session.close()


def require_write_token(authorization: str | None = Header(default=None)) -> None:
    """Optional protection for mutating endpoints.

    If ``ATLAS_API_TOKEN`` is set, POST endpoints require ``Authorization: Bearer <token>``.
    Unset (local demo) means no auth: see docs/security/threat-model.md.
    """
    expected = get_container().settings.api_token
    if expected is None:
        return
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(supplied, expected.get_secret_value()):
        raise HTTPException(status_code=401, detail="missing or invalid bearer token")
