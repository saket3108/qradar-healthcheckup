import { Badge } from "@/components/ui/badges";
import type { HostStatus, HostsSummary } from "@/types";

export const HOST_STATUS: Record<HostStatus, { label: string; icon: string; tone: string }> = {
  healthy: { label: "Healthy", icon: "✅", tone: "ok" },
  warning: { label: "Warning", icon: "⚠", tone: "medium" },
  critical: { label: "Critical", icon: "❌", tone: "critical" },
  unknown: { label: "Not assessed", icon: "—", tone: "neutral" },
};

/** ✅ Healthy / ⚠ Warning / ❌ Critical / — Not assessed - used everywhere a managed host status is shown. */
export function HostStatusBadge({ status }: { status: HostStatus }) {
  const s = HOST_STATUS[status] ?? HOST_STATUS.unknown;
  return <Badge tone={s.tone} className="gap-1"><span aria-hidden>{s.icon}</span><span>{s.label}</span></Badge>;
}

/** Dashboard widget: the managed hosts most likely to be the cause of problems, worst first. */
export function TopProblematicHosts({ s }: { s: HostsSummary }) {
  if (!s.top_problematic.length) return <p className="text-sm text-muted-foreground">No managed host is in a warning or critical state.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" aria-label="Top problematic hosts">
        <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3">{["Host", "Score", "Critical findings"].map((h) => <th key={h} className="label-caps">{h}</th>)}</tr></thead>
        <tbody>
          {s.top_problematic.map((h) => (
            <tr key={h.hostname} className="border-b last:border-0 align-top [&>td]:py-2 [&>td]:pr-3">
              <td><span className="font-medium">{h.hostname}</span> <span className="text-xs text-muted-foreground">{h.role}</span></td>
              <td className="tabular-nums">{h.score ?? "n/a"}</td>
              <td><div className="flex flex-wrap items-center gap-2"><HostStatusBadge status={h.status} /><span className="tabular-nums">{h.critical_findings}</span></div>
                {h.reasons[0] && <div className="mt-0.5 max-w-xl text-xs text-muted-foreground">{h.reasons[0]}</div>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
