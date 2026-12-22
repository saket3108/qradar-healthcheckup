import { describe, expect, it } from "vitest";
import { buildExportSvg } from "@/components/TopologyCanvas";
import { branchHosts, buildView, defaultCollapsed, defaultFilters, highlightFor, laneOf, NODE_H, NODE_W, REL_STYLE, revealHost, worstByHost, type TopoFilters } from "@/lib/topologyGraph";
import large from "@/test/fixtures/topology_large.json";
import small from "@/test/fixtures/topology.json";
import type { RelKey, TopologyGraph } from "@/types";

const L = large as unknown as TopologyGraph;
const S = small as unknown as TopologyGraph;
const id = (g: TopologyGraph, host: string) => g.nodes.find((n) => n.hostname === host)!.id;
const all = (g: TopologyGraph): TopoFilters => ({ rels: new Set(g.relationship_types.map((t) => t.key)), hiddenTypes: new Set(), q: "" });
const open = (g: TopologyGraph, f: Partial<TopoFilters> = {}, collapsed: string[] = []) => buildView(g, { filters: { ...all(g), ...f }, collapsed: new Set(collapsed) });

describe("topology view model", () => {
  it("draws every active, linked host once and every evidenced relationship as one line", () => {
    const v = open(S);
    expect(v.nodes).toHaveLength(S.nodes.length);
    expect(v.edges).toHaveLength(S.edges.length);
    expect(v.edges.every((e) => e.geom.d.startsWith("M"))).toBe(true);
    expect(new Set(v.edges.map((e) => e.relationship))).toEqual(new Set(S.edges.map((e) => e.relationship)));
  });

  it("lays out left to right (Console > EP > EC) and never joins the Console straight to an EC", () => {
    const v = open(S);
    const x = (h: string) => v.nodes.find((n) => n.label === h)!.x;
    expect(x("qr-console01")).toBeLessThan(x("qr-ep01"));
    expect(x("qr-ep01")).toBeLessThan(x("qr-ec01"));
    expect(x("qr-fp01")).toBeLessThan(x("qr-dn01"));
    expect(v.edges.some((e) => e.source === id(S, "qr-console01") && e.target === id(S, "qr-ec01"))).toBe(false);
  });

  it("keeps cards from overlapping on a 82 host deployment", () => {
    const v = open(L, { rels: new Set<RelKey>(["event_forwarding", "flow_processing", "data_node_attachment"]) });
    for (let i = 0; i < v.nodes.length; i++) for (let j = i + 1; j < v.nodes.length; j++) {
      const a = v.nodes[i]!, b = v.nodes[j]!;
      const overlap = a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
      expect(overlap, `${a.label} / ${b.label}`).toBe(false);
    }
    expect(v.nodes.every((n) => n.x >= 0 && n.y >= 0 && n.x + n.w <= v.width + 1 && n.y + n.h <= v.height + 1)).toBe(true);
  });

  it("the layout does not move when a relationship filter is toggled", () => {
    const a = open(L), b = open(L, { rels: new Set<RelKey>(["event_forwarding"]) });
    const at = (v: typeof a, h: string) => { const n = v.nodes.find((x) => x.label === h)!; return [n.x, n.y]; };
    expect(at(b, "ec10")).toEqual(at(a, "ec10"));
    expect(at(b, "ep03")).toEqual(at(a, "ep03"));
  });

  it("filters by relationship type: unticked types draw no line", () => {
    const v = open(L, { rels: new Set<RelKey>(["flow_processing"]) });
    expect(v.edges.length).toBeGreaterThan(0);
    expect(v.edges.every((e) => e.relationship === "flow_processing")).toBe(true);
    expect(open(L, { rels: new Set() }).edges).toHaveLength(0);
  });

  it("filters by host type and reports how many hosts were hidden", () => {
    const v = open(L, { hiddenTypes: new Set(["Event Collector"]) });
    expect(v.nodes.some((n) => n.type === "Event Collector")).toBe(false);
    expect(v.filteredOut).toBe(L.nodes.filter((n) => n.type === "Event Collector").length);     // 50 attached + the unlinked one
    expect(v.edges.every((e) => v.nodes.some((n) => n.id === e.source) && v.nodes.some((n) => n.id === e.target))).toBe(true);
  });

  it("starts with event forwarding, flow processing and data node attachments only; management, association and HA stay in the graph, hidden", () => {
    for (const g of [S, L]) {
      expect([...defaultFilters(g).rels].sort()).toEqual(["data_node_attachment", "event_forwarding", "flow_processing"]);
      const v = buildView(g, { filters: defaultFilters(g), collapsed: new Set() });
      expect(v.edges.every((e) => ["event_forwarding", "flow_processing", "data_node_attachment"].includes(e.relationship))).toBe(true);
      expect(g.edges.some((e) => e.relationship === "management")).toBe(true);                      // nothing was removed from the underlying graph
    }
    const onlyMgmt = { ...S, edges: S.edges.filter((e) => e.relationship === "management"), relationship_types: S.relationship_types.filter((t) => t.key === "management") } as TopologyGraph;
    expect(defaultFilters(onlyMgmt).rels.has("management")).toBe(true);                             // a deployment without the primary types still shows what it has
  });

  it("keeps every relationship: switching all types on draws exactly the edges of the graph", () => {
    expect(open(S).edges).toHaveLength(S.edges.length);
    expect(open(L).edges).toHaveLength(L.edges.length);
  });

  it("routes lines orthogonally from the right side of a card to the left side of the next column, never through a card", () => {
    for (const g of [S, L]) {
      const v = open(g, {}, g === L ? [] : []);
      const cards = v.nodes.filter((n) => n.lane === "topology");
      for (const e of v.edges) {
        expect(e.geom.vertical).toBeUndefined();
        const nums = (e.geom.d.match(/-?\d+(\.\d+)?/g) ?? []).map(Number);
        const pts: [number, number][] = []; for (let i = 0; i + 1 < nums.length; i += 2) pts.push([nums[i]!, nums[i + 1]!]);
        const segs = pts.slice(0, -1).map((p, i) => [p, pts[i + 1]!] as const).filter(([a, b]) => a[1] === b[1] && Math.abs(a[0] - b[0]) > 40);   // the long horizontal runs
        for (const [a, b] of segs) for (const c of cards) {
          if (c.id === e.source || c.id === e.target) continue;
          const inside = Math.max(a[0], b[0]) > c.x + 1 && Math.min(a[0], b[0]) < c.x + c.w - 1 && a[1] > c.y && a[1] < c.y + c.h;
          expect(inside, `${e.id} crosses ${c.label}`).toBe(false);
        }
      }
    }
  });

  it("gives parallel relationships between the same two hosts separate, individual lines", () => {
    const e0 = L.edges.find((e) => e.relationship === "event_forwarding")!;
    const g = { ...L, edges: [...L.edges, { ...e0, id: "dup-mgmt", relationship: "management" as RelKey, structural: false }] } as TopologyGraph;
    const v = open(g);
    const pair = v.edges.filter((e) => e.source === e0.source && e.target === e0.target);
    expect(pair.map((e) => e.relationship).sort()).toEqual(["event_forwarding", "management"]);
    expect(pair[0]!.geom.d).not.toEqual(pair[1]!.geom.d);
  });

  it("styles each relationship type with its own dash pattern (colour is never the only cue)", () => {
    const dashes = Object.values(REL_STYLE).map((s) => s.dash);
    expect(new Set(dashes).size).toBe(dashes.length);
    expect(REL_STYLE.management.dash).toBe("");                                   // solid
    expect(REL_STYLE.ha_pairing.arrow).toBe("both");
    expect(new Set(Object.values(REL_STYLE).map((s) => s.label)).size).toBe(6);
  });
});

describe("collapse and expand", () => {
  it("collapsing an EP hides its ECs and counts them on the EP card", () => {
    const ep = id(L, "ep05");
    const v = open(L, {}, [ep]);
    const card = v.nodes.find((n) => n.id === ep)!;
    expect(card.hiddenBelow).toBe(L.nodes.find((n) => n.id === ep)!.downstream.length);
    expect(card.branch).toBe(true);
    for (const c of L.nodes.find((n) => n.id === ep)!.downstream) expect(v.nodes.some((n) => n.id === c)).toBe(false);
    expect(v.nodes.length).toBe(open(L).nodes.length - card.hiddenBelow);
    expect(v.rep.get(L.nodes.find((n) => n.id === ep)!.downstream[0]!)).toBe(ep);
  });

  it("re-points edges of hidden hosts to the collapsed card and aggregates them", () => {
    const ep = id(L, "ep05");
    const v = open(L, { rels: new Set<RelKey>(["event_forwarding"]) }, [id(L, "console")]);
    expect(v.nodes.length).toBeLessThan(10);                                      // everything below the Console is folded into it
    expect(v.edges).toHaveLength(0);                                              // self-loops are dropped, nothing dangles
    const v2 = open(L, { rels: new Set<RelKey>(["event_forwarding"]) }, [ep]);
    expect(v2.edges.every((e) => v2.nodes.some((n) => n.id === e.source) && v2.nodes.some((n) => n.id === e.target))).toBe(true);
  });

  it("a search match is never hidden inside a collapsed branch", () => {
    const ep = id(L, "ep05");
    const child = L.nodes.find((n) => n.id === ep)!.downstream[0]!;
    const name = L.nodes.find((n) => n.id === child)!.hostname;
    const v = open(L, { q: name }, [ep]);
    expect(v.matches.has(child)).toBe(true);
    expect(v.nodes.some((n) => n.id === child)).toBe(true);
  });

  it("revealHost opens the branch chain and lane that hide a host", () => {
    const ep = id(L, "ep05"), old = id(L, "old-ep");
    const child = L.nodes.find((n) => n.id === ep)!.downstream[0]!;
    expect(revealHost(L, new Set([ep, "lane:historical"]), child).has(ep)).toBe(false);
    expect(revealHost(L, new Set(["lane:historical"]), old).has("lane:historical")).toBe(false);
  });

  it("groups several historical hosts into one card with a member count", () => {
    const g = { ...L, nodes: [...L.nodes, { ...L.nodes.find((n) => n.status === "historical")!, id: "900", hostname: "old-ep-2" }] } as TopologyGraph;
    expect(defaultCollapsed(g).has("lane:historical")).toBe(true);
    const v = buildView(g, { filters: all(g), collapsed: defaultCollapsed(g) });
    const grp = v.nodes.find((n) => n.kind === "group")!;
    expect(grp.members).toHaveLength(2);
    expect(grp.label).toMatch(/^2 historical hosts/);
    expect(v.lanes.find((l) => l.lane === "historical")).toMatchObject({ collapsed: true, count: 2 });
    expect(buildView(g, { filters: all(g), collapsed: new Set() }).nodes.some((n) => n.kind === "group")).toBe(false);
  });

  it("lists the hosts that can be collapsed as branches", () => {
    expect(new Set(branchHosts(L))).toContain(id(L, "ep00"));
    expect(branchHosts(L)).not.toContain(id(L, "ec00"));
  });
});

describe("focus mode", () => {
  it("shows only the host and its direct connections (over the enabled relationship types), with nothing collapsed", () => {
    const ep = id(L, "ep05");
    const v = buildView(L, { filters: defaultFilters(L), collapsed: defaultCollapsed(L), focus: ep });
    const kids = L.nodes.find((n) => n.id === ep)!.downstream;
    expect(new Set(v.nodes.map((n) => n.id))).toEqual(new Set([ep, id(L, "console"), ...kids]));
    expect(v.edges.length).toBe(kids.length + 1);
    expect(v.nodes.some((n) => n.hiddenBelow > 0)).toBe(false);
    expect(buildView(L, { filters: defaultFilters(L), collapsed: new Set(), focus: "no-such-host" }).nodes.length).toBe(open(L, { rels: defaultFilters(L).rels }).nodes.length);
    expect(L.nodes.length).toBe(82);                                                                      // the underlying graph is untouched
  });

  it("includes the HA partner only when HA relationships are enabled", () => {
    const ep = id(L, "ep00"), partner = id(L, "ep01");
    expect(buildView(L, { filters: defaultFilters(L), collapsed: new Set(), focus: ep }).nodes.some((n) => n.id === partner)).toBe(false);
    expect(buildView(L, { filters: all(L), collapsed: new Set(), focus: ep }).nodes.some((n) => n.id === partner)).toBe(true);
  });
});

describe("direct connections", () => {
  it("highlights only the host, its directly connected hosts and the lines between them", () => {
    const v = open(L);
    const ec = id(L, "ec00"), ep = id(L, "ep00");
    const d = highlightFor(v, { node: ep }, { direct: true })!, full = highlightFor(v, { node: ep })!;
    expect(d.nodes.has(id(L, "console"))).toBe(true);
    expect(d.nodes.has(ec)).toBe(true);
    expect(d.edges.size).toBeLessThanOrEqual(full.edges.size);
    const grand = highlightFor(v, { node: ec }, { direct: true })!;
    expect(grand.nodes.has(id(L, "console"))).toBe(false);                    // two hops away: not direct
    expect(grand.nodes.has(ep)).toBe(true);
    expect([...grand.upstream]).toEqual([ep]);
  });
});

describe("hosts that are not part of the active topology", () => {
  it("historical, unresolved and unlinked hosts sit in their own lanes, below the topology, never as active nodes", () => {
    const v = open(L);
    const lane = (h: string) => v.nodes.find((n) => n.label === h)!;
    expect(laneOf(L.nodes.find((n) => n.hostname === "old-ep")!)).toBe("historical");
    expect(lane("old-ep").lane).toBe("historical");
    expect(lane("lonely-ec").lane).toBe("unlinked");
    const bottom = Math.max(...v.nodes.filter((n) => n.lane === "topology").map((n) => n.y + n.h));
    expect(lane("old-ep").y).toBeGreaterThan(bottom);
    expect(lane("lonely-ec").y).toBeGreaterThan(bottom);
    expect(v.lanes.map((l) => l.lane)).toEqual(["unlinked", "historical"]);
    expect(v.lanes.find((l) => l.lane === "historical")!.title).toBe("Historical Hosts");
    expect(v.nodes.some((n) => n.lane === "topology" && n.status !== "active")).toBe(false);
  });

  it("marks hosts with their worst validation category", () => {
    const w = worstByHost(L);
    expect(w.get(id(L, "old-ep"))).toBe("unresolved");
    expect(w.get(id(S, "qr-console01"))).toBeUndefined();
    const v = open(L);
    expect(v.nodes.find((n) => n.label === "old-ep")!.worst).toBe("unresolved");
  });
});

describe("selection highlighting", () => {
  it("selecting an EP highlights its ECs and its parent; unrelated hosts are dimmed", () => {
    const v = open(L, { rels: new Set<RelKey>(["event_forwarding", "flow_processing", "data_node_attachment"]) });
    const ep = id(L, "ep05");
    const h = highlightFor(v, { node: ep })!;
    const kids = L.nodes.find((n) => n.id === ep)!.downstream;
    for (const k of kids) { expect(h.nodes.has(k)).toBe(true); expect(h.downstream.has(k)).toBe(true); }
    expect(h.upstream.has(id(L, "console"))).toBe(true);
    expect(h.nodes.has(id(L, "ep06"))).toBe(false);
    expect(h.nodes.has(L.nodes.find((n) => n.id === id(L, "ep06"))!.downstream[0]!)).toBe(false);
    expect(h.edges.size).toBeGreaterThanOrEqual(kids.length + 1);
  });

  it("selecting an EC highlights its upstream chain (EP, Console) and nothing below it", () => {
    const v = open(L);
    const ec = id(L, "ec00");
    const h = highlightFor(v, { node: ec })!;
    expect([...h.upstream].sort()).toEqual([id(L, "console"), id(L, "ep00")].sort());
    expect(h.downstream.size).toBe(0);
  });

  it("selecting a Data Node follows it up to its flow processor and the Console", () => {
    const h = highlightFor(open(L), { node: id(L, "dn0") })!;
    expect(h.upstream.has(id(L, "fp0"))).toBe(true);
    expect(h.upstream.has(id(L, "console"))).toBe(true);
  });

  it("selecting an HA member highlights its partner", () => {
    const h = highlightFor(open(L), { node: id(L, "ep00") })!;
    expect(h.partner).toBe(id(L, "ep01"));
    expect(h.nodes.has(id(L, "ep01"))).toBe(true);
    expect(highlightFor(open(L), { node: id(L, "ep01") })!.partner).toBe(id(L, "ep00"));
  });

  it("selecting a line highlights exactly its two hosts", () => {
    const v = open(S);
    const e = v.edges[0]!;
    const h = highlightFor(v, { edge: e.id })!;
    expect([...h.nodes].sort()).toEqual([e.source, e.target].sort());
    expect([...h.edges]).toEqual([e.id]);
    expect(highlightFor(v, { node: null })).toBeNull();
    expect(highlightFor(v, { node: "no-such-host" })).toBeNull();
  });
});

describe("search", () => {
  it("matches hostname, IP and host id; empty search matches nothing", () => {
    const n = L.nodes.find((x) => x.hostname === "ec07")!;
    expect(open(L, { q: "ec07" }).matches).toEqual(new Set([n.id]));
    expect(open(L, { q: n.ip! }).matches.has(n.id)).toBe(true);
    expect(open(L, { q: "EC07" }).matches.has(n.id)).toBe(true);
    expect(open(L, { q: "" }).matches.size).toBe(0);
    expect(open(L, { q: "zzz-none" }).matches.size).toBe(0);
    expect(open(L, { q: "ep0" }).matches.size).toBe(10);
  });

  it("flags matching cards", () => {
    const v = open(L, { q: "dn1" });
    expect(v.nodes.filter((n) => n.match).map((n) => n.label)).toEqual(["dn1"]);
  });
});

describe("SVG export", () => {
  const exp = (g: TopologyGraph, f: Partial<TopoFilters> = {}, collapsed: string[] = [], sel: string | null = null) => {
    const v = open(g, f, collapsed);
    return { v, ...buildExportSvg(g, v, { title: "QRadar deployment - technical topology", filtersText: "Relationships: all", hl: highlightFor(v, { node: sel }), selNode: sel, selEdge: null }) };
  };

  it("is a self-contained, well-formed SVG with the title, every host, every line, the legend and the validation summary", () => {
    const { svg, v, width, height } = exp(S);
    const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
    expect(doc.querySelector("parsererror")).toBeNull();
    expect(doc.documentElement.getAttribute("width")).toBe(String(width));
    expect(doc.documentElement.getAttribute("height")).toBe(String(height));
    const text = doc.documentElement.textContent ?? "";
    for (const h of S.nodes) expect(text).toContain(h.hostname);
    expect(text).toContain("QRadar deployment - technical topology");
    expect(text).toContain("LEGEND");
    for (const t of S.relationship_types) expect(text).toContain(REL_STYLE[t.key].label);
    expect(text).toMatch(/Validation: \d+ confirmed problem/);
    expect(doc.querySelectorAll("[data-relationship]")).toHaveLength(v.edges.length);
    expect(doc.querySelectorAll("[data-node-id]")).toHaveLength(v.nodes.length);
    expect(svg).not.toMatch(/<script|onclick|href="http/);
  });

  it("draws nothing outside the canvas (no clipping)", () => {
    const { svg, width, height } = exp(L);
    const doc = new DOMParser().parseFromString(svg, "image/svg+xml");
    expect(doc.querySelector("parsererror")).toBeNull();
    expect(width).toBeGreaterThanOrEqual(900);
    const tr = (el: Element) => { const m = /translate\(([-\d.]+) ([-\d.]+)\)/.exec(el.getAttribute("transform") ?? ""); return m ? [Number(m[1]), Number(m[2])] as const : null; };
    const outer = doc.querySelector("g[transform]")!;
    const [ox, oy] = tr(outer)!;
    doc.querySelectorAll("[data-node-id]").forEach((n) => {
      const [x, y] = tr(n)!;
      expect(ox + x).toBeGreaterThanOrEqual(0); expect(ox + x + NODE_W).toBeLessThanOrEqual(width);
      expect(oy + y).toBeGreaterThanOrEqual(0); expect(oy + y + NODE_H).toBeLessThanOrEqual(height);
    });
  });

  it("reflects the current view: filters, collapsed branches and the selection", () => {
    const full = exp(L), filtered = exp(L, { rels: new Set<RelKey>(["flow_processing"]) }), folded = exp(L, {}, [id(L, "ep05")]);
    expect(new DOMParser().parseFromString(filtered.svg, "image/svg+xml").querySelectorAll("[data-relationship]").length).toBe(filtered.v.edges.length);
    expect(filtered.v.edges.length).toBeLessThan(full.v.edges.length);
    expect(new DOMParser().parseFromString(folded.svg, "image/svg+xml").querySelectorAll("[data-node-id]").length).toBe(folded.v.nodes.length);
    expect(folded.v.nodes.length).toBeLessThan(full.v.nodes.length);
    const sel = exp(L, {}, [], id(L, "ep05"));
    expect(sel.svg).toContain('opacity="0.2"');                                   // unrelated hosts are dimmed in the export too
    expect(full.svg).not.toContain('opacity="0.2"');
  });

  it("labels relationship types by dash pattern and carries unresolved / historical cues in text, not just colour", () => {
    const { svg } = exp(L);
    for (const t of L.relationship_types) { const d = REL_STYLE[t.key].dash; if (d) expect(svg).toContain(`stroke-dasharray="${d}"`); }
    expect(svg).toContain("Unresolved relationship");
    expect(svg).toContain("Historical host (dashed)");
    expect(svg).toContain("Historical - not active");
  });

  it("keeps hidden relationship types out of the diagram and the legend, and leaves folded historical hosts out", () => {
    const g = { ...L, nodes: [...L.nodes, { ...L.nodes.find((n) => n.status === "historical")!, id: "900", hostname: "old-ep-2" }] } as TopologyGraph;
    const f = defaultFilters(g);
    const v = buildView(g, { filters: f, collapsed: defaultCollapsed(g), omitCollapsedLanes: true });
    expect(v.nodes.some((n) => n.lane === "historical")).toBe(false);
    expect(v.lanes.some((l) => l.lane === "historical")).toBe(false);
    const { svg } = buildExportSvg(g, v, { title: "t", filtersText: "x", hl: null, selNode: null, selEdge: null, rels: f.rels });
    expect(svg).not.toContain('data-relationship="management"');
    expect(svg).not.toContain("Management (");
    expect(svg).toContain("Event forwarding (");
    expect(svg).not.toContain("old-ep-2");
    const open2 = buildView(g, { filters: f, collapsed: new Set(), omitCollapsedLanes: true });
    expect(open2.nodes.some((n) => n.label === "old-ep-2")).toBe(true);                                  // an opened historical group is exported
  });
});
