import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => { signIn("administrator"); mockApi({}); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("Licensing - Overall Average EPS and EPS history", () => {
  it("shows the Overall Average EPS card with its observation period, next to Current and Peak EPS", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    const card = await screen.findByTestId("overall-average-eps");
    expect(within(card).getByText("Overall Average EPS")).toBeInTheDocument();
    expect(card).toHaveTextContent("125 EPS");
    expect(card).toHaveTextContent("Observation period: December 1");
    expect(card).toHaveTextContent("All available historical EPS samples");
    for (const l of ["Allocated EPS", "Latest Observed EPS", "Peak EPS", "Latest utilization", "Peak utilization"]) expect(screen.getAllByText(new RegExp(`^${l}$`, "i")).length).toBeGreaterThan(0);
    expect(card).not.toHaveTextContent("60-Second");
  });

  it("draws the EPS Utilization vs License Threshold chart and enables only the periods the data supports", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByText("EPS Utilization vs License Threshold")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "All Available History", selected: true })).toBeInTheDocument();
    for (const l of ["Last 24 Hours", "Last 3 Days", "Last 7 Days", "Last 30 Days"]) expect(screen.getByRole("tab", { name: l })).toBeInTheDocument();
    expect(screen.getByTestId("eps-period-note")).toHaveTextContent("covers only 6 minutes");
  });

  it("does not change the Overall Average EPS or the selected period when an unsupported period is clicked", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    const card = await screen.findByTestId("overall-average-eps");
    fireEvent.click(screen.getByRole("tab", { name: "Last 7 Days" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "All Available History", selected: true })).toBeInTheDocument());
    expect(card).toHaveTextContent("125 EPS");
  });

  it("shows the AI assessment that matches the numbers (Scenario A: no purchase)", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    const a = await screen.findByTestId("eps-assessment");
    expect(a).toHaveTextContent("Scenario A");
    expect(a).toHaveTextContent("No additional EPS entitlement is currently indicated by the available");
    expect(a).not.toHaveTextContent(/critical license shortage/i);
    expect(a).toHaveTextContent("destination queue problem, not an EPS licence limit");
    expect(a).toHaveTextContent("does not prove it was the entitlement");
  });

  it("shows coverage, burst and Max Seen separately, the capacity assessment and the provenance of a log-based host view", async () => {
    const eps_history = structuredClone(fx.licensing.eps_history) as typeof fx.licensing.eps_history;
    const v = eps_history.views[0] as Record<string, unknown>;
    Object.assign(v, {
      current_at: "2026-12-20T10:52:26", peak_observed: 181.4, peak_observed_at: "2026-12-11T16:32:06", source_kind: "log",
      peak_burst: { value: 791.6, at: "2026-12-13T11:13:55", meaning: "burst" }, max_reported: { value: 900, meaning: "monitor lifetime" },
      coverage: { label: "high", text: "5.3 days of history with 100% of the period sampled.", span_seconds: 457000, valid_seconds: 457000, valid_fraction: 1, samples: 1000 },
      reconciliation: { status: "consistent", text: "Over the 40.0 hours both sources cover, the pipeline file and the log are 0.0% apart; consistent." },
      provenance: { host: "deep", source_kind: "qradar.log and qradar.old rotations", source_files: ["var/log/qradar.log", "var/log/qradar.old/epsdigest_qradar_log_1.txt"], source_file_count: 2, metric_type: "EPMonitor incoming 60s", latest_at: "2026-12-20T10:52:26", peak_at: "2026-12-11T16:32:06", period: { start: "2026-12-11T16:15:36", end: "2026-12-20T10:52:26", text: "5.3 days" }, sampling: "15-second samples", quality: { samples: 1000, excluded: {}, duplicates_removed: 7, valid_seconds: 457000, missing_seconds: 0, valid_fraction: 1 } },
    });
    (v.above as Record<string, unknown>).confirmed = false;
    (v.series as { gap?: boolean }[])[10].gap = true;
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: { licensing: fx.licensing.licensing, eps_history } });
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByTestId("eps-coverage")).toHaveTextContent("Data coverage: High");
    expect(screen.getByTestId("eps-burst")).toHaveTextContent("791.6 EPS");
    expect(screen.getByTestId("eps-max-seen")).toHaveTextContent("900 EPS");
    const cap = screen.getByTestId("eps-capacity-assessment");
    for (const k of ["Selected host", "Allocated EPS", "Latest observed", "Average EPS", "Peak EPS", "Observation period", "Historical coverage", "Peak utilization", "Threshold exceedances", "Data confidence"]) expect(within(cap).getByText(k)).toBeInTheDocument();
    expect(cap).toHaveTextContent("High - High history coverage");
    expect(cap).toHaveTextContent("not confirmed against historical allocations");
    const prov = screen.getByTestId("eps-provenance");
    expect(prov).toHaveTextContent("qradar.old rotations");
    expect(prov).toHaveTextContent("7 duplicate records removed");
    expect(screen.getByTestId("eps-chart-source")).toHaveTextContent("Breaks in the line are periods with no valid samples");
  });

  it("lowers the data confidence when the monitor threshold differs from the pool allocation", async () => {
    const eps_history = structuredClone(fx.licensing.eps_history) as typeof fx.licensing.eps_history;
    const v = eps_history.views[0] as Record<string, unknown>;
    Object.assign(v, { coverage: { label: "limited", text: "10.4 hours", span_seconds: 37000, valid_seconds: 37000, valid_fraction: 1, samples: 100 } });
    (v.threshold as Record<string, unknown>).mismatch = "The monitor printed 33,232 EPS as this host's threshold, while the licence pool allocates 1,000 EPS to it.";
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: { licensing: fx.licensing.licensing, eps_history } });
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByTestId("eps-capacity-assessment")).toHaveTextContent("Low - Limited history coverage; the monitor threshold differs from the pool allocation");
    expect(screen.getByTestId("eps-threshold-mismatch")).toHaveTextContent("33,232");
  });

  it("says Not Available when the bundle holds no historical EPS", async () => {
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: { licensing: fx.licensing.licensing, eps_history: { available: false, views: [], default: null, notes: [], unavailable: "No usable historical EPS samples were found.", licensed: null } } });
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByTestId("eps-history-unavailable")).toHaveTextContent("Overall Average EPS: Not Available");
    expect(screen.queryByTestId("overall-average-eps")).toBeNull();
  });
});
