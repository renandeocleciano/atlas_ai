"use client";

import { Fragment, useMemo, useState } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { TraceEvent } from "@/lib/api/types";
import { JsonView, Mono } from "@/components/common/bits";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtCost, fmtMs, fmtTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { EVENT_TONE, describeEvent } from "./trace-format";

const ALL = "all";

export function TraceExplorer({ trace }: { trace: UseQueryResult<TraceEvent[]> }) {
  return (
    <QueryBoundary query={trace} rows={8}>
      {(events) => (events.length === 0 ? <EmptyState title="No trace events yet" /> : <Explorer events={events} />)}
    </QueryBoundary>
  );
}

function Explorer({ events }: { events: TraceEvent[] }) {
  const [type, setType] = useState(ALL);
  const [node, setNode] = useState(ALL);
  const [agent, setAgent] = useState(ALL);
  const [onlyProblems, setOnlyProblems] = useState(false);
  const [text, setText] = useState("");
  const [open, setOpen] = useState<Set<number>>(new Set());

  const options = useMemo(
    () => ({
      types: uniq(events.map((e) => e.event_type)),
      nodes: uniq(events.map((e) => e.node)),
      agents: uniq(events.map((e) => e.agent)),
    }),
    [events],
  );

  const filtered = useMemo(() => {
    const needle = text.trim().toLowerCase();
    return events.filter(
      (e) =>
        (type === ALL || e.event_type === type) &&
        (node === ALL || e.node === node) &&
        (agent === ALL || e.agent === agent) &&
        (!onlyProblems || e.status !== "ok") &&
        (!needle || JSON.stringify(e).toLowerCase().includes(needle)),
    );
  }, [events, type, node, agent, onlyProblems, text]);

  const toggle = (seq: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(seq)) next.delete(seq);
      else next.add(seq);
      return next;
    });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Filter label="Event type" value={type} onChange={setType} options={options.types} />
        <Filter label="Node" value={node} onChange={setNode} options={options.nodes} />
        <Filter label="Agent" value={agent} onChange={setAgent} options={options.agents} />
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Search payloads"
          aria-label="Search trace payloads"
          className="w-56"
        />
        <label className="flex items-center gap-2 text-sm text-muted-foreground">
          <input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} className="accent-primary" />
          Only errors
        </label>
        <span className="ml-auto text-xs text-muted-foreground">
          {filtered.length} of {events.length} events
        </span>
      </div>
      <div className="overflow-x-auto rounded-md border border-border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-8" />
              <TableHead>Seq</TableHead>
              <TableHead>Time</TableHead>
              <TableHead>Type</TableHead>
              <TableHead>Node / agent</TableHead>
              <TableHead>Detail</TableHead>
              <TableHead className="text-right">Duration</TableHead>
              <TableHead className="text-right">Tokens</TableHead>
              <TableHead className="text-right">Cost</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.map((e) => {
              const isOpen = open.has(e.seq);
              return (
                <Fragment key={e.seq}>
                  <TableRow className={cn(e.status !== "ok" && "bg-danger/5")}>
                    <TableCell>
                      <button
                        type="button"
                        onClick={() => toggle(e.seq)}
                        aria-expanded={isOpen}
                        aria-label={`${isOpen ? "Collapse" : "Expand"} event ${e.seq}`}
                        className="text-muted-foreground hover:text-foreground"
                      >
                        {isOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                      </button>
                    </TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">{e.seq}</TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">{fmtTime(e.ts)}</TableCell>
                    <TableCell className={cn("font-mono text-xs", EVENT_TONE[e.event_type])}>{e.event_type}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {e.node ?? "—"}
                      {e.agent && <span className="text-muted-foreground"> / {e.agent}</span>}
                    </TableCell>
                    <TableCell className="max-w-md truncate text-xs" title={describeEvent(e)}>
                      {e.status !== "ok" && <Mono className="mr-1.5 text-danger">[{e.status}]</Mono>}
                      {describeEvent(e)}
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs">{fmtMs(e.duration_ms)}</TableCell>
                    <TableCell className="text-right font-mono text-xs">
                      {e.input_tokens === null && e.output_tokens === null ? "—" : `${e.input_tokens ?? 0}/${e.output_tokens ?? 0}`}
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs">
                      {e.event_type === "model_call" ? fmtCost(e.cost_usd) : "—"}
                    </TableCell>
                  </TableRow>
                  {isOpen && (
                    <TableRow>
                      <TableCell colSpan={9} className="bg-background">
                        <div className="grid gap-3 py-1 lg:grid-cols-[16rem_1fr]">
                          <dl className="space-y-1 font-mono text-xs text-muted-foreground">
                            <div>attempt={e.attempt}</div>
                            {e.task_id && <div>task_id={e.task_id}</div>}
                            {e.provider && <div>provider={e.provider}</div>}
                            {e.model && <div>model={e.model}</div>}
                            <div>ts={e.ts}</div>
                          </dl>
                          <JsonView value={e.payload} />
                        </div>
                      </TableCell>
                    </TableRow>
                  )}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

function Filter({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: string[];
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-44 font-mono text-xs" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{`Any ${label.toLowerCase()}`}</SelectItem>
        {options.map((o) => (
          <SelectItem key={o} value={o} className="font-mono text-xs">
            {o}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function uniq(values: (string | null)[]): string[] {
  return Array.from(new Set(values.filter((v): v is string => !!v))).sort();
}
