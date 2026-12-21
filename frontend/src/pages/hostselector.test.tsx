import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";
import { HostLegend, HostSelector } from "@/components/HostSelector";
import { filterHosts, hostTypes } from "@/lib/hostData";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import type { EpsHistory, HostData, HostDataEntry, HostDataStatus } from "@/types";

const IND: Record<HostDataStatus, HostDataEntry["indicator"]> = { COMPLETE: "green", PARTIAL: "amber", DEPLOYMENT_ONLY: "gray", UNKNOWN: "unknown" };
function host(id: string, name: string | null, type: string, status: HostDataStatus, over: Partial<HostDataEntry> = {}): HostDataEntry {
  const up = status === "COMPLETE" || status === "PARTIAL" ? true : status === "UNKNOWN" ? null : false;
  return {
    host_id: id, hostname: name, ip: `10.0.0.${id}`, host_type: type, role: type === "Console" ? "Console" : type === "Event Processor" ? "EP" : "EC", get_logs_uploaded: up, eps_history_available: status === "COMPLETE",
    eps_view_key: status === "COMPLETE" ? name : null, license_data_available: true, allocated_eps: 1000, allocated_fpm: 0, data_status: status, indicator: IND[status],
    reason: status === "DEPLOYMENT_ONLY" ? "Host-specific get_logs were not uploaded for this assessment." : status === "PARTIAL" ? "This host's get_logs were uploaded but contain no usable pipeline EPS history." : status === "UNKNOWN" ? "1 uploaded package(s) could not be attributed to a single managed host, so this host's package cannot be ruled out." : null,
    package: up ? { validated_by: "managed host id", sources: ["logs"] } : null, ...over,
  };
}
const HOSTS = [host("53", "Console01", "Console", "COMPLETE"), host("54", "EP01", "Event Processor", "COMPLETE"), host("55", "EP02", "Event Processor", "PARTIAL"), host("56", "EP03", "Event Processor", "DEPLOYMENT_ONLY"), host("57", "EC01", "Event Collector", "DEPLOYMENT_ONLY")];

function Harness({ hosts = HOSTS, start = "53" }: { hosts?: HostDataEntry[]; start?: string }) {
  const [v, setV] = useState(start);
  return <><HostSelector hosts={hosts} value={v} onChange={setV} /><HostLegend hosts={hosts} /><output data-testid="picked">{v}</output></>;
}
const opts = () => within(screen.getByTestId("host-listbox")).getAllByRole("option");
const openList = () => fireEvent.click(screen.getByRole("button", { name: /Select Managed Host/ }));

describe("host filter helpers", () => {
  it("searches by hostname and IP, filters by type, keeps same-named hosts apart", () => {
    const hs = [...HOSTS, host("60", "ep01", "Event Processor", "PARTIAL")];
    expect(filterHosts(hs, "ep0", "all").map((h) => h.host_id)).toEqual(["54", "55", "56", "60"]);
    expect(filterHosts(hs, "10.0.0.57", "all").map((h) => h.hostname)).toEqual(["EC01"]);
    expect(filterHosts(hs, "", "Event Collector").map((h) => h.host_id)).toEqual(["57"]);
    expect(filterHosts(hs, "zzz", "all")).toEqual([]);
    expect(hostTypes(hs)).toEqual(["Console", "Event Collector", "Event Processor"]);
    expect(filterHosts([host("1", null, "Event Processor", "DEPLOYMENT_ONLY")], "10.0.0.1", "all")).toHaveLength(1);       // host without a name is still findable by IP
  });
});

describe("HostSelector", () => {
  it("shows a coloured dot plus a text label for every host, and the legend with text labels", () => {
    render(<Harness />);
    openList();
    expect(opts()).toHaveLength(5);
    const dots = (n: string) => within(screen.getByTestId(`host-option-${n}`)).getByText("", { selector: "[data-status]" }).getAttribute("data-status");
    expect([dots("53"), dots("55"), dots("56")]).toEqual(["COMPLETE", "PARTIAL", "DEPLOYMENT_ONLY"]);
    expect(screen.getByTestId("host-option-54")).toHaveTextContent("EP01 — Event Processor");
    expect(screen.getByTestId("host-option-54")).toHaveTextContent("EPS history");
    expect(screen.getByTestId("host-option-55")).toHaveTextContent("No EPS history");
    expect(screen.getByTestId("host-option-56")).toHaveTextContent("Not uploaded");
    expect(within(screen.getByTestId("host-option-55")).getByTitle(/get_logs uploaded, EPS history unavailable/)).toBeInTheDocument();
    const lg = screen.getByTestId("host-legend");
    expect(lg).toHaveTextContent("Green: EPS history available");
    expect(lg).toHaveTextContent("Amber: Host logs uploaded; EPS history unavailable");
    expect(lg).toHaveTextContent("Gray: Host logs not uploaded");
    expect(lg).not.toHaveTextContent("Blue ring");                         // only when a host really is uncertain
  });

  it("adds the uncertain state to the legend only when it occurs", () => {
    render(<HostLegend hosts={[host("1", "A", "Event Processor", "UNKNOWN")]} />);
    expect(screen.getByTestId("host-legend")).toHaveTextContent("Package association uncertain");
  });

  it("searches by hostname and IP address and reports the match count", () => {
    render(<Harness />);
    openList();
    fireEvent.change(screen.getByRole("combobox", { name: /Search hosts/ }), { target: { value: "ep0" } });
    expect(opts().map((o) => o.id.split("-opt-")[1])).toEqual(["54", "55", "56"]);
    expect(screen.getByText("3 of 5 managed hosts")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: /Search hosts/ }), { target: { value: "10.0.0.57" } });
    expect(opts()).toHaveLength(1);
    fireEvent.change(screen.getByRole("combobox", { name: /Search hosts/ }), { target: { value: "nothing" } });
    expect(screen.getByText("No managed host matches the search.")).toBeInTheDocument();
  });

  it("filters by host type", () => {
    render(<Harness />);
    openList();
    fireEvent.change(screen.getByRole("combobox", { name: "Filter by host type" }), { target: { value: "Event Processor" } });
    expect(opts()).toHaveLength(3);
  });

  it("is keyboard operable: arrows, Home/End, Enter selects, Escape closes and returns focus", () => {
    render(<Harness />);
    const trigger = screen.getByRole("button", { name: /Select Managed Host/ });
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const input = screen.getByRole("combobox", { name: /Search hosts/ });
    expect(input).toHaveAttribute("aria-activedescendant", expect.stringMatching(/opt-53$/));
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input.getAttribute("aria-activedescendant")).toMatch(/opt-55$/);
    fireEvent.keyDown(input, { key: "End" });
    expect(input.getAttribute("aria-activedescendant")).toMatch(/opt-57$/);
    fireEvent.keyDown(input, { key: "Home" });
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(input.getAttribute("aria-activedescendant")).toMatch(/opt-53$/);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByTestId("picked")).toHaveTextContent("54");
    expect(screen.queryByTestId("host-listbox")).toBeNull();
    openList();
    fireEvent.keyDown(screen.getByRole("combobox", { name: /Search hosts/ }), { key: "Escape" });
    expect(screen.queryByTestId("host-listbox")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("highlights the selected host, selects by stable id on click and clears the search", () => {
    render(<Harness />);
    openList();
    expect(screen.getByTestId("host-option-53")).toHaveAttribute("aria-selected", "true");
    fireEvent.change(screen.getByRole("combobox", { name: /Search hosts/ }), { target: { value: "ec01" } });
    fireEvent.click(screen.getByTestId("host-option-57"));
    expect(screen.getByTestId("picked")).toHaveTextContent("57");
    expect(screen.getByRole("button", { name: /Select Managed Host/ })).toHaveTextContent("EC01");
    openList();
    expect(opts()).toHaveLength(5);
    expect(screen.getByTestId("host-option-57")).toHaveAttribute("aria-selected", "true");
  });

  it("does not create duplicate entries for hosts sharing a name; they are told apart by IP / id", () => {
    const dup = [host("60", "ep", "Event Processor", "UNKNOWN"), host("61", "ep", "Event Processor", "UNKNOWN")];
    render(<Harness hosts={dup} start="60" />);
    openList();
    expect(opts()).toHaveLength(2);
    expect(screen.getByTestId("host-option-60")).toHaveTextContent("id 60");
    expect(screen.getByTestId("host-option-61")).toHaveTextContent("id 61");
  });

  it("copes with ~80 hosts: scrollable list, search narrows it", () => {
    const many = Array.from({ length: 80 }, (_, i) => host(String(100 + i), `host${i}`, i % 3 ? "Event Processor" : "Event Collector", i % 4 ? "DEPLOYMENT_ONLY" : "PARTIAL"));
    render(<Harness hosts={many} start="100" />);
    openList();
    expect(opts()).toHaveLength(80);
    expect(screen.getByTestId("host-listbox").className).toMatch(/max-h-72.*overflow-y-auto/);
    fireEvent.change(screen.getByRole("combobox", { name: /Search hosts/ }), { target: { value: "host7" } });
    expect(opts().map((o) => o.textContent)).toHaveLength(11);        // host7, host70..host79
  });

  it("closes when clicking outside", () => {
    render(<Harness />);
    openList();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByTestId("host-listbox")).toBeNull();
  });
});

// ------------------------------------------------------------------------------------------------ Licensing page
const view = (id: string, name: string, role: string, avg: number, thr: number) => ({
  ...fx.licensing.eps_history.views[0], key: name, host: name, host_id: id, role, average: avg, current: avg + 1, threshold: { ...fx.licensing.eps_history.views[0].threshold, value: thr },
  assessment: { ...fx.licensing.eps_history.views[0].assessment, average_pct: (avg / thr) * 100, peak_pct: 40 },
});
const eps = (...v: ReturnType<typeof view>[]): EpsHistory => ({ ...(fx.licensing.eps_history as unknown as EpsHistory), views: v as never, default: v[0].key });
const NO_EPS: EpsHistory = { available: false, views: [], default: null, notes: [], unavailable: "none", licensed: null };
const hostData = (hosts: HostDataEntry[]): HostData => ({
  revision: 1, hosts, packages: [], unassigned_packages: 0,
  summary: { total: hosts.length, complete: hosts.filter((h) => h.data_status === "COMPLETE").length, partial: hosts.filter((h) => h.data_status === "PARTIAL").length, deployment_only: hosts.filter((h) => h.data_status === "DEPLOYMENT_ONLY").length, unknown: hosts.filter((h) => h.data_status === "UNKNOWN").length },
});
/** The per-host licensing the server sends (licensing.hosts) for the same hosts, so the selector and the licence cards describe the same set. */
function licHosts(hs: HostDataEntry[], hist: Record<string, boolean>) {
  const m = (a: number | null) => ({ ...fx.licensing.licensing.eps, allocated: a, capacity: a, licensed: a, series: [], forecast: [], risk: a ? "low" : "unknown" });
  const h = (e: HostDataEntry) => ({
    host_id: e.host_id, hostname: e.hostname, ip: e.ip, role: e.role, role_label: e.host_type, serverhost_ids: [],
    allocation: { eps: e.allocated_eps, fpm: e.allocated_fpm, status: e.allocated_eps != null ? "validated" : "not_available", source: null, pool_record_ids: [], calculated_at: null },
    entitlement: { eps: e.allocated_eps, fpm: e.allocated_fpm, records: [], expiry: null, perpetual: true, types: ["Appliance"], status: "Deployed" },
    usage: { eps: { current: null, peak: null, current_pct: null, peak_pct: null }, fpm: { current: null, peak: null, current_pct: null, peak_pct: null }, basis: "" },
    eps: m(e.allocated_eps), fpm: m(e.allocated_fpm), eps_history: hist[e.host_id] ? { available: true } : { available: false, reason: "No pipeline files of this host" },
    risk: "low", coverage: { licence_data: "available", allocation: "validated", eps_history: hist[e.host_id] ? "available" : "not_available" }, notes: [], license_status: "Deployed", license_type: "Appliance", expiry: null, perpetual: true,
  });
  return { hosts: hs.map(h), default: hs[0].host_id, skipped: [], excluded_hosts: [], unresolved_hosts: [], deployment: { hosts: hs.length, hosts_with_allocation: hs.length, allocated_eps: 1, allocated_fpm: 1, worst_risk: "low", label: "Sum." }, policy: "Per host." };
}
const withHosts = (hosts: HostDataEntry[], eh: EpsHistory, hd: HostData | undefined = hostData(hosts)) => {
  const lic = JSON.parse(JSON.stringify(fx.licensing.licensing));
  lic.hosts = licHosts(hosts, Object.fromEntries(hosts.map((x) => [x.host_id, x.eps_history_available === true])));
  mockApi({ [`GET /api/assessments/${AID}/licensing`]: { licensing: lic, eps_history: eh, host_data: hd } });
};

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("Licensing host selector", () => {
  it("shows the availability dot, legend and summary, and each host's own graph and allocation after a selection", async () => {
    const hs = [host("53", "Console01", "Console", "COMPLETE", { allocated_eps: 500, allocated_fpm: 200000 }), host("54", "EP01", "Event Processor", "COMPLETE", { allocated_eps: 2500 }), host("55", "EP02", "Event Processor", "PARTIAL")];
    withHosts(hs, eps(view("53", "Console01", "Console", 125, 500), view("54", "EP01", "EP", 900, 2500)));
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByTestId("host-availability")).toBeInTheDocument();
    expect(screen.getByTestId("host-summary")).toHaveTextContent("3 active managed hosts: 2 with EPS history, 1 with logs but no EPS history, 0 without uploaded logs.");
    expect(await screen.findByTestId("overall-average-eps")).toHaveTextContent("125 EPS");
    expect(screen.getByTestId("host-detail")).toHaveTextContent("Uploaded");
    openList();
    fireEvent.click(screen.getByTestId("host-option-54"));
    await waitFor(() => expect(screen.getByTestId("overall-average-eps")).toHaveTextContent("900 EPS"));
    expect(screen.getByTestId("lic-host-cards")).toHaveTextContent("2,500");
    expect(screen.getByText("EPS Utilization vs License Threshold").closest("section")).toHaveTextContent("EP01");
  });

  it("amber host: licence allocation stays visible, EPS history is Not Available, never another host's graph", async () => {
    const hs = [host("53", "Console01", "Console", "COMPLETE"), host("55", "EP02", "Event Processor", "PARTIAL", { allocated_eps: 1500, allocated_fpm: 10 })];
    withHosts(hs, eps(view("53", "Console01", "Console", 125, 500)));
    renderApp(`/assessments/${AID}/licensing`);
    await screen.findByTestId("host-availability");
    openList();
    fireEvent.click(screen.getByTestId("host-option-55"));
    const un = await screen.findByTestId("eps-history-unavailable");
    expect(un).toHaveTextContent("EPS history: Not Available");
    expect(un).toHaveTextContent("get_logs were uploaded but contain no usable pipeline EPS history");
    expect(screen.getByTestId("lic-host-cards")).toHaveTextContent("1,500");
    expect(screen.getByTestId("host-detail")).toHaveTextContent("Uploaded");
    expect(screen.queryByTestId("overall-average-eps")).toBeNull();
  });

  it("gray host: says that host get_logs were not uploaded and still shows the licence allocation", async () => {
    const hs = [host("53", "Console01", "Console", "COMPLETE"), host("56", "EP03", "Event Processor", "DEPLOYMENT_ONLY", { allocated_eps: 750 })];
    withHosts(hs, eps(view("53", "Console01", "Console", 125, 500)));
    renderApp(`/assessments/${AID}/licensing`);
    await screen.findByTestId("host-availability");
    openList();
    fireEvent.click(screen.getByTestId("host-option-56"));
    const un = await screen.findByTestId("eps-history-unavailable");
    expect(un).toHaveTextContent("Host-specific get_logs were not uploaded for this assessment.");
    expect(screen.getByTestId("lic-host-cards")).toHaveTextContent("750");
    expect(screen.getByTestId("host-detail")).toHaveTextContent("Not uploaded");
    expect(screen.queryByTestId("overall-average-eps")).toBeNull();
  });

  it("an uncertain host is never called 'not uploaded'", async () => {
    const hs = [host("53", "Console01", "Console", "COMPLETE"), host("58", "EP09", "Event Processor", "UNKNOWN", { license_data_available: false, allocated_eps: null, allocated_fpm: null })];
    withHosts(hs, eps(view("53", "Console01", "Console", 125, 500)));
    renderApp(`/assessments/${AID}/licensing`);
    await screen.findByTestId("host-availability");
    openList();
    fireEvent.click(screen.getByTestId("host-option-58"));
    const d = await screen.findByTestId("host-detail");
    expect(d).toHaveTextContent("Uncertain");
    expect(d).not.toHaveTextContent("Not uploaded");
    expect(screen.getByTestId("eps-history-unavailable")).toHaveTextContent("could not be attributed");
    expect(screen.getByTestId("eps-history-unavailable")).not.toHaveTextContent("were not uploaded");
  });

  it("falls back to the plain host list when the API sends no host data (older server)", async () => {
    const hs = [host("53", "Console01", "Console", "COMPLETE")];
    withHosts(hs, eps(view("53", "Console01", "Console", 125, 500)), undefined);
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: { licensing: { ...JSON.parse(JSON.stringify(fx.licensing.licensing)), hosts: licHosts(hs, { "53": true }) }, eps_history: eps(view("53", "Console01", "Console", 125, 500)) } });
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByRole("combobox", { name: "Managed host" })).toBeInTheDocument();
    expect(screen.queryByTestId("host-availability")).toBeNull();
  });

  it("when no host has EPS history every host is still listed and shows Not Available", async () => {
    const hs = [host("53", "Console01", "Console", "PARTIAL"), host("56", "EP03", "Event Processor", "DEPLOYMENT_ONLY")];
    withHosts(hs, NO_EPS);
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByTestId("eps-history-unavailable")).toHaveTextContent("EPS history: Not Available");
    expect(screen.getByRole("button", { name: /Select Managed Host/ })).toHaveTextContent("Console01");
  });

  it("recovers from a stale ?host= selection after reprocessing by falling back to the default host", async () => {
    withHosts([host("53", "Console01", "Console", "COMPLETE")], eps(view("53", "Console01", "Console", 125, 500)));
    renderApp(`/assessments/${AID}/licensing?host=999`);
    expect(await screen.findByTestId("overall-average-eps")).toHaveTextContent("125 EPS");
    expect(screen.getByRole("button", { name: /Select Managed Host/ })).toHaveTextContent("Console01");
  });
});
