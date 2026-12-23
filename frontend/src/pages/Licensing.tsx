import { Area, ComposedChart, CartesianGrid, Legend as RLegend, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useSearchParams } from "react-router-dom";
import { TrendingUp } from "lucide-react";
import { Async, Kpi, PageHeader, Section, CommentBox } from "@/components/common";
import { ChartTooltip, axisProps, gridProps } from "@/components/charts/ChartKit";
import { LicenseGauge, capacityOf, fmtRate, meterOk, usagePct } from "@/components/license";
import { Badge } from "@/components/ui/badges";
import { Select } from "@/components/ui/primitives";
import { HostLegend, HostSelector, StatusLabel } from "@/components/HostSelector";
import { HOST_STATUS } from "@/lib/hostData";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { EpsSummary } from "@/pages/EpsHistory";
import { useComments, useLicensing, useSaveComment } from "@/lib/queries";
import { fmtDate, fmtNum, fmtUsagePct, NOT_IN_BUNDLE, sevColor, USAGE_NA } from "@/lib/utils";
import type { LicCalculation, LicDiscovery, LicEvidence, LicHost, HostData, LicMetric, LicReconciliation, LicenseRecord, Licensing as LicensingData } from "@/types";

const riskTone = (r: string) => (r === "critical" ? "critical" : r === "high" ? "high" : r === "medium" ? "medium" : r === "low" ? "ok" : "neutral");

export function riskNarrative(m: LicMetric): string {
  const cap = capacityOf(m);
  const basis = "allocated";
  if (cap == null) return `${m.name} allocation could not be determined from the bundle (no licence pool allocation record), so utilisation is not calculated. Confirm the allocation in the License Pool Management page.`;
  if (!meterOk(m)) return `${m.name} usage could not be validated (${m.usage?.reason ?? "Usage Data Not Available"}); no consumption figure is shown. ${basis[0].toUpperCase()}${basis.slice(1)}: ${fmtNum(cap)} ${m.unit}.`;
  const pct = m.consumption_pct ?? 0;
  const parts = [`${m.name} consumption is ${fmtUsagePct(pct)} of the ${basis} ${fmtNum(cap)} ${m.unit} (peak ${m.peak_pct != null ? fmtUsagePct(m.peak_pct) : NOT_IN_BUNDLE}).`];
  if (m.trend) parts.push(`Usage is ${m.trend.direction} at about ${m.trend.growth_pct_per_month.toFixed(1)}% per month.`);
  if (m.days_to_limit != null) parts.push(m.days_to_limit <= 0 ? "The licensed limit has already been reached." : `At the current trend the limit is reached in roughly ${m.days_to_limit} days.`);
  return parts.join(" ");
}

function MetricBlock({ m, host }: { m: LicMetric; host?: LicHost }) {
  const forecast = m.forecast.map((f) => ({ ts: `+${f.months} mo`, months: f.months, value: f.value }));
  const data = m.series.map((s) => ({ ts: s.ts, value: s.value, peak: s.peak, licensed: capacityOf(m) ?? undefined }));
  return (
    <div className="space-y-4">
      <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
        <div className="card-surface flex flex-col items-center p-4"><LicenseGauge m={m} size={220} /><div className="mt-3">{meterOk(m) ? <Badge tone={riskTone(m.risk)} dot>{m.risk} risk</Badge> : <Badge tone="neutral">{USAGE_NA}</Badge>}</div>{m.usage?.basis && meterOk(m) && <div className="mt-2 max-w-[240px] text-center text-[11px] text-muted-foreground" title={m.usage.source ?? ""}>{m.usage.basis}{m.usage.scope ? ` · ${m.usage.scope}` : ""}</div>}</div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
          <Kpi label={`Allocated ${m.name}`} value={capacityOf(m) != null ? fmtNum(capacityOf(m)) : "N/A"} sub={host ? (m.allocated != null ? `${m.unit} · allocated to ${host.hostname} in the licence pool${m.licensed != null ? ` · host licence records ${fmtNum(m.licensed)}` : ""}` : `no licence pool allocation for ${host.hostname}${m.licensed != null ? ` · host licence records ${fmtNum(m.licensed)}` : ""}`) : m.allocated != null ? `${m.unit} · current deployment allocation · entitlement ${m.licensed != null ? fmtNum(m.licensed) : "not validated"}, ${m.unallocated != null ? fmtNum(m.unallocated) : "n/a"} unallocated` : `no licence pool allocation found${m.licensed != null ? ` · entitlement ${fmtNum(m.licensed)}` : ""}`} /><Kpi label={`Current ${m.name}`} value={fmtRate(m.current)} sub={m.average != null ? `avg ${fmtRate(m.average)}` : undefined} /><Kpi label={`Peak ${m.name}`} value={fmtRate(m.peak)} sub={m.peak_pct != null && meterOk(m) ? `${fmtUsagePct(m.peak_pct)} of allocation` : undefined} tone={m.peak_pct != null && m.peak_pct > 100 ? "critical" : undefined} />
          <Kpi label="Utilisation of allocation" value={usagePct(m)} tone={!meterOk(m) ? undefined : m.consumption_pct != null && m.consumption_pct >= 100 ? "critical" : m.consumption_pct != null && m.consumption_pct >= 80 ? "high" : "ok"} />
          <Kpi label="Growth trend" value={m.trend ? `${m.trend.growth_pct_per_month > 0 ? "+" : ""}${m.trend.growth_pct_per_month.toFixed(1)}%/mo` : "—"} sub={m.trend?.direction} icon={<TrendingUp />} />
          <Kpi label="Days to limit" value={m.days_to_limit == null ? "n/a" : m.days_to_limit <= 0 ? "Reached" : fmtNum(m.days_to_limit)} tone={m.days_to_limit != null && m.days_to_limit < 90 ? "critical" : undefined} />
        </div>
      </div>
      <div className={m.series.length > 0 ? "grid gap-4 xl:grid-cols-[2fr_1fr]" : "grid gap-4"}>
        {m.series.length > 0 && <Section title={`${m.name} history`} description={`Daily average and peak against the allocated capacity`}>
          <div className="h-[290px]" role="img" aria-label={`${m.name} history`}><ResponsiveContainer><ComposedChart data={data} margin={{ left: -4, right: 8 }}>
            <defs><linearGradient id={`lg-${m.name}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#4589ff" stopOpacity={0.4} /><stop offset="100%" stopColor="#4589ff" stopOpacity={0.02} /></linearGradient></defs>
            <CartesianGrid {...gridProps} /><XAxis dataKey="ts" {...axisProps} tickFormatter={(t) => fmtDate(String(t), false)} minTickGap={40} /><YAxis {...axisProps} tickFormatter={(v) => fmtNum(v)} />
            <Tooltip content={<ChartTooltip labelFormatter={(l) => fmtDate(String(l), false)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            {capacityOf(m) != null && <ReferenceLine y={capacityOf(m)!} stroke={sevColor("critical")} strokeDasharray="5 4" label={{ value: "Allocated", fill: sevColor("critical"), fontSize: 11, position: "insideTopRight" }} />}
            <Area type="monotone" dataKey="value" name="Average" stroke="#4589ff" fill={`url(#lg-${m.name})`} strokeWidth={2} /><Line type="monotone" dataKey="peak" name="Peak" stroke="#ff832b" strokeWidth={1.5} dot={false} />
          </ComposedChart></ResponsiveContainer></div>
        </Section>}
        <Section title="Forecast" description="Linear projection from the observed trend">
          {forecast.length === 0 ? <p className="text-sm text-muted-foreground">{m.usage?.source ? `Not enough history to forecast. Rate metrics are sourced from ${m.usage.source}.` : "Not enough history to forecast."}</p> : (
            <table className="w-full text-sm"><thead><tr className="border-b text-left [&>th]:py-2"><th className="label-caps">Horizon</th><th className="label-caps text-right">Projected</th><th className="label-caps text-right">vs allocation</th></tr></thead>
              <tbody>{m.forecast.map((f) => <tr key={f.months} className="border-b last:border-0 [&>td]:py-2.5"><td>{f.months} months</td><td className="text-right tabular-nums">{fmtNum(f.value)}</td><td className="text-right font-semibold tabular-nums" style={{ color: f.pct != null ? (f.pct >= 100 ? sevColor("critical") : f.pct >= 80 ? sevColor("high") : sevColor("ok")) : undefined }}>{f.pct != null ? `${f.pct.toFixed(0)}%` : "—"}</td></tr>)}</tbody></table>
          )}
          <p className="mt-3 border-t pt-3 text-xs leading-relaxed text-muted-foreground">{riskNarrative(m)}</p>
        </Section>
      </div>
    </div>
  );
}

const statusTone = (s: string | null | undefined) => (s === "Deployed" ? "ok" : s === "Pending" ? "medium" : s === "Expired" ? "critical" : s === "Disabled" ? "neutral" : "neutral");

function UsageTable({ l }: { l: { eps: LicMetric; fpm: LicMetric } }) {
  const rows: [string, LicMetric][] = [["EPS", l.eps], ["FPM", l.fpm]];
  return (
    <table className="w-full text-sm" aria-label="Licence usage">
      <thead><tr className="border-b text-left [&>th]:py-2"><th className="label-caps">Metric</th><th className="label-caps text-right">Allocated</th><th className="label-caps text-right">Entitlement</th><th className="label-caps text-right">Current</th><th className="label-caps text-right">Peak</th><th className="label-caps text-right">Usage % of allocation</th></tr></thead>
      <tbody>{rows.map(([n, m]) => <tr key={n} className="border-b last:border-0 [&>td]:py-2.5"><td className="font-medium">{n}</td><td className="text-right tabular-nums" title={m.capacity_basis ?? ""}>{capacityOf(m) != null ? fmtNum(capacityOf(m)) : "N/A"}</td><td className="text-right tabular-nums">{m.licensed != null ? fmtNum(m.licensed) : "Not validated"}</td><td className="text-right tabular-nums">{fmtRate(m.current)}</td><td className="text-right tabular-nums">{fmtRate(m.peak)}</td><td className="text-right tabular-nums">{usagePct(m)}</td></tr>)}</tbody>
    </table>
  );
}

const recTone = (s: LicReconciliation["status"]) => (s === "consistent" ? "ok" : s === "conflict" ? "critical" : "medium");
const recLabel: Record<string, string> = { consistent: "Consistent with pool", unconfirmed: "Verify in License Pool Management", conflict: "Conflicts with pool", not_validated: "Not validated" };

function ValidationBanner({ l }: { l: LicensingData }) {
  const issues = [l.calculation?.eps, l.calculation?.fpm].filter((r): r is LicReconciliation => !!r && r.status !== "consistent" && !!r.note);
  if (!issues.length) return null;
  return (
    <div role="status" data-testid="lic-validation" className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
      <div className="mb-1 font-semibold">Licensed capacity needs confirmation</div>
      <ul className="list-disc space-y-1 pl-5 text-muted-foreground">{issues.map((r, i) => <li key={i}>{r.note}</li>)}</ul>
    </div>
  );
}

function CalcDetails({ c }: { c: LicCalculation }) {
  const rows: [string, string][] = [
    ["Allocated EPS (pool) - utilisation basis", fmtNum(c.eps.allocated)], ["Total EPS entitlement (licences feeding the pool)", fmtNum(c.eps.licensed)], ["Unallocated EPS", fmtNum(c.eps.unallocated)],
    ["Allocated FPM (pool) - utilisation basis", fmtNum(c.fpm.allocated)], ["Total FPM entitlement (licences feeding the pool)", fmtNum(c.fpm.licensed)], ["Unallocated FPM", fmtNum(c.fpm.unallocated)],
    ["Deployed licence records (all, incl. non-pool)", c.deployed_capacity ? `${fmtNum(c.deployed_capacity.eps)} EPS / ${fmtNum(c.deployed_capacity.fpm)} FPM` : "n/a"],
    ...(c.app_host_records?.records ? [["App Host licence (not counted)", `${c.app_host_records.records} record(s) with ${fmtNum(c.app_host_records.eps)} EPS / ${fmtNum(c.app_host_records.fpm)} FPM; no EPS/FPM allocated to the App Host in the pool`] as [string, string]] : []),
    ["Licence records counted", `${c.records_counted} of ${c.records_read} current records (${c.console_licences} Console, ${c.non_console_licences} managed host)`],
    ["Managed hosts with several licences", fmtNum(c.managed_hosts_with_multiple_licences)],
    ["Counted on removed serverhosts", `${c.on_removed_serverhost.records} records (${fmtNum(c.on_removed_serverhost.eps)} EPS, ${fmtNum(c.on_removed_serverhost.fpm)} FPM)`],
    ["Temporary-key default values", c.template_value_records.records ? `${c.template_value_records.records} records (${fmtNum(c.template_value_records.eps)} EPS, ${fmtNum(c.template_value_records.fpm)} FPM)` : "None"],
  ];
  return (
    <details className="card-surface group p-4" data-testid="lic-calc">
      <summary className="cursor-pointer text-sm font-semibold">License calculation details <span className="ml-2 font-normal text-muted-foreground">EPS: {recLabel[c.eps.status]} · FPM: {recLabel[c.fpm.status]}</span></summary>
      <div className="mt-4 space-y-4">
        <table className="w-full text-sm" aria-label="License calculation"><tbody>{rows.map(([k, v]) => <tr key={k} className="border-b last:border-0 [&>td]:py-2"><td className="w-1/3 text-muted-foreground">{k}</td><td className="tabular-nums">{v}</td></tr>)}</tbody></table>
        <p className="text-xs text-muted-foreground">{c.rule}</p>
        {c.removed_serverhost_note && <p className="text-xs text-muted-foreground">{c.removed_serverhost_note}</p>}
        <div className="flex flex-wrap gap-2 text-xs">{[c.eps, c.fpm].map((r, i) => <Badge key={i} tone={recTone(r.status)} dot>{i === 0 ? "EPS" : "FPM"}: {recLabel[r.status]}</Badge>)}</div>
        <div><div className="label-caps mb-1">Records not counted ({c.records_excluded})</div>
          <p className="text-xs text-muted-foreground">{c.excluded_summary.expired_or_undeployed_or_removed} expired, undeployed or on a removed host · {c.excluded_summary.app_host_licences_not_in_pool ?? 0} App Host licence(s) with no pool allocation · {c.excluded_summary.add_on_licences_without_eps_fpm} add-on licences without EPS/FPM · {c.excluded_summary.history_rows_not_counted} licence-history rows</p>
          {c.excluded.length > 0 && <div className="mt-2 max-h-48 overflow-auto"><table className="w-full text-xs"><thead><tr className="border-b text-left [&>th]:py-1"><th>Licence</th><th>Host</th><th>Reason</th><th className="text-right">EPS</th><th className="text-right">FPM</th></tr></thead>
            <tbody>{c.excluded.map((x) => <tr key={x.id} className="border-b last:border-0 [&>td]:py-1"><td>{x.identity ?? x.id}</td><td>{x.host ?? "—"}</td><td>{x.reason}</td><td className="text-right tabular-nums">{fmtNum(x.eps)}</td><td className="text-right tabular-nums">{fmtNum(x.fpm)}</td></tr>)}</tbody></table></div>}
        </div>
      </div>
    </details>
  );
}

function RecordsTable({ rows }: { rows: LicenseRecord[] }) {
  return (
    <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Licence records">
      <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Licence</th><th className="label-caps">Host</th><th className="label-caps">Kind</th><th className="label-caps text-right">Event limit</th><th className="label-caps text-right">Flow limit</th><th className="label-caps">Status</th><th className="label-caps">Expiration</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.id} className="border-b last:border-0 [&>td]:py-2 [&>td]:pr-3">
          <td className="font-mono text-xs">{r.identity ?? r.id}</td><td>{r.hostname ?? "—"}</td><td>{r.kind}</td>
          <td className="text-right tabular-nums" title={r.event_limit_basis}>{fmtNum((r.event_limit ?? r.console_event_limit) || null)}</td>
          <td className="text-right tabular-nums">{fmtNum(r.flow_limit)}</td>
          <td><Badge tone={statusTone(r.status)} dot>{r.status}</Badge>{r.current && r.is_app_host && r.pool_contribution && !r.pool_contribution.counted && r.status === "Deployed" && <div className="mt-1 text-[11px] text-muted-foreground" title={r.pool_contribution.reason ?? ""}>App Host · not in pool</div>}</td>
          <td>{r.perpetual ? "Perpetual" : r.expiration ? fmtDate(r.expiration, false) : "—"}</td>
        </tr>))}</tbody>
    </table></div>
  );
}

function EvidenceTable({ rows }: { rows: LicEvidence[] }) {
  return (
    <details className="card-surface p-4" data-testid="lic-evidence">
      <summary className="cursor-pointer text-sm font-semibold">Licensing evidence <span className="ml-2 font-normal text-muted-foreground">{rows.length} value(s) with their source</span></summary>
      <div className="mt-3 max-h-80 overflow-auto"><table className="w-full text-xs" aria-label="Licensing evidence">
        <thead><tr className="border-b text-left [&>th]:py-1 [&>th]:pr-3"><th>Metric</th><th>Component</th><th>Source table</th><th>Record</th><th>Host</th><th>Extracted</th><th className="text-right">Normalised</th><th>Method</th><th>Status</th></tr></thead>
        <tbody>{rows.map((e, i) => <tr key={i} className="border-b last:border-0 [&>td]:py-1 [&>td]:pr-3" title={e.source_file ?? ""}><td>{e.metric}</td><td>{e.component}</td><td className="font-mono">{e.source_table}</td><td>{e.record_id ?? "—"}</td><td>{e.host ?? "—"}</td><td>{e.extracted}</td><td className="text-right tabular-nums">{fmtNum(e.normalised)}</td><td>{e.method}</td><td>{e.status}</td></tr>)}</tbody>
      </table></div>
    </details>
  );
}

function AppFrameworkSection({ af }: { af: LicensingData["app_framework"] }) {
  const mb = (v: number | null | undefined) => (v == null ? "—" : `${fmtNum(v)} MB`);
  return (
    <Section title="App Framework" description="Licensed app hosts, installed applications and remaining capacity.">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Licensed app hosts" value={af.licensed ?? "—"} /><Kpi label="Installed apps" value={af.installed_apps ?? "—"} sub={af.running_apps != null ? `${af.running_apps} running` : undefined} />
        <Kpi label="Available capacity" value={mb(af.available_memory_mb)} sub={af.total_memory_mb != null ? `of ${fmtNum(af.total_memory_mb)} MB` : undefined} /><Kpi label="Allocated" value={mb(af.allocated_memory_mb)} sub={af.default_app_memory_mb != null ? `default ${af.default_app_memory_mb} MB/app` : undefined} />
      </div>
      {af.hosts && af.hosts.length > 0 && <ul className="mt-3 divide-y text-sm">{af.hosts.map((h) => <li key={h.id} className="flex justify-between py-1.5"><span>{h.hostname}</span><Badge tone={h.licensed ? "ok" : "neutral"}>{h.licensed ? `licensed${h.licence ? ` · ${h.licence}` : ""}` : "not licensed"}</Badge></li>)}</ul>}
    </Section>
  );
}

export function DiscoveryReport({ d }: { d: LicDiscovery }) {
  return (
    <Section title="Licensing discovery report" description="Every extraction source that was searched, and what each produced.">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Files scanned" value={fmtNum(d.files_scanned)} /><Kpi label="Files with licence references" value={fmtNum(d.files_with_references)} />
        <Kpi label="Selected method" value={d.selected_method ?? "none"} /><Kpi label="Parser confidence" value={`${Math.round(d.parser_confidence * 100)}%`} />
      </div>
      {d.methods.length > 0 && <table className="mt-4 w-full text-sm" aria-label="Extraction methods"><thead><tr className="border-b text-left [&>th]:py-2"><th className="label-caps">Method</th><th className="label-caps text-right">Records</th><th className="label-caps text-right">Confidence</th><th className="label-caps">Detail</th></tr></thead>
        <tbody>{d.methods.map((m) => <tr key={m.method} className="border-b last:border-0 [&>td]:py-2"><td className="font-medium">{m.method}</td><td className="text-right tabular-nums">{m.usable}/{m.records}</td><td className="text-right tabular-nums">{Math.round(m.confidence * 100)}%</td><td className="text-muted-foreground">{m.detail}</td></tr>)}</tbody></table>}
      {d.values_found.length > 0 && <div className="mt-4"><div className="label-caps mb-1.5">Licence values found</div><ul className="space-y-1 text-sm">{d.values_found.map((v, i) => <li key={i} className="flex justify-between gap-3"><span>{v.name}{v.licence ? ` · ${v.licence}` : ""}{v.host ? ` · ${v.host}` : ""}</span><span className="tabular-nums font-medium">{fmtNum(v.value)} <span className="text-xs text-muted-foreground">({v.source})</span></span></li>)}</ul></div>}
      {d.references.length > 0 && <details className="mt-4"><summary className="cursor-pointer text-sm font-medium">Files containing licence references ({d.references.length})</summary>
        <ul className="mt-2 max-h-64 space-y-1 overflow-auto font-mono text-xs">{d.references.map((r) => <li key={r.file} className="flex justify-between gap-3"><span className="truncate" title={r.file}>{r.file}</span><span className="text-muted-foreground">{r.hits} hit(s)</span></li>)}</ul></details>}
    </Section>
  );
}

const hostLabel = (h: LicHost) => `${h.hostname ?? h.host_id} — ${h.role_label}${h.ip ? ` (${h.ip})` : ""}`;
const RISK_RANK: Record<string, number> = { critical: 3, high: 2, medium: 1, low: 0, unknown: -1 };
const riskText = (r: string) => (r === "unknown" ? "Not assessed" : r);
const num = (v: number | null | undefined) => (v == null ? "N/A" : fmtNum(v));

/** The host-wise overview: every current host, its own allocation and its own risk.  Selecting a row switches the page to that host. */
function HostOverview({ hosts, selected, onSelect }: { hosts: LicHost[]; selected: string; onSelect: (id: string) => void }) {
  const rows = [...hosts].sort((a, b) => (RISK_RANK[b.risk] ?? -1) - (RISK_RANK[a.risk] ?? -1));
  return (
    <Section title="Host-wise licence allocation" description="Each current managed host with its own allocation, peak and risk. Risk is never averaged across hosts.">
      <div className="max-h-80 overflow-auto"><table className="w-full text-sm" aria-label="Host-wise licensing">
        <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Host</th><th className="label-caps">Type</th><th className="label-caps text-right">Allocated EPS</th><th className="label-caps text-right">Allocated FPM</th><th className="label-caps text-right">Peak EPS</th><th className="label-caps text-right">Peak utilisation</th><th className="label-caps">Risk</th></tr></thead>
        <tbody>{rows.map((h) => {
          const pk = h.eps_history.available ? h.eps_history.peak : h.usage.eps.peak;
          const pct = h.eps_history.available ? h.eps_history.peak_pct : h.usage.eps.peak_pct;
          return (
            <tr key={h.host_id} className={`cursor-pointer border-b last:border-0 hover:bg-accent/40 [&>td]:py-2 [&>td]:pr-3 ${h.host_id === selected ? "bg-accent/30" : ""}`} onClick={() => onSelect(h.host_id)}>
              <td className="font-medium">{h.hostname ?? h.host_id}</td><td>{h.role_label}</td><td className="text-right tabular-nums">{num(h.allocation.eps)}</td><td className="text-right tabular-nums">{num(h.allocation.fpm)}</td>
              <td className="text-right tabular-nums">{pk == null ? "N/A" : fmtNum(pk)}</td><td className="text-right tabular-nums">{pct == null ? "N/A" : fmtUsagePct(pct)}</td>
              <td><Badge tone={riskTone(h.risk)} dot>{riskText(h.risk)}</Badge></td>
            </tr>);
        })}</tbody>
      </table></div>
    </Section>
  );
}

function useSelectedHost(hosts: LicHost[] | undefined, dflt: string | null | undefined): [LicHost | undefined, (id: string) => void] {
  const [sp, setSp] = useSearchParams();                     // the selection lives in the URL, so it survives a browser refresh and can be shared
  const asked = sp.get("host");
  const host = hosts?.find((h) => h.host_id === asked) ?? hosts?.find((h) => h.host_id === dflt) ?? hosts?.[0];
  return [host, (id) => setSp((p) => { const n = new URLSearchParams(p); n.set("host", id); return n; }, { replace: true })];
}

function HostCards({ host }: { host: LicHost }) {
  const u = host.usage, h = host.eps_history;
  const expiry = host.perpetual ? "Perpetual" : host.expiry ? fmtDate(host.expiry, false) : "N/A";
  const pctNA = (v: number | null | undefined) => (v == null ? "N/A" : fmtUsagePct(v));
  const curEps = h.available && h.current != null ? h.current : u.eps.current;
  const peakEps = h.available && h.peak != null ? h.peak : u.eps.peak;
  return (
    <div className="space-y-3" data-testid="lic-host-cards">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="License status" value={host.license_status ? <Badge tone={statusTone(host.license_status)} dot className="!text-sm">{host.license_status}</Badge> : "N/A"} sub={host.license_status ? undefined : "no licence record for this host"} />
        <Kpi label="Expiration" value={expiry} />
        <Kpi label="Licensing risk" value={<Badge tone={riskTone(host.risk)} dot className="!text-sm">{riskText(host.risk)}</Badge>} sub={`${host.hostname} only`} />
        <Kpi label="License type" value={host.license_type ?? "N/A"} />
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Allocated EPS" value={num(host.allocation.eps)} sub={host.allocation.status === "validated" ? "licence pool allocation of this host" : "not available for this host"} />
        <Kpi label="Allocated FPM" value={num(host.allocation.fpm)} sub={host.allocation.status === "validated" ? "licence pool allocation of this host" : "not available for this host"} />
        <Kpi label={h.available ? "Latest / Peak EPS" : "Current / Peak EPS"} value={`${curEps == null ? "N/A" : fmtNum(curEps, 1)} / ${peakEps == null ? "N/A" : fmtNum(peakEps, 1)}`} sub={h.available ? `this host's own measurements${h.period ? ` · ${h.period}` : ""}${h.coverage ? ` · ${h.coverage} coverage` : ""}` : (u.eps.current != null ? "pool calculation of this host" : "not available in bundle")} />
        <Kpi label="Current / Peak FPM" value={`${u.fpm.current == null ? "N/A" : fmtNum(u.fpm.current)} / ${u.fpm.peak == null ? "N/A" : fmtNum(u.fpm.peak)}`} sub={u.fpm.current != null ? "pool calculation of this host" : "not available in bundle"} />
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label={h.available ? "Latest utilisation" : "Current utilisation"} value={pctNA(h.available ? h.current_pct : u.eps.current_pct)} sub={h.available ? "EPS history · latest sample" : "EPS of the pool calculation"} />
        <Kpi label="Peak utilisation" value={pctNA(h.available ? h.peak_pct : u.eps.peak_pct)} sub="peak EPS / this host's allocation" />
        <Kpi label="Average utilisation" value={pctNA(h.available ? h.average_pct : u.eps.average_pct ?? u.eps.current_pct)} sub={h.available ? "overall average EPS / allocation" : "EPS of the pool calculation"} />
        <Kpi label="FPM peak utilisation" value={pctNA(u.fpm.peak_pct)} sub="peak FPM / this host's allocation" />
      </div>
    </div>
  );
}

/** Which hosts have their own get_logs / EPS history (green, amber, gray), with the selector and legend.  The licence figures below stay independent of it. */
function HostAvailability({ hd, hostId, onPick }: { hd: HostData; hostId: string; onPick: (id: string) => void }) {
  const sm = hd.summary, entry = hd.hosts.find((x) => x.host_id === hostId);
  return (
    <div className="space-y-2.5" data-testid="host-availability">
      <HostSelector hosts={hd.hosts} value={hostId} onChange={onPick} />
      <HostLegend hosts={hd.hosts} />
      <p className="text-[11px] text-muted-foreground" data-testid="host-summary">{sm.total} active managed hosts: {sm.complete} with EPS history, {sm.partial} with logs but no EPS history, {sm.deployment_only} without uploaded logs{sm.unknown ? `, ${sm.unknown} uncertain` : ""}.</p>
      {entry && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs" data-testid="host-detail">
          <StatusLabel status={entry.data_status} /><span className="text-muted-foreground">{HOST_STATUS[entry.data_status].label}</span>
          <span>Host get_logs: <b>{entry.get_logs_uploaded === true ? "Uploaded" : entry.get_logs_uploaded === false ? "Not uploaded" : "Uncertain"}</b></span>
          <span>Licence data: <b>{entry.license_data_available ? "Available" : "Not available"}</b></span>
        </div>)}
    </div>
  );
}

export default function Licensing() {
  const { id, canEdit } = useAssessmentCtx();
  const q = useLicensing(id, true);
  const comments = useComments(id, "licensing");
  const save = useSaveComment(id);
  const [host, pick] = useSelectedHost(q.data?.licensing.hosts?.hosts, q.data?.licensing.hosts?.default);
  return (
    <div>
      <PageHeader title="Licensing" description="EPS and FPM consumption against the capacity allocated to each host in the licence pool, growth trend, forecast and utilisation risk." />
      <Async q={q} rows={3}>
        {({ licensing: l, eps_history: eh, host_data: hd }) => {
          const hs = l.hosts;
          const perHost = !!hs && hs.hosts.length > 0 && !!host;
          const hasView = (hid: string, key?: string | null) =>
            !!eh?.available &&
            eh.views.some(
              (v) =>
                (v.host_id != null && String(v.host_id) === String(hid)) ||
                (key != null && (v.key === key || v.host === key)) ||
                (host != null && (v.host === host.hostname || v.key === host.hostname)) ||
                v.host === hid ||
                v.key === hid
            );
          const entry = perHost && hd ? hd.hosts.find((x) => x.host_id === host!.host_id) : undefined;     // this host's get_logs / EPS-history availability
          const records = perHost ? (l.licenses ?? []).filter((r) => r.managed_host_id != null && String(r.managed_host_id) === host!.host_id) : l.licenses;
          const usageDesc = host?.eps_history.available
            ? "Allocation is this host's own licence pool allocation; current, average, and peak EPS are from this host's pipeline performance measurements."
            : host?.usage.eps.current != null
            ? "Allocation is this host's own licence pool allocation; current and peak rates are from the licence pool table (license_pool_allocation) as of its last calculation."
            : "Allocation is this host's own licence pool allocation; EPS usage data is not available in the bundle for this host.";
          return (
            <div className="space-y-8">
              {perHost && hs && host && (
                <div className="card-surface relative z-20 p-4" data-testid="lic-host-select">
                  {hd && hd.hosts.length > 0
                    ? <HostAvailability hd={hd} hostId={host.host_id} onPick={pick} />
                    : <div className="flex flex-wrap items-center gap-3">
                      <label htmlFor="lic-host" className="label-caps">Managed host</label>
                      <Select id="lic-host" aria-label="Managed host" value={host.host_id} onChange={(e) => pick(e.target.value)} className="min-w-[320px]">
                        {hs.hosts.map((h) => <option key={h.host_id} value={h.host_id}>{hostLabel(h)}</option>)}
                      </Select>
                    </div>}
                  <p className="mt-2 text-xs text-muted-foreground">{hs.hosts.length} current host(s){hs.excluded_hosts.length ? ` · ${hs.excluded_hosts.length} deleted host(s) not listed` : ""}. Every figure below belongs to the selected host only.</p>
                </div>
              )}
              {perHost && host
                ? <HostCards host={host} />
                : <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Kpi label="License status" value={l.license_status ? <Badge tone={statusTone(l.license_status)} dot className="!text-sm">{l.license_status}</Badge> : "—"} />
                  <Kpi label="Expiration" value={l.expiration_label ?? (l.expiry ? fmtDate(l.expiry, false) : "—")} sub={l.expiry_days != null && !l.perpetual ? (l.expiry_days < 0 ? "Expired" : `${l.expiry_days} days`) : undefined} tone={l.expiry_days != null && !l.perpetual && l.expiry_days < 60 ? "high" : undefined} />
                  <Kpi label="Utilisation risk" value={<Badge tone={riskTone(l.utilisation_risk)} dot className="!text-sm">{l.utilisation_risk}</Badge>} />
                  <Kpi label="License type" value={l.license_type ?? "—"} />
                </div>}
              {!l.has_data ? <div className="rounded-lg border border-dashed py-10 text-center text-sm text-muted-foreground">No licensing data found in the bundle. All extraction sources listed in the discovery report below were searched.</div> : <>
                {perHost && host && <>
                  {host.notes.length > 0 && <div role="status" data-testid="lic-host-notes" className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground"><ul className="list-disc space-y-1 pl-5">{host.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></div>}
                  <Section title={`Licensed capacity and usage · ${host.hostname}`} description={usageDesc}><UsageTable l={{ eps: host.eps, fpm: host.fpm }} /></Section>
                  <section aria-label="EPS history"><h2 className="mb-3 text-sm font-semibold">EPS history and licence threshold · {host.hostname}</h2>
                    {eh && hasView(host.host_id, entry?.eps_view_key) ? <EpsSummary key={host.host_id} h={eh} hostId={host.host_id} hostName={host.hostname ?? undefined} allocated={host.allocation.eps} viewKey={entry?.eps_view_key} /> : <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground" data-testid="eps-history-unavailable">EPS history: Not Available. {entry?.reason ?? eh?.unavailable ?? host.eps_history.reason}</div>}</section>
                  <section aria-label="EPS licensing"><h2 className="mb-3 text-sm font-semibold">Events per second (EPS) · {host.hostname}</h2><MetricBlock m={host.eps} host={host} /></section>
                  <section aria-label="FPM licensing"><h2 className="mb-3 text-sm font-semibold">Flows per minute (FPM) · {host.hostname}</h2><MetricBlock m={host.fpm} host={host} /></section>
                  <HostOverview hosts={hs!.hosts} selected={host.host_id} onSelect={pick} />
                  <details className="card-surface p-4" data-testid="lic-deployment"><summary className="cursor-pointer text-sm font-semibold">Deployment-wide licence summary <span className="ml-2 font-normal text-muted-foreground">{hs!.deployment.hosts_with_allocation} of {hs!.deployment.hosts} host(s) with an allocation · highest host risk: {riskText(hs!.deployment.worst_risk)}</span></summary>
                    <div className="mt-4 space-y-4">
                      <p className="text-xs text-muted-foreground">{hs!.deployment.label} {hs!.policy}</p>
                      <div className="grid grid-cols-2 gap-3 md:grid-cols-4"><Kpi label="Total allocated EPS" value={num(hs!.deployment.allocated_eps)} /><Kpi label="Total allocated FPM" value={num(hs!.deployment.allocated_fpm)} /><Kpi label="Hosts" value={hs!.deployment.hosts} /><Kpi label="Highest host risk" value={<Badge tone={riskTone(hs!.deployment.worst_risk)} dot className="!text-sm">{riskText(hs!.deployment.worst_risk)}</Badge>} /></div>
                      {hs!.skipped.length > 0 && <p className="text-xs text-muted-foreground">{hs!.skipped.length} pool allocation(s) belong to hosts that are not part of the current deployment and are not counted.</p>}
                    </div></details>
                </>}
                {!perHost && <>
                  <ValidationBanner l={l} />
                  <Section title="Licensed capacity and usage" description={l.capacity_basis ?? undefined}><UsageTable l={l} /></Section>
                </>}
                {perHost && <ValidationBanner l={l} />}
                {l.calculation && <CalcDetails c={l.calculation} />}
                {l.evidence && l.evidence.length > 0 && <EvidenceTable rows={l.evidence} />}
                {!perHost && (eh?.available && eh.views.length > 0
                  ? <section aria-label="EPS history"><h2 className="mb-3 text-sm font-semibold">EPS history and licence threshold</h2><EpsSummary h={eh} /></section>
                  : eh?.unavailable && <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground" data-testid="eps-history-unavailable">Overall Average EPS: Not Available. {eh.unavailable}</div>)}
                {!perHost && <>
                  <section aria-label="EPS licensing"><h2 className="mb-3 text-sm font-semibold">Events per second (EPS)</h2><MetricBlock m={l.eps} /></section>
                  <section aria-label="FPM licensing"><h2 className="mb-3 text-sm font-semibold">Flows per minute (FPM)</h2><MetricBlock m={l.fpm} /></section>
                </>}
                {records && records.length > 0 && <Section title={perHost ? `Licence records · ${host!.hostname}` : "Licence records"} description="Every licence record found for this host, including expired and disabled entries."><RecordsTable rows={records} /></Section>}
                {perHost && records && records.length === 0 && <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">No licence record is attached to this host.</div>}
              </>}
              <AppFrameworkSection af={l.app_framework} />
              {l.assumptions && l.assumptions.length > 0 && <Section title="Assumptions"><ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">{l.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul></Section>}
              {l.discovery && <DiscoveryReport d={l.discovery} />}
              <Section title="Consultant notes" description="Included in the licensing section of the report.">
                <CommentBox label="Licensing comment" value={comments.data?.find((c) => c.target_key === "licensing")?.text ?? ""} readOnly={!canEdit} onSave={(text) => save.mutateAsync({ type: "licensing", key: "licensing", text })} />
              </Section>
            </div>
          );
        }}
      </Async>
    </div>
  );
}
