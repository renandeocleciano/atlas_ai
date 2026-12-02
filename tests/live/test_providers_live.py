"""Live provider checks. PAID (a few cents at most). Run only with ``make test-live``:
requires ``ATLAS_LIVE_TESTS=1`` and the provider key in the environment."""

from __future__ import annotations

import os

import pytest

from atlas.domain.classification import IncidentClassification
from atlas.model_gateway.types import ModelRequest, TaskType
from atlas.shared.config import Settings

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("ATLAS_LIVE_TESTS") != "1", reason="set ATLAS_LIVE_TESTS=1"),
]

REQUEST = ModelRequest(
    task=TaskType.CLASSIFY_INCIDENT,
    system="Classify the incident. Output the classification JSON only.",
    prompt="Customers were charged twice after the card provider timed out; retries used new keys.",
    response_schema=IncidentClassification,
    max_output_tokens=600,
)


@pytest.mark.parametrize(
    ("provider", "model", "key"),
    [("openai", "gpt-5-mini", "openai_api_key"), ("gemini", "gemini-2.5-flash", "gemini_api_key")],
)
def test_structured_output_and_usage(provider: str, model: str, key: str) -> None:
    settings = Settings()
    if getattr(settings, key) is None:
        pytest.skip(f"{key} not set")
    from atlas.agents.policies import DEMO_POLICIES
    from atlas.model_gateway.factory import build_gateway

    gateway = build_gateway(settings, DEMO_POLICIES)
    result = gateway.generate(REQUEST, model=f"{provider}:{model}")
    assert isinstance(result.parsed, IncidentClassification)
    assert result.usage.input_tokens > 0 and result.usage.output_tokens > 0
    assert result.cost_usd is not None  # Priced in config/model_pricing.json.


def test_embeddings_dimensions() -> None:
    settings = Settings()
    if settings.openai_api_key is None:
        pytest.skip("OPENAI_API_KEY not set")
    from atlas.agents.policies import DEMO_POLICIES
    from atlas.model_gateway.factory import build_gateway

    vectors = build_gateway(settings, DEMO_POLICIES).embed(
        ["retry with the same idempotency key"], "openai:text-embedding-3-small", 768
    )
    assert len(vectors) == 1 and len(vectors[0]) == 768
