from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class IncidentCategory(StrEnum):
    PAYMENT_TIMEOUT = "PAYMENT_TIMEOUT"
    DUPLICATE_CAPTURE = "DUPLICATE_CAPTURE"
    LEDGER_MISMATCH = "LEDGER_MISMATCH"
    EVENT_ORDERING_FAILURE = "EVENT_ORDERING_FAILURE"
    DATABASE_CONTENTION = "DATABASE_CONTENTION"
    EXTERNAL_PROVIDER_FAILURE = "EXTERNAL_PROVIDER_FAILURE"
    RETRY_STORM = "RETRY_STORM"
    UNKNOWN = "UNKNOWN"


class Severity(StrEnum):
    SEV1 = "SEV1"
    SEV2 = "SEV2"
    SEV3 = "SEV3"
    SEV4 = "SEV4"


class Incident(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    slug: str
    title: str
    description: str
    service: str
    reported_at: datetime
    reported_severity: Severity
    tenant_id: str = "default"
    tags: list[str] = Field(default_factory=list)
