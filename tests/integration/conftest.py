"""Integration fixtures: a dedicated ``atlas_test`` database, migrated and seeded once per session.

Set ``ATLAS_TEST_DATABASE_URL`` to point elsewhere. Tests are skipped (not failed) when no database
is reachable, with the reason printed; CI provides a pgvector service so they always run there.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import text

from atlas.bootstrap import Container
from atlas.infrastructure.db import get_engine, session_scope
from atlas.infrastructure.seed import load_bundle
from atlas.retrieval.documents import chunk_document, discover, load_document
from atlas.shared import config as config_module
from atlas.shared.config import Settings
from atlas.synthetic.incidents import generate_all
from tests.conftest import ROOT

TEST_URL = os.environ.get(
    "ATLAS_TEST_DATABASE_URL", "postgresql+psycopg://atlas:atlas@localhost:5442/atlas_test"
)


def _admin_dsn(url: str) -> tuple[str, str]:
    plain = url.replace("postgresql+psycopg://", "postgresql://", 1)
    base, _, name = plain.rpartition("/")
    return f"{base}/postgres", name


@pytest.fixture(scope="session")
def db_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    admin, name = _admin_dsn(TEST_URL)
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=3) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            conn.execute(f'CREATE DATABASE "{name}"')
    except psycopg.OperationalError as exc:
        message = f"PostgreSQL not reachable at {admin} ({exc}); run `make up`"
        if os.environ.get("ATLAS_REQUIRE_DB") == "1":  # CI: a missing database is a failure.
            pytest.fail(message)
        pytest.skip(message)

    os.environ["ATLAS_DATABASE_URL"] = TEST_URL
    os.environ["ATLAS_MODE"] = "demo"
    config_module.get_settings.cache_clear()
    from alembic import command
    from alembic.config import Config
    from langgraph.checkpoint.postgres import PostgresSaver

    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    with PostgresSaver.from_conn_string(TEST_URL.replace("+psycopg", "")) as saver:
        saver.setup()

    data_dir = tmp_path_factory.mktemp("incidents")
    for slug, bundle in generate_all().items():
        target = data_dir / slug
        target.mkdir()
        for file, content in bundle.as_files().items():
            (target / file).write_text(json.dumps(content, default=str))
        with session_scope(TEST_URL) as s:
            load_bundle(s, target, "test")

    container = Container(make_settings())
    root = ROOT / "datasets" / "documents"
    for path in discover(root):
        doc = load_document(path, root)
        container.documents.ingest(doc, chunk_document(doc), container.embed, "local:hash-768")
    yield TEST_URL
    get_engine(TEST_URL).dispose()


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": TEST_URL,
        "mode": "demo",
        "routing_file": str(ROOT / "config/model_routing.json"),
        "pricing_file": str(ROOT / "config/model_pricing.json"),
        "classifier_backend": "none",
        "worker_lease_seconds": 30,
        "log_json": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
def container(db_url: str) -> Container:
    return Container(make_settings())


@pytest.fixture
def clean_investigations(db_url: str) -> None:
    with session_scope(db_url) as s:
        s.execute(
            text(
                "TRUNCATE investigations, investigation_jobs, trace_events, evidence_items, "
                "approval_requests, simulated_operations, audit_log CASCADE"
            )
        )
        s.execute(text("TRUNCATE checkpoints, checkpoint_writes, checkpoint_blobs"))


def drain(container: Container, worker: str = "test-worker", max_jobs: int = 20) -> None:
    """Run the worker loop in-process until the queue is empty (ignoring retry backoff)."""
    from investigation_worker.runner import run_job

    for _ in range(max_jobs):
        with session_scope(container.settings.database_url) as s:
            s.execute(
                text(
                    "UPDATE investigation_jobs SET available_at = now() - interval '1 second' "
                    "WHERE status = 'queued'"
                )
            )
        job = container.queue.claim(worker)
        if job is None:
            return
        run_job(container, job, worker)


__all__ = ["Path", "container", "drain", "make_settings"]
