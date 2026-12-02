"use client";

import { useId, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, PlayCircle, X } from "lucide-react";
import { api } from "@/lib/api/client";
import { TERMINAL_STATUSES, type Approval } from "@/lib/api/types";
import { JsonView, Mono, StatusPill, Tag } from "@/components/common/bits";
import { EmptyState, ErrorState, QueryBoundary } from "@/components/common/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { fmtDateTime } from "@/lib/format";
import { EvidenceChips } from "./evidence-chips";

export function ApprovalsPanel({
  id,
  status,
  onOpenEvidence,
}: {
  id: string;
  status: string;
  onOpenEvidence: (id: string) => void;
}) {
  const [approver, setApprover] = useState("");
  const approvals = useQuery({ queryKey: ["approvals", id], queryFn: () => api.approvals(id) });
  const inputId = useId();

  return (
    <div className="max-w-4xl space-y-6">
      <div className="rounded-md border border-border bg-surface p-4">
        <p className="text-sm">
          Every action here is <strong>simulated</strong>: execution records what would happen and never touches a
          payment provider or ledger. Each decision is written to the audit log under your name.
        </p>
        <div className="mt-3 max-w-xs space-y-1.5">
          <Label htmlFor={inputId}>Your name</Label>
          <Input
            id={inputId}
            value={approver}
            onChange={(e) => setApprover(e.target.value)}
            placeholder="e.g. j.doe"
            autoComplete="username"
            aria-describedby={`${inputId}-hint`}
          />
          <p id={`${inputId}-hint`} className="text-xs text-muted-foreground">
            Required to approve, reject or execute.
          </p>
        </div>
      </div>

      <QueryBoundary query={approvals}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState title="No actions awaiting approval">
              {TERMINAL_STATUSES.has(status)
                ? "This report recommended no actions that need human approval."
                : "Proposed actions appear when the report is finished."}
            </EmptyState>
          ) : (
            <ul className="space-y-4">
              {items.map((a) => (
                <ApprovalCard key={a.id} a={a} approver={approver.trim()} investigationId={id} onOpenEvidence={onOpenEvidence} />
              ))}
            </ul>
          )
        }
      </QueryBoundary>
    </div>
  );
}

function ApprovalCard({
  a,
  approver,
  investigationId,
  onOpenEvidence,
}: {
  a: Approval;
  approver: string;
  investigationId: string;
  onOpenEvidence: (id: string) => void;
}) {
  const queryClient = useQueryClient();
  const [note, setNote] = useState("");
  const noteId = useId();
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ["approvals", investigationId] });
  const decide = useMutation({
    mutationFn: (approve: boolean) => api.decide(a.id, approver, approve, note.trim() || null),
    onSuccess: refresh,
  });
  const execute = useMutation({ mutationFn: () => api.execute(a.id, approver), onSuccess: refresh });
  const result = a.execution_result;
  const refused = result && result.status === "refused";
  const noName = approver.length === 0;

  return (
    <li className="edge-recommendation space-y-3 rounded-md border border-border bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{a.title}</span>
          <Tag>
            <Mono>{a.action_type}</Mono>
          </Tag>
        </div>
        <StatusPill status={a.status} />
      </div>
      <p className="text-sm">{a.rationale}</p>
      <p className="text-sm text-warn">Risk: {a.risk}</p>
      <dl className="grid gap-x-6 gap-y-1 text-xs text-muted-foreground sm:grid-cols-2">
        <div>
          <dt className="inline">Parameters </dt>
          <dd className="inline font-mono text-foreground">{JSON.stringify(a.parameters)}</dd>
        </div>
        <div>
          <dt className="inline">Idempotency key </dt>
          <dd className="inline font-mono">{a.idempotency_key}</dd>
        </div>
        <div>
          <dt className="inline">Requested </dt>
          <dd className="inline">{fmtDateTime(a.requested_at)}</dd>
        </div>
        {a.decided_by && (
          <div>
            <dt className="inline">Decided </dt>
            <dd className="inline">
              by <Mono className="text-foreground">{a.decided_by}</Mono> at {fmtDateTime(a.decided_at)}
            </dd>
          </div>
        )}
      </dl>
      <EvidenceChips ids={a.evidence_ids} onOpen={onOpenEvidence} />
      {a.decision_note && <p className="text-sm italic text-muted-foreground">“{a.decision_note}”</p>}

      {a.status === "pending" && (
        <div className="space-y-2 border-t border-border pt-3">
          <Label htmlFor={noteId} className="text-xs">
            Note (optional)
          </Label>
          <Textarea id={noteId} value={note} onChange={(e) => setNote(e.target.value)} rows={2} />
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => decide.mutate(true)} disabled={noName || decide.isPending}>
              <Check className="size-4" aria-hidden /> Approve
            </Button>
            <Button variant="outline" onClick={() => decide.mutate(false)} disabled={noName || decide.isPending}>
              <X className="size-4" aria-hidden /> Reject
            </Button>
            {noName && <span className="self-center text-xs text-muted-foreground">Enter your name above first.</span>}
          </div>
        </div>
      )}
      {a.status === "approved" && (
        <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
          <Button onClick={() => execute.mutate()} disabled={noName || execute.isPending}>
            <PlayCircle className="size-4" aria-hidden /> Execute simulated action
          </Button>
          {noName && <span className="text-xs text-muted-foreground">Enter your name above first.</span>}
        </div>
      )}
      {decide.error && <ErrorState error={decide.error} title="Decision not recorded" />}
      {execute.error && <ErrorState error={execute.error} title="Execution not recorded" />}

      {result && (
        <div className="space-y-2 border-t border-border pt-3">
          <p className="text-sm font-medium">
            {refused ? (
              <span className="text-danger">Execution refused</span>
            ) : (
              <span className="text-ok">Executed (simulated)</span>
            )}
            {a.executed_at && <span className="ml-2 font-normal text-muted-foreground">{fmtDateTime(a.executed_at)}</span>}
          </p>
          {refused && typeof result.reason === "string" && <p className="text-sm text-danger">{result.reason}</p>}
          <JsonView value={result} />
        </div>
      )}
    </li>
  );
}
