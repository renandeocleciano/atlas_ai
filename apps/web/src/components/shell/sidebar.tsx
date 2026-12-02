"use client";

import { Suspense } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Activity, BookOpen, Cpu, FlaskConical, LayoutGrid, ListChecks, Siren } from "lucide-react";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/", label: "Overview", icon: LayoutGrid },
  { href: "/incidents", label: "Incidents", icon: Siren },
  { href: "/investigations", label: "Investigations", icon: ListChecks },
  { href: "/documents", label: "Knowledge base", icon: BookOpen },
  { href: "/evaluations", label: "Evaluations", icon: FlaskConical },
  { href: "/models", label: "Models", icon: Cpu },
] as const;

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

function NavList({ pathname }: { pathname: string | null }) {
  return (
    <ul className="flex gap-1 md:flex-col">
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = pathname !== null && isActive(pathname, href);
        return (
          <li key={href}>
            <Link
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex items-center gap-2.5 whitespace-nowrap rounded-md px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
                active && "bg-accent text-foreground",
              )}
            >
              <Icon className="size-4" aria-hidden />
              {label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/** The current path is runtime data, so it streams in after the static shell. */
function ActiveNavList() {
  return <NavList pathname={usePathname()} />;
}

export function Sidebar() {
  const health = useQuery({
    queryKey: ["health-ready"],
    queryFn: () =>
      fetch(`${process.env.NEXT_PUBLIC_ATLAS_API_URL ?? "http://localhost:8080"}/health/ready`, {
        cache: "no-store",
      }).then((r) => r.json() as Promise<{ status: string; database?: string; pgvector?: string }>),
    refetchInterval: 15_000,
    retry: false,
  });
  const models = useQuery({ queryKey: ["models"], queryFn: api.models, staleTime: 60_000 });
  const up = health.data?.status === "ok" || health.data?.status === "ready";

  return (
    <aside className="border-b border-border bg-surface md:sticky md:top-0 md:h-screen md:w-56 md:shrink-0 md:border-r md:border-b-0">
      <div className="flex items-center justify-between gap-3 px-4 py-4 md:block">
        <Link href="/" className="flex items-baseline gap-2">
          <span className="text-lg font-semibold tracking-tight">Atlas</span>
          <span className="text-sm text-muted-foreground">incident intelligence</span>
        </Link>
      </div>
      <nav aria-label="Primary" className="overflow-x-auto px-2 pb-2 md:pb-0">
        <Suspense fallback={<NavList pathname={null} />}>
          <ActiveNavList />
        </Suspense>
      </nav>
      <div className="hidden space-y-2 px-5 py-5 text-xs text-muted-foreground md:absolute md:bottom-0 md:block md:w-56">
        <p className="flex items-center gap-2">
          <Activity
            className={cn("size-3.5", health.isPending ? "text-muted-foreground" : up ? "text-ok" : "text-danger")}
            aria-hidden
          />
          {health.isPending ? "Checking API…" : up ? "API reachable" : "API unreachable"}
        </p>
        {models.data && (
          <p>
            Mode <span className="font-mono text-foreground">{models.data.mode}</span>
          </p>
        )}
      </div>
    </aside>
  );
}
