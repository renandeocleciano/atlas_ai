"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { api } from "@/lib/api/client";
import type { RetrievalMode } from "@/lib/api/types";
import { Mono, PageHeader, Section, Tag } from "@/components/common/bits";
import { ChunkCard } from "@/components/common/chunk-card";
import { FlaggedBadge } from "@/components/common/flagged";
import { EmptyState, ErrorState, LoadingBlock, QueryBoundary } from "@/components/common/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fmtMs } from "@/lib/format";
import { cn } from "@/lib/utils";

export default function DocumentsPage() {
  return (
    <>
      <PageHeader title="Knowledge base">
        Runbooks, postmortems and API contracts the retrieval agent searches. Retrieval fuses PostgreSQL full-text and
        pgvector rankings with reciprocal rank fusion.
      </PageHeader>
      <Tabs defaultValue="playground">
        <TabsList>
          <TabsTrigger value="playground">Retrieval playground</TabsTrigger>
          <TabsTrigger value="documents">Documents</TabsTrigger>
        </TabsList>
        <TabsContent value="playground" className="mt-6">
          <Playground />
        </TabsContent>
        <TabsContent value="documents" className="mt-6">
          <DocumentBrowser />
        </TabsContent>
      </Tabs>
    </>
  );
}

function Playground() {
  const [text, setText] = useState("retry after provider timeout with idempotency key");
  const [k, setK] = useState(5);
  const [mode, setMode] = useState<RetrievalMode>("hybrid");
  const [selected, setSelected] = useState(0);
  const search = useMutation({
    mutationFn: () => api.retrieve(text, k, mode),
    onSuccess: () => setSelected(0),
  });

  return (
    <div className="space-y-6">
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) search.mutate();
        }}
      >
        <div className="min-w-64 flex-1 space-y-1.5">
          <Label htmlFor="q">Query</Label>
          <Input id="q" value={text} onChange={(e) => setText(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="mode">Mode</Label>
          <Select value={mode} onValueChange={(v) => setMode(v as RetrievalMode)}>
            <SelectTrigger id="mode" className="w-32">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="hybrid">hybrid</SelectItem>
              <SelectItem value="lexical">lexical</SelectItem>
              <SelectItem value="vector">vector</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="w-20 space-y-1.5">
          <Label htmlFor="k">Top k</Label>
          <Input
            id="k"
            type="number"
            min={1}
            max={20}
            value={k}
            onChange={(e) => setK(Math.min(20, Math.max(1, Number(e.target.value) || 1)))}
          />
        </div>
        <Button type="submit" disabled={search.isPending || !text.trim()}>
          <Search className="size-4" aria-hidden /> {search.isPending ? "Searching…" : "Search"}
        </Button>
      </form>

      {search.error && <ErrorState error={search.error} title="Search failed" />}
      {search.data &&
        (search.data.results.length === 0 ? (
          <EmptyState title="No chunks matched">Try fewer or different terms, or switch mode.</EmptyState>
        ) : (
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">
              {search.data.results.length} result(s) in {fmtMs(search.data.latency_ms)} using{" "}
              <Mono>{search.data.mode}</Mono> retrieval, embeddings from <Mono>{search.data.embedding_model}</Mono>
            </p>
            <div className="grid gap-6 lg:grid-cols-[minmax(0,24rem)_minmax(0,1fr)]">
              <ol className="divide-y divide-border rounded-md border border-border">
                {search.data.results.map((c, i) => (
                  <li key={c.chunk_id}>
                    <button
                      type="button"
                      onClick={() => setSelected(i)}
                      aria-current={selected === i}
                      className={cn("block w-full px-3 py-2 text-left hover:bg-surface", selected === i && "bg-accent")}
                    >
                      <span className="flex items-center gap-2">
                        <span className="font-mono text-xs text-muted-foreground">{i + 1}</span>
                        <span className="truncate text-sm">{c.title}</span>
                        {c.flagged_instructions.length > 0 && <FlaggedBadge />}
                      </span>
                      <span className="mt-0.5 flex gap-3 font-mono text-[11px] text-muted-foreground">
                        <span>score {c.score.toFixed(4)}</span>
                        <span>lex {c.lexical_rank ?? "—"}</span>
                        <span>vec {c.vector_rank ?? "—"}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ol>
              <div className="rounded-md border border-border bg-surface p-4">
                {search.data.results[selected] && <ChunkCard chunk={search.data.results[selected]} />}
              </div>
            </div>
          </div>
        ))}
    </div>
  );
}

function DocumentBrowser() {
  const docs = useQuery({ queryKey: ["documents"], queryFn: api.documents });
  const [docId, setDocId] = useState<string | null>(null);

  return (
    <QueryBoundary query={docs}>
      {(items) =>
        items.length === 0 ? (
          <EmptyState title="The knowledge base is empty">
            Ingest the bundled corpus with <Mono>make seed</Mono>.
          </EmptyState>
        ) : (
          <div className="grid gap-6 lg:grid-cols-[minmax(0,28rem)_minmax(0,1fr)]">
            <ul className="divide-y divide-border rounded-md border border-border">
              {items.map((d) => (
                <li key={d.id}>
                  <button
                    type="button"
                    onClick={() => setDocId(d.id)}
                    aria-current={docId === d.id}
                    className={cn("block w-full px-3 py-2.5 text-left hover:bg-surface", docId === d.id && "bg-accent")}
                  >
                    <span className="block text-sm">{d.title}</span>
                    <span className="mt-1 flex flex-wrap items-center gap-1.5">
                      <Tag>{d.doc_type}</Tag>
                      {d.service && <Tag>{d.service}</Tag>}
                      <Tag>v{d.version}</Tag>
                      {!d.is_current && <Tag tone="warn">superseded</Tag>}
                      <span className="text-xs text-muted-foreground">{d.chunks} chunks</span>
                    </span>
                    <Mono className="mt-1 block text-[11px] text-muted-foreground">{d.source_path}</Mono>
                  </button>
                </li>
              ))}
            </ul>
            <div className="min-w-0">
              {docId ? (
                <DocumentChunks id={docId} />
              ) : (
                <EmptyState title="Select a document to read its chunks" />
              )}
            </div>
          </div>
        )
      }
    </QueryBoundary>
  );
}

function DocumentChunks({ id }: { id: string }) {
  const chunks = useQuery({ queryKey: ["document-chunks", id], queryFn: () => api.documentChunks(id) });
  if (chunks.isPending) return <LoadingBlock rows={5} />;
  if (chunks.error) return <ErrorState error={chunks.error} onRetry={() => void chunks.refetch()} />;
  if (chunks.data.length === 0) return <EmptyState title="This document has no chunks" />;
  return (
    <Section title={`${chunks.data.length} chunks`}>
      <ol className="space-y-6">
        {chunks.data.map((c) => (
          <li key={c.chunk_id} className="rounded-md border border-border bg-surface p-4">
            <ChunkCard chunk={c} showScore={false} />
          </li>
        ))}
      </ol>
    </Section>
  );
}
