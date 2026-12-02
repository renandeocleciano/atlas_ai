"""``atlas`` command line. Composition root for offline operations.

Paid operations (live evaluation, fine-tuning submission) require an explicit ``--confirm-cost``
flag and are never part of setup.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from atlas.shared.config import get_settings
from atlas.shared.ids import stable_hash
from atlas.shared.observability import configure_logging

ROOT = Path.cwd()
INCIDENTS_DIR = ROOT / "datasets" / "incidents"
DOCUMENTS_DIR = ROOT / "datasets" / "documents"
MANIFESTS_DIR = ROOT / "datasets" / "manifests"


def _write_json(path: Path, data: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, sort_keys=False, default=str) + "\n"
    path.write_text(text)
    return stable_hash(text, length=64)


def cmd_migrate(_: argparse.Namespace) -> None:
    from alembic import command
    from alembic.config import Config
    from langgraph.checkpoint.postgres import PostgresSaver

    from atlas.infrastructure.db import psycopg_url

    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    with PostgresSaver.from_conn_string(psycopg_url(get_settings().database_url)) as saver:
        saver.setup()  # LangGraph checkpoint tables (owned and versioned by LangGraph).
    print("migrations applied; checkpoint tables ready")


def cmd_generate_data(args: argparse.Namespace) -> None:
    from atlas.synthetic.incidents import DATASET_VERSION, generate_all

    manifest: dict[str, Any] = {
        "dataset_version": DATASET_VERSION,
        "seed": args.seed,
        "generator": "atlas.synthetic.incidents",
        "scenarios": {},
    }
    for slug, bundle in generate_all(args.seed).items():
        checksums = {
            name: _write_json(INCIDENTS_DIR / slug / name, data)
            for name, data in bundle.as_files().items()
        }
        manifest["scenarios"][slug] = {
            "incident_id": bundle.incident["id"],
            "counts": {k: len(v) for k, v in bundle.as_files().items() if isinstance(v, list)},
            "sha256": checksums,
        }
    _write_json(MANIFESTS_DIR / f"{DATASET_VERSION}.json", manifest)
    print(f"generated {len(manifest['scenarios'])} scenarios -> {INCIDENTS_DIR}")


def cmd_seed(args: argparse.Namespace) -> None:
    from atlas.infrastructure.db import session_scope
    from atlas.infrastructure.seed import load_bundle
    from atlas.synthetic.incidents import DATASET_VERSION

    settings = get_settings()
    dirs = sorted(p for p in INCIDENTS_DIR.iterdir() if (p / "incident.json").exists())
    if not dirs:
        sys.exit("no incident bundles found; run `atlas generate-data` first")
    for directory in dirs:
        with session_scope(settings.database_url) as session:
            incident_id = load_bundle(session, directory, DATASET_VERSION)
        print(f"seeded {incident_id} from {directory.name}")
    if not args.skip_documents:
        cmd_ingest(argparse.Namespace(path=str(DOCUMENTS_DIR)))


def cmd_ingest(args: argparse.Namespace) -> None:
    from atlas.bootstrap import Container
    from atlas.retrieval.documents import chunk_document, discover, load_document

    container = Container(get_settings())
    root = Path(args.path)
    keys = set()
    for path in discover(root):
        doc = load_document(path, root)
        keys.add(doc.doc_key)
        outcome = container.documents.ingest(
            doc, chunk_document(doc), container.embed, container.settings.embedding_model
        )
        print(f"{outcome.action:12} v{outcome.version} {outcome.chunks:3} chunks  {doc.doc_key}")
    retired = container.documents.deactivate_missing(keys)
    if retired:
        print(f"retired {retired} document(s) no longer present in {root}")


def cmd_investigate(args: argparse.Namespace) -> None:
    """Enqueue an investigation and (optionally) run the worker loop until it finishes."""
    from atlas.application.investigations import start_investigation
    from atlas.bootstrap import Container
    from atlas.domain.investigation import TERMINAL_STATUSES, InvestigationStatus, WorkflowVariant
    from investigation_worker.runner import run_job

    container = Container(get_settings())
    row = start_investigation(
        container.investigations,
        container.reader,
        container.settings,
        incident_ref=args.incident,
        variant=WorkflowVariant(args.variant),
        requested_by="cli",
    )
    print(f"queued {row.id} for incident {row.incident_id} ({args.variant})")
    if not args.run:
        return
    while True:
        job = container.queue.claim("cli")
        if job is None:
            break
        run_job(container, job, "cli")
        current = container.investigations.get(row.id)
        if current and InvestigationStatus(current.status) in TERMINAL_STATUSES:
            break
    final = container.investigations.get(row.id)
    assert final is not None
    print(f"status: {final.status}")
    if final.report:
        print(
            json.dumps({k: final.report[k] for k in ("executive_summary", "hypotheses")}, indent=2)[
                :4000
            ]
        )


def main(argv: list[str] | None = None) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=False)
    parser = argparse.ArgumentParser(prog="atlas")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="apply database migrations").set_defaults(fn=cmd_migrate)
    p = sub.add_parser("generate-data", help="regenerate synthetic incident bundles")
    p.add_argument("--seed", type=int, default=20261201)
    p.set_defaults(fn=cmd_generate_data)
    p = sub.add_parser("seed", help="load incidents and ingest documents")
    p.add_argument("--skip-documents", action="store_true")
    p.set_defaults(fn=cmd_seed)
    p = sub.add_parser("ingest", help="ingest documents into the RAG store")
    p.add_argument("--path", default=str(DOCUMENTS_DIR))
    p.set_defaults(fn=cmd_ingest)
    p = sub.add_parser("investigate", help="start an investigation")
    p.add_argument("incident", help="incident id or slug")
    p.add_argument("--variant", default="multi_agent_rag_classifier")
    p.add_argument("--run", action="store_true", help="run it in this process until done")
    p.set_defaults(fn=cmd_investigate)

    from atlas.evaluation.cli import register as register_evaluation
    from atlas.fine_tuning.cli import register as register_fine_tuning

    register_evaluation(sub)
    register_fine_tuning(sub)
    args = parser.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
