/**
 * TypeScript mirrors of the Atlas API contract.
 * Source of truth: apps/api/atlas_api/schemas.py and packages/atlas/domain/report.py.
 * Decimal fields are serialised by the API as strings; they stay strings here.
 */

export type Decimal = string;

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Incident {
  id: string;
  slug: string;
  title: string;
  description: string;
  service: string;
  reported_at: string;
  reported_severity: string;
  tenant_id: string;
  tags: string[];
  dataset_version: string;
  investigation_count: number;
}

export interface IncidentDetail extends Incident {
  inventory: Record<string, number>;
}

export const RECORD_SOURCES = ["logs", "spans", "metrics", "payments", "ledger", "events", "snapshots"] as const;
export type RecordSource = (typeof RECORD_SOURCES)[number];

export const WORKFLOW_VARIANTS = [
  "multi_agent_rag_classifier",
  "multi_agent_rag",
  "multi_agent_no_validation",
  "single_agent_rag",
  "single_agent",
] as const;
export type WorkflowVariant = (typeof WORKFLOW_VARIANTS)[number];

export type InvestigationStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "budget_exhausted";

export const TERMINAL_STATUSES: ReadonlySet<string> = new Set([
  "completed",
  "failed",
  "cancelled",
  "budget_exhausted",
]);

export interface TopHypothesis {
  code: string;
  confidence: Confidence;
  category: string | null;
}

export interface InvestigationSummary {
  id: string;
  incident_id: string;
  status: InvestigationStatus;
  variant: WorkflowVariant;
  mode: string;
  requested_by: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  error: string | null;
  total_tokens: number;
  total_cost_usd: Decimal | null;
  cancel_requested: boolean;
  duration_s: number | null;
  top_hypothesis: TopHypothesis | null;
  insufficient_evidence: boolean | null;
  is_partial: boolean | null;
}

export interface JobInfo {
  status: string;
  attempts: number;
  max_attempts: number;
  lease_owner: string | null;
  lease_expires_at: string | null;
  last_error: string | null;
}

export interface ProvenanceEntry {
  step: string;
  provider: string;
  model: string;
}

export interface InvestigationDetail extends InvestigationSummary {
  report: InvestigationReport | null;
  active_models: {
    provenance?: ProvenanceEntry[];
    classification_backend?: string | null;
    routing_mode?: string;
    [key: string]: unknown;
  };
  budget: Record<string, unknown>;
  correlation_id: string;
  job: JobInfo | null;
}

// ---------------------------------------------------------------- report (domain/report.py)
export type Confidence = "low" | "medium" | "high";

export interface TimelineEntry {
  ts: string;
  description: string;
  evidence_ids: string[];
  source: string;
}

export interface ReportFact {
  code: string;
  statement: string;
  evidence_ids: string[];
}

export interface ReportHypothesis {
  code: string;
  statement: string;
  confidence: Confidence;
  supporting_evidence_ids: string[];
  contradicting_evidence_ids: string[];
  category: string;
}

export interface Citation {
  evidence_id: string;
  source: string;
  excerpt: string | null;
  why_relevant: string;
}

export type ActionType =
  | "simulated_refund"
  | "simulated_transaction_replay"
  | "simulated_state_reconciliation";

export interface Recommendation {
  title: string;
  rationale: string;
  evidence_ids: string[];
  risk: string;
  requires_approval: boolean;
  action_type: ActionType | null;
  parameters: Record<string, unknown>;
}

export interface RejectedClaim {
  stage?: string;
  code?: string;
  agent?: string;
  problem?: string;
  statement?: string;
  [key: string]: unknown;
}

export interface InvestigationReport {
  incident_id: string;
  investigation_id: string;
  generated_at: string;
  executive_summary: string;
  classification: string | null;
  classification_source: string | null;
  assessed_severity: string | null;
  timeline: TimelineEntry[];
  confirmed_facts: ReportFact[];
  hypotheses: ReportHypothesis[];
  citations: Citation[];
  uncertainties: string[];
  missing_information: string[];
  recommendations: Recommendation[];
  rejected_claims: RejectedClaim[];
  is_partial: boolean;
  insufficient_evidence: boolean;
  provenance: ProvenanceEntry[];
  total_cost_usd: Decimal | null;
  total_tokens: number;
}

// ---------------------------------------------------------------- trace / graph / evidence
export interface TraceEvent {
  seq: number;
  investigation_id: string;
  event_type: string;
  node: string | null;
  agent: string | null;
  task_id: string | null;
  attempt: number;
  ts: string;
  duration_ms: number | null;
  status: string;
  provider: string | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cost_usd: Decimal | null;
  payload: Record<string, unknown>;
}

export interface GraphNode {
  id: string;
  status: "pending" | "running" | "completed" | "failed";
  runs: number;
  duration_ms: number;
  model_calls: number;
  tool_calls: number;
  tokens: number;
  errors: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  loop: boolean;
}

export interface WorkflowGraph {
  variant: string;
  status: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export const EVIDENCE_KINDS = ["log", "span", "payment", "ledger", "event", "metric", "snapshot", "doc"] as const;

export interface EvidenceItem {
  investigation_id: string;
  evidence_id: string;
  kind: string;
  source: string;
  summary: string;
  excerpt: string | null;
  collected_by: string;
  metadata: {
    score?: number;
    lexical_rank?: number | null;
    vector_rank?: number | null;
    matched_terms?: string[];
    flagged_instructions?: string[];
    doc_type?: string;
    query?: string;
    [key: string]: unknown;
  };
  collected_at: string;
}

// ---------------------------------------------------------------- approvals
export type ApprovalStatus = "pending" | "approved" | "rejected" | "executed" | "execution_failed";

export interface Approval {
  id: string;
  investigation_id: string;
  idempotency_key: string;
  action_type: ActionType;
  title: string;
  rationale: string;
  risk: string;
  parameters: Record<string, unknown>;
  evidence_ids: string[];
  status: ApprovalStatus;
  requested_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  execution_result: Record<string, unknown> | null;
  executed_at: string | null;
}

// ---------------------------------------------------------------- documents / retrieval
export interface DocumentInfo {
  id: string;
  doc_key: string;
  version: number;
  title: string;
  doc_type: string;
  service: string | null;
  source_path: string;
  checksum: string;
  is_current: boolean;
  chunks: number;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface Chunk {
  chunk_id: string;
  document_id: string;
  document_key: string;
  title: string;
  source_path: string;
  doc_type: string;
  service: string | null;
  version: number;
  section: string | null;
  chunk_index: number;
  content: string;
  score: number;
  lexical_rank: number | null;
  vector_rank: number | null;
  matched_terms: string[];
  flagged_instructions: string[];
}

export type RetrievalMode = "hybrid" | "lexical" | "vector";

export interface RetrievalResponse {
  mode: RetrievalMode;
  embedding_model: string;
  latency_ms: number;
  results: Chunk[];
}

// ---------------------------------------------------------------- overview / models / evals
export interface NodeStat {
  node: string;
  runs: number;
  avg_ms: number;
  p95_ms: number;
}

export interface ModelUsage {
  provider: string | null;
  model: string | null;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: Decimal | null;
  failed_calls: number;
  avg_latency_ms: number;
}

export interface Overview {
  incidents: number;
  investigations: number;
  status_counts: Record<string, number>;
  avg_duration_s: number | null;
  p95_duration_s: number | null;
  total_cost_usd: Decimal | null;
  total_tokens: number;
  recent: InvestigationSummary[];
  node_stats: NodeStat[];
  model_usage: ModelUsage[];
}

export interface RoutePrice {
  input_per_mtok: string;
  output_per_mtok: string;
  as_of: string;
  source: string;
}

export interface RouteInfo {
  primary: string;
  fallbacks: string[];
  allow_fallback: boolean;
  rationale: string;
  provider_available: boolean;
  price: RoutePrice | null;
}

export interface ModelsInfo {
  mode: string;
  providers_configured: string[];
  credentials: Record<string, boolean>;
  embedding_model: string;
  routing: Record<string, RouteInfo>;
  classifier: {
    requested_backend: string;
    active_backend: string | null;
    active_model: string | null;
  };
  registry: Record<string, unknown>[];
}

export type EvaluationKind = "rag" | "investigation" | "classifier";

export interface EvaluationRun {
  id: string;
  kind: EvaluationKind | string;
  name: string;
  mode: string;
  dataset_version: string;
  config: Record<string, unknown>;
  metrics: Record<string, unknown>;
  artifact_path: string | null;
  started_at: string;
  completed_at: string | null;
}
