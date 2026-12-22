/** Pure graph logic of the Technical Topology View: filtering, branch / group collapsing, search, automatic layout, edge geometry and
 *  selection highlighting.  Everything here is derived from the normalized graph served by GET /deployment/topology - no relationship is
 *  ever created on the client. */
import dagre from "@dagrejs/dagre";
import type { HostState, IssueCategory, RelKey, TgEdge, TgNode, TopologyGraph } from "@/types";

export const ROLE_COLOR: Record<string, string> = { Console: "#4589ff", EP: "#8a3ffc", EC: "#33b1ff", FP: "#08bdba", DN: "#d12771", "App Host": "#ff832b", Extension: "#f1c21b", Unknown: "#8d8d8d" };
export const NODE_W = 232, NODE_H = 72;
const MAX_COLS = 10, SUBROW_GAP = 46;
const GAP_X = 28, RANK_GAP = 84, LANE_GAP = 72, LANE_HEAD = 30, GRID_GAP = 16, MIN_LANE_COLS = 4;

export type Lane = "topology" | "unlinked" | "unresolved" | "historical";
export const LANE_ORDER: Exclude<Lane, "topology">[] = ["unlinked", "unresolved", "historical"];
export const LANE_TITLE: Record<Exclude<Lane, "topology">, string> = {
  unlinked: "Hosts with no declared relationship",
  unresolved: "Hosts not declared in deployment.xml",
  historical: "Historical hosts (deleted / removed - not part of the active topology)",
};
export const REL_ORDER: RelKey[] = ["event_forwarding", "flow_processing", "data_node_attachment", "management", "component_association", "ha_pairing"];
export const REL_STYLE: Record<RelKey, { label: string; color: string; dash: string; width: number; arrow: "source" | "both" | "none"; note: string }> = {
  management: { label: "Management", color: "#4589ff", dash: "", width: 2, arrow: "none", note: "SSH tunnel declared between two hosts" },
  event_forwarding: { label: "Event forwarding", color: "#33b1ff", dash: "10 4", width: 2.2, arrow: "source", note: "eventCxn: child host sends events to its parent" },
  flow_processing: { label: "Flow processing", color: "#42be65", dash: "3 3", width: 2.2, arrow: "source", note: "flowCxn: flow processor sends flows to its parent" },
  data_node_attachment: { label: "Data node attachment", color: "#08bdba", dash: "12 3 2 3", width: 2.2, arrow: "source", note: "dnCxn: data node attached to its parent" },
  component_association: { label: "Component association", color: "#a8a8a8", dash: "1 5", width: 1.8, arrow: "none", note: "visibility / ariel / QRM connections between components" },
  ha_pairing: { label: "HA pairing", color: "#a56eff", dash: "6 4", width: 2.8, arrow: "both", note: "primary / secondary pair from the HA engine" },
};
export const UNRESOLVED_STYLE = { color: "#f1c21b", dash: "2 3" };
export const ISSUE_RANK: Record<IssueCategory, number> = { confirmed_problem: 0, unresolved: 1, insufficient_data: 2, valid_independent: 3 };

export interface TopoFilters { rels: ReadonlySet<RelKey>; hiddenTypes: ReadonlySet<string>; q: string }
export interface VNode {
  id: string; kind: "host" | "group"; lane: Lane; label: string; sub: string; type: string; role: string; status: HostState; x: number; y: number; w: number; h: number
  host?: TgNode; members: string[]; hiddenBelow: number; branch: boolean; match: boolean; worst: IssueCategory | null; ha: boolean
}
export interface Geom { d: string; s: { x: number; y: number; dir: 1 | -1 }; t: { x: number; y: number; dir: 1 | -1 }; mid: { x: number; y: number } }
export interface VEdge {
  id: string; source: string; target: string; relationship: RelKey; unresolved: boolean; count: number; ids: string[]; kinds: string[]; structural: boolean; geom: Geom
}
export interface VLane { lane: Exclude<Lane, "topology">; y: number; title: string; count: number; collapsed: boolean; toggle: boolean }
export interface View { nodes: VNode[]; edges: VEdge[]; lanes: VLane[]; width: number; height: number; matches: Set<string>; rep: Map<string, string>; filteredOut: number }

export const laneOf = (n: TgNode): Lane => (n.status === "historical" ? "historical" : n.status === "unresolved" ? "unresolved" : n.unlinked ? "unlinked" : "topology");

/** Large graphs start with only the parent chain, HA and the unresolved relationships drawn: the management / association lines would bury it. */
export function defaultFilters(g: TopologyGraph): TopoFilters {
  const big = g.edges.length > 150;
  const rels = new Set<RelKey>(g.relationship_types.map((t) => t.key).filter((k) => !big || (k !== "management" && k !== "component_association")));
  return { rels, hiddenTypes: new Set(), q: "" };
}
export const BIG_TOPOLOGY = 40;
/** Several historical hosts start folded into one card; on a large deployment every branch host (EP, FP ...) starts collapsed so the processing tier is readable. */
export const defaultCollapsed = (g: TopologyGraph): Set<string> => {
  const c = new Set<string>(g.nodes.filter((n) => n.status === "historical").length > 1 ? ["lane:historical"] : []);
  const top = g.nodes.filter((n) => laneOf(n) === "topology");
  if (top.length > BIG_TOPOLOGY) top.filter((n) => n.downstream.length > 0 && n.upstream.length > 0).forEach((n) => c.add(n.id));
  return c;
};

export function worstByHost(g: TopologyGraph): Map<string, IssueCategory> {
  const out = new Map<string, IssueCategory>();
  for (const i of g.validation.issues) for (const h of i.hosts) { const c = out.get(h); if (!c || ISSUE_RANK[i.category] < ISSUE_RANK[c]) out.set(h, i.category); }
  return out;
}

const clip = (v: number, lim: number) => Math.max(-lim, Math.min(lim, v));
/** Vertical bezier from the bottom (or top) of one card to the other; same-row edges arc above the row so they never cross the cards between. */
export function edgeGeom(a: { x: number; y: number }, b: { x: number; y: number }, offset: number): Geom {
  const dx = clip(offset, NODE_W / 2 - 14);
  const ax = a.x + NODE_W / 2 + dx, bx = b.x + NODE_W / 2 + dx;
  if (Math.abs(b.y - a.y) < NODE_H / 2) {
    const ay = a.y, h = 34 + Math.min(Math.abs(bx - ax) / 7, 90) + Math.abs(offset) * 1.5;
    return { d: `M${ax} ${ay} C${ax} ${ay - h} ${bx} ${ay - h} ${bx} ${ay}`, s: { x: ax, y: ay, dir: -1 }, t: { x: bx, y: ay, dir: -1 }, mid: { x: (ax + bx) / 2, y: ay - h * 0.75 } };
  }
  const down = b.y > a.y;
  const ay = down ? a.y + NODE_H : a.y, by = down ? b.y : b.y + NODE_H;
  const k = Math.max(28, Math.abs(by - ay) / 2);
  const sd: 1 | -1 = down ? 1 : -1;
  return { d: `M${ax} ${ay} C${ax} ${ay + sd * k} ${bx} ${by - sd * k} ${bx} ${by}`, s: { x: ax, y: ay, dir: sd }, t: { x: bx, y: by, dir: (-sd) as 1 | -1 }, mid: { x: (ax + bx) / 2, y: (ay + by) / 2 } };
}

export interface BuildOpts { filters: TopoFilters; collapsed: ReadonlySet<string> }

export function buildView(g: TopologyGraph, { filters, collapsed }: BuildOpts): View {
  const q = filters.q.trim().toLowerCase();
  const byId = new Map(g.nodes.map((n) => [n.id, n]));
  const worst = worstByHost(g);
  const matches = new Set(q ? g.nodes.filter((n) => n.hostname.toLowerCase().includes(q) || (n.ip ?? "").toLowerCase().includes(q) || n.appliance_ips.some((i) => i.includes(q)) || (n.host_id ?? "") === q).map((n) => n.id) : []);

  const children = new Map<string, string[]>(), parents = new Map<string, string[]>();
  for (const e of g.edges) if (e.structural) {
    children.set(e.source, [...(children.get(e.source) ?? []), e.target]);
    parents.set(e.target, [...(parents.get(e.target) ?? []), e.source]);
  }
  // a search never leaves a match hidden: its ancestors and its lane are expanded
  const reveal = new Set<string>();
  const up = (id: string) => { for (const p of parents.get(id) ?? []) if (!reveal.has(p)) { reveal.add(p); up(p); } };
  matches.forEach((m) => { up(m); reveal.add(`lane:${laneOf(byId.get(m)!)}`); });

  // branch collapse: a host is hidden when every one of its parents is collapsed or hidden
  const roots = new Set([...collapsed].filter((id) => byId.has(id) && !reveal.has(id) && (children.get(id)?.length ?? 0) > 0));
  const cand = new Set<string>();
  const walk = (id: string) => { for (const c of children.get(id) ?? []) if (!cand.has(c)) { cand.add(c); walk(c); } };
  roots.forEach(walk);
  const rep = new Map<string, string>();
  for (let changed = true; changed;) {
    changed = false;
    for (const d of cand) {
      if (rep.has(d)) continue;
      const ps = parents.get(d) ?? [];
      const hit = ps.length ? ps.every((p) => roots.has(p) || rep.has(p)) : false;
      if (hit) { const p = ps[0]!; rep.set(d, rep.get(p) ?? p); changed = true; }
    }
  }
  const hiddenBelow = new Map<string, number>();
  rep.forEach((r) => hiddenBelow.set(r, (hiddenBelow.get(r) ?? 0) + 1));

  const visible = g.nodes.filter((n) => !rep.has(n.id) && !filters.hiddenTypes.has(n.type));
  const filteredOut = g.nodes.filter((n) => filters.hiddenTypes.has(n.type)).length;
  const lanes = new Map<Lane, TgNode[]>();
  for (const n of visible) lanes.set(laneOf(n), [...(lanes.get(laneOf(n)) ?? []), n]);

  const vnodes: VNode[] = [];
  const mkHost = (n: TgNode, lane: Lane): VNode => ({ id: n.id, kind: "host", lane, label: n.hostname, sub: n.ip ?? "no IP address", type: n.type, role: n.role, status: n.status, x: 0, y: 0, w: NODE_W, h: NODE_H,
    host: n, members: [n.id], hiddenBelow: hiddenBelow.get(n.id) ?? 0, branch: roots.has(n.id) && !rep.has(n.id), match: matches.has(n.id), worst: worst.get(n.id) ?? null, ha: !!n.ha });
  const vlanes: VLane[] = [];
  const laneNodes = new Map<Lane, VNode[]>();
  for (const n of (lanes.get("topology") ?? []).slice().sort((a, b) => (a.level ?? 99) - (b.level ?? 99) || a.hostname.localeCompare(b.hostname))) vnodes.push(mkHost(n, "topology"));
  for (const lane of LANE_ORDER) {
    const members = (lanes.get(lane) ?? []).slice().sort((a, b) => a.hostname.localeCompare(b.hostname));
    if (!members.length) continue;
    const key = `lane:${lane}`;
    const grouped = collapsed.has(key) && !reveal.has(key) && members.length > 1;
    const out: VNode[] = [];
    if (grouped) {
      const id = `group:${lane}`;
      members.forEach((m) => rep.set(m.id, id));
      out.push({ id, kind: "group", lane, label: `${members.length} ${lane === "historical" ? "historical" : lane === "unresolved" ? "unresolved" : "unlinked"} hosts`, sub: "Click to expand", type: "Group", role: "Group", status: lane === "historical" ? "historical" : "unresolved",
        x: 0, y: 0, w: NODE_W, h: NODE_H, members: members.map((m) => m.id), hiddenBelow: 0, branch: false, match: false, worst: null, ha: false });
    } else members.forEach((m) => out.push(mkHost(m, lane)));
    laneNodes.set(lane, out);
    vlanes.push({ lane, y: 0, title: LANE_TITLE[lane], count: members.length, collapsed: grouped, toggle: members.length > 1 });
  }
  const inView = new Set<string>([...vnodes, ...[...laneNodes.values()].flat()].map((n) => n.id));
  const repOf = (id: string) => rep.get(id) ?? id;

  // edges: relationship filter, endpoints re-pointed to the collapsed card that now stands for them, parallel edges aggregated
  const agg = new Map<string, VEdge & { edges: TgEdge[] }>();
  for (const e of g.edges) {
    if (!filters.rels.has(e.relationship)) continue;
    const s = repOf(e.source), t = repOf(e.target);
    if (s === t || !inView.has(s) || !inView.has(t)) continue;
    const key = `${s}|${t}|${e.relationship}`;
    const cur = agg.get(key) ?? { id: e.id, source: s, target: t, relationship: e.relationship, unresolved: false, count: 0, ids: [], kinds: [], structural: false, geom: null as unknown as Geom, edges: [] };
    cur.count += 1; cur.ids.push(e.id); cur.edges.push(e);
    cur.unresolved = cur.unresolved || e.validation.status !== "validated";
    cur.structural = cur.structural || e.structural;
    e.kinds.forEach((k) => { if (!cur.kinds.includes(k)) cur.kinds.push(k); });
    if (cur.count > 1) cur.id = `agg:${key}`;
    agg.set(key, cur);
  }
  const vedges = [...agg.values()].map(({ edges: _e, ...v }) => v as VEdge);

  // layout: dagre ranks the topology lane from the structural edges; other edges only position hosts that have no structural edge.
  // It is computed from the unfiltered graph so toggling a relationship filter never moves a host.
  const top = vnodes;
  const topIds = new Set(top.map((n) => n.id));
  const lay: { source: string; target: string; structural: boolean; ha: boolean }[] = [];
  for (const e of g.edges) {
    const s = repOf(e.source), t = repOf(e.target);
    if (s !== t && topIds.has(s) && topIds.has(t)) lay.push({ source: s, target: t, structural: e.structural, ha: e.relationship === "ha_pairing" });
  }
  const structural = lay.filter((e) => e.structural);
  const hasStruct = new Set(structural.flatMap((e) => [e.source, e.target]));
  const extra = lay.filter((e) => !e.structural && !e.ha && (!hasStruct.has(e.source) || !hasStruct.has(e.target)));
  const dg = new dagre.graphlib.Graph();
  dg.setGraph({ rankdir: "TB", nodesep: GAP_X, ranksep: RANK_GAP, marginx: 0, marginy: 0, ranker: "network-simplex" });
  dg.setDefaultEdgeLabel(() => ({}));
  top.forEach((n) => dg.setNode(n.id, { width: n.w, height: n.h }));
  [...structural, ...extra].forEach((e) => dg.setEdge(e.source, e.target));
  dagre.layout(dg);
  let minX = Infinity, minY = Infinity, maxX = 0, maxY = 0;
  top.forEach((n) => { const p = dg.node(n.id)!; n.x = p.x - n.w / 2; n.y = p.y - n.h / 2; minX = Math.min(minX, n.x); minY = Math.min(minY, n.y); });
  if (!top.length) { minX = 0; minY = 0; }
  top.forEach((n) => { n.x -= minX; n.y -= minY; maxX = Math.max(maxX, n.x + n.w); maxY = Math.max(maxY, n.y + n.h); });

  // Wide ranks (e.g. 50 event collectors) are folded into several balanced rows - order along x is kept - so a large deployment stays readable when fitted.
  {
    const ranks = new Map<number, VNode[]>();
    top.forEach((n) => ranks.set(Math.round(n.y), [...(ranks.get(Math.round(n.y)) ?? []), n]));
    let shift = 0;
    for (const key of [...ranks.keys()].sort((a, b) => a - b)) {
      const row = ranks.get(key)!.sort((a, b) => a.x - b.x || a.label.localeCompare(b.label));
      const sub = Math.ceil(row.length / MAX_COLS), per = Math.ceil(row.length / sub);
      const center = (Math.min(...row.map((n) => n.x)) + Math.max(...row.map((n) => n.x + n.w))) / 2;
      for (let r = 0; r < sub; r++) {
        const chunk = row.slice(r * per, (r + 1) * per);
        const w = chunk.length * NODE_W + (chunk.length - 1) * GAP_X;
        chunk.forEach((n, i) => { n.x = center - w / 2 + i * (NODE_W + GAP_X); n.y = key + shift + r * (NODE_H + SUBROW_GAP); });
      }
      shift += (sub - 1) * (NODE_H + SUBROW_GAP);
    }
    const lo = top.length ? Math.min(...top.map((n) => n.x)) : 0;
    maxX = 0; maxY = 0;
    top.forEach((n) => { n.x -= lo; maxX = Math.max(maxX, n.x + n.w); maxY = Math.max(maxY, n.y + n.h); });
  }

  const laneWidth = Math.max(maxX, MIN_LANE_COLS * (NODE_W + GRID_GAP) - GRID_GAP);
  const cols = Math.max(1, Math.floor((laneWidth + GRID_GAP) / (NODE_W + GRID_GAP)));
  let y = top.length ? maxY + LANE_GAP : 0;
  for (const vl of vlanes) {
    vl.y = y;
    const ns = laneNodes.get(vl.lane) ?? [];
    ns.forEach((n, i) => { n.x = (i % cols) * (NODE_W + GRID_GAP); n.y = y + LANE_HEAD + Math.floor(i / cols) * (NODE_H + GRID_GAP); maxX = Math.max(maxX, n.x + n.w); });
    y += LANE_HEAD + Math.ceil(ns.length / cols) * (NODE_H + GRID_GAP) + 36;
    vnodes.push(...ns);
  }
  maxY = Math.max(maxY, y - 36);

  // geometry; parallel edges between the same two cards are fanned out horizontally
  const pos = new Map(vnodes.map((n) => [n.id, n]));
  const pairs = new Map<string, VEdge[]>();
  vedges.forEach((e) => { const k = [e.source, e.target].sort().join("|"); pairs.set(k, [...(pairs.get(k) ?? []), e]); });
  pairs.forEach((es) => es.sort((a, b) => REL_ORDER.indexOf(a.relationship) - REL_ORDER.indexOf(b.relationship)).forEach((e, i) => {
    e.geom = edgeGeom(pos.get(e.source)!, pos.get(e.target)!, (i - (es.length - 1) / 2) * 16);
  }));
  // keep the shortest, most important edges on top when drawn
  vedges.sort((a, b) => Number(a.unresolved) - Number(b.unresolved) || REL_ORDER.indexOf(b.relationship) - REL_ORDER.indexOf(a.relationship));
  return { nodes: vnodes, edges: vedges, lanes: vlanes, width: Math.max(maxX, 1), height: Math.max(maxY, 1), matches, rep, filteredOut };
}

export interface Highlight { nodes: Set<string>; edges: Set<string>; upstream: Set<string>; downstream: Set<string>; partner: string | null }
/** Selecting a host highlights its direct relationships plus everything upstream / downstream along the parent chain; an edge highlights both ends. */
export function highlightFor(view: View, sel: { node?: string | null; edge?: string | null }): Highlight | null {
  if (sel.edge) {
    const e = view.edges.find((x) => x.id === sel.edge);
    return e ? { nodes: new Set([e.source, e.target]), edges: new Set([e.id]), upstream: new Set(), downstream: new Set(), partner: null } : null;
  }
  const id = sel.node;
  if (!id || !view.nodes.some((n) => n.id === id)) return null;
  const st = view.edges.filter((e) => e.structural);
  const reach = (from: string, next: (e: VEdge) => string | null) => {
    const seen = new Set<string>(), stack = [from];
    while (stack.length) { const c = stack.pop()!; for (const e of st) { const n = next(e) === c ? (next === parentOf ? e.source : e.target) : null; if (n && !seen.has(n) && n !== from) { seen.add(n); stack.push(n); } } }
    return seen;
  };
  const upstream = reach(id, parentOf), downstream = reach(id, childOf);
  const chain = new Set([id, ...upstream, ...downstream]);
  const edges = new Set<string>(), nodes = new Set(chain);
  let partner: string | null = null;
  for (const e of view.edges) {
    const direct = e.source === id || e.target === id;
    if (direct) { nodes.add(e.source); nodes.add(e.target); edges.add(e.id); if (e.relationship === "ha_pairing") partner = e.source === id ? e.target : e.source; }
    else if (e.structural && chain.has(e.source) && chain.has(e.target)) edges.add(e.id);
  }
  return { nodes, edges, upstream, downstream, partner };
}
const parentOf = (e: VEdge) => e.target;   // walking up: from a child (target) to its parent (source)
const childOf = (e: VEdge) => e.source;    // walking down: from a parent (source) to its child (target)

/** Collapsed state after making a host visible (used by search results, validation issues and partner links). */
export function revealHost(g: TopologyGraph, collapsed: ReadonlySet<string>, id: string): Set<string> {
  const next = new Set(collapsed);
  const n = g.nodes.find((x) => x.id === id);
  if (n) next.delete(`lane:${laneOf(n)}`);
  const parents = new Map<string, string[]>();
  g.edges.filter((e) => e.structural).forEach((e) => parents.set(e.target, [...(parents.get(e.target) ?? []), e.source]));
  const stack = [id], seen = new Set<string>();
  while (stack.length) { const c = stack.pop()!; for (const p of parents.get(c) ?? []) if (!seen.has(p)) { seen.add(p); next.delete(p); stack.push(p); } }
  return next;
}

/** Hosts that have children and can therefore be collapsed as a branch. */
export const branchHosts = (g: TopologyGraph): string[] => [...new Set(g.edges.filter((e) => e.structural).map((e) => e.source))];

export const edgesOfHost = (g: TopologyGraph, id: string): TgEdge[] => g.edges.filter((e) => e.source === id || e.target === id);
