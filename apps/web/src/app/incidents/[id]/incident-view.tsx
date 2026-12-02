"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { api } from "@/lib/api/client";
import { RECORD_SOURCES, WORKFLOW_VARIANTS, type RecordSource, type WorkflowVariant } from "@/lib/api/types";
import { EmptyState, ErrorState, LoadingBlock, QueryBoundary } from "@/components/common/states";
import { Mono, PageHeader, Section, Tag } from "@/components/common/bits";
import { InvestigationsTable } from "@/components/investigations/investigations-table";
import { Pager } from "@/components/common/pager";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fmtDateTime } from "@/lib/format";

const SOURCE_INVENTORY_KEY: Record<RecordSource, string> = {
  logs: "logs",
  spans: "spans",
  metrics: "metrics",
  payments: "payment_attempts",
  ledger: "ledger_entries",
  events: "domain_events",
  snapshots: "state_snapshots",
};

const VARIANT_NOTES: Record<WorkflowVariant, string> = {
  multi_agent_rag_classifier: "Supervisor, specialists, retrieval, validator and the trained classifier.",
  multi_agent_rag: "Supervisor, specialists, retrieval and validator.",
  multi_agent_no_validation: "Multi-agent without the risk validator (ablation).",
  single_agent_rag: "One agent with retrieval. Needs a live model provider.",
  single_agent: "One agent, no retrieval. Needs a live model provider.",
};

export function IncidentView({ id }: { id: string }) {
  const incident = useQuery({ queryKey: ["incident", id], queryFn: () => api.incident(id) });
  const investigations = useQuery({
    queryKey: ["investigations", { incident_id: id }],
    queryFn: () => api.investigations({ incident_id: id, limit: 50 }),
    refetchInterval: 5_000,
  });

  if (incident.isPending) return <LoadingBlock rows={6} />;
  if (incident.error) return <ErrorState error={incident.error} onRetry={() => void incident.refetch()} />;
  const inc = incident.data;

  return (
    <>
      <nav className="mb-3 text-sm text-muted-foreground">
        <Link href="/incidents" className="hover:text-foreground">
          Incidents
        </Link>
        <span aria-hidden> / </span>
        <Mono>{inc.id}</Mono>
      </nav>
      <PageHeader title={inc.title}>
        <p className="text-foreground/80">{inc.description}</p>
        <p className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
          <span>
            Service <Mono className="text-foreground">{inc.service}</Mono>
          </span>
          <span>Reported {fmtDateTime(inc.reported_at)}</span>
          <Tag tone="warn">{inc.reported_severity}</Tag>
          <span>
            Dataset <Mono>{inc.dataset_version}</Mono>
          </span>
        </p>
      </PageHeader>

      <div className="grid gap-10 xl:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="min-w-0 space-y-10">
          <Section title="Investigations">
            <QueryBoundary query={investigations} rows={2}>
              {(page) =>
                page.items.length === 0 ? (
                  <EmptyState title="Not investigated yet">Start an investigation to collect evidence and draft a report.</EmptyState>
                ) : (
                  <InvestigationsTable items={page.items} showIncident={false} />
                )
              }
            </QueryBoundary>
          </Section>

          <Section title="Recorded data" description="The raw records investigators and agents can query.">
            <Tabs defaultValue="logs">
              <TabsList className="flex-wrap">
                {RECORD_SOURCES.map((s) => (
                  <TabsTrigger key={s} value={s}>
                    {s}
                    <span className="ml-1 font-mono text-xs text-muted-foreground">
                      {inc.inventory[SOURCE_INVENTORY_KEY[s]] ?? 0}
                    </span>
                  </TabsTrigger>
                ))}
              </TabsList>
              {RECORD_SOURCES.map((s) => (
                <TabsContent key={s} value={s} className="mt-3">
                  <RecordsTable incidentId={id} source={s} />
                </TabsContent>
              ))}
            </Tabs>
          </Section>
        </div>

        <aside>
          <StartInvestigation incidentId={id} />
        </aside>
      </div>
    </>
  );
}

function StartInvestigation({ incidentId }: { incidentId: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [variant, setVariant] = useState<WorkflowVariant>("multi_agent_rag_classifier");
  const start = useMutation({
    mutationFn: () => api.startInvestigation(incidentId, variant),
    onSuccess: (inv) => {
      void queryClient.invalidateQueries({ queryKey: ["investigations"] });
      router.push(`/investigations/${inv.id}`);
    },
  });

  return (
    <form
      className="space-y-4 rounded-md border border-border bg-surface p-4 xl:sticky xl:top-6"
      onSubmit={(e) => {
        e.preventDefault();
        start.mutate();
      }}
    >
      <h2 className="text-base font-semibold">Start an investigation</h2>
      <div className="space-y-1.5">
        <Label htmlFor="variant">Workflow</Label>
        <Select value={variant} onValueChange={(v) => setVariant(v as WorkflowVariant)}>
          <SelectTrigger id="variant" className="w-full font-mono text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {WORKFLOW_VARIANTS.map((v) => (
              <SelectItem key={v} value={v} className="font-mono text-xs">
                {v}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">{VARIANT_NOTES[variant]}</p>
      </div>
      <p className="text-xs text-muted-foreground">
        The job is queued and picked up by a worker. Run one with <Mono>make worker</Mono> if nothing happens.
      </p>
      <Button type="submit" className="w-full" disabled={start.isPending}>
        <Play className="size-4" aria-hidden />
        {start.isPending ? "Queuing…" : "Start investigation"}
      </Button>
      {start.error && <ErrorState error={start.error} title="Could not start the investigation" />}
    </form>
  );
}

const PAGE_SIZE = 50;

function RecordsTable({ incidentId, source }: { incidentId: string; source: RecordSource }) {
  const [offset, setOffset] = useState(0);
  const records = useQuery({
    queryKey: ["records", incidentId, source, offset],
    queryFn: () => api.incidentRecords(incidentId, source, PAGE_SIZE, offset),
    placeholderData: (prev) => prev,
  });

  return (
    <QueryBoundary query={records}>
      {(page) => {
        if (page.total === 0) return <EmptyState title={`No ${source} recorded for this incident`} />;
        const columns = Array.from(new Set(page.items.flatMap((r) => Object.keys(r))));
        return (
          <div className="space-y-2">
            <div className="max-h-[32rem] overflow-auto rounded-md border border-border">
              <Table>
                <TableHeader className="sticky top-0 bg-surface">
                  <TableRow>
                    {columns.map((c) => (
                      <TableHead key={c} className="font-mono text-xs">
                        {c}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {page.items.map((row, i) => (
                    <TableRow key={String(row.id ?? row.evidence_id ?? i)}>
                      {columns.map((c) => (
                        <TableCell key={c} className="max-w-sm truncate font-mono text-xs" title={cellText(row[c])}>
                          {cellText(row[c])}
                        </TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <Pager offset={offset} limit={PAGE_SIZE} total={page.total} onChange={setOffset} busy={records.isFetching} />
          </div>
        );
      }}
    </QueryBoundary>
  );
}

function cellText(v: unknown): string {
  if (v === null || v === undefined) return "";
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

