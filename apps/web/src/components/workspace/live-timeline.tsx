"use client";

import type { UseQueryResult } from "@tanstack/react-query";
import type { TraceEvent } from "@/lib/api/types";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { fmtMs, fmtTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { EVENT_TONE, describeEvent } from "./trace-format";

export function LiveTimeline({ trace, live }: { trace: UseQueryResult<TraceEvent[]>; live: boolean }) {
  return (
    <section aria-label="Execution timeline" className="min-w-0">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold">Execution timeline</h2>
        <span className="text-xs text-muted-foreground">{live ? "polling every 2 s" : "final"}</span>
      </div>
      <QueryBoundary query={trace} rows={6}>
        {(events) =>
          events.length === 0 ? (
            <EmptyState title={live ? "Waiting for the worker" : "No trace events"}>
              {live && "The investigation is queued. Events appear here as soon as a worker claims it."}
            </EmptyState>
          ) : (
            <ol
              className="max-h-[26rem] overflow-y-auto rounded-md border border-border font-mono text-xs"
              aria-live={live ? "polite" : "off"}
            >
              {[...events].reverse().map((e) => (
                <li key={e.seq} className="grid grid-cols-[2.5rem_6.5rem_1fr] gap-2 border-b border-border/60 px-3 py-1.5 last:border-b-0">
                  <span className="text-muted-foreground tabular-nums">#{e.seq}</span>
                  <span className="text-muted-foreground tabular-nums">{fmtTime(e.ts)}</span>
                  <span className={cn("min-w-0 break-words", EVENT_TONE[e.event_type], e.status !== "ok" && "text-danger")}>
                    {e.agent && <span className="text-muted-foreground">{e.agent}: </span>}
                    {describeEvent(e)}
                    {e.duration_ms !== null && <span className="ml-2 text-muted-foreground">{fmtMs(e.duration_ms)}</span>}
                  </span>
                </li>
              ))}
            </ol>
          )
        }
      </QueryBoundary>
    </section>
  );
}
