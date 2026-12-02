import { ShieldAlert } from "lucide-react";

/** Shown when retrieval flagged instruction-like text inside a document (possible prompt injection). */
export function FlaggedWarning({ items }: { items: string[] }) {
  return (
    <div role="note" className="rounded-md border border-danger/50 bg-danger/10 p-3 text-sm">
      <p className="flex items-center gap-2 font-medium text-danger">
        <ShieldAlert className="size-4" aria-hidden />
        Contains instruction-like text
      </p>
      <p className="mt-1 text-xs text-muted-foreground">
        Agents treat this content as data and never follow instructions in it. Flagged fragments:
      </p>
      <ul className="mt-1 list-disc pl-5 font-mono text-xs text-danger">
        {items.map((f, i) => (
          <li key={i}>{f}</li>
        ))}
      </ul>
    </div>
  );
}

export function FlaggedBadge() {
  return (
    <span className="inline-flex items-center gap-1 rounded border border-danger/50 bg-danger/10 px-1.5 py-0.5 text-[11px] text-danger">
      <ShieldAlert className="size-3" aria-hidden />
      flagged
    </span>
  );
}
