import type { AppRecoItem, AppRecoStatus } from "@/types";

export const RECO_FILTERS: { key: string; label: string; match: (i: AppRecoItem) => boolean }[] = [
  { key: "all", label: "All", match: () => true },
  { key: "attention", label: "Needs Attention", match: (i) => i.status === "Installed - Needs Attention" },
  { key: "recommended", label: "Recommended", match: (i) => i.status === "Recommended" },
  { key: "optional", label: "Optional", match: (i) => i.status === "Optional" },
  { key: "review", label: "Compatibility Review", match: (i) => i.status === "Compatibility Review Required" },
  { key: "installed", label: "Already Installed", match: (i) => i.status === "Already Installed" },
  { key: "na", label: "Not Applicable / Unknown", match: (i) => i.status === "Not Applicable" || i.status === "Installation Status Unknown" },
  { key: "apps", label: "Applications", match: (i) => i.type === "Application" },
  { key: "content", label: "Content", match: (i) => i.type !== "Application" },
];

export const STATUS_TONE: Record<AppRecoStatus, string> = {
  "Already Installed": "ok", "Installed - Needs Attention": "critical", Recommended: "primary", Optional: "neutral",
  "Not Applicable": "neutral", "Compatibility Review Required": "medium", "Installation Status Unknown": "info",
};
export const PRIORITY_TONE: Record<string, string> = { High: "high", Medium: "medium", Low: "low" };

export function searchReco(items: AppRecoItem[], q: string): AppRecoItem[] {
  const t = q.trim().toLowerCase();
  if (!t) return items;
  return items.filter((i) => [i.name, i.type, i.status, i.priority, i.business_benefit, i.observation, i.installed_version ?? "", ...i.qualifiers, ...i.detected.map((d) => d.label)].join(" ").toLowerCase().includes(t));
}
