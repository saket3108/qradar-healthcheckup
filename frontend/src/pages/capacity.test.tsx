import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";

const A = `/api/assessments/${AID}`;
beforeEach(() => { signIn("administrator"); mockApi({}); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const open = async (tab: string) => { renderApp(`/assessments/${AID}/sizing?tab=${tab}`); };

describe("Infrastructure sub-tabs", () => {
  it("keeps Hardware Sizing as the default and offers the three capacity sub-tabs without a new top-level tab", async () => {
    renderApp(`/assessments/${AID}/sizing`);
    expect(await screen.findByRole("table", { name: "Host compliance matrix" })).toBeInTheDocument();
    for (const t of ["Hardware Sizing", "EPS Capacity", "Storage Forecast", "Optimization Recommendations"]) expect(screen.getByRole("tab", { name: t })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /EPS & Capacity/ })).toBeNull();
  });

  it("switches to the EPS dashboard from the tab", async () => {
    renderApp(`/assessments/${AID}/sizing`);
    fireEvent.click(await screen.findByRole("tab", { name: "EPS Capacity" }));
    expect(await screen.findByTestId("eps-capacity")).toBeInTheDocument();
  });
});

describe("EPS Capacity dashboard", () => {
  it("shows licensed, allocated, available, average, peak and utilisation from the real values", async () => {
    await open("eps");
    const d = await screen.findByTestId("eps-capacity");
    for (const [label, value] of [["Total entitlement (EPS)", "6,000"], ["Allocated EPS", "1,000"], ["Available EPS", "5,000"], ["Average EPS", "160.0"], ["Peak EPS", "625.0"]] as const) {
      const k = within(d).getAllByText(label).map((el) => el.closest("div")!.parentElement!).find((x) => x.className.includes("card-surface"))!;
      expect(k.textContent).toContain(value);
    }
    expect(within(d).getAllByText(/16\.0% of allocation/).length).toBeGreaterThan(0);
  });

  it("says the 95th percentile is not available instead of inventing one", async () => {
    await open("eps");
    const d = await screen.findByTestId("eps-capacity");
    expect(within(d).getByText("95th percentile").closest("div")!.parentElement!.textContent).toContain("Not available");
    expect(within(d).getAllByText(/not computed: \d+ samples over/).length).toBeGreaterThan(0);
  });

  it("explains the licence decision and does not recommend a licence from a single burst", async () => {
    await open("eps");
    const dec = await screen.findByTestId("licence-decisions");
    expect(within(dec).getByText("Temporary Burst")).toBeInTheDocument();
    expect(dec.textContent).toMatch(/recurrence is not confirmed/);
    expect(dec.textContent).not.toMatch(/purchase/i);
  });

  it("is honest about missing collectors and keeps provenance for every metric", async () => {
    await open("eps");
    const col = await screen.findByRole("table", { name: "Event collectors" });
    expect(col.textContent).toContain("deep");                                      // the all-in-one Console runs the collector components itself
    expect(screen.getByText(/Log-source redistribution:/).textContent).toMatch(/not applicable[\s\S]*nowhere to move/);
    expect(screen.getByText(/does not increase EPS entitlement/)).toBeInTheDocument();
    const t = screen.getByRole("table", { name: "EPS metric provenance" });
    for (const h of ["Host", "Window", "Collected", "Source", "Validation"]) expect(within(t).getByText(h)).toBeInTheDocument();
    expect(t.textContent).toContain("licence pool");
  });
});

describe("Storage Forecast", () => {
  it("separates backups from events and shows GiB-based estimates, scenarios and a confidence statement", async () => {
    await open("storage");
    const s = await screen.findByTestId("storage-forecast");
    expect(await within(s).findByRole("table", { name: "Store consumers" })).toBeInTheDocument();
    expect(s.textContent).toContain("Configuration backups");
    const m = within(s).getByRole("table", { name: "Growth and retention scenarios" });
    for (const h of ["30 days", "90 days", "180 days", "365 days"]) expect(within(m).getByText(h)).toBeInTheDocument();
    expect(m.textContent).toContain("+100%");
    expect(s.textContent).toMatch(/not necessarily a supported configuration/);
    expect(s.textContent).toMatch(/Confidence: (Low|Medium)/);
    expect(s.textContent).toContain("GiB");
  });

  it("explains LVM honestly: no free extents means a provisioning change, not an LVM one", async () => {
    await open("storage");
    const s = await screen.findByTestId("storage-forecast");
    expect(s.textContent).toMatch(/no free space/);
    expect(s.textContent).toMatch(/provisioning change/);
    expect(s.textContent).toMatch(/Data Node[\s\S]*Not indicated|Not indicated/);
  });

  it("recalculates the forecast with user-edited assumptions via the read-only endpoint", async () => {
    const { calls } = mockApi({ [`POST ${A}/capacity/forecast`]: (() => ({ host: "deep", forecast: { ...fx.capacity.capacity.storage[0].forecast } })) as never });
    await open("storage");
    const input = await screen.findByLabelText("Average event payload");
    fireEvent.change(input, { target: { value: "1700" } });
    fireEvent.click(screen.getByRole("button", { name: /Recalculate/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === `${A}/capacity/forecast`)).toBe(true));
    const post = calls.find((c) => c.method === "POST" && c.path.endsWith("/capacity/forecast"))!;
    expect(post.body).toEqual({ host: "deep", assumptions: { avg_payload_bytes: 1700 } });
  });
});

describe("Optimization Recommendations", () => {
  it("lists the decision matrix and the three recommendation types with the finding format", async () => {
    await open("optimize");
    const o = await screen.findByTestId("optimization");
    const t = within(o).getByRole("table", { name: "Decision matrix" });
    expect(t.textContent).toContain("Insufficient entitlement");
    expect(t.textContent).toContain("Retention exceeds capacity");
    for (const ty of ["Optimize Existing Environment", "Increase Existing Capacity", "Additional Investment"]) expect(within(o).getAllByText(ty).length).toBeGreaterThan(0);
    expect(within(o).getAllByText("Observation").length).toBeGreaterThan(0);
    for (const l of ["Evidence", "Impact", "Root cause assessment", "Recommendation"]) expect(within(o).getAllByText(l).length).toBeGreaterThan(0);
    expect(o.textContent).toMatch(/advice only/);
    expect(o.textContent).toMatch(/Nothing in this category is supported by the measured data\./);
  });
});
