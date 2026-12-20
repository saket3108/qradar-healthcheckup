import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LicenseGauge, capacityOf, meterOk } from "@/components/license";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import type { LicMetric, Overview as OverviewData } from "@/types";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const usage = (status: "validated" | "not_available" | "exceeds_licence", extra: Partial<NonNullable<LicMetric["usage"]>> = {}): LicMetric["usage"] => ({
  status, reason: status === "validated" ? null : "No current usage value was found in the bundle", meter: status === "validated", source: "pipeline_performance_ecs_ep.csv", basis: "60sEventRate",
  scope: null, text: status === "validated" ? null : "Usage Data Not Available", peak_text: null, current_text: null, ...extra,
});
const m = (o: Partial<LicMetric>): LicMetric => ({ name: "EPS", unit: "events/s", licensed: 10000, allocated: 10000, capacity: 10000, current: 7500, average: 7000, peak: 8000, consumption_pct: 75, peak_pct: 80, trend: null, forecast: [], risk: "medium", series: [], days_to_limit: null, usage: usage("validated"), ...o }) as LicMetric;

describe("licence meters follow the validation rules", () => {
  it("valid EPS data populates the meter: 75% and 7,500 / 10,000 EPS", () => {
    render(<LicenseGauge m={m({})} />);
    expect(screen.getByText("75%")).toBeInTheDocument();
    expect(screen.getByText("7,500 / 10,000 EPS allocated")).toBeInTheDocument();
    expect(meterOk(m({}))).toBe(true);
  });

  it("never shows the entitlement as the allocation", () => {
    const x = m({ licensed: 6000, allocated: null, capacity: null, consumption_pct: null, peak_pct: null, usage: usage("not_available") });
    expect(capacityOf(x)).toBeNull();
    expect(meterOk(x)).toBe(false);
    render(<LicenseGauge m={x} />);
    expect(screen.queryByText(/6,000/)).toBeNull();
    expect(screen.getByText(/Allocation not available/)).toBeInTheDocument();
  });

  it("missing EPS usage shows 'Usage Data Not Available' with no gauge values", () => {
    render(<LicenseGauge m={m({ current: null, average: null, peak: null, consumption_pct: null, peak_pct: null, risk: "unknown", usage: usage("not_available") })} />);
    expect(screen.getAllByText("Usage Data Not Available").length).toBeGreaterThan(0);
    expect(screen.queryByText("—")).toBeNull();
    expect(screen.queryByText(/%/)).toBeNull();
    expect(screen.queryByText(/ of /)).toBeNull();
  });

  it("usage above the licensed value is not drawn as a meter", () => {
    const bad = m({ current: 12000, consumption_pct: 120, usage: usage("exceeds_licence", { reason: "Measured usage is higher than the licensed value" }) });
    render(<LicenseGauge m={bad} />);
    expect(meterOk(bad)).toBe(false);
    expect(screen.getAllByText(/exceeds the licensed value/i).length).toBeGreaterThan(0);
    expect(screen.queryByText("120.0%")).toBeNull();
  });
});

describe("Overview data validation", () => {
  it("shows a Console COUNT of 1 (not the console hostname) and the host validation result", async () => {
    mockApi(); renderApp(`/assessments/${AID}/overview`);
    const row = await screen.findByTestId("env-Console count");
    expect(within(row).getByText("1")).toBeInTheDocument();
    expect(screen.getByTestId("env-Managed hosts")).toHaveTextContent("5");
    const hv = screen.getByTestId("host-validation");
    expect(hv).toHaveTextContent("Validation PASS");
    expect(hv).toHaveTextContent("Detected Hosts = 6, Console = 1, App Host = 1, Managed Hosts = 5");
  });

  it("an unvalidated fix pack reads 'Unable To Validate', never a dash", async () => {
    mockApi(); renderApp(`/assessments/${AID}/overview`);
    const row = await screen.findByTestId("env-Fix pack");
    expect(row).toHaveTextContent("Unable To Validate");
    expect(row.title).toContain("Reason:");
  });

  it("renders the validation audit panel with a tick or cross per field", async () => {
    mockApi(); renderApp(`/assessments/${AID}/overview`);
    expect(await screen.findByText("Overview Data Validation")).toBeInTheDocument();
    for (const k of ["version", "console_count", "managed_hosts", "eps_license", "fpm_license", "install_type", "platform"]) expect(screen.getByTestId(`audit-${k}`)).toBeInTheDocument();
    expect(within(screen.getByTestId("audit-platform")).getByLabelText("validated")).toBeInTheDocument();
  });

  it("the FPM meter in the fixture has no usage data and says so", async () => {
    mockApi(); renderApp(`/assessments/${AID}/overview`);
    await screen.findByText("License information");
    expect(screen.getAllByText("Usage Data Not Available").length).toBeGreaterThan(0);
    const ov = fx.overview as unknown as OverviewData;
    expect(ov.licensing.fpm.current).toBeNull();
  });

  it("Virtualization Technology and Hardware Type are separate from Hypervisor; a missing value reads 'Not Available in Bundle', never Disabled", async () => {
    mockApi(); renderApp(`/assessments/${AID}/overview`);
    expect(await screen.findByTestId("env-Virtualization Technology")).toHaveTextContent("Not Available in Bundle");
    expect(screen.getByTestId("env-Hardware Type")).toHaveTextContent("Not Available in Bundle");
    expect(screen.getByTestId("env-Virtualization Technology")).not.toHaveTextContent(/disabled/i);
  });

  it("shows the validated VT-x / AMD-V and hardware class values with their evidence, without touching Platform or Hypervisor", async () => {
    const ov = fx.overview as unknown as OverviewData;
    const fld = (key: string, label: string, display: string, section: string) => ({ key, label, value: display, display, source: "log_qradar_info.20261211.txt", record: display, confidence: 0.95, status: "validated", reason: null, detail: { section } });
    const env = { ...ov.environment, validation: { ...ov.environment.validation!, fields: { ...ov.environment.validation!.fields,
      virtualization_technology: fld("virtualization_technology", "Virtualization Technology", "VT-x", "LSCPU"), hardware_class: fld("hardware_class", "Hardware Type", "xx29", "HARDWARE CLASS") } } };
    mockApi({ [`GET /api/assessments/${AID}/overview`]: { ...ov, environment: env } }); renderApp(`/assessments/${AID}/overview`);
    expect(await screen.findByTestId("env-Virtualization Technology")).toHaveTextContent("VT-x");
    expect(screen.getByTestId("env-Hardware Type")).toHaveTextContent("xx29");
    expect(screen.getByTestId("env-Hardware Type").title).toContain("Section: HARDWARE CLASS");
    expect(screen.getByTestId("env-Hypervisor")).not.toHaveTextContent("VT-x");
    expect(screen.getByTestId("env-Platform")).not.toHaveTextContent("VT-x");
  });
});
