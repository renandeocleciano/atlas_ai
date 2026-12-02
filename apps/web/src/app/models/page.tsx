"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { DemoBanner, JsonView, Mono, PageHeader, Section, Tag } from "@/components/common/bits";
import { EmptyState, QueryBoundary } from "@/components/common/states";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

export default function ModelsPage() {
  const models = useQuery({ queryKey: ["models"], queryFn: api.models });
  return (
    <>
      <PageHeader title="Models">How each workflow task is routed, which providers are usable, and the classifier in use.</PageHeader>
      <QueryBoundary query={models}>
        {(m) => (
          <div className="space-y-10">
            {m.mode === "demo" && <DemoBanner />}
            <dl className="grid gap-6 border-y border-border py-5 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-xs text-muted-foreground">Mode</dt>
                <dd className="mt-1">
                  <Tag tone={m.mode === "demo" ? "warn" : "info"}>{m.mode}</Tag>
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Credentials present</dt>
                <dd className="mt-1 flex flex-wrap gap-1.5">
                  {Object.entries(m.credentials).map(([p, ok]) => (
                    <Tag key={p} tone={ok ? "ok" : "neutral"}>
                      {p}: {ok ? "yes" : "no"}
                    </Tag>
                  ))}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Providers configured</dt>
                <dd className="mt-1 font-mono text-sm">{m.providers_configured.join(", ") || "none"}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">Embedding model</dt>
                <dd className="mt-1 font-mono text-sm">{m.embedding_model}</dd>
              </div>
            </dl>

            <Section title="Task routing" description="Primary model and fallbacks per task. Prices are list prices with their source date.">
              <div className="overflow-x-auto rounded-md border border-border">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Task</TableHead>
                      <TableHead>Primary</TableHead>
                      <TableHead>Fallbacks</TableHead>
                      <TableHead>Available</TableHead>
                      <TableHead>Price per 1M tokens (in / out)</TableHead>
                      <TableHead>Why</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {Object.entries(m.routing).map(([task, r]) => (
                      <TableRow key={task}>
                        <TableCell className="font-mono text-xs">{task}</TableCell>
                        <TableCell className="font-mono text-xs">{r.primary}</TableCell>
                        <TableCell className="font-mono text-xs text-muted-foreground">
                          {r.allow_fallback ? r.fallbacks.join(", ") || "none" : "disabled"}
                        </TableCell>
                        <TableCell>
                          <Tag tone={r.provider_available ? "ok" : "neutral"}>{r.provider_available ? "yes" : "no key"}</Tag>
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {r.price ? (
                            <span title={`${r.price.source}, as of ${r.price.as_of}`}>
                              ${r.price.input_per_mtok} / ${r.price.output_per_mtok}
                              <span className="ml-1 text-muted-foreground">({r.price.as_of})</span>
                            </span>
                          ) : (
                            <span className="text-muted-foreground">unpriced</span>
                          )}
                        </TableCell>
                        <TableCell className="max-w-sm whitespace-normal text-xs text-muted-foreground">{r.rationale}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </Section>

            <Section title="Classifier">
              <dl className="grid gap-4 text-sm sm:grid-cols-3">
                <div>
                  <dt className="text-xs text-muted-foreground">Requested backend</dt>
                  <dd className="font-mono">{m.classifier.requested_backend}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Active backend</dt>
                  <dd className="font-mono">{m.classifier.active_backend ?? "none loaded"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Active model</dt>
                  <dd className="font-mono">{m.classifier.active_model ?? "—"}</dd>
                </div>
              </dl>
            </Section>

            <Section title="Model registry" description="Trained or adapted models recorded by the fine-tuning pipeline.">
              {m.registry.length === 0 ? (
                <EmptyState title="No models registered">
                  Train the baseline classifier with <Mono>make ft-baseline</Mono>; runs are recorded here only after
                  they actually complete.
                </EmptyState>
              ) : (
                <div className="space-y-3">
                  {m.registry.map((entry, i) => (
                    <JsonView key={String(entry.id ?? i)} value={entry} />
                  ))}
                </div>
              )}
            </Section>
          </div>
        )}
      </QueryBoundary>
    </>
  );
}
