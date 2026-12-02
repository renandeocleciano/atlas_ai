"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "@/lib/api/client";
import type { EvaluationRun } from "@/lib/api/types";
import { JsonView, Mono, PageHeader, Section, Tag } from "@/components/common/bits";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { CHART } from "@/lib/chart";
import { fmtDateTime, fmtNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

/*
 * Evaluation metrics have no fixed schema in the API (EvaluationRun.metrics is a free-form object),
 * so everything below reads them defensively: numbers are shown as measured, anything missing is
 * shown as missing, and a run that reports skipped_reason shows the reason instead of numbers.
 */

type NumericMap = Record<string, number>;

function numericEntries(obj: unknown): NumericMap {
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return {};
  return Object.fromEntries(
    Object.entries(obj as Record<string, unknown>).filter(
      (e): e is [string, number] => typeof e[1] === "number" && Number.isFinite(e[1]),
    ),
  );
}

interface Grouped {
  key: string;
  groups: Record<string, NumericMap>;
  skipped: Record<string, string>;
}

/** Keys whose value is an object of objects with numbers: e.g. variants -> variant -> metric. */
function groupedEntries(metrics: Record<string, unknown>): Grouped[] {
  const out: Grouped[] = [];
  for (const [key, value] of Object.entries(metrics)) {
    if (!value || typeof value !== "object" || Array.isArray(value) || key === "confusion" || key === "confusion_matrix")
      continue;
    const groups: Record<string, NumericMap> = {};
    const skipped: Record<string, string> = {};
    for (const [name, inner] of Object.entries(value as Record<string, unknown>)) {
      if (!inner || typeof inner !== "object" || Array.isArray(inner)) continue;
      const reason = (inner as Record<string, unknown>).skipped_reason;
      if (typeof reason === "string") skipped[name] = reason;
      else {
        const nums = numericEntries(inner);
        if (Object.keys(nums).length > 0) groups[name] = nums;
      }
    }
    if (Object.keys(groups).length || Object.keys(skipped).length) out.push({ key, groups, skipped });
  }
  return out;
}

interface Confusion {
  path: string;
  labels: string[];
  columns: string[];
  matrix: number[][];
}

function isMatrix(m: unknown): m is number[][] {
  return Array.isArray(m) && m.every((r) => Array.isArray(r) && r.every((x) => typeof x === "number"));
}

/** Every confusion matrix stored anywhere in the metrics: {labels, columns?, matrix}. */
function findConfusions(value: unknown, path = "", depth = 0): Confusion[] {
  if (!value || typeof value !== "object" || Array.isArray(value) || depth > 4) return [];
  const o = value as Record<string, unknown>;
  if (isMatrix(o.matrix) && Array.isArray(o.labels)) {
    const labels = o.labels.map(String);
    const columns = Array.isArray(o.columns) ? o.columns.map(String) : labels;
    const ok = o.matrix.length === labels.length && o.matrix.every((r) => r.length === columns.length);
    return ok ? [{ path, labels, columns, matrix: o.matrix }] : [];
  }
  return Object.entries(o).flatMap(([k, v]) => findConfusions(v, path ? `${path}.${k}` : k, depth + 1));
}

export default function EvaluationsPage() {
  const runs = useQuery({ queryKey: ["evaluations"], queryFn: () => api.evaluations() });
  return (
    <>
      <PageHeader title="Evaluations">
        Results of evaluation runs that actually executed and were persisted. Nothing is shown for a run that did not
        happen.
      </PageHeader>
      <QueryBoundary query={runs}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No evaluation runs recorded">
              Run <Mono>make evaluate</Mono> to execute the free, deterministic RAG, investigation and classifier
              evaluations. Results appear here once they are stored.
            </EmptyState>
          ) : (
            <RunsView runs={items} />
          )
        }
      </QueryBoundary>
    </>
  );
}

function RunsView({ runs }: { runs: EvaluationRun[] }) {
  const kinds = useMemo(() => Array.from(new Set(runs.map((r) => r.kind))).sort(), [runs]);
  const [kind, setKind] = useState(kinds[0] ?? "");
  const visible = runs.filter((r) => r.kind === kind);

  return (
    <div className="space-y-8">
      <Tabs value={kind} onValueChange={setKind}>
        <TabsList>
          {kinds.map((k) => (
            <TabsTrigger key={k} value={k}>
              {k}
              <span className="ml-1 font-mono text-xs text-muted-foreground">{runs.filter((r) => r.kind === k).length}</span>
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
      {visible.map((run) => (
        <RunCard key={run.id} run={run} />
      ))}
    </div>
  );
}

function RunCard({ run }: { run: EvaluationRun }) {
  const metrics = (run.metrics ?? {}) as Record<string, unknown>;
  const skipped = typeof metrics.skipped_reason === "string" ? metrics.skipped_reason : null;
  const flat = numericEntries(metrics);
  const grouped = groupedEntries(metrics);
  const confusions = findConfusions(metrics);
  const ratioKeys = Object.keys(flat).filter((k) => flat[k] >= 0 && flat[k] <= 1);

  return (
    <Section
      title={run.name}
      description={
        <span className="flex flex-wrap items-center gap-2">
          <Mono>{run.id}</Mono>
          <Tag tone={run.mode === "demo" ? "warn" : "info"}>{run.mode} mode</Tag>
          <Tag>dataset {run.dataset_version}</Tag>
          <span>
            {fmtDateTime(run.started_at)}
            {run.completed_at ? "" : ", not completed"}
          </span>
        </span>
      }
      className="rounded-md border border-border p-4"
    >
      {skipped ? (
        <p className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-sm text-warn">
          Skipped: {skipped}
        </p>
      ) : (
        <div className="space-y-6">
          {Object.keys(flat).length > 0 && (
            <div className="grid gap-6 lg:grid-cols-2">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Metric</TableHead>
                    <TableHead className="text-right">Value</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {Object.entries(flat).map(([k, v]) => (
                    <TableRow key={k}>
                      <TableCell className="font-mono text-xs">{k}</TableCell>
                      <TableCell className="text-right font-mono text-xs">{fmtNumber(v)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {ratioKeys.length > 1 && (
                <div className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={ratioKeys.map((k) => ({ metric: k, value: flat[k] }))} layout="vertical" margin={{ left: 16 }}>
                      <CartesianGrid stroke={CHART.grid} horizontal={false} />
                      <XAxis type="number" domain={[0, 1]} tick={CHART.tick} stroke={CHART.axis} />
                      <YAxis type="category" dataKey="metric" tick={CHART.tick} stroke={CHART.axis} width={130} />
                      <Tooltip contentStyle={CHART.tooltip} formatter={(v) => fmtNumber(Number(v))} />
                      <Bar dataKey="value" fill={CHART.series[0]} radius={[0, 2, 2, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          )}

          {grouped.map((g) => (
            <GroupedMetrics key={g.key} data={g} />
          ))}

          {confusions.map((c) => (
            <ConfusionMatrix key={c.path} data={c} />
          ))}

          {Object.keys(flat).length === 0 && grouped.length === 0 && confusions.length === 0 && (
            <p className="text-sm text-muted-foreground">This run stored no numeric metrics.</p>
          )}
        </div>
      )}
      <details className="text-sm">
        <summary className="cursor-pointer text-muted-foreground hover:text-foreground">Config and raw metrics</summary>
        <div className="mt-2 grid gap-3 lg:grid-cols-2">
          <JsonView value={run.config} />
          <JsonView value={run.metrics} />
        </div>
        {run.artifact_path && (
          <p className="mt-2 text-xs text-muted-foreground">
            Artifact <Mono>{run.artifact_path}</Mono>
          </p>
        )}
      </details>
    </Section>
  );
}

function GroupedMetrics({ data }: { data: Grouped }) {
  const names = Object.keys(data.groups);
  const metricNames = Array.from(new Set(Object.values(data.groups).flatMap((g) => Object.keys(g))));
  // Only 0..1 metrics share an axis; others (latency, tokens) stay in the table.
  const ratioMetrics = metricNames.filter((m) =>
    names.every((n) => data.groups[n][m] === undefined || (data.groups[n][m] >= 0 && data.groups[n][m] <= 1)),
  );
  const chartData = names.map((group) => ({
    group,
    ...Object.fromEntries(ratioMetrics.map((m) => [m, data.groups[group][m]])),
  }));
  return (
    <div className="space-y-3">
      <h3 className="font-mono text-sm">{data.key}</h3>
      {names.length > 0 && ratioMetrics.length > 0 && (
        <div className="h-72">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={chartData} margin={{ top: 8 }}>
              <CartesianGrid stroke={CHART.grid} vertical={false} />
              <XAxis dataKey="group" tick={CHART.tick} stroke={CHART.axis} />
              <YAxis domain={[0, 1]} tick={CHART.tick} stroke={CHART.axis} />
              <Tooltip contentStyle={CHART.tooltip} formatter={(v) => fmtNumber(Number(v))} cursor={{ fill: "rgba(255,255,255,0.04)" }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              {ratioMetrics.map((m, i) => (
                <Bar key={m} dataKey={m} fill={CHART.series[i % CHART.series.length]} radius={[2, 2, 0, 0]} />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
      {names.length > 0 && (
        <div className="overflow-x-auto rounded-md border border-border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Metric</TableHead>
                {names.map((n) => (
                  <TableHead key={n} className="text-right font-mono text-xs">
                    {n}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {metricNames.map((m) => (
                <TableRow key={m}>
                  <TableCell className="font-mono text-xs">{m}</TableCell>
                  {names.map((n) => (
                    <TableCell key={n} className="text-right font-mono text-xs">
                      {fmtNumber(data.groups[n][m])}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {Object.entries(data.skipped).map(([n, reason]) => (
        <p key={n} className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-sm text-warn">
          <Mono>{n}</Mono> skipped: {reason}
        </p>
      ))}
    </div>
  );
}

function ConfusionMatrix({ data }: { data: Confusion }) {
  const max = Math.max(1, ...data.matrix.flat());
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-semibold">
        Confusion matrix {data.path && <Mono className="font-normal text-muted-foreground">{data.path}</Mono>}
      </h3>
      <p className="text-xs text-muted-foreground">Rows are the true class, columns the predicted class.</p>
      <div className="overflow-x-auto">
        <table className="border-collapse font-mono text-[11px]">
          <thead>
            <tr>
              <th className="p-1" />
              {data.columns.map((l) => (
                <th key={l} scope="col" className="h-28 w-10 p-1 align-bottom font-normal text-muted-foreground">
                  <span className="inline-block origin-bottom-left translate-x-4 -rotate-60 whitespace-nowrap">{l}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.matrix.map((row, i) => (
              <tr key={data.labels[i]}>
                <th scope="row" className="pr-2 text-right font-normal whitespace-nowrap text-muted-foreground">
                  {data.labels[i]}
                </th>
                {row.map((v, j) => {
                  const intensity = v / max;
                  return (
                    <td
                      key={j}
                      title={`true ${data.labels[i]}, predicted ${data.columns[j]}: ${v}`}
                      className={cn("size-10 border border-background text-center", intensity > 0.55 ? "text-background" : "text-foreground")}
                      style={{
                        background:
                          v === 0
                            ? "var(--surface)"
                            : data.columns[j] === data.labels[i]
                              ? `color-mix(in oklab, var(--fact) ${15 + intensity * 85}%, var(--surface))`
                              : `color-mix(in oklab, var(--danger) ${15 + intensity * 85}%, var(--surface))`,
                      }}
                    >
                      {v}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
