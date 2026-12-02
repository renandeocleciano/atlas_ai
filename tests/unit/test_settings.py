from __future__ import annotations

from pathlib import Path

import pytest

from atlas.model_gateway.factory import build_gateway
from atlas.shared.config import Settings


def test_blank_keys_in_env_file_mean_not_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`make setup` copies .env.example, which has `OPENAI_API_KEY=` with no value. A blank key
    must mean "no provider", not an empty credential (the OpenAI SDK raises on an empty key, which
    broke `make seed` on a clean clone)."""
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "ATLAS_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text("OPENAI_API_KEY=\nGEMINI_API_KEY=   \nATLAS_API_TOKEN=\n")
    settings = Settings(_env_file=env)  # type: ignore[call-arg]
    assert settings.openai_api_key is None
    assert settings.gemini_api_key is None
    assert settings.api_token is None
    gateway = build_gateway(settings, {})
    assert "openai" not in gateway.providers and "gemini" not in gateway.providers
