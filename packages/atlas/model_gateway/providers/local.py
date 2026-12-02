"""Providers that run locally with no network and no API key.

``DeterministicProvider``
    Demo-mode stand-in for an LLM. It does **not** read prose. It dispatches on the task type to a
    *policy* function registered by the agents package, which turns the structured ``context`` of
    the request into a schema-valid answer using explicit rules. Its output is labelled with
    provider ``deterministic`` everywhere it appears. It exists so the full system can be run and
    tested without credentials; it is not evidence of LLM reasoning quality.

``HashEmbedder``
    Feature-hashing embeddings over word unigrams and bigrams. Deterministic and dependency-free.
    It captures lexical overlap, not meaning, so in demo mode the "vector" half of hybrid search is
    effectively a second lexical signal. Live mode uses provider embeddings.

``ScriptedProvider``
    Test double that replays a queue of responses or exceptions. Used for failure injection.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
from collections import deque
from collections.abc import Callable, Iterable

from pydantic import BaseModel

from atlas.model_gateway.types import ModelRequest, ProviderResponse, TaskType, Usage

Policy = Callable[[ModelRequest], BaseModel]


class DeterministicProvider:
    name = "deterministic"

    def __init__(self, policies: dict[TaskType, Policy]) -> None:
        self._policies = policies

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        policy = self._policies.get(request.task)
        if policy is None:
            from atlas.model_gateway.types import ProviderBadRequestError

            raise ProviderBadRequestError(f"no deterministic policy for task {request.task}")
        answer = policy(request)
        return ProviderResponse(text=answer.model_dump_json(), usage=Usage(), model=model)


_TOKEN = re.compile(r"[a-z0-9_]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
        "not",
        "no",
    ]
)


def _stem(token: str) -> str:
    """Tiny suffix folding (plurals only) so 'timeouts' matches 'timeout'. Postgres FTS does
    full English stemming on the SQL path; this keeps the in-memory path comparable."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


class HashEmbedder:
    name = "local"

    def embed(self, texts: list[str], model: str, dimensions: int) -> list[list[float]]:
        return [self._embed_one(text, dimensions) for text in texts]

    @staticmethod
    def _embed_one(text: str, dimensions: int) -> list[float]:
        vector = [0.0] * dimensions
        tokens = tokenize(text)
        features = tokens + [f"{a}_{b}" for a, b in itertools.pairwise(tokens)]
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


class ScriptedProvider:
    """Replays scripted outcomes in order. Each item is response text, a model, or an exception."""

    def __init__(self, name: str, script: Iterable[str | BaseModel | Exception]) -> None:
        self.name = name
        self._script: deque[str | BaseModel | Exception] = deque(script)
        self.calls: list[ModelRequest] = []

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        self.calls.append(request)
        if not self._script:
            raise AssertionError("ScriptedProvider ran out of scripted responses")
        item = self._script.popleft()
        if isinstance(item, Exception):
            raise item
        text = item.model_dump_json() if isinstance(item, BaseModel) else item
        return ProviderResponse(text=text, usage=Usage(100, 50), model=model)
