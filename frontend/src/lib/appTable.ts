import type { AppItem } from "@/types";

export type SortKey = "health" | "name" | "app_id" | "version" | "status" | "host" | "memory";
export type SortDir = "asc" | "desc";
export type AppFilter = "all" | "issues" | "running" | "stopped" | "error" | "degraded";

export const FILTERS: { key: AppFilter; label: string }[] = [
  { key: "all", label: "All" }, { key: "issues", label: "With issues" }, { key: "running", label: "Running" },
  { key: "degraded", label: "Task pending" }, { key: "stopped", label: "Stopped" }, { key: "error", label: "Error" },
];

const norm = (s: string | null | undefined) => (s ?? "").toLowerCase();
/** "completed" is how the App Framework reports a finished task on a running app, so it counts as running. */
export const statusKey = (a: Pick<AppItem, "status">): "running" | "stopped" | "error" | "degraded" | "unknown" => {
  const s = norm(a.status);
  if (s === "running" || s === "completed") return "running";
  if (s === "stopped" || s === "exited") return "stopped";
  if (s === "error" || s === "failed" || s === "crashed") return "error";
  if (s === "degraded" || s === "installing" || s === "unhealthy") return "degraded";
  return "unknown";
};
export const STATUS_LABEL: Record<string, string> = { running: "Running", stopped: "Stopped", error: "Error", degraded: "Task pending", unknown: "Unknown" };

// worst first, so an ascending status sort puts the applications that need attention at the top
const STATUS_RANK: Record<string, number> = { error: 0, stopped: 1, degraded: 2, unknown: 3, running: 4 };
const HEALTH_RANK: Record<string, number> = { critical: 0, error: 0, high: 0, warning: 1, healthy: 2 };

/** Numeric, segment-wise version compare ("6.0.0.115154321" > "6.0.2" is decided per segment); missing versions sort last. */
export function compareVersions(a: string | null | undefined, b: string | null | undefined): number {
  if (!a && !b) return 0;
  if (!a) return 1;
  if (!b) return -1;
  const pa = a.split(/[.\-+]/), pb = b.split(/[.\-+]/);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i], y = pb[i];
    if (x === undefined) return -1;
    if (y === undefined) return 1;
    const nx = Number(x), ny = Number(y);
    const d = !Number.isNaN(nx) && !Number.isNaN(ny) ? nx - ny : x.localeCompare(y);
    if (d !== 0) return d < 0 ? -1 : 1;
  }
  return 0;
}

export function matchesFilter(a: AppItem, f: AppFilter): boolean {
  if (f === "all") return true;
  if (f === "issues") return a.issues.length > 0;
  return statusKey(a) === f;
}
export const filterCount = (items: AppItem[], f: AppFilter) => items.filter((a) => matchesFilter(a, f)).length;

/** Case-insensitive search across every column a consultant reads: name, App ID, version, host, status and health. */
export function searchApps(items: AppItem[], q: string): AppItem[] {
  const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return items;
  return items.filter((a) => {
    const hay = [a.name, a.app_id, a.version, a.host, a.host_ip, a.status, STATUS_LABEL[statusKey(a)], a.health].map(norm).join(" ");
    return terms.every((t) => hay.includes(t));
  });
}

export function sortApps(items: AppItem[], key: SortKey, dir: SortDir): AppItem[] {
  const sign = dir === "asc" ? 1 : -1;
  const byName = (a: AppItem, b: AppItem) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  const cmp: Record<SortKey, (a: AppItem, b: AppItem) => number> = {
    health: (a, b) => (HEALTH_RANK[norm(a.health)] ?? 3) - (HEALTH_RANK[norm(b.health)] ?? 3),
    name: byName,
    app_id: (a, b) => (Number(a.app_id) || 0) - (Number(b.app_id) || 0) || norm(a.app_id).localeCompare(norm(b.app_id)),
    version: (a, b) => compareVersions(a.version, b.version),
    status: (a, b) => STATUS_RANK[statusKey(a)] - STATUS_RANK[statusKey(b)],
    host: (a, b) => (a.host ? 0 : 1) - (b.host ? 0 : 1) || norm(a.host).localeCompare(norm(b.host)),
    memory: (a, b) => (a.memory_mb ?? -1) - (b.memory_mb ?? -1),
  };
  // a missing value stays at the bottom whichever way the column is sorted
  const missing = (a: AppItem): boolean => (key === "memory" ? a.memory_mb == null : key === "version" ? !a.version : key === "host" ? !a.host : false);
  return [...items].sort((a, b) => (missing(a) !== missing(b) ? (missing(a) ? 1 : -1) : sign * cmp[key](a, b) || byName(a, b)));
}
