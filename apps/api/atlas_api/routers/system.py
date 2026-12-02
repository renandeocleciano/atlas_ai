from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from atlas.infrastructure.repositories import queries
from atlas.model_gateway.pricing import PriceTable
from atlas_api.deps import db_session, get_container

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def ready(session: Session = Depends(db_session)) -> dict[str, Any]:
    session.execute(text("SELECT 1"))
    vector = session.execute(
        text("SELECT extversion FROM pg_extension WHERE extname='vector'")
    ).scalar()
    return {"status": "ready", "database": "ok", "pgvector": vector}


@router.get("/api/v1/overview")
def overview(session: Session = Depends(db_session)) -> dict[str, Any]:
    return queries.overview(session)


@router.get("/api/v1/models")
def models(session: Session = Depends(db_session)) -> dict[str, Any]:
    """Model configuration metadata. Reports whether credentials exist, never their values."""
    container = get_container()
    settings = container.settings
    classifier = container.classifier
    prices = PriceTable.load(settings.pricing_file)
    routes = container.gateway.describe()
    for route in routes.values():
        price = prices.get(route["primary"])
        route["price"] = (
            None
            if price is None
            else {
                "input_per_mtok": str(price.input_per_mtok),
                "output_per_mtok": str(price.output_per_mtok),
                "as_of": price.as_of,
                "source": price.source,
            }
        )
    return {
        "mode": settings.mode.value,
        "providers_configured": sorted(container.gateway.providers),
        "credentials": {
            "openai": settings.openai_api_key is not None,
            "gemini": settings.gemini_api_key is not None,
        },
        "embedding_model": settings.embedding_model,
        "routing": routes,
        "classifier": {
            "requested_backend": settings.classifier_backend,
            "active_backend": getattr(classifier, "backend", None),
            "active_model": getattr(classifier, "model", None),
        },
        "registry": queries.model_registry(session),
    }
