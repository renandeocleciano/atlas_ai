"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban } from "lucide-react";
import { api } from "@/lib/api/client";
import { TERMINAL_STATUSES, type InvestigationDetail } from "@/lib/api/types";
import { DemoBanner, Mono, Stat, StatusPill, Tag } from "@/components/common/bits";
import { ErrorState, LoadingBlock } from "@/components/common/states";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fmtCost, fmtDateTime, fmtDuration, fmtInt } from "@/lib/format";
import { useTrace } from "./use-trace";
import { WorkflowGraphView } from "./workflow-graph";
import { LiveTimeline } from "./live-timeline";
import { ReportView } from "./report-view";
import { EvidenceExplorer } from "./evidence-explorer";
import { ApprovalsPanel } from "./approvals-panel";
import { TraceExplorer } from "./trace-explorer";

type TabId = "workflow" | "report" | "evidence" | "approvals" | "trace";

export function Workspace({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const detail = useQuery({
    queryKey: ["investigation", id],
    queryFn: () => api.investigation(id),
    refetchInterval: (q) => (q.state.data && TERMINAL_STATUSES.has(q.state.data.status) ? false : 2_000),
  });
  const status = detail.data?.status;
  const live = status !== undefined && !TERMINAL_STATUSES.has(status);
  const trace = useTrace(id, live);

  const [tab, setTab] = useState<TabId>("workflow");
  const [focusEvidence, setFocusEvidence] = useState<string | null>(null);

  // When the run reaches a terminal state, pull the final graph, trace, evidence and approvals once.
  useEffect(() => {
    if (status && TERMINAL_STATUSES.has(status)) {
      for (const key of ["graph", "trace", "evidence", "approvals"]) {
        void queryClient.invalidateQueries({ queryKey: [key, id] });
      }
    }
  }, [status, id, queryClient]);

  const openEvidence = (evidenceId: string) => {
    setFocusEvidence(evidenceId);
    setTab("evidence");
  };

  if (detail.isPending) return <LoadingBlock rows={8} />;
  if (detail.error) return <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />;
  const inv = detail.data;

  return (
    <div className="space-y-6">
      <WorkspaceHeader inv={inv} live={live} />
      {isDeterministic(inv) && <DemoBanner />}

      <Tabs value={tab} onValueChange={(v) => setTab(v as TabId)}>
        <TabsList className="flex-wrap">
          <TabsTrigger value="workflow">Workflow</TabsTrigger>
          <TabsTrigger value="report">Report</TabsTrigger>
          <TabsTrigger value="evidence">Evidence</TabsTrigger>
          <TabsTrigger value="approvals">Approvals</TabsTrigger>
          <TabsTrigger value="trace">
            Trace
            {trace.data && <span className="ml-1 font-mono text-xs text-muted-foreground">{trace.data.length}</span>}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="workflow" className="mt-4">
          <div className="grid gap-6 2xl:grid-cols-[minmax(0,1fr)_26rem]">
            <WorkflowGraphView id={id} live={live} />
            <LiveTimeline trace={trace} live={live} />
          </div>
        </TabsContent>
        <TabsContent value="report" className="mt-4">
          <ReportView inv={inv} onOpenEvidence={openEvidence} />
        </TabsContent>
        <TabsContent value="evidence" className="mt-4">
          <EvidenceExplorer id={id} live={live} focus={focusEvidence} onFocus={setFocusEvidence} />
        </TabsContent>
        <TabsContent value="approvals" className="mt-4">
          <ApprovalsPanel id={id} status={inv.status} onOpenEvidence={openEvidence} />
        </TabsContent>
        <TabsContent value="trace" className="mt-4">
          <TraceExplorer trace={trace} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function isDeterministic(inv: InvestigationDetail): boolean {
  const provenance = inv.report?.provenance ?? inv.active_models?.provenance ?? [];
  return provenance.some((p) => p.provider === "deterministic");
}

function WorkspaceHeader({ inv, live }: { inv: InvestigationDetail; live: boolean }) {
  const queryClient = useQueryClient();
  const cancel = useMutation({
    mutationFn: () => api.cancelInvestigation(inv.id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["investigation", inv.id] }),
  });
  const budget = useMemo(() => Object.entries(inv.budget ?? {}), [inv.budget]);

  return (
    <header className="space-y-4">
      <nav className="text-sm text-muted-foreground">
        <Link href={`/incidents/${inv.incident_id}`} className="hover:text-foreground">
          <Mono>{inv.incident_id}</Mono>
        </Link>
        <span aria-hidden> / </span>
        investigation
      </nav>
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="font-mono text-xl font-medium">{inv.id}</h1>
          <StatusPill status={inv.status} />
          <Tag>{inv.variant}</Tag>
          <Tag tone={inv.mode === "demo" ? "warn" : "info"}>{inv.mode} mode</Tag>
          {inv.is_partial && <Tag tone="warn">partial report</Tag>}
          {inv.cancel_requested && live && <Tag tone="warn">cancel requested</Tag>}
        </div>
        {live && (
          <Button
            variant="outline"
            onClick={() => cancel.mutate()}
            disabled={cancel.isPending || inv.cancel_requested}
          >
            <Ban className="size-4" aria-hidden />
            {inv.cancel_requested ? "Cancelling…" : "Cancel investigation"}
          </Button>
        )}
      </div>
      {cancel.error && <ErrorState error={cancel.error} title="Could not cancel" />}
      {inv.error && (
        <p role="alert" className="rounded-md border border-danger/40 bg-danger/5 px-3 py-2 font-mono text-xs text-danger">
          {inv.error}
        </p>
      )}

      <dl className="grid grid-cols-2 gap-x-8 gap-y-4 border-y border-border py-4 sm:grid-cols-4 xl:grid-cols-7">
        <Stat label="Created" value={<span className="text-sm">{fmtDateTime(inv.created_at)}</span>} />
        <Stat label="Duration" value={fmtDuration(inv.duration_s)} hint={live ? "still running" : undefined} />
        <Stat label="Tokens" value={fmtInt(inv.total_tokens)} />
        <Stat label="Cost" value={fmtCost(inv.total_cost_usd)} />
        <Stat
          label="Job"
          value={<span className="text-sm">{inv.job ? inv.job.status : "—"}</span>}
          hint={inv.job ? `attempt ${inv.job.attempts} of ${inv.job.max_attempts}` : undefined}
        />
        <Stat
          label="Lease"
          value={<span className="text-sm">{inv.job?.lease_owner ?? "—"}</span>}
          hint={inv.job?.lease_expires_at ? `until ${fmtDateTime(inv.job.lease_expires_at)}` : undefined}
        />
        <Stat label="Requested by" value={<span className="text-sm">{inv.requested_by}</span>} />
      </dl>
      {inv.job?.last_error && (
        <p className="font-mono text-xs text-danger">Last job error: {inv.job.last_error}</p>
      )}
      <details className="text-sm text-muted-foreground">
        <summary className="cursor-pointer select-none hover:text-foreground">Budget and correlation</summary>
        <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 font-mono text-xs">
          <span>correlation_id={inv.correlation_id}</span>
          {budget.map(([k, v]) => (
            <span key={k}>
              {k}={v === null ? "none" : String(v)}
            </span>
          ))}
        </div>
      </details>
    </header>
  );
}
