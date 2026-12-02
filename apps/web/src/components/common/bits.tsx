import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

const STATUS_TONE: Record<string, string> = {
  queued: "text-info border-info/40 bg-info/10",
  running: "text-info border-info/40 bg-info/10",
  completed: "text-ok border-ok/40 bg-ok/10",
  ok: "text-ok border-ok/40 bg-ok/10",
  executed: "text-ok border-ok/40 bg-ok/10",
  approved: "text-fact border-fact/40 bg-fact/10",
  pending: "text-hypothesis border-hypothesis/40 bg-hypothesis/10",
  budget_exhausted: "text-warn border-warn/40 bg-warn/10",
  cancelled: "text-muted-foreground border-border bg-muted",
  rejected: "text-muted-foreground border-border bg-muted",
  failed: "text-danger border-danger/40 bg-danger/10",
  error: "text-danger border-danger/40 bg-danger/10",
  execution_failed: "text-danger border-danger/40 bg-danger/10",
  invalid_output: "text-danger border-danger/40 bg-danger/10",
};

export function StatusPill({ status, className }: { status: string; className?: string }) {
  const live = status === "running" || status === "queued";
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        STATUS_TONE[status] ?? "text-muted-foreground border-border",
        className,
      )}
    >
      <span
        aria-hidden
        className={cn("size-1.5 rounded-full bg-current", live && "animate-pulse motion-reduce:animate-none")}
      />
      {status.replace(/_/g, " ")}
    </span>
  );
}

/** A neutral tag; tone picks a semantic colour. */
export function Tag({
  children,
  tone = "neutral",
  className,
  title,
}: {
  children: ReactNode;
  tone?: "neutral" | "fact" | "hypothesis" | "recommendation" | "warn" | "danger" | "info" | "ok";
  className?: string;
  title?: string;
}) {
  const tones = {
    neutral: "border-border text-muted-foreground",
    fact: "border-fact/40 text-fact",
    hypothesis: "border-hypothesis/40 text-hypothesis",
    recommendation: "border-recommendation/40 text-recommendation",
    warn: "border-warn/50 text-warn bg-warn/10",
    danger: "border-danger/50 text-danger bg-danger/10",
    info: "border-info/40 text-info",
    ok: "border-ok/40 text-ok",
  } as const;
  return (
    <span
      title={title}
      className={cn("inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-xs whitespace-nowrap", tones[tone], className)}
    >
      {children}
    </span>
  );
}

export function Mono({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn("font-mono text-[0.8125rem]", className)}>{children}</span>;
}

export function PageHeader({ title, children, actions }: { title: ReactNode; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {children && <div className="mt-1 max-w-3xl text-sm text-muted-foreground">{children}</div>}
      </div>
      {actions}
    </header>
  );
}

export function Section({
  title,
  description,
  children,
  actions,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("space-y-3", className)}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">{title}</h2>
          {description && <p className="text-sm text-muted-foreground">{description}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** A labelled figure. Used sparingly: the dashboard is tables and evidence, not tiles. */
export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 font-mono text-lg tabular-nums">{value}</dd>
      {hint && <dd className="text-xs text-muted-foreground">{hint}</dd>}
    </div>
  );
}

export function JsonView({ value, className }: { value: unknown; className?: string }) {
  return (
    <pre
      className={cn(
        "max-h-96 overflow-auto rounded-md border border-border bg-background p-3 font-mono text-xs leading-relaxed text-muted-foreground",
        className,
      )}
    >
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function DemoBanner() {
  return (
    <div
      role="note"
      className="rounded-md border border-warn/50 bg-warn/10 px-4 py-3 text-sm text-warn"
    >
      <strong className="font-semibold">Demo mode:</strong> produced by deterministic rule-based policies, not an LLM.
    </div>
  );
}
