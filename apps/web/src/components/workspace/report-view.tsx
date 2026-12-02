"use client";

import type { ReactNode } from "react";
import type { InvestigationDetail, InvestigationReport } from "@/lib/api/types";
import { Mono, Section, Tag } from "@/components/common/bits";
import { EmptyState } from "@/components/common/states";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TERMINAL_STATUSES } from "@/lib/api/types";
import { fmtCost, fmtDateTime, fmtInt, humanize } from "@/lib/format";
import { EvidenceChips } from "./evidence-chips";

const CONFIDENCE_ORDER = { high: 0, medium: 1, low: 2 } as const;

export function ReportView({ inv, onOpenEvidence }: { inv: InvestigationDetail; onOpenEvidence: (id: string) => void }) {
  const r = inv.report;
  if (!r) {
    return TERMINAL_STATUSES.has(inv.status) ? (
      <EmptyState title="No report was produced">
        The investigation ended as <Mono>{inv.status}</Mono> before a report was written.
      </EmptyState>
    ) : (
      <EmptyState title="The report is not ready yet">It appears here when the workflow reaches the report node.</EmptyState>
    );
  }
  return <Report r={r} onOpen={onOpenEvidence} />;
}

function Report({ r, onOpen }: { r: InvestigationReport; onOpen: (id: string) => void }) {
  const hypotheses = [...(r.hypotheses ?? [])].sort(
    (a, b) => (CONFIDENCE_ORDER[a.confidence] ?? 3) - (CONFIDENCE_ORDER[b.confidence] ?? 3),
  );
  return (
    <article className="max-w-5xl space-y-10">
      <header className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          {r.classification ? (
            <Tag tone="hypothesis" className="text-sm">
              {r.classification}
            </Tag>
          ) : (
            <Tag>Unclassified</Tag>
          )}
          {r.classification_source && (
            <span className="text-xs text-muted-foreground">
              classified by <Mono>{r.classification_source}</Mono>
            </span>
          )}
          {r.assessed_severity && <Tag tone="warn">severity {r.assessed_severity}</Tag>}
          {r.insufficient_evidence && <Tag tone="danger">insufficient evidence</Tag>}
          {r.is_partial && <Tag tone="warn">partial: budget exhausted</Tag>}
        </div>
        <p className="max-w-3xl text-[0.9375rem] leading-7">{r.executive_summary}</p>
        <p className="text-xs text-muted-foreground">
          Generated {fmtDateTime(r.generated_at)}, {fmtInt(r.total_tokens)} tokens, cost {fmtCost(r.total_cost_usd)}
        </p>
        <Legend />
      </header>

      <Section title="Confirmed facts" description="Observed directly in the recorded data.">
        <Items empty="No confirmed facts.">
          {(r.confirmed_facts ?? []).map((f, i) => (
            <li key={`${f.code}-${i}`} className="edge-fact space-y-1.5 pl-4">
              <Mono className="text-fact">{f.code}</Mono>
              <p className="max-w-3xl">{f.statement}</p>
              <EvidenceChips ids={f.evidence_ids} onOpen={onOpen} />
            </li>
          ))}
        </Items>
      </Section>

      <Section title="Hypotheses" description="Inferred explanations, ranked by confidence. Not established fact.">
        <Items empty="No hypotheses survived validation.">
          {hypotheses.map((h, i) => (
            <li key={`${h.code}-${i}`} className="edge-hypothesis space-y-1.5 pl-4">
              <div className="flex flex-wrap items-center gap-2">
                <Mono className="text-hypothesis">{h.code}</Mono>
                <ConfidenceMeter level={h.confidence} />
                {h.category && <Tag>{h.category}</Tag>}
              </div>
              <p className="max-w-3xl">{h.statement}</p>
              <div className="space-y-1 text-xs">
                <div className="flex flex-wrap items-start gap-2">
                  <span className="w-24 shrink-0 pt-0.5 text-muted-foreground">Supporting</span>
                  <EvidenceChips ids={h.supporting_evidence_ids} onOpen={onOpen} />
                </div>
                {h.contradicting_evidence_ids?.length > 0 && (
                  <div className="flex flex-wrap items-start gap-2">
                    <span className="w-24 shrink-0 pt-0.5 text-danger">Contradicting</span>
                    <EvidenceChips ids={h.contradicting_evidence_ids} onOpen={onOpen} />
                  </div>
                )}
              </div>
            </li>
          ))}
        </Items>
      </Section>

      <Section title="Recommendations" description="Proposed actions. Those that move money or state need human approval.">
        <Items empty="No recommendations.">
          {(r.recommendations ?? []).map((rec, i) => (
            <li key={`${rec.title}-${i}`} className="edge-recommendation space-y-1.5 pl-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{rec.title}</span>
                {rec.requires_approval && <Tag tone="recommendation">needs approval</Tag>}
                {rec.action_type && <Tag><Mono>{rec.action_type}</Mono></Tag>}
              </div>
              <p className="max-w-3xl text-sm">{rec.rationale}</p>
              <p className="max-w-3xl text-sm text-warn">Risk: {rec.risk}</p>
              {Object.keys(rec.parameters ?? {}).length > 0 && (
                <p className="font-mono text-xs text-muted-foreground">{JSON.stringify(rec.parameters)}</p>
              )}
              <EvidenceChips ids={rec.evidence_ids} onOpen={onOpen} />
            </li>
          ))}
        </Items>
      </Section>

      <Section title="Timeline" description="Reconstructed from timestamps in the evidence.">
        {(r.timeline ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">No timeline entries.</p>
        ) : (
          <ol className="relative space-y-3 border-l border-border pl-5">
            {r.timeline.map((t, i) => (
              <li key={`${t.ts}-${i}`} className="relative">
                <span aria-hidden className="absolute -left-[1.4rem] top-1.5 size-2 rounded-full bg-muted-foreground" />
                <div className="flex flex-wrap items-baseline gap-x-3">
                  <Mono className="text-muted-foreground">{fmtDateTime(t.ts)}</Mono>
                  <Tag>{t.source}</Tag>
                </div>
                <p className="mt-0.5 text-sm">{t.description}</p>
                <div className="mt-1">
                  <EvidenceChips ids={t.evidence_ids} onOpen={onOpen} />
                </div>
              </li>
            ))}
          </ol>
        )}
      </Section>

      <div className="grid gap-10 md:grid-cols-2">
        <Section title="Uncertainties">
          <PlainList items={r.uncertainties} empty="None recorded." />
        </Section>
        <Section title="Missing information">
          <PlainList items={r.missing_information} empty="None recorded." />
        </Section>
      </div>

      <Section
        title="Rejected claims"
        description="Statements the validator removed because their evidence did not hold up."
      >
        {(r.rejected_claims ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">The validator rejected nothing.</p>
        ) : (
          <ul className="space-y-3">
            {r.rejected_claims.map((c, i) => (
              <li key={i} className="rounded-md border border-danger/30 bg-danger/5 p-3 text-sm">
                <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                  {c.stage && <span>stage <Mono>{c.stage}</Mono></span>}
                  {c.agent && <span>agent <Mono>{c.agent}</Mono></span>}
                  {c.code && <Mono className="text-danger">{c.code}</Mono>}
                </div>
                {c.statement && <p className="mt-1 line-through decoration-danger/60">{c.statement}</p>}
                {c.problem && <p className="mt-1 text-danger">{c.problem}</p>}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Citations">
        {(r.citations ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">No citations.</p>
        ) : (
          <div className="overflow-x-auto rounded-md border border-border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Evidence</TableHead>
                  <TableHead>Source</TableHead>
                  <TableHead>Excerpt</TableHead>
                  <TableHead>Why it matters</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {r.citations.map((c, i) => (
                  <TableRow key={`${c.evidence_id}-${i}`}>
                    <TableCell>
                      <button
                        type="button"
                        onClick={() => onOpen(c.evidence_id)}
                        className="font-mono text-xs text-primary hover:underline"
                      >
                        {c.evidence_id}
                      </button>
                    </TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">{c.source}</TableCell>
                    <TableCell className="max-w-md whitespace-normal text-xs">
                      <span className="line-clamp-3">{c.excerpt ?? "—"}</span>
                    </TableCell>
                    <TableCell className="max-w-xs whitespace-normal text-xs text-muted-foreground">{c.why_relevant}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </Section>

      <Section title="Provenance" description="Which provider and model produced each step.">
        <div className="overflow-x-auto rounded-md border border-border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Step</TableHead>
                <TableHead>Provider</TableHead>
                <TableHead>Model</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(r.provenance ?? []).map((p, i) => (
                <TableRow key={`${p.step}-${i}`}>
                  <TableCell className="font-mono text-xs">{p.step}</TableCell>
                  <TableCell>
                    <Tag tone={p.provider === "deterministic" ? "warn" : "info"}>{p.provider}</Tag>
                  </TableCell>
                  <TableCell className="font-mono text-xs">{p.model}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </Section>
    </article>
  );
}

function Items({ children, empty }: { children: ReactNode[]; empty: string }) {
  if (children.length === 0) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return <ul className="space-y-5">{children}</ul>;
}

function PlainList({ items, empty }: { items: string[] | undefined; empty: string }) {
  if (!items?.length) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return (
    <ul className="list-disc space-y-1.5 pl-5 text-sm marker:text-muted-foreground">
      {items.map((u, i) => (
        <li key={i}>{u}</li>
      ))}
    </ul>
  );
}

function ConfidenceMeter({ level }: { level: string }) {
  const filled = level === "high" ? 3 : level === "medium" ? 2 : level === "low" ? 1 : 0;
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-hypothesis" aria-label={`Confidence ${level}`}>
      <span aria-hidden className="flex gap-0.5">
        {[1, 2, 3].map((n) => (
          <span key={n} className={n <= filled ? "h-2.5 w-1.5 rounded-sm bg-hypothesis" : "h-2.5 w-1.5 rounded-sm bg-border"} />
        ))}
      </span>
      {humanize(level)} confidence
    </span>
  );
}

function Legend() {
  return (
    <div className="flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted-foreground" aria-hidden>
      <span className="edge-fact pl-2">fact: observed</span>
      <span className="edge-hypothesis pl-2">hypothesis: inferred</span>
      <span className="edge-recommendation pl-2">recommendation: proposed</span>
    </div>
  );
}
