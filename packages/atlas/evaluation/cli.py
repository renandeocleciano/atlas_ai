"""``atlas eval-*`` commands. Demo-mode evaluations are free; live-mode ones need ``--confirm-cost``.

Every number these commands print or store was computed in this process from real executions.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from decimal import Decimal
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

    queries = load_queries()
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
        dataset_version="retrieval-v1",
        config={
            "embedding_model": model,
            "queries_file": str(QUERIES_PATH),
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
            f"{m['ndcg_at_5']:>8.3f}{m['section_hit_at_5']:>7.3f}{m['latency_ms_p95']:>8.1f}"
        )


def cmd_eval_investigations(args: argparse.Namespace) -> None:
    from atlas.application.investigations import start_investigation
    from atlas.bootstrap import Container
    from atlas.domain.investigation import TERMINAL_STATUSES, InvestigationStatus, WorkflowVariant
    from atlas.evaluation.investigation_eval import evaluate, load_references
    from atlas.evaluation.runs import save_run
    from investigation_worker.runner import run_job

    settings = get_settings()
    references = load_references()
    variants = [WorkflowVariant(v) for v in args.variants.split(",")]
    n_runs = len(references) * len(variants) * args.repeats
    _require_confirmation(
        settings,
        args,
        f"{n_runs} investigations x ${settings.max_cost_usd} = "
        f"${Decimal(settings.max_cost_usd) * n_runs}",
    )
    container = Container(settings)

    def run(incident_id: str, variant: WorkflowVariant) -> dict[str, Any]:
        row = start_investigation(
            container.investigations,
            container.reader,
            settings,
            incident_ref=incident_id,
            variant=variant,
            requested_by="evaluation",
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
        calls, tokens, cost = container.recorder.usage_totals(row.id)
        known: set[str] = set()
        if final.report:
            report = final.report
            ids = {e for f in report["confirmed_facts"] for e in f["evidence_ids"]}
            ids |= {e for h in report["hypotheses"] for e in h["supporting_evidence_ids"]}
            ids |= {c["evidence_id"] for c in report["citations"]}
            known = set(container.evidence_lookup(row.id, sorted(ids)))
        unpriced = container.recorder.unpriced_calls(row.id)
        return {
            "investigation_id": row.id,
            "status": final.status,
            "report": final.report,
            "known_evidence": known,
            "latency_s": latency,
            "tokens": tokens,
            "model_calls": calls,
            "cost_usd": None if unpriced else float(cost),
            "error": final.error,
        }

    started = utc_now()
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
    saved = save_run(
        settings.database_url,
        kind="investigation",
        name=args.name or f"investigation variants ({settings.mode})",
        mode=settings.mode,
        dataset_version="incidents-v1",
        config={
            "variants": [v.value for v in variants],
            "repeats": args.repeats,
            "routing": container.gateway.describe(),
            "classifier_backend": settings.classifier_backend,
            "embedding_model": settings.embedding_model,
            "budget": {
                "max_model_calls": settings.max_model_calls,
                "max_total_tokens": settings.max_total_tokens,
                "max_cost_usd": str(settings.max_cost_usd),
            },
        },
        metrics=metrics,
        details=details,
        started_at=started,
    )
    print(f"saved {saved['id']} -> {saved['artifact_path']}")
    print(json.dumps(metrics["variants"], indent=2, default=str))


def cmd_eval_report(args: argparse.Namespace) -> None:
    from pathlib import Path

    from sqlalchemy import select

    from atlas.evaluation.report_md import render
    from atlas.infrastructure.db import session_scope
    from atlas.infrastructure.orm import EvaluationRunRow

    settings = get_settings()
    runs: dict[str, dict[str, Any] | None] = {}
    with session_scope(settings.database_url) as s:
        for kind in ("rag", "investigation", "classifier"):
            q = select(EvaluationRunRow).where(EvaluationRunRow.kind == kind)
            if args.run_ids:
                q = q.where(EvaluationRunRow.id.in_(args.run_ids.split(",")))
            row = s.scalars(q.order_by(EvaluationRunRow.completed_at.desc())).first()
            runs[kind] = (
                None
                if row is None
                else {
                    "id": row.id,
                    "mode": row.mode,
                    "dataset_version": row.dataset_version,
                    "config": row.config,
                    "metrics": row.metrics,
                    "completed_at": row.completed_at,
                }
            )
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
    p.set_defaults(fn=cmd_eval_investigations)
