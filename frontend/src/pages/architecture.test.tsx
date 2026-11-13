import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import large from "@/test/fixtures/architecture_large.json";
import largeExpanded from "@/test/fixtures/architecture_large_expanded.json";
import { AID, fx, mockApi, renderApp, signIn } from "@/test/harness";

const ARCH = `/api/assessments/${AID}/deployment/architecture`;
beforeEach(() => signIn());

describe("Deployment - Architecture View", () => {
  it("is the default view; the Technical Topology View stays available", async () => {
    mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    expect(await screen.findByTestId("architecture-canvas")).toBeInTheDocument();
    expect(screen.queryByTestId("topology-canvas")).not.toBeInTheDocument();
    const tabs = screen.getByRole("tablist", { name: "Diagram view" });
    expect(within(tabs).getByRole("tab", { name: "Architecture View" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(within(tabs).getByRole("tab", { name: "Technical Topology View" }));
    expect(await screen.findByTestId("topology-canvas")).toBeInTheDocument();
    expect(screen.queryByTestId("architecture-canvas")).not.toBeInTheDocument();
    fireEvent.click(within(tabs).getByRole("tab", { name: "Architecture View" }));
    expect(await screen.findByTestId("architecture-canvas")).toBeInTheDocument();
  });

  it("draws the layered scene: summary tiles, role rows, host cards and the architecture summary", async () => {
    mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    const svg = await screen.findByRole("img", { name: "Deployment architecture diagram" });
    const text = svg.textContent ?? "";
    for (const w of ["MANAGEMENT", "PROCESSING", "COLLECTION", "qr-console01", "qr-ep01", "qr-ec01", "HA Pairs"]) expect(text).toContain(w);
    expect(svg.querySelectorAll("polyline").length).toBe((fx.architecture as { edges: unknown[] }).edges.length);
    const summary = screen.getByTestId("architecture-summary");
    expect(within(summary).getByText("1 Console")).toBeInTheDocument();
    expect(within(summary).getByText("No High Availability Configuration")).toBeInTheDocument();
  });

  it("selecting a host card shows its details", async () => {
    mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    fireEvent.click(await screen.findByTestId("arch-host-" + (fx.deployment.topology.nodes.find((n) => n.hostname === "qr-console01")!.id)));
    expect(await screen.findByLabelText("Close details")).toBeInTheDocument();
  });

  it("collapses large groups and expands them on click, asking the server for the expanded layout", async () => {
    const { calls } = mockApi({ [`GET ${ARCH}`]: (url: URL) => (url.searchParams.get("expand")?.includes("EC") ? largeExpanded : large) });
    renderApp(`/assessments/${AID}/deployment`);
    const group = await screen.findByTestId("arch-group-EC");
    expect(screen.getByRole("img", { name: "Deployment architecture diagram" }).textContent).toContain("Event Collectors (8)");
    expect(screen.queryAllByTestId(/arch-host-/).length).toBeGreaterThan(0);        // single hosts are still drawn as cards
    fireEvent.click(group);
    await waitFor(() => expect(calls.some((c) => c.path === ARCH && c.search.includes("expand=EC"))).toBe(true));
    await waitFor(() => expect(screen.getAllByTestId(/arch-host-/).length).toBeGreaterThan(8));
    fireEvent.click(await screen.findByTestId("arch-group-EC"));
    await waitFor(() => expect(calls.some((c) => c.path === ARCH && c.search.includes("collapse=EC"))).toBe(true));
  });

  it("offers SVG and PNG downloads of the export-ready picture", async () => {
    mockApi();
    renderApp(`/assessments/${AID}/deployment`);
    await screen.findByTestId("architecture-canvas");
    const svg = screen.getByRole("link", { name: /SVG/ });
    expect(svg.getAttribute("href")).toContain(`${ARCH}?format=svg&target=pptx`);
    expect(svg.getAttribute("href")).toContain("token=tok");
    expect(screen.getByRole("link", { name: /PNG/ }).getAttribute("href")).toContain("format=png");
  });

  it("shows a message when the bundle has no deployment information", async () => {
    mockApi({ [`GET ${ARCH}`]: { ...large, groups: [], items: [], cards: [], edges: [], summary: { counts: {}, lines: ["No deployment information was found in the bundle."] } } });
    renderApp(`/assessments/${AID}/deployment`);
    expect(await screen.findAllByText("No deployment information was found in the bundle.")).not.toHaveLength(0);
  });
});
