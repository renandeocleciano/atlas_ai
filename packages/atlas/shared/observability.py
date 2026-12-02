"""Structured logging, correlation IDs, redaction and OpenTelemetry setup.

Correlation IDs are carried in a ``ContextVar`` so every log line emitted while handling a request
or running an investigation includes them without threading them through every call.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
_investigation_id: ContextVar[str | None] = ContextVar("investigation_id", default=None)

# Patterns removed from anything we log or persist as a trace payload.
_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[REDACTED_PAN]"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED_TOKEN]"),
]
_SENSITIVE_KEYS = {"api_key", "authorization", "password", "secret", "token", "card_number"}


def redact_text(value: str) -> str:
    for pattern, replacement in _REDACTIONS:
        value = pattern.sub(replacement, value)
    return value


def redact(value: Any) -> Any:
    """Recursively redact secrets and personal data from strings, dicts and lists."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {
            k: ("[REDACTED]" if str(k).lower() in _SENSITIVE_KEYS else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


def get_correlation_id() -> str | None:
    return _correlation_id.get()


@contextmanager
def bind_context(
    *, correlation_id: str | None = None, investigation_id: str | None = None
) -> Iterator[None]:
    tokens = []
    if correlation_id is not None:
        tokens.append((_correlation_id, _correlation_id.set(correlation_id)))
    if investigation_id is not None:
        tokens.append((_investigation_id, _investigation_id.set(investigation_id)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)


def _add_context(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    if (cid := _correlation_id.get()) is not None:
        event_dict.setdefault("correlation_id", cid)
    if (iid := _investigation_id.get()) is not None:
        event_dict.setdefault("investigation_id", iid)
    return event_dict


def _redact_processor(
    _: Any, __: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    return {k: redact(v) for k, v in event_dict.items()}


def configure_logging(level: str = "INFO", *, json: bool = True) -> None:
    logging.basicConfig(stream=sys.stdout, level=level.upper(), format="%(message)s")
    renderer: Any = structlog.processors.JSONRenderer() if json else structlog.dev.ConsoleRenderer()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _add_context,
            _redact_processor,
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level.upper())),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)


def configure_tracing(service_name: str, otlp_endpoint: str | None) -> None:
    """Install an OpenTelemetry tracer provider.

    Without an endpoint, spans are created (so code paths are identical) but not exported. With
    ``OTEL_EXPORTER_OTLP_ENDPOINT`` set, spans go to any OTLP/HTTP collector, which includes
    Jaeger, Grafana Tempo and Langfuse's OTLP endpoint.
    """
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{otlp_endpoint}/v1/traces"))
        )
    trace.set_tracer_provider(provider)


def get_tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)
