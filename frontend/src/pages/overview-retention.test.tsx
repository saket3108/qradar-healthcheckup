import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Offenses, OffensePanel, Overview, Retention, RetentionCard } from "@/types";
import { AID, fx, json, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const A = `/api/assessments/${AID}`;
const base = fx.overview as unknown as Overview;

const card = (o: Partial<RetentionCard> & Pick<RetentionCard, "key" | "title">): RetentionCard => ({
  configured_days: 30, configured_text: "30 days", configured_source: "logs/opt/qradar/conf/nva.conf (ARIEL_RETENTION_PERIOD)",
  observed: { available: false, text: "Data Not Available", days: null, details: [], missing: "The age of the oldest data on disk is not part of get_logs." },
  storage: [], policy: [{ label: "Compression", value: "Enabled (zstd)" }], summary: null, status: "ok", status_label: "Healthy", findings: [], warnings: [], missing: ["Custom retention buckets are not exported."], ...o,
});
const retention = (cards: RetentionCard[]): Retention => ({ cards, available: true, note: "Configured retention is what QRadar is set to keep." });
const RET = retention([
  card({ key: "event", title: "Event Retention" }),
  card({ key: "flow", title: "Flow Retention", status: "warning", status_label: "Needs Attention", findings: ["/store is 91% used."] }),
  card({ key: "backup", title: "Backup Retention", configured_days: 7, configured_text: "7 days", status: "critical", status_label: "Issue Identified", findings: ["The nightly configuration backup schedule is disabled."],
    observed: { available: true, text: "7 days of scheduled backups on disk (2026-11-04 to 2026-11-10)", days: 7, details: [{ label: "Missing backup files", value: "0" }], missing: null } }),
  card({ key: "offense", title: "Offense Retention", configured_days: null, configured_text: "Data Not Available", configured_source: null, status: "unknown", status_label: "Data Not Available" }),
]);

const panel = (key: "active" | "total", count: number | null, limit: number, status: OffensePanel["status"], label: string): OffensePanel => ({
  key, title: key === "active" ? "Active Offenses" : "Total Offenses", count, limit, utilization_pct: count == null ? null : Math.round(count / limit * 1000) / 10,
  remaining: count == null ? null : Math.max(0, limit - count), status, status_label: label, notes: [],
});
const LIFE = ["Active offenses receive event updates.", "An active offense becomes dormant when it does not receive an update within 30 minutes."];
const NONE: Offenses = {
  available: false, stats: { total: null, active: null, inactive: null, dormant: null }, counts_source: null, reconciliation: { checked: false, ok: null, difference: null }, warnings: [],
  thresholds: { active: panel("active", null, 2500, "unknown", "Data Not Available"), total: panel("total", null, 100000, "unknown", "Data Not Available") },
  limit_notifications: [], recommendations: [{ level: "unknown", title: "Offense counts not available", text: "Offense counts are not included in a get_logs bundle." }],
  lifecycle: LIFE, limits_note: "IBM-documented default process limits; they are not configurable appliance capacity or guaranteed performance limits.", missing: ["Offense counts are not included in a get_logs bundle."],
};
const SUPPLIED: Offenses = {
  ...NONE, available: true, stats: { total: 95000, active: 2300, inactive: 92600, dormant: 100 }, counts_source: { type: "consultant", entered_by: "consultant@example.com", entered_at: "2026-11-10T10:00:00", note: "REST Content-Range" },
  reconciliation: { checked: true, ok: true, difference: 0 }, missing: [],
  thresholds: { active: { ...panel("active", 2300, 2500, "high", "High"), notes: ["IBM describes the active limit in terms of offenses updated within the last five days."] }, total: panel("total", 95000, 100000, "high", "High") },
  recommendations: [{ level: "high", title: "Active offense limit", text: "Active offenses are approaching IBM's default limit of 2,500." }],
};
const openOverview = (ov: Partial<Overview>) => { const api = mockApi({ [`GET ${A}/overview`]: { ...base, ...ov } }); renderApp(`${A.replace("/api", "")}/overview`); return api; };
const openOffenses = (off: Offenses) => { const api = mockApi({ [`GET ${A}/offenses`]: off }); renderApp(`${A.replace("/api", "")}/offenses`); return api; };

describe("Data Retention Overview", () => {
  it("shows four cards with configured and observed retention kept apart", async () => {
    openOverview({ retention: RET });
    expect(await screen.findByText("Data Retention Overview")).toBeInTheDocument();
    for (const k of ["event", "flow", "backup", "offense"]) expect(screen.getByTestId(`retention-${k}`)).toBeInTheDocument();
    expect(screen.getByTestId("retention-event-configured")).toHaveTextContent("30 days");
    expect(screen.getByTestId("retention-event-observed")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("retention-backup-configured")).toHaveTextContent("7 days");
    expect(screen.getByTestId("retention-backup-observed")).toHaveTextContent("7 days of scheduled backups on disk");
    expect(screen.getAllByText(/Actual observed retention/)).toHaveLength(4);
    expect(screen.getAllByText(/Configured retention/).length).toBeGreaterThanOrEqual(4);
  });

  it("maps statuses to the green / yellow / red / grey indicators", async () => {
    openOverview({ retention: RET });
    expect(await screen.findByTestId("retention-event")).toHaveAttribute("data-status", "ok");
    expect(screen.getByTestId("retention-flow")).toHaveAttribute("data-status", "warning");
    expect(screen.getByTestId("retention-backup")).toHaveAttribute("data-status", "critical");
    expect(screen.getByTestId("retention-offense")).toHaveAttribute("data-status", "unknown");
    expect(within(screen.getByTestId("retention-offense")).getByTestId("retention-offense-configured")).toHaveTextContent("Data Not Available");
  });

  it("names the missing data and expands the list on demand", async () => {
    openOverview({ retention: RET });
    const user = userEvent.setup();
    const ev = await screen.findByTestId("retention-event");
    expect(within(ev).getByText(/The age of the oldest data on disk is not part of get_logs/)).toBeInTheDocument();
    expect(within(ev).queryByText(/Custom retention buckets are not exported/)).not.toBeInTheDocument();
    await user.click(within(ev).getByRole("button", { name: /Data not available/ }));
    expect(within(ev).getByText(/Custom retention buckets are not exported/)).toBeInTheDocument();
    expect(within(ev).getByText("Compression")).toBeInTheDocument();
    expect(within(ev).queryByText(/smart/i)).toBeNull();
  });

  it("shows Data Not Available for assessments analysed before the feature existed", async () => {
    openOverview({});
    expect(await screen.findByTestId("retention-unavailable")).toHaveTextContent("Data Not Available");
  });
});

describe("Overview Offenses Card", () => {
  it("renders a compact summary card linking to the dedicated offenses tab", async () => {
    openOverview({ offenses: SUPPLIED });
    expect(await screen.findByTestId("offense-summary-card")).toBeInTheDocument();
    expect(screen.getByTestId("offense-view-details")).toBeInTheDocument();
    expect(screen.getByTestId("offense-view-details")).toHaveAttribute("href", `/assessments/${AID}/offenses`);
  });
});

describe("Dedicated Offenses Tab", () => {
  it("shows Data Not Available (never zero) when no counts exist and explains how to get them", async () => {
    openOffenses(NONE);
    expect(await screen.findByTestId("offense-kpi-total")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("offense-kpi-active")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("offense-active-pct")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("offense-total-remaining")).toHaveTextContent("Data Not Available");
    expect(screen.queryByTestId("offense-kpi-dormant")).not.toBeInTheDocument();
    expect(screen.getByTestId("offense-form")).toBeInTheDocument();
    expect(screen.getAllByText(/not included in a get_logs bundle/).length).toBeGreaterThan(0);
  });

  it("renders counts, both threshold panels, defaults, utilisation, remaining capacity and recommendations", async () => {
    openOffenses(SUPPLIED);
    expect(await screen.findByTestId("offense-kpi-total")).toHaveTextContent("95,000");
    expect(screen.getByTestId("offense-kpi-active")).toHaveTextContent("2,300");
    expect(screen.getByTestId("offense-kpi-inactive")).toHaveTextContent("92,600");
    expect(screen.getByTestId("offense-kpi-dormant")).toHaveTextContent("100");
    expect(screen.getByTestId("offense-active")).toHaveAttribute("data-status", "high");
    expect(screen.getByTestId("offense-total")).toHaveAttribute("data-status", "high");
    const ap = screen.getByTestId("offense-active-pct");
    expect(ap).toHaveTextContent("92.0%");
    expect(screen.getByTestId("offense-active-remaining")).toHaveTextContent("200");
    expect(screen.getByTestId("offense-total-remaining")).toHaveTextContent("5,000");
    expect(screen.getAllByText("2,500").length).toBeGreaterThan(0);
    expect(screen.getAllByText("100,000").length).toBeGreaterThan(0);
    expect(screen.getAllByRole("progressbar").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/approaching IBM's default limit of 2,500/)).toBeInTheDocument();
    expect(screen.getByTestId("offense-reconciliation")).toHaveTextContent("reconcile");
    expect(screen.getByText(/not configurable appliance capacity/)).toBeInTheDocument();
    expect(screen.getByText(/Dormant offenses are not inactive offenses/)).toBeInTheDocument();
  });

  it("shows the active and dormant offenses logged by the Magistrate and keeps the total as Data Not Available", async () => {
    const fromLog: Offenses = { ...NONE, available: true, stats: { total: null, active: 120, inactive: null, dormant: 30 },
      counts_source: { type: "magistrate_log", file: "logs_7/var/log/qradar.log", sampled_at: "2026-11-11T02:41:51", first_seen: "2026-11-09T20:20:49", samples: 3643, peak_active: 150, peak_dormant: 40 },
      activity: { made_dormant: 12, set_inactive: 3 }, purge: { runs: 31, purged: 0, retention_seconds: 2592000, last_run: "2026-11-11T02:41:38" }, missing: ["The total, inactive and closed offense counts are not in get_logs."],
      thresholds: { active: panel("active", 120, 2500, "ok", "Healthy"), total: panel("total", null, 100000, "unknown", "Data Not Available") } };
    openOffenses(fromLog);
    expect(await screen.findByTestId("offense-kpi-active")).toHaveTextContent("120");
    expect(screen.getByTestId("offense-kpi-dormant")).toHaveTextContent("30");
    expect(screen.getByTestId("offense-kpi-total")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("offense-kpi-inactive")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("offense-active-pct")).toHaveTextContent("4.8%");
    expect(screen.getByTestId("offense-total-pct")).toHaveTextContent("Data Not Available");
    expect(screen.getByTestId("offense-source")).toHaveTextContent("Console Magistrate log");
    expect(screen.getByTestId("offense-activity")).toHaveTextContent("12 active offenses became dormant");
    expect(screen.getByTestId("offense-activity")).toHaveTextContent("retention period of 30 days");
    expect(screen.queryByRole("button", { name: "Clear counts" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Active")).toHaveValue("");           // log values are not pre-filled into the consultant form
  });

  it("shows the PostgreSQL offense table inventory with its source, 3-decimal utilization, unknown codes and the historical Magistrate analysis", async () => {
    const db: Offenses = { ...NONE, available: true, stats: { total: 101, active: 95, inactive: 3, dormant: 3 }, source_label: "Source: PostgreSQL offense table",
      counts_source: { type: "database", table: "offense", snapshot_date: "2026-12-01", file: "DB_Text/offenses_by_active_count.20261201.txt", unknown_codes: [{ code: "0", count: 2 }] },
      reconciliation: { checked: true, ok: false, difference: 2 }, warnings: ["The offense table holds status codes other than 1, 2 and 3: code 0: 2."], missing: [],
      historical: { samples: 19, active: 97, dormant: 2, peak_active: 98, peak_dormant: 2, last_seen: "2026-12-01T03:59:00", files: ["var/log/qradar.log"], note: "Historical Magistrate samples (trend only)." },
      thresholds: { active: { ...panel("active", 95, 2500, "ok", "Within Limits"), utilization_pct: 3.8 }, total: { ...panel("total", 101, 100000, "ok", "Within Limits"), utilization_pct: 0.101 } } };
    openOffenses(db);
    expect(await screen.findByTestId("offense-source-label")).toHaveTextContent("Source: PostgreSQL offense table");
    expect(screen.getByTestId("offense-kpi-total")).toHaveTextContent("101");
    expect(screen.getByTestId("offense-kpi-inactive")).toHaveTextContent("3");
    expect(screen.getByTestId("offense-active-pct")).toHaveTextContent("3.8%");
    expect(screen.getByTestId("offense-total-pct")).toHaveTextContent("0.101%");
    expect(screen.getByTestId("offense-reconciliation")).toHaveTextContent("code 0: 2");
    expect(screen.queryByTestId("offense-form")).not.toBeInTheDocument();      // the database snapshot is not editable
    expect(screen.getByTestId("offense-historical")).toHaveTextContent("trend only");
  });

  it("shows the total as an at-least value (active + dormant) when only the Magistrate log is available", async () => {
    const lb: Offenses = { ...NONE, available: true, stats: { total: null, active: 95, inactive: null, dormant: 2 },
      counts_source: { type: "magistrate_log", file: "logs_7/var/log/qradar.log", sampled_at: "2026-11-01T21:48:04", first_seen: "2026-11-01T21:05:34", samples: 86, peak_active: 95, peak_dormant: 2, max_offense_id: 256 },
      thresholds: { active: panel("active", 95, 2500, "ok", "Healthy"), total: { ...panel("total", null, 100000, "unknown", "Data Not Available"), lower_bound: 97, lower_bound_pct: 0.1, upper_remaining: 99903 } } };
    openOffenses(lb);
    expect(await screen.findByTestId("offense-kpi-total")).toHaveTextContent("≥ 97");
    expect(screen.getByTestId("offense-total-count")).toHaveTextContent("At least 97");
    expect(screen.getByTestId("offense-total-pct")).toHaveTextContent("≥ 0.1%");
    expect(screen.getByTestId("offense-total-remaining")).toHaveTextContent("At most 99,903");
  });

  it("flags critical thresholds and QRadar limit notifications", async () => {
    const crit = { ...SUPPLIED, thresholds: { active: panel("active", 2600, 2500, "critical", "Critical"), total: SUPPLIED.thresholds.total },
      limit_notifications: [{ metric: "active", occurrences: 4, last_seen: "2026-11-01T10:00:00" }] };
    openOffenses(crit);
    await screen.findByTestId("offense-kpi-active");
    expect(screen.getByTestId("offense-active")).toHaveAttribute("data-status", "critical");
    expect(screen.getByLabelText("QRadar offense limit notifications")).toHaveTextContent("maximum number of active offenses has been reached");
  });

  it("shows zero as a real value, not as missing", async () => {
    const zero = { ...SUPPLIED, stats: { total: 0, active: 0, inactive: 0, dormant: null }, thresholds: { active: panel("active", 0, 2500, "ok", "Healthy"), total: panel("total", 0, 100000, "ok", "Healthy") } };
    openOffenses(zero);
    expect(await screen.findByTestId("offense-kpi-total")).toHaveTextContent(/^0$/);
    expect(screen.getByTestId("offense-active-pct")).toHaveTextContent("0.0%");
    expect(screen.getByTestId("offense-total-remaining")).toHaveTextContent("100,000");
  });

  it("validates reconciliation in the entry form and saves valid counts", async () => {
    const api = openOffenses(NONE);
    await screen.findByTestId("offense-form");
    const user = userEvent.setup();
    const save = screen.getByRole("button", { name: "Save counts" });
    expect(save).toBeDisabled();
    await user.type(screen.getByLabelText("Total offenses"), "100");
    await user.type(screen.getByLabelText("Active"), "10");
    await user.type(screen.getByLabelText("Inactive"), "80");
    expect(screen.getByRole("alert")).toHaveTextContent(/must be mutually exclusive/);
    expect(save).toBeDisabled();
    await user.type(screen.getByLabelText("Dormant"), "10");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(save).toBeEnabled();
    api.fn.mockClear();
    mockApi({ [`GET ${A}/offenses`]: NONE, [`PUT ${A}/offense-counts`]: () => json(SUPPLIED) });
    await user.click(screen.getByRole("button", { name: "Save counts" }));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
  });

  it("sends the entered counts to the API", async () => {
    const api = mockApi({ [`GET ${A}/offenses`]: NONE, [`PUT ${A}/offense-counts`]: () => json(SUPPLIED) });
    renderApp(`/assessments/${AID}/offenses`);
    await screen.findByTestId("offense-form");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Total offenses"), "100");
    await user.type(screen.getByLabelText("Active"), "20");
    await user.type(screen.getByLabelText("Inactive"), "80");
    await user.click(screen.getByRole("button", { name: "Save counts" }));
    await waitFor(() => expect(api.calls.find((c) => c.method === "PUT" && c.path === `${A}/offense-counts`)).toBeTruthy());
    expect(api.calls.find((c) => c.method === "PUT")!.body).toEqual({ total: 100, active: 20, inactive: 80, dormant: null, note: null });
  });

  it("hides the entry form from read-only users but still explains the missing data", async () => {
    signOut(); signIn("read_only");
    openOffenses(NONE);
    expect(await screen.findByText("Offense Analysis")).toBeInTheDocument();
    expect(screen.queryByTestId("offense-form")).not.toBeInTheDocument();
    expect(await screen.findByTestId("offense-readonly")).toHaveTextContent("get_logs");
  });

  it("does not crash when offense data is missing entirely", async () => {
    openOffenses(null as unknown as Offenses);
    expect(await screen.findByTestId("offense-unavailable")).toHaveTextContent("Data Not Available");
  });
});

describe("Overview layout", () => {
  it("keeps the existing sections and places retention and offenses summary cleanly", async () => {
    openOverview({ retention: RET, offenses: NONE });
    const env = await screen.findByText("Environment information");
    const ret = screen.getByText("Data Retention Overview");
    const off = screen.getByTestId("offense-summary-card");
    const logs = screen.getByText("Log source status distribution");
    expect(env.compareDocumentPosition(ret) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(logs.compareDocumentPosition(ret) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(ret.compareDocumentPosition(off) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
