import { SemiGauge } from "@/components/charts/gauges";
import { fmtNum, fmtUsagePct, NOT_IN_BUNDLE, USAGE_NA } from "@/lib/utils";
import type { LicMetric } from "@/types";

/** Usage figures keep two decimals so a real rate such as 0.2 EPS is never displayed as "0". */
export const fmtRate = (n: number | null | undefined): string => (n == null ? NOT_IN_BUNDLE : fmtNum(n, 2));

/** The capacity every utilisation figure is measured against: the pool allocation when there is one, otherwise the licensed capacity. */
export const capacityOf = (m: LicMetric): number | null => m.capacity ?? m.allocated ?? m.licensed;

/** The only place that decides whether a licence meter may be drawn: current and its capacity exist and current <= capacity. */
export function meterOk(m: LicMetric): boolean {
  const cap = capacityOf(m);
  return m.usage ? m.usage.status === "validated" : m.current != null && cap != null && m.current <= cap;
}

export function LicenseGauge({ m, size = 200 }: { m: LicMetric; size?: number }) {
  if (meterOk(m) && m.consumption_pct != null) {
    return <SemiGauge size={size} value={m.consumption_pct} label={`${m.name} ${m.allocated != null ? "allocation" : "license"}`} sublabel={`${fmtRate(m.current)} / ${fmtNum(capacityOf(m))} ${m.name}${m.allocated != null ? " allocated" : ""}`} />;
  }
  const why = m.usage?.status === "exceeds_licence" ? "Usage exceeds the licensed value - verify" : USAGE_NA;
  return <SemiGauge size={size} value={null} unavailableText={why} label={`${m.name} ${m.allocated != null ? "allocation" : "license"}`} sublabel={`${capacityOf(m) != null ? `${fmtNum(capacityOf(m))} ${m.name} ${m.allocated != null ? "allocated" : "licensed"}` : "Capacity not validated"}${m.usage?.reason ? ` · ${m.usage.reason}` : ""}`} />;
}

export const usagePct = (m: LicMetric): string => (meterOk(m) && m.consumption_pct != null ? fmtUsagePct(m.consumption_pct) : USAGE_NA);
