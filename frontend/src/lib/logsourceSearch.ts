import type { LogSourceRow } from "@/types";

/** Smart search + filters for the log source table.  Mirrors backend app/analysis/logsources.py (search_sources / FILTERS). */
const FIELDS: (keyof LogSourceRow)[] = ["name", "type", "type_name", "protocol", "protocol_group", "identifier", "sending_ip", "target_host", "status", "host", "severity", "health", "id", "category"];

const has = (s: LogSourceRow, f: string) => s.flags.includes(f);
const isError = (s: LogSourceRow) => s.status === "error" || has(s, "status_error") || has(s, "parsing_error") || /error|fail/i.test(s.issue || "");
const isProblem = (s: LogSourceRow) => s.severity === "critical" || s.severity === "high" || s.severity === "medium";
const KEYWORDS: Record<string, (s: LogSourceRow) => boolean> = {
  error: isError, errors: isError, failed: isError, failing: isError,
  problem: isProblem, problems: isProblem, problematic: isProblem,
  silent: (s) => has(s, "no_events"), noevents: (s) => has(s, "no_events"),
  healthy: (s) => s.health === "healthy", warning: (s) => s.health === "warning", critical: (s) => s.health === "critical", disabled: (s) => s.status === "disabled",
};

export function searchSources(sources: LogSourceRow[], query: string): LogSourceRow[] {
  const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return sources;
  return sources.filter((s) => {
    const blob = FIELDS.map((f) => String(s[f] ?? "")).join(" ").toLowerCase();
    return terms.every((t) => blob.includes(t) || (KEYWORDS[t]?.(s) ?? false));
  });
}

export const FILTERS = [
  { key: "all", label: "All", fn: () => true },
  { key: "healthy", label: "Healthy", fn: (s: LogSourceRow) => s.health === "healthy" },
  { key: "warning", label: "Warning", fn: (s: LogSourceRow) => s.health === "warning" },
  { key: "critical", label: "Critical", fn: (s: LogSourceRow) => s.health === "critical" },
  { key: "disabled", label: "Disabled", fn: (s: LogSourceRow) => s.status === "disabled" },
  { key: "no_events", label: "No Events", fn: (s: LogSourceRow) => has(s, "no_events") },
  { key: "parsing_error", label: "Parsing Error", fn: (s: LogSourceRow) => has(s, "parsing_error") },
  { key: "unknown_status", label: "Unknown Status", fn: (s: LogSourceRow) => s.status === "unknown" },
  { key: "coalescing_enabled", label: "Coalescing Enabled", fn: (s: LogSourceRow) => s.coalescing_status === "Enabled" },
  { key: "no_coalescing", label: "Coalescing Disabled", fn: (s: LogSourceRow) => s.coalescing_status === "Disabled" },
  { key: "coalescing_na", label: "Coalescing Not Available", fn: (s: LogSourceRow) => !s.coalescing_status || s.coalescing_status === "Not Available" },
] as const;
export type FilterKey = (typeof FILTERS)[number]["key"];

export const filterCount = (sources: LogSourceRow[], key: FilterKey) => sources.filter(FILTERS.find((f) => f.key === key)!.fn).length;
export const applyFilter = (sources: LogSourceRow[], key: FilterKey) => sources.filter(FILTERS.find((f) => f.key === key)!.fn);
