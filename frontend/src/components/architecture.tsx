import { Download, Maximize2, Minimize2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badges";
import { Button } from "@/components/ui/button";
import { downloadUrl } from "@/lib/api";
import { useArchitecture, useDeploymentTopology } from "@/lib/queries";
import { REL_STYLE } from "@/lib/topologyGraph";
import type { ArchEdge, ArchItem, ArchScene, TgEdge, TgNode } from "@/types";

/** Units of the scene a host belongs to: its own card, or the aggregated card of the collapsed group that contains it. */
export function unitOf(scene: ArchScene, host: string): string {
  const g = scene.groups.find((x) => x.collapsed && x.members?.includes(host));
  return g ? `g:${g.key}` : host;
}

/** Highlight state of a selected host: the connectors that carry one of its relationships and the cards at their other ends. */
export function archHighlight(scene: ArchScene, host: string | null) {
  if (!host) return null;
  const units = new Set<string>([unitOf(scene, host)]);
  const edges = new Set<string>();
  const hosts = new Set<string>();
  for (const e of [...scene.edges, ...(scene.ha_links ?? []).map((h) => ({ id: h.id, source: h.source, target: h.target, hosts: h.hosts.map((x) => ({ parent: x.a, child: x.b })) }))]) {
    const mine = (e.hosts as { parent: string; child: string }[]).filter((h) => h.parent === host || h.child === host);
    if (!mine.length) continue;
    if (e.id) edges.add(e.id);
    mine.forEach((h) => { const o = h.parent === host ? h.child : h.parent; hosts.add(o); units.add(unitOf(scene, o)); });
  }
  return { units, edges, hosts };
}

/** Plain SVG drawing of a server-built architecture scene: layered rows, role groups and one orthogonal connector per host-to-host relationship
 *  (a collapsed group is the only place where relationships are merged into a counted connector). Clicking a group header or an aggregated card
 *  toggles collapse / expand; clicking a host card selects it and highlights its connections; clicking a connector inspects it. */
export function ArchitectureCanvas({ scene, onToggle, onSelectHost, selected, onSelectEdge, edgeSel }: {
  scene: ArchScene; onToggle: (key: string) => void; onSelectHost: (id: string) => void; selected: string | null; onSelectEdge?: (id: string) => void; edgeSel?: string | null
}) {
  const hl = useMemo(() => archHighlight(scene, selected), [scene, selected]);
  const dim = (it: ArchItem) => {
    if (!hl) return undefined;
    if ("edge" in it && it.edge) return hl.edges.has(it.edge) ? undefined : 0.12;
    if ("g" in it && it.g) return hl.units.has(it.g) ? undefined : 0.35;
    return undefined;
  };
  const render = (it: ArchItem, i: number) => {
    const op = dim(it);
    switch (it.t) {
      case "rect": {
        const host = it.ref?.host, group = it.ref?.group;
        const click = host ? () => onSelectHost(host) : group ? () => onToggle(group) : undefined;
        const testid = host ? `arch-host-${host}` : group ? `arch-group-${group}` : undefined;
        const isSel = host != null && host === selected;
        const linked = host != null && !!hl?.hosts.has(host);
        return (
          <rect key={i} x={it.x} y={it.y} width={it.w} height={it.h} rx={it.rx} fill={it.fill} stroke={isSel ? "#0f62fe" : linked ? "#0043ce" : it.stroke} strokeWidth={isSel ? 4 : linked ? 3 : it.sw}
            opacity={op} data-testid={testid} data-connected={linked || undefined} onClick={click} style={click ? { cursor: "pointer" } : undefined} role={click ? "button" : undefined} aria-label={click ? it.tip : undefined}>
            {it.tip && <title>{it.tip}</title>}
          </rect>
        );
      }
      case "text": return <text key={i} x={it.x} y={it.y} fontSize={it.size} fill={it.fill} fontWeight={it.bold ? 700 : 400} textAnchor={it.anchor} pointerEvents="none" opacity={op}>{it.s}</text>;
      case "circle": return <circle key={i} cx={it.cx} cy={it.cy} r={it.r} fill={it.fill} opacity={op} />;
      case "path": {
        const pts = it.pts.map((p) => p.join(",")).join(" ");
        const on = it.edge != null && (hl?.edges.has(it.edge) || edgeSel === it.edge);
        return (
          <g key={i} opacity={op} data-edge={it.edge} data-testid={it.edge ? `arch-edge-${it.edge}` : undefined}>
            <polyline points={pts} fill="none" stroke={it.stroke} strokeWidth={on ? it.sw + 1.6 : it.sw} strokeDasharray={it.dash} strokeLinejoin="round" />
            {it.edge && onSelectEdge && <polyline points={pts} fill="none" stroke="transparent" strokeWidth={10} style={{ cursor: "pointer" }} onClick={() => onSelectEdge(it.edge!)} />}
          </g>
        );
      }
      case "poly": return <polygon key={i} points={it.pts.map((p) => p.join(",")).join(" ")} fill={it.fill} opacity={op} />;
    }
  };
  return (
    <div className="overflow-auto rounded-md bg-white p-2" data-testid="architecture-canvas">
      <svg viewBox={`0 0 ${scene.width} ${scene.height}`} width="100%" style={{ minWidth: Math.min(scene.width, 900), fontFamily: scene.font }} role="img" aria-label="Deployment architecture diagram">
        <rect width={scene.width} height={scene.height} fill="#ffffff" />
        {scene.items.map(render)}
      </svg>
    </div>
  );
}

const KIND_REL: Record<string, keyof typeof REL_STYLE> = { event: "event_forwarding", flow: "flow_processing", dn: "data_node_attachment", mgmt: "management", assoc: "component_association", ha: "ha_pairing" };

function ConnectionDetail({ edge, names, onClose }: { edge: ArchEdge; names: Map<string, string>; onClose: () => void }) {
  const nm = (id: string) => names.get(id) ?? id;
  return (
    <div className="card-surface p-4" role="region" aria-label="Connection details" data-testid="arch-edge-details">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="text-sm font-semibold">{edge.aggregated ? `${edge.count} host-level relationships (merged because a group is collapsed)` : `${nm(edge.hosts[0]?.parent ?? edge.source)} → ${nm(edge.hosts[0]?.child ?? edge.target)}`}</div>
        <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close connection details">Close</Button>
      </div>
      <ul className="max-h-64 space-y-2 overflow-auto text-xs">
        {edge.hosts.map((h, i) => (
          <li key={`${h.parent}-${h.child}-${i}`} className="rounded-md border p-2">
            <div className="font-medium">{nm(h.parent)} → {nm(h.child)}</div>
            <div className="text-muted-foreground">Direction: {nm(h.child)} sends to {nm(h.parent)} · Type: {(h.relationships ?? edge.relationships).join(", ") || "N/A"}</div>
            {(h.evidence ?? []).slice(0, 2).map((t) => <div key={t} className="mt-1 text-muted-foreground">{t}</div>)}
          </li>))}
      </ul>
    </div>
  );
}

/** Right-hand panel for the selected host: identity, connected hosts, relationship types, HA partner and the deployment.xml evidence of each connection. */
export function HostConnections({ id, hostId, onSelectHost }: { id: string; hostId: string; onSelectHost: (id: string) => void }) {
  const q = useDeploymentTopology(id, true);
  const g = q.data;
  const n: TgNode | undefined = g?.nodes.find((x) => x.id === hostId);
  if (!g || !n) return q.isLoading ? <div className="card-surface p-4 text-sm text-muted-foreground">Loading connections…</div> : null;
  const names = new Map(g.nodes.map((x) => [x.id, x.hostname]));
  const nm = (i: string) => names.get(i) ?? i;
  const mine: TgEdge[] = g.edges.filter((e) => e.source === hostId || e.target === hostId);
  const connected = [...new Set(mine.filter((e) => e.relationship !== "ha_pairing").map((e) => (e.source === hostId ? e.target : e.source)))];
  const types = [...new Set(mine.map((e) => REL_STYLE[e.relationship].label))];
  const row = (k: string, v: React.ReactNode) => <div key={k} className="flex justify-between gap-3 border-b py-1.5 text-sm last:border-0"><span className="shrink-0 text-muted-foreground">{k}</span><span className="break-all text-right font-medium">{v ?? "N/A"}</span></div>;
  return (
    <div className="card-surface p-4" role="region" aria-label={`Connections of ${n.hostname}`} data-testid="host-connections">
      <div className="label-caps mb-1">Selected host</div>
      <div className="mb-2 break-all font-semibold" title={n.hostname}>{n.hostname}</div>
      {row("IP address", n.ip || "N/A")}
      {row("Host type", n.type || "N/A")}
      {row("Host ID", n.host_id || "N/A")}
      {row("HA partner", n.ha?.partner ? <button className="text-primary underline-offset-2 hover:underline" onClick={() => onSelectHost(n.ha!.partner!)}>{nm(n.ha.partner)}</button> : n.ha ? "Appliance pair (same host)" : "N/A")}
      {row("Relationship types", types.join(", ") || "N/A")}
      <div className="label-caps mb-1 mt-3">Connected hosts ({connected.length})</div>
      {connected.length === 0 ? <p className="text-sm text-muted-foreground">N/A - deployment.xml declares no relationship that resolves to this host.</p> : (
        <ul className="max-h-72 space-y-1 overflow-auto pr-1" data-testid="connected-hosts">
          {connected.map((c) => {
            const es = mine.filter((e) => (e.source === hostId ? e.target : e.source) === c && e.relationship !== "ha_pairing");
            return (
              <li key={c} className="rounded-md border p-2 text-xs">
                <button className="font-medium text-primary underline-offset-2 hover:underline" onClick={() => onSelectHost(c)}>{nm(c)}</button>
                {es.map((e) => (
                  <div key={e.id} className="mt-1 text-muted-foreground">
                    <span className="font-medium text-foreground">{REL_STYLE[e.relationship].label}</span> · {e.source === hostId ? "to" : "from"} this host · <Badge tone={e.validation.status === "validated" ? "ok" : "medium"} className="!py-0">{e.validation.status}</Badge>
                    {e.evidence[0] && <div className="mt-0.5">Evidence: {e.evidence[0].text}{e.evidence_total > 1 ? ` (+${e.evidence_total - 1} more)` : ""}</div>}
                  </div>))}
              </li>);
          })}
        </ul>)}
    </div>
  );
}

export function ArchitectureView({ id, selected, onSelectHost }: { id: string; selected: string | null; onSelectHost: (id: string) => void }) {
  const [expand, setExpand] = useState<string[]>([]);
  const [collapse, setCollapse] = useState<string[]>([]);
  const [edgeSel, setEdgeSel] = useState<string | null>(null);
  const q = useArchitecture(id, true, expand, collapse);
  const topo = useDeploymentTopology(id, true);
  const scene = q.data;
  const names = useMemo(() => new Map((topo.data?.nodes ?? []).map((n) => [n.id, n.hostname])), [topo.data]);
  const toggle = (key: string) => {
    const g = scene?.groups.find((x) => x.key === key);
    if (!g) return;
    if (g.collapsed) { setCollapse((c) => c.filter((k) => k !== key)); setExpand((e) => (e.includes(key) ? e : [...e, key])); }
    else { setExpand((e) => e.filter((k) => k !== key)); setCollapse((c) => (c.includes(key) ? c : [...c, key])); }
  };
  const groups = scene?.groups.filter((g) => g.toggle) ?? [];
  const allOpen = groups.length > 0 && groups.every((g) => !g.collapsed);
  const setAll = (open: boolean) => { const keys = groups.map((g) => g.key); setExpand(open ? keys : []); setCollapse(open ? [] : keys); };
  const qs = new URLSearchParams({ ...(expand.length ? { expand: expand.join(",") } : {}), ...(collapse.length ? { collapse: collapse.join(",") } : {}) });
  const dl = (fmt: "svg" | "png", target: string) => downloadUrl(`/api/assessments/${id}/deployment/architecture?${new URLSearchParams({ format: fmt, target, ...Object.fromEntries(qs) })}`);
  const edge = scene?.edges.find((e) => e.id === edgeSel);
  const r = scene?.relationships;
  const kinds = [...new Set((scene?.edges ?? []).map((e) => e.kind).filter(Boolean) as string[]), ...((scene?.ha_links?.length ?? 0) > 0 ? ["ha"] : [])];
  return (
    <div className="space-y-3" data-testid="architecture-view">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-xs text-muted-foreground">Every line is one host-to-host relationship declared in deployment.xml. Expand a group to see each host's own connections; click a host to highlight them.</p>
        <div className="ml-auto flex flex-wrap gap-2">
          {groups.length > 0 && <Button size="sm" variant="outline" onClick={() => setAll(!allOpen)}>{allOpen ? <Minimize2 /> : <Maximize2 />}{allOpen ? "Collapse all groups" : "Expand all groups"}</Button>}
          <Button size="sm" variant="outline" asChild><a href={dl("svg", "pptx")} download><Download />SVG</a></Button>
          <Button size="sm" variant="outline" asChild><a href={dl("png", "pptx")} download><Download />PNG</a></Button>
        </div>
      </div>
      {q.isLoading && <div className="card-surface p-6 text-sm text-muted-foreground">Building architecture view…</div>}
      {q.isError && <div className="card-surface p-6 text-sm text-sev-critical">The architecture view could not be built.</div>}
      {scene && (scene.groups.length ? <ArchitectureCanvas scene={scene} onToggle={toggle} onSelectHost={onSelectHost} selected={selected} onSelectEdge={setEdgeSel} edgeSel={edgeSel} /> : <div className="card-surface p-6 text-sm text-muted-foreground">No deployment information was found in the bundle.</div>)}
      {scene && kinds.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground" data-testid="arch-legend">
          {kinds.map((k) => { const s = REL_STYLE[KIND_REL[k] ?? "component_association"]; return <span key={k} className="flex items-center gap-1.5"><svg width="24" height="6"><line x1="0" y1="3" x2="24" y2="3" stroke={k === "event" ? "#1192e8" : k === "dn" ? "#009d9a" : k === "ha" ? "#8a3ffc" : s.color} strokeWidth="2.4" strokeDasharray={k === "ha" ? "6 4" : k === "assoc" ? "2 4" : undefined} /></svg>{s.label}</span>; })}
          {r && <span className="ml-auto" data-testid="arch-rel-counts">{r.hosts} hosts · {r.host_level} host-level relationships · {r.connectors} connectors drawn{r.inside_collapsed_groups ? ` · ${r.inside_collapsed_groups} inside collapsed groups` : ""} · {r.ha_pairs} HA pairs</span>}
        </div>
      )}
      {edge && <ConnectionDetail edge={edge} names={names} onClose={() => setEdgeSel(null)} />}
      {scene && (
        <div className="card-surface p-4" data-testid="architecture-summary">
          <div className="label-caps mb-2">Deployment architecture summary</div>
          <ul className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2 xl:grid-cols-3">{scene.summary.lines.map((l) => <li key={l} className="flex items-start gap-2"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-primary" />{l}</li>)}</ul>
        </div>
      )}
    </div>
  );
}
