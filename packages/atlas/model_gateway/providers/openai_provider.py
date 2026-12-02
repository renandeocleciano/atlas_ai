"""OpenAI adapter (Chat Completions + Embeddings).

Structured output uses ``response_format`` with a JSON schema in non-strict mode, because strict
mode requires every property to be required and forbids defaults, which our Pydantic contracts use.
The gateway validates every response with Pydantic regardless of what the provider promises.

SDK-level retries are disabled (``max_retries=0``): the gateway owns retry policy so that every
attempt is visible in traces and counted against the budget.
"""

from __future__ import annotations

from typing import Any

import openai

from atlas.model_gateway.types import (
    ModelError,
    ModelRequest,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderRateLimitError,
    ProviderResponse,
    ProviderTimeoutError,
    ProviderUnavailableError,
    Usage,
)

# Reasoning models reject sampling parameters such as temperature.
_NO_TEMPERATURE_PREFIXES = ("o1", "o3", "o4", "gpt-5")


def _normalise(exc: Exception) -> ModelError:
    if isinstance(exc, openai.APITimeoutError):
        return ProviderTimeoutError(str(exc))
    if isinstance(exc, openai.RateLimitError):
        return ProviderRateLimitError(str(exc))
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return ProviderAuthError(str(exc))
    if isinstance(exc, openai.BadRequestError | openai.NotFoundError):
        return ProviderBadRequestError(str(exc))
    if isinstance(exc, openai.APIConnectionError | openai.InternalServerError):
        return ProviderUnavailableError(str(exc))
    if isinstance(exc, openai.APIStatusError):
        return (ProviderUnavailableError if exc.status_code >= 500 else ProviderBadRequestError)(
            str(exc)
        )
    return ProviderUnavailableError(f"{type(exc).__name__}: {exc}")


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, *, base_url: str | None = None) -> None:
        self._client = openai.OpenAI(api_key=api_key, base_url=base_url, max_retries=0)

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ],
            "max_completion_tokens": request.max_output_tokens,
            "timeout": timeout_s,
        }
        if request.temperature is not None and not model.startswith(_NO_TEMPERATURE_PREFIXES):
            kwargs["temperature"] = request.temperature
        if request.response_schema is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_schema.__name__,
                    "schema": request.response_schema.model_json_schema(),
                    "strict": False,
                },
            }
        try:
            response = self._client.chat.completions.create(**kwargs)
        except openai.OpenAIError as exc:
            raise _normalise(exc) from exc
        choice = response.choices[0]
        usage = response.usage
        return ProviderResponse(
            text=choice.message.content or "",
            usage=Usage(
                input_tokens=usage.prompt_tokens if usage else 0,
                output_tokens=usage.completion_tokens if usage else 0,
            ),
            model=response.model,
            finish_reason=choice.finish_reason,
        )

    def embed(self, texts: list[str], model: str, dimensions: int) -> list[list[float]]:
        try:
            response = self._client.embeddings.create(
                model=model, input=texts, dimensions=dimensions, timeout=60
            )
        except openai.OpenAIError as exc:
            raise _normalise(exc) from exc
        return [item.embedding for item in response.data]
