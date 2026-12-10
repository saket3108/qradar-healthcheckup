import { describe, expect, it } from "vitest";
import { compareVersions, filterCount, matchesFilter, searchApps, sortApps, statusKey } from "@/lib/appTable";
import type { AppItem } from "@/types";

const mk = (o: Partial<AppItem>): AppItem => ({ id: o.name ?? "x", name: "x", app_id: "1", version: "1.0.0", host: "h1", status: "running", memory: null, memory_mb: 100, last_error: null, issues: [],
  observation: "", impact: "", recommendation: [], priority: "-", best_practice: "", health: "healthy", ...o });
const apps = [
  mk({ name: "Threat Intelligence", app_id: "1401", version: "2.6.0", memory_mb: 800 }),
  mk({ name: "QRadar Pulse", app_id: "1052", version: "2.2.14", memory_mb: 350, host: "h2" }),
  mk({ name: "IBM QRadar Hub", app_id: "1053", version: "3.9.0", memory_mb: 600, health: "warning", status: "degraded" }),
  mk({ name: "Broken", app_id: "1057", version: null, memory_mb: null, host: null, status: "error", health: "critical", issues: [{ code: "A", severity: "high", observation: "e" }] }),
  mk({ name: "ML", app_id: "1102", version: "6.0.0.111170309", memory_mb: 2000 }),
];
const order = (xs: AppItem[]) => xs.map((a) => a.name);

describe("appTable", () => {
  it("compares versions segment-wise and numerically, missing last", () => {
    expect(compareVersions("2.2.14", "2.6.0")).toBe(-1);
    expect(compareVersions("2.10.0", "2.9.0")).toBe(1);
    expect(compareVersions("6.0.0.111170309", "6.0.2")).toBe(-1);
    expect(compareVersions("1.0", "1.0.0")).toBe(-1);
    expect(compareVersions(null, "1.0")).toBe(1);
  });
  it("sorts by every column in both directions and keeps missing values last", () => {
    expect(order(sortApps(apps, "memory", "desc"))).toEqual(["ML", "Threat Intelligence", "IBM QRadar Hub", "QRadar Pulse", "Broken"]);
    expect(order(sortApps(apps, "memory", "asc"))).toEqual(["QRadar Pulse", "IBM QRadar Hub", "Threat Intelligence", "ML", "Broken"]);
    expect(order(sortApps(apps, "version", "asc"))).toEqual(["QRadar Pulse", "Threat Intelligence", "IBM QRadar Hub", "ML", "Broken"]);
    expect(order(sortApps(apps, "version", "desc")).at(-1)).toBe("Broken");
    expect(order(sortApps(apps, "name", "asc"))[0]).toBe("Broken");
    expect(order(sortApps(apps, "app_id", "asc"))).toEqual(["QRadar Pulse", "IBM QRadar Hub", "Broken", "ML", "Threat Intelligence"]);
    expect(order(sortApps(apps, "status", "asc"))[0]).toBe("Broken");                       // error first
    expect(order(sortApps(apps, "health", "asc")).slice(0, 2)).toEqual(["Broken", "IBM QRadar Hub"]);
    expect(order(sortApps(apps, "host", "asc")).at(-1)).toBe("Broken");
  });
  it("does not mutate its input", () => {
    const copy = [...apps]; sortApps(apps, "memory", "desc"); expect(apps).toEqual(copy);
  });
  it("searches name, App ID, version, host and status; all terms must match", () => {
    expect(order(searchApps(apps, "pulse"))).toEqual(["QRadar Pulse"]);
    expect(order(searchApps(apps, "hub"))).toEqual(["IBM QRadar Hub"]);
    expect(order(searchApps(apps, "threat"))).toEqual(["Threat Intelligence"]);
    expect(order(searchApps(apps, "1401"))).toEqual(["Threat Intelligence"]);
    expect(order(searchApps(apps, "3.9"))).toEqual(["IBM QRadar Hub"]);
    expect(order(searchApps(apps, "h2"))).toEqual(["QRadar Pulse"]);
    expect(order(searchApps(apps, "qradar 1052"))).toEqual(["QRadar Pulse"]);
    expect(searchApps(apps, "nomatch")).toEqual([]);
    expect(searchApps(apps, "  ")).toBe(apps);
  });
  it("filters by status and issues, treating 'completed' as running", () => {
    expect(statusKey({ status: "COMPLETED" })).toBe("running");
    expect(order(apps.filter((a) => matchesFilter(a, "error")))).toEqual(["Broken"]);
    expect(order(apps.filter((a) => matchesFilter(a, "degraded")))).toEqual(["IBM QRadar Hub"]);
    expect(filterCount(apps, "running")).toBe(3);
    expect(filterCount(apps, "issues")).toBe(1);
    expect(filterCount(apps, "all")).toBe(5);
  });
});
