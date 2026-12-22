import { describe, expect, it } from "vitest";
import { buildView, defaultFilters, highlightFor } from "@/lib/topologyGraph";
import type { TgEdge, TgNode, TopologyGraph } from "@/types";

/** Synthetic fixture (not customer data): Console -> EP01, EP02 ; EP01 -> EC01, EC02 ; EP02 -> EC03. */
const parentOf: Record<string, string> = { EP01: "CON", EP02: "CON", EC01: "EP01", EC02: "EP01", EC03: "EP02" };
const role = (id: string) => (id === "CON" ? "Console" : id.startsWith("EP") ? "EP" : "EC");
const node = (id: string): TgNode => ({
  id, hostname: id, ip: `10.0.0.${id.length}`, type: role(id) === "Console" ? "Console" : role(id) === "EP" ? "Event Processor" : "Event Collector", role: role(id), status: "active", status_reason: null,
  status_raw: "Active", version: "7.5.0", host_id: id, components: [], appliance_ips: [], declared_in_deployment_xml: true, role_confidence: 1, role_sources: [], ha: null, unresolved_refs: [], level: 1, unlinked: false,
  upstream: parentOf[id] ? [parentOf[id]!] : [], downstream: Object.keys(parentOf).filter((k) => parentOf[k] === id), unavailable_parents: [], issues: [],
});
const edges: TgEdge[] = Object.entries(parentOf).map(([c, p]) => ({
  id: `e-${p}-${c}`, source: p, target: c, relationship: "event_forwarding", relationship_label: "Event forwarding", kinds: ["eventCxn"], flows: "target_to_source", structural: true,
  evidence: [{ element: "connection", text: `deployment.xml connection eventCxn: ${c} sends to ${p}`, type: "eventCxn" }], evidence_total: 1, validation: { status: "validated", detail: "" },
}));
const g = {
  nodes: ["CON", "EP01", "EP02", "EC01", "EC02", "EC03"].map(node), edges, relationship_types: [{ key: "event_forwarding", label: "Event forwarding", count: 5, structural: 5 }],
  validation: { issues: [], counts: { confirmed_problem: 0, unresolved: 0, insufficient_data: 0, valid_independent: 0 }, status: "OK" },
  summary: { total_hosts: 6, active_hosts: 6, unresolved_hosts: 0, historical_hosts: 0, unlinked_hosts: 0, edges: 5, unresolved_relationships: 0, ha: { configured: false, pairs: 0, protected_hosts: 0 },
    deployment_configuration: { file: "deployment.xml", valid_xml: true, version: null, hosts: 6, components: 6, connections: 5, tunnels: 0 } },
  sources: { deployment_xml: "deployment.xml", candidates: [], notes: [] },
} as unknown as TopologyGraph;

const view = () => buildView(g, { filters: defaultFilters(g), collapsed: new Set() });

describe("technical topology: individual host relationships", () => {
  it("renders the five validated relationships as five individual host-to-host edges", () => {
    const v = view();
    expect(v.nodes.filter((n) => n.kind === "host")).toHaveLength(6);
    expect(v.edges.map((e) => `${e.source}>${e.target}`).sort()).toEqual(["CON>EP01", "CON>EP02", "EP01>EC01", "EP01>EC02", "EP02>EC03"]);
  });

  it("selecting EP01 highlights EP01, Console, EC01 and EC02 - but not EP02 or EC03", () => {
    const h = highlightFor(view(), { node: "EP01" })!;
    expect([...h.nodes].sort()).toEqual(["CON", "EC01", "EC02", "EP01"]);
    expect(h.nodes.has("EP02")).toBe(false);
    expect(h.nodes.has("EC03")).toBe(false);
    expect(h.edges.has("e-EP02-EC03")).toBe(false);
    expect(h.edges.has("e-CON-EP02")).toBe(false);
    expect([...h.edges].sort()).toEqual(["e-CON-EP01", "e-EP01-EC01", "e-EP01-EC02"]);
  });

  it("collapsing EP01 hides only its own children and keeps the other branch's edges", () => {
    const v = buildView(g, { filters: defaultFilters(g), collapsed: new Set(["EP01"]) });
    expect(v.nodes.some((n) => n.id === "EC01")).toBe(false);
    expect(v.nodes.some((n) => n.id === "EC03")).toBe(true);
    expect(v.edges.some((e) => e.source === "EP02" && e.target === "EC03")).toBe(true);
    const expanded = buildView(g, { filters: defaultFilters(g), collapsed: new Set() });
    expect(expanded.edges.some((e) => e.source === "EP01" && e.target === "EC01")).toBe(true);        // expanding restores the edge
  });

  it("searches by hostname and by IP address", () => {
    const f = defaultFilters(g);
    expect([...buildView(g, { filters: { ...f, q: "ec02" }, collapsed: new Set() }).matches]).toEqual(["EC02"]);
    expect([...buildView(g, { filters: { ...f, q: g.nodes[1]!.ip! }, collapsed: new Set() }).matches]).toContain("EP01");
  });
});
