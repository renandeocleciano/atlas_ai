"""FastAPI application: composition root for the HTTP API."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from atlas.application.approvals import ApprovalError
from atlas.application.investigations import IncidentNotFoundError
from atlas.application.tools import ToolArgumentError
from atlas.domain.approvals import ApprovalTransitionError
from atlas.domain.investigation import InvalidTransitionError
from atlas.shared.config import get_settings
from atlas.shared.ids import new_id
from atlas.shared.observability import (
    bind_context,
    configure_logging,
    configure_tracing,
    get_logger,
    get_tracer,
)
from atlas_api.deps import get_container
from atlas_api.routers import approvals, documents, evaluations, incidents, investigations, system

log = get_logger("atlas_api")
tracer = get_tracer("atlas_api")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    configure_tracing(f"{settings.otel_service_name}-api", settings.otel_exporter_otlp_endpoint)
    get_container()
    log.info("api_started", mode=settings.mode.value)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Atlas AI API",
        version="0.1.0",
        description="Multi-agent incident intelligence. Evidence before autonomy.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
        expose_headers=["X-Correlation-ID"],
    )

    @app.middleware("http")
    async def correlation(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        correlation_id = request.headers.get("X-Correlation-ID") or new_id("req")
        started = time.perf_counter()
        with (
            bind_context(correlation_id=correlation_id[:64]),
            tracer.start_as_current_span(f"{request.method} {request.url.path}"),
        ):
            response = await call_next(request)
        response.headers["X-Correlation-ID"] = correlation_id[:64]
        log.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return response

    def error(status: int, code: str) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
        async def handler(_: Request, exc: Exception) -> JSONResponse:
            message = str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)
            return JSONResponse(
                status_code=status, content={"error": {"code": code, "message": message}}
            )

        return handler

    app.add_exception_handler(IncidentNotFoundError, error(404, "incident_not_found"))
    app.add_exception_handler(KeyError, error(404, "not_found"))
    app.add_exception_handler(InvalidTransitionError, error(409, "invalid_transition"))
    app.add_exception_handler(ApprovalTransitionError, error(409, "invalid_transition"))
    app.add_exception_handler(ApprovalError, error(422, "approval_error"))
    app.add_exception_handler(ToolArgumentError, error(422, "invalid_arguments"))

    for router in (
        system.router,
        incidents.router,
        investigations.router,
        approvals.router,
        documents.router,
        evaluations.router,
    ):
        app.include_router(router)
    return app


app = create_app()
