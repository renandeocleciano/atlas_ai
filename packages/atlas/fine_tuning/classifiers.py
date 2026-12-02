"""Incident classifier backends behind the ``IncidentClassifier`` port.

Backends:

* ``tfidf``         – TF-IDF + logistic regression trained locally on the synthetic training set.
                      A deliberately simple baseline: if an LLM cannot beat it, that matters.
* ``llm-base``      – the routed base model (zero-shot or few-shot) through the gateway.
* ``llm-finetuned`` – a fine-tuned model from the registry (OpenAI ``ft:...`` or local MLX).
* ``none``          – classification disabled.

When the requested backend is unavailable the factory falls back to ``tfidf`` (or ``none``) and the
outcome's ``backend`` field says what actually ran. It never claims a fine-tuned model ran when
it did not.
"""

from __future__ import annotations

import json
import pickle
from pathlib import Path
from typing import Any

from atlas.domain.classification import ClassificationOutcome, IncidentClassification
from atlas.domain.incidents import Incident, IncidentCategory, Severity
from atlas.model_gateway.gateway import ModelGateway
from atlas.shared.config import Settings
from atlas.shared.observability import get_logger

log = get_logger(__name__)

TFIDF_FILE = "tfidf.pkl"


def incident_text(incident: Incident) -> str:
    return f"{incident.title}\n{incident.description}"


class TfidfClassifier:
    backend = "tfidf"

    def __init__(self, artifact_dir: Path) -> None:
        # The artifact is produced locally by `atlas ft-baseline`; never load pickles from
        # untrusted sources.
        with (artifact_dir / TFIDF_FILE).open("rb") as fh:
            bundle: dict[str, Any] = pickle.load(fh)  # noqa: S301
        self._category = bundle["category"]
        self._severity = bundle["severity"]
        self.model = bundle.get("name", "tfidf-logreg")

    def predict_text(self, text: str) -> IncidentClassification:
        probs = self._category.predict_proba([text])[0]
        labels = list(self._category.classes_)
        best = int(probs.argmax())
        category = IncidentCategory(labels[best])
        severity = Severity(self._severity.predict([text])[0])
        top2 = sorted(zip(probs, labels, strict=True), reverse=True)[:2]
        uncertain = top2[0][0] < 0.5 or (len(top2) > 1 and top2[0][0] - top2[1][0] < 0.15)
        return IncidentClassification(
            category=category,
            severity=severity,
            suspected_subsystem="unknown",
            explanation=f"TF-IDF/logistic regression; p={top2[0][0]:.2f}, runner-up {top2[-1][1]}.",
            uncertainty_indicators=["low margin between top classes"] if uncertain else [],
            needs_more_evidence=uncertain,
        )

    def classify(self, incident: Incident, context: str | None = None) -> ClassificationOutcome:
        return ClassificationOutcome(
            classification=self.predict_text(incident_text(incident)),
            backend=self.backend,
            model=self.model,
            valid_output=True,
        )


def _load_tfidf(settings: Settings) -> TfidfClassifier | None:
    path = Path(settings.classifier_artifact_dir)
    if not (path / TFIDF_FILE).exists():
        return None
    return TfidfClassifier(path)


def build_classifier(settings: Settings, gateway: ModelGateway, database_url: str) -> Any:
    backend = settings.classifier_backend
    if backend == "none":
        return None
    if backend in {"llm-base", "llm-finetuned"}:
        from atlas.fine_tuning.llm_classifier import build_llm_classifier

        classifier = build_llm_classifier(settings, gateway, database_url, backend)
        if classifier is not None:
            return classifier
        log.warning("classifier_backend_unavailable", requested=backend, fallback="tfidf")
    tfidf = _load_tfidf(settings)
    if tfidf is None:
        log.warning("tfidf_artifact_missing", hint="run `make ft-baseline`")
    return tfidf


def dump_classification(outcome: ClassificationOutcome) -> str:
    return json.dumps(outcome.model_dump(mode="json"))
