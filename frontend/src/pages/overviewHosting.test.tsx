import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { consoleHosting } from "@/lib/hosting";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import type { HostVirtualization, Overview as OverviewData, Virtualization } from "@/types";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const host = (id: string, role: string, platform: string, hypervisor: string, validation: HostVirtualization["validation"] = "Confirmed"): HostVirtualization => ({
  hostname: `h${id}`, ip: `10.0.0.${id}`, role, host_id: id, platform, hypervisor, validation, reason: null, note: null, conflicts: [], source: "x", method: "m", record: "r", evidence: [],
});
const virt = (...hosts: HostVirtualization[]): Virtualization => ({ hosts, unassigned: [], summary: { platform: "", hypervisor: "", validation: "Confirmed", hosts_total: hosts.length, hosts_determined: 0, mixed: false, distinct: [], source: null, record: null, reason: null, conflicts: [] } });
const PHYS = ["Physical Appliance", "Not Applicable"] as const;
const UNK = ["Unable to Determine", "Unable to Determine"] as const;

describe("Console hosting platform is evidence-based and host-specific", () => {
  it("physical Console with confirmed hardware evidence", () => expect(consoleHosting(virt(host("1", "Console", ...PHYS)), "1")).toBe("Physical Hardware"));
  it("VMware virtual Console", () => expect(consoleHosting(virt(host("1", "Console", "Virtual Machine", "VMware ESXi")), "1")).toBe("VMware ESXi"));
  it("a VMware guest reported only as 'VMware' reads VMware ESXi", () => expect(consoleHosting(virt(host("1", "Console", "Virtual Machine", "VMware")), "1")).toBe("VMware ESXi"));
  it("KVM virtual Console", () => expect(consoleHosting(virt(host("1", "Console", "Virtual Machine", "KVM")), "1")).toBe("KVM"));
  it("Hyper-V virtual Console", () => expect(consoleHosting(virt(host("1", "Console", "Virtual Machine", "Microsoft Hyper-V")), "1")).toBe("Microsoft Hyper-V"));
  it("virtual Console with unknown hypervisor", () => expect(consoleHosting(virt(host("1", "Console", "Virtual Machine", "Unable to Determine", "Insufficient Evidence")), "1")).toBe("Virtual Machine (Hypervisor Unknown)"));
  it("insufficient hardware information is Not Determined, never physical", () => expect(consoleHosting(virt(host("1", "Console", ...UNK, "Insufficient Evidence")), "1")).toBe("Not Determined"));
  it("conflicting evidence is Not Determined", () => expect(consoleHosting(virt(host("1", "Console", "Virtual Machine", "Unable to Determine", "Conflicting Evidence")), "1")).toBe("Not Determined"));
  it("no virtualization data at all is Not Determined", () => { expect(consoleHosting(undefined, "1")).toBe("Not Determined"); expect(consoleHosting(virt(), "1")).toBe("Not Determined"); });

  it("distributed deployment: the Console never takes a Managed Host's classification (physical Console, virtual managed hosts)", () => {
    const v = virt(host("2", "Event Processor", "Virtual Machine", "VMware ESXi"), host("1", "Console", ...PHYS), host("3", "Data Node", "Virtual Machine", "KVM"));
    expect(consoleHosting(v, "1")).toBe("Physical Hardware");
  });
  it("distributed deployment: a virtual Console is not labelled physical because a managed host is", () => {
    const v = virt(host("1", "Console", "Virtual Machine", "KVM"), host("2", "Event Processor", ...PHYS));
    expect(consoleHosting(v, "1")).toBe("KVM");
  });
  it("consolidated get_logs with missing Console evidence stays Not Determined even when managed hosts are known", () => {
    const v = virt(host("1", "Console", ...UNK, "Insufficient Evidence"), host("2", "Event Processor", ...PHYS), host("3", "Data Node", "Virtual Machine", "VMware ESXi"));
    expect(consoleHosting(v, "1")).toBe("Not Determined");
  });
  it("finds the Console by role when no Console id is available, and refuses to guess when two hosts claim the role", () => {
    expect(consoleHosting(virt(host("1", "Console", ...PHYS), host("2", "Event Processor", "Virtual Machine", "KVM")), null)).toBe("Physical Hardware");
    expect(consoleHosting(virt(host("1", "Console", ...PHYS), host("2", "Console", "Virtual Machine", "KVM")), null)).toBe("Not Determined");
  });
});

describe("Overview GUI", () => {
  const withVirt = (v: Virtualization | undefined) => {
    const ov = fx.overview as unknown as OverviewData;
    return { ...ov, environment: { ...ov.environment, validation: { ...ov.environment.validation!, hosts: { ...ov.environment.validation!.hosts, console_id: "1" }, virtualization: v } } };
  };

  it("Environment Information shows the Console's classification, with no status badge or percentage", async () => {
    mockApi({ [`GET /api/assessments/${AID}/overview`]: withVirt(virt(host("1", "Console", ...PHYS), host("2", "Event Processor", "Virtual Machine", "KVM"))) });
    renderApp(`/assessments/${AID}/overview`);
    const row = await screen.findByTestId("env-Hypervisor");
    expect(row).toHaveTextContent("Physical Hardware");
    expect(row).not.toHaveTextContent(/Confirmed|Evidence|%/);
  });

  it("an assessment without host evidence reads Not Determined", async () => {
    mockApi({ [`GET /api/assessments/${AID}/overview`]: withVirt(undefined) });
    renderApp(`/assessments/${AID}/overview`);
    expect(await screen.findByTestId("env-Hypervisor")).toHaveTextContent("Not Determined");
  });

  it("Appliance Information has exactly Hostname, IP, Role, CPU, RAM, Disk, Managed host ID and Status - no Platform or Hypervisor", async () => {
    mockApi(); renderApp(`/assessments/${AID}/overview`);
    const table = await screen.findByTestId("appliance-table");
    const heads = within(table).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads).toEqual(["Hostname", "IP address", "Role", "CPU", "RAM", "Disk", "Managed host ID", "Status"]);
    for (const tr of within(table).getAllByRole("row").slice(1)) expect(within(tr).getAllByRole("cell")).toHaveLength(8);
  });
});
