"""Local inference with MLX (Apple Silicon) for the base and LoRA-adapted classifier models.

Requires the ``finetune-local`` extra. Models load lazily on first use and stay in memory. Decoding
is greedy (temperature 0) so evaluation runs are repeatable on the same machine.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from atlas.model_gateway.types import (
    ModelRequest,
    ProviderBadRequestError,
    ProviderResponse,
    ProviderUnavailableError,
    Usage,
)


@dataclass(frozen=True)
class LocalModel:
    base: str  # Hugging Face repo id or local directory
    adapter_path: str | None = None


class MlxProvider:
    name = "mlx"

    def __init__(self, models: dict[str, LocalModel]) -> None:
        self.models = dict(models)
        self._loaded: dict[str, tuple[Any, Any]] = {}
        self._lock = threading.Lock()
        self.environment: dict[str, str] = {}

    def _load(self, alias: str) -> tuple[Any, Any]:
        with self._lock:
            if alias not in self._loaded:
                spec = self.models.get(alias)
                if spec is None:
                    raise ProviderBadRequestError(f"unknown local model alias '{alias}'")
                from atlas.model_gateway.providers.mlx_env import apply_mlx_environment

                self.environment = apply_mlx_environment()  # Before MLX initialises.
                try:
                    from mlx_lm import load
                except ImportError as exc:
                    raise ProviderUnavailableError(
                        "mlx-lm is not installed; run `uv sync --extra finetune-local`"
                    ) from exc
                model, tokenizer = load(spec.base, adapter_path=spec.adapter_path)[:2]
                self._loaded[alias] = (model, tokenizer)
            return self._loaded[alias]

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        mlx_model, tokenizer = self._load(model)  # Must run before any mlx import (see mlx_env).
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler

        messages = [
            {"role": "system", "content": request.system},
            {"role": "user", "content": request.prompt},
        ]
        prompt_ids = tokenizer.apply_chat_template(messages, add_generation_prompt=True)
        started = time.perf_counter()
        text = generate(
            mlx_model,
            tokenizer,
            prompt=prompt_ids,
            max_tokens=min(request.max_output_tokens, 400),
            sampler=make_sampler(temp=0.0),
        )
        if time.perf_counter() - started > timeout_s:
            # Local generation cannot be interrupted mid-call; report the overrun rather than hide it.
            raise ProviderUnavailableError(f"local generation exceeded {timeout_s}s")
        output_tokens = len(tokenizer.encode(text))
        return ProviderResponse(text, Usage(len(prompt_ids), output_tokens), model)
