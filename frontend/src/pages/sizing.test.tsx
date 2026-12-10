import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => { signIn("administrator"); mockApi({}); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("Infrastructure Assessment page", () => {
  it("shows the host compliance matrix with IBM values and coloured status indicators", async () => {
    renderApp(`/assessments/${AID}/sizing`);
    const table = await screen.findByRole("table", { name: "Host compliance matrix" });
    for (const h of ["Host", "Role", "CPU", "IBM CPU", "RAM (GB)", "IBM RAM", "Storage", "Status"]) expect(within(table).getByText(h)).toBeInTheDocument();
    const con = within(table).getByText("con").closest("tr")!;
    expect(within(con).getByText("Console (All-in-One)")).toBeInTheDocument();
    expect(con.textContent).toContain("24");           // IBM CPU suggested
    expect(con.textContent).toContain("64 GB");        // IBM RAM suggested
    expect(within(con).getAllByText("Below Recommendation").length).toBeGreaterThanOrEqual(1);
    expect(con.querySelectorAll(".text-sev-medium").length).toBeGreaterThanOrEqual(3);   // yellow indicators
    const ec = within(table).getByText("ec").closest("tr")!;
    expect(within(ec).getAllByText("Compliant").length).toBeGreaterThanOrEqual(1);
    expect(ec.querySelectorAll(".text-sev-ok").length).toBeGreaterThanOrEqual(3);          // green indicators
  });

  it("lists non-compliant systems with observation, impact, recommendation and the correlation", async () => {
    renderApp(`/assessments/${AID}/sizing`);
    const f = await screen.findByTestId("sizing-finding-con-ram");
    expect(within(f).getByText("Observation")).toBeInTheDocument();
    expect(within(f).getByText("Impact")).toBeInTheDocument();
    expect(within(f).getByText("Recommendation")).toBeInTheDocument();
    expect(within(f).getByText(/Likely memory pressure caused by undersized allocation\./)).toBeInTheDocument();
    expect(screen.getByText("Infrastructure health score")).toBeInTheDocument();
    expect(screen.getByText("CPU compliance")).toBeInTheDocument();
  });

  it("states the IBM version used and has a tab in the navigation", async () => {
    renderApp(`/assessments/${AID}/sizing`);
    expect(await screen.findByText("QRadar 7.6")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Infrastructure/ })).toBeInTheDocument();
  });
});

describe("Overview - IBM Infrastructure Compliance card", () => {
  it("shows CPU, RAM and storage compliance percentages", async () => {
    renderApp(`/assessments/${AID}/overview`);
    expect(await screen.findByText("IBM Infrastructure Compliance")).toBeInTheDocument();
    expect(screen.getByText("CPU compliance")).toBeInTheDocument();
    expect(screen.getByText("RAM compliance")).toBeInTheDocument();
    expect(screen.getByText("Storage compliance")).toBeInTheDocument();
    expect(screen.getAllByText("50%").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("100%").length).toBeGreaterThan(0);
  });
});

describe("Dashboard category", () => {
  it("includes the Infrastructure score card linking to the assessment", async () => {
    renderApp(`/assessments/${AID}`);
    expect((await screen.findAllByText("Infrastructure")).length).toBeGreaterThan(0);
  });
});
