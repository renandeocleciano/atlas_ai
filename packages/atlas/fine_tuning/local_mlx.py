"""Local LoRA fine-tuning with ``mlx_lm`` (Apple Silicon). Free, offline after the base model is
downloaded, and fully reproducible from the dataset manifest + this configuration.

The training run is a subprocess (``python -m mlx_lm lora``) with a fixed argv; its log is kept next
to the adapter and the losses it reports are parsed into the registry entry. Nothing here reports a
loss or a result that the training process did not print.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from atlas.fine_tuning.dataset import Example
from atlas.fine_tuning.prompting import chat_record

DEFAULT_BASE_MODEL = "mlx-community/Qwen2.5-0.5B-Instruct-4bit"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# mlx-lm >= 0.32 prints a table: "  10    1.968 ▼   373   2.3k" and "  100    val 1.025    5.43s".
# Older versions printed "Iter 10: Train loss 1.968, ..., Peak mem 1.2 GB" / "Iter 100: Val loss 1.0".
_TABLE_TRAIN = re.compile(r"^\s*(\d+)\s+([\d.]+)\s+[▲▼=]?\s*\d", re.M)
_TABLE_VAL = re.compile(r"^\s*(\d+)\s+val\s+([\d.]+)", re.M)
_OLD_TRAIN = re.compile(r"Iter (\d+): Train loss ([\d.]+)")
_OLD_VAL = re.compile(r"Iter (\d+): Val loss ([\d.]+)")
_PEAK = re.compile(r"Peak mem(?:ory)?:?\s*([\d.]+)\s*GB", re.I)
_CHECKPOINT = re.compile(r"(\d{7})_adapters\.safetensors")


@dataclass(frozen=True)
class LoraConfig:
    base_model: str = DEFAULT_BASE_MODEL
    iters: int = 400
    batch_size: int = 4
    num_layers: int = 8
    learning_rate: float = 1e-4
    max_seq_length: int = 1024
    steps_per_eval: int = 50
    val_batches: int = 25
    seed: int = 7


def write_mlx_data(train: list[Example], valid: list[Example], directory: Path) -> None:
    """MLX ``chat`` format. The test split is deliberately not written here: it is only used by
    ``atlas eval-classifier``, never during training or checkpoint selection."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train", train), ("valid", valid)):
        (directory / f"{name}.jsonl").write_text(
            "".join(json.dumps(chat_record(e)) + "\n" for e in rows)
        )


def parse_log(text: str) -> dict[str, Any]:
    clean = _ANSI.sub("", text).replace("\r", "\n")
    train = [(int(i), float(v)) for i, v in _TABLE_TRAIN.findall(clean) + _OLD_TRAIN.findall(clean)]
    val = [(int(i), float(v)) for i, v in _TABLE_VAL.findall(clean) + _OLD_VAL.findall(clean)]
    train.sort()
    val.sort()
    peaks = [float(m) for m in _PEAK.findall(clean)]
    best = min(val, key=lambda x: x[1]) if val else None
    return {
        "train_loss": [{"iter": i, "loss": v} for i, v in train],
        "val_loss": [{"iter": i, "loss": v} for i, v in val],
        "peak_memory_gb": max(peaks) if peaks else None,  # None when the log does not report it
        "final_train_loss": train[-1][1] if train else None,
        "final_val_loss": val[-1][1] if val else None,
        "best_val_loss": None if best is None else {"iter": best[0], "loss": best[1]},
    }


def select_best_checkpoint(adapter_dir: Path, parsed: dict[str, Any]) -> dict[str, Any]:
    """Make ``adapters.safetensors`` the saved checkpoint with the lowest *validation* loss.

    The validation split comes from held-out template families, so this is ordinary early stopping;
    the test split is never consulted. The last checkpoint is kept as ``adapters_last.safetensors``.
    """
    import shutil

    saved = {
        int(m.group(1)): path
        for path in adapter_dir.glob("*_adapters.safetensors")
        if (m := _CHECKPOINT.fullmatch(path.name))
    }
    scored = [(v["loss"], v["iter"]) for v in parsed["val_loss"] if v["iter"] in saved]
    if not scored:
        return {"selected": "last", "reason": "no validation loss at a saved checkpoint"}
    loss, iteration = min(scored)
    final = adapter_dir / "adapters.safetensors"
    if final.exists():
        shutil.copyfile(final, adapter_dir / "adapters_last.safetensors")
    shutil.copyfile(saved[iteration], final)
    return {"selected": "best_val", "iter": iteration, "val_loss": loss}


def train(config: LoraConfig, data_dir: Path, adapter_dir: Path) -> dict[str, Any]:
    adapter_dir.mkdir(parents=True, exist_ok=True)
    argv = [
        sys.executable, "-m", "mlx_lm", "lora",
        "--model", config.base_model,
        "--train",
        "--data", str(data_dir),
        "--adapter-path", str(adapter_dir),
        "--fine-tune-type", "lora",
        "--mask-prompt",  # Loss on the assistant answer only.
        "--iters", str(config.iters),
        "--batch-size", str(config.batch_size),
        "--num-layers", str(config.num_layers),
        "--learning-rate", str(config.learning_rate),
        "--max-seq-length", str(config.max_seq_length),
        "--steps-per-eval", str(config.steps_per_eval),
        "--save-every", str(config.steps_per_eval),  # A checkpoint at every validation point.
        "--val-batches", str(config.val_batches),
        "--seed", str(config.seed),
    ]  # fmt: skip
    from atlas.model_gateway.providers.mlx_env import mlx_environment

    env_override = mlx_environment()
    started = time.perf_counter()
    log_path = adapter_dir / "train.log"
    with log_path.open("w") as log_file:
        process = subprocess.run(  # noqa: S603 - fixed argv built above
            argv,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            check=False,
            env={**os.environ, **env_override},
        )
    duration = time.perf_counter() - started
    log_text = log_path.read_text()
    result = {
        "status": "succeeded" if process.returncode == 0 else "failed",
        "returncode": process.returncode,
        "duration_s": round(duration, 1),
        "log_path": str(log_path),
        "config": asdict(config),
        "environment_override": env_override,
        **parse_log(log_text),
    }
    if process.returncode != 0:
        result["error_tail"] = log_text[-2000:]
    else:
        result["checkpoint"] = select_best_checkpoint(adapter_dir, result)
    (adapter_dir / "atlas_training.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
