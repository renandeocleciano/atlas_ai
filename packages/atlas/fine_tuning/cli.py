"""``atlas ft-*`` and ``atlas eval-classifier`` commands.

Free and local: ``ft-dataset``, ``ft-baseline``, ``ft-train-local``, ``eval-classifier`` with local
backends. Paid: ``ft-submit`` and ``eval-classifier`` with API backends, both refuse to run without
``--confirm-cost``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from atlas.shared.clock import utc_now
from atlas.shared.config import get_settings

DATASET_DIR = Path("datasets") / "fine_tuning" / "incident-classification-v1"
EXPORT_DIR = DATASET_DIR / "exports"
ADAPTER_ROOT = Path("artifacts") / "models"
TASK = "incident_classification"
PAID_BACKENDS = {"llm-zero-shot", "llm-few-shot", "llm-finetuned"}
LOCAL_LLM_BACKENDS = {"mlx-base-zero-shot", "mlx-base-few-shot", "mlx-lora"}


def _confirm(args: argparse.Namespace, message: str) -> None:
    if not getattr(args, "confirm_cost", False):
        sys.stderr.write(f"{message}\nRe-run with --confirm-cost to proceed.\n")
        raise SystemExit(2)


def cmd_ft_dataset(args: argparse.Namespace) -> None:
    from atlas.fine_tuning.dataset import generate, write
    from atlas.fine_tuning.prompting import chat_record, vertex_record
    from atlas.fine_tuning.validate import validate
    from atlas.synthetic.incidents import generate_all

    examples = generate(args.seed)
    scenarios = [
        f"{b.incident['title']}\n{b.incident['description']}" for b in generate_all().values()
    ]
    report = validate(examples, scenarios)
    for warning in report.warnings:
        print(f"warning: {warning}")
    if not report.ok:
        for error in report.errors[:20]:
            print(f"error: {error}")
        raise SystemExit("dataset validation failed; nothing written")
    manifest = write(examples, DATASET_DIR)
    manifest["seed"] = args.seed
    manifest["validation"] = report.stats
    (DATASET_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    for split in ("train", "valid"):
        rows = [e for e in examples if e.split == split]
        for fmt, render in (("openai", chat_record), ("vertex", vertex_record)):
            target = EXPORT_DIR / fmt / f"{split}.jsonl"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("".join(json.dumps(render(e)) + "\n" for e in rows))
    print(json.dumps({k: v["examples"] for k, v in manifest["splits"].items()}), "->", DATASET_DIR)
    print(f"validation: {report.stats}")


def _load(split: str) -> list[Any]:
    from atlas.fine_tuning.dataset import load_split

    if not (DATASET_DIR / f"{split}.jsonl").exists():
        raise SystemExit("dataset missing: run `atlas ft-dataset` first")
    return load_split(DATASET_DIR, split)


def cmd_ft_baseline(_: argparse.Namespace) -> None:
    from atlas.fine_tuning.baseline import train
    from atlas.fine_tuning.dataset import DATASET_VERSION
    from atlas.fine_tuning.registry import ModelRegistry

    settings = get_settings()
    info = train(_load("train"), Path(settings.classifier_artifact_dir))
    ModelRegistry(settings.database_url).upsert(
        "tfidf-logreg",
        task=TASK,
        provider="local",
        model_id="tfidf-logreg",
        status="succeeded",
        artifact_uri=info["path"],
        dataset_version=DATASET_VERSION,
        metadata={
            "sha256": info["sha256"],
            "train_examples": info["train_examples"],
            "kind": "baseline",
        },
    )
    print(f"trained TF-IDF baseline on {info['train_examples']} examples -> {info['path']}")


def cmd_ft_train_local(args: argparse.Namespace) -> None:
    from atlas.fine_tuning.dataset import DATASET_VERSION
    from atlas.fine_tuning.local_mlx import LoraConfig, train, write_mlx_data
    from atlas.fine_tuning.registry import ModelRegistry

    settings = get_settings()
    config = LoraConfig(
        base_model=args.base_model,
        iters=args.iters,
        num_layers=args.num_layers,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
    )
    run_id = utc_now().strftime("%Y%m%d-%H%M%S")
    name = f"mlx-lora-{run_id}"
    data_dir = ADAPTER_ROOT / name / "data"
    adapter_dir = ADAPTER_ROOT / name / "adapter"
    write_mlx_data(_load("train"), _load("valid"), data_dir)
    registry = ModelRegistry(settings.database_url)
    registry.upsert(
        name,
        task=TASK,
        provider="mlx",
        model_id=name,
        status="running",
        base_model=config.base_model,
        job_id=name,
        artifact_uri=str(adapter_dir),
        dataset_version=DATASET_VERSION,
        metadata={"config": config.__dict__},
    )
    print(
        f"training {name}: base={config.base_model} iters={config.iters} (log: {adapter_dir}/train.log)"
    )
    result = train(config, data_dir, adapter_dir)
    registry.upsert(
        name,
        task=TASK,
        provider="mlx",
        model_id=name,
        status=result["status"],
        base_model=config.base_model,
        job_id=name,
        artifact_uri=str(adapter_dir),
        dataset_version=DATASET_VERSION,
        metadata={"training": result},
    )
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "status",
                    "duration_s",
                    "final_train_loss",
                    "final_val_loss",
                    "peak_memory_gb",
                )
            },
            indent=2,
        )
    )
    if result["status"] != "succeeded":
        print(result.get("error_tail", ""))
        raise SystemExit(1)


def cmd_ft_submit(args: argparse.Namespace) -> None:
    from atlas.fine_tuning.cloud import (
        OPENAI_DEFAULT_BASE,
        VERTEX_DEFAULT_BASE,
        OpenAIFineTuning,
        VertexTuning,
        estimate_training_tokens,
    )
    from atlas.fine_tuning.dataset import DATASET_VERSION
    from atlas.fine_tuning.registry import ModelRegistry

    settings = get_settings()
    fmt = "openai" if args.provider == "openai" else "vertex"
    train_file = EXPORT_DIR / fmt / "train.jsonl"
    valid_file = EXPORT_DIR / fmt / "valid.jsonl"
    if not train_file.exists():
        raise SystemExit("exports missing: run `atlas ft-dataset` first")
    tokens = estimate_training_tokens(train_file)
    _confirm(
        args,
        (
            f"Submitting a PAID fine-tuning job to {args.provider} "
            f"(~{tokens:,} training tokens per epoch, estimated; x {args.epochs} epochs). Check the "
            "provider's current training price before confirming."
        ),
    )
    if args.provider == "openai":
        if settings.openai_api_key is None:
            raise SystemExit("OPENAI_API_KEY is not set")
        base = args.base_model or OPENAI_DEFAULT_BASE
        job = OpenAIFineTuning(settings.openai_api_key.get_secret_value()).submit(
            train_file, valid_file, base, args.epochs
        )
    else:
        if not settings.gcp_project:
            raise SystemExit("GOOGLE_CLOUD_PROJECT is not set (Vertex AI uses ADC credentials)")
        if not args.train_gcs_uri:
            raise SystemExit(
                f"upload {train_file} to Cloud Storage and pass --train-gcs-uri gs://..."
            )
        base = args.base_model or VERTEX_DEFAULT_BASE
        job = VertexTuning(settings.gcp_project, settings.gcp_location).submit(
            args.train_gcs_uri, args.valid_gcs_uri, base, args.epochs
        )
    name = f"{job.provider}-ft-{utc_now().strftime('%Y%m%d-%H%M%S')}"
    ModelRegistry(settings.database_url).upsert(
        name,
        task=TASK,
        provider=job.provider,
        model_id="(pending)",
        status=job.status,
        base_model=base,
        job_id=job.job_id,
        dataset_version=DATASET_VERSION,
        metadata={"submission": job.raw, "epochs": args.epochs, "estimated_tokens": tokens},
    )
    print(
        f"submitted {job.job_id} ({job.status}); registry entry {name}. Poll with `atlas ft-status`."
    )


def cmd_ft_status(_: argparse.Namespace) -> None:
    from atlas.fine_tuning.cloud import OpenAIFineTuning, VertexTuning
    from atlas.fine_tuning.registry import ModelRegistry

    settings = get_settings()
    registry = ModelRegistry(settings.database_url)
    for entry in registry.list(TASK):
        if entry["provider"] not in {"openai", "vertex"} or entry["status"] not in {
            "submitted",
            "running",
        }:
            print(f"{entry['name']:<36} {entry['provider']:<8} {entry['status']}")
            continue
        if entry["provider"] == "openai" and settings.openai_api_key is not None:
            status = OpenAIFineTuning(settings.openai_api_key.get_secret_value()).status(
                entry["job_id"]
            )
        elif entry["provider"] == "vertex" and settings.gcp_project:
            status = VertexTuning(settings.gcp_project, settings.gcp_location).status(
                entry["job_id"]
            )
        else:
            print(
                f"{entry['name']:<36} {entry['provider']:<8} {entry['status']} (no credentials to poll)"
            )
            continue
        registry.upsert(
            entry["name"],
            task=TASK,
            provider=entry["provider"],
            model_id=status.model_id or entry["model_id"],
            status=status.status,
            base_model=entry["base_model"],
            job_id=entry["job_id"],
            dataset_version=entry["dataset_version"],
            metadata={"last_status": status.detail},
        )
        print(f"{entry['name']:<36} {entry['provider']:<8} {status.status} {status.model_id or ''}")


def cmd_eval_classifier(args: argparse.Namespace) -> None:
    from atlas.bootstrap import Container
    from atlas.evaluation.classifier_eval import Outcome, evaluate_backend, timed
    from atlas.evaluation.runs import save_run
    from atlas.fine_tuning import llm_classifier as llm
    from atlas.fine_tuning.dataset import DATASET_VERSION
    from atlas.fine_tuning.registry import ModelRegistry
    from atlas.model_gateway.types import TaskType

    settings = get_settings()
    backends = [b.strip() for b in args.backends.split(",") if b.strip()]
    test = _load(args.split)
    if args.limit:
        # Evenly spaced, not the first N: splits are ordered by family, so a prefix would
        # sample one or two families only.
        step = max(1, len(test) // args.limit)
        test = test[::step][: args.limit]
    paid = [b for b in backends if b in PAID_BACKENDS]
    if paid:
        _confirm(args, f"Backends {paid} call paid APIs: {len(test)} classifications each.")
    container = Container(settings)
    gateway = container.gateway
    registry = ModelRegistry(settings.database_url)
    train = _load("train")

    lora = registry.latest_usable(TASK, provider="mlx")
    if any(b in LOCAL_LLM_BACKENDS for b in backends):
        base_model = lora["base_model"] if lora else args.base_model
        llm.register_mlx(gateway, base_model, lora["artifact_uri"] if lora else None)

    def from_llm(classifier: llm.LlmClassifier) -> Any:
        def run(text: str) -> Outcome:
            p = classifier.predict_text(text)
            return Outcome(
                p.classification, p.latency_ms, p.input_tokens, p.output_tokens, p.cost_usd, p.error
            )

        return run

    metrics: dict[str, Any] = {"backends": {}}
    details: list[dict[str, Any]] = []
    models: dict[str, str | None] = {}
    for backend in backends:
        predictor = None
        skipped = None
        if backend == "tfidf":
            from atlas.fine_tuning.classifiers import TfidfClassifier

            try:
                tfidf = TfidfClassifier(Path(settings.classifier_artifact_dir))
                predictor = timed(tfidf.predict_text)
                models[backend] = tfidf.model
            except FileNotFoundError:
                skipped = "TF-IDF artifact missing: run `atlas ft-baseline`"
        elif backend == "mlx-base-zero-shot":
            predictor = from_llm(llm.zero_shot(gateway, f"mlx:{llm.MLX_BASE_ALIAS}", backend))
        elif backend == "mlx-base-few-shot":
            predictor = from_llm(llm.few_shot(gateway, f"mlx:{llm.MLX_BASE_ALIAS}", backend, train))
        elif backend == "mlx-lora":
            if lora is None:
                skipped = "no succeeded local LoRA run in the registry: run `make ft-train-local`"
            else:
                predictor = from_llm(llm.fine_tuned(gateway, f"mlx:{llm.MLX_LORA_ALIAS}", backend))
                models[backend] = f"{lora['name']} (base {lora['base_model']})"
        elif backend in {"llm-zero-shot", "llm-few-shot"}:
            if settings.mode.value != "live":
                skipped = "requires ATLAS_MODE=live and provider credentials"
            else:
                model = args.model  # None -> routed classify_incident model
                predictor = from_llm(
                    llm.zero_shot(gateway, model, backend)
                    if backend == "llm-zero-shot"
                    else llm.few_shot(gateway, model, backend, train)
                )
                models[backend] = model or str(
                    gateway.routing.route(TaskType.CLASSIFY_INCIDENT).primary
                )
        elif backend == "llm-finetuned":
            entry = next(
                (
                    e
                    for e in registry.list(TASK)
                    if e["provider"] == "openai" and e["status"] in {"succeeded", "registered"}
                ),
                None,
            )
            if entry is None:
                skipped = "no succeeded cloud fine-tuning job in the registry"
            elif settings.mode.value != "live":
                skipped = "requires ATLAS_MODE=live and provider credentials"
            else:
                ref = f"openai:{entry['model_id']}"
                predictor = from_llm(llm.fine_tuned(gateway, ref, backend))
                models[backend] = ref
        else:
            raise SystemExit(f"unknown backend {backend}")
        if predictor is None:
            metrics["backends"][backend] = {"n": 0, "skipped_reason": skipped}
            print(f"{backend}: skipped ({skipped})")
            continue
        if backend in LOCAL_LLM_BACKENDS and backend not in models:
            models[backend] = f"{base_model} (local, greedy)"
        print(f"evaluating {backend} on {len(test)} test examples ...", flush=True)
        m, d = evaluate_backend(backend, predictor, test, log=lambda s: print(f"  {s}", flush=True))
        m["model"] = models.get(backend)
        metrics["backends"][backend] = m
        details.extend(d)
        print(
            f"  {backend}: accuracy={m['accuracy']:.3f} macro_f1={m['macro_f1']:.3f} "
            f"valid={m['valid_output_rate']:.3f} p95={m['p95_latency_ms']:.0f}ms"
        )

    ran_paid = any(b in PAID_BACKENDS and metrics["backends"][b].get("n") for b in backends)
    saved = save_run(
        settings.database_url,
        kind="classifier",
        name=args.name or f"classifier comparison ({', '.join(backends)})",
        mode="live" if ran_paid else "local",
        dataset_version=DATASET_VERSION,
        config={
            "backends": backends,
            "models": models,
            "test_examples": len(test),
            "split": {
                "test": "test (held-out template families)",
                "valid": "valid (held-out families; used only for LoRA checkpoint selection)",
                "train": "train (families seen in training: memorisation check, not generalisation)",
            }[args.split],
        },
        metrics=metrics,
        details=details,
        started_at=utc_now(),
    )
    print(f"saved {saved['id']} -> {saved['artifact_path']}")


def register(sub: Any) -> None:
    p = sub.add_parser("ft-dataset", help="generate + validate the classification dataset")
    p.add_argument("--seed", type=int, default=20261202)
    p.set_defaults(fn=cmd_ft_dataset)

    sub.add_parser("ft-baseline", help="train the TF-IDF baseline").set_defaults(fn=cmd_ft_baseline)

    p = sub.add_parser("ft-train-local", help="LoRA fine-tune locally with MLX (Apple Silicon)")
    p.add_argument("--base-model", default="mlx-community/Qwen2.5-0.5B-Instruct-4bit")
    p.add_argument("--iters", type=int, default=400)
    p.add_argument("--num-layers", type=int, default=8)
    p.add_argument("--batch-size", type=int, default=4)
    p.add_argument("--learning-rate", type=float, default=1e-4)
    p.set_defaults(fn=cmd_ft_train_local)

    p = sub.add_parser("ft-submit", help="PAID: submit a cloud fine-tuning job")
    p.add_argument("--provider", choices=["openai", "vertex"], required=True)
    p.add_argument("--base-model", default=None)
    p.add_argument("--epochs", type=int, default=3)
    p.add_argument("--train-gcs-uri", default=None)
    p.add_argument("--valid-gcs-uri", default=None)
    p.add_argument("--confirm-cost", action="store_true")
    p.set_defaults(fn=cmd_ft_submit)

    sub.add_parser("ft-status", help="poll cloud fine-tuning jobs").set_defaults(fn=cmd_ft_status)

    p = sub.add_parser("eval-classifier", help="compare classifier backends on the test split")
    p.add_argument("--split", choices=["test", "valid", "train"], default="test")
    p.add_argument("--backends", default="tfidf")
    p.add_argument("--model", default=None, help="pin an API model, e.g. openai:gpt-5-mini")
    p.add_argument("--base-model", default="mlx-community/Qwen2.5-0.5B-Instruct-4bit")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--name", default=None)
    p.add_argument("--confirm-cost", action="store_true")
    p.set_defaults(fn=cmd_eval_classifier)
