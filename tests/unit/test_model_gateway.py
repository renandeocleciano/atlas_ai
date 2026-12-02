from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import BaseModel

from atlas.model_gateway.budget import Budget
from atlas.model_gateway.gateway import (
    CallRecord,
    ModelGateway,
    RetryPolicy,
    RoutingTable,
)
from atlas.model_gateway.pricing import Price, PriceTable
from atlas.model_gateway.providers.local import ScriptedProvider
from atlas.model_gateway.types import (
    BudgetExceededError,
    InvalidModelOutputError,
    ModelRequest,
    ProviderAuthError,
    ProviderTimeoutError,
    TaskType,
    Usage,
)
from tests.conftest import limits


class Answer(BaseModel):
    value: int


def gateway(
    providers: dict[str, ScriptedProvider],
    *,
    allow_fallback: bool = True,
    prices: PriceTable | None = None,
) -> ModelGateway:
    routing = RoutingTable.from_dict(
        {
            "classify_incident": {
                "primary": "a:model-a",
                "fallbacks": ["b:model-b"],
                "allow_fallback": allow_fallback,
            },
        }
    )
    return ModelGateway(
        providers=dict(providers),
        routing=routing,  # type: ignore[arg-type]
        prices=prices or PriceTable({}),
        retry=RetryPolicy(max_attempts=3, base_delay_s=0),
        sleep=lambda _: None,
    )


def request() -> ModelRequest:
    return ModelRequest(
        task=TaskType.CLASSIFY_INCIDENT, system="s", prompt="p", response_schema=Answer
    )


def test_retries_transient_errors_then_succeeds() -> None:
    a = ScriptedProvider(
        "a", [ProviderTimeoutError("t"), ProviderTimeoutError("t"), '{"value": 1}']
    )
    records: list[CallRecord] = []
    result = gateway({"a": a}).generate(request(), observer=records.append)
    assert result.parsed == Answer(value=1)
    assert result.attempts == 3
    assert [r.status for r in records] == ["error", "error", "ok"]


def test_non_retryable_error_is_not_retried_but_falls_back_when_allowed() -> None:
    a = ScriptedProvider("a", [ProviderAuthError("bad key")])
    b = ScriptedProvider("b", ['{"value": 2}'])
    result = gateway({"a": a, "b": b}).generate(request())
    assert len(a.calls) == 1
    assert result.provider == "b"
    assert result.fallback_from == "a:model-a"  # Fallback is always visible.


def test_fallback_disallowed_raises() -> None:
    a = ScriptedProvider("a", [ProviderAuthError("bad key")])
    b = ScriptedProvider("b", ['{"value": 2}'])
    with pytest.raises(ProviderAuthError):
        gateway({"a": a, "b": b}, allow_fallback=False).generate(request())
    assert b.calls == []


def test_invalid_output_gets_one_repair_attempt() -> None:
    a = ScriptedProvider("a", ['{"value": "not a number"}', '{"value": 3}'])
    result = gateway({"a": a}, allow_fallback=False).generate(request())
    assert result.repaired is True
    assert "rejected by schema validation" in a.calls[1].prompt


def test_second_invalid_output_fails() -> None:
    a = ScriptedProvider("a", ["garbage", "still garbage"])
    with pytest.raises(InvalidModelOutputError):
        gateway({"a": a}, allow_fallback=False).generate(request())


def test_markdown_fences_are_tolerated() -> None:
    a = ScriptedProvider("a", ['```json\n{"value": 4}\n```'])
    assert gateway({"a": a}).generate(request()).parsed == Answer(value=4)


def test_budget_is_checked_before_calls() -> None:
    a = ScriptedProvider("a", ['{"value": 1}'] * 5)
    budget = Budget(limits(max_model_calls=2))
    gw = gateway({"a": a})
    gw.generate(request(), budget=budget)
    gw.generate(request(), budget=budget)
    with pytest.raises(BudgetExceededError):
        gw.generate(request(), budget=budget)
    assert len(a.calls) == 2


def test_cost_is_unknown_without_a_price_and_exact_with_one() -> None:
    a = ScriptedProvider("a", ['{"value": 1}', '{"value": 1}'])
    assert gateway({"a": a}).generate(request()).cost_usd is None
    prices = PriceTable({"a:model-a": Price(Decimal("0.25"), Decimal("2.00"), "x", "y")})
    result = gateway({"a": a}, prices=prices).generate(request())
    # ScriptedProvider reports 100 input + 50 output tokens.
    assert result.cost_usd == Decimal("0.000125")


def test_budget_restored_counts_spent_cost() -> None:
    budget = Budget(limits(max_cost_usd=Decimal("0.01")), cost=Decimal("0.01"))
    with pytest.raises(BudgetExceededError):
        budget.check()
    fresh = Budget(limits())
    fresh.charge(Usage(10, 5), None)
    assert fresh.snapshot()["unpriced_calls"] == 1


def test_routing_table_rejects_malformed_refs() -> None:
    with pytest.raises(ValueError, match="provider:model"):
        RoutingTable.from_dict({"classify_incident": {"primary": "no-colon"}})
