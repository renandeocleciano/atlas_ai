"""Model registry: where trained classifiers and fine-tuning jobs are recorded.

Status lifecycle: ``submitted -> running -> succeeded | failed | cancelled``; a succeeded model is
``registered`` once it has been evaluated. Statuses for cloud jobs come only from the provider's API
(``atlas ft-status``); nothing here marks a job as succeeded on its own.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from atlas.infrastructure.db import session_scope
from atlas.infrastructure.orm import ModelRegistryRow
from atlas.shared.ids import new_id


class ModelRegistry:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def upsert(
        self,
        name: str,
        *,
        task: str,
        provider: str,
        model_id: str,
        status: str,
        base_model: str | None = None,
        job_id: str | None = None,
        artifact_uri: str | None = None,
        dataset_version: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with session_scope(self._url) as s:
            row = s.scalars(select(ModelRegistryRow).where(ModelRegistryRow.name == name)).first()
            if row is None:
                row = ModelRegistryRow(id=new_id("model"), name=name, metadata_={})
                s.add(row)
            row.task = task
            row.provider = provider
            row.model_id = model_id
            row.status = status
            row.base_model = base_model
            row.job_id = job_id
            row.artifact_uri = artifact_uri
            row.dataset_version = dataset_version
            row.metadata_ = {**(row.metadata_ or {}), **(metadata or {})}
            s.flush()
            return _out(row)

    def get(self, name: str) -> dict[str, Any] | None:
        with session_scope(self._url) as s:
            row = s.scalars(select(ModelRegistryRow).where(ModelRegistryRow.name == name)).first()
            return None if row is None else _out(row)

    def list(self, task: str | None = None) -> list[dict[str, Any]]:
        with session_scope(self._url) as s:
            q = select(ModelRegistryRow).order_by(ModelRegistryRow.created_at.desc())
            if task:
                q = q.where(ModelRegistryRow.task == task)
            return [_out(r) for r in s.scalars(q)]

    def latest_usable(self, task: str, provider: str | None = None) -> dict[str, Any] | None:
        """Most recent model whose job succeeded (or was registered after evaluation)."""
        for entry in self.list(task):
            if entry["status"] in {"succeeded", "registered"} and (
                provider is None or entry["provider"] == provider
            ):
                return entry
        return None


def _out(row: ModelRegistryRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "task": row.task,
        "provider": row.provider,
        "model_id": row.model_id,
        "base_model": row.base_model,
        "status": row.status,
        "job_id": row.job_id,
        "artifact_uri": row.artifact_uri,
        "dataset_version": row.dataset_version,
        "metadata": row.metadata_,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }
