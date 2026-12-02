"""Process configuration, read from environment variables (see ``.env.example``).

Settings are read once at the composition roots (API, worker, CLI) and passed down explicitly.
The domain layer never reads configuration.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunMode(StrEnum):
    DEMO = "demo"
    LIVE = "live"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ATLAS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    mode: RunMode = RunMode.DEMO
    database_url: str = "postgresql+psycopg://atlas:atlas@localhost:5442/atlas"
    log_level: str = "INFO"
    log_json: bool = True

    # Provider credentials. Read without the ATLAS_ prefix too, as SDKs conventionally do.
    openai_api_key: SecretStr | None = Field(default=None, alias="OPENAI_API_KEY")
    gemini_api_key: SecretStr | None = Field(default=None, alias="GEMINI_API_KEY")
    # Vertex AI (Gemini tuning only). Uses Application Default Credentials, never a key in .env.
    gcp_project: str | None = Field(default=None, alias="GOOGLE_CLOUD_PROJECT")
    gcp_location: str = "us-central1"

    # Model routing: path to the routing table (JSON). See config/model_routing.json.
    routing_file: str = "config/model_routing.json"
    pricing_file: str = "config/model_pricing.json"
    embedding_model: str = "local:hash-768"

    # Incident classifier backend: tfidf | llm-base | llm-finetuned | mlx-lora | none
    classifier_backend: str = "tfidf"
    classifier_artifact_dir: str = "artifacts/classifiers"

    # Workflow limits (per investigation).
    max_model_calls: int = 40
    max_total_tokens: int = 200_000
    max_cost_usd: float = 1.00
    max_wall_seconds: int = 600
    max_supervisor_rounds: int = 2
    model_timeout_seconds: float = 60.0
    model_max_attempts: int = Field(default=3, ge=1, le=5)  # Per call, including the first.

    # Worker.
    worker_poll_seconds: float = 1.0
    worker_lease_seconds: int = 60
    job_max_attempts: int = 3

    # Observability.
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, alias="OTEL_EXPORTER_OTLP_ENDPOINT"
    )
    otel_service_name: str = "atlas"

    cors_origins: list[str] = ["http://localhost:3000"]
    # If set, mutating API endpoints require "Authorization: Bearer <token>".
    api_token: SecretStr | None = None

    @field_validator("openai_api_key", "gemini_api_key", "api_token", mode="before")
    @classmethod
    def _blank_secret_is_unset(cls, value: object) -> object:
        """`KEY=` in .env (as copied from .env.example) means "not configured", not an empty
        credential."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
