"""Deterministic analysers.

Everything that can be *computed* is computed here, in plain Python with ``Decimal`` arithmetic,
and is unit-tested. Language models are never asked to add money, compare versions or decide
whether a ledger balances; they are asked to explain observations these functions produce.

Each analyser returns :class:`Observation` objects: a stable code, a human-readable statement,
the IDs of the records that support it, and structured details.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Observation(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    statement: str
    evidence_ids: list[str]
    details: dict[str, Any] = Field(default_factory=dict)
