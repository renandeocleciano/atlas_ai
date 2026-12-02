"""Telemetry analysis over structured logs, spans and metrics.

The analysers rely on structured fields (``event``, ``attributes``, span ``status``) rather than
free-text matching on messages. Thresholds are explicit parameters with documented defaults.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from atlas.domain.analysis import Observation
from atlas.domain.records import LogEntry, MetricSample, TraceSpan


@dataclass(frozen=True)
class TelemetryThresholds:
    # A span is a latency spike when it is this many times slower than its operation's median...
    latency_spike_factor: float = 3.0
    # ...and also slower than this absolute floor, so tiny spans don't trigger.
    latency_floor_ms: float = 1000.0
    lock_wait_ms: float = 500.0
    # Retry storm: at least this many retries inside the window.
    retry_storm_count: int = 20
    retry_storm_window_s: float = 120.0
    pool_saturation_ratio: float = 0.95


_TIMEOUT_EVENTS = {"provider.timeout", "http.client.timeout", "db.statement_timeout"}


def analyze_logs(
    logs: Sequence[LogEntry], t: TelemetryThresholds | None = None
) -> list[Observation]:
    t = t or TelemetryThresholds()
    observations: list[Observation] = []

    timeouts = [
        log
        for log in logs
        if log.event in _TIMEOUT_EVENTS or log.attributes.get("error_type") == "timeout"
    ]
    by_peer: dict[str, list[LogEntry]] = defaultdict(list)
    for log in timeouts:
        by_peer[str(log.attributes.get("peer", log.service))].append(log)
    for peer, group in sorted(by_peer.items()):
        observations.append(
            Observation(
                code="TIMEOUT_OBSERVED",
                statement=f"{len(group)} timeout(s) observed calling {peer}.",
                evidence_ids=[log.evidence_id for log in group],
                details={"peer": peer, "count": len(group)},
            )
        )

    retries = [log for log in logs if int(log.attributes.get("retry_attempt", 0) or 0) > 0]
    by_correlation: dict[str, list[LogEntry]] = defaultdict(list)
    for log in retries:
        by_correlation[log.correlation_id or log.id].append(log)

    timeout_correlations = {log.correlation_id for log in timeouts if log.correlation_id}
    for correlation_id, group in sorted(by_correlation.items()):
        if correlation_id in timeout_correlations:
            keys = {
                log.attributes["idempotency_key"]
                for log in logs
                if log.correlation_id == correlation_id and "idempotency_key" in log.attributes
            }
            changed = len(keys) > 1
            statement = f"Request {correlation_id} was retried after a timeout" + (
                " with a different idempotency key." if changed else "."
            )
            related = [
                log.evidence_id
                for log in logs
                if log.correlation_id == correlation_id
                and (log in group or log in timeouts or "idempotency_key" in log.attributes)
            ]
            observations.append(
                Observation(
                    code=(
                        "RETRY_AFTER_TIMEOUT_WITH_NEW_IDEMPOTENCY_KEY"
                        if changed
                        else "RETRY_AFTER_TIMEOUT"
                    ),
                    statement=statement,
                    evidence_ids=related,
                    details={"correlation_id": correlation_id, "distinct_keys": len(keys)},
                )
            )

    # Retry storm: sliding window over all retry log lines.
    retry_times = sorted((log.ts, log) for log in retries)
    best: list[LogEntry] = []
    start = 0
    for end in range(len(retry_times)):
        while (
            retry_times[end][0] - retry_times[start][0]
        ).total_seconds() > t.retry_storm_window_s:
            start += 1
        window = [entry for _, entry in retry_times[start : end + 1]]
        if len(window) > len(best):
            best = window
    if len(best) >= t.retry_storm_count:
        observations.append(
            Observation(
                code="RETRY_STORM",
                statement=(
                    f"{len(best)} retries within {t.retry_storm_window_s:.0f}s "
                    f"(threshold {t.retry_storm_count})."
                ),
                evidence_ids=[log.evidence_id for log in best[:10]],
                details={"retries_in_window": len(best)},
            )
        )

    lock_timeouts = [log for log in logs if log.event in {"db.lock_timeout", "db.deadlock"}]
    if lock_timeouts:
        observations.append(
            Observation(
                code="DB_LOCK_ERRORS",
                statement=f"{len(lock_timeouts)} database lock timeout/deadlock error(s) logged.",
                evidence_ids=[log.evidence_id for log in lock_timeouts[:10]],
                details={"count": len(lock_timeouts)},
            )
        )
    return observations


def analyze_spans(
    spans: Sequence[TraceSpan], t: TelemetryThresholds | None = None
) -> list[Observation]:
    t = t or TelemetryThresholds()
    observations: list[Observation] = []

    by_op: dict[str, list[TraceSpan]] = defaultdict(list)
    for span in spans:
        by_op[f"{span.service}:{span.operation}"].append(span)
    for op, group in sorted(by_op.items()):
        median = statistics.median(s.duration_ms for s in group)
        slow = [
            s
            for s in group
            if s.duration_ms >= max(median * t.latency_spike_factor, t.latency_floor_ms)
        ]
        if slow:
            observations.append(
                Observation(
                    code="LATENCY_SPIKE",
                    statement=(
                        f"{len(slow)}/{len(group)} '{op}' spans took at least "
                        f"{t.latency_spike_factor:g}x the median ({median:.0f} ms); slowest "
                        f"{max(s.duration_ms for s in slow):.0f} ms."
                    ),
                    evidence_ids=[s.evidence_id for s in slow[:10]],
                    details={"operation": op, "median_ms": median, "slow_count": len(slow)},
                )
            )
        timed_out = [s for s in group if s.status == "timeout"]
        if timed_out:
            observations.append(
                Observation(
                    code="SPAN_TIMEOUT",
                    statement=f"{len(timed_out)} '{op}' span(s) ended in timeout.",
                    evidence_ids=[s.evidence_id for s in timed_out[:10]],
                    details={"operation": op},
                )
            )

    lock_waits = [
        s for s in spans if float(s.attributes.get("db.lock_wait_ms", 0) or 0) >= t.lock_wait_ms
    ]
    if lock_waits:
        tables = sorted({str(s.attributes.get("db.table", "?")) for s in lock_waits})
        observations.append(
            Observation(
                code="LOCK_WAIT",
                statement=(
                    f"{len(lock_waits)} database span(s) waited at least {t.lock_wait_ms:.0f} ms "
                    f"for locks on {', '.join(tables)}."
                ),
                evidence_ids=[s.evidence_id for s in lock_waits[:10]],
                details={"tables": tables, "count": len(lock_waits)},
            )
        )
    return observations


def analyze_metrics(
    samples: Sequence[MetricSample], t: TelemetryThresholds | None = None
) -> list[Observation]:
    t = t or TelemetryThresholds()
    observations: list[Observation] = []
    by_metric: dict[str, list[MetricSample]] = defaultdict(list)
    for sample in samples:
        by_metric[sample.metric].append(sample)

    in_use = sorted(by_metric.get("db.pool.in_use", []), key=lambda s: s.ts)
    size = {s.ts: s.value for s in by_metric.get("db.pool.size", [])}
    saturated = [
        s for s in in_use if size.get(s.ts) and s.value / size[s.ts] >= t.pool_saturation_ratio
    ]
    if saturated:
        observations.append(
            Observation(
                code="CONNECTION_POOL_SATURATED",
                statement=(
                    f"Database connection pool at >= {t.pool_saturation_ratio:.0%} utilisation in "
                    f"{len(saturated)} sample(s)."
                ),
                evidence_ids=[s.evidence_id for s in saturated[:10]],
                details={"samples": len(saturated)},
            )
        )

    waiting = sorted(by_metric.get("db.locks.waiting", []), key=lambda s: s.ts)
    if len(waiting) >= 3:
        baseline = statistics.median(s.value for s in waiting[: max(3, len(waiting) // 4)])
        peaks = [s for s in waiting if s.value >= max(5.0, baseline * 5)]
        if peaks:
            observations.append(
                Observation(
                    code="LOCK_CONTENTION",
                    statement=(
                        f"Sessions waiting on locks peaked at {max(s.value for s in peaks):.0f} "
                        f"(baseline {baseline:.0f})."
                    ),
                    evidence_ids=[s.evidence_id for s in peaks[:10]],
                    details={"baseline": baseline, "peak": max(s.value for s in peaks)},
                )
            )
    return observations


@dataclass(frozen=True)
class TimelineItem:
    ts: datetime
    description: str
    evidence_id: str
    source: str


def build_timeline(
    logs: Sequence[LogEntry], spans: Sequence[TraceSpan], limit: int = 30
) -> list[TimelineItem]:
    """Reconstruct a timeline from notable log lines and non-ok spans, ordered by time."""
    items = [
        TimelineItem(log.ts, f"[{log.service}] {log.event}: {log.message}", log.evidence_id, "log")
        for log in logs
        if log.level in {"WARN", "WARNING", "ERROR", "CRITICAL"}
        or log.attributes.get("timeline") is True
    ]
    items += [
        TimelineItem(
            s.start_ts,
            f"[{s.service}] span {s.operation} {s.status} after {s.duration_ms:.0f} ms",
            s.evidence_id,
            "span",
        )
        for s in spans
        if s.status != "ok"
    ]
    items.sort(key=lambda i: i.ts)
    if len(items) <= limit:
        return items
    # Keep the start and the end of a long incident; the middle is usually repetition.
    head = limit // 2
    return items[:head] + items[-(limit - head) :]
