from __future__ import annotations

from datetime import UTC, datetime, timedelta

from atlas.domain.analysis.events import analyze_event_ordering, expected_state
from atlas.domain.analysis.telemetry import (
    TelemetryThresholds,
    analyze_logs,
    analyze_metrics,
    analyze_spans,
    build_timeline,
)
from atlas.domain.records import DomainEvent, LogEntry, MetricSample, TraceSpan

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def sub_event(
    version: int, kind: str, event_s: float, processed_s: float, **payload: object
) -> DomainEvent:
    return DomainEvent(
        id=f"e{version}",
        event_id=f"evt{version}",
        aggregate_type="subscription",
        aggregate_id="s1",
        aggregate_version=version,
        event_type=kind,
        event_ts=T0 + timedelta(seconds=event_s),
        processed_ts=T0 + timedelta(seconds=processed_s),
        payload=payload,
    )


def test_expected_state_follows_version_not_arrival() -> None:
    events = [
        sub_event(3, "SubscriptionCancelled", 1, 5, effective="period_end"),
        sub_event(1, "SubscriptionCreated", 0, 0),
        sub_event(2, "SubscriptionRenewed", 2, 9),
    ]
    assert expected_state(events)["status"] == "cancel_at_period_end"


def test_out_of_order_processing_and_state_divergence() -> None:
    events = [
        sub_event(1, "SubscriptionCreated", 0, 0),
        sub_event(2, "SubscriptionRenewed", 2, 9),
        sub_event(3, "SubscriptionCancelled", 1, 5, effective="period_end"),
    ]
    obs = analyze_event_ordering(
        events, [("subscription", "s1", {"status": "active"}, "snapshot:x")]
    )
    codes = {o.code for o in obs}
    assert {
        "OUT_OF_ORDER_PROCESSING",
        "STATE_DIVERGENCE",
        "EVENT_TIMESTAMP_DISAGREES_WITH_VERSION",
    } <= codes
    divergence = next(o for o in obs if o.code == "STATE_DIVERGENCE")
    assert divergence.details["differences"]["status"] == {
        "expected": "cancel_at_period_end",
        "observed": "active",
    }


def test_buffered_consumer_is_consistent_even_with_skewed_timestamps() -> None:
    events = [
        sub_event(1, "SubscriptionCreated", 0, 0),
        sub_event(2, "SubscriptionRenewed", 2, 12),
        sub_event(3, "SubscriptionCancelled", 1, 12.1, effective="period_end"),
    ]
    obs = analyze_event_ordering(
        events, [("subscription", "s1", {"status": "cancel_at_period_end"}, "snapshot:x")]
    )
    codes = {o.code for o in obs}
    assert "OUT_OF_ORDER_PROCESSING" not in codes
    assert "STATE_CONSISTENT" in codes
    # Timestamps still disagree with versions; the analyser reports it instead of trusting them.
    assert "EVENT_TIMESTAMP_DISAGREES_WITH_VERSION" in codes


def test_version_gap() -> None:
    obs = analyze_event_ordering(
        [sub_event(1, "SubscriptionCreated", 0, 0), sub_event(3, "SubscriptionCancelled", 1, 1)]
    )
    gap = next(o for o in obs if o.code == "EVENT_VERSION_GAP")
    assert gap.details["missing_versions"] == [2]


def log(
    n: int, event: str, level: str = "INFO", corr: str = "c1", seconds: float = 0, **attrs: object
) -> LogEntry:
    return LogEntry(
        id=f"l{n}",
        ts=T0 + timedelta(seconds=seconds),
        service="svc",
        level=level,
        event=event,
        message=event,
        correlation_id=corr,
        attributes=attrs,
    )


def test_retry_after_timeout_with_new_key() -> None:
    logs = [
        log(1, "payment.request_sent", idempotency_key="k1"),
        log(
            2, "provider.timeout", "ERROR", error_type="timeout", peer="acme", idempotency_key="k1"
        ),
        log(3, "payment.retry_scheduled", "WARN", retry_attempt=1, idempotency_key="k2"),
    ]
    codes = {o.code for o in analyze_logs(logs)}
    assert "TIMEOUT_OBSERVED" in codes
    assert "RETRY_AFTER_TIMEOUT_WITH_NEW_IDEMPOTENCY_KEY" in codes


def test_retry_storm_threshold_and_window() -> None:
    t = TelemetryThresholds(retry_storm_count=5, retry_storm_window_s=10)
    sparse = [log(i, "retry", corr=f"c{i}", seconds=i * 20, retry_attempt=1) for i in range(6)]
    assert "RETRY_STORM" not in {o.code for o in analyze_logs(sparse, t)}
    dense = [log(i, "retry", corr=f"c{i}", seconds=i, retry_attempt=1) for i in range(6)]
    assert "RETRY_STORM" in {o.code for o in analyze_logs(dense, t)}


def span(n: int, duration: float, status: str = "ok", **attrs: object) -> TraceSpan:
    return TraceSpan(
        id=f"s{n}",
        trace_id="t",
        span_id=f"s{n}",
        service="db",
        operation="UPDATE",
        start_ts=T0 + timedelta(seconds=n),
        duration_ms=duration,
        status=status,
        attributes=attrs,
    )


def test_latency_spike_needs_relative_and_absolute_threshold() -> None:
    spans = [span(i, 10) for i in range(10)] + [span(99, 25)]
    assert "LATENCY_SPIKE" not in {o.code for o in analyze_spans(spans)}  # 2.5x and < 1 s
    spans.append(span(100, 4000, **{"db.lock_wait_ms": 3900, "db.table": "inventory_items"}))
    codes = {o.code for o in analyze_spans(spans)}
    assert {"LATENCY_SPIKE", "LOCK_WAIT"} <= codes


def test_pool_saturation_and_lock_contention() -> None:
    samples = []
    for i in range(12):
        ts = T0 + timedelta(seconds=15 * i)
        samples.append(
            MetricSample(id=f"u{i}", metric="db.pool.in_use", ts=ts, value=50 if i > 8 else 10)
        )
        samples.append(MetricSample(id=f"z{i}", metric="db.pool.size", ts=ts, value=50))
        samples.append(
            MetricSample(id=f"w{i}", metric="db.locks.waiting", ts=ts, value=40 if i > 8 else 1)
        )
    codes = {o.code for o in analyze_metrics(samples)}
    assert {"CONNECTION_POOL_SATURATED", "LOCK_CONTENTION"} <= codes


def test_timeline_is_sorted_and_bounded() -> None:
    logs = [log(i, "x", "ERROR", seconds=100 - i) for i in range(50)]
    items = build_timeline(logs, [], limit=10)
    assert len(items) == 10
    assert [i.ts for i in items] == sorted(i.ts for i in items)


def test_redelivered_event_is_not_reported_as_out_of_order() -> None:
    """At-least-once delivery: version 2 is delivered again after version 3. An idempotent consumer
    ignores the copy, so this is a duplicate delivery, not out-of-order processing."""
    redelivered = sub_event(2, "SubscriptionRenewed", 2, 20).model_copy(update={"id": "e2-copy"})
    events = [
        sub_event(1, "SubscriptionCreated", 0, 0),
        sub_event(2, "SubscriptionRenewed", 2, 3),
        sub_event(3, "SubscriptionCancelled", 4, 5, effective="period_end"),
        redelivered,
    ]
    obs = analyze_event_ordering(
        events, [("subscription", "s1", {"status": "cancel_at_period_end"}, "snapshot:x")]
    )
    codes = {o.code for o in obs}
    assert "OUT_OF_ORDER_PROCESSING" not in codes
    assert "STATE_DIVERGENCE" not in codes
    duplicate = next(o for o in obs if o.code == "DUPLICATE_DELIVERY")
    assert duplicate.details["redelivered_versions"] == [2]
    assert "event:e2-copy" in duplicate.evidence_ids
