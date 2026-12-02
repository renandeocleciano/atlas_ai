"""Google Gemini adapter (google-genai SDK, Gemini Developer API).

Differences from OpenAI that matter here and are handled explicitly:

* Structured output is requested with ``response_mime_type=application/json`` plus
  ``response_json_schema``. Gemini supports a subset of JSON Schema, so the gateway still validates.
* "Thinking" tokens are billed as output tokens. We add ``thoughts_token_count`` to the output
  count so cost estimates are not understated.
"""

from __future__ import annotations

from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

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


def _normalise(exc: Exception) -> ModelError:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeoutError(str(exc))
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None) or 0
        if code == 429:
            return ProviderRateLimitError(str(exc))
        if code in (401, 403):
            return ProviderAuthError(str(exc))
        if code == 408 or code == 504:
            return ProviderTimeoutError(str(exc))
        if code >= 500:
            return ProviderUnavailableError(str(exc))
        return ProviderBadRequestError(str(exc))
    if isinstance(exc, httpx.HTTPError):
        return ProviderUnavailableError(str(exc))
    return ProviderUnavailableError(f"{type(exc).__name__}: {exc}")


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str) -> None:
        self._client = genai.Client(api_key=api_key)

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        config: dict[str, Any] = {
            "system_instruction": request.system,
            "max_output_tokens": request.max_output_tokens,
            "http_options": types.HttpOptions(timeout=int(timeout_s * 1000)),
        }
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.response_schema is not None:
            config["response_mime_type"] = "application/json"
            config["response_json_schema"] = request.response_schema.model_json_schema()
        try:
            response = self._client.models.generate_content(
                model=model,
                contents=request.prompt,
                config=types.GenerateContentConfig(**config),
            )
        except Exception as exc:
            raise _normalise(exc) from exc
        meta = response.usage_metadata
        output_tokens = 0
        input_tokens = 0
        if meta is not None:
            input_tokens = meta.prompt_token_count or 0
            output_tokens = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
        finish = None
        if response.candidates:
            reason = response.candidates[0].finish_reason
            finish = str(reason) if reason is not None else None
        return ProviderResponse(
            text=response.text or "",
            usage=Usage(input_tokens=input_tokens, output_tokens=output_tokens),
            model=response.model_version or model,
            finish_reason=finish,
        )

    def embed(self, texts: list[str], model: str, dimensions: int) -> list[list[float]]:
        try:
            response = self._client.models.embed_content(
                model=model,
                contents=texts,  # type: ignore[arg-type]
                config=types.EmbedContentConfig(output_dimensionality=dimensions),
            )
        except Exception as exc:
            raise _normalise(exc) from exc
        return [list(e.values or []) for e in (response.embeddings or [])]
