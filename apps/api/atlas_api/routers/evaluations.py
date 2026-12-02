from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from atlas.infrastructure.repositories import queries
from atlas_api.deps import db_session

router = APIRouter(prefix="/api/v1/evaluations", tags=["evaluations"])


@router.get("")
def list_runs(
    kind: str | None = None, session: Session = Depends(db_session)
) -> list[dict[str, Any]]:
    """Persisted evaluation runs. Only runs that actually executed appear here."""
    return queries.evaluation_runs(session, kind)


@router.get("/{run_id}")
def get_run(run_id: str, session: Session = Depends(db_session)) -> dict[str, Any]:
    run = queries.evaluation_run(session, run_id)
    if run is None:
        raise KeyError(f"evaluation run {run_id} not found")
    return run
