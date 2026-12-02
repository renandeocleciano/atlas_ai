"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "@/lib/api/client";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { Mono, PageHeader, Section, Stat, StatusPill } from "@/components/common/bits";
import { InvestigationsTable } from "@/components/investigations/investigations-table";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtCost, fmtDuration, fmtInt, fmtMs } from "@/lib/format";
import { CHART } from "@/lib/chart";

export default function OverviewPage() {
  const overview = useQuery({ queryKey: ["overview"], queryFn: api.overview, refetchInterval: 10_000 });

  return (
    <>
      <PageHeader title="Overview">
        Investigations persisted by the Atlas API. Figures are computed from stored runs and trace events; nothing
        here is estimated.
      </PageHeader>
      <QueryBoundary query={overview} rows={8}>
        {(o) => (
          <div className="space-y-10">
            <dl className="grid grid-cols-2 gap-x-8 gap-y-5 border-y border-border py-5 sm:grid-cols-3 lg:grid-cols-6">
              <Stat label="Incidents" value={fmtInt(o.incidents)} />
              <Stat label="Investigations" value={fmtInt(o.investigations)} />
              <Stat label="Mean duration" value={fmtDuration(o.avg_duration_s)} />
              <Stat label="p95 duration" value={fmtDuration(o.p95_duration_s)} />
              <Stat label="Tokens" value={fmtInt(o.total_tokens)} />
              <Stat
                label="Model spend"
                value={fmtCost(o.total_cost_usd)}
                hint={o.total_cost_usd === null ? "Some calls had no price" : undefined}
              />
            </dl>

            {Object.keys(o.status_counts).length > 0 && (
              <div className="flex flex-wrap gap-2" aria-label="Investigations by status">
                {Object.entries(o.status_counts).map(([status, n]) => (
                  <span key={status} className="flex items-center gap-1.5 text-sm">
                    <StatusPill status={status} />
                    <span className="font-mono tabular-nums">{n}</span>
                  </span>
                ))}
              </div>
            )}

            <Section title="Recent investigations">
              {o.recent.length === 0 ? (
                <EmptyState
                  title="No investigations yet"
                  action={
                    <Link href="/incidents" className="text-sm text-primary hover:underline">
                      Open an incident to start one
                    </Link>
                  }
                />
              ) : (
                <InvestigationsTable items={o.recent} />
              )}
            </Section>

            <div className="grid gap-10 xl:grid-cols-2">
              <Section title="Node latency" description="Mean and p95 wall time per workflow node, across all runs.">
                {o.node_stats.length === 0 ? (
                  <EmptyState title="No node timings recorded yet" />
                ) : (
                  <div className="h-72 rounded-md border border-border p-3">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={o.node_stats} margin={{ left: 0, right: 8, top: 8 }}>
                        <CartesianGrid stroke={CHART.grid} vertical={false} />
                        <XAxis dataKey="node" tick={CHART.tick} stroke={CHART.axis} />
                        <YAxis tick={CHART.tick} stroke={CHART.axis} unit=" ms" width={70} />
                        <Tooltip
                          contentStyle={CHART.tooltip}
                          cursor={{ fill: "rgba(255,255,255,0.04)" }}
                          formatter={(v) => fmtMs(Number(v))}
                        />
                        <Legend wrapperStyle={{ fontSize: 12 }} />
                        <Bar dataKey="avg_ms" name="mean" fill={CHART.series[0]} radius={[2, 2, 0, 0]} />
                        <Bar dataKey="p95_ms" name="p95" fill={CHART.series[1]} radius={[2, 2, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </Section>

              <Section title="Model usage" description="Every model call recorded in trace events.">
                {o.model_usage.length === 0 ? (
                  <EmptyState title="No model calls recorded yet" />
                ) : (
                  <div className="overflow-x-auto rounded-md border border-border">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Provider / model</TableHead>
                          <TableHead className="text-right">Calls</TableHead>
                          <TableHead className="text-right">Failed</TableHead>
                          <TableHead className="text-right">Tokens in / out</TableHead>
                          <TableHead className="text-right">Mean latency</TableHead>
                          <TableHead className="text-right">Cost</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {o.model_usage.map((m) => (
                          <TableRow key={`${m.provider}/${m.model}`}>
                            <TableCell>
                              <Mono>
                                {m.provider ?? "?"}/{m.model ?? "?"}
                              </Mono>
                            </TableCell>
                            <TableCell className="text-right font-mono">{fmtInt(m.calls)}</TableCell>
                            <TableCell className="text-right font-mono">{fmtInt(m.failed_calls)}</TableCell>
                            <TableCell className="text-right font-mono">
                              {fmtInt(m.input_tokens)} / {fmtInt(m.output_tokens)}
                            </TableCell>
                            <TableCell className="text-right font-mono">{fmtMs(m.avg_latency_ms)}</TableCell>
                            <TableCell className="text-right font-mono">{fmtCost(m.cost_usd)}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </Section>
            </div>
          </div>
        )}
      </QueryBoundary>
    </>
  );
}
