import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => { signIn("administrator"); mockApi({}); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("Host Health page", () => {
  it("lists every managed host with role, score, status and finding counts", async () => {
    renderApp(`/assessments/${AID}/hosts`);
    const table = await screen.findByRole("table", { name: "Managed host health" });
    for (const h of ["Host", "Role", "Health Score", "Status", "Critical Findings", "Warnings"]) expect(within(table).getByText(h)).toBeInTheDocument();
    const ep = within(table).getByTestId("host-row-EP1");
    expect(within(ep).getByText("Event Processor")).toBeInTheDocument();
    expect(within(ep).getByText("Critical")).toBeInTheDocument();
    expect(within(table).getByTestId("host-row-console")).toHaveTextContent("Healthy");
    expect(within(table).getByTestId("host-row-EC1")).toHaveTextContent("Not assessed");
    expect(within(table).getByTestId("host-row-EC1")).toHaveTextContent("n/a");
  });

  it("shows the environment summary and the top problematic hosts, worst first", async () => {
    renderApp(`/assessments/${AID}/hosts`);
    expect(await screen.findByText("Total hosts")).toBeInTheDocument();
    const top = screen.getByRole("table", { name: "Top problematic hosts" });
    expect(within(top).getAllByRole("row")[1]).toHaveTextContent("EP1");
    expect(top).not.toHaveTextContent("console");
  });

  it("expands a host to show dimensions, host-level correlation, recommendation with reason and the timeline", async () => {
    renderApp(`/assessments/${AID}/hosts`);
    fireEvent.click(await screen.findByRole("button", { name: "EP1" }));
    const d = await screen.findByTestId("host-detail-EP1");
    expect(within(d).getByLabelText("Health dimensions")).toBeInTheDocument();
    for (const k of ["CPU", "Memory", "Storage", "Deployment", "Notifications", "Applications", "High Availability", "Licence", "Services"]) expect(within(d).getAllByText(k).length).toBeGreaterThan(0);
    expect(within(d).getByText(/Likely undersized Event Processor/)).toBeInTheDocument();
    expect(within(d).getByText(/Increase CPU allocation from 8 to at least 24 cores/)).toBeInTheDocument();
    expect(within(d).getByText(/95th percentile CPU = 97%/)).toBeInTheDocument();
    expect(within(d).getAllByText(/hostcontext restarted/).length).toBeGreaterThan(0);
    expect(within(screen.getByRole("table", { name: "Storage of EP1" })).getByText("/store")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Log errors of EP1" })).getByText("Token Errors")).toBeInTheDocument();
  });

  it("says plainly that a host has no collected data", async () => {
    renderApp(`/assessments/${AID}/hosts`);
    fireEvent.click(await screen.findByRole("button", { name: "EC1" }));
    expect(await screen.findByText(/No logs or performance data were collected from this host\./)).toBeInTheDocument();
  });

  it("has a Host Health tab", async () => {
    renderApp(`/assessments/${AID}/hosts`);
    expect(await screen.findByRole("link", { name: /Host Health/ })).toBeInTheDocument();
  });

  it("shows an empty state when no managed host was identified", async () => {
    mockApi({ [`GET /api/assessments/${AID}/hosts`]: { hosts: { available: false, hosts: [], summary: { total: 0, healthy: 0, warning: 0, critical: 0, unknown: 0, collected: 0, average_score: null, lowest_score: null, top_problematic: [] }, correlations: [], dimensions: [], notes: [] } } });
    renderApp(`/assessments/${AID}/hosts`);
    expect(await screen.findByText("No managed hosts identified")).toBeInTheDocument();
  });
});

describe("Dashboard and Overview", () => {
  it("shows the Top Problematic Hosts widget on the dashboard", async () => {
    renderApp(`/assessments/${AID}`);
    expect(await screen.findByText("Top Problematic Hosts")).toBeInTheDocument();
    expect(within(await screen.findByRole("table", { name: "Top problematic hosts" })).getByText("EP1")).toBeInTheDocument();
  });

  it("shows the managed host summary on the overview", async () => {
    renderApp(`/assessments/${AID}/overview`);
    expect(await screen.findByText("Managed Host Health")).toBeInTheDocument();
    expect(screen.getByText("Total hosts")).toBeInTheDocument();
    expect(screen.getByText(/host\(s\) have no collected logs or performance data/)).toBeInTheDocument();
  });
});
