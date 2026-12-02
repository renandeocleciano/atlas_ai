"""The model gateway: routing, retries, structured output validation, fallback, cost and budget.

Policy summary (details in docs/architecture/model-gateway.md):

* **Routing** is a static table keyed by task type and run mode. No learned or dynamic routing.
* **Retries** apply only to transport-level transient errors (timeout, rate limit, 5xx), with
  exponential backoff and jitter, bounded by ``max_attempts``.
* **Invalid structured output** gets exactly one *repair* attempt that shows the model its
  validation error. A second failure is an error, not a silent coercion.
* **Fallback** to another model happens only when the route allows it, and the result records
  ``fallback_from`` so no consumer can mistake which model answered.
* **Budget** is checked before every call and charged after it.
"""

from __future__ import annotations

import json
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from atlas.model_gateway.budget import Budget
from atlas.model_gateway.pricing import PriceTable
from atlas.model_gateway.types import (
    EmbeddingProvider,
    InvalidModelOutputError,
    ModelError,
    ModelProvider,
    ModelRef,
    ModelRequest,
    ModelResult,
    NoRouteError,
    TaskType,
    Usage,
)
from atlas.shared.observability import get_logger, get_tracer

log = get_logger(__name__)
tracer = get_tracer(__name__)


@dataclass(frozen=True)
class Route:
    primary: ModelRef
    fallbacks: tuple[ModelRef, ...] = ()
    allow_fallback: bool = False
    rationale: str = ""


@dataclass
class RoutingTable:
    routes: dict[TaskType, Route]

    @classmethod
    def load(cls, path: str | Path, mode: str) -> RoutingTable:
        raw = json.loads(Path(path).read_text())
        table = raw.get(mode)
        if table is None:
            raise NoRouteError(f"no routing table for mode {mode!r} in {path}")
        return cls.from_dict(table)

    @classmethod
    def from_dict(cls, table: dict[str, Any]) -> RoutingTable:
        routes = {}
        for task, spec in table.items():
            if task.startswith("_"):
                continue
            routes[TaskType(task)] = Route(
                primary=ModelRef.parse(spec["primary"]),
                fallbacks=tuple(ModelRef.parse(r) for r in spec.get("fallbacks", [])),
                allow_fallback=bool(spec.get("allow_fallback", False)),
                rationale=spec.get("rationale", ""),
            )
        return cls(routes)

    def route(self, task: TaskType) -> Route:
        try:
            return self.routes[task]
        except KeyError as exc:
            raise NoRouteError(f"no route for task {task}") from exc


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 8.0

    def delay(self, attempt: int) -> float:
        """Full-jitter exponential backoff for the given (1-based) failed attempt."""
        cap = min(self.max_delay_s, self.base_delay_s * (2 ** (attempt - 1)))
        return random.uniform(0, cap)


@dataclass(frozen=True)
class CallRecord:
    """Emitted for every provider attempt, successful or not, for tracing and cost accounting."""

    task: TaskType
    provider: str
    model: str
    attempt: int
    status: str  # ok | error | invalid_output
    latency_ms: float
    usage: Usage
    cost_usd: Any
    error: str | None = None
    fallback_from: str | None = None
    prompt_chars: int = 0


CallObserver = Callable[[CallRecord], None]


@dataclass
class ModelGateway:
    providers: dict[str, ModelProvider]
    routing: RoutingTable
    prices: PriceTable
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    timeout_s: float = 60.0
    sleep: Callable[[float], None] = time.sleep
    embedders: dict[str, EmbeddingProvider] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def describe(self) -> dict[str, Any]:
        return {
            task.value: {
                "primary": str(route.primary),
                "fallbacks": [str(f) for f in route.fallbacks],
                "allow_fallback": route.allow_fallback,
                "rationale": route.rationale,
                "provider_available": route.primary.provider in self.providers,
            }
            for task, route in self.routing.routes.items()
        }

    def generate(
        self,
        request: ModelRequest,
        *,
        budget: Budget | None = None,
        observer: CallObserver | None = None,
        model: str | None = None,
    ) -> ModelResult:
        """Route ``request`` by task, or call exactly ``model`` (``provider:model``) when given.

        A pinned model never falls back: evaluations that name a model must measure that model.
        """
        if model is not None:
            pinned = ModelRef.parse(model)
            route = Route(primary=pinned, fallbacks=(), allow_fallback=False, rationale="pinned")
        else:
            route = self.routing.route(request.task)
        targets = [route.primary] + (list(route.fallbacks) if route.allow_fallback else [])
        last_error: ModelError | None = None
        for index, target in enumerate(targets):
            provider = self.providers.get(target.provider)
            if provider is None:
                last_error = NoRouteError(f"provider '{target.provider}' is not configured")
                continue
            try:
                result = self._call_with_retries(
                    provider,
                    target,
                    request,
                    budget=budget,
                    observer=observer,
                    fallback_from=str(route.primary) if index > 0 else None,
                )
                if index > 0:
                    log.warning(
                        "model_fallback_used",
                        task=request.task,
                        primary=str(route.primary),
                        used=str(target),
                    )
                return result
            except ModelError as exc:
                last_error = exc
                if exc.code == "budget_exceeded":
                    raise
                log.warning(
                    "model_target_failed", task=request.task, target=str(target), error=exc.code
                )
        assert last_error is not None
        raise last_error

    def _call_with_retries(
        self,
        provider: ModelProvider,
        target: ModelRef,
        request: ModelRequest,
        *,
        budget: Budget | None,
        observer: CallObserver | None,
        fallback_from: str | None,
    ) -> ModelResult:
        attempt = 0
        repaired = False
        current = request
        while True:
            attempt += 1
            if budget is not None:
                budget.check()
            started = time.perf_counter()
            status, error = "ok", None
            usage = Usage()
            cost = None
            try:
                with tracer.start_as_current_span(
                    "model.generate",
                    attributes={
                        "atlas.task": request.task.value,
                        "atlas.model": str(target),
                        "atlas.attempt": attempt,
                    },
                ):
                    response = provider.generate(current, target.model, self.timeout_s)
                usage = response.usage
                cost = self.prices.estimate(str(target), usage)
                if budget is not None:
                    budget.charge(usage, cost)
                parsed = self._parse(current, response.text)
                return ModelResult(
                    parsed=parsed,
                    text=response.text,
                    provider=target.provider,
                    model=response.model or target.model,
                    usage=usage,
                    latency_ms=(time.perf_counter() - started) * 1000,
                    cost_usd=cost,
                    attempts=attempt,
                    fallback_from=fallback_from,
                    repaired=repaired,
                )
            except InvalidModelOutputError as exc:
                status, error = "invalid_output", str(exc)[:500]
                if repaired:
                    raise
                repaired = True
                current = _repair_request(request, str(exc))
            except ModelError as exc:
                status, error = "error", f"{exc.code}: {exc}"[:500]
                if not exc.retryable or attempt >= self.retry.max_attempts:
                    raise
                self.sleep(self.retry.delay(attempt))
            finally:
                if observer is not None:
                    observer(
                        CallRecord(
                            task=request.task,
                            provider=target.provider,
                            model=target.model,
                            attempt=attempt,
                            status=status,
                            latency_ms=(time.perf_counter() - started) * 1000,
                            usage=usage,
                            cost_usd=cost,
                            error=error,
                            fallback_from=fallback_from,
                            prompt_chars=len(current.prompt) + len(current.system),
                        )
                    )

    @staticmethod
    def _parse(request: ModelRequest, text: str) -> BaseModel | None:
        if request.response_schema is None:
            return None
        try:
            return request.response_schema.model_validate_json(_strip_fences(text))
        except ValidationError as exc:
            raise InvalidModelOutputError(
                f"output does not match {request.response_schema.__name__}: "
                f"{exc.errors(include_url=False)[:5]}"
            ) from exc

    def register_provider(self, name: str, provider: ModelProvider) -> None:
        """Add a provider at runtime (e.g. a local MLX model loaded only when needed)."""
        self.providers[name] = provider

    def embed(self, texts: list[str], model_ref: str, dimensions: int) -> list[list[float]]:
        ref = ModelRef.parse(model_ref)
        embedder = self.embedders.get(ref.provider)
        if embedder is None:
            raise NoRouteError(f"embedding provider '{ref.provider}' is not configured")
        attempt = 0
        while True:
            attempt += 1
            try:
                return embedder.embed(texts, ref.model, dimensions)
            except ModelError as exc:
                if not exc.retryable or attempt >= self.retry.max_attempts:
                    raise
                self.sleep(self.retry.delay(attempt))


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else stripped[3:]
        stripped = stripped.removesuffix("```").strip()
    return stripped


def _repair_request(original: ModelRequest, error: str) -> ModelRequest:
    return ModelRequest(
        task=original.task,
        system=original.system,
        prompt=(
            original.prompt
            + "\n\nYour previous answer was rejected by schema validation:\n"
            + error[:1500]
            + "\nReturn only a JSON object that satisfies the schema."
        ),
        response_schema=original.response_schema,
        max_output_tokens=original.max_output_tokens,
        temperature=original.temperature,
        context=original.context,
    )
