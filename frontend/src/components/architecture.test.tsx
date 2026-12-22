import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ArchitectureCanvas, archHighlight, unitOf } from "@/components/architecture";
import { nameLines } from "@/components/TopologyCanvas";
import type { ArchScene } from "@/types";

/** Synthetic fixture (not customer data): Console -> EP01, EP02 ; EP01 -> EC01, EC02 ; EP02 -> EC03. */
const card = (id: string, x: number, y: number) => ({ id, hostname: id, x, y, w: 100, h: 50, group: "g" });
const hostRel = (parent: string, child: string) => ({ parent, child, relationships: ["event routing"], evidence: [`deployment.xml connection eventCxn ${child} -> ${parent}`] });
const edge = (id: string, p: string, c: string) => ({ id, source: p, target: c, count: 1, relationships: ["event routing"], hosts: [hostRel(p, c)], points: [[0, 0], [10, 10]] as [number, number][], kind: "event", aggregated: false });
const hostRect = (id: string, x: number, y: number) => ({ t: "rect" as const, x, y, w: 100, h: 50, fill: "#fff", stroke: "#ccc", sw: 1, rx: 2, ref: { host: id }, tip: id, g: id });
const line = (id: string) => ({ t: "path" as const, pts: [[0, 0], [10, 10]] as [number, number][], stroke: "#1192e8", sw: 2, edge: id });

const scene = (over: Partial<ArchScene> = {}): ArchScene => ({
  width: 800, height: 400, font: "sans-serif", summary: { counts: {}, lines: [] },
  groups: [], cards: ["CON", "EP01", "EP02", "EC01", "EC02", "EC03"].map((id, i) => card(id, i * 120, 0)),
  edges: [edge("c0", "CON", "EP01"), edge("c1", "CON", "EP02"), edge("c2", "EP01", "EC01"), edge("c3", "EP01", "EC02"), edge("c4", "EP02", "EC03")],
  items: [...["CON", "EP01", "EP02", "EC01", "EC02", "EC03"].map((id, i) => hostRect(id, i * 120, 0)), ...["c0", "c1", "c2", "c3", "c4"].map(line)],
  ...over,
});

describe("architecture host selection", () => {
  it("EP01 highlights Console, EC01 and EC02 and not EP02 or EC03", () => {
    const hl = archHighlight(scene(), "EP01")!;
    expect([...hl.hosts].sort()).toEqual(["CON", "EC01", "EC02"]);
    expect([...hl.edges].sort()).toEqual(["c0", "c2", "c3"]);
    expect(hl.hosts.has("EP02")).toBe(false);
    expect(hl.hosts.has("EC03")).toBe(false);
  });
  it("no selection highlights nothing", () => expect(archHighlight(scene(), null)).toBeNull());

  it("the canvas marks connected cards and dims unrelated connectors", () => {
    render(<ArchitectureCanvas scene={scene()} onToggle={() => {}} onSelectHost={() => {}} selected="EP01" />);
    for (const id of ["CON", "EC01", "EC02"]) expect(screen.getByTestId(`arch-host-${id}`)).toHaveAttribute("data-connected", "true");
    for (const id of ["EP02", "EC03"]) expect(screen.getByTestId(`arch-host-${id}`)).not.toHaveAttribute("data-connected");
    expect(screen.getByTestId("arch-edge-c2")).not.toHaveAttribute("opacity", "0.12");
    expect(screen.getByTestId("arch-edge-c4")).toHaveAttribute("opacity", "0.12");
    expect(screen.getByTestId("arch-host-EP02")).toHaveAttribute("opacity", "0.35");
  });

  it("renders the five connectors individually and selects a host on click", () => {
    const onSelect = vi.fn();
    render(<ArchitectureCanvas scene={scene()} onToggle={() => {}} onSelectHost={onSelect} selected={null} />);
    expect(document.querySelectorAll("[data-edge]")).toHaveLength(5);
    fireEvent.click(screen.getByTestId("arch-host-EC03"));
    expect(onSelect).toHaveBeenCalledWith("EC03");
  });

  it("a connector click opens its inspection", () => {
    const onEdge = vi.fn();
    render(<ArchitectureCanvas scene={scene()} onToggle={() => {}} onSelectHost={() => {}} selected={null} onSelectEdge={onEdge} />);
    fireEvent.click(document.querySelector('[data-testid="arch-edge-c3"] polyline[stroke="transparent"]')!);
    expect(onEdge).toHaveBeenCalledWith("c3");
  });

  it("a host inside a collapsed group highlights the aggregated card", () => {
    const s = scene({ groups: [{ key: "EP", role: "EP", title: "Event Processors", count: 2, collapsed: true, unlinked: false, x: 0, y: 0, w: 1, h: 1, toggle: true, members: ["EP01", "EP02"] }] });
    expect(unitOf(s, "EP01")).toBe("g:EP");
    expect(unitOf(s, "CON")).toBe("CON");
    expect(archHighlight(s, "EC01")!.units.has("g:EP")).toBe(true);
  });

  it("HA partners are highlighted through the separate HA links", () => {
    const s = scene({ ha_links: [{ id: "c9", source: "EC01", target: "EC02", hosts: [{ a: "EC01", b: "EC02" }], points: [[0, 0], [1, 1]] }] });
    const hl = archHighlight(s, "EC02")!;
    expect(hl.hosts.has("EC01")).toBe(true);
    expect(hl.edges.has("c9")).toBe(true);
  });
});

describe("technical topology host names", () => {
  it("keeps short names on one line and wraps long names onto two without losing the start", () => {
    expect(nameLines("ep-001.example.corp", 27)).toEqual(["ep-001.example.corp"]);
    const [a, b] = nameLines("QRADAR-3124-OS-PHYSICAL-EVENT-PROCESSOR-01.corp.example.com", 27);
    expect(a!.length).toBeLessThanOrEqual(27);
    expect(b).toBeTruthy();
    expect(a!.startsWith("QRADAR-3124-OS")).toBe(true);
  });
});
