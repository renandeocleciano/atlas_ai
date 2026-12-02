import type { Chunk } from "@/lib/api/types";
import { Mono, Tag } from "@/components/common/bits";
import { FlaggedWarning } from "./flagged";

/** A knowledge-base chunk with its retrieval metadata. */
export function ChunkCard({ chunk, showScore = true }: { chunk: Chunk; showScore?: boolean }) {
  return (
    <div className="space-y-3">
      <div>
        <p className="font-medium">{chunk.title}</p>
        <p className="text-xs text-muted-foreground">
          <Mono>{chunk.source_path}</Mono> v{chunk.version}
          {chunk.section && <> § {chunk.section}</>}
        </p>
      </div>
      <div className="flex flex-wrap gap-1.5">
        <Tag>{chunk.doc_type}</Tag>
        {chunk.service && <Tag>{chunk.service}</Tag>}
        <Tag>
          chunk <Mono>{chunk.chunk_index}</Mono>
        </Tag>
      </div>
      {showScore && <RetrievalMeta score={chunk.score} lexical={chunk.lexical_rank} vector={chunk.vector_rank} terms={chunk.matched_terms} />}
      {chunk.flagged_instructions?.length > 0 && <FlaggedWarning items={chunk.flagged_instructions} />}
      <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded-md border border-border bg-background p-3 font-mono text-xs leading-relaxed">
        {chunk.content}
      </pre>
      <p className="font-mono text-[11px] text-muted-foreground">{chunk.chunk_id}</p>
    </div>
  );
}

export function RetrievalMeta({
  score,
  lexical,
  vector,
  terms,
}: {
  score?: number | null;
  lexical?: number | null;
  vector?: number | null;
  terms?: string[];
}) {
  return (
    <dl className="grid grid-cols-3 gap-3 rounded-md border border-border p-3 text-xs">
      <div>
        <dt className="text-muted-foreground">Fused score (RRF)</dt>
        <dd className="font-mono">{typeof score === "number" ? score.toFixed(6) : "—"}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Lexical rank</dt>
        <dd className="font-mono">{lexical ?? "not in list"}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground">Vector rank</dt>
        <dd className="font-mono">{vector ?? "not in list"}</dd>
      </div>
      {terms && (
        <div className="col-span-3">
          <dt className="text-muted-foreground">Matched terms</dt>
          <dd className="mt-1 flex flex-wrap gap-1">
            {terms.length ? terms.map((t) => <Tag key={t} tone="fact">{t}</Tag>) : <span className="text-muted-foreground">none</span>}
          </dd>
        </div>
      )}
    </dl>
  );
}
