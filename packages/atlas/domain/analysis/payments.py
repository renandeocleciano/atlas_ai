"""Payment, idempotency and ledger invariants. All arithmetic uses ``Decimal``."""

from __future__ import annotations

import itertools
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal

from atlas.domain.analysis import Observation
from atlas.domain.records import (
    DomainEvent,
    LedgerDirection,
    LedgerEntry,
    PaymentAttempt,
    PaymentStatus,
)

# Account that records money collected from a customer. A capture credits it, a refund debits it.
CUSTOMER_PAYMENTS_ACCOUNT = "customer_payments"


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


def analyze_payment_attempts(attempts: Sequence[PaymentAttempt]) -> list[Observation]:
    """Detect duplicate captures and idempotency mistakes, grouped by order."""
    by_order: dict[str, list[PaymentAttempt]] = defaultdict(list)
    for attempt in attempts:
        by_order[attempt.order_id].append(attempt)

    observations: list[Observation] = []
    for order_id, group in sorted(by_order.items()):
        group.sort(key=lambda a: (a.created_at, a.attempt_number))
        ids = [a.evidence_id for a in group]

        unknown = [
            a
            for a in group
            if a.status is PaymentStatus.UNKNOWN or a.attributes.get("initial_status") == "unknown"
        ]
        if unknown:
            observations.append(
                Observation(
                    code="PAYMENT_OUTCOME_UNKNOWN_TO_CALLER",
                    statement=(
                        f"Order {order_id}: {len(unknown)} attempt(s) ended with an unknown outcome "
                        "on the caller side (no definitive provider response)."
                    ),
                    evidence_ids=[a.evidence_id for a in unknown],
                    details={"order_id": order_id},
                )
            )

        captured = [a for a in group if a.status is PaymentStatus.CAPTURED]
        provider_refs = {a.provider_ref for a in captured if a.provider_ref}
        if len(captured) > 1 and len(provider_refs) > 1:
            amounts = [a.amount for a in captured]
            excess = sum(amounts[1:], Decimal("0"))
            observations.append(
                Observation(
                    code="DUPLICATE_CAPTURE",
                    statement=(
                        f"Order {order_id} was captured {len(captured)} times by the provider "
                        f"under distinct provider references; excess captured amount is "
                        f"{_money(excess)} {captured[0].currency}."
                    ),
                    evidence_ids=[a.evidence_id for a in captured],
                    details={
                        "order_id": order_id,
                        "capture_count": len(captured),
                        "provider_refs": sorted(provider_refs),
                        "excess_amount": _money(excess),
                        "currency": captured[0].currency,
                        "duplicate_payment_ids": [a.payment_id for a in captured[1:]],
                    },
                )
            )

        if len(group) > 1:
            keys = [a.idempotency_key for a in group]
            if any(k is None for k in keys):
                observations.append(
                    Observation(
                        code="IDEMPOTENCY_KEY_MISSING",
                        statement=(
                            f"Order {order_id}: at least one of {len(group)} attempts was sent "
                            "without an idempotency key."
                        ),
                        evidence_ids=ids,
                        details={"order_id": order_id},
                    )
                )
            elif len(set(keys)) > 1:
                observations.append(
                    Observation(
                        code="IDEMPOTENCY_KEY_NOT_REUSED_ON_RETRY",
                        statement=(
                            f"Order {order_id}: {len(group)} attempts used {len(set(keys))} "
                            "different idempotency keys, so the provider could not deduplicate "
                            "the retry."
                        ),
                        evidence_ids=ids,
                        details={"order_id": order_id, "distinct_keys": len(set(keys))},
                    )
                )
            elif len(provider_refs) <= 1:  # Replays share one provider reference.
                observations.append(
                    Observation(
                        code="IDEMPOTENT_RETRY_OK",
                        statement=(
                            f"Order {order_id}: {len(group)} attempts reused one idempotency key "
                            f"and resulted in at most one capture."
                        ),
                        evidence_ids=ids,
                        details={"order_id": order_id},
                    )
                )
    return observations


def analyze_ledger(
    entries: Sequence[LedgerEntry], attempts: Sequence[PaymentAttempt]
) -> list[Observation]:
    """Check double-entry balance per journal, and compare charged totals with order amounts."""
    observations: list[Observation] = []

    journals: dict[str, list[LedgerEntry]] = defaultdict(list)
    for entry in entries:
        journals[entry.journal_id].append(entry)
    for journal_id, lines in sorted(journals.items()):
        debit = sum((e.amount for e in lines if e.direction is LedgerDirection.DEBIT), Decimal(0))
        credit = sum((e.amount for e in lines if e.direction is LedgerDirection.CREDIT), Decimal(0))
        if debit != credit:
            observations.append(
                Observation(
                    code="LEDGER_UNBALANCED_JOURNAL",
                    statement=(
                        f"Journal {journal_id} is unbalanced: debits {_money(debit)} vs "
                        f"credits {_money(credit)}."
                    ),
                    evidence_ids=[e.evidence_id for e in lines],
                    details={"journal_id": journal_id, "difference": _money(debit - credit)},
                )
            )

    # Expected charge per order: the amount of one successful payment for that order.
    expected: dict[str, tuple[Decimal, str]] = {}
    for attempt in attempts:
        expected.setdefault(attempt.order_id, (attempt.amount, attempt.currency))

    charged: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    charged_lines: dict[str, list[str]] = defaultdict(list)
    for entry in entries:
        if entry.account != CUSTOMER_PAYMENTS_ACCOUNT or entry.order_id is None:
            continue
        sign = Decimal(1) if entry.direction is LedgerDirection.CREDIT else Decimal(-1)
        charged[entry.order_id] += sign * entry.amount
        charged_lines[entry.order_id].append(entry.evidence_id)

    for order_id, total in sorted(charged.items()):
        if order_id not in expected:
            continue
        amount, currency = expected[order_id]
        if total > amount:
            observations.append(
                Observation(
                    code="LEDGER_OVERCHARGE",
                    statement=(
                        f"Ledger shows {_money(total)} {currency} collected for order {order_id} "
                        f"whose order amount is {_money(amount)} {currency} "
                        f"(excess {_money(total - amount)})."
                    ),
                    evidence_ids=charged_lines[order_id],
                    details={
                        "order_id": order_id,
                        "collected": _money(total),
                        "expected": _money(amount),
                        "excess": _money(total - amount),
                        "currency": currency,
                    },
                )
            )
        elif total < amount and total >= 0:
            captured = [
                a for a in attempts if a.order_id == order_id and a.status is PaymentStatus.CAPTURED
            ]
            if captured:
                observations.append(
                    Observation(
                        code="LEDGER_MISSING_CAPTURE",
                        statement=(
                            f"Order {order_id} has a captured payment but the ledger records only "
                            f"{_money(total)} {currency} collected."
                        ),
                        evidence_ids=charged_lines[order_id] + [a.evidence_id for a in captured],
                        details={"order_id": order_id, "collected": _money(total)},
                    )
                )
    return observations


# Allowed payment lifecycle, as seen through payment domain events.
_PAYMENT_TRANSITIONS: dict[str, set[str]] = {
    # Direct capture ("charge") goes Created -> Captured without a separate authorisation.
    "PaymentCreated": {"PaymentAuthorized", "PaymentCaptured", "PaymentFailed", "PaymentTimedOut"},
    "PaymentAuthorized": {"PaymentCaptured", "PaymentFailed", "PaymentTimedOut"},
    "PaymentTimedOut": {"PaymentCaptured", "PaymentFailed"},  # Late provider webhook.
    "PaymentCaptured": {"PaymentRefunded"},
    "PaymentFailed": set(),
    "PaymentRefunded": set(),
}


def analyze_payment_events(events: Sequence[DomainEvent]) -> list[Observation]:
    """Validate payment lifecycle transitions in aggregate-version order."""
    observations: list[Observation] = []
    by_payment: dict[str, list[DomainEvent]] = defaultdict(list)
    for event in events:
        if event.aggregate_type == "payment":
            by_payment[event.aggregate_id].append(event)

    for payment_id, group in sorted(by_payment.items()):
        group.sort(key=lambda e: e.aggregate_version)
        for previous, current in itertools.pairwise(group):
            allowed = _PAYMENT_TRANSITIONS.get(previous.event_type, set())
            if current.event_type not in allowed:
                observations.append(
                    Observation(
                        code="INVALID_PAYMENT_TRANSITION",
                        statement=(
                            f"Payment {payment_id}: {previous.event_type} -> {current.event_type} "
                            "is not an allowed lifecycle transition."
                        ),
                        evidence_ids=[previous.evidence_id, current.evidence_id],
                        details={"payment_id": payment_id},
                    )
                )
            elif previous.event_type == "PaymentTimedOut" and current.event_type == (
                "PaymentCaptured"
            ):
                observations.append(
                    Observation(
                        code="CAPTURED_AFTER_TIMEOUT",
                        statement=(
                            f"Payment {payment_id} was recorded as timed out and later confirmed "
                            "as captured by the provider."
                        ),
                        evidence_ids=[previous.evidence_id, current.evidence_id],
                        details={"payment_id": payment_id},
                    )
                )
    return observations
