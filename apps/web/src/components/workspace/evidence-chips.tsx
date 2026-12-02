"use client";

import { useState } from "react";

const MAX = 6;

/** Evidence ids as clickable chips that open the evidence explorer. */
export function EvidenceChips({ ids, onOpen }: { ids: string[]; onOpen: (id: string) => void }) {
  const [all, setAll] = useState(false);
  if (!ids.length) return <span className="text-xs text-muted-foreground">No evidence cited</span>;
  const shown = all ? ids : ids.slice(0, MAX);
  return (
    <span className="flex flex-wrap items-center gap-1">
      {shown.map((id) => (
        <button
          key={id}
          type="button"
          onClick={() => onOpen(id)}
          className="rounded border border-border bg-background px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground transition-colors hover:border-primary hover:text-primary"
        >
          {id}
        </button>
      ))}
      {ids.length > MAX && (
        <button type="button" onClick={() => setAll(!all)} className="px-1 text-xs text-primary hover:underline">
          {all ? "Show fewer" : `+${ids.length - MAX} more`}
        </button>
      )}
    </span>
  );
}
