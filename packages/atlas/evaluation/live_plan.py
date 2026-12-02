"""Dry run for the live evaluation: what would it call, and what could it cost?

The dry run executes the **real** workflow (same graph, prompts, tools, routing table and price
table as a live run) for every variant and scenario, but every provider is replaced by an
``EstimatingProvider`` that never touches the network:

* answers come from the deterministic demo policies (and, for the single-agent baseline, a scripted
  three-step tool trajectory), so the workflow takes a realistic path;
* input tokens are estimated from the actual prompt sent (characters / 4);
* output tokens are taken at the request's ``max_output_tokens`` cap, i.e. an upper bound
  (reasoning models bill hidden reasoning tokens as output, and the cap bounds those too);
* cost is computed by the gateway's normal price table for the *live* model each task routes to.

Not modelled: retries, schema-repair attempts and fallbacks (each adds at most one call of the same
size), and a live model choosing different paths (e.g. a second supervisor round, or a single agent
using all 6 steps). The evaluation-wide ceilings, not this estimate, are what bound spending.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from atlas.agents.contracts import ConsolidationOutput, SingleAgentStep, ToolCallRequest
from atlas.agents.policies import DEMO_POLICIES
from atlas.model_gateway.gateway import ModelGateway, RetryPolicy, RoutingTable
from atlas.model_gateway.pricing import PriceTable
from atlas.model_gateway.providers.local import HashEmbedder
from atlas.model_gateway.types import ModelRequest, ProviderResponse, TaskType, Usage
from atlas.shared.config import Settings

CHARS_PER_TOKEN = 4  # Rough average for English and JSON; stated in every plan.

_SINGLE_AGENT_SCRIPT: list[list[ToolCallRequest]] = [
    [
        ToolCallRequest(tool="get_payment_attempts", arguments={}),
        ToolCallRequest(tool="get_ledger_entries", arguments={}),
        ToolCallRequest(tool="search_logs", arguments={"level": "ERROR"}),
        ToolCallRequest(tool="get_domain_events", arguments={}),
    ],
    [
        ToolCallRequest(tool="get_trace_spans", arguments={}),
        ToolCallRequest(tool="get_metrics", arguments={}),
        ToolCallRequest(tool="get_state_snapshots", arguments={}),
        ToolCallRequest(tool="search_documents", arguments={"query": "incident runbook"}),
    ],
]


def _single_agent_step(request: ModelRequest) -> BaseModel:
    step = int(request.context.get("step", 1))
    if step <= len(_SINGLE_AGENT_SCRIPT):
        return SingleAgentStep(
            thought="collect evidence", tool_calls=_SINGLE_AGENT_SCRIPT[step - 1]
        )
    return SingleAgentStep(thought="answer", final=ConsolidationOutput(hypotheses=[]))


Policy = Callable[[ModelRequest], BaseModel]
DRY_RUN_POLICIES: dict[TaskType, Policy] = {
    **DEMO_POLICIES,
    TaskType.SINGLE_AGENT_INVESTIGATION: _single_agent_step,
}


class EstimatingProvider:
    """Stands in for a live provider. Never makes a network call."""

    def __init__(self, name: str) -> None:
        self.name = name

    def generate(self, request: ModelRequest, model: str, timeout_s: float) -> ProviderResponse:
        answer = DRY_RUN_POLICIES[request.task](request)
        prompt_chars = len(request.prompt) + len(request.system)
        usage = Usage(
            input_tokens=-(-prompt_chars // CHARS_PER_TOKEN),
            output_tokens=request.max_output_tokens,
        )
        return ProviderResponse(text=answer.model_dump_json(), usage=usage, model=model)


def estimating_gateway(settings: Settings) -> ModelGateway:
    """The live routing and price tables with network-free providers."""
    routing = RoutingTable.load(settings.routing_file, "live")
    providers = {name: EstimatingProvider(name) for name in ("openai", "gemini", "deterministic")}
    return ModelGateway(
        providers=providers,  # type: ignore[arg-type]
        routing=routing,
        prices=PriceTable.load(settings.pricing_file),
        retry=RetryPolicy(max_attempts=1),
        timeout_s=settings.model_timeout_seconds,
        embedders={"local": HashEmbedder()},
    )


def prompt_version() -> str:
    """Hash of the files that define what models are asked. Recorded with every run."""
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for rel in ("agents/prompts.py", "agents/contracts.py", "fine_tuning/prompting.py"):
        digest.update((root / rel).read_bytes())
    return digest.hexdigest()[:12]


def summarise(
    per_run: list[dict[str, Any]], repeats: int, per_investigation_cap_usd: float
) -> dict[str, Any]:
    variants: dict[str, dict[str, Any]] = {}
    for r in per_run:
        v = variants.setdefault(
            r["variant"],
            {
                "scenarios": 0,
                "model_calls": 0,
                "input_tokens": 0,
                "output_tokens_cap": 0,
                "cost_usd": 0.0,
                "unpriced_calls": 0,
                "models": set(),
            },
        )
        v["scenarios"] += 1
        v["model_calls"] += r["model_calls"]
        v["input_tokens"] += r["input_tokens"]
        v["output_tokens_cap"] += r["output_tokens"]
        v["unpriced_calls"] += r["unpriced_calls"]
        v["models"] |= set(r["models"])
        if r["cost_usd"] is None:
            v["cost_usd"] = None
        elif v["cost_usd"] is not None:
            v["cost_usd"] += r["cost_usd"]
    total_cost: float | None = 0.0
    total_calls = 0
    n_investigations = 0
    for v in variants.values():
        v["models"] = sorted(v["models"])
        for key in ("model_calls", "input_tokens", "output_tokens_cap"):
            v[f"{key}_per_investigation"] = round(v[key] / max(v["scenarios"], 1), 1)
        v["investigations"] = v["scenarios"] * repeats
        v["estimated_cost_usd"] = (
            None if v["cost_usd"] is None else round(v["cost_usd"] * repeats, 4)
        )
        total_calls += v["model_calls"] * repeats
        n_investigations += v["investigations"]
        if v["estimated_cost_usd"] is None or total_cost is None:
            total_cost = None
        else:
            total_cost += v["estimated_cost_usd"]
    return {
        "variants": variants,
        "repeats": repeats,
        "investigations": n_investigations,
        "estimated_model_calls": total_calls,
        "estimated_cost_usd": None if total_cost is None else round(total_cost, 4),
        "worst_case_cost_usd": round(n_investigations * per_investigation_cap_usd, 2),
        "assumptions": {
            "input_tokens": f"prompt characters / {CHARS_PER_TOKEN}",
            "output_tokens": "request max_output_tokens (upper bound)",
            "not_modelled": "retries, repair attempts, fallbacks, extra rounds or steps chosen by a live model",
            "worst_case": "investigations x per-investigation cost budget",
        },
    }
