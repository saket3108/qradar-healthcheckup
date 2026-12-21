import type { HostDataEntry, HostDataStatus } from "@/types";

/** Indicator metadata for the Licensing host selector.  Colour is never the only cue: every state also has a text label. */
export const HOST_STATUS: Record<HostDataStatus, { label: string; short: string; color: string; legend: string }> = {
  COMPLETE: { label: "get_logs uploaded, EPS history available", short: "EPS history", color: "#24a148", legend: "Green: EPS history available" },
  PARTIAL: { label: "get_logs uploaded, EPS history unavailable", short: "No EPS history", color: "#f1c21b", legend: "Amber: Host logs uploaded; EPS history unavailable" },
  DEPLOYMENT_ONLY: { label: "Discovered from deployment, get_logs not uploaded", short: "Not uploaded", color: "#8d8d8d", legend: "Gray: Host logs not uploaded" },
  UNKNOWN: { label: "Package association uncertain", short: "Uncertain", color: "#4589ff", legend: "Blue ring: Package association uncertain" },
};
export const HOST_ORDER: HostDataStatus[] = ["COMPLETE", "PARTIAL", "DEPLOYMENT_ONLY", "UNKNOWN"];

export const hostTitle = (h: HostDataEntry) => `${h.hostname ?? h.ip ?? h.host_id}`;

/** Search by host name / IP (case-insensitive substring) and filter by host type.  Selection is by the stable ``host_id``; nothing is de-duplicated by name. */
export function filterHosts(hosts: HostDataEntry[], query: string, type: string): HostDataEntry[] {
  const q = query.trim().toLowerCase();
  return hosts.filter((h) => (type === "all" || h.host_type === type) && (!q || [h.hostname, h.ip].some((v) => (v ?? "").toLowerCase().includes(q))));
}

export const hostTypes = (hosts: HostDataEntry[]) => [...new Set(hosts.map((h) => h.host_type))].sort();
