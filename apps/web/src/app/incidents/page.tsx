"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { Mono, PageHeader, Tag } from "@/components/common/bits";
import { fmtDateTime } from "@/lib/format";

export default function IncidentsPage() {
  const incidents = useQuery({ queryKey: ["incidents"], queryFn: api.incidents });
  return (
    <>
      <PageHeader title="Incidents">Reported incidents with their recorded telemetry and transaction data.</PageHeader>
      <QueryBoundary query={incidents}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No incidents loaded">
              Seed the synthetic dataset with <Mono>make seed</Mono>, then reload this page.
            </EmptyState>
          ) : (
            <ul className="divide-y divide-border border-y border-border">
              {items.map((inc) => (
                <li key={inc.id}>
                  <Link
                    href={`/incidents/${inc.id}`}
                    className="grid gap-2 px-1 py-4 transition-colors hover:bg-surface md:grid-cols-[1fr_auto] md:gap-6"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{inc.title}</span>
                        <Tag tone={inc.reported_severity.toLowerCase().startsWith("sev1") ? "danger" : "warn"}>
                          {inc.reported_severity}
                        </Tag>
                      </div>
                      <p className="mt-1 line-clamp-2 max-w-3xl text-sm text-muted-foreground">{inc.description}</p>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {inc.tags.map((t) => (
                          <Tag key={t}>{t}</Tag>
                        ))}
                      </div>
                    </div>
                    <div className="space-y-1 text-sm text-muted-foreground md:text-right">
                      <Mono className="block text-foreground">{inc.id}</Mono>
                      <span className="block">{inc.service}</span>
                      <span className="block">{fmtDateTime(inc.reported_at)}</span>
                      <span className="block">
                        {inc.investigation_count} investigation{inc.investigation_count === 1 ? "" : "s"}
                      </span>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBoundary>
    </>
  );
}
