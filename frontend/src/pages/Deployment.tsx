import { Background, BackgroundVariant, Controls, MarkerType, MiniMap, Position, ReactFlow, Handle, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { CheckCircle2, AlertTriangle, XCircle, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Async, Kpi, PageHeader, RecoList, Section } from "@/components/common";
import { Badge, StatusBadge } from "@/components/ui/badges";
import { Button } from "@/components/ui/button";
import { Meter } from "@/components/charts/gauges";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useDeployment } from "@/lib/queries";
import { cn, fmtBytes, fmtNum, scoreColor, sevColor } from "@/lib/utils";
import type { DeploymentCheck, TopoNode, Topology } from "@/types";
import { LEVEL_NAME } from "@/lib/hierarchy";
import { ArchitectureView } from "@/components/architecture";
import { HaCard } from "@/components/HaCard";

export const ROLE_COLOR: Record<string, string> = { Console: "#4589ff", EP: "#8a3ffc", EC: "#33b1ff", FP: "#08bdba", DN: "#d12771", "App Host": "#ff832b", Extension: "#f1c21b", Unknown: "#8d8d8d" };
const ROLE_ORDER = ["Console", "EP", "EC", "FP", "DN", "App Host", "Extension", "Unknown"];
const NODE_W = 260, NODE_H = 190, GAP_X = 40, GAP_Y = 90;

const statusTone = (s: string) => (s === "healthy" ? "ok" : s === "warning" ? "medium" : s === "critical" ? "critical" : "unknown");

type NodeData = { node: TopoNode; selected: boolean; unlinked?: boolean } & Record<string, unknown>;

function HostNode({ data }: NodeProps<Node<NodeData>>) {
  const n = data.node;
  const color = ROLE_COLOR[n.role] ?? ROLE_COLOR.Unknown;
  return (
    <div className={cn("glass w-[260px] rounded-xl p-3 shadow-lg transition-all", data.selected && "ring-2 ring-primary")} style={{ borderColor: `${color}66`, boxShadow: `0 0 0 1px ${color}33, 0 10px 30px -12px ${color}66` }}
      data-testid={`node-${n.hostname}`}>
      <Handle type="target" position={Position.Top} className="!size-2 !border-0" style={{ background: color }} />
      <div className="flex items-center gap-2">
        <span className="rounded-md px-2 py-0.5 text-[11px] font-bold text-white" style={{ background: color }}>{n.role}</span>
        {n.ha_role && <Badge tone="info" className="!py-0">{n.ha_role}</Badge>}
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-muted-foreground"><span className="size-2 rounded-full" style={{ background: sevColor(statusTone(n.status)), boxShadow: `0 0 8px ${sevColor(statusTone(n.status))}` }} />{n.status}</span>
      </div>
      {data.unlinked && <div className="mt-1.5 rounded bg-sev-high/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-sev-high" data-testid={`unlinked-${n.hostname}`}>Unlinked host — no parent in deployment.xml</div>}
      <div className="mt-2 truncate text-sm font-semibold" title={n.hostname}>{n.hostname}</div>
      <div className="font-mono text-[11px] text-muted-foreground">{n.ip ?? "no ip"}</div>
      <div className="mt-2.5 grid grid-cols-3 gap-2 text-center">
        <div><div className="text-[10px] uppercase text-muted-foreground">EPS</div><div className="text-xs font-semibold tabular-nums">{n.eps != null ? fmtNum(n.eps) : "—"}</div></div>
        <div><div className="text-[10px] uppercase text-muted-foreground">FPM</div><div className="text-xs font-semibold tabular-nums">{n.fpm != null ? fmtNum(n.fpm) : "—"}</div></div>
        <div><div className="text-[10px] uppercase text-muted-foreground">Health</div><div className="text-xs font-semibold tabular-nums" style={{ color: scoreColor(n.health) }}>{Math.round(n.health)}</div></div>
      </div>
      <Meter className="mt-2" value={n.health} color={scoreColor(n.health)} />
      <Handle type="source" position={Position.Bottom} className="!size-2 !border-0" style={{ background: color }} />
    </div>
  );
}
const nodeTypes = { host: HostNode };

/** Automatic hierarchical layout. The graph is built ONLY from the evidenced hierarchy edges; roles never decide the position.
 *  Hosts without an evidenced relationship are placed on their own "unlinked" row and get no edge. */
export function layoutTopology(topo: Topology, selected: string | null): { nodes: Node<NodeData>[]; edges: Edge[] } {
  const ids = new Set(topo.nodes.map((n) => n.id));
  const hier = topo.edges.filter((e) => e.kind !== "ha" && ids.has(e.source) && ids.has(e.target));
  const linked = new Set<string>();
  hier.forEach((e) => { linked.add(e.source); linked.add(e.target); });
  topo.nodes.filter((n) => n.role === "Console" && topo.nodes.length === 1).forEach((n) => linked.add(n.id));

  const childrenMap = new Map<string, string[]>();
  const parentCount = new Map<string, number>();
  hier.forEach((e) => {
    childrenMap.set(e.source, [...(childrenMap.get(e.source) ?? []), e.target]);
    parentCount.set(e.target, (parentCount.get(e.target) ?? 0) + 1);
  });

  const nodeMap = new Map(topo.nodes.map((n) => [n.id, n]));
  const levels = new Map<string, number>();

  const roots = topo.nodes.filter((n) => linked.has(n.id) && !parentCount.get(n.id));
  if (roots.length === 0 && linked.size > 0) {
    const consoleNode = topo.nodes.find((n) => linked.has(n.id) && n.role === "Console") || topo.nodes.find((n) => linked.has(n.id));
    if (consoleNode) roots.push(consoleNode);
  }

  const queue: { id: string; depth: number }[] = roots.map((r) => ({ id: r.id, depth: (r.level != null ? r.level - 1 : 0) }));
  queue.forEach((q) => levels.set(q.id, q.depth));

  while (queue.length > 0) {
    const { id, depth } = queue.shift()!;
    const children = childrenMap.get(id) ?? [];
    for (const childId of children) {
      const childNode = nodeMap.get(childId);
      const childDepth = childNode?.level != null ? childNode.level - 1 : depth + 1;
      if (!levels.has(childId) || levels.get(childId)! < childDepth) {
        levels.set(childId, childDepth);
        queue.push({ id: childId, depth: childDepth });
      }
    }
  }

  topo.nodes.filter((n) => linked.has(n.id)).forEach((n) => {
    if (!levels.has(n.id)) {
      levels.set(n.id, n.level != null ? n.level - 1 : 0);
    }
  });

  const rows = new Map<number, TopoNode[]>();
  topo.nodes.filter((n) => linked.has(n.id)).forEach((n) => {
    const lvl = levels.get(n.id) ?? 0;
    rows.set(lvl, [...(rows.get(lvl) ?? []), n]);
  });

  const sortedLevels = [...rows.keys()].sort((a, b) => a - b);
  const maxRowLen = Math.max(1, ...sortedLevels.map((lvl) => (rows.get(lvl) ?? []).length));
  const fullWidth = maxRowLen * NODE_W + (maxRowLen - 1) * GAP_X;

  const pos = new Map<string, { x: number; y: number }>();
  let maxY = -NODE_H - GAP_Y;

  sortedLevels.forEach((lvl) => {
    const row = rows.get(lvl) ?? [];
    const rowWidth = row.length * NODE_W + (row.length - 1) * GAP_X;
    const startX = (fullWidth - rowWidth) / 2;
    const y = lvl * (NODE_H + GAP_Y);
    maxY = Math.max(maxY, y);
    row.forEach((n, i) => {
      pos.set(n.id, { x: startX + i * (NODE_W + GAP_X), y });
    });
  });

  topo.nodes.filter((n) => !linked.has(n.id)).forEach((n, i) => {
    pos.set(n.id, { x: i * (NODE_W + GAP_X), y: maxY + NODE_H + GAP_Y });
  });

  const nodes: Node<NodeData>[] = topo.nodes.map((n) => ({
    id: n.id,
    type: "host",
    position: pos.get(n.id) ?? { x: 0, y: 0 },
    data: { node: n, selected: selected === n.id, unlinked: !linked.has(n.id) && topo.nodes.length > 1 },
    draggable: true,
  }));

  const edges: Edge[] = topo.edges.filter((e) => ids.has(e.source) && ids.has(e.target)).map((e, i) => ({
    id: e.id ?? `e${i}`,
    source: e.source,
    target: e.target,
    animated: false,
    type: "smoothstep",
    style: {
      stroke: e.kind === "ha" ? "#f1c21b" : "hsl(var(--muted-foreground) / .7)",
      strokeWidth: e.kind === "ha" ? 2.5 : 1.6,
      strokeDasharray: e.kind === "ha" ? "6 4" : undefined,
    },
    markerEnd: { type: MarkerType.ArrowClosed, color: "hsl(var(--muted-foreground))" },
    label: e.kind === "ha" ? "HA" : (e.label ?? e.relationship ?? undefined),
    labelStyle: { fill: "hsl(var(--foreground))", fontSize: 10 },
    labelBgStyle: { fill: "hsl(var(--card))" },
    data: { evidence_source: e.evidence_source, evidence: e.evidence, confidence: e.confidence_pct, relationship: e.relationship },
  }));

  return { nodes, edges };
}

const CHECK_ICON = { PASS: <CheckCircle2 className="size-4 text-sev-ok" />, WARNING: <AlertTriangle className="size-4 text-sev-medium" />, CRITICAL: <XCircle className="size-4 text-sev-critical" /> } as const;
const CHECK_TONE = { PASS: "ok", WARNING: "medium", CRITICAL: "critical" } as const;

function EdgeDetail({ e, names, onClose }: { e: Edge; names: Record<string, string>; onClose: () => void }) {
  const d = (e.data ?? {}) as { evidence_source?: string; evidence?: string[]; confidence?: number; relationship?: string };
  const rows: [string, React.ReactNode][] = [["Source node", names[e.source] ?? e.source], ["Target node", names[e.target] ?? e.target], ["Relationship", d.relationship ?? "—"], ["Evidence source", d.evidence_source ?? "—"], ["Confidence", d.confidence != null ? `${d.confidence}%` : "—"]];
  return (
    <div className="card-surface p-4" role="region" aria-label="Relationship details">
      <div className="mb-2 flex items-center justify-between"><div className="font-semibold">Relationship</div><Button variant="ghost" size="icon" className="size-7" aria-label="Close relationship" onClick={onClose}><X /></Button></div>
      {rows.map(([k, v]) => <div key={k} className="flex justify-between gap-3 border-b py-1.5 text-sm last:border-0"><span className="text-muted-foreground">{k}</span><span className="text-right font-medium">{v}</span></div>)}
      {(d.evidence ?? []).length > 0 && <ul className="mt-2 space-y-1 text-xs text-muted-foreground">{(d.evidence ?? []).slice(0, 4).map((x, i) => <li key={i}>{x}</li>)}</ul>}
    </div>
  );
}

function Detail({ n, onClose }: { n: TopoNode; onClose: () => void }) {
  const rows: [string, React.ReactNode][] = [["Hostname", n.hostname], ["IP", n.ip], ["Role", n.role], ["Hierarchy level", n.level != null ? `${n.level} (${LEVEL_NAME(n.level)})` : "Unlinked"], ["Role confidence", n.role_confidence != null ? `${Math.round(n.role_confidence * 100)}%` : "—"], ["Detected from", (n.role_sources ?? []).join(", ") || "—"], ["Components", n.components.join(", ") || "—"], ["Version", n.version], ["Raw status", n.status_raw],
    ["EPS / FPM", `${n.eps != null ? fmtNum(n.eps) : "—"} / ${n.fpm != null ? fmtNum(n.fpm) : "—"}`], ["CPU / RAM / Disk", `${n.cpu_cores ?? "—"} cores / ${fmtBytes(n.memory_bytes, 0)} / ${fmtBytes(n.disk_bytes, 0)}`],
    ["Encryption token", n.token == null ? "—" : n.token ? "Present" : "Missing"], ["HA", n.ha_role ? `${n.ha_role}${n.ha_peer ? ` ↔ ${n.ha_peer}` : ""} (${n.ha_status ?? "unknown"})` : "Not in an HA pair"], ["Open notifications", n.notifications], ["Last seen", n.last_seen]];
  return (
    <div className="card-surface p-4" role="region" aria-label={`Details for ${n.hostname}`}>
      <div className="mb-2 flex items-center justify-between"><div className="flex items-center gap-2 font-semibold">{n.hostname}<StatusBadge status={n.status} /></div><Button variant="ghost" size="icon" className="size-7" aria-label="Close details" onClick={onClose}><X /></Button></div>
      {rows.map(([k, v]) => <div key={k} className="flex justify-between gap-3 border-b py-1.5 text-sm last:border-0"><span className="text-muted-foreground">{k}</span><span className="text-right font-medium">{v ?? "—"}</span></div>)}
    </div>
  );
}

function HierarchyPanels({ h }: { h: NonNullable<Topology["hierarchy"]> }) {
  const tone = { valid: "ok", invalid: "critical", unlinked: "medium" } as const;
  const rows = [...h.diagnostics].sort((a, b) => (a.level ?? 99) - (b.level ?? 99) || (a.hostname ?? "").localeCompare(b.hostname ?? ""));
  return (
    <>
      <Section title="Deployment diagnostics" description="Parent/child relationships read from deployment.xml. A host with no evidenced parent is shown as Unlinked — nothing is assumed."
        actions={<Badge tone={h.integrity.status === "PASS" ? "ok" : h.integrity.status === "WARNING" ? "medium" : "critical"}>Topology integrity: {h.integrity.status}</Badge>}>
        <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Deployment diagnostics">
          <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Host</th><th className="label-caps">Role</th><th className="label-caps">Level</th><th className="label-caps">Parent</th><th className="label-caps">Children</th><th className="label-caps">Source</th><th className="label-caps text-right">Confidence</th></tr></thead>
          <tbody>{rows.map((d) => (
            <tr key={d.id} className="border-b align-top last:border-0 [&>td]:py-2 [&>td]:pr-3">
              <td className="font-medium">{d.hostname}<div className="font-mono text-[11px] text-muted-foreground">id {d.managed_host_id}{d.ip ? ` · ${d.ip}` : ""}</div></td>
              <td><span className="rounded px-1.5 py-0.5 text-[11px] font-bold text-white" style={{ background: ROLE_COLOR[d.role] ?? ROLE_COLOR.Unknown }}>{d.role}</span></td>
              <td className="tabular-nums">{d.level ?? "—"}</td>
              <td>{d.parent ?? (d.state === "root" ? <span className="text-muted-foreground">Root</span> : <Badge tone="medium">Unlinked</Badge>)}</td>
              <td>{d.children.filter(Boolean).join(", ") || "—"}</td>
              <td className="text-muted-foreground">{d.source}</td>
              <td className="text-right tabular-nums">{d.confidence}%</td>
            </tr>))}</tbody>
        </table></div>
      </Section>
      <Section title="Topology validation" description="Each relationship is checked against the deployment evidence and the expected QRadar component hierarchy.">
        <ul className="divide-y" aria-label="Topology validation">
          {h.relationship_checks.map((c) => (
            <li key={c.id} className="flex gap-3 py-2.5">
              <span className="mt-0.5">{c.status === "valid" ? <CheckCircle2 className="size-4 text-sev-ok" /> : c.status === "invalid" ? <XCircle className="size-4 text-sev-critical" /> : <AlertTriangle className="size-4 text-sev-medium" />}</span>
              <div className="min-w-0 flex-1"><div className="flex items-center gap-2"><span className="text-sm font-medium">{c.rule}</span><Badge tone={tone[c.status]}>{c.status === "valid" ? "Valid" : c.status === "invalid" ? "Invalid" : "Unlinked"}</Badge></div>
                <p className="mt-0.5 text-sm text-muted-foreground">{c.detail}</p></div>
            </li>))}
          {h.relationship_checks.length === 0 && <li className="py-2.5 text-sm text-muted-foreground">deployment.xml declares no host-to-host relationship.</li>}
        </ul>
        <ul className="mt-3 space-y-1 border-t pt-3 text-sm" aria-label="Topology integrity">
          {h.integrity.checks.map((c) => <li key={c.id} className="flex items-start gap-2"><Badge tone={c.status === "PASS" ? "ok" : c.status === "WARNING" ? "medium" : "critical"}>{c.status}</Badge><span><span className="font-medium">{c.name}.</span> <span className="text-muted-foreground">{c.detail}</span></span></li>)}
        </ul>
      </Section>
    </>
  );
}

export default function Deployment() {
  const { id } = useAssessmentCtx();
  const q = useDeployment(id, true);
  const [sel, setSel] = useState<string | null>(null);
  const [edgeInfo, setEdgeInfo] = useState<Edge | null>(null);
  const [view, setView] = useState<"architecture" | "technical">("architecture");
  const topo = q.data?.topology;
  const graph = useMemo(() => (topo ? layoutTopology(topo, sel) : { nodes: [], edges: [] }), [topo, sel]);
  const selected = topo?.nodes.find((n) => n.id === sel) ?? null;

  return (
    <div>
      <PageHeader title="Deployment" description="Managed host topology, high-availability analysis and automated deployment validation." />
      <Async q={q} rows={2}>
        {({ topology, checks, environment }) => {
          const counts = { PASS: 0, WARNING: 0, CRITICAL: 0 };
          checks.forEach((c) => { counts[c.status]++; });
          const ha = topology.ha;
          return (
            <div className="space-y-6">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
                {ROLE_ORDER.map((r) => <Kpi key={r} label={r} value={topology.role_counts[r] ?? 0} tone={undefined} icon={<span className="size-2.5 rounded-sm" style={{ background: ROLE_COLOR[r] }} />} />)}
              </div>
              <div className="grid gap-4 xl:grid-cols-[1fr_320px]">
                <div className="card-surface overflow-hidden">
                  <div role="tablist" aria-label="Diagram view" className="flex gap-1 border-b p-2">
                    {([["architecture", "Architecture View"], ["technical", "Technical Topology View"]] as const).map(([k, label]) => (
                      <button key={k} role="tab" aria-selected={view === k} onClick={() => setView(k)} className={cn("rounded-md px-3 py-1.5 text-sm font-medium transition-colors", view === k ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted")}>{label}</button>
                    ))}
                  </div>
                  {view === "architecture" ? <div className="p-3"><ArchitectureView id={id} selected={sel} onSelectHost={(h) => setSel(h === sel ? null : h)} /></div> : (
                  <div className="h-[620px] w-full" data-testid="topology-canvas">
                    <ReactFlow nodes={graph.nodes} edges={graph.edges} onEdgeClick={(_, e) => setEdgeInfo(e.id === edgeInfo?.id ? null : e)} nodeTypes={nodeTypes} fitView fitViewOptions={{ padding: 0.2 }} minZoom={0.3} maxZoom={1.6} nodesConnectable={false}
                      onNodeClick={(_, n) => setSel(n.id === sel ? null : n.id)} onPaneClick={() => setSel(null)} proOptions={{ hideAttribution: true }} colorMode="system">
                      <Background variant={BackgroundVariant.Dots} gap={22} size={1.2} color="hsl(var(--muted-foreground) / .3)" />
                      <Controls showInteractive={false} />
                      <MiniMap pannable zoomable nodeColor={(n) => ROLE_COLOR[(n.data as NodeData).node.role] ?? "#888"} maskColor="hsl(var(--background) / .7)" />
                    </ReactFlow>
                  </div>
                  )}
                </div>
                <div className="space-y-4">
                  {edgeInfo && <EdgeDetail e={edgeInfo} names={Object.fromEntries((topo?.nodes ?? []).map((n) => [n.id, n.hostname]))} onClose={() => setEdgeInfo(null)} />}
                  {selected ? <Detail n={selected} onClose={() => setSel(null)} /> : <div className="card-surface p-4 text-sm text-muted-foreground">Select a host in the diagram to see its details.</div>}
                  {q.data?.ha_assessment && <HaCard ha={q.data.ha_assessment} evidence={ha.evidence ?? []} />}
                </div>
              </div>

              <Section title="Deployment summary" description="Version and the evidence behind the host roles shown above.">
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Kpi label="QRadar version" value={topology.version?.value ?? environment?.version ?? "—"} sub={topology.version?.source ?? environment?.version_source ?? undefined} />
                  <Kpi label="Hosts" value={topology.nodes.length} /><Kpi label="Unclassified hosts" value={(topology.unknown ?? []).length} tone={(topology.unknown ?? []).length ? "high" : undefined} />
                  <Kpi label="Removed / excluded" value={(topology.excluded ?? []).length} />
                </div>
              </Section>
              {(topology.role_validation ?? []).length > 0 && (
                <Section title="Host role validation" description="Roles are derived from capabilities and assignments in the bundle, never from hostnames.">
                  <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Host role validation">
                    <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Hostname</th><th className="label-caps">Detected role</th><th className="label-caps">Detection source</th><th className="label-caps text-right">Confidence</th></tr></thead>
                    <tbody>{(topology.role_validation ?? []).map((r) => <tr key={r.id} className="border-b last:border-0 [&>td]:py-2 [&>td]:pr-3"><td className="font-medium">{r.hostname}</td><td><span className="rounded px-1.5 py-0.5 text-[11px] font-bold text-white" style={{ background: ROLE_COLOR[r.role] ?? ROLE_COLOR.Unknown }}>{r.role}</span></td><td className="text-muted-foreground">{r.detection_source || "—"}</td><td className="text-right tabular-nums">{Math.round(r.confidence * 100)}%</td></tr>)}</tbody>
                  </table></div>
                </Section>
              )}
              {(topology.unknown ?? []).length > 0 && (
                <Section title="Unclassified hosts" description="Hosts for which no role evidence was found.">
                  <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Unclassified hosts">
                    <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Hostname</th><th className="label-caps">Reason not classified</th><th className="label-caps">Data sources searched</th><th className="label-caps">Missing capability</th></tr></thead>
                    <tbody>{(topology.unknown ?? []).map((u) => <tr key={u.id} className="border-b last:border-0 align-top [&>td]:py-2 [&>td]:pr-3"><td className="font-medium">{u.hostname}</td><td>{u.reason}</td><td className="text-muted-foreground">{u.searched.join(", ")}</td><td className="text-muted-foreground">{u.missing.join(", ")}</td></tr>)}</tbody>
                  </table></div>
                </Section>
              )}
              {(topology.excluded ?? []).length > 0 && (
                <Section title="Removed hosts not shown in the topology" description="These managed host rows are not part of the active deployment and are not counted.">
                  <ul className="divide-y text-sm">{(topology.excluded ?? []).map((x) => <li key={x.id} className="flex flex-wrap justify-between gap-2 py-2"><span className="font-medium">{x.hostname || `(unnamed host ${x.id})`}{x.ip ? ` · ${x.ip}` : ""}</span><span className="text-muted-foreground">{x.reason}</span></li>)}</ul>
                </Section>
              )}

              {topology.hierarchy && <HierarchyPanels h={topology.hierarchy} />}

              <Section title="Deployment validation" description="Automated consistency checks run against deployment.xml, managed host data and tunnel configuration."
                actions={<div className="flex gap-1.5"><Badge tone="ok">{counts.PASS} pass</Badge><Badge tone="medium">{counts.WARNING} warning</Badge><Badge tone="critical">{counts.CRITICAL} critical</Badge></div>}>
                <ul className="divide-y">
                  {checks.map((c: DeploymentCheck) => (
                    <li key={c.id} className="flex gap-3 py-3">
                      <span className="mt-0.5">{CHECK_ICON[c.status]}</span>
                      <div className="min-w-0 flex-1"><div className="flex items-center gap-2"><span className="text-sm font-medium">{c.name}</span><Badge tone={CHECK_TONE[c.status]}>{c.status}</Badge></div>
                        <p className="mt-0.5 text-sm text-muted-foreground">{c.detail}</p>
                        {c.recommendation && c.status !== "PASS" && <div className="mt-2"><RecoList items={[c.recommendation]} /></div>}</div>
                    </li>
                  ))}
                </ul>
              </Section>
            </div>
          );
        }}
      </Async>
    </div>
  );
}
