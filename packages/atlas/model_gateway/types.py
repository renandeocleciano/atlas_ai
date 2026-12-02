"""Provider-independent request/response types and normalised errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel


class TaskType(StrEnum):
    CLASSIFY_INCIDENT = "classify_incident"
    PLAN_INVESTIGATION = "plan_investigation"
    INTERPRET_EVIDENCE = "interpret_evidence"
    VALIDATE_FINDINGS = "validate_findings"
    SYNTHESIZE_REPORT = "synthesize_report"
    SINGLE_AGENT_INVESTIGATION = "single_agent_investigation"


@dataclass(frozen=True)
class ModelRef:
    provider: str
    model: str

    @classmethod
    def parse(cls, ref: str) -> ModelRef:
        provider, _, model = ref.partition(":")
        if not provider or not model:
            raise ValueError(f"model reference must look like 'provider:model', got {ref!r}")
        return cls(provider, model)

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass
class ModelRequest:
    task: TaskType
    system: str
    prompt: str
    response_schema: type[BaseModel] | None = None
    max_output_tokens: int = 2000
    temperature: float | None = None
    # Structured inputs. Live providers see them only through ``prompt``; the deterministic demo
    # provider reads them directly so it never has to parse prose.
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class ProviderResponse:
    text: str
    usage: Usage
    model: str
    finish_reason: str | None = None


@dataclass(frozen=True)
class ModelResult:
    parsed: BaseModel | None
    text: str
    provider: str
    model: str
    usage: Usage
    latency_ms: float
    cost_usd: Decimal | None  # None means "price unknown", never "free".
    attempts: int
    fallback_from: str | None = None
    repaired: bool = False


class ModelProvider(Protocol):
    name: str

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse: ...


class EmbeddingProvider(Protocol):
    name: str

    def embed(self, texts: list[str], model: str, dimensions: int) -> list[list[float]]: ...


# ------------------------------------------------------------------------------------ errors
class ModelError(Exception):
    retryable: bool = False
    code: str = "model_error"


class ProviderTimeoutError(ModelError):
    retryable = True
    code = "timeout"


class ProviderRateLimitError(ModelError):
    retryable = True
    code = "rate_limited"


class ProviderUnavailableError(ModelError):
    retryable = True
    code = "unavailable"


class ProviderAuthError(ModelError):
    code = "auth"


class ProviderBadRequestError(ModelError):
    code = "bad_request"


class InvalidModelOutputError(ModelError):
    code = "invalid_output"


class NoRouteError(ModelError):
    code = "no_route"


class BudgetExceededError(ModelError):
    code = "budget_exceeded"
