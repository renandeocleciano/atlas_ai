# Atlas web dashboard

Engineering dashboard for the Atlas API: incidents, live investigations, evidence, reports, approvals,
traces, retrieval, evaluations and model routing. It reads only real persisted state from the API and
never fabricates metrics; empty states say which command produces the data.

## Run

```bash
# from the repo root: database, API and a worker must be running
make up && make api      # API on :8080
make worker              # picks up queued investigations

cd apps/web
pnpm install
pnpm dev                 # http://localhost:3000
```

Set `NEXT_PUBLIC_ATLAS_API_URL` (see `.env.example`) if the API is not on `http://localhost:8080`.

## Scripts

| Script | What it does |
| --- | --- |
| `pnpm dev` | Dev server on port 3000 |
| `pnpm build` / `pnpm start` | Production build and server |
| `pnpm lint` | ESLint (Next core-web-vitals + TypeScript rules) |
| `pnpm typecheck` | Generates route types, then `tsc --noEmit` |

## Screens

| Route | Purpose |
| --- | --- |
| `/` | Overview: counts, durations, spend, node latency, model usage, recent runs |
| `/incidents`, `/incidents/[id]` | Incident list; detail with raw records by source, start-investigation form, past runs |
| `/investigations` | All runs, filterable by status |
| `/investigations/[id]` | Workspace: workflow graph and live timeline (polled every 2 s while running), report, evidence explorer, approvals, trace explorer |
| `/documents` | Retrieval playground (hybrid, lexical, vector) and the document/chunk browser |
| `/evaluations` | Persisted evaluation runs with charts and confusion matrix |
| `/models` | Mode, credentials, task routing with prices, classifier, model registry |

## Design notes

- Report content is colour- and edge-coded by epistemic status: confirmed facts (teal, solid edge),
  hypotheses (amber, dashed edge, with confidence), recommendations (violet, dotted edge).
- Any report produced by the `deterministic` provider shows a demo-mode banner.
- Unknown cost is shown as "unknown", never as $0.
- Stack: Next.js 16 (App Router, Cache Components), React 19, TypeScript strict, Tailwind CSS v4,
  shadcn/ui (Radix), TanStack Query, React Flow (`@xyflow/react`), Recharts.
- `src/lib/api/types.ts` mirrors `apps/api/atlas_api/schemas.py`; `src/lib/api/client.ts` is the
  only place that talks to the API.
