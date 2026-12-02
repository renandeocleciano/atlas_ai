"""Cost estimation from a versioned price table (``config/model_pricing.json``).

Prices change. The table records where each price came from and when; a model without an entry
gets ``None`` cost, which the UI shows as "unknown" rather than as zero.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from atlas.model_gateway.types import Usage

_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    as_of: str
    source: str


class PriceTable:
    def __init__(self, prices: dict[str, Price]) -> None:
        self._prices = prices

    @classmethod
    def load(cls, path: str | Path) -> PriceTable:
        p = Path(path)
        if not p.exists():
            return cls({})
        raw = json.loads(p.read_text())
        return cls(
            {
                ref: Price(
                    input_per_mtok=Decimal(str(v["input_per_mtok"])),
                    output_per_mtok=Decimal(str(v["output_per_mtok"])),
                    as_of=v["as_of"],
                    source=v["source"],
                )
                for ref, v in raw.get("models", {}).items()
            }
        )

    def estimate(self, model_ref: str, usage: Usage) -> Decimal | None:
        price = self._prices.get(model_ref)
        if price is None:
            return None
        cost = (
            Decimal(usage.input_tokens) * price.input_per_mtok
            + Decimal(usage.output_tokens) * price.output_per_mtok
        ) / _MILLION
        return cost.quantize(Decimal("0.000001"))

    def get(self, model_ref: str) -> Price | None:
        return self._prices.get(model_ref)
