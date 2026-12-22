import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TopologyWorkspace } from "@/components/TopologyView";
import large from "@/test/fixtures/topology_large.json";
import small from "@/test/fixtures/topology.json";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import type { TopologyGraph } from "@/types";

const L = large as unknown as TopologyGraph;
const S = small as unknown as TopologyGraph;
beforeEach(() => signIn());
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); signOut(); });
const node = (h: string) => screen.getByTestId(`node-${h}`);
const nodeAt = (h: string) => document.querySelector<SVGGElement>(`[data-testid="node-${h}"]`);
const dimmed = (h: string) => nodeAt(h)?.getAttribute("opacity") === "0.2";
const click = (el: Element) => fireEvent.click(el);
/** The 82 host fixture starts with its processor branches collapsed; most tests need every host on screen. */
const openValidation = () => fireEvent.click(screen.getByRole("button", { name: "Expand validation details" }));
const renderExpanded = () => { const r = render(<TopologyWorkspace g={L} />); fireEvent.click(screen.getByRole("button", { name: /Expand all/ })); return r; };   // fireEvent: user-event's mousedown trips d3 handlers in jsdom

describe("Technical Topology View - panels", () => {
  it("renders the validation panel, the canvas and the details panel from the topology endpoint", async () => {
    const { calls } = mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    click(await screen.findByRole("tab", { name: "Technical Topology View" }));
    expect(await screen.findByTestId("topology-workspace")).toBeInTheDocument();
    expect(calls.some((c) => c.path === `/api/assessments/${AID}/deployment/topology`)).toBe(true);
    const vp = screen.getByTestId("validation-panel");
    const summary = within(vp).getByTestId("validation-summary");                 // compact by default: four numbers, details on demand
    for (const t of ["Active Hosts", "Unresolved Relationships", "HA Pairs", "Validation Status"]) expect(summary).toHaveTextContent(t);
    expect(within(vp).queryByText("Total hosts")).toBeNull();
    openValidation();
    expect(within(vp).getByText("Total hosts").nextSibling).toHaveTextContent(String(S.summary.total_hosts));
    expect(within(vp).getByText("Active hosts").nextSibling).toHaveTextContent(String(S.summary.active_hosts));
    expect(within(vp).getByText("Unlinked hosts")).toBeInTheDocument();
    expect(within(vp).getByTestId("validation-stats")).toHaveTextContent("Unresolved relationships");
    expect(within(vp).getByText("HA configuration")).toBeInTheDocument();
    expect(within(vp).getByTestId("validation-config")).toHaveTextContent("deployment.xml");
    expect(screen.getByTestId("topology-canvas")).toBeInTheDocument();
    expect(screen.getByTestId("details-panel")).toHaveTextContent("Select a host");
    for (const n of S.nodes) expect(node(n.hostname)).toBeInTheDocument();
  });

  it("keeps the Architecture View as the default and the other tabs working", async () => {
    mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    expect(await screen.findByTestId("architecture-canvas")).toBeInTheDocument();
    expect(screen.queryByTestId("topology-workspace")).toBeNull();
    click(screen.getByRole("tab", { name: "Technical Topology View" }));
    await screen.findByTestId("topology-workspace");
    expect(screen.queryByTestId("architecture-canvas")).toBeNull();
    click(screen.getByRole("tab", { name: "Architecture View" }));
    expect(await screen.findByTestId("architecture-canvas")).toBeInTheDocument();
    expect(screen.getByText("Deployment validation", { selector: "h3,div,span" })).toBeTruthy();
  });

  it("shows an error state when the topology cannot be built", async () => {
    mockApi({ [`GET /api/assessments/${AID}/deployment/topology`]: () => new Response(JSON.stringify({ detail: "boom" }), { status: 500 }) });
    renderApp(`/assessments/${AID}/deployment`);
    click(await screen.findByRole("tab", { name: "Technical Topology View" }));
    expect(await screen.findByText("The deployment topology could not be built.")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Architecture View" })).toBeInTheDocument();
  });

  it("reports an empty deployment without drawing anything", () => {
    render(<TopologyWorkspace g={{ ...S, nodes: [], edges: [], relationship_types: [] }} />);
    expect(screen.getByText("No managed hosts were found in the bundle.")).toBeInTheDocument();
  });
});

describe("large deployments", () => {
  it("start with the processor branches collapsed, with member counts, and can be expanded and collapsed again", () => {
    render(<TopologyWorkspace g={L} />);
    expect(nodeAt("ec05")).toBeNull();
    expect(nodeAt("ep05")).not.toBeNull();
    expect(screen.getByTestId("toggle-ep05")).toHaveTextContent(/^\+\d+$/);
    expect(screen.getByTestId("topology-status")).toHaveTextContent(/hosts inside collapsed groups/);
    fireEvent.click(screen.getByRole("button", { name: /Expand all/ }));
    expect(nodeAt("ec05")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Collapse branches/ }));
    expect(nodeAt("ec05")).toBeNull();
  });
});

describe("selection and details", () => {
  it("clicking a host shows its details: hostname, IP, type, version, host id, relationships and HA state", () => {
    render(<TopologyWorkspace g={S} />);
    click(node("qr-ep01"));
    const d = screen.getByRole("region", { name: "Details for qr-ep01" });
    const ep = S.nodes.find((n) => n.hostname === "qr-ep01")!;
    expect(d).toHaveTextContent(ep.ip!);
    expect(d).toHaveTextContent("Event Processor");
    expect(d).toHaveTextContent(ep.id);
    expect(within(d).getByText("Upstream (parent)").nextSibling).toHaveTextContent("qr-console01");
    expect(within(d).getByText("Downstream (children)").nextSibling).toHaveTextContent("qr-ec01");
    expect(within(d).getByTestId("details-ha")).toHaveTextContent("No HA pair is declared");
    expect(within(d).getByTestId("details-relationships")).toHaveTextContent("Event forwarding");
    fireEvent.click(within(d).getByRole("button", { name: "Close details" }));
    expect(screen.queryByRole("region", { name: "Details for qr-ep01" })).toBeNull();
  });

  it("selecting an EP highlights its ECs and dims unrelated hosts; selecting an EC shows its upstream", () => {
    renderExpanded();
    click(node("ep05"));
    const kids = L.nodes.find((n) => n.hostname === "ep05")!.downstream.map((i) => L.nodes.find((n) => n.id === i)!.hostname);
    expect(kids.length).toBeGreaterThan(1);
    kids.forEach((k) => expect(dimmed(k)).toBe(false));
    expect(dimmed("console")).toBe(false);
    expect(dimmed("ep06")).toBe(true);
    expect(dimmed("ec00")).toBe(true);
    click(node(kids[0]!));
    const d = screen.getByRole("region", { name: `Details for ${kids[0]}` });
    expect(within(d).getByText("Upstream (parent)").nextSibling).toHaveTextContent("ep05");
    expect(dimmed("ep05")).toBe(false);
    expect(dimmed("console")).toBe(false);
    expect(dimmed("ep06")).toBe(true);
  });

  it("selecting an HA member shows and highlights its partner, with the HA evidence", () => {
    renderExpanded();
    fireEvent.click(screen.getByRole("checkbox", { name: /^Show HA relationships/ }));       // HA lines are off until asked for
    click(node("ep00"));
    const d = screen.getByRole("region", { name: "Details for ep00" });
    const ha = within(d).getByTestId("details-ha");
    expect(ha).toHaveTextContent("Host pair");
    expect(ha).toHaveTextContent("ep01");
    expect(ha).toHaveTextContent("10.0.0.250");
    expect(ha).toHaveTextContent("In sync");
    expect(dimmed("ep01")).toBe(false);
    fireEvent.click(within(ha).getByRole("button", { name: "ep01" }));          // partner link selects the partner
    expect(screen.getByRole("region", { name: "Details for ep01" })).toBeInTheDocument();
  });

  it("selecting a Data Node shows its flow processor as upstream", () => {
    renderExpanded();
    click(node("dn0"));
    expect(within(screen.getByRole("region", { name: "Details for dn0" })).getByText("Upstream (parent)").nextSibling).toHaveTextContent("fp0");
  });

  it("clicking a line shows source, destination, type, direction, validation and the deployment.xml evidence", () => {
    render(<TopologyWorkspace g={S} />);
    const line = document.querySelector('[data-relationship="event_forwarding"] path[role="button"]')!;
    click(line);
    const d = screen.getByRole("region", { name: "Relationship details" });
    expect(within(d).getByText("Source host")).toBeInTheDocument();
    expect(within(d).getByText("Destination host")).toBeInTheDocument();
    expect(within(d).getByText("Relationship type").nextSibling).toHaveTextContent("Event forwarding");
    expect(within(d).getByText("Validation").nextSibling).toHaveTextContent("Validated");
    expect(within(d).getByTestId("edge-evidence")).toHaveTextContent("deployment.xml connection eventCxn");
    expect(within(d).getByText("Direction").nextSibling).toHaveTextContent("sends to");
    fireEvent.click(within(d).getByRole("button", { name: "Close relationship" }));
    expect(screen.queryByRole("region", { name: "Relationship details" })).toBeNull();
  });

  it("an unresolved or historical host explains why in its details", () => {
    renderExpanded();
    click(node("old-ep"));
    const d = screen.getByRole("region", { name: "Details for old-ep" });
    expect(d).toHaveTextContent("Historical host");
    expect(d).toHaveTextContent("still declared in deployment.xml");
    expect(nodeAt("old-ep")).toHaveAttribute("data-status", "historical");
  });

  it("clicking the empty canvas clears the selection", () => {
    render(<TopologyWorkspace g={S} />);
    click(node("qr-ep01"));
    expect(screen.getByRole("region", { name: "Details for qr-ep01" })).toBeInTheDocument();
    click(screen.getByTestId("topology-svg"));
    expect(screen.queryByRole("region", { name: "Details for qr-ep01" })).toBeNull();
    expect(screen.getByTestId("details-panel")).toHaveTextContent("Select a host");
  });
});

describe("filters, search and collapse", () => {
  it("the legend filters lines by type; only event / flow / data-node relationships are drawn by default", () => {
    render(<TopologyWorkspace g={S} />);
    const legend = screen.getByTestId("topology-legend");
    const lines = () => document.querySelectorAll("[data-relationship]").length;
    const primary = S.edges.filter((e) => ["event_forwarding", "flow_processing", "data_node_attachment"].includes(e.relationship)).length;
    expect(lines()).toBe(primary);
    expect(document.querySelectorAll('[data-relationship="management"]')).toHaveLength(0);
    expect(within(legend).getByRole("checkbox", { name: /^Management/ })).not.toBeChecked();
    fireEvent.click(within(legend).getByRole("checkbox", { name: /^Management/ }));            // secondary relationships are one click away, nothing was deleted
    expect(lines()).toBe(S.edges.length);
    fireEvent.click(within(legend).getByRole("checkbox", { name: /^Event forwarding/ }));
    expect(document.querySelectorAll('[data-relationship="event_forwarding"]')).toHaveLength(0);
    expect(lines()).toBe(S.edges.length - S.edges.filter((e) => e.relationship === "event_forwarding").length);
    fireEvent.click(within(legend).getByRole("checkbox", { name: /^Event forwarding/ }));
    expect(lines()).toBe(S.edges.length);
    for (const t of S.relationship_types) expect(within(legend).getByText(new RegExp(t.label))).toBeInTheDocument();
    expect(within(legend).getByText("Unresolved")).toBeInTheDocument();
  });

  it("the host-type filter hides hosts of that type", () => {
    render(<TopologyWorkspace g={S} />);
    fireEvent.click(screen.getByRole("button", { name: /^Host types/ }));
    const group = screen.getByRole("group", { name: "Host type filter" });
    fireEvent.click(within(group).getByRole("checkbox", { name: /^Event Collector/ }));
    expect(nodeAt("qr-ec01")).toBeNull();
    expect(nodeAt("qr-ep01")).not.toBeNull();
    expect(screen.getByTestId("topology-status")).toHaveTextContent("1 hosts inside collapsed groups or hidden by filters");
  });

  it("host search counts matches and highlights them without hiding other hosts", async () => {
    renderExpanded();
    await userEvent.type(screen.getByTestId("topology-search"), "ec1");
    expect(screen.getByTestId("search-count")).toHaveTextContent("10 matches");
    expect(dimmed("ec10")).toBe(false);
    expect(dimmed("ec20")).toBe(true);
    expect(nodeAt("ec20")).not.toBeNull();
    await userEvent.clear(screen.getByTestId("topology-search"));
    expect(screen.queryByTestId("search-count")).toBeNull();
  });

  it("Enter in the search box selects the first match and opens its details", async () => {
    renderExpanded();
    await userEvent.type(screen.getByTestId("topology-search"), "ec07{Enter}");
    expect(await screen.findByRole("region", { name: "Details for ec07" })).toBeInTheDocument();
  });

  it("a branch collapses to a card with the member count and expands again", () => {
    renderExpanded();
    const kids = L.nodes.find((n) => n.hostname === "ep05")!.downstream.length;
    expect(nodeAt("ec05")).not.toBeNull();
    click(screen.getByTestId("toggle-ep05"));
    expect(nodeAt("ec05")).toBeNull();
    expect(screen.getByTestId("toggle-ep05")).toHaveTextContent(`+${kids}`);
    expect(screen.getByTestId("topology-status")).toHaveTextContent(`${kids} hosts inside collapsed groups`);
    click(screen.getByTestId("toggle-ep05"));
    expect(nodeAt("ec05")).not.toBeNull();
  });

  it("historical hosts are a collapsible group that never counts as active", () => {
    const g = { ...L, nodes: [...L.nodes, { ...L.nodes.find((n) => n.status === "historical")!, id: "900", hostname: "old-ep-2" }] } as TopologyGraph;
    render(<TopologyWorkspace g={g} />);
    expect(screen.getByTestId("group-historical")).toHaveTextContent("2 historical hosts");
    expect(nodeAt("old-ep")).toBeNull();
    click(screen.getByTestId("lane-toggle-historical"));
    expect(nodeAt("old-ep")).not.toBeNull();
    expect(nodeAt("old-ep")).toHaveAttribute("data-status", "historical");
  });

  it("Reset restores the default view and clears the search and selection", async () => {
    renderExpanded();
    click(screen.getByTestId("toggle-ep05"));
    click(node("ep00"));
    await userEvent.type(screen.getByTestId("topology-search"), "zz");
    fireEvent.click(screen.getByRole("button", { name: "Reset view" }));
    expect(nodeAt("ec05")).toBeNull();                                       // back to the large-deployment default (branches collapsed)
    expect(screen.getByTestId("topology-search")).toHaveValue("");
    expect(screen.queryByRole("region", { name: "Details for ep00" })).toBeNull();
  });
});

describe("selection bar, focus mode and side panels", () => {
  it("shows upstream and downstream names of the selected host and enables the selection controls", () => {
    render(<TopologyWorkspace g={S} />);
    const bar = screen.getByTestId("selection-bar");
    expect(within(bar).getByRole("button", { name: "Focus on Host" })).toBeDisabled();
    expect(within(bar).getByRole("button", { name: "Reset Selection" })).toBeDisabled();
    click(node("qr-ep01"));
    expect(screen.getByTestId("selection-summary")).toHaveTextContent(/qr-ep01.*Upstream: qr-console01.*Downstream: qr-ec01/);
    expect(within(bar).getByRole("button", { name: "Focus on Host" })).toBeEnabled();
    fireEvent.click(within(bar).getByRole("button", { name: "Reset Selection" }));
    expect(screen.queryByRole("region", { name: "Details for qr-ep01" })).toBeNull();
  });

  it("Show Direct Connections dims everything but the host's direct neighbours; Show All Relationships restores the full chain", () => {
    renderExpanded();
    click(node("ec05"));
    expect(dimmed("console")).toBe(false);                                   // whole upstream chain
    fireEvent.click(screen.getByRole("button", { name: "Show Direct Connections" }));
    expect(dimmed("ep05")).toBe(false);
    expect(dimmed("console")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Show All Relationships" }));
    expect(dimmed("console")).toBe(false);
  });

  it("Focus on Host keeps only the host and its direct connections, hides the rest and can be left again", () => {
    renderExpanded();
    click(node("ep05"));
    fireEvent.click(screen.getByRole("button", { name: "Focus on Host" }));
    const kids = L.nodes.find((n) => n.hostname === "ep05")!.downstream.length;
    expect(screen.getByTestId("focus-banner")).toHaveTextContent("ep05");
    expect(document.querySelectorAll("[data-node-id]")).toHaveLength(kids + 2);       // host + Console + its collectors
    expect(nodeAt("ep06")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Exit Focus" }));
    expect(nodeAt("ep06")).not.toBeNull();
    expect(screen.queryByTestId("focus-banner")).toBeNull();
  });

  it("the validation panel and the host-details panel both collapse", () => {
    render(<TopologyWorkspace g={S} />);
    expect(screen.getByTestId("validation-summary")).toBeInTheDocument();
    openValidation();
    fireEvent.click(screen.getByRole("button", { name: "Collapse validation details" }));
    expect(screen.getByTestId("validation-summary")).toBeInTheDocument();
    click(node("qr-ep01"));
    fireEvent.click(screen.getByRole("button", { name: "Collapse host details" }));
    expect(screen.queryByRole("region", { name: "Details for qr-ep01" })).toBeNull();
    expect(screen.getByTestId("selection-summary")).toHaveTextContent("qr-ep01");     // the selection is still readable in the toolbar
    fireEvent.click(screen.getByRole("button", { name: "Expand host details" }));
    expect(screen.getByRole("region", { name: "Details for qr-ep01" })).toBeInTheDocument();
  });

  it("choosing a search result selects the host and opens its details", async () => {
    renderExpanded();
    await userEvent.type(screen.getByTestId("topology-search"), "ec1");
    const list = screen.getByTestId("search-results");
    expect(within(list).getAllByRole("button").length).toBeLessThanOrEqual(8);
    fireEvent.click(within(list).getByRole("button", { name: /^ec12/ }));
    expect(screen.getByRole("region", { name: "Details for ec12" })).toBeInTheDocument();
    expect(screen.queryByTestId("search-results")).toBeNull();
  });
});

describe("validation panel", () => {
  it("lists the four validation categories with counts, and unresolved items are not shown as faults", () => {
    renderExpanded();
    openValidation();
    const vp = screen.getByTestId("validation-panel");
    for (const t of ["Confirmed configuration problems", "Unresolved relationships", "Insufficient data", "Valid independent components"]) expect(within(vp).getByRole("button", { name: new RegExp(t) })).toBeInTheDocument();
    expect(within(vp).getByTestId("issues-unresolved")).toHaveTextContent(String(L.validation.counts.unresolved));
    expect(within(vp).getByTestId("issues-confirmed_problem")).toHaveTextContent("0");
    expect(within(vp).getByTestId("issue-no_relationship_declared")).toHaveTextContent("not necessarily a fault");
    expect(within(vp).getByTestId("validation-ha")).toHaveTextContent("1 HA pair");
  });

  it("shows a confirmed problem from the data (unknown host id) and opens a category on click", () => {
    render(<TopologyWorkspace g={S} />);
    openValidation();
    const vp = screen.getByTestId("validation-panel");
    expect(within(vp).getByTestId("issue-unknown_host_id")).toHaveTextContent("999");
    fireEvent.click(within(vp).getByTestId("issues-valid_independent"));
    expect(within(vp).getByTestId("issues-valid_independent").parentElement).toHaveTextContent("None.");
  });

  it("clicking an issue selects and reveals the affected host", () => {
    renderExpanded();
    click(screen.getByTestId("toggle-ep05"));
    openValidation();
    fireEvent.click(within(screen.getByTestId("validation-panel")).getByTestId("issue-no_relationship_declared"));
    expect(screen.getByRole("region", { name: "Details for lonely-ec" })).toBeInTheDocument();
  });
});

describe("zoom, pan and fit", () => {
  const k = () => Number(screen.getByTestId("topology-svg").getAttribute("data-k"));
  it("zoom buttons change the scale and Fit restores a fitted view", async () => {
    render(<TopologyWorkspace g={S} />);
    const start = k();
    fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await waitFor(() => expect(k()).toBeGreaterThan(start));
    const zoomed = k();
    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    await waitFor(() => expect(k()).toBeLessThan(zoomed));
    fireEvent.click(screen.getByRole("button", { name: "Fit to screen" }));
    await waitFor(() => expect(k()).toBeCloseTo(start, 2));
  });
});

describe("export", () => {
  it("SVG export downloads the current view, with the legend and validation summary", async () => {
    let blob: Blob | null = null;
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn((b: Blob) => { blob = b; return "blob:x"; }), revokeObjectURL: vi.fn() }));
    const a = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<TopologyWorkspace g={S} />);
    fireEvent.click(within(screen.getByTestId("topology-legend")).getByRole("checkbox", { name: /^Event forwarding/ }));    // current filter is part of the export
    fireEvent.click(screen.getByRole("button", { name: "Export SVG" }));
    expect(a).toHaveBeenCalled();
    expect(blob).not.toBeNull();
    const text = await new Promise<string>((ok) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.readAsText(blob!); });
    expect(text).toContain("<svg");
    expect(text).toContain("LEGEND");
    expect(text).toContain("qr-console01");
    expect(text).toContain("Validation:");
    expect(text).not.toContain('data-relationship="event_forwarding"');
    expect(text).toContain('data-relationship="flow_processing"');
  });

  it("the SVG export keeps hidden relationship types hidden and offers the full graph with every branch expanded", async () => {
    let blob: Blob | null = null;
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn((b: Blob) => { blob = b; return "blob:x"; }), revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const text = async () => new Promise<string>((ok) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.readAsText(blob!); });
    render(<TopologyWorkspace g={L} />);                                       // large deployment: branches start collapsed
    fireEvent.click(screen.getByRole("button", { name: "Export SVG" }));
    const folded = await text();
    expect(folded).not.toContain('data-relationship="management"');
    expect(folded).not.toContain("ec05");
    fireEvent.click(screen.getByRole("checkbox", { name: "Export full graph" }));
    fireEvent.click(screen.getByRole("button", { name: "Export SVG" }));
    const full = await text();
    expect(full).toContain("ec05");
    expect(full).not.toContain('data-relationship="management"');
  });

  it("PNG export renders the same SVG on a canvas and downloads a PNG", async () => {
    const created: Blob[] = [];
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn((b: Blob) => { created.push(b); return "blob:x"; }), revokeObjectURL: vi.fn() }));
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const drawn: number[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({ fillRect: vi.fn(), set fillStyle(_v: string) {}, drawImage: (_i: unknown, _x: number, _y: number, w: number) => drawn.push(w) } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((cb) => cb(new Blob(["png"], { type: "image/png" })));
    class Img { onload: (() => void) | null = null; onerror: (() => void) | null = null; set src(_v: string) { setTimeout(() => this.onload?.(), 0); } }
    vi.stubGlobal("Image", Img);
    render(<TopologyWorkspace g={S} />);
    fireEvent.click(screen.getByRole("button", { name: "Export PNG" }));
    await waitFor(() => expect(drawn.length).toBe(1));
    expect(created.some((b) => b.type === "image/png")).toBe(true);
    expect(created.some((b) => b.type.startsWith("image/svg+xml"))).toBe(true);
  });

  it("a failed PNG render is reported, not swallowed", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }));
    class Img { onload: (() => void) | null = null; onerror: (() => void) | null = null; set src(_v: string) { setTimeout(() => this.onerror?.(), 0); } }
    vi.stubGlobal("Image", Img);
    render(<TopologyWorkspace g={S} />);
    fireEvent.click(screen.getByRole("button", { name: "Export PNG" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be rendered");
  });
});

describe("regression - other Deployment content", () => {
  it("still shows the HA assessment card, KPIs, deployment validation and role validation sections", async () => {
    mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    expect(await screen.findByText("Deployment validation", { selector: "div,span,h2,h3" })).toBeTruthy();
    expect(await screen.findByText("Deployment summary")).toBeInTheDocument();
    expect(screen.getAllByText("Console").length).toBeGreaterThan(0);
    const dep = fx.deployment as { ha_assessment?: unknown };
    if (dep.ha_assessment) expect(screen.getAllByText(/High availability/i).length).toBeGreaterThan(0);
  });
});
