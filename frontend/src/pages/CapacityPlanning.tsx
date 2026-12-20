import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend as RLegend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Gauge } from "lucide-react";
import { Async, EmptyState, Kpi, RecoList, Section } from "@/components/common";
import { ChartTooltip, axisProps, gridProps } from "@/components/charts/ChartKit";
import { SemiGauge } from "@/components/charts/gauges";
import { Badge, SeverityBadge } from "@/components/ui/badges";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useCapacity, useCapacityForecast } from "@/lib/queries";
import { sevColor } from "@/lib/utils";
import type { CapFinding, CapForecast, CapMetric, Capacity } from "@/types";

const NA = "Not available";
const nf = (v: number | null | undefined, d = 0, unit = "") => (v == null || !isFinite(v) ? NA : `${v.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d })}${unit}`);
const pc = (v: number | null | undefined, d = 1) => (v == null ? NA : `${v.toFixed(d)}%`);
const STATUS_COLOR: Record<string, string> = { fits: "#42be65", tight: "#f1c21b", short: "#fa4d56" };
const LEVEL_TONE: Record<string, string | undefined> = { Low: "ok", Medium: "medium", High: "high", Unknown: undefined };
const TYPE_TONE: Record<string, "ok" | "info" | "high"> = { "Optimize Existing Environment": "ok", "Increase Existing Capacity": "info", "Additional Investment": "high" };

function Table({ head, rows, label }: { head: string[]; rows: (string | number | null)[][]; label: string }) {
  return (
    <div className="overflow-x-auto"><table className="w-full text-sm" aria-label={label}>
      <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3">{head.map((h) => <th key={h} className="label-caps">{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i} className="border-b align-top last:border-0 [&>td]:py-2 [&>td]:pr-3">{r.map((c, j) => <td key={j} className={j === 0 ? "font-medium" : "tabular-nums"}>{c ?? NA}</td>)}</tr>)}</tbody>
    </table></div>
  );
}

function MetricTable({ metrics }: { metrics: CapMetric[] }) {
  return (
    <Table label="EPS metric provenance" head={["Metric", "Value", "Host", "Window", "Collected", "Source", "Validation"]}
      rows={metrics.map((m) => [m.name, m.value == null ? NA : `${nf(m.value, 1)} ${m.unit}`, m.host, m.window, m.collected_at ? m.collected_at.slice(0, 16).replace("T", " ") : NA, m.source, m.validation])} />
  );
}

function FindingCard({ f }: { f: CapFinding }) {
  return (
    <div className="rounded-lg border p-4" data-testid={`cap-finding-${f.code}-${f.host}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="font-semibold">{f.title}</span><SeverityBadge severity={f.severity} />
        <Badge tone={TYPE_TONE[f.recommendation_type] ?? "neutral"}>{f.recommendation_type}</Badge><Badge tone="neutral">{f.opportunity}</Badge>
      </div>
      <dl className="space-y-2 text-sm">
        <div><dt className="label-caps">Observation</dt><dd>{f.observation}</dd></div>
        <div><dt className="label-caps">Evidence</dt><dd><ul className="list-disc space-y-0.5 pl-5 text-muted-foreground">{f.evidence.filter(Boolean).map((e, i) => <li key={i}>{e}</li>)}</ul></dd></div>
        <div><dt className="label-caps">Impact</dt><dd>{f.impact}</dd></div>
        <div><dt className="label-caps">Root cause assessment</dt><dd><Badge tone="neutral">{f.root_cause_state}</Badge> {f.root_cause}</dd></div>
        <div><dt className="label-caps">Recommendation</dt><dd><RecoList items={f.recommendation} /></dd></div>
        <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-muted-foreground"><span>Priority: <b>{f.priority}</b></span><span>Business opportunity: {f.business_opportunity}</span><span>Source: {f.source}</span></div>
      </dl>
    </div>
  );
}

/** EPS & Capacity Planning dashboard (Infrastructure > EPS Capacity). */
export function EpsCapacity({ cap }: { cap: Capacity }) {
  const e = cap.environment;
  const trend = useMemo(() => {
    const h = cap.hosts.find((x) => x.eps.series.ep?.length || x.eps.series.ec?.length);
    const s = h ? (h.eps.series.ep ?? h.eps.series.ec) : null;
    return h && s ? { host: h.hostname, alloc: h.eps.allocated, pts: s.map((p) => ({ t: p.t.slice(7), v: p.v })) } : null;
  }, [cap]);
  const bars = cap.hosts.filter((h) => h.eps.average != null || h.eps.peak != null).map((h) => ({ host: h.hostname, Average: h.eps.average, Peak: h.eps.peak, Allocated: h.eps.allocated }));
  const notAvail = (label: string, v: unknown) => (v == null ? <span title={`${label} is not available in the bundle`}>{NA}</span> : null);
  return (
    <div className="space-y-8" data-testid="eps-capacity">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-5">
        <Kpi label="Total entitlement (EPS)" value={nf(e.licensed)} sub="licences that feed the pool" />
        <Kpi label="Allocated EPS" value={nf(e.allocated)} sub="licence pool" />
        <Kpi label="Available EPS" value={nf(e.unallocated)} sub="entitlement - allocated" tone={e.unallocated ? "ok" : undefined} />
        <Kpi label="Average EPS" value={nf(e.average, 1)} sub={pc(e.average_util_pct) + " of allocation"} />
        <Kpi label="Peak EPS" value={nf(e.peak, 1)} sub={pc(e.peak_util_pct) + " of allocation"} tone={(e.peak_util_pct ?? 0) >= 85 ? "high" : undefined} />
        <Kpi label="95th percentile" value={e.p95 == null ? notAvail("95th percentile", e.p95) : nf(e.p95, 1)} sub={e.p95_reason ?? "nearest rank"} />
        <Kpi label="Processor utilisation (peak)" value={pc(cap.kpi.processor_util_pct)} />
        <Kpi label="Collector utilisation (peak)" value={cap.kpi.collector_util_pct == null ? NA : pc(cap.kpi.collector_util_pct)} sub={cap.collectors.length ? undefined : "no separate collector"} />
        <Kpi label="/store utilisation" value={pc(cap.kpi.store_pct, 0)} tone={(cap.kpi.store_pct ?? 0) >= 85 ? "high" : undefined} />
        <Kpi label="Estimated storage need" value={cap.kpi.storage_required_gib == null ? NA : `${nf(cap.kpi.storage_required_gib, 0)} GiB`} sub="configured retention, planning estimate" />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Section title="Licence utilisation" description="Peak EPS against the allocation in the licence pool.">
          <div className="flex justify-center"><SemiGauge value={e.peak_util_pct} label="Peak / allocation" sublabel={`average ${pc(e.average_util_pct)}`} unavailableText={e.peak_util_pct == null ? "Allocation not available" : undefined} size={200} /></div>
        </Section>
        <Section title="Host EPS comparison" description="Average, peak and allocated EPS per host (stages are never summed)." className="lg:col-span-2">
          <div className="h-56" role="img" aria-label="Host EPS comparison">
            <ResponsiveContainer><BarChart data={bars}><CartesianGrid {...gridProps} /><XAxis dataKey="host" {...axisProps} /><YAxis {...axisProps} /><Tooltip content={<ChartTooltip unit=" EPS" />} /><RLegend />
              <Bar dataKey="Average" fill="#4589ff" radius={[3, 3, 0, 0]} /><Bar dataKey="Peak" fill="#8a3ffc" radius={[3, 3, 0, 0]} /><Bar dataKey="Allocated" fill="#a8a8a8" radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer>
          </div>
        </Section>
      </div>

      <Section title="EPS trend" description={trend ? `${trend.host}: sampled pipeline window only; not a historical trend.` : undefined}>
        {trend && trend.pts.length > 2 ? (
          <div className="h-52" role="img" aria-label="EPS trend"><ResponsiveContainer><LineChart data={trend.pts}><CartesianGrid {...gridProps} /><XAxis dataKey="t" {...axisProps} minTickGap={40} /><YAxis {...axisProps} />
            <Tooltip content={<ChartTooltip unit=" EPS" />} />{trend.alloc != null && <ReferenceLine y={trend.alloc} stroke="#a8a8a8" strokeDasharray="4 4" label={{ value: "allocation", fontSize: 10, fill: "#a8a8a8" }} />}
            <Line dataKey="v" name="EPS" stroke="#4589ff" dot={false} strokeWidth={2} /></LineChart></ResponsiveContainer></div>
        ) : <p className="text-sm text-muted-foreground">EPS history is not available: the bundle holds no pipeline samples for this deployment.</p>}
      </Section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Capacity risk summary">
          <ul className="space-y-2 text-sm">{cap.risks.map((r) => (
            <li key={r.area} className="flex items-start gap-3"><span className="mt-0.5 inline-block size-2.5 shrink-0 rounded-full" style={{ background: LEVEL_TONE[r.level] ? `hsl(var(--${LEVEL_TONE[r.level]}))` : sevColor("unknown") }} />
              <div><span className="font-semibold">{r.area}</span> <span className="text-muted-foreground">- {r.level}</span><div className="text-xs text-muted-foreground">{r.reason}</div></div></li>
          ))}</ul>
        </Section>
        <Section title="Top EPS contributors" description="Log sources by average EPS (internal QRadar sources included).">
          {cap.kpi.top_contributors.length ? <Table label="Top EPS contributors" head={["Log source", "Protocol", "EPS"]} rows={cap.kpi.top_contributors.map((c) => [c.name, c.protocol, nf(c.eps, 1)])} />
            : <p className="text-sm text-muted-foreground">No log-source EPS is available.</p>}
        </Section>
      </div>

      <Section title="Licence decision" description="Licensed capacity, allocation and measured throughput are kept apart. A single spike never leads to a licence recommendation.">
        <div className="space-y-3" data-testid="licence-decisions">
          {Object.entries(cap.decisions).map(([h, d]) => (
            <div key={h} className="rounded-lg border p-3 text-sm"><div className="flex flex-wrap items-center gap-2"><span className="font-semibold">{h}</span><Badge tone={d.class === "Healthy" ? "ok" : d.class === "License Shortage" ? "high" : "info"}>{d.class}</Badge>
              {d.scenario && <span className="text-xs text-muted-foreground">scenario {d.scenario}</span>}</div>
              <p className="mt-1">{d.reason}</p>
              {cap.bursts[h]?.available && <p className="mt-1 text-xs text-muted-foreground">{cap.bursts[h].samples} samples over {cap.bursts[h].window_hours} h - {cap.bursts[h].pattern ?? "allocation unknown"}. {cap.bursts[h].recurring_note ?? "Recurring peaks confirmed."}</p>}
            </div>
          ))}
        </div>
      </Section>

      <Section title="Host EPS and compute" description="Each host against the IBM sizing for its own version, hardware class and role. CPU and memory are never combined across hosts.">
        <Table label="Host EPS" head={["Host", "Role", "Allocated", "Average", "Peak", "Avg %", "Peak %", "CPU p95 %", "Memory avg %", "vCPU / RAM GB", "Log sources"]}
          rows={cap.hosts.map((h) => [h.hostname, h.role_name, nf(h.eps.allocated), nf(h.eps.average, 1), nf(h.eps.peak, 1), pc(h.eps.average_util_pct), pc(h.eps.peak_util_pct), nf(h.compute.cpu_p95, 1), nf(h.compute.mem_avg, 1),
            h.compute.available ? `${h.compute.cpu} / ${nf(h.compute.ram_gb)}` : NA, h.log_sources])} />
      </Section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Event Collectors" description="Topology is shown only where the deployment data confirms it.">
          {cap.collectors.length ? <Table label="Event collectors" head={["Collector", "Event Processor", "Sources", "Avg EPS", "Peak EPS", "Throttles", "Status"]}
            rows={cap.collectors.map((c) => [c.hostname, c.event_processor ?? "not confirmed", c.log_sources, nf(c.average_eps, 1), nf(c.peak_eps, 1), nf(c.throttles), c.overloaded ? "overloaded" : c.has_capacity ? "capacity available" : "within limits"])} />
            : <p className="text-sm text-muted-foreground">Not applicable: this deployment has no separate Event Collector (collection runs on the Console).</p>}
          <p className="mt-3 text-xs text-muted-foreground">Log-source redistribution: <b>{cap.redistribution.status}</b>. {cap.redistribution.reason} An Event Collector does not increase EPS entitlement or Event Processor capacity.</p>
        </Section>
        <Section title="Event Processors">
          <Table label="Event processors" head={["Processor", "Allocation", "Avg EPS", "Peak EPS", "Peak %", "CPU p95 %", "Assessment"]}
            rows={cap.processors.map((p) => [p.hostname, nf(p.allocated_eps), nf(p.average_eps, 1), nf(p.peak_eps, 1), pc(p.peak_util_pct), nf(p.cpu_p95, 1), p.status])} />
          {cap.processors.flatMap((p) => p.causes.map((c) => <p key={p.hostname + c.cause} className="mt-2 text-xs text-muted-foreground"><b>{p.hostname}</b> - {c.cause} ({c.state}): {c.detail}</p>))}
        </Section>
      </div>

      <Section title="EPS metrics and provenance" description="Every value keeps its host, window, collection time, source and validation status.">
        <MetricTable metrics={[...e.metrics, ...cap.hosts.flatMap((h) => h.eps.metrics)]} />
      </Section>
      {cap.notes.length > 0 && <Section title="Notes"><ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">{cap.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></Section>}
    </div>
  );
}

function ForecastEditor({ id, host, base }: { id: string; host: string; base: CapForecast }) {
  const [vals, setVals] = useState<Record<string, string>>({});
  const m = useCapacityForecast(id);
  const f = m.data?.forecast ?? base;
  const edited = Object.fromEntries(Object.entries(vals).filter(([, v]) => v !== "" && !isNaN(Number(v))).map(([k, v]) => [k, Number(v)]));
  return (
    <div className="space-y-4">
      <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3" data-testid="assumption-editor">
        {Object.entries(f.assumptions).map(([k, a]) => (
          <label key={k} className="rounded-md border p-2 text-xs" title={a.note}>
            <span className="label-caps block">{a.label}</span>
            <input aria-label={a.label} type="number" step="any" className="mt-1 w-full rounded border bg-background px-2 py-1 text-sm tabular-nums" placeholder={String(a.value)} value={vals[k] ?? ""}
              onChange={(ev) => setVals({ ...vals, [k]: ev.target.value })} />
            <span className="mt-1 block text-muted-foreground">{a.unit} · {a.source}</span>
          </label>
        ))}
      </div>
      <button className="rounded-md border bg-card px-3 py-1.5 text-xs font-medium hover:border-primary/40" onClick={() => m.mutate({ host, assumptions: edited })} disabled={m.isPending}>{m.isPending ? "Recalculating…" : "Recalculate with these assumptions"}</button>
      {m.data && <span className="ml-3 text-xs text-muted-foreground">Recalculated for {host} with {Object.keys(edited).length} override(s). Nothing stored was changed.</span>}
      {f.available && f.matrix && f.configured && <ForecastBody f={f} />}
    </div>
  );
}

function ForecastBody({ f }: { f: CapForecast }) {
  const c = f.configured!, chart = (f.matrix ?? []).flatMap((r) => r.cells.filter((x) => [30, 90, 365].includes(x.retention_days)).map((x) => ({ name: `+${r.growth_pct}% / ${x.retention_days}d`, gib: x.required_gib, status: x.status })));
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Required for configured retention" value={`${nf(c.required_gib, 0)} GiB`} sub={`range ${nf(c.required_low_gib, 0)} - ${nf(c.required_high_gib, 0)} · ${c.retention_days} days`} />
        <Kpi label="Available for Ariel" value={`${nf(c.available_gib, 0)} GiB`} sub={`at the ${f.limit_pct}% ceiling`} />
        <Kpi label="Shortfall" value={`${nf(c.shortfall_gib, 0)} GiB`} tone={c.shortfall_gib > 0 ? "high" : "ok"} />
        <Kpi label="Sustainable retention" value={c.sustainable_days == null ? NA : `${nf(c.sustainable_days, 0)} days`} sub={`range ${nf(c.sustainable_days_low, 0)} - ${nf(c.sustainable_days_high, 0)}`} />
      </div>
      {f.measured_growth && <p className="text-sm">Measured /store growth: <b>{nf(f.measured_growth.gib_per_day, 2)} GiB/day</b> ({f.measured_growth.pts_per_day} points/day over {f.measured_growth.window_days} days)
        {f.measured_growth.days_to_limit != null && <> - reaches {f.limit_pct}% in about <b>{nf(f.measured_growth.days_to_limit, 0)} days</b></>}. <span className="text-muted-foreground">{f.measured_growth.note}</span></p>}
      <div className="h-56" role="img" aria-label="Storage forecast chart"><ResponsiveContainer><BarChart data={chart}><CartesianGrid {...gridProps} /><XAxis dataKey="name" {...axisProps} interval={0} angle={-25} height={50} textAnchor="end" /><YAxis {...axisProps} />
        <Tooltip content={<ChartTooltip unit=" GiB" />} /><ReferenceLine y={c.available_gib} stroke="#4589ff" strokeDasharray="4 4" label={{ value: "available for Ariel", fontSize: 10, fill: "#4589ff" }} />
        <Bar dataKey="gib" name="Required" radius={[3, 3, 0, 0]}>{chart.map((d, i) => <Cell key={i} fill={STATUS_COLOR[d.status]} />)}</Bar></BarChart></ResponsiveContainer></div>
      <Table label="Growth and retention scenarios" head={["EPS growth", ...(f.matrix![0].cells.map((x) => `${x.retention_days} days`))]}
        rows={f.matrix!.map((r) => [r.growth_pct ? `+${r.growth_pct}% (${nf(r.eps, 0)} EPS)` : `current (${nf(r.eps, 0)} EPS)`, ...r.cells.map((x) => `${nf(x.required_gib, 0)} GiB - ${x.status}`)])} />
      <p className="text-xs text-muted-foreground">{f.matrix_note}</p>
      {f.confidence && <p className="text-xs text-muted-foreground"><b>Confidence: {f.confidence.level}.</b> {f.confidence.note} Inputs: {f.confidence.inputs.map((i) => `${i.label} (${i.available ? "yes" : "no"})`).join("; ")}.</p>}
      <p className="text-xs text-muted-foreground"><b>Method.</b> {f.method} Units: {f.units}.</p>
    </div>
  );
}

export function StorageForecast({ cap }: { cap: Capacity }) {
  const { id } = useAssessmentCtx();
  if (!cap.storage.length) return <EmptyState icon={<Gauge />} title="Storage forecast unavailable" description="No Console, Event Processor or Data Node with a /store volume was found." />;
  return (
    <div className="space-y-8" data-testid="storage-forecast">
      {cap.storage.map((s) => (
        <div key={s.host} className="space-y-4">
          <h3 className="text-base font-semibold">{s.host} <span className="text-sm font-normal text-muted-foreground">/store {pc(s.use_pct, 0)} used</span></h3>
          <Section title="What is on /store" description="Backups and queues are separated; the whole of /store is not treated as events.">
            <Table label="Store consumers" head={["Consumer", "GiB", "Basis"]} rows={s.consumers.map((c) => [c.name, nf(c.gib, 1), c.basis])} />
          </Section>
          <Section title="Forecast" description="Planning estimate from EPS, retention and editable assumptions. Measured values take precedence over assumptions.">
            {s.forecast.available ? <ForecastEditor id={id} host={s.host} base={s.forecast} /> : <p className="text-sm text-muted-foreground">{s.forecast.reason}</p>}
          </Section>
          <Section title="Expansion options" description="Advice only - nothing is executed.">
            <div className="space-y-3 text-sm">
              <div><span className="label-caps">LVM</span>{s.lvm.available ? <><p>/store is LV <b>{s.lvm.lv}</b> in VG <b>{s.lvm.vg}</b> ({s.lvm.fstype}) - <b>{s.lvm.state}</b></p><RecoList items={s.lvm.notes ?? []} /></> : <p>{s.lvm.reason}</p>}</div>
              <div><span className="label-caps">Data Node</span><p>{s.data_node.recommended ? "Evaluate a Data Node. " : "Not indicated. "}{s.data_node.note}</p>{(s.data_node.reasons ?? []).length > 0 && <RecoList items={s.data_node.reasons ?? []} />}</div>
              {s.coalescing.wording && <div><span className="label-caps">Event coalescing</span><p>{s.coalescing.wording}</p></div>}
            </div>
          </Section>
        </div>
      ))}
    </div>
  );
}

export function Optimization({ cap }: { cap: Capacity }) {
  const groups = Object.entries(cap.recommendations);
  return (
    <div className="space-y-8" data-testid="optimization">
      <Section title="Decision matrix" description="Decision categories checked against the evidence. A category is only triggered by measured data, not assumed.">
        <Table label="Decision matrix" head={["Category", "Triggered", "Evidence", "If triggered"]} rows={cap.decision_matrix.map((m) => [m.label, m.triggered ? "Yes" : "No", m.evidence, m.action])} />
      </Section>
      {groups.map(([type, fs]) => (
        <Section key={type} title={type} description={fs.length ? `${fs.length} finding(s)` : "No finding of this type is evidenced."}>
          {fs.length ? <div className="space-y-4">{fs.map((f) => <FindingCard key={f.code + f.host} f={f} />)}</div> : <p className="text-sm text-muted-foreground">Nothing in this category is supported by the measured data.</p>}
        </Section>
      ))}
      <p className="text-xs text-muted-foreground">Recommendations are advice only; nothing is executed or moved. Quantities, SKUs and prices are not derived from the bundle.</p>
    </div>
  );
}

export function CapacityTabs({ tab }: { tab: "eps" | "storage" | "optimize" }) {
  const { id } = useAssessmentCtx();
  const q = useCapacity(id, true);
  return (
    <Async q={q} rows={3}>
      {({ capacity: c }) => {
        if (!c.available) return <EmptyState icon={<Gauge />} title="Capacity planning unavailable" description={c.notes[0] ?? "The deployment topology was not found in the bundle."} />;
        return tab === "eps" ? <EpsCapacity cap={c} /> : tab === "storage" ? <StorageForecast cap={c} /> : <Optimization cap={c} />;
      }}
    </Async>
  );
}
