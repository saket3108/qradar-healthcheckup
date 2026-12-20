import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import reco from "@/test/fixtures/app_reco.json";

const A = `/api/assessments/${AID}`;
const payload = (r: unknown) => ({ ...(fx.applications as object), reco: r });
const open = (r: unknown = reco) => { mockApi({ [`GET ${A}/applications`]: payload(r) }); renderApp(`${A.replace("/api", "")}/applications`); };
beforeEach(() => { signIn("administrator"); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const rowNames = () => screen.getAllByTestId("reco-row").map((r) => within(r).getAllByRole("cell")[1]!.textContent ?? "");

describe("AI Application & Content Recommendations", () => {
  it("renders below the unchanged inventory table with the five summary cards", async () => {
    open();
    const sec = await screen.findByTestId("app-reco-section");
    expect(await screen.findByRole("table", { name: "Installed applications" })).toBeInTheDocument();
    expect(within(sec).getByText("AI Application & Content Recommendations")).toBeInTheDocument();
    for (const k of ["Already Installed", "Installed - Needs Attention", "Recommended", "Optional", "Compatibility Review Required"]) expect(within(sec).getAllByText(k).length).toBeGreaterThan(0);
    const inv = screen.getByTestId("app-table-section");
    expect(inv.compareDocumentPosition(sec) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("uses the required table columns and puts the errored app first as a fix", async () => {
    open();
    const t = await screen.findByRole("table", { name: "Application and content recommendations" });
    for (const h of ["Application / Content", "Type", "Installation Status", "Priority", "Business Benefit", "Recommendation"]) expect(within(t).getByText(h)).toBeInTheDocument();
    expect(rowNames()[0]).toContain("Investigation Assistant");
    expect(screen.getAllByTestId("reco-row")[0]!.textContent).toMatch(/Installed - Needs Attention/);
  });

  it("never recommends installing an installed application", async () => {
    open();
    await screen.findByTestId("app-reco-section");
    for (const r of screen.getAllByTestId("reco-row")) {
      if (/Already Installed/.test(r.textContent!)) expect(r.textContent).toMatch(/already installed/i);
      if (/Hub|Pulse|UEBA/.test(r.textContent!)) expect(r.textContent).not.toMatch(/Install (IBM QRadar Hub|QRadar Pulse|UEBA)/);
    }
  });

  it("expands a row with evidence, troubleshooting and the IBM reference", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: /Expand (IBM QRadar )?Investigation Assistant/ }));
    const d = within(await screen.findByTestId("reco-detail"));
    for (const t of ["Purpose", "Why Recommended / Relevant Finding", "Recommended Action", "Evidence & Context", "Authoritative Catalog Source", "Business Value"]) expect(d.getByText(t)).toBeInTheDocument();
    expect(d.getByText(/application logs/)).toBeInTheDocument();
    expect(d.getByText("View on IBM Application Exchange")).toBeInTheDocument();
  });

  it("searches and filters", async () => {
    open();
    await screen.findByTestId("app-reco-section");
    fireEvent.change(screen.getByLabelText("Search recommendations"), { target: { value: "dns" } });
    await waitFor(() => expect(rowNames()).toHaveLength(1));
    expect(rowNames()[0]).toContain("DNS Analyzer");
    fireEvent.change(screen.getByLabelText("Search recommendations"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /^Already Installed/ }));
    await waitFor(() => expect(rowNames().every((n) => /Hub|Pulse|Baseline|UEBA|User Behavior|Assistant/.test(n))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: /^Content/ }));
    await waitFor(() => expect(rowNames().some((n) => /Threat Monitoring/.test(n))).toBe(true));
    expect(rowNames().some((n) => /Use Case Manager/.test(n))).toBe(false);
  });

  it("shows the content inventory separately from the application inventory", async () => {
    open();
    expect(within(await screen.findByTestId("content-inventory")).getByText(/previously removed/)).toBeInTheDocument();
  });

  it("says 'Unable to Verify' when the content inventory is unavailable", async () => {
    const r2 = JSON.parse(JSON.stringify(reco));
    r2.content_inventory = { available: false, status: "Content Extension Installation Status: Unable to Verify", installed: [], failed: [], installed_count: 0, removed_count: 0 };
    open(r2);
    expect(within(await screen.findByTestId("content-inventory")).getByText("Content Extension Installation Status: Unable to Verify")).toBeInTheDocument();
  });

  it("is hidden when the assessment has no recommendation data", async () => {
    open(null);
    await screen.findByRole("table", { name: "Installed applications" });
    expect(screen.queryByTestId("app-reco-section")).toBeNull();
  });
});
