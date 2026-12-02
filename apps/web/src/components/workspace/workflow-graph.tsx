"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { api } from "@/lib/api/client";
import type { GraphNode, WorkflowGraph } from "@/lib/api/types";
import { QueryBoundary } from "@/components/common/states";
import { fmtMs } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Fixed layout for the known topologies; unknown nodes fall back to a row. Column, row. */
const LAYOUT: Record<string, [number, number]> = {
  intake: [0, 1],
  plan: [1, 1],
  telemetry: [2, 0],
  transaction: [2, 1],
  retrieval: [2, 2],
  consolidate: [3, 1],
  validate: [4, 1],
  report: [5, 1],
  single_agent: [1, 1],
};
const COL = 210;
const ROW = 120;

const STATUS_STYLE: Record<GraphNode["status"], string> = {
  pending: "border-border text-muted-foreground",
  running: "border-info text-foreground shadow-[0_0_0_3px_rgba(106,168,240,0.18)]",
  completed: "border-ok/70 text-foreground",
  failed: "border-danger text-foreground",
};

type StepNode = Node<{ step: GraphNode; isSingle: boolean }, "step">;

function StepNodeView({ data }: NodeProps<StepNode>) {
  const s = data.step;
  return (
    <div
      className={cn(
        "w-[170px] rounded-md border-2 bg-surface px-3 py-2 text-left",
        STATUS_STYLE[s.status],
      )}
    >
      <Handle type="target" position={Position.Left} className="!bg-border" />
      <Handle id="loop-in" type="target" position={Position.Bottom} className="!bg-transparent !border-0" />
      <Handle type="source" position={Position.Right} className="!bg-border" />
      <Handle id="loop-out" type="source" position={Position.Bottom} className="!bg-transparent !border-0" />
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-sm font-medium">{s.id}</span>
        <span
          className={cn(
            "text-[10px]",
            s.status === "running" && "animate-pulse text-info motion-reduce:animate-none",
            s.status === "failed" && "text-danger",
            s.status === "completed" && "text-ok",
            s.status === "pending" && "text-muted-foreground",
          )}
        >
          {s.status}
        </span>
      </div>
      <div className="mt-1 grid grid-cols-2 gap-x-2 font-mono text-[10px] text-muted-foreground">
        <span>runs {s.runs}</span>
        <span>{s.runs ? fmtMs(s.duration_ms) : "—"}</span>
        <span>model {s.model_calls}</span>
        <span>tools {s.tool_calls}</span>
        {s.tokens > 0 && <span>tok {s.tokens}</span>}
        {s.errors > 0 && <span className="text-danger">err {s.errors}</span>}
      </div>
    </div>
  );
}

const nodeTypes = { step: StepNodeView, spacer: () => <div aria-hidden className="h-1 w-1" /> };

function toFlow(graph: WorkflowGraph): { nodes: StepNode[]; edges: Edge[] } {
  const isSingle = graph.nodes.some((n) => n.id === "single_agent");
  let fallbackCol = 0;
  const nodes: StepNode[] = graph.nodes.map((step) => {
    const [baseCol, row] = LAYOUT[step.id] ?? [fallbackCol, 3];
    const col = isSingle && step.id === "report" ? 2 : baseCol;
    if (!LAYOUT[step.id]) fallbackCol += 1;
    return {
      id: step.id,
      type: "step",
      position: { x: col * COL, y: row * ROW },
      data: { step, isSingle },
      draggable: false,
      connectable: false,
    };
  });
  // fitView only measures nodes; an invisible spacer keeps the loop edge, routed below the
  // worker row, inside the fitted viewport.
  if (graph.edges.some((e) => e.loop)) {
    nodes.push({
      id: "__loop_spacer",
      type: "spacer",
      position: { x: COL, y: 3 * ROW + 20 },
      data: { step: graph.nodes[0], isSingle },
      draggable: false,
      connectable: false,
      selectable: false,
      focusable: false,
    } as unknown as StepNode);
  }
  const status = Object.fromEntries(graph.nodes.map((n) => [n.id, n.status]));
  const edges: Edge[] = graph.edges.map((e) => {
    const traversed = status[e.source] === "completed" && status[e.target] !== "pending";
    const color = e.loop ? "#f2b544" : traversed ? "#5fd38d" : "#2c4058";
    return {
      id: `${e.source}->${e.target}${e.loop ? ":loop" : ""}`,
      source: e.source,
      target: e.target,
      type: "smoothstep",
      sourceHandle: e.loop ? "loop-out" : undefined,
      targetHandle: e.loop ? "loop-in" : undefined,
      animated: status[e.target] === "running",
      label: e.loop ? "another round" : undefined,
      labelStyle: { fill: "#f2b544", fontSize: 11 },
      labelBgStyle: { fill: "#0e1621" },
      style: { stroke: color, strokeWidth: 1.5, strokeDasharray: e.loop ? "5 4" : undefined },
      markerEnd: { type: MarkerType.ArrowClosed, color },
      pathOptions: e.loop ? { offset: 150, borderRadius: 10 } : undefined,
    };
  });
  return { nodes, edges };
}

export function WorkflowGraphView({ id, live }: { id: string; live: boolean }) {
  const graph = useQuery({
    queryKey: ["graph", id],
    queryFn: () => api.graph(id),
    refetchInterval: live ? 2_000 : false,
  });
  const flow = useMemo(() => (graph.data ? toFlow(graph.data) : null), [graph.data]);

  return (
    <section aria-label="Workflow graph" className="min-w-0">
      <QueryBoundary query={graph} rows={6}>
        {() =>
          flow && (
            <div className="h-[28rem] rounded-md border border-border bg-background">
              <ReactFlow
                nodes={flow.nodes}
                edges={flow.edges}
                nodeTypes={nodeTypes}
                fitView
                fitViewOptions={{ padding: 0.3 }}
                forceColorMode="dark"
                nodesDraggable={false}
                nodesConnectable={false}
                elementsSelectable={false}
                minZoom={0.3}
              >
                <Background color="#1b2a3d" gap={20} />
                <Controls showInteractive={false} />
              </ReactFlow>
            </div>
          )
        }
      </QueryBoundary>
      <p className="mt-2 text-xs text-muted-foreground">
        Node state comes from persisted trace events. The dashed edge is the supervisor sending work back for another
        round of evidence collection.
      </p>
    </section>
  );
}
