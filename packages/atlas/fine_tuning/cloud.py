"""Cloud fine-tuning adapters: OpenAI supervised fine-tuning and Vertex AI Gemini supervised tuning.

Both are **paid** and **opt-in**: the CLI refuses to submit without ``--confirm-cost`` and the
required credentials. Submission records a ``submitted`` registry entry; only ``atlas ft-status``
(which asks the provider) moves it forward. Availability notes (checked Dec 2026):

* OpenAI: fine-tuning is being wound down and is closed to new organisations; existing users can
  still train ``gpt-4.1``, ``gpt-4.1-mini`` and ``gpt-4.1-nano`` snapshots.
* Gemini: the Gemini Developer API has no tunable model; tuning goes through Vertex AI, which reads
  training data from Cloud Storage (``gs://...``), so the JSONL must be uploaded first.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

OPENAI_DEFAULT_BASE = "gpt-4.1-mini-2025-04-14"
VERTEX_DEFAULT_BASE = "gemini-2.5-flash"


@dataclass(frozen=True)
class SubmittedJob:
    provider: str
    job_id: str
    base_model: str
    status: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class JobStatus:
    status: str  # submitted | running | succeeded | failed | cancelled
    model_id: str | None
    detail: dict[str, Any]


_OPENAI_STATUS = {
    "validating_files": "submitted",
    "queued": "submitted",
    "running": "running",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
}


def estimate_training_tokens(path: Path) -> int:
    """Rough upper estimate (characters / 3.5). Labelled as an estimate wherever it is shown."""
    return int(len(path.read_text()) / 3.5)


class OpenAIFineTuning:
    def __init__(self, api_key: str) -> None:
        from openai import OpenAI

        self.client = OpenAI(api_key=api_key, max_retries=2)

    def submit(
        self, train_file: Path, valid_file: Path, base_model: str, epochs: int
    ) -> SubmittedJob:
        with train_file.open("rb") as fh:
            training = self.client.files.create(file=fh, purpose="fine-tune")
        with valid_file.open("rb") as fh:
            validation = self.client.files.create(file=fh, purpose="fine-tune")
        job = self.client.fine_tuning.jobs.create(
            model=base_model,
            training_file=training.id,
            validation_file=validation.id,
            suffix="atlas-incident",
            method={
                "type": "supervised",
                "supervised": {"hyperparameters": {"n_epochs": epochs}},
            },
        )
        return SubmittedJob(
            "openai",
            job.id,
            base_model,
            _OPENAI_STATUS.get(job.status, job.status),
            {"training_file": training.id, "validation_file": validation.id},
        )

    def status(self, job_id: str) -> JobStatus:
        job = self.client.fine_tuning.jobs.retrieve(job_id)
        return JobStatus(
            _OPENAI_STATUS.get(job.status, job.status),
            job.fine_tuned_model,
            {
                "provider_status": job.status,
                "trained_tokens": job.trained_tokens,
                "error": None if job.error is None else job.error.model_dump(),
            },
        )


class VertexTuning:
    def __init__(self, project: str, location: str) -> None:
        from google import genai

        self.client = genai.Client(vertexai=True, project=project, location=location)

    def submit(
        self, train_uri: str, valid_uri: str | None, base_model: str, epochs: int
    ) -> SubmittedJob:
        from google.genai import types

        if not train_uri.startswith("gs://"):
            raise ValueError("Vertex AI tuning reads training data from Cloud Storage (gs://...)")
        job = self.client.tunings.tune(
            base_model=base_model,
            training_dataset=types.TuningDataset(gcs_uri=train_uri),
            config=types.CreateTuningJobConfig(
                epoch_count=epochs,
                tuned_model_display_name="atlas-incident-classifier",
                validation_dataset=None
                if valid_uri is None
                else types.TuningValidationDataset(gcs_uri=valid_uri),
            ),
        )
        return SubmittedJob(
            "vertex", str(job.name), base_model, "submitted", {"state": str(job.state)}
        )

    def status(self, job_id: str) -> JobStatus:
        job = self.client.tunings.get(name=job_id)
        state = str(job.state)
        mapped = (
            "succeeded"
            if state.endswith("SUCCEEDED")
            else "failed"
            if state.endswith("FAILED")
            else "cancelled"
            if state.endswith("CANCELLED")
            else "running"
            if state.endswith("RUNNING")
            else "submitted"
        )
        endpoint = job.tuned_model.endpoint if job.tuned_model else None
        return JobStatus(mapped, endpoint, {"provider_status": state})
