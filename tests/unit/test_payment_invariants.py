from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from atlas.domain.analysis.payments import (
    analyze_ledger,
    analyze_payment_attempts,
    analyze_payment_events,
)
from atlas.domain.records import (
    DomainEvent,
    LedgerDirection,
    LedgerEntry,
    PaymentAttempt,
    PaymentStatus,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def attempt(
    n: int,
    order: str,
    key: str | None,
    ref: str | None,
    status: str,
    amount: str = "129.90",
    **attrs: object,
) -> PaymentAttempt:
    return PaymentAttempt(
        id=f"pa{n}",
        payment_id=f"pay{n}",
        order_id=order,
        idempotency_key=key,
        provider_ref=ref,
        amount=Decimal(amount),
        currency="USD",
        status=PaymentStatus(status),
        created_at=T0 + timedelta(seconds=n),
        attempt_number=n,
        attributes=attrs,
    )


def codes(observations: list) -> set[str]:  # type: ignore[type-arg]
    return {o.code for o in observations}


def test_duplicate_capture_requires_distinct_provider_references() -> None:
    obs = analyze_payment_attempts(
        [
            attempt(1, "o1", "k1", "ref-a", "captured", initial_status="unknown"),
            attempt(2, "o1", "k2", "ref-b", "captured"),
        ]
    )
    dup = next(o for o in obs if o.code == "DUPLICATE_CAPTURE")
    assert dup.details["excess_amount"] == "129.90"
    assert dup.details["duplicate_payment_ids"] == ["pay2"]  # the later capture, never the original
    assert "IDEMPOTENCY_KEY_NOT_REUSED_ON_RETRY" in codes(obs)
    assert "PAYMENT_OUTCOME_UNKNOWN_TO_CALLER" in codes(obs)


def test_idempotent_replay_is_not_a_duplicate() -> None:
    obs = analyze_payment_attempts(
        [
            attempt(1, "o1", "k1", "ref-a", "captured", initial_status="unknown"),
            attempt(2, "o1", "k1", "ref-a", "captured"),
        ]
    )
    assert "DUPLICATE_CAPTURE" not in codes(obs)
    assert "IDEMPOTENT_RETRY_OK" in codes(obs)


def test_new_key_without_second_capture_is_not_flagged_as_duplicate() -> None:
    obs = analyze_payment_attempts(
        [
            attempt(1, "o1", "k1", None, "failed", initial_status="unknown"),
            attempt(2, "o1", "k2", "ref-b", "captured"),
        ]
    )
    assert "DUPLICATE_CAPTURE" not in codes(obs)
    assert "IDEMPOTENCY_KEY_NOT_REUSED_ON_RETRY" in codes(obs)


def test_missing_idempotency_key_is_reported() -> None:
    obs = analyze_payment_attempts(
        [attempt(1, "o1", None, "r1", "failed"), attempt(2, "o1", "k2", "r2", "captured")]
    )
    assert "IDEMPOTENCY_KEY_MISSING" in codes(obs)


def test_excess_uses_exact_decimal_arithmetic() -> None:
    obs = analyze_payment_attempts(
        [
            attempt(1, "o1", "k1", "a", "captured", amount="0.10"),
            attempt(2, "o1", "k2", "b", "captured", amount="0.10"),
            attempt(3, "o1", "k3", "c", "captured", amount="0.20"),
        ]
    )
    dup = next(o for o in obs if o.code == "DUPLICATE_CAPTURE")
    assert dup.details["excess_amount"] == "0.30"  # float would give 0.30000000000000004


def ledger(
    n: int, journal: str, order: str, account: str, direction: str, amount: str
) -> LedgerEntry:
    return LedgerEntry(
        id=f"le{n}",
        journal_id=journal,
        payment_id=None,
        order_id=order,
        account=account,
        direction=LedgerDirection(direction),
        amount=Decimal(amount),
        currency="USD",
        posted_at=T0,
    )


def test_ledger_overcharge_and_balance() -> None:
    attempts = [attempt(1, "o1", "k1", "a", "captured", amount="50.00")]
    entries = [
        ledger(1, "j1", "o1", "provider_clearing", "debit", "50.00"),
        ledger(2, "j1", "o1", "customer_payments", "credit", "50.00"),
        ledger(3, "j2", "o1", "provider_clearing", "debit", "50.00"),
        ledger(4, "j2", "o1", "customer_payments", "credit", "50.00"),
    ]
    obs = analyze_ledger(entries, attempts)
    over = next(o for o in obs if o.code == "LEDGER_OVERCHARGE")
    assert over.details["excess"] == "50.00"
    assert "LEDGER_UNBALANCED_JOURNAL" not in codes(obs)


def test_unbalanced_journal_detected() -> None:
    entries = [
        ledger(1, "j1", "o1", "provider_clearing", "debit", "10.00"),
        ledger(2, "j1", "o1", "customer_payments", "credit", "9.99"),
    ]
    obs = analyze_ledger(entries, [])
    bad = next(o for o in obs if o.code == "LEDGER_UNBALANCED_JOURNAL")
    assert bad.details["difference"] == "0.01"


def test_ledger_missing_capture() -> None:
    attempts = [attempt(1, "o1", "k1", "a", "captured", amount="20.00")]
    # No ledger lines at all for the order: nothing to compare, so no claim is made.
    assert "LEDGER_MISSING_CAPTURE" not in codes(analyze_ledger([], attempts))
    entries = [ledger(1, "j1", "o1", "customer_payments", "credit", "0.00")]
    assert "LEDGER_MISSING_CAPTURE" in codes(analyze_ledger(entries, attempts))


def event(n: int, version: int, kind: str) -> DomainEvent:
    return DomainEvent(
        id=f"e{n}",
        event_id=f"evt{n}",
        aggregate_type="payment",
        aggregate_id="p1",
        aggregate_version=version,
        event_type=kind,
        event_ts=T0,
        processed_ts=T0,
    )


def test_payment_lifecycle_transitions() -> None:
    ok = analyze_payment_events([event(1, 1, "PaymentCreated"), event(2, 2, "PaymentCaptured")])
    assert ok == []
    late = analyze_payment_events(
        [
            event(1, 1, "PaymentCreated"),
            event(2, 2, "PaymentTimedOut"),
            event(3, 3, "PaymentCaptured"),
        ]
    )
    assert codes(late) == {"CAPTURED_AFTER_TIMEOUT"}
    invalid = analyze_payment_events(
        [event(1, 1, "PaymentRefunded"), event(2, 2, "PaymentCaptured")]
    )
    assert codes(invalid) == {"INVALID_PAYMENT_TRANSITION"}
