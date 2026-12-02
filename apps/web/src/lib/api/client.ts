import type {
  Approval,
  Chunk,
  DocumentInfo,
  EvaluationRun,
  EvidenceItem,
  Incident,
  IncidentDetail,
  InvestigationDetail,
  InvestigationSummary,
  ModelsInfo,
  Overview,
  Page,
  RecordSource,
  RetrievalMode,
  RetrievalResponse,
  TraceEvent,
  WorkflowGraph,
  WorkflowVariant,
} from "./types";

export const API_BASE_URL = (process.env.NEXT_PUBLIC_ATLAS_API_URL ?? "http://localhost:8080").replace(/\/$/, "");

/** An error returned by the Atlas API, with its structured code when present. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string | null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type Query = Record<string, string | number | undefined | null | string[]>;

function buildUrl(path: string, query?: Query): string {
  const url = new URL(`${API_BASE_URL}${path}`);
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => url.searchParams.append(key, v));
    else url.searchParams.set(key, String(value));
  }
  return url.toString();
}

async function request<T>(path: string, init?: RequestInit & { query?: Query }): Promise<T> {
  let response: Response;
  try {
    response = await fetch(buildUrl(path, init?.query), {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(`Cannot reach the Atlas API at ${API_BASE_URL}. Is it running (make api)?`, 0, "network");
  }
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    let code: string | null = null;
    try {
      const body = (await response.json()) as { error?: { code: string; message: string }; detail?: unknown };
      if (body.error) {
        message = body.error.message;
        code = body.error.code;
      } else if (body.detail) {
        message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(message, response.status, code);
  }
  return (await response.json()) as T;
}

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  overview: () => request<Overview>("/api/v1/overview"),
  models: () => request<ModelsInfo>("/api/v1/models"),

  incidents: () => request<Incident[]>("/api/v1/incidents"),
  incident: (id: string) => request<IncidentDetail>(`/api/v1/incidents/${encodeURIComponent(id)}`),
  incidentRecords: (id: string, source: RecordSource, limit: number, offset: number) =>
    request<Page<Record<string, unknown>>>(
      `/api/v1/incidents/${encodeURIComponent(id)}/records/${source}`,
      { query: { limit, offset } },
    ),

  investigations: (params: { incident_id?: string; status?: string; limit?: number; offset?: number } = {}) =>
    request<Page<InvestigationSummary>>("/api/v1/investigations", { query: params }),
  investigation: (id: string) => request<InvestigationDetail>(`/api/v1/investigations/${encodeURIComponent(id)}`),
  startInvestigation: (incident_id: string, variant: WorkflowVariant) =>
    post<InvestigationSummary>("/api/v1/investigations", { incident_id, variant }),
  cancelInvestigation: (id: string) =>
    post<{ investigation_id: string; cancel_requested: boolean }>(
      `/api/v1/investigations/${encodeURIComponent(id)}/cancel`,
      {},
    ),
  trace: (id: string, afterSeq: number, limit = 1000) =>
    request<TraceEvent[]>(`/api/v1/investigations/${encodeURIComponent(id)}/trace`, {
      query: { after_seq: afterSeq, limit },
    }),
  graph: (id: string) => request<WorkflowGraph>(`/api/v1/investigations/${encodeURIComponent(id)}/graph`),
  evidence: (id: string, params: { kind?: string; limit?: number; offset?: number; ids?: string[] }) =>
    request<Page<EvidenceItem>>(`/api/v1/investigations/${encodeURIComponent(id)}/evidence`, { query: params }),

  approvals: (investigation_id?: string) => request<Approval[]>("/api/v1/approvals", { query: { investigation_id } }),
  decide: (id: string, approver: string, approve: boolean, note: string | null) =>
    post<Approval>(`/api/v1/approvals/${encodeURIComponent(id)}/decision`, { approver, approve, note }),
  execute: (id: string, actor: string) =>
    post<Approval>(`/api/v1/approvals/${encodeURIComponent(id)}/execute`, { actor }),

  documents: () => request<DocumentInfo[]>("/api/v1/documents"),
  documentChunks: (id: string) => request<Chunk[]>(`/api/v1/documents/${encodeURIComponent(id)}/chunks`),
  chunk: (id: string) => request<Chunk>(`/api/v1/chunks/${encodeURIComponent(id)}`),
  retrieve: (text: string, k: number, mode: RetrievalMode) =>
    post<RetrievalResponse>("/api/v1/retrieval/query", { text, k, mode }),

  evaluations: (kind?: string) => request<EvaluationRun[]>("/api/v1/evaluations", { query: { kind } }),
};
