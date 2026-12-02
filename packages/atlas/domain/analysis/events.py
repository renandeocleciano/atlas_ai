"""Event-ordering analysis.

Ordering is established by **aggregate version**, which the producer assigns under the aggregate's
own consistency boundary. Wall-clock ``event_ts`` values come from different hosts and are not
authoritative; we report where they disagree with version order instead of trusting them.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Any

from atlas.domain.analysis import Observation
from atlas.domain.records import DomainEvent

StateReducer = Callable[[dict[str, Any], DomainEvent], dict[str, Any]]


def _subscription_reducer(state: dict[str, Any], event: DomainEvent) -> dict[str, Any]:
    new = dict(state)
    match event.event_type:
        case "SubscriptionCreated":
            new.update(status="active", period_end=event.payload.get("period_end"))
        case "SubscriptionRenewed":
            # A renewal does not reactivate a subscription that is already scheduled to cancel
            # at a later version; version order makes this unambiguous.
            new.update(period_end=event.payload.get("period_end"))
            if new.get("status") != "cancel_at_period_end":
                new["status"] = "active"
        case "SubscriptionCancelled":
            new["status"] = (
                "cancel_at_period_end"
                if event.payload.get("effective") == "period_end"
                else "cancelled"
            )
        case _:
            pass
    return new


REDUCERS: dict[str, StateReducer] = {"subscription": _subscription_reducer}


def expected_state(events: Sequence[DomainEvent]) -> dict[str, Any]:
    """Fold events in aggregate-version order with the aggregate's reducer."""
    if not events:
        return {}
    reducer = REDUCERS.get(events[0].aggregate_type)
    if reducer is None:
        return {}
    state: dict[str, Any] = {}
    for event in _first_delivery_per_version(events):
        state = reducer(state, event)
    return state


def _first_delivery_per_version(events: Sequence[DomainEvent]) -> list[DomainEvent]:
    """One event per aggregate version, in version order: the copy applied first (redeliveries of
    a version are ignored, as an idempotent consumer would)."""
    first: dict[int, DomainEvent] = {}
    for event in sorted(events, key=lambda e: (e.processed_ts is None, e.processed_ts, e.id)):
        first.setdefault(event.aggregate_version, event)
    return [first[v] for v in sorted(first)]


def analyze_event_ordering(
    events: Sequence[DomainEvent],
    snapshots: Sequence[tuple[str, str, dict[str, Any], str]] = (),
) -> list[Observation]:
    """Find out-of-order processing, version gaps and resulting state divergence.

    ``snapshots`` are ``(aggregate_type, aggregate_id, observed_state, evidence_id)`` tuples taken
    from the consumer's read model.
    """
    observations: list[Observation] = []
    groups: dict[tuple[str, str], list[DomainEvent]] = defaultdict(list)
    for event in events:
        groups[(event.aggregate_type, event.aggregate_id)].append(event)

    for (agg_type, agg_id), all_deliveries in sorted(groups.items()):
        group = _first_delivery_per_version(all_deliveries)
        copies = [e for e in all_deliveries if e not in group]
        if copies:
            observations.append(
                Observation(
                    code="DUPLICATE_DELIVERY",
                    statement=(
                        f"{agg_type} {agg_id}: versions "
                        f"{sorted({e.aggregate_version for e in copies})} were delivered more than "
                        "once (at-least-once delivery); only the first application of each version "
                        "is used for ordering and state."
                    ),
                    evidence_ids=[e.evidence_id for e in copies],
                    details={
                        "aggregate_id": agg_id,
                        "redelivered_versions": sorted({e.aggregate_version for e in copies}),
                    },
                )
            )
        by_version = group
        versions = [e.aggregate_version for e in by_version]

        # Gaps: a version that was never received at all.
        missing = sorted(set(range(versions[0], versions[-1] + 1)) - set(versions))
        if missing:
            observations.append(
                Observation(
                    code="EVENT_VERSION_GAP",
                    statement=(
                        f"{agg_type} {agg_id}: versions {missing} were never received; state "
                        "derived from this stream is incomplete."
                    ),
                    evidence_ids=[e.evidence_id for e in by_version],
                    details={"aggregate_id": agg_id, "missing_versions": missing},
                )
            )

        processed = [e for e in group if e.processed_ts is not None]
        processed.sort(key=lambda e: (e.processed_ts, e.aggregate_version))
        applied_versions = [e.aggregate_version for e in processed]
        if applied_versions != sorted(applied_versions):
            inversions = [
                (a, b)
                for a, b in itertools.pairwise(processed)
                if a.aggregate_version > b.aggregate_version
            ]
            observations.append(
                Observation(
                    code="OUT_OF_ORDER_PROCESSING",
                    statement=(
                        f"{agg_type} {agg_id}: the consumer applied versions in order "
                        f"{applied_versions}, not in version order."
                    ),
                    evidence_ids=sorted({e.evidence_id for pair in inversions for e in pair}),
                    details={"aggregate_id": agg_id, "applied_order": applied_versions},
                )
            )

        ts_order = [e.aggregate_version for e in sorted(group, key=lambda e: e.event_ts)]
        if ts_order != versions:
            observations.append(
                Observation(
                    code="EVENT_TIMESTAMP_DISAGREES_WITH_VERSION",
                    statement=(
                        f"{agg_type} {agg_id}: producer timestamps order the events as "
                        f"{ts_order}, which contradicts version order {versions}; timestamps "
                        "cannot be used to establish ordering here."
                    ),
                    evidence_ids=[e.evidence_id for e in by_version],
                    details={"aggregate_id": agg_id, "timestamp_order": ts_order},
                )
            )

        for snap_type, snap_id, observed, snap_evidence in snapshots:
            if (snap_type, snap_id) != (agg_type, agg_id):
                continue
            want = expected_state(group)
            if not want:
                continue
            diffs = {
                k: {"expected": v, "observed": observed.get(k)}
                for k, v in want.items()
                if observed.get(k) != v
            }
            if diffs:
                observations.append(
                    Observation(
                        code="STATE_DIVERGENCE",
                        statement=(
                            f"{agg_type} {agg_id}: read model state differs from the state "
                            f"implied by version order: {diffs}."
                        ),
                        evidence_ids=[snap_evidence] + [e.evidence_id for e in by_version],
                        details={"aggregate_id": agg_id, "differences": diffs},
                    )
                )
            else:
                observations.append(
                    Observation(
                        code="STATE_CONSISTENT",
                        statement=(
                            f"{agg_type} {agg_id}: read model state matches the state implied by "
                            "version order."
                        ),
                        evidence_ids=[snap_evidence],
                        details={"aggregate_id": agg_id},
                    )
                )
    return observations
