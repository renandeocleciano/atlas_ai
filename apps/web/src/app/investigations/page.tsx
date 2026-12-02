"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { PageHeader } from "@/components/common/bits";
import { InvestigationsTable } from "@/components/investigations/investigations-table";
import { Pager } from "@/components/common/pager";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

const STATUSES = ["all", "queued", "running", "completed", "failed", "cancelled", "budget_exhausted"] as const;
const LIMIT = 25;

export default function InvestigationsPage() {
  const [status, setStatus] = useState<string>("all");
  const [offset, setOffset] = useState(0);
  const query = useQuery({
    queryKey: ["investigations", { status, offset }],
    queryFn: () => api.investigations({ status: status === "all" ? undefined : status, limit: LIMIT, offset }),
    refetchInterval: 5_000,
    placeholderData: (prev) => prev,
  });

  return (
    <>
      <PageHeader
        title="Investigations"
        actions={
          <Select
            value={status}
            onValueChange={(v) => {
              setStatus(v);
              setOffset(0);
            }}
          >
            <SelectTrigger className="w-48" aria-label="Filter by status">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {STATUSES.map((s) => (
                <SelectItem key={s} value={s}>
                  {s === "all" ? "All statuses" : s.replace(/_/g, " ")}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        }
      >
        Every investigation run, newest first.
      </PageHeader>
      <QueryBoundary query={query}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title="No investigations match">Start one from an incident page.</EmptyState>
          ) : (
            <div className="space-y-2">
              <InvestigationsTable items={page.items} />
              <Pager offset={offset} limit={LIMIT} total={page.total} onChange={setOffset} busy={query.isFetching} />
            </div>
          )
        }
      </QueryBoundary>
    </>
  );
}
