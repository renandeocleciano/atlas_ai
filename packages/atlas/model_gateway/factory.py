"""Build a gateway from settings. The only place that decides which providers exist."""

from __future__ import annotations

from atlas.model_gateway.gateway import ModelGateway, RetryPolicy, RoutingTable
from atlas.model_gateway.pricing import PriceTable
from atlas.model_gateway.providers.local import DeterministicProvider, HashEmbedder, Policy
from atlas.model_gateway.types import EmbeddingProvider, ModelProvider, TaskType
from atlas.shared.config import Settings


def build_gateway(settings: Settings, policies: dict[TaskType, Policy]) -> ModelGateway:
    providers: dict[str, ModelProvider] = {"deterministic": DeterministicProvider(policies)}
    embedders: dict[str, EmbeddingProvider] = {"local": HashEmbedder()}

    if settings.openai_api_key is not None:
        from atlas.model_gateway.providers.openai_provider import OpenAIProvider

        openai_provider = OpenAIProvider(settings.openai_api_key.get_secret_value())
        providers["openai"] = openai_provider
        embedders["openai"] = openai_provider
    if settings.gemini_api_key is not None:
        from atlas.model_gateway.providers.gemini_provider import GeminiProvider

        gemini_provider = GeminiProvider(settings.gemini_api_key.get_secret_value())
        providers["gemini"] = gemini_provider
        embedders["gemini"] = gemini_provider

    return ModelGateway(
        providers=providers,
        routing=RoutingTable.load(settings.routing_file, settings.mode.value),
        prices=PriceTable.load(settings.pricing_file),
        retry=RetryPolicy(max_attempts=settings.model_max_attempts),
        timeout_s=settings.model_timeout_seconds,
        embedders=embedders,
    )
