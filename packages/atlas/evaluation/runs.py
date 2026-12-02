"""Persistence of evaluation runs: a row in ``evaluation_runs`` plus a JSON artifact on disk.

Only runs that actually executed are stored. There is no code path that writes metrics which were
not computed by an evaluator in this package.
"""

from __future__ import annotations

import json
import platform
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import EvaluationRunRow
from atlas.shared.clock import utc_now
from atlas.shared.ids import new_id

ARTIFACT_DIR = Path("artifacts") / "evaluations"


def _git_commit() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def environment() -> dict[str, Any]:
    return {
        "python": platform.python_version(),
        "platform": platform.platform(terse=True),
        "machine": platform.machine(),
        "git_commit": _git_commit(),
    }


def save_run(
    database_url: str | None,
    *,
    kind: str,
    name: str,
    mode: str,
    dataset_version: str,
    config: dict[str, Any],
    metrics: dict[str, Any],
    details: list[dict[str, Any]],
    started_at: datetime,
    artifact_dir: Path = ARTIFACT_DIR,
) -> dict[str, Any]:
    """Write the artifact (always) and the database row (when a database URL is given)."""
    run_id = new_id(f"eval_{kind}")
    completed_at = utc_now()
    config = {**config, "environment": environment()}
    artifact_dir.mkdir(parents=True, exist_ok=True)
    artifact = artifact_dir / f"{run_id}.json"
    payload = {
        "id": run_id,
        "kind": kind,
        "name": name,
        "mode": mode,
        "dataset_version": dataset_version,
        "started_at": started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "config": config,
        "metrics": metrics,
        "details": details,
    }
    artifact.write_text(json.dumps(payload, indent=2, default=str) + "\n")
    if database_url:
        with session_scope(database_url) as s:
            s.add(
                EvaluationRunRow(
                    id=run_id,
                    kind=kind,
                    name=name,
                    mode=mode,
                    dataset_version=dataset_version,
                    config=config,
                    metrics=metrics,
                    artifact_path=str(artifact),
                    started_at=started_at,
                    completed_at=completed_at,
                )
            )
    return {**payload, "artifact_path": str(artifact)}
