"""LLM-backed incident classifiers (zero-shot, few-shot, fine-tuned) behind one interface.

The same class serves the workflow (``IncidentClassifier`` port) and the classifier evaluation, so
the evaluated code path is the production code path.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from atlas.domain.classification import ClassificationOutcome, IncidentClassification
from atlas.domain.incidents import Incident
from atlas.fine_tuning.prompting import (
    FINE_TUNED_SYSTEM,
    ZERO_SHOT_SYSTEM,
    few_shot_examples,
    few_shot_system,
    user_message,
)
from atlas.model_gateway.gateway import ModelGateway
from atlas.model_gateway.types import ModelError, ModelRequest, TaskType
from atlas.shared.config import Settings
from atlas.shared.observability import get_logger

log = get_logger(__name__)

TASK = "incident_classification"
MLX_BASE_ALIAS = "base"
MLX_LORA_ALIAS = "lora"


@dataclass
class Prediction:
    classification: IncidentClassification | None
    latency_ms: float
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    model: str | None
    error: str | None


class LlmClassifier:
    def __init__(
        self,
        gateway: ModelGateway,
        *,
        backend: str,
        system: str,
        model: str | None = None,
    ) -> None:
        self.gateway = gateway
        self.backend = backend
        self.system = system
        self.model_ref = model  # None = use the routing table for classify_incident

    @property
    def model(self) -> str | None:
        return self.model_ref

    def predict_text(self, text: str) -> Prediction:
        request = ModelRequest(
            task=TaskType.CLASSIFY_INCIDENT,
            system=self.system,
            prompt=user_message(text),
            response_schema=IncidentClassification,
            max_output_tokens=400,
            temperature=0.0,
            context={"text": text},
        )
        started = time.perf_counter()
        try:
            result = self.gateway.generate(request, model=self.model_ref)
        except ModelError as exc:
            return Prediction(
                None, (time.perf_counter() - started) * 1000, 0, 0, None, self.model_ref, exc.code
            )
        parsed = result.parsed
        assert isinstance(parsed, IncidentClassification)
        return Prediction(
            classification=parsed,
            latency_ms=(time.perf_counter() - started) * 1000,
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            cost_usd=None if result.cost_usd is None else float(result.cost_usd),
            model=f"{result.provider}:{result.model}",
            error=None,
        )

    def classify(self, incident: Incident, context: str | None = None) -> ClassificationOutcome:
        p = self.predict_text(f"{incident.title}\n{incident.description}")
        return ClassificationOutcome(
            classification=p.classification,
            backend=self.backend,
            model=p.model,
            valid_output=p.classification is not None,
            error=p.error,
        )


def register_mlx(gateway: ModelGateway, base_model: str, adapter_path: str | None) -> None:
    from atlas.model_gateway.providers.mlx_provider import LocalModel, MlxProvider

    models = {MLX_BASE_ALIAS: LocalModel(base_model)}
    if adapter_path:
        models[MLX_LORA_ALIAS] = LocalModel(base_model, adapter_path)
    gateway.register_provider("mlx", MlxProvider(models))


def zero_shot(gateway: ModelGateway, model: str | None, backend: str) -> LlmClassifier:
    return LlmClassifier(gateway, backend=backend, system=ZERO_SHOT_SYSTEM, model=model)


def few_shot(
    gateway: ModelGateway, model: str | None, backend: str, train: list[Any]
) -> LlmClassifier:
    return LlmClassifier(
        gateway, backend=backend, system=few_shot_system(few_shot_examples(train)), model=model
    )


def fine_tuned(gateway: ModelGateway, model: str, backend: str) -> LlmClassifier:
    return LlmClassifier(gateway, backend=backend, system=FINE_TUNED_SYSTEM, model=model)


def build_llm_classifier(
    settings: Settings, gateway: ModelGateway, database_url: str, backend: str
) -> LlmClassifier | None:
    """Classifier for the workflow. Returns ``None`` when the requested backend cannot run, so the
    caller falls back and the investigation records which backend actually ran."""
    if backend == "llm-base":
        if settings.mode.value == "demo":
            log.warning("llm_classifier_needs_live_mode")
            return None
        return zero_shot(gateway, None, "llm-base")

    from atlas.fine_tuning.registry import ModelRegistry

    entry = ModelRegistry(database_url).latest_usable(TASK)
    if entry is None:
        log.warning("no_fine_tuned_classifier_registered")
        return None
    if entry["provider"] == "mlx":
        adapter = entry["artifact_uri"]
        if not adapter or not Path(adapter).exists():
            log.warning("mlx_adapter_missing", path=adapter)
            return None
        register_mlx(gateway, entry["base_model"], adapter)
        return fine_tuned(gateway, f"mlx:{MLX_LORA_ALIAS}", "llm-finetuned")
    if settings.mode.value == "demo":
        log.warning("cloud_finetuned_classifier_needs_live_mode", provider=entry["provider"])
        return None
    return fine_tuned(gateway, f"{entry['provider']}:{entry['model_id']}", "llm-finetuned")
