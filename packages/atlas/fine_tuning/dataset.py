"""Synthetic incident-classification dataset with provenance and leakage controls.

Design
------
* **Template families.** Each category has several *families*: independently written ways of
  describing that kind of incident (different reporters, vocabulary and structure). Examples are
  produced by filling a family's slots with sampled values.
* **Group split.** Families, not examples, are assigned to train / valid / test. Test examples are
  phrased in ways the model never saw in training, so the score measures generalisation rather than
  template memorisation. (A random example-level split leaks templates and inflates scores.)
* **Difficulty kinds.** ``clean``, ``ambiguous`` (signals of two categories; the label follows the
  stronger evidence and the expected output lists the uncertainty), ``misleading`` (a salient
  keyword from another category that the evidence contradicts), ``partial`` (too little information;
  ``needs_more_evidence`` is true) and ``ood`` (out of scope: ``UNKNOWN``).
* **Leakage checks** (in :mod:`atlas.fine_tuning.validate`): exact and near-duplicate text across
  splits, and similarity to the investigation scenarios used elsewhere in evaluation.
* **Provenance.** Every example records generator version, seed, family, template and kind.

Everything is deterministic for a given seed.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from atlas.domain.classification import IncidentClassification
from atlas.domain.incidents import IncidentCategory, Severity

GENERATOR_VERSION = "ft-dataset-gen-1"
DATASET_VERSION = "incident-classification-v1"
DEFAULT_SEED = 20261202
EXAMPLES_PER_FAMILY = 28

C = IncidentCategory

PROVIDERS = ["AcmePay", "the card processor", "the PSP", "our payment gateway vendor"]
SERVICES = ["payments-api", "checkout-web", "billing-scheduler", "orders-service", "wallet-api"]
TIMES = ["02:10", "09:45", "11:30", "14:05", "16:20", "19:55", "23:40"]
SKUS = ["SKU-PS5-BUNDLE", "SKU-SNEAKER-LTD", "SKU-TV-65", "SKU-GIFTCARD-50", "SKU-HEADPHONES"]
TABLES = ["inventory_items", "orders", "carts", "coupon_redemptions", "seat_holds"]
AGGREGATES = ["subscription", "account", "order", "membership"]
AMOUNTS = ["19.90", "49.00", "129.90", "249.00", "12.50", "89.99"]


@dataclass(frozen=True)
class Family:
    id: str
    category: IncidentCategory
    subsystem: str
    title: str
    body: str
    explanation: str


# Families per category. Slots: {provider} {service} {time} {sku} {table} {agg} {amount} {n} {p99}
# {pct} {minutes}. Phrasing varies deliberately in vocabulary and structure between families.
FAMILIES: list[Family] = [
    # ------------------------------------------------------------------ DUPLICATE_CAPTURE
    Family(
        "dup-1",
        C.DUPLICATE_CAPTURE,
        "payments-retry",
        "Customers charged twice for one order",
        "Support has {n} tickets from shoppers who see two identical card charges of {amount} for a single order after {time} UTC. Our payment records show two captured attempts per affected order with different provider references.",
        "Multiple captures with distinct provider references for one order indicate a duplicate capture.",
    ),
    Family(
        "dup-2",
        C.DUPLICATE_CAPTURE,
        "payments-retry",
        "Double debit after checkout retry",
        "Since the {service} release this morning, retries after {provider} timeouts are sent with a freshly generated idempotency key. Finance found {n} orders where the customer was debited {amount} twice.",
        "Retries with a new idempotency key create a second charge at the provider.",
    ),
    Family(
        "dup-3",
        C.DUPLICATE_CAPTURE,
        "payments-webhooks",
        "Second capture recorded via webhook",
        "Reconciliation flagged {n} orders with two capture events. In each case the synchronous call timed out, the client retried, and later a payment.captured webhook arrived for both the original and the retry.",
        "Two independent captures for the same order are a duplicate capture.",
    ),
    Family(
        "dup-4",
        C.DUPLICATE_CAPTURE,
        "payments-retry",
        "Chargeback spike: 'billed 2x'",
        "Dispute volume jumped: {n} chargebacks citing 'billed 2x' for purchases between {time} and the end of the day. Card statements show two settled transactions of {amount} each.",
        "Settled duplicate transactions point to duplicate captures rather than authorisation holds.",
    ),
    Family(
        "dup-5",
        C.DUPLICATE_CAPTURE,
        "payments-client",
        "Duplicate payment intents created",
        "The mobile client double-submits the pay button on slow networks. {service} creates two payment intents without deduplication and both get captured; {n} customers affected so far.",
        "Two captured intents for one purchase are a duplicate capture.",
    ),
    # ------------------------------------------------------------------ PAYMENT_TIMEOUT
    Family(
        "pto-1",
        C.PAYMENT_TIMEOUT,
        "payments-client",
        "Payment requests timing out",
        "Between {time} and {minutes} minutes later, {pct}% of charge requests from {service} hit the 30s client timeout. Orders are left in pending_confirmation; no duplicate charges reported.",
        "Client-side timeouts leave payment outcomes unknown; no evidence of duplicates.",
    ),
    Family(
        "pto-2",
        C.PAYMENT_TIMEOUT,
        "payments-client",
        "Checkout spinner never completes",
        "Users report the checkout spinner hanging at the payment step. Traces show the charge span ending in timeout after 30s; retries reuse the same idempotency key and eventually succeed.",
        "Timeouts with idempotent retries delay payments but do not duplicate them.",
    ),
    Family(
        "pto-3",
        C.PAYMENT_TIMEOUT,
        "payments-client",
        "Pending payments piling up",
        "The pending_confirmation queue grew to {n} payments because charge calls are timing out on our side. Webhooks are settling them slowly; customers are not charged twice.",
        "Payments stuck pending after client timeouts: the outcome is unknown until confirmed.",
    ),
    Family(
        "pto-4",
        C.PAYMENT_TIMEOUT,
        "payments-client",
        "Timeout budget too small after config change",
        "A config change lowered the HTTP client timeout for charges from 30s to 3s at {time}. Many requests that would have succeeded now time out and are retried with the same key.",
        "An overly short client timeout causes payment timeouts.",
    ),
    Family(
        "pto-5",
        C.PAYMENT_TIMEOUT,
        "payments-client",
        "Slow card authorisations, outcome unclear",
        "From {time} a share of card authorisations from {service} did not get a response before our deadline. Customers saw 'payment processing' for minutes; follow-up status checks found each order charged exactly once.",
        "Requests exceeding the client deadline: payment outcome unknown, no duplicate charges.",
    ),
    # ------------------------------------------------------------------ LEDGER_MISMATCH
    Family(
        "led-1",
        C.LEDGER_MISMATCH,
        "ledger",
        "Ledger does not match provider settlement",
        "The nightly reconciliation shows our ledger is {amount} short against the {provider} settlement file across {n} orders. Payment records look correct.",
        "A discrepancy between the internal ledger and provider settlement is a ledger mismatch.",
    ),
    Family(
        "led-2",
        C.LEDGER_MISMATCH,
        "ledger",
        "Unbalanced journal entries",
        "Accounting found {n} journals where debits and credits differ after the ledger-writer deploy at {time}. Card charges themselves were processed once.",
        "Journals that do not balance are a ledger integrity problem.",
    ),
    Family(
        "led-3",
        C.LEDGER_MISMATCH,
        "ledger",
        "Refund recorded twice in the books",
        "A redelivered refund webhook was booked twice: the ledger shows two refund journals for {n} orders, but the provider only moved money once.",
        "Duplicated bookings without duplicated money movement are a ledger mismatch.",
    ),
    Family(
        "led-4",
        C.LEDGER_MISMATCH,
        "ledger",
        "Missing capture journals",
        "{n} captured payments have no corresponding credit in customer_payments. Revenue reports for the day are understated by roughly {amount} per order.",
        "Captures without ledger entries are a ledger mismatch.",
    ),
    Family(
        "led-5",
        C.LEDGER_MISMATCH,
        "ledger",
        "Currency rounding drift in ledger",
        "After switching to minor units in the {service}, ledger totals drift by a cent on {pct}% of journals compared to the payment amounts.",
        "Rounding differences between payments and ledger are a ledger mismatch.",
    ),
    # ------------------------------------------------------------------ EVENT_ORDERING_FAILURE
    Family(
        "evo-1",
        C.EVENT_ORDERING_FAILURE,
        "event-consumer",
        "Cancelled {agg} still shows active",
        "A customer cancelled their {agg} at {time}, but the account page still shows it as active. Around the same time the consumer group rebalanced and the renewal event was applied after the cancellation.",
        "An older event applied after a newer one overwrote state: an event ordering failure.",
    ),
    Family(
        "evo-2",
        C.EVENT_ORDERING_FAILURE,
        "event-consumer",
        "Read model out of sync with event stream",
        "Rebuilding {n} {agg} projections from the event log gives a different state than the live read model. The consumer runs with gap_policy=apply and saw version 5 before version 4.",
        "Applying versions out of order makes the projection diverge from the stream.",
    ),
    Family(
        "evo-3",
        C.EVENT_ORDERING_FAILURE,
        "event-consumer",
        "Status flip-flops after deploy",
        "Since moving the {agg} producer to a second service, statuses occasionally revert to an earlier value. Event timestamps from the two producers disagree with aggregate versions.",
        "Producer clock skew and out-of-order application cause stale state.",
    ),
    Family(
        "evo-4",
        C.EVENT_ORDERING_FAILURE,
        "event-consumer",
        "Late event overwrote newer state",
        "Audit shows an address update from {time} overwrote a later change for {n} {agg}s. The consumer uses last-write-wins and processed the older event last.",
        "Last-write-wins on out-of-order delivery causes lost updates.",
    ),
    Family(
        "evo-5",
        C.EVENT_ORDERING_FAILURE,
        "event-consumer",
        "Billing renewed a cancelled plan",
        "Billing charged {n} customers a renewal even though they had cancelled. The billing read model never reflected the cancellation because a renewal event with a lower version arrived after it.",
        "Renewal on a cancelled plan due to out-of-order event application.",
    ),
    # ------------------------------------------------------------------ DATABASE_CONTENTION
    Family(
        "dbc-1",
        C.DATABASE_CONTENTION,
        "orders-db",
        "Checkout slow during sale; DB CPU fine",
        "During the {time} flash sale checkout requests took 10+ seconds and some returned 503. Database CPU stayed moderate but lock waits on {table} climbed and the connection pool hit 100%.",
        "Lock waits on a hot row with moderate CPU indicate database contention.",
    ),
    Family(
        "dbc-2",
        C.DATABASE_CONTENTION,
        "orders-db",
        "lock_timeout errors on reservations",
        "{service} logs show lock_timeout errors updating {table} for {sku}. All reservations for that SKU queue on the same row; p99 latency is {p99}s.",
        "Row-lock contention on a single hot row.",
    ),
    Family(
        "dbc-3",
        C.DATABASE_CONTENTION,
        "orders-db",
        "Connection pool exhausted",
        "The pool for {service} is saturated at {time}: sessions are idle in transaction waiting on row locks in {table}. Throughput collapsed although query plans did not change.",
        "Sessions blocked on locks exhaust the pool: database contention.",
    ),
    Family(
        "dbc-4",
        C.DATABASE_CONTENTION,
        "orders-db",
        "Deadlocks on coupon redemption",
        "We see a burst of deadlock detected errors on {table} since {time}; two code paths update rows in opposite order. Error rate {pct}%.",
        "Deadlocks between transactions are a form of database contention.",
    ),
    Family(
        "dbc-5",
        C.DATABASE_CONTENTION,
        "orders-db",
        "Hot SKU serialises purchases",
        "Launch of {sku}: every purchase updates one stock row, so writes are serialised behind row locks. Other products are unaffected.",
        "A single contended row serialises writes.",
    ),
    # ------------------------------------------------------------------ EXTERNAL_PROVIDER_FAILURE
    Family(
        "ext-1",
        C.EXTERNAL_PROVIDER_FAILURE,
        "provider-integration",
        "{provider} returning 5xx",
        "{provider} started returning HTTP 502/503 for {pct}% of charge requests at {time}. Their status page acknowledges degraded performance. Our services are healthy.",
        "Errors originate at the external provider.",
    ),
    Family(
        "ext-2",
        C.EXTERNAL_PROVIDER_FAILURE,
        "provider-integration",
        "DNS failures to provider endpoint",
        "Connections to {provider} fail fast with dns_error / NXDOMAIN from {time} for about {minutes} minutes. No requests reached the provider, so nothing was charged.",
        "Resolution failures for the provider endpoint are an external dependency failure.",
    ),
    Family(
        "ext-3",
        C.EXTERNAL_PROVIDER_FAILURE,
        "provider-integration",
        "Provider latency spike",
        "{provider} p99 response time went from 2s to {p99}s at {time}; our own CPU and DB metrics are flat. Retries reused idempotency keys and no duplicates were found.",
        "Latency originating at the provider with no internal cause.",
    ),
    Family(
        "ext-4",
        C.EXTERNAL_PROVIDER_FAILURE,
        "provider-integration",
        "Expired certificate at payment vendor",
        "TLS handshakes to {provider} fail with certificate expired since {time}. All payment attempts are rejected before reaching their API.",
        "The failure is in the provider's infrastructure.",
    ),
    Family(
        "ext-5",
        C.EXTERNAL_PROVIDER_FAILURE,
        "provider-integration",
        "Provider rate limiting",
        "{provider} returns 429 Too Many Requests for {pct}% of calls although our traffic is normal; their account manager confirmed a misconfigured quota.",
        "Provider-side rate limiting is an external failure.",
    ),
    # ------------------------------------------------------------------ RETRY_STORM
    Family(
        "rst-1",
        C.RETRY_STORM,
        "client-retries",
        "Retries multiplying load",
        "After a brief blip at {time}, request volume to {service} tripled: clients retry immediately without backoff and every retry fails again, keeping the system saturated.",
        "Immediate retries without backoff amplify load: a retry storm.",
    ),
    Family(
        "rst-2",
        C.RETRY_STORM,
        "client-retries",
        "Thundering herd after recovery",
        "When {service} came back up, all {n} queued workers retried at the same instant and knocked it over again. This repeated three times.",
        "Synchronised retries cause a thundering herd.",
    ),
    Family(
        "rst-3",
        C.RETRY_STORM,
        "client-retries",
        "Retry count explosion in logs",
        "Logs show over {n} retry_scheduled events per minute for {service}, almost all with retry_attempt>=2. Upstream error rate is only {pct}%.",
        "Retry volume far exceeding the error rate indicates amplification.",
    ),
    Family(
        "rst-4",
        C.RETRY_STORM,
        "client-retries",
        "Nested retries across layers",
        "Gateway, SDK and job runner each retry 3 times, so one failing call becomes 27 requests. Since {time} downstream traffic is {pct}x normal.",
        "Multiplicative retries across layers create a retry storm.",
    ),
    Family(
        "rst-5",
        C.RETRY_STORM,
        "client-retries",
        "Queue redelivery loop",
        "A poison message in the {service} queue is redelivered immediately on every failure; consumers spend {pct}% of their time on it and backlog grows.",
        "Unbounded redelivery is a retry storm.",
    ),
    # ------------------------------------------------------------------ UNKNOWN (out of scope)
    Family(
        "unk-1",
        C.UNKNOWN,
        "unknown",
        "Copy error on the {service} confirmation page",
        "Marketing noticed a typo in the order confirmation text shown by {service} since the {time} deploy. Purchases complete normally; {n} customers mentioned it in feedback.",
        "Cosmetic content issue, not an operational incident covered by these categories.",
    ),
    Family(
        "unk-2",
        C.UNKNOWN,
        "unknown",
        "Log retention host at {pct}% disk",
        "The central log retention host is at {pct}% disk usage after the cleanup job failed at {time}. Application services are unaffected.",
        "Infrastructure housekeeping outside the payment-platform categories.",
    ),
    Family(
        "unk-3",
        C.UNKNOWN,
        "unknown",
        "Feature request: {agg} report by country",
        "The finance team asks for a weekly report of {agg} changes per country, refreshed every {minutes} minutes if possible. No outage involved.",
        "A feature request, not an incident.",
    ),
    Family(
        "unk-4",
        C.UNKNOWN,
        "unknown",
        "Internal admin SSO redirect loop",
        "Since {time}, {n} staff members are stuck in a login redirect loop on the internal admin console. Customer-facing systems including {service} are fine.",
        "Internal tooling issue outside these categories.",
    ),
    Family(
        "unk-5",
        C.UNKNOWN,
        "unknown",
        "Untranslated labels in de-DE checkout",
        "{n} labels on the {service} checkout page render raw translation keys for German-speaking users since {time}. Payments succeed.",
        "Localisation bug, not covered by these categories.",
    ),
]

# Fragments injected to make ambiguous / misleading / partial variants.
MISLEADING = {
    C.DUPLICATE_CAPTURE: "Some customers asked whether they were charged twice, but every payment shows a single capture.",
    C.DATABASE_CONTENTION: "The database was mentioned in the incident channel, but its lock and pool metrics were normal.",
    C.EXTERNAL_PROVIDER_FAILURE: "Someone suspected {provider}, but their status page and response times were normal.",
    C.RETRY_STORM: "Retries were configured, but retry volume stayed at baseline.",
    C.EVENT_ORDERING_FAILURE: "A consumer rebalance happened the same day, but no events were applied out of order.",
}
AMBIGUOUS_SECOND_SIGNAL = {
    C.DUPLICATE_CAPTURE: "Provider latency was also elevated during the same window.",
    C.PAYMENT_TIMEOUT: "A few reconciliation differences are still being investigated.",
    C.DATABASE_CONTENTION: "Retry counts also went up while lock waits were high.",
    C.RETRY_STORM: "Lock waits on the database also increased.",
    C.EXTERNAL_PROVIDER_FAILURE: "Our client timeout was also recently lowered.",
    C.LEDGER_MISMATCH: "A handful of duplicate charges are being checked separately.",
    C.EVENT_ORDERING_FAILURE: "The consumer also restarted twice.",
}
PARTIAL_SUFFIXES = [
    "Details to follow.",
    "No further information yet.",
    "On-call for {service} is looking.",
]
SPLIT_OF_FAMILY_INDEX = {1: "train", 2: "train", 3: "train", 4: "valid", 5: "test"}

_SEVERITY_BY_CATEGORY = {
    C.DUPLICATE_CAPTURE: Severity.SEV1,
    C.LEDGER_MISMATCH: Severity.SEV2,
    C.EVENT_ORDERING_FAILURE: Severity.SEV2,
    C.DATABASE_CONTENTION: Severity.SEV2,
    C.RETRY_STORM: Severity.SEV2,
    C.EXTERNAL_PROVIDER_FAILURE: Severity.SEV2,
    C.PAYMENT_TIMEOUT: Severity.SEV3,
    C.UNKNOWN: Severity.SEV4,
}


@dataclass
class Example:
    id: str
    split: str
    text: str
    label: IncidentClassification
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "split": self.split,
            "text": self.text,
            "label": self.label.model_dump(mode="json"),
            "provenance": self.provenance,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Example:
        return cls(
            id=data["id"],
            split=data["split"],
            text=data["text"],
            label=IncidentClassification.model_validate(data["label"]),
            provenance=data.get("provenance", {}),
        )


def _fill(template: str, slots: dict[str, str]) -> str:
    return template.format(**slots)


def _slots(rng: random.Random) -> dict[str, str]:
    return {
        "provider": rng.choice(PROVIDERS),
        "service": rng.choice(SERVICES),
        "time": rng.choice(TIMES),
        "sku": rng.choice(SKUS),
        "table": rng.choice(TABLES),
        "agg": rng.choice(AGGREGATES),
        "amount": rng.choice(AMOUNTS),
        "n": str(rng.choice([3, 4, 7, 12, 18, 31, 54, 120])),
        "p99": str(rng.choice([8, 11, 14, 22, 35])),
        "pct": str(rng.choice([2, 5, 9, 15, 30, 60])),
        "minutes": str(rng.choice([6, 12, 25, 40])),
    }


def _example(family: Family, index: int, rng: random.Random, seed: int) -> Example:
    split = SPLIT_OF_FAMILY_INDEX[int(family.id.rsplit("-", 1)[1])]
    slots = _slots(rng)
    title = _fill(family.title, slots)
    body = _fill(family.body, slots)
    kind = "clean"
    uncertainty: list[str] = []
    needs_more = False
    category = family.category
    severity = _SEVERITY_BY_CATEGORY[category]
    explanation = family.explanation
    roll = rng.random()
    if category is not C.UNKNOWN and roll < 0.18 and category in AMBIGUOUS_SECOND_SIGNAL:
        kind = "ambiguous"
        body = f"{body} {AMBIGUOUS_SECOND_SIGNAL[category]}"
        uncertainty = ["secondary signal present; primary evidence decides the category"]
    elif category is not C.UNKNOWN and roll < 0.34:
        decoys = [c for c in MISLEADING if c is not category]
        decoy = rng.choice(decoys)
        kind = "misleading"
        body = f"{body} {_fill(MISLEADING[decoy], slots)}"
        uncertainty = [f"mentions {decoy.value.lower()} but evidence contradicts it"]
    elif category is not C.UNKNOWN and roll < 0.44:
        # Only the first sentence of the report is available: the category is a best guess.
        kind = "partial"
        body = body.split(". ")[0].rstrip(".") + ". " + _fill(rng.choice(PARTIAL_SUFFIXES), slots)
        needs_more = True
        explanation = f"Tentative: {explanation}"
        uncertainty = ["report is incomplete; category is a best guess"]
    text = f"{title}\n{body}"
    label = IncidentClassification(
        category=category,
        severity=severity,
        suspected_subsystem=family.subsystem if kind != "partial" else "unknown",
        explanation=explanation,
        uncertainty_indicators=uncertainty,
        needs_more_evidence=needs_more,
    )
    digest = hashlib.sha256(f"{family.id}:{index}:{text}".encode()).hexdigest()[:12]
    return Example(
        id=f"ex_{family.id}_{index:03d}_{digest}",
        split=split,
        text=text,
        label=label,
        provenance={
            "generator": GENERATOR_VERSION,
            "seed": seed,
            "family": family.id,
            "family_category": family.category.value,
            "kind": "ood" if family.category is C.UNKNOWN and kind == "clean" else kind,
            "index": index,
        },
    )


def generate(seed: int = DEFAULT_SEED, per_family: int = EXAMPLES_PER_FAMILY) -> list[Example]:
    examples: list[Example] = []
    seen: set[str] = set()
    for family in FAMILIES:
        rng = random.Random(f"{seed}:{family.id}")
        index = attempts = 0
        while index < per_family and attempts < per_family * 20:
            attempts += 1
            ex = _example(family, index, rng, seed)
            key = ex.text.lower()
            if key in seen:  # Exact duplicates are dropped at generation time.
                continue
            seen.add(key)
            examples.append(ex)
            index += 1
    return examples


def write(examples: list[Example], out_dir: Path) -> dict[str, Any]:
    """Write ``{train,valid,test}.jsonl`` and a manifest with counts and checksums."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "dataset_version": DATASET_VERSION,
        "generator": GENERATOR_VERSION,
        "split_strategy": "group split by template family (3 train / 1 valid / 1 test per category)",
        "splits": {},
    }
    for split in ("train", "valid", "test"):
        rows = [e for e in examples if e.split == split]
        text = "".join(json.dumps(e.to_json(), sort_keys=True) + "\n" for e in rows)
        (out_dir / f"{split}.jsonl").write_text(text)
        counts: dict[str, int] = {}
        kinds: dict[str, int] = {}
        for e in rows:
            counts[e.label.category.value] = counts.get(e.label.category.value, 0) + 1
            kinds[e.provenance["kind"]] = kinds.get(e.provenance["kind"], 0) + 1
        manifest["splits"][split] = {
            "examples": len(rows),
            "families": sorted({e.provenance["family"] for e in rows}),
            "by_category": dict(sorted(counts.items())),
            "by_kind": dict(sorted(kinds.items())),
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
        }
    return manifest


def load_split(directory: Path, split: str) -> list[Example]:
    with (directory / f"{split}.jsonl").open() as f:
        return [Example.from_json(json.loads(line)) for line in f if line.strip()]
