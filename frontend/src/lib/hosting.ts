import type { HostVirtualization, Virtualization } from "@/types";

export const NOT_DETERMINED = "Not Determined";

/** The Console's own record from the per-host virtualization discovery: matched by Console host id, else the single host whose role is Console. */
export function consoleHost(v: Virtualization | undefined, consoleId?: string | number | null): HostVirtualization | null {
  const hosts = v?.hosts ?? [];
  if (consoleId != null) {
    const byId = hosts.find((h) => h.host_id != null && String(h.host_id) === String(consoleId));
    if (byId) return byId;
  }
  const consoles = hosts.filter((h) => h.role === "Console");
  return consoles.length === 1 ? consoles[0] : null;
}

/** Evidence-based hosting platform of the Console only. Never inherits another host's result and never guesses:
 *  Physical Hardware / VMware ESXi / KVM / Microsoft Hyper-V / Virtual Machine (Hypervisor Unknown) / Not Determined. */
export function consoleHosting(v: Virtualization | undefined, consoleId?: string | number | null): string {
  const h = consoleHost(v, consoleId);
  if (!h || h.validation === "Conflicting Evidence") return NOT_DETERMINED;
  if (h.platform === "Physical Appliance") return "Physical Hardware";
  if (h.platform === "Virtual Machine") {
    if (!h.hypervisor || h.hypervisor === "Unable to Determine" || h.hypervisor === "Not Applicable") return "Virtual Machine (Hypervisor Unknown)";
    return h.hypervisor === "VMware" ? "VMware ESXi" : h.hypervisor;
  }
  return NOT_DETERMINED;
}
