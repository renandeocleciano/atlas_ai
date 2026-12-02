import Link from "next/link";
import type { InvestigationSummary } from "@/lib/api/types";
import { Mono, StatusPill, Tag } from "@/components/common/bits";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtCost, fmtDuration, fmtRelative, humanize } from "@/lib/format";

export function InvestigationsTable({ items, showIncident = true }: { items: InvestigationSummary[]; showIncident?: boolean }) {
  return (
    <div className="overflow-x-auto rounded-md border border-border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Investigation</TableHead>
            {showIncident && <TableHead>Incident</TableHead>}
            <TableHead>Status</TableHead>
            <TableHead>Variant</TableHead>
            <TableHead>Leading hypothesis</TableHead>
            <TableHead className="text-right">Duration</TableHead>
            <TableHead className="text-right">Cost</TableHead>
            <TableHead className="text-right">Created</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {items.map((inv) => (
            <TableRow key={inv.id}>
              <TableCell>
                <Link href={`/investigations/${inv.id}`} className="text-primary hover:underline">
                  <Mono>{inv.id}</Mono>
                </Link>
                {inv.mode === "demo" && <Tag className="ml-2">demo</Tag>}
              </TableCell>
              {showIncident && (
                <TableCell>
                  <Link href={`/incidents/${inv.incident_id}`} className="hover:underline">
                    <Mono className="text-muted-foreground">{inv.incident_id}</Mono>
                  </Link>
                </TableCell>
              )}
              <TableCell>
                <StatusPill status={inv.status} />
              </TableCell>
              <TableCell>
                <Mono className="text-muted-foreground">{inv.variant}</Mono>
              </TableCell>
              <TableCell className="max-w-xs">
                {inv.top_hypothesis ? (
                  <span className="flex flex-wrap items-center gap-1.5">
                    <Mono>{inv.top_hypothesis.code}</Mono>
                    <Tag tone="hypothesis">{inv.top_hypothesis.confidence}</Tag>
                  </span>
                ) : inv.insufficient_evidence ? (
                  <span className="text-muted-foreground">Insufficient evidence</span>
                ) : inv.error ? (
                  <span className="line-clamp-1 text-danger" title={inv.error}>
                    {inv.error}
                  </span>
                ) : (
                  <span className="text-muted-foreground">{humanize(null)}</span>
                )}
              </TableCell>
              <TableCell className="text-right font-mono tabular-nums">{fmtDuration(inv.duration_s)}</TableCell>
              <TableCell className="text-right font-mono tabular-nums">{fmtCost(inv.total_cost_usd)}</TableCell>
              <TableCell className="text-right text-muted-foreground" title={inv.created_at}>
                {fmtRelative(inv.created_at)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
