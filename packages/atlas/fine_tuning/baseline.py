"""TF-IDF + logistic regression baseline. Trains in about a second on the train split.

The artifact is a pickle (scikit-learn's native format). Pickles execute code when loaded, so the
loader verifies the SHA-256 recorded at training time before unpickling, and only ever loads a file
this command produced locally.
"""

from __future__ import annotations

import hashlib
import pickle
from pathlib import Path
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from atlas.fine_tuning.dataset import DATASET_VERSION, Example

TFIDF_FILE = "tfidf.pkl"
CHECKSUM_FILE = "tfidf.pkl.sha256"


def _pipeline() -> Pipeline:
    return Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    ngram_range=(1, 2), min_df=1, sublinear_tf=True, max_features=20000
                ),
            ),
            ("clf", LogisticRegression(max_iter=2000, C=4.0, class_weight="balanced")),
        ]
    )


def train(train_examples: list[Example], out_dir: Path) -> dict[str, Any]:
    texts = [e.text for e in train_examples]
    category = _pipeline().fit(texts, [e.label.category.value for e in train_examples])
    severity = _pipeline().fit(texts, [e.label.severity.value for e in train_examples])
    bundle = {
        "name": "tfidf-logreg",
        "dataset_version": DATASET_VERSION,
        "category": category,
        "severity": severity,
        "train_examples": len(texts),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = pickle.dumps(bundle)
    digest = hashlib.sha256(payload).hexdigest()
    (out_dir / TFIDF_FILE).write_bytes(payload)
    (out_dir / CHECKSUM_FILE).write_text(digest + "\n")
    return {"path": str(out_dir / TFIDF_FILE), "sha256": digest, "train_examples": len(texts)}


def load(out_dir: Path) -> dict[str, Any]:
    payload = (out_dir / TFIDF_FILE).read_bytes()
    expected = (out_dir / CHECKSUM_FILE).read_text().strip()
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError(
            f"{out_dir / TFIDF_FILE} does not match its recorded checksum; refusing to load"
        )
    bundle: dict[str, Any] = pickle.loads(payload)  # noqa: S301 - checksum-verified local artifact
    return bundle
