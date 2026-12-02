"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { EVIDENCE_KINDS, type EvidenceItem } from "@/lib/api/types";
import { JsonView, Mono, Tag } from "@/components/common/bits";
import { ChunkCard, RetrievalMeta } from "@/components/common/chunk-card";
import { FlaggedBadge, FlaggedWarning } from "@/components/common/flagged";
import { EmptyState, ErrorState, LoadingBlock, QueryBoundary } from "@/components/common/states";
import { Pager } from "@/components/common/pager";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fmtDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const LIMIT = 30;

export function EvidenceExplorer({
  id,
  live,
  focus,
  onFocus,
}: {
  id: string;
  live: boolean;
  focus: string | null;
  onFocus: (id: string) => void;
}) {
  const [kind, setKind] = useState("all");
  const [offset, setOffset] = useState(0);
  const list = useQuery({
    queryKey: ["evidence", id, { kind, offset }],
    queryFn: () => api.evidence(id, { kind: kind === "all" ? undefined : kind, limit: LIMIT, offset }),
    refetchInterval: live ? 4_000 : false,
    placeholderData: (prev) => prev,
  });

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
      <div className="space-y-3">
        <div className="flex items-center gap-3">
          <Select
            value={kind}
            onValueChange={(v) => {
              setKind(v);
              setOffset(0);
            }}
          >
            <SelectTrigger className="w-44" aria-label="Filter evidence by kind">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All kinds</SelectItem>
              {EVIDENCE_KINDS.map((k) => (
                <SelectItem key={k} value={k}>
                  {k}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {list.data && <span className="text-xs text-muted-foreground">{list.data.total} collected</span>}
        </div>
        <QueryBoundary query={list}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState title="No evidence collected">
                {live ? "Agents add evidence as they query the incident data." : "This run collected no evidence of this kind."}
              </EmptyState>
            ) : (
              <>
                <ul className="divide-y divide-border rounded-md border border-border" aria-label="Evidence">
                  {page.items.map((e) => (
                    <li key={e.evidence_id}>
                      <button
                        type="button"
                        onClick={() => onFocus(e.evidence_id)}
                        aria-current={focus === e.evidence_id}
                        className={cn(
                          "block w-full px-3 py-2 text-left transition-colors hover:bg-surface",
                          focus === e.evidence_id && "bg-accent",
                        )}
                      >
                        <span className="flex items-center gap-2">
                          <Tag>{e.kind}</Tag>
                          <Mono className="truncate text-xs">{e.evidence_id}</Mono>
                          {(e.metadata?.flagged_instructions?.length ?? 0) > 0 && <FlaggedBadge />}
                        </span>
                        <span className="mt-1 line-clamp-2 block text-xs text-muted-foreground">{e.summary}</span>
                      </button>
                    </li>
                  ))}
                </ul>
                <Pager offset={offset} limit={LIMIT} total={page.total} onChange={setOffset} busy={list.isFetching} />
              </>
            )
          }
        </QueryBoundary>
      </div>
      <div className="min-w-0">
        {focus ? (
          <EvidenceDetail investigationId={id} evidenceId={focus} />
        ) : (
          <EmptyState title="Select evidence to inspect it">
            Report citations link here too. Document evidence shows the retrieved chunk and how it ranked.
          </EmptyState>
        )}
      </div>
    </div>
  );
}

function EvidenceDetail({ investigationId, evidenceId }: { investigationId: string; evidenceId: string }) {
  const item = useQuery({
    queryKey: ["evidence", investigationId, { ids: evidenceId }],
    queryFn: () => api.evidence(investigationId, { ids: [evidenceId], limit: 1 }),
  });
  if (item.isPending) return <LoadingBlock rows={5} />;
  if (item.error) return <ErrorState error={item.error} onRetry={() => void item.refetch()} />;
  const e = item.data.items[0];
  if (!e)
    return (
      <EmptyState title="Evidence not stored for this run">
        <Mono>{evidenceId}</Mono> is referenced but was not persisted in this investigation&apos;s evidence set.
      </EmptyState>
    );
  return <EvidenceBody e={e} />;
}

function EvidenceBody({ e }: { e: EvidenceItem }) {
  const isDoc = e.kind === "doc";
  const chunkId = isDoc ? e.evidence_id.replace(/^doc:/, "") : null;
  const chunk = useQuery({
    queryKey: ["chunk", chunkId],
    queryFn: () => api.chunk(chunkId!),
    enabled: !!chunkId,
  });
  const flagged = e.metadata?.flagged_instructions ?? [];

  return (
    <article className="space-y-4 rounded-md border border-border bg-surface p-4">
      <header className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Tag>{e.kind}</Tag>
          <Mono>{e.evidence_id}</Mono>
          {flagged.length > 0 && <FlaggedBadge />}
        </div>
        <p className="font-medium">{e.summary}</p>
        <p className="text-xs text-muted-foreground">
          From <Mono>{e.source}</Mono>, collected by <Mono>{e.collected_by}</Mono> at {fmtDateTime(e.collected_at)}
        </p>
      </header>
      {isDoc && (
        <div className="space-y-2">
          {e.metadata.query && (
            <p className="text-xs text-muted-foreground">
              Retrieved for query <span className="text-foreground">“{e.metadata.query}”</span>
            </p>
          )}
          <RetrievalMeta
            score={e.metadata.score}
            lexical={e.metadata.lexical_rank}
            vector={e.metadata.vector_rank}
            terms={e.metadata.matched_terms}
          />
        </div>
      )}
      {flagged.length > 0 && <FlaggedWarning items={flagged} />}
      {isDoc ? (
        chunk.isPending ? (
          <LoadingBlock rows={3} />
        ) : chunk.error ? (
          <ErrorState error={chunk.error} title="Could not load the full chunk" />
        ) : (
          <ChunkCard chunk={chunk.data} showScore={false} />
        )
      ) : (
        e.excerpt && (
          <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-md border border-border bg-background p-3 font-mono text-xs leading-relaxed">
            {e.excerpt}
          </pre>
        )
      )}
      <details>
        <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">Metadata</summary>
        <JsonView value={e.metadata} className="mt-2" />
      </details>
    </article>
  );
}
