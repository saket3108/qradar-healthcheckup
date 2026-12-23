import { useMemo, useState } from "react";
import { Brush, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Kpi, Section } from "@/components/common";
import { Badge } from "@/components/ui/badges";
import { Segmented } from "@/components/ui/tabs";
import { axisProps, gridProps } from "@/components/charts/ChartKit";
import { fmtNum, fmtUsagePct } from "@/lib/utils";
import type { EpsHistory, EpsHistoryView } from "@/types";

const PURPLE = "#a56eff", CYAN = "#08bdba", BLUE = "#78a9ff";
const SCENARIO_TONE: Record<string, string> = { A: "ok", B: "medium", C: "medium", D: "high" };
const dt = (s: string | number) => new Date(s).toLocaleString(undefined, { dateStyle: "long", timeStyle: "short" });
const tick = (s: string | number, span: number) => { const d = new Date(s); if (span <= 3 * 3600) return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: span <= 1800 ? "2-digit" : undefined, hour12: false }); return span <= 2 * 86400 ? d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : d.toLocaleDateString(undefined, { month: "short", day: "numeric" }); };
const eps = (v: number | null | undefined, nd = 0) => (v == null ? "Not available" : `${v.toLocaleString(undefined, { maximumFractionDigits: nd })} EPS`);
const stamp = (s: string | null | undefined) => (s ? s.slice(0, 16).replace("T", " ") : null);
const COVERAGE_TONE: Record<string, string> = { high: "ok", limited: "medium", insufficient: "high" };
const COVERAGE_NAME: Record<string, string> = { high: "High", limited: "Limited", insufficient: "Insufficient" };

/** How far the numbers can be trusted: the history coverage, lowered one step when two sources of the same host disagree or the monitor's own threshold differs from the pool allocation. */
export function dataConfidence(v: EpsHistoryView): { label: string; why: string } {
  const c = v.coverage?.label;
  if (!c) return { label: "Not assessed", why: "This view was stored before coverage was measured." };
  const order = ["Low", "Moderate", "High"];
  let i = c === "high" ? 2 : c === "limited" ? 1 : 0;
  const why: string[] = [`${COVERAGE_NAME[c]} history coverage`];
  if (v.reconciliation?.status === "differs") { i = Math.max(0, i - 1); why.push("the pipeline file and the log disagree"); }
  if (v.threshold.mismatch) { i = Math.max(0, i - 1); why.push("the monitor threshold differs from the pool allocation"); }
  return { label: order[i], why: why.join("; ") };
}

/** A coverage badge: High (multiple days), Limited (a few hours), Insufficient (no reliable average). */
export function CoverageBadge({ v }: { v: EpsHistoryView }) {
  if (!v.coverage) return null;
  return <span title={v.coverage.text} data-testid="eps-coverage"><Badge tone={COVERAGE_TONE[v.coverage.label]} dot>Data coverage: {COVERAGE_NAME[v.coverage.label]} · {v.observation.span_text}</Badge></span>;
}

/** Where every headline number came from: host, file(s), metric type, timestamp, period, sampling and data quality. */
export function Provenance({ v }: { v: EpsHistoryView }) {
  const p = v.provenance;
  if (!p) return null;
  const rows: [string, string, string | null][] = [
    ["Latest observed", eps(v.current, 1), stamp(p.latest_at)],
    ["Average", eps(v.average, 1), `${p.period.text} (${stamp(p.period.start)} to ${stamp(p.period.end)})`],
    ["Peak observed", eps(v.peak_observed ?? v.peak_sampled_average, 1), stamp(p.peak_at)],
  ];
  if (v.peak_burst) rows.push(["Burst (60s window)", eps(v.peak_burst.value, 1), stamp(v.peak_burst.at)]);
  if (v.max_reported) rows.push(["Max Seen (monitor)", eps(v.max_reported.value, 1), "time not stated by the monitor"]);
  const q = p.quality, ex = Object.entries(q.excluded).filter(([, n]) => n > 0).map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`);
  return (
    <details className="card-surface p-4 text-xs" data-testid="eps-provenance">
      <summary className="cursor-pointer text-sm font-medium">Data provenance</summary>
      <table className="mt-3 w-full text-left"><thead className="text-muted-foreground"><tr><th className="py-1 pr-3 font-medium">Metric</th><th className="py-1 pr-3 font-medium">Value</th><th className="py-1 font-medium">Timestamp / period</th></tr></thead>
        <tbody>{rows.map(([m, val, at]) => <tr key={m} className="border-t"><td className="py-1 pr-3">{m}</td><td className="py-1 pr-3 tabular-nums">{val}</td><td className="py-1">{at ?? "n/a"}</td></tr>)}</tbody></table>
      <dl className="mt-3 grid gap-x-4 gap-y-1 md:grid-cols-[10rem_1fr]">
        <dt className="text-muted-foreground">Host</dt><dd>{v.host}{v.role ? ` (${v.role})` : ""}</dd>
        <dt className="text-muted-foreground">Metric type</dt><dd>{p.metric_type}</dd>
        <dt className="text-muted-foreground">Source</dt><dd>{p.source_kind}{p.source_file_count ? ` · ${p.source_file_count} file${p.source_file_count === 1 ? "" : "s"}` : ""}</dd>
        {p.source_files.length > 0 && <><dt className="text-muted-foreground">Source files</dt><dd className="break-all">{p.source_files.join(", ")}</dd></>}
        <dt className="text-muted-foreground">Sampling</dt><dd>{p.sampling}</dd>
        <dt className="text-muted-foreground">Data quality</dt><dd>{fmtNum(q.samples)} valid samples · {Math.round(q.valid_fraction * 100)}% of the period sampled · {q.duplicates_removed} duplicate record{q.duplicates_removed === 1 ? "" : "s"} removed{ex.length ? ` · excluded: ${ex.join(", ")}` : ""}</dd>
        {v.reconciliation && <><dt className="text-muted-foreground">Source check</dt><dd>{v.reconciliation.text}</dd></>}
      </dl>
    </details>
  );
}

/** EPS Capacity Assessment: one host, its own allocation, and what the evidence does and does not support. */
export function CapacityAssessment({ v, alloc }: { v: EpsHistoryView; alloc: number | null }) {
  const a = v.assessment, pk = v.peak_observed ?? a.peak_used ?? v.peak_sampled_average, cf = dataConfidence(v);
  const rows: [string, string][] = [
    ["Selected host", `${v.host}${v.role ? ` (${v.role})` : ""}`],
    ["Allocated EPS", alloc != null ? eps(alloc) : "Not available"],
    ["Latest observed", `${eps(v.current, 1)}${v.current_at ? ` at ${stamp(v.current_at)}` : ""}`],
    ["Average EPS", eps(v.average, 1)],
    ["Peak EPS", `${eps(pk, 1)}${v.peak_observed_at ? ` at ${stamp(v.peak_observed_at)}` : ""}`],
    ["Observation period", `${v.observation.label} (${v.observation.span_text})`],
    ["Historical coverage", v.coverage ? `${COVERAGE_NAME[v.coverage.label]} - ${v.coverage.text}` : "Not assessed"],
    ["Peak utilization", a.peak_pct != null ? fmtUsagePct(a.peak_pct) : "n/a"],
    ["Threshold exceedances", v.above.confirmed === false && v.above.runs === 0 ? "None observed against the current allocation (not confirmed against historical allocations)" : v.above.runs ? `${v.above.runs} period(s), ${v.above.seconds}s in total${v.above.confirmed === false ? " against the current allocation (historical allocation not proven)" : ""}` : "None in the sampled history"],
    ["Data confidence", `${cf.label} - ${cf.why}`],
  ];
  return (
    <div className="card-surface p-4" data-testid="eps-capacity-assessment">
      <div className="label-caps">EPS Capacity Assessment</div>
      <dl className="mt-3 grid gap-x-4 gap-y-1.5 text-sm md:grid-cols-[11rem_1fr]">{rows.map(([k, val]) => <div key={k} className="contents"><dt className="text-muted-foreground">{k}</dt><dd>{val}</dd></div>)}</dl>
    </div>
  );
}

/** The Overall Average EPS of a view is fixed: the chart's time filter never changes it. */
export function OverallAverage({ v }: { v: EpsHistoryView }) {
  return (
    <div className="card-surface p-4" data-testid="overall-average-eps">
      <div className="label-caps">Overall Average EPS</div>
      <div className="mt-2 text-2xl font-semibold tabular-nums leading-none">{eps(v.average)}</div>
      <div className="mt-1.5 text-xs text-muted-foreground">Observation period: {v.observation.label} ({v.observation.span_text})</div>
      <div className="text-xs text-muted-foreground">All available historical EPS samples · {fmtNum(v.samples)} samples</div>
    </div>
  );
}

/** ``hostId`` pins the summary to one managed host: that host's own view and allocation, never the environment aggregate or another host. */
export function EpsSummary({ h, hostId, hostName, allocated, viewKey }: { h: EpsHistory; hostId?: string; hostName?: string; allocated?: number | null; viewKey?: string | null }) {
  const [sel, setSel] = useState(h.default ?? h.views[0]?.key);
  const pinned = hostId !== undefined || hostName !== undefined;
  const v = pinned
    ? h.views.find(
        (x) =>
          (hostId != null && x.host_id != null && String(x.host_id) === String(hostId)) ||
          (viewKey != null && (x.key === viewKey || x.host === viewKey)) ||
          (hostName != null && (x.host === hostName || x.key === hostName || (x.host != null && hostName != null && x.host.split(".")[0].toLowerCase() === hostName.split(".")[0].toLowerCase()))) ||
          (hostId != null && (x.host === hostId || x.key === hostId))
      )
    : h.views.find((x) => x.key === sel) ?? h.views[0];
  if (!v) return <div className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground" data-testid="eps-history-host-na">EPS history: Not Available for this host. No pipeline performance files of this host were in the collected bundle(s); the measurements of another host are never shown in its place.</div>;
  const a = v.assessment, thr = v.threshold.value;
  const pk = v.peak_observed ?? a.peak_used ?? v.peak_sampled_average;
  const alloc = pinned ? (allocated ?? null) : h.allocated_total;
  return (
    <div className="space-y-3">
      {!pinned && h.views.length > 1 && <div className="flex items-center gap-2"><span className="label-caps">Host</span><Segmented layoutId="eps-host" items={h.views.map((x) => ({ key: x.key, label: x.key === "environment" ? "Environment" : x.host }))} value={v.key} onChange={setSel} /></div>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Allocated EPS" value={alloc != null ? eps(alloc) : "N/A"} sub={pinned ? (alloc != null ? "allocated to this host in the licence pool" : "no licence pool allocation for this host") : `${h.licensed != null ? `entitlement ${fmtNum(h.licensed)} · ` : ""}${thr != null ? `${v.threshold.basis}: ${fmtNum(thr)}` : "no allocation found"}`} />
        <Kpi label="Latest Observed EPS" value={eps(v.current, 1)} sub={`latest validated sample · ${stamp(v.current_at ?? v.observation.end)}`} />
        <OverallAverage v={v} />
        <Kpi label="Peak EPS" value={eps(pk, 1)} sub={`highest validated 60-second rate${v.peak_observed_at ? ` · ${stamp(v.peak_observed_at)}` : ""}`} tone={a.peak_pct != null && a.peak_pct > 100 ? "critical" : undefined} />
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <CoverageBadge v={v} />
        {v.peak_burst && <span data-testid="eps-burst" title={v.peak_burst.meaning}>Burst in one 60s window: {eps(v.peak_burst.value, 1)}{v.peak_burst.at ? ` · ${stamp(v.peak_burst.at)}` : ""}</span>}
        {v.max_reported && <span data-testid="eps-max-seen" title={v.max_reported.meaning}>Max Seen (monitor lifetime): {eps(v.max_reported.value, 1)}</span>}
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Latest utilization" value={thr ? fmtUsagePct((v.current / thr) * 100) : "n/a"} sub="latest EPS / applicable capacity" />
        <Kpi label="Peak utilization" value={a.peak_pct != null ? fmtUsagePct(a.peak_pct) : "n/a"} sub="peak EPS / applicable capacity" tone={a.peak_pct != null && a.peak_pct >= 100 ? "critical" : a.peak_pct != null && a.peak_pct >= 90 ? "high" : undefined} />
        <Kpi label="Average utilization" value={a.average_pct != null ? fmtUsagePct(a.average_pct) : "n/a"} sub="Overall Average EPS / capacity" />
        <Kpi label="Above threshold" value={thr ? `${v.above.runs} period(s)` : "n/a"} sub={v.above.seconds ? `${v.above.seconds}s in total` : "none in the sampled history"} />
      </div>
      <EpsChart v={v} key={v.key} />
      <CapacityAssessment v={v} alloc={alloc ?? null} />
      <Provenance v={v} />
      <div className="card-surface p-4" data-testid="eps-assessment">
        <div className="flex flex-wrap items-center gap-2"><span className="label-caps">AI licensing assessment</span>{a.scenario && <Badge tone={SCENARIO_TONE[a.scenario]} dot>Scenario {a.scenario} · {a.risk} risk</Badge>}</div>
        <p className="mt-2 text-sm leading-relaxed">{a.recommendation}</p>
        <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-muted-foreground">{a.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>
        <p className="mt-3 border-t pt-3 text-[11px] leading-relaxed text-muted-foreground">Basis: {v.basis}. {v.method}</p>
        {v.threshold.note && <p className="mt-1 text-[11px] text-muted-foreground">{v.threshold.note}</p>}
        {v.threshold.mismatch && <p className="mt-1 text-[11px] text-muted-foreground" data-testid="eps-threshold-mismatch">{v.threshold.mismatch}</p>}
        {v.reconciliation && <p className="mt-1 text-[11px] text-muted-foreground">{v.reconciliation.text}</p>}
        {h.notes.map((n, i) => <p key={i} className="mt-1 text-[11px] text-muted-foreground">{n}</p>)}
      </div>
    </div>
  );
}

export function EpsChart({ v }: { v: EpsHistoryView }) {
  const [period, setPeriod] = useState("all");
  const thr = v.threshold.value;
  const end = new Date(v.observation.end).getTime();
  const secs = v.periods.find((p) => p.key === period)?.seconds ?? null;
  // A point that follows a collection gap is preceded by an empty point, so the line breaks there: a missing interval is a gap, never zero.
  const data = useMemo(() => v.series.filter((p) => secs == null || new Date(p.t).getTime() >= end - secs * 1000).flatMap((p, i) => {
    const ts = new Date(p.t).getTime(), pt = { ts, avg: p.avg as number | null, peak: p.peak, thr };
    return p.gap && i > 0 ? [{ ts: ts - 1, avg: null, peak: null, thr }, pt] : [pt];
  }), [v, secs, end, thr]);
  const metric = v.provenance?.metric_type ?? v.basis;
  const hasGap = data.some((d) => d.avg == null);
  const hasPeak = data.some((d) => d.peak != null);
  const span = v.observation.span_seconds;
  const off = v.periods.filter((p) => !p.enabled);
  return (
    <Section title="EPS Utilization vs License Threshold" description={`${v.host} · ${v.interval.label} · each point is a ${v.interval.rate_window_seconds}-second rate`}>
      <p className="mb-2 text-[11px] text-muted-foreground" data-testid="eps-chart-source">Measurement: {metric}{v.source ? ` · ${v.source}` : ""}. One measurement type per host; the other hosts and the other stages are never drawn on this graph.{hasGap ? " Breaks in the line are periods with no valid samples (gaps, not zero)." : ""}</p>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Segmented layoutId="eps-period" items={v.periods.map((p) => ({ key: p.key, label: p.label }))} value={period} onChange={(k) => { if (v.periods.find((p) => p.key === k)?.enabled) setPeriod(k); }} />
        {off.length > 0 && <span className="text-[11px] text-muted-foreground" data-testid="eps-period-note">Longer periods are unavailable: the collected history covers only {v.observation.span_text}.</span>}
      </div>
      <div className="w-full" style={{ height: 340 }} role="img" aria-label="EPS Utilization vs License Threshold">
        <ResponsiveContainer>
          <ComposedChart data={data} margin={{ left: 0, right: 16, top: 8 }}>
            <CartesianGrid {...gridProps} />
            <XAxis dataKey="ts" type="number" scale="time" domain={["dataMin", "dataMax"]} {...axisProps} tickFormatter={(t) => tick(t, span)} minTickGap={50} />
            <YAxis {...axisProps} tickFormatter={(x) => fmtNum(x)} domain={[0, (m: number) => Math.ceil(Math.max(m, thr ?? 0) * 1.08)]} label={{ value: "Events per second (EPS)", angle: -90, position: "insideLeft", fontSize: 11, fill: "hsl(var(--muted-foreground))" }} />
            <Tooltip content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as { ts: number; avg: number | null; peak: number | null; thr: number | null };
              if (d.avg == null) return null;
              return (<div className="glass rounded-md px-3 py-2 text-xs shadow-xl"><div className="mb-1 font-medium">{dt(d.ts)}</div>
                <div className="mb-1 max-w-[18rem] text-muted-foreground">{v.host} · {metric}</div>
                {d.thr != null && <div style={{ color: PURPLE }}>{v.threshold.basis}: {fmtNum(d.thr)} EPS</div>}
                <div style={{ color: CYAN }}>{v.interval.avg_label}: {fmtNum(d.avg, 1)} EPS</div>
                {d.peak != null && <div style={{ color: BLUE }}>60-Second Peak: {fmtNum(d.peak, 1)} EPS</div>}</div>);
            }} />
            <Legend iconType="plainline" wrapperStyle={{ fontSize: 11 }} />
            {thr != null && <Line type="stepAfter" dataKey="thr" name={`License Threshold (${v.threshold.basis})`} stroke={PURPLE} strokeWidth={2} dot={false} isAnimationActive={false} />}
            <Line type="monotone" dataKey="avg" name={v.interval.avg_label} stroke={CYAN} strokeWidth={2} dot={data.length < 40} isAnimationActive={false} />
            {hasPeak && <Line type="monotone" dataKey="peak" name={v.interval.peak_label ?? "Peak"} stroke={BLUE} strokeWidth={1.5} dot={false} isAnimationActive={false} />}
            {data.length > 10 && <Brush dataKey="ts" height={22} stroke={PURPLE} fill="hsl(var(--card))" travellerWidth={8} tickFormatter={(t) => tick(t, span)} />}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </Section>
  );
}
