import { Meter } from "@/components/charts/gauges";
import { Badge } from "@/components/ui/badges";
import type { SizingStatus, SizingSummary } from "@/types";

export const SIZING_STATUS: Record<SizingStatus, { label: string; icon: string; tone: string }> = {
  compliant: { label: "Compliant", icon: "✅", tone: "ok" },
  below_recommendation: { label: "Below Recommendation", icon: "⚠", tone: "medium" },
  below_minimum: { label: "Below IBM Minimum", icon: "❌", tone: "critical" },
  unknown: { label: "Not Determined", icon: "—", tone: "neutral" },
};

/** ✅ Compliant (green) / ⚠ Below Recommendation (yellow) / ❌ Below IBM Minimum (red) - used everywhere a sizing status is shown. */
export function SizingStatusBadge({ status, label }: { status: SizingStatus; label?: string }) {
  const s = SIZING_STATUS[status] ?? SIZING_STATUS.unknown;
  const text = label ?? s.label;
  return <Badge tone={s.tone} className="gap-1"><span aria-hidden>{s.icon}</span>{text ? <span>{text}</span> : <span className="sr-only">{s.label}</span>}</Badge>;
}

const pctColor = (v: number | null) => (v == null ? undefined : v >= 100 ? "hsl(var(--ok))" : v >= 60 ? "hsl(var(--medium))" : "hsl(var(--critical))");

/** CPU / RAM / Storage compliance percentages (share of assessed hosts meeting the IBM recommendation). */
export function ComplianceBars({ s }: { s: SizingSummary }) {
  const rows: [string, number | null, number | null][] = [["CPU", s.cpu_pct, s.cpu_min_pct], ["RAM", s.ram_pct, s.ram_min_pct], ["Storage", s.storage_pct, s.storage_min_pct]];
  return (
    <div className="space-y-3" aria-label="IBM compliance by resource">
      {rows.map(([name, v, vmin]) => (
        <div key={name}>
          <div className="mb-1 flex items-center justify-between text-sm">
            <span className="text-muted-foreground">{name} compliance</span>
            <span className="font-semibold tabular-nums" style={{ color: pctColor(v) }}>{v == null ? "Not determined" : `${v.toFixed(0)}%`}</span>
          </div>
          <Meter value={v ?? 0} color={pctColor(v)} />
          {v != null && vmin != null && vmin > v && <div className="mt-0.5 text-[11px] text-muted-foreground">{vmin.toFixed(0)}% meet the IBM minimum</div>}
        </div>
      ))}
    </div>
  );
}
