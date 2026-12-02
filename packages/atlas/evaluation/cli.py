"""``atlas eval-*`` commands. Demo-mode evaluations are free; live-mode ones need ``--confirm-cost``.

Every number these commands print or store was computed in this process from real executions.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from typing import Any

from atlas.shared.clock import utc_now
from atlas.shared.config import Settings, get_settings


def _require_confirmation(settings: Settings, args: argparse.Namespace, estimate: str) -> None:
    if settings.mode == "live" and not args.confirm_cost:
        sys.stderr.write(
            "This evaluation calls paid model APIs (ATLAS_MODE=live).\n"
            f"Upper bound from configured budgets: {estimate}.\n"
            "Re-run with --confirm-cost to proceed.\n"
        )
        raise SystemExit(2)


def _corpus_fingerprint(root: Any) -> str:
    """SHA-256 over every corpus file's path and bytes: retrieval numbers are only comparable
    between runs with the same fingerprint."""
    import hashlib

    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def cmd_eval_rag(args: argparse.Namespace) -> None:
    from atlas.bootstrap import Container
    from atlas.evaluation.retrieval_eval import QUERIES_PATH, configurations, evaluate, load_queries
    from atlas.evaluation.runs import save_run
    from atlas.infrastructure.orm import EMBEDDING_DIMENSIONS
    from atlas.retrieval.documents import chunk_document, discover, load_document

    settings = get_settings()
    model = args.embedding_model or settings.embedding_model
    local = model.startswith("local:")
    if not local and not args.confirm_cost:
        sys.stderr.write(
            f"Embedding model {model} is a paid API: the corpus (~40 chunks) and 32 queries would "
            "be embedded. Re-run with --confirm-cost to proceed.\n"
        )
        raise SystemExit(2)
    container = Container(settings)

    def embed(texts: list[str]) -> list[list[float]]:
        return container.gateway.embed(texts, model, EMBEDDING_DIMENSIONS)

    # Make sure every current chunk has an embedding for this model (no-op when present).
    from pathlib import Path

    root = Path("datasets") / "documents"
    for path in discover(root):
        doc = load_document(path, root)
        container.documents.ingest(doc, chunk_document(doc), embed, model)

    queries_path = Path(args.queries) if args.queries else QUERIES_PATH
    queries = load_queries(queries_path)
    manifest_name = (
        "manifest.json"
        if queries_path.name == "queries.jsonl"
        else queries_path.name.replace("queries.jsonl", "manifest.json")
    )
    dataset_version = json.loads((queries_path.parent / manifest_name).read_text())["version"]
    started = utc_now()
    metrics, details = evaluate(
        configurations(container.documents, embed, model),
        queries,
        cost_per_query_usd=0.0 if local else None,
    )
    metrics["embedding_model"] = model
    run = save_run(
        settings.database_url,
        kind="rag",
        name=args.name or f"retrieval ({model})",
        mode="demo" if local else "live",
        dataset_version=dataset_version,
        config={
            "embedding_model": model,
            "queries_file": str(queries_path),
            "corpus_fingerprint": _corpus_fingerprint(root),
            "corpus_documents": len(discover(root)),
            "rrf_k": 60,
            "candidates_per_list": 20,
            "reranker": "term-coverage (hybrid_rrf_rerank only)",
            "note": None
            if not local
            else "local:hash-768 is a lexical hashing embedder, not a semantic model; vector "
            "results show the floor, not what a real embedding model achieves.",
        },
        metrics=metrics,
        details=details,
        started_at=started,
    )
    print(f"saved {run['id']} -> {run['artifact_path']}")
    header = f"{'config':<20}{'R@1':>7}{'R@3':>7}{'R@5':>7}{'MRR':>7}{'nDCG@5':>8}{'sec@5':>7}{'p95 ms':>8}"
    print(header)
    for name, m in metrics["configs"].items():
        r = m["recall_at_k"]
        print(
            f"{name:<20}{r['1']:>7.3f}{r['3']:>7.3f}{r['5']:>7.3f}{m['mrr']:>7.3f}"
            f"{m['ndcg_at_5']:>8.3f}{m['section_hit_at_5'] or 0:>7.3f}{m['latency_ms_p95']:>8.1f}"
        )


class _EvaluationLimits:
    """Evaluation-wide ceilings. Each investigation gets at most what is left, so the run as a
    whole cannot exceed them by more than one in-flight model call."""

    def __init__(self, requests: int | None, tokens: int | None, cost: float | None) -> None:
        self.limits = {"requests": requests, "tokens": tokens, "cost_usd": cost}
        self.used = {"requests": 0, "tokens": 0, "cost_usd": 0.0}
        self.unknown_cost_calls = 0

    def remaining(self) -> dict[str, float | int | None]:
        return {
            k: None if limit is None else limit - self.used[k] for k, limit in self.limits.items()
        }

    def overrides(self, timeout_s: float | None) -> dict[str, Any]:
        from atlas.evaluation.investigation_eval import EvaluationBudgetExhaustedError

        left = self.remaining()
        exhausted = [k for k, v in left.items() if v is not None and v <= 0]
        if exhausted:
            raise EvaluationBudgetExhaustedError(
                f"evaluation-wide {', '.join(exhausted)} ceiling reached "
                f"(used {self.used}, limits {self.limits})"
            )
        return {
            "max_model_calls": left["requests"],
            "max_total_tokens": left["tokens"],
            "max_cost_usd": left["cost_usd"],
            "max_wall_seconds": timeout_s,
        }

    def add(self, calls: int, tokens: int, cost: float | None) -> None:
        self.used["requests"] += calls
        self.used["tokens"] += tokens
        if cost is None:
            self.unknown_cost_calls += calls
        else:
            self.used["cost_usd"] = round(float(self.used["cost_usd"]) + cost, 6)


def _model_call_usage(database_url: str, investigation_id: str) -> dict[str, Any]:
    from sqlalchemy import text

    from atlas.infrastructure.db import session_scope

    with session_scope(database_url) as s:
        row = s.execute(
            text(
                "SELECT count(*), coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), "
                "sum(cost_usd), count(*) FILTER (WHERE cost_usd IS NULL AND status = 'ok'), "
                "array_agg(DISTINCT provider || ':' || model) "
                "FROM trace_events WHERE investigation_id = :i AND event_type = 'model_call'"
            ),
            {"i": investigation_id},
        ).one()
    return {
        "model_calls": int(row[0]),
        "input_tokens": int(row[1]),
        "output_tokens": int(row[2]),
        # Unknown (None) if any successful call was unpriced, or no call reported a cost at all.
        "cost_usd": None if row[4] or (row[3] is None and row[0]) else float(row[3] or 0),
        "unpriced_calls": int(row[4]),
        "models": [m for m in (row[5] or []) if m],
    }


def _write_experiment(directory: str, name: str, payload: dict[str, Any]) -> str:
    from pathlib import Path

    target = Path(directory) / f"{name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, default=str) + "\n")
    return str(target)


def cmd_eval_investigations(args: argparse.Namespace) -> None:
    from atlas.application.investigations import start_investigation
    from atlas.bootstrap import Container
    from atlas.domain.investigation import TERMINAL_STATUSES, InvestigationStatus, WorkflowVariant
    from atlas.evaluation.investigation_eval import evaluate, load_references
    from atlas.evaluation.live_plan import estimating_gateway, prompt_version, summarise
    from atlas.evaluation.runs import save_run
    from investigation_worker.runner import run_job

    base = get_settings()
    updates: dict[str, Any] = {"model_max_attempts": args.max_retries + 1}
    if args.routing_file:
        updates["routing_file"] = args.routing_file
    settings = base.model_copy(update=updates)
    references = load_references()
    variants = [WorkflowVariant(v) for v in args.variants.split(",")]
    live = settings.mode == "live"
    container = Container(settings)

    if args.dry_run:
        # Network-free: the live routing and price tables, estimating providers.
        container.__dict__["gateway"] = estimating_gateway(settings)
    elif live:
        missing = [
            flag
            for flag, value in (
                ("--max-requests", args.max_requests),
                ("--max-tokens", args.max_tokens),
                ("--max-cost", args.max_cost),
            )
            if value is None
        ]
        if missing:
            sys.stderr.write(
                "Live evaluations need explicit evaluation-wide ceilings: "
                + ", ".join(missing)
                + ". Run with --dry-run first to see the estimate.\n"
            )
            raise SystemExit(2)
        unavailable = sorted(
            task
            for task, route in container.gateway.describe().items()
            if not route["provider_available"]
        )
        if unavailable:
            sys.stderr.write(
                "No credentials for the provider routed to: "
                + ", ".join(unavailable)
                + ". Set the API keys in .env (see .env.example) or pass --routing-file.\n"
            )
            raise SystemExit(2)
        n_runs = len(references) * len(variants) * args.repeats
        _require_confirmation(
            settings,
            args,
            f"{n_runs} investigations, at most {args.max_requests} model calls, "
            f"{args.max_tokens} tokens and ${args.max_cost} in total",
        )
    limits = _EvaluationLimits(args.max_requests, args.max_tokens, args.max_cost)

    def run(incident_id: str, variant: WorkflowVariant) -> dict[str, Any]:
        row = start_investigation(
            container.investigations,
            container.reader,
            settings,
            incident_ref=incident_id,
            variant=variant,
            requested_by="evaluation-dry-run" if args.dry_run else "evaluation",
            budget_overrides=limits.overrides(args.timeout_s),
        )
        started = time.perf_counter()
        while True:
            job = container.queue.claim("evaluation")
            if job is None:
                time.sleep(0.2)
            else:
                run_job(container, job, "evaluation")
            current = container.investigations.get(row.id)
            if current and InvestigationStatus(current.status) in TERMINAL_STATUSES:
                break
        latency = time.perf_counter() - started
        final = container.investigations.get(row.id)
        assert final is not None
        usage = _model_call_usage(settings.database_url, row.id)
        limits.add(
            usage["model_calls"], usage["input_tokens"] + usage["output_tokens"], usage["cost_usd"]
        )
        known: set[str] = set()
        if final.report:
            report = final.report
            ids = {e for f in report["confirmed_facts"] for e in f["evidence_ids"]}
            ids |= {e for h in report["hypotheses"] for e in h["supporting_evidence_ids"]}
            ids |= {c["evidence_id"] for c in report["citations"]}
            known = set(container.evidence_lookup(row.id, sorted(ids)))
        return {
            "investigation_id": row.id,
            "status": final.status,
            "report": final.report,
            "known_evidence": known,
            "latency_s": latency,
            "tokens": usage["input_tokens"] + usage["output_tokens"],
            "model_calls": usage["model_calls"],
            "cost_usd": usage["cost_usd"],
            "usage": usage,
            "error": final.error,
        }

    started = utc_now()
    if args.dry_run:
        per_run = []
        for variant in variants:
            for slug, reference in references.items():
                outcome = run(reference["incident_id"], variant)
                per_run.append(
                    {
                        "variant": variant.value,
                        "scenario": slug,
                        "status": outcome["status"],
                        **outcome["usage"],
                    }
                )
                print(
                    f"  dry run {variant.value} / {slug}: {outcome['usage']['model_calls']} calls"
                )
        plan = summarise(per_run, args.repeats, settings.max_cost_usd)
        plan.update(
            {
                "kind": "live_evaluation_plan",
                "created_at": started,
                "dataset_version": "incidents-v1",
                "prompt_version": prompt_version(),
                "routing": container.gateway.describe(),
                "per_run": per_run,
                "credentials_configured": {
                    "openai": settings.openai_api_key is not None,
                    "gemini": settings.gemini_api_key is not None,
                },
                "note": "Dry run: no provider was called (routes show as available because the "
                "estimating providers stand in for them). Estimates, not measurements.",
            }
        )
        path = _write_experiment(
            args.output_dir.replace("results", "plans"), f"plan-{started:%Y%m%dT%H%M%S}", plan
        )
        print(
            json.dumps(
                {
                    k: plan[k]
                    for k in (
                        "investigations",
                        "estimated_model_calls",
                        "estimated_cost_usd",
                        "worst_case_cost_usd",
                    )
                },
                indent=2,
            )
        )
        print(f"plan written to {path}")
        return

    metrics, details = evaluate(
        references,
        variants,
        run,
        mode=settings.mode,
        repeats=args.repeats,
        log=lambda m: print(f"  running {m}", flush=True),
    )
    if settings.mode == "demo":
        metrics["caveat"] = (
            "Demo mode: hypotheses come from deterministic rule policies written alongside the "
            "synthetic scenarios. These scores verify that the workflow, persistence and evaluator "
            "work end to end; they are not evidence of LLM reasoning quality."
        )
    metrics["evaluation_usage"] = {**limits.used, "unknown_cost_calls": limits.unknown_cost_calls}
    config = {
        "variants": [v.value for v in variants],
        "repeats": args.repeats,
        "routing": container.gateway.describe(),
        "prompt_version": prompt_version(),
        "classifier_backend": settings.classifier_backend,
        "embedding_model": settings.embedding_model,
        "retry_max_attempts": settings.model_max_attempts,
        "evaluation_limits": limits.limits,
        "per_investigation_timeout_s": args.timeout_s,
        "budget": {
            "max_model_calls": settings.max_model_calls,
            "max_total_tokens": settings.max_total_tokens,
            "max_cost_usd": str(settings.max_cost_usd),
        },
    }
    saved = save_run(
        settings.database_url,
        kind="investigation",
        name=args.name or f"investigation variants ({settings.mode})",
        mode=settings.mode,
        dataset_version="incidents-v1",
        config=config,
        metrics=metrics,
        details=details,
        started_at=started,
    )
    print(f"saved {saved['id']} -> {saved['artifact_path']}")
    if live:
        path = _write_experiment(
            args.output_dir,
            saved["id"],
            {
                "run_id": saved["id"],
                "mode": settings.mode,
                "dataset_version": "incidents-v1",
                "started_at": started,
                "config": config,
                "metrics": metrics,
                "details": details,
            },
        )
        print(f"experiment record written to {path}")
    print(json.dumps(metrics["variants"], indent=2, default=str))


# (section key, run kind, predicate on the run) in rendering order. Explicit selection, so a
# diagnostic run never replaces the headline result by being the most recent.
REPORT_SECTIONS: list[tuple[str, str, Callable[[dict[str, Any]], bool]]] = [
    ("rag", "rag", lambda r: r["dataset_version"] == "retrieval-v1"),
    ("rag_challenge", "rag", lambda r: r["dataset_version"] == "retrieval-challenge-v1"),
    ("investigation", "investigation", lambda r: True),
    (
        "classifier",
        "classifier",
        lambda r: str(r["config"].get("split", "test")).startswith("test"),
    ),
    (
        "classifier_valid",
        "classifier",
        lambda r: str(r["config"].get("split", "")).startswith("valid"),
    ),
    (
        "classifier_train",
        "classifier",
        lambda r: str(r["config"].get("split", "")).startswith("train"),
    ),
]


def cmd_eval_report(args: argparse.Namespace) -> None:
    from pathlib import Path

    from sqlalchemy import select

    from atlas.evaluation.report_md import render
    from atlas.infrastructure.db import session_scope
    from atlas.infrastructure.orm import EvaluationRunRow

    settings = get_settings()
    wanted = set(args.run_ids.split(",")) if args.run_ids else None
    runs: dict[str, dict[str, Any] | None] = {}
    with session_scope(settings.database_url) as s:
        rows = s.scalars(select(EvaluationRunRow).order_by(EvaluationRunRow.completed_at.desc()))
        candidates = [
            {
                "id": row.id,
                "kind": row.kind,
                "mode": row.mode,
                "dataset_version": row.dataset_version,
                "config": row.config or {},
                "metrics": row.metrics,
                "completed_at": row.completed_at,
            }
            for row in rows
            if wanted is None or row.id in wanted
        ]
    for key, kind, predicate in REPORT_SECTIONS:
        runs[key] = next((r for r in candidates if r["kind"] == kind and predicate(r)), None)
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(runs) + "\n")
    print(
        f"wrote {target} from runs: "
        + ", ".join(f"{k}={v['id'] if v else None}" for k, v in runs.items())
    )


def register(sub: Any) -> None:
    p = sub.add_parser("eval-report", help="render docs/evaluations/RESULTS.md from persisted runs")
    p.add_argument("--output", default="docs/evaluations/RESULTS.md")
    p.add_argument("--run-ids", default=None, help="comma-separated run IDs to use")
    p.set_defaults(fn=cmd_eval_report)

    p = sub.add_parser("eval-rag", help="retrieval evaluation (lexical/vector/hybrid/rerank)")
    p.add_argument("--embedding-model", default=None)
    p.add_argument(
        "--queries",
        default=None,
        help="query set (default: datasets/evaluation/retrieval/queries.jsonl)",
    )
    p.add_argument("--name", default=None)
    p.add_argument("--confirm-cost", action="store_true")
    p.set_defaults(fn=cmd_eval_rag)

    p = sub.add_parser("eval-investigations", help="score workflow variants on all scenarios")
    p.add_argument(
        "--variants",
        default="single_agent,single_agent_rag,multi_agent_rag,multi_agent_rag_classifier,"
        "multi_agent_no_validation",
    )
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--name", default=None)
    p.add_argument("--confirm-cost", action="store_true")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="run the workflow with network-free estimating providers and print the expected calls and cost",
    )
    p.add_argument(
        "--max-requests", type=int, default=None, help="evaluation-wide model-call ceiling"
    )
    p.add_argument("--max-tokens", type=int, default=None, help="evaluation-wide token ceiling")
    p.add_argument(
        "--max-cost", type=float, default=None, help="evaluation-wide cost ceiling in USD"
    )
    p.add_argument(
        "--timeout-s", type=float, default=None, help="per-investigation wall-clock limit"
    )
    p.add_argument("--max-retries", type=int, default=2, help="retries per model call (0-4)")
    p.add_argument(
        "--routing-file",
        default=None,
        help="model routing table (default: config/model_routing.json)",
    )
    p.add_argument("--output-dir", default="experiments/multi_agent/results")
    p.set_defaults(fn=cmd_eval_investigations)
