import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FILTERS, applyFilter, filterCount, searchSources } from "@/lib/logsourceSearch";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import type { LogSourceRow, LogSourceSummary } from "@/types";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const ls = (fx.logsources as { logsources: LogSourceSummary }).logsources;
const sources = ls.sources as LogSourceRow[];

describe("log source search and filters (pure logic)", () => {
  it("'Fortigate' returns every Fortigate source", () => {
    expect(searchSources(sources, "Fortigate").map((s) => s.name).sort()).toEqual(["FortiGate @ 10.0.0.9", "FortiGate @ 22.22.22.22"]);
  });
  it("'syslog' returns the Syslog-based sources", () => {
    const hits = searchSources(sources, "syslog");
    expect(hits.length).toBeGreaterThan(0);
    expect(hits.every((s) => s.protocol_group === "Syslog" || /syslog/i.test(`${s.name} ${s.type} ${s.protocol}`))).toBe(true);
  });
  it("an IP address returns the related source", () => {
    expect(searchSources(sources, "22.22.22.22").map((s) => s.name)).toEqual(["FortiGate @ 22.22.22.22"]);
  });
  it("searches protocol, hostname, status and identifier; terms combine; empty returns all", () => {
    expect(searchSources(sources, "wincollect").map((s) => s.name)).toEqual(["WinCollect @ srv1"]);
    expect(searchSources(sources, "srv1.corp").length).toBe(1);
    expect(searchSources(sources, "jdbc").map((s) => s.name)).toEqual(["Oracle @ db1"]);
    expect(searchSources(sources, "disabled").map((s) => s.name)).toEqual(["old syslog host"]);
    expect(searchSources(sources, "fortigate silent").map((s) => s.name)).toEqual(["FortiGate @ 10.0.0.9"]);
    expect(searchSources(sources, "  ")).toHaveLength(sources.length);
  });
  it("'problems' returns problematic sources, 'error' only failing ones", () => {
    expect(searchSources(sources, "problems").every((s) => ["critical", "high", "medium"].includes(s.severity))).toBe(true);
    expect(searchSources(sources, "error")).toHaveLength(0);
  });
  it("the filters partition consistently with the backend counts", () => {
    expect(FILTERS.map((f) => f.label)).toEqual(["All", "Healthy", "Warning", "Critical", "Disabled", "No Events", "Parsing Error", "Unknown Status", "Coalescing Enabled", "Coalescing Disabled", "Coalescing Not Available"]);
    expect(filterCount(sources, "all")).toBe(ls.total);
    expect(filterCount(sources, "healthy")).toBe(ls.healthy);
    expect(filterCount(sources, "critical")).toBe(ls.critical);
    expect(filterCount(sources, "disabled")).toBe(ls.disabled);
    expect(filterCount(sources, "no_events")).toBe(ls.counts!.no_events);
    expect(applyFilter(sources, "no_events").every((s) => s.flags.includes("no_events"))).toBe(true);
  });
});

describe("event coalescing (pure logic)", () => {
  it("the Coalescing Disabled filter matches the backend count, and free-text 'disabled' still means a disabled log source", () => {
    expect(filterCount(sources, "no_coalescing")).toBe(ls.coalescing!.disabled);
    expect(applyFilter(sources, "no_coalescing").every((s) => s.coalescing_status === "Disabled" && s.coalescing_enabled === false)).toBe(true);
    expect(searchSources(sources, "disabled").map((s) => s.name)).toEqual(["old syslog host"]);
  });
});

describe("event coalescing filters and counters", () => {
  it("Enabled + Disabled + Not Available add up to the total and each filter matches the backend counter", () => {
    const co = ls.coalescing!;
    expect(filterCount(sources, "coalescing_enabled")).toBe(co.enabled);
    expect(filterCount(sources, "no_coalescing")).toBe(co.disabled);
    expect(filterCount(sources, "coalescing_na")).toBe(co.not_available);
    expect(co.enabled + co.disabled + co.not_available).toBe(co.total);
    expect(co.total).toBe(sources.length);
  });
  it("every source falls in exactly one coalescing filter, and a missing value is never shown as Disabled", () => {
    for (const s of sources) {
      const hits = (["coalescing_enabled", "no_coalescing", "coalescing_na"] as const).filter((k) => applyFilter([s], k).length === 1);
      expect(hits).toHaveLength(1);
    }
    const na = applyFilter(sources, "coalescing_na");
    expect(na.length).toBeGreaterThan(0);
    expect(na.every((s) => s.coalescing_enabled == null && s.coalescing_status === "Not Available")).toBe(true);
    expect(applyFilter([{ ...sources[0]!, coalescing_status: undefined, coalescing_enabled: undefined }], "coalescing_na")).toHaveLength(1);
  });
  it("status and boolean agree for every source (true -> Enabled, false -> Disabled)", () => {
    for (const s of sources) {
      if (s.coalescing_enabled === true) expect(s.coalescing_status).toBe("Enabled");
      if (s.coalescing_enabled === false) expect(s.coalescing_status).toBe("Disabled");
    }
  });
});

describe("Log Source Analysis page", () => {
  it("shows the Coalescing column, the summary cards and the top-risk table", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    const table = await screen.findByRole("table", { name: "Log sources" });
    expect(within(table).getByText("Coalescing")).toBeInTheDocument();
    expect(within(table).getAllByText("Disabled").length).toBeGreaterThan(0);
    const co = ls.coalescing!;
    const cards = screen.getByTestId("coalescing-cards");
    expect(within(cards).getByText("Coalescing Enabled")).toBeInTheDocument();
    expect(within(cards).getByText("Coalescing Disabled")).toBeInTheDocument();
    expect(within(cards).getByText("Coalescing Not Available")).toBeInTheDocument();
    expect(within(cards).queryByText("Unknown")).not.toBeInTheDocument();
    expect(within(cards).getByText("High EPS Sources Without Coalescing")).toBeInTheDocument();
    expect(screen.getByText("Event Coalescing Analysis")).toBeInTheDocument();
    expect(screen.getByText(co.storage_correlation!)).toBeInTheDocument();
    const top = screen.getByRole("table", { name: "High volume sources without coalescing" });
    expect(within(top).getByText(co.top_risk[0]!.name)).toBeInTheDocument();
    expect(within(top).getByText("High Risk")).toBeInTheDocument();
  });

  it("Enabled shows a green badge, Disabled amber, Not Available gray; Unknown is never shown", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    const table = await screen.findByRole("table", { name: "Log sources" });
    const cls = (t: string) => within(table).getAllByText(t).map((e) => e.className).join(" ");
    expect(cls("Enabled")).toMatch(/emerald|green|ok/); expect(cls("Disabled")).toMatch(/amber|orange|yellow|medium/);
    expect(within(table).getAllByText("Not Available").length).toBeGreaterThan(0);
    expect(within(table).queryByText("Unknown", { selector: "span" })).toBeNull();
  });

  it("the Coalescing Enabled and Not Available chips narrow the inventory", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    const u = userEvent.setup();
    await screen.findByRole("table", { name: "Log sources" });
    const rowsNow = () => within(screen.getByRole("table", { name: "Log sources" })).getAllByRole("row").length - 1;
    await u.click(screen.getByRole("button", { name: /Coalescing Enabled/ }));
    await waitFor(() => expect(rowsNow()).toBe(ls.coalescing!.enabled));
    await u.click(screen.getByRole("button", { name: /Coalescing Not Available/ }));
    await waitFor(() => expect(rowsNow()).toBe(ls.coalescing!.not_available));
    await u.click(screen.getByRole("button", { name: /^All/ }));
    await waitFor(() => expect(rowsNow()).toBe(ls.total));
  });

  it("the Coalescing Disabled chip narrows the inventory", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    const u = userEvent.setup();
    await screen.findByRole("table", { name: "Log sources" });
    await u.click(screen.getByRole("button", { name: /Coalescing Disabled/ }));
    await waitFor(() => expect(within(screen.getByRole("table", { name: "Log sources" })).getAllByRole("row")).toHaveLength(ls.coalescing!.disabled + 1));
  });

  it("shows the health score, protocols (not Unknown) and the search box", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    expect(await screen.findByTestId("ls-health-score")).toHaveTextContent(String(ls.health_score!.score));
    expect(screen.getByLabelText("Search log sources")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Log sources" });
    expect(within(table).queryAllByText(/^Unknown$/)).toHaveLength(0);
    expect(within(table).getAllByText(/Syslog/).length).toBeGreaterThan(0);
  });

  it("typing 'Fortigate' narrows the table; a filter chip narrows it further", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    const box = await screen.findByLabelText("Search log sources");
    await userEvent.type(box, "Fortigate");
    const table = screen.getByRole("table", { name: "Log sources" });
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(3));       // header + 2 sources
    await userEvent.click(screen.getByRole("button", { name: /^No Events/ }));
    await waitFor(() => expect(within(table).getAllByRole("row")).toHaveLength(2));
    expect(within(table).getByText("FortiGate @ 10.0.0.9")).toBeInTheDocument();
  });

  it("shows an empty state when nothing matches and lists evidence-based findings", async () => {
    mockApi(); renderApp(`/assessments/${AID}/logsources`);
    await userEvent.type(await screen.findByLabelText("Search log sources"), "zzz-no-such-source");
    expect(await screen.findByText("No log sources match")).toBeInTheDocument();
    expect(screen.getAllByText(/Syslog source[s]? not reporting|WinCollect Agent/).length).toBeGreaterThan(0);
  });
});

describe("report builder", () => {
  it("offers 'Include Full Log Source Inventory', off by default", async () => {
    mockApi(); renderApp(`/assessments/${AID}/report`);
    const cb = await screen.findByRole("checkbox", { name: "Include Full Log Source Inventory" });
    expect(cb).toHaveAttribute("aria-checked", "false");
  });

  it("offers the Event Coalescing Assessment section and its three options, all on by default", async () => {
    mockApi(); renderApp(`/assessments/${AID}/report`);
    const sec = await screen.findByRole("checkbox", { name: "Event Coalescing Assessment" });
    expect(sec).toHaveAttribute("aria-checked", "true");
    for (const n of ["Include Coalescing Summary", "Include High-Risk Sources", "Include Recommendations"])
      expect(await screen.findByRole("checkbox", { name: n })).toHaveAttribute("aria-checked", "true");
  });

  it("warns when a section that holds Critical or High findings is switched off, never silently", async () => {
    mockApi(); renderApp(`/assessments/${AID}/report`);
    expect(screen.queryByRole("alert", { name: /Excluded sections contain critical or high findings/i })).toBeNull();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Event Coalescing Assessment" }));
    const w = await screen.findByRole("alert", { name: /Excluded sections contain critical or high findings/i });
    expect(w).toHaveTextContent("Event Coalescing Assessment (1)");
    expect(w).toHaveTextContent("Critical Findings Summary still lists every Critical and High finding");
    expect(screen.queryByRole("checkbox", { name: "Include High-Risk Sources" })).toBeNull();
  });
});
