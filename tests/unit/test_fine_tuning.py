from __future__ import annotations

import json
from pathlib import Path

import pytest

from atlas.domain.classification import IncidentClassification
from atlas.domain.incidents import IncidentCategory
from atlas.evaluation.classifier_eval import evaluate_backend, timed
from atlas.fine_tuning import baseline
from atlas.fine_tuning.dataset import FAMILIES, Example, generate
from atlas.fine_tuning.llm_classifier import LlmClassifier
from atlas.fine_tuning.local_mlx import parse_log
from atlas.fine_tuning.prompting import (
    FINE_TUNED_SYSTEM,
    chat_record,
    few_shot_examples,
    vertex_record,
)
from atlas.fine_tuning.validate import validate
from atlas.model_gateway.gateway import ModelGateway, RetryPolicy, RoutingTable
from atlas.model_gateway.pricing import PriceTable
from atlas.model_gateway.providers.local import ScriptedProvider
from atlas.synthetic.incidents import generate_all


@pytest.fixture(scope="module")
def examples() -> list[Example]:
    return generate()


def scenario_texts() -> list[str]:
    return [f"{b.incident['title']}\n{b.incident['description']}" for b in generate_all().values()]


def test_generation_is_deterministic(examples: list[Example]) -> None:
    again = generate()
    assert [e.id for e in again] == [e.id for e in examples]
    assert [e.id for e in generate(seed=1)] != [e.id for e in examples]


def test_dataset_passes_validation(examples: list[Example]) -> None:
    report = validate(examples, scenario_texts())
    assert report.ok, report.errors[:5]
    assert report.stats["max_heldout_train_similarity"] < 0.85


def test_group_split_keeps_families_in_one_split(examples: list[Example]) -> None:
    splits: dict[str, set[str]] = {}
    for e in examples:
        splits.setdefault(e.provenance["family"], set()).add(e.split)
    assert all(len(s) == 1 for s in splits.values())
    test_categories = {e.label.category for e in examples if e.split == "test"}
    assert test_categories == set(IncidentCategory)
    assert len({f.id for f in FAMILIES}) == len(FAMILIES)


def test_validation_catches_leakage(examples: list[Example]) -> None:
    train = next(e for e in examples if e.split == "train")
    leaked = Example(
        id="leak",
        split="test",
        text=train.text,
        label=train.label,
        provenance={**train.provenance, "family": "x-9"},
    )
    report = validate([*examples, leaked], scenario_texts())
    assert any("duplicate" in e for e in report.errors)

    from atlas.synthetic.incidents import generate_all as scenarios

    a = scenarios()["duplicate-payment-after-timeout"].incident
    copied = Example(
        id="copy",
        split="train",
        text=f"{a['title']}\n{a['description']}",
        label=train.label,
        provenance={**train.provenance},
    )
    assert any(
        "evaluation scenario" in e for e in validate([*examples, copied], scenario_texts()).errors
    )


def test_validation_catches_secrets(examples: list[Example]) -> None:
    e = examples[0]
    bad = Example(
        id="pii",
        split=e.split,
        text=e.text + " contact ops@example.com",
        label=e.label,
        provenance=e.provenance,
    )
    assert any("PII" in err for err in validate([*examples, bad], scenario_texts()).errors)


def test_few_shot_uses_train_only(examples: list[Example]) -> None:
    train = [e for e in examples if e.split == "train"]
    shots = few_shot_examples(train)
    assert {s.label.category for s in shots} == set(IncidentCategory)
    with pytest.raises(ValueError, match="train split"):
        few_shot_examples([e for e in examples if e.split == "test"])


def test_export_formats(examples: list[Example]) -> None:
    e = examples[0]
    chat = chat_record(e)
    assert [m["role"] for m in chat["messages"]] == ["system", "user", "assistant"]
    assert chat["messages"][0]["content"] == FINE_TUNED_SYSTEM
    IncidentClassification.model_validate_json(chat["messages"][2]["content"])
    vertex = vertex_record(e)
    assert [c["role"] for c in vertex["contents"]] == ["user", "model"]


def test_baseline_refuses_tampered_artifact(examples: list[Example], tmp_path: Path) -> None:
    baseline.train([e for e in examples if e.split == "train"][:120], tmp_path)
    assert baseline.load(tmp_path)["name"] == "tfidf-logreg"
    (tmp_path / baseline.TFIDF_FILE).write_bytes(b"not the trained model")
    with pytest.raises(ValueError, match="checksum"):
        baseline.load(tmp_path)


def test_mlx_log_parsing() -> None:
    log = (
        "Iter 1: Val loss 2.910, Val took 1.2s\n"
        "Iter 10: Train loss 2.512, Learning Rate 1.000e-04, It/sec 3.1, Tokens/sec 900, "
        "Trained Tokens 3000, Peak mem 1.234 GB\n"
        "Iter 20: Train loss 0.812, Learning Rate 1.000e-04, It/sec 3.0, Tokens/sec 880, "
        "Trained Tokens 6000, Peak mem 1.301 GB\n"
        "Iter 20: Val loss 0.701, Val took 1.1s\n"
    )
    parsed = parse_log(log)
    assert parsed["final_train_loss"] == 0.812 and parsed["final_val_loss"] == 0.701
    assert parsed["peak_memory_gb"] == 1.301
    assert parse_log("garbage")["final_train_loss"] is None  # Nothing invented.


def _gateway(provider: ScriptedProvider) -> ModelGateway:
    return ModelGateway(
        providers={"s": provider},  # type: ignore[dict-item]
        routing=RoutingTable.from_dict({"classify_incident": {"primary": "s:m"}}),
        prices=PriceTable({}),
        retry=RetryPolicy(max_attempts=1, base_delay_s=0),
        sleep=lambda _: None,
    )


def test_llm_classifier_and_evaluation_count_invalid_output(examples: list[Example]) -> None:
    test = [e for e in examples if e.split == "test"][:4]
    answers = [
        json.dumps(test[0].label.model_dump(mode="json")),
        "nope",
        "still nope",
        json.dumps(test[2].label.model_dump(mode="json")),
        json.dumps({**test[3].label.model_dump(mode="json"), "category": "UNKNOWN"}),
    ]
    classifier = LlmClassifier(_gateway(ScriptedProvider("s", answers)), backend="x", system="s")
    metrics, details = evaluate_backend("x", lambda t: _outcome(classifier.predict_text(t)), test)
    assert metrics["valid_output_rate"] == 0.75
    assert details[1]["predicted"] is None and details[1]["error"] == "invalid_output"
    assert metrics["cost_per_classification_usd"] is None  # Unpriced model: unknown, not zero.


def _outcome(p):  # type: ignore[no-untyped-def]
    from atlas.evaluation.classifier_eval import Outcome

    return Outcome(
        p.classification, p.latency_ms, p.input_tokens, p.output_tokens, p.cost_usd, p.error
    )


def test_mlx_table_log_parsing_and_checkpoint_selection(tmp_path: Path) -> None:
    from atlas.fine_tuning.local_mlx import select_best_checkpoint

    # Format printed by mlx-lm 0.32 (ANSI colours included), from a real run's log.
    log = (
        "\x1b[1m  iter   train_loss     tok/s     tokens\x1b[0m\n"
        "     1    val 4.656    5.62s\n"
        "    10    1.968 \u25bc      373      2.3k\n"
        "   100    val 1.025    5.43s\n"
        "   100    0.167 \u25b2      622     23.2k\n"
        "   200    val 0.856    5.75s\n"
        "   200    0.010 \u25bc      530     46.2k\n"
        "   300    val 0.983    5.41s\n"
    )
    parsed = parse_log(log)
    assert [v["iter"] for v in parsed["val_loss"]] == [1, 100, 200, 300]
    assert parsed["best_val_loss"] == {"iter": 200, "loss": 0.856}
    assert parsed["final_train_loss"] == 0.010
    assert parsed["peak_memory_gb"] is None  # Not printed in this format: not invented.

    for it in (100, 200, 300):
        (tmp_path / f"{it:07d}_adapters.safetensors").write_text(f"ckpt-{it}")
    (tmp_path / "adapters.safetensors").write_text("ckpt-300")
    chosen = select_best_checkpoint(tmp_path, parsed)
    assert chosen == {"selected": "best_val", "iter": 200, "val_loss": 0.856}
    assert (tmp_path / "adapters.safetensors").read_text() == "ckpt-200"
    assert (tmp_path / "adapters_last.safetensors").read_text() == "ckpt-300"


def test_timed_wrapper_records_failures() -> None:
    def boom(_: str) -> IncidentClassification:
        raise RuntimeError("x")

    assert timed(boom)("t").error == "RuntimeError"
