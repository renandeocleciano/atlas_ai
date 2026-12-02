from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from atlas.infrastructure.orm import IncidentRow
from atlas.infrastructure.repositories import queries
from atlas_api.deps import db_session, get_container
from atlas_api.schemas import IncidentOut, Page

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


@router.get("", response_model=list[IncidentOut])
def list_incidents(session: Session = Depends(db_session)) -> list[dict[str, Any]]:
    return queries.list_incidents(session)


@router.get("/{incident_id}")
def get_incident(incident_id: str, session: Session = Depends(db_session)) -> dict[str, Any]:
    row = session.get(IncidentRow, incident_id)
    if row is None:
        raise KeyError(f"incident {incident_id} not found")
    inventory = get_container().reader.data_inventory(incident_id)
    return {
        **IncidentOut.model_validate(row, from_attributes=True).model_dump(),
        "inventory": inventory,
    }


@router.get("/{incident_id}/records/{source}", response_model=Page[dict[str, Any]])
def incident_records(
    incident_id: str,
    source: str,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(db_session),
) -> dict[str, Any]:
    if source not in queries.RECORD_SOURCES:
        raise KeyError(f"unknown source {source}; expected one of {sorted(queries.RECORD_SOURCES)}")
    items, total = queries.incident_records(session, incident_id, source, limit, offset)
    return {"items": items, "total": total, "limit": limit, "offset": offset}
