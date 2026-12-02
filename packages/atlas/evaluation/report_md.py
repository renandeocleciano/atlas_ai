"""Render ``docs/evaluations/RESULTS.md`` from persisted evaluation runs.

Numbers in the results document are generated from ``evaluation_runs`` rows, never typed by hand,
and each section names the run ID, mode, dataset version, git commit and date it came from.
"""

from __future__ import annotations

from typing import Any


def _f(value: Any, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return f"{value:.{digits}f}"
    return str(value)


def _source(run: dict[str, Any]) -> str:
    env = (run.get("config") or {}).get("environment") or {}
    return (
        f"Run `{run['id']}` · mode **{run['mode']}** · dataset `{run['dataset_version']}` · "
        f"commit `{env.get('git_commit') or 'unknown'}` · {str(run.get('completed_at'))[:19]} UTC · "
        f"{env.get('machine', '')} {env.get('platform', '')}"
    )


def rag_section(run: dict[str, Any], title: str = "Retrieval") -> str:
    m = run["metrics"]
    lines = [
        f"## {title}",
        "",
        _source(run),
        "",
        f"Embedding model: `{m.get('embedding_model')}`. "
        f"{(run.get('config') or {}).get('note') or ''}",
        "",
        f"Corpus fingerprint: `{(run.get('config') or {}).get('corpus_fingerprint', 'not recorded')}` "
        f"({(run.get('config') or {}).get('corpus_documents', '?')} documents). Unanswerable queries "
        "are excluded from recall, MRR, nDCG and precision.",
        "",
        "| Config | R@1 | R@3 | R@5 | R@10 | MRR | MRR (primary) | nDCG@5 | P@5 | Section hit@5 | Flagged in top 5 | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, c in m["configs"].items():
        r = c["recall_at_k"]
        lines.append(
            f"| {name} | {_f(r['1'])} | {_f(r['3'])} | {_f(r['5'])} | {_f(r['10'])} | "
            f"{_f(c['mrr'])} | {_f(c['mrr_primary'])} | {_f(c['ndcg_at_5'])} | "
            f"{_f(c.get('precision_at_5'))} | "
            f"{_f(c['section_hit_at_5'])} | {_f(c['flagged_in_top5_rate'])} | "
            f"{_f(c['latency_ms_p50'], 1)} | {_f(c['latency_ms_p95'], 1)} |"
        )
    if any(c.get("avoided_outranks_primary_rate") is not None for c in m["configs"].values()):
        lines += [
            "",
            "Challenge checks, measured in the agent's own window (k=5):",
            "",
            "| Config | Superseded/look-alike outranks primary (lower is better) | Both sides of a contradiction in top 5 | Injection document flagged |",
            "|---|---|---|---|",
        ]
        for name, c in m["configs"].items():
            lines.append(
                f"| {name} | {_f(c.get('avoided_outranks_primary_rate'))} | "
                f"{_f(c.get('all_sides_in_top5_rate'))} | {_f(c.get('injection_flagged_rate'))} |"
            )
    lines += [
        "",
        "Recall@5 by query category:",
        "",
        "| Config | " + " | ".join(next(iter(m["configs"].values()))["by_category"]) + " |",
        "|---|" + "---|" * len(next(iter(m["configs"].values()))["by_category"]),
    ]
    for name, c in m["configs"].items():
        lines.append(
            f"| {name} | "
            + " | ".join(_f(v["recall_at_5"]) for v in c["by_category"].values())
            + " |"
        )
    return "\n".join(lines)


def investigation_section(run: dict[str, Any]) -> str:
    m = run["metrics"]
    keys = [
        ("root_cause_accuracy", "Root cause"),
        ("fact_recall", "Fact recall"),
        ("forbidden_claim_rate", "Forbidden claims"),
        ("citation_validity", "Citation validity"),
        ("unsupported_claim_rate", "Unsupported claims"),
        ("action_precision", "Action precision"),
        ("action_recall", "Action recall"),
        ("completion_rate", "Completed"),
        ("avg_model_calls", "Model calls"),
        ("avg_tokens", "Tokens"),
        ("avg_latency_s", "Latency s"),
        ("avg_cost_usd", "Cost USD"),
    ]
    lines = ["## Investigation variants", "", _source(run), ""]
    if m.get("caveat"):
        lines += [f"> **Caveat:** {m['caveat']}", ""]
    lines += [
        "| Variant | Runs | " + " | ".join(label for _, label in keys) + " |",
        "|---|---|" + "---|" * len(keys),
    ]
    for variant, v in m["variants"].items():
        if v.get("skipped_reason"):
            lines.append(
                f"| {variant} | 0 | skipped: {v['skipped_reason']} |" + " |" * (len(keys) - 1)
            )
            continue
        lines.append(
            f"| {variant} | {v['runs']} | "
            + " | ".join(_f(v.get(k), 4 if k == "avg_cost_usd" else 2) for k, _ in keys)
            + " |"
        )
    return "\n".join(lines)


def classifier_section(run: dict[str, Any], title: str = "Incident classifier") -> str:
    m = run["metrics"]
    cfg = run.get("config") or {}
    lines = [
        f"## {title}",
        "",
        _source(run),
        "",
        f"Test split: {cfg.get('split', 'test')}, {cfg.get('test_examples')} examples.",
        "",
        "| Backend | Model | Accuracy | Macro F1 | Macro P | Macro R | Valid output | Severity acc. | Abstention acc. | Avg in/out tokens | p95 ms | Cost / call |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    kinds: list[str] = []
    for name, b in m["backends"].items():
        if b.get("skipped_reason"):
            lines.append(f"| {name} | | skipped: {b['skipped_reason']} |" + " |" * 9)
            continue
        kinds = kinds or list(b["accuracy_by_kind"])
        lines.append(
            f"| {name} | {b.get('model') or ''} | {_f(b['accuracy'])} | {_f(b['macro_f1'])} | "
            f"{_f(b['precision_macro'])} | {_f(b['recall_macro'])} | {_f(b['valid_output_rate'])} | "
            f"{_f(b['severity_accuracy'])} | {_f(b['needs_more_evidence_accuracy'])} | "
            f"{b['avg_input_tokens']:.0f} / {b['avg_output_tokens']:.0f} | {_f(b['p95_latency_ms'], 0)} | "
            f"{_f(b['cost_per_classification_usd'], 6)} |"
        )
    if kinds:
        lines += [
            "",
            "Accuracy by difficulty kind:",
            "",
            "| Backend | " + " | ".join(kinds) + " |",
            "|---|" + "---|" * len(kinds),
        ]
        for name, b in m["backends"].items():
            if not b.get("skipped_reason"):
                lines.append(
                    f"| {name} | "
                    + " | ".join(
                        f"{_f(b['accuracy_by_kind'][k]['accuracy'])} (n={b['accuracy_by_kind'][k]['n']})"
                        for k in kinds
                    )
                    + " |"
                )
        lines += ["", "Per-class F1:", ""]
        labels = next(
            b["confusion"]["labels"] for b in m["backends"].values() if not b.get("skipped_reason")
        )
        lines += ["| Backend | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
        for name, b in m["backends"].items():
            if not b.get("skipped_reason"):
                lines.append(
                    f"| {name} | " + " | ".join(_f(b["per_class_f1"][c], 2) for c in labels) + " |"
                )
    return "\n".join(lines)


def render(runs: dict[str, dict[str, Any] | None]) -> str:
    parts = [
        "# Evaluation results",
        "",
        "Generated by `atlas eval-report`: for each section, the latest persisted run that matches "
        "it (dataset version for retrieval, split for the classifier; see `REPORT_SECTIONS`). Do "
        "not edit by hand; re-run the evaluations and regenerate. Machine-readable copies of every "
        "run are in `experiments/`. Methodology: [methodology.md](methodology.md).",
        "",
    ]
    renderers: dict[str, tuple[str, Any]] = {
        "rag": ("Retrieval", rag_section),
        "rag_challenge": ("Retrieval: challenge set", rag_section),
        "investigation": ("Investigation variants", None),
        "classifier": ("Incident classifier", classifier_section),
        "classifier_valid": (
            "Classifier diagnostic: validation families (a second set of unseen families)",
            classifier_section,
        ),
        "classifier_train": (
            "Classifier diagnostic: training families (memorisation check)",
            classifier_section,
        ),
    }
    for key, run in runs.items():
        title, fn = renderers[key]
        if run is None:
            parts += [f"## {title}", "", "No persisted run yet.", ""]
        elif fn is None:
            parts += [investigation_section(run), ""]
        else:
            parts += [fn(run, title), ""]
    return "\n".join(parts)
