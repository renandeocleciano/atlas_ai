import type { TraceEvent } from "@/lib/api/types";

/** One-line description of a trace event, built only from its persisted fields. */
export function describeEvent(e: TraceEvent): string {
  const p = e.payload ?? {};
  switch (e.event_type) {
    case "node_started":
      return `${e.node} started`;
    case "node_completed":
      return `${e.node} completed`;
    case "node_failed":
      return `${e.node} failed: ${String(p.error ?? "")}`;
    case "tool_call":
      return `${String(p.tool ?? "tool")} → ${p.records ?? "?"} records${p.truncated ? " (truncated)" : ""}${p.error ? ` — ${String(p.error)}` : ""}`;
    case "model_call":
      return `${String(p.task ?? "model call")} via ${e.provider ?? "?"}/${e.model ?? "?"}${p.fallback_from ? ` (fallback from ${String(p.fallback_from)})` : ""}${p.error ? ` — ${String(p.error)}` : ""}`;
    case "retrieval": {
      const results = Array.isArray(p.results) ? p.results : [];
      return `retrieved ${results.length} chunk(s) for “${String(p.query ?? "")}”`;
    }
    case "grounding": {
      const acc = Array.isArray(p.accepted) ? p.accepted.length : 0;
      const rej = Array.isArray(p.rejected) ? p.rejected.length : 0;
      return `grounding check: ${acc} accepted, ${rej} rejected`;
    }
    case "state_transition":
      return p.error ? `attempt failed: ${String(p.error)}` : `status → ${String(p.to ?? "?")}`;
    case "budget":
      return `budget: ${JSON.stringify(p)}`;
    case "retry":
      return p.resumed_from_checkpoint
        ? `resumed from checkpoint at ${JSON.stringify(p.pending_nodes ?? [])}`
        : `retry ${JSON.stringify(p)}`;
    default:
      return e.event_type;
  }
}

export const EVENT_TONE: Record<string, string> = {
  node_started: "text-muted-foreground",
  node_completed: "text-ok",
  node_failed: "text-danger",
  tool_call: "text-info",
  model_call: "text-recommendation",
  retrieval: "text-fact",
  grounding: "text-hypothesis",
  state_transition: "text-foreground",
  budget: "text-warn",
  retry: "text-warn",
};
