"""Per-investigation execution budget shared by parallel agents."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from decimal import Decimal

from atlas.model_gateway.types import BudgetExceededError, Usage


@dataclass
class BudgetLimits:
    max_model_calls: int
    max_total_tokens: int
    max_cost_usd: Decimal
    max_wall_seconds: float


class Budget:
    """Thread-safe counters. Parallel LangGraph branches run in threads and share one instance.

    On resume after a crash, the counters are re-initialised from persisted trace events so a
    restarted workflow cannot spend its budget twice.
    """

    def __init__(
        self,
        limits: BudgetLimits,
        *,
        calls: int = 0,
        tokens: int = 0,
        cost: Decimal = Decimal(0),
        elapsed_s: float = 0.0,
    ) -> None:
        self.limits = limits
        self._lock = threading.Lock()
        self.calls = calls
        self.tokens = tokens
        self.cost = cost
        self.unpriced_calls = 0
        self._deadline = time.monotonic() + max(0.0, limits.max_wall_seconds - elapsed_s)

    def check(self) -> None:
        with self._lock:
            reason = self._exceeded()
        if reason:
            raise BudgetExceededError(reason)

    def _exceeded(self) -> str | None:
        if self.calls >= self.limits.max_model_calls:
            return f"model call budget exhausted ({self.calls}/{self.limits.max_model_calls})"
        if self.tokens >= self.limits.max_total_tokens:
            return f"token budget exhausted ({self.tokens}/{self.limits.max_total_tokens})"
        if self.cost >= self.limits.max_cost_usd:
            return f"cost budget exhausted (${self.cost}/${self.limits.max_cost_usd})"
        if time.monotonic() >= self._deadline:
            return "wall-clock budget exhausted"
        return None

    def charge(self, usage: Usage, cost: Decimal | None) -> None:
        with self._lock:
            self.calls += 1
            self.tokens += usage.total
            if cost is None:
                self.unpriced_calls += 1
            else:
                self.cost += cost

    @property
    def exhausted(self) -> bool:
        with self._lock:
            return self._exceeded() is not None

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "calls": self.calls,
                "tokens": self.tokens,
                "cost_usd": str(self.cost),
                "unpriced_calls": self.unpriced_calls,
                "limits": {
                    "max_model_calls": self.limits.max_model_calls,
                    "max_total_tokens": self.limits.max_total_tokens,
                    "max_cost_usd": str(self.limits.max_cost_usd),
                    "max_wall_seconds": self.limits.max_wall_seconds,
                },
            }
