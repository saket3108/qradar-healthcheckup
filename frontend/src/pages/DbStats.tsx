import { ArrowDown, ArrowUp, ArrowUpDown, Download, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Async, EmptyState, Kpi, PageHeader, Section } from "@/components/common";
import { ChartTooltip, Donut, Legend, PALETTE, axisProps, gridProps } from "@/components/charts/ChartKit";
import { Badge } from "@/components/ui/badges";
import { Input } from "@/components/ui/primitives";
import { Segmented } from "@/components/ui/tabs";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useDbStats } from "@/lib/queries";
import { cn } from "@/lib/utils";
import type { DbBloatRow, DbStats, DbTable } from "@/types";

const CLASS_TONE: Record<string, string> = { Critical: "critical", High: "high", Moderate: "medium", Healthy: "ok" };
const CLASS_COLOR: Record<string, string> = { Critical: "#fa4d56", High: "#ff832b", Moderate: "#f1c21b", Healthy: "#42be65" };
const PRIO_TONE: Record<string, string> = { Critical: "critical", High: "high", Medium: "medium", Low: "low", Informational: "info" };
const AV_TONE: Record<string, string> = { review: "medium", below_trigger: "info", unknown: "low", recent: "ok", no_dead_tuples: "ok" };
const PAGE = 25;
const SIZE_COLOR = "#4589ff";

export const sizeText = (mb: number) => (mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb.toLocaleString(undefined, { maximumFractionDigits: 1 })} MB`);

export function toCsv(header: string[], rows: (string | number | null)[][]): string {
  const q = (v: string | number | null) => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  return [header, ...rows].map((r) => r.map(q).join(",")).join("\n");
}
function download(name: string, csv: string) {
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a"); a.href = url; a.download = name; a.click(); URL.revokeObjectURL(url);
}

type Col<T> = { key: string; label: string; get: (r: T) => string | number | null; align?: "right"; render?: (r: T) => React.ReactNode };

function DataTable<T extends { table: string }>({ rows, cols, name, aria, filters, initialSort }: {
  rows: T[]; cols: Col<T>[]; name: string; aria: string; filters?: { key: string; label: string; test: (r: T) => boolean }[]; initialSort: { key: string; dir: 1 | -1 };
}) {
  const [q, setQ] = useState(""); const [sort, setSort] = useState(initialSort); const [page, setPage] = useState(0); const [f, setF] = useState("all");
  const view = useMemo(() => {
    const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
    const flt = filters?.find((x) => x.key === f);
    let out = rows.filter((r) => (!flt || flt.test(r)) && terms.every((t) => r.table.toLowerCase().includes(t) || cols.some((c) => String(c.get(r) ?? "").toLowerCase().includes(t))));
    const col = cols.find((c) => c.key === sort.key);
    if (col) out = [...out].sort((a, b) => { const x = col.get(a), y = col.get(b); if (x == null) return 1; if (y == null) return -1; return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y))) * sort.dir; });
    return out;
  }, [rows, q, sort, f, cols, filters]);
  const pages = Math.max(1, Math.ceil(view.length / PAGE)); const cur = Math.min(page, pages - 1); const shown = view.slice(cur * PAGE, cur * PAGE + PAGE);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
        <div className="relative w-64"><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" /><Input aria-label={`Search ${aria}`} placeholder="Search table name..." value={q} onChange={(e) => { setQ(e.target.value); setPage(0); }} className="pl-8" /></div>
        {filters && <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter">{[{ key: "all", label: "All", test: () => true }, ...filters].map((x) => (
          <button key={x.key} type="button" aria-pressed={f === x.key} onClick={() => { setF(x.key); setPage(0); }}
            className={cn("rounded-full border px-2.5 py-1 text-xs transition-colors hover:bg-muted", f === x.key && "border-primary/50 bg-primary/10 font-medium text-foreground")}>{x.label} <span className="text-muted-foreground">{rows.filter((r) => x.test(r)).length.toLocaleString()}</span></button>))}</div>}
        <button type="button" onClick={() => download(`${name}.csv`, toCsv(cols.map((c) => c.label), view.map((r) => cols.map((c) => c.get(r)))))}
          className="ml-auto inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-muted"><Download className="size-3.5" />Export CSV</button>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] text-sm" aria-label={aria}>
          <thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2">{cols.map((c) => (
            <th key={c.key} scope="col" aria-sort={sort.key === c.key ? (sort.dir === 1 ? "ascending" : "descending") : "none"} className={cn("label-caps", c.align === "right" && "text-right")}>
              <button type="button" onClick={() => { setSort((s) => ({ key: c.key, dir: s.key === c.key ? (s.dir === 1 ? -1 : 1) : -1 })); setPage(0); }} className="inline-flex items-center gap-1 hover:text-foreground">
                {c.label}{sort.key === c.key ? (sort.dir === 1 ? <ArrowUp className="size-3" /> : <ArrowDown className="size-3" />) : <ArrowUpDown className="size-3 opacity-40" />}</button></th>))}</tr></thead>
          <tbody>{shown.map((r, i) => <tr key={`${r.table}-${i}`} className="border-b hover:bg-muted/40 [&>td]:px-4 [&>td]:py-1.5" data-testid={`${name}-row`}>{cols.map((c) => <td key={c.key} className={cn(c.align === "right" && "text-right tabular-nums")}>{c.render ? c.render(r) : c.get(r)}</td>)}</tr>)}
            {!shown.length && <tr><td colSpan={cols.length} className="px-4 py-6 text-center text-muted-foreground">No tables match.</td></tr>}</tbody>
        </table>
      </div>
      <div className="flex items-center justify-between px-4 py-2.5 text-xs text-muted-foreground">
        <span data-testid={`${name}-count`}>{view.length.toLocaleString()} tables · page {cur + 1} of {pages}</span>
        <div className="flex gap-1.5">
          <button type="button" disabled={cur === 0} onClick={() => setPage(cur - 1)} className="rounded-md border px-2.5 py-1 hover:bg-muted disabled:opacity-40">Previous</button>
          <button type="button" disabled={cur >= pages - 1} onClick={() => setPage(cur + 1)} className="rounded-md border px-2.5 py-1 hover:bg-muted disabled:opacity-40">Next</button>
        </div>
      </div>
    </div>
  );
}

function BarCard({ title, data, unit, color }: { title: string; data: { name: string; value: number; fill?: string }[]; unit: string; color?: string }) {
  return (
    <Section title={title} bodyClassName="py-3">
      <div style={{ height: Math.max(220, data.length * 22 + 30) }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} layout="vertical" margin={{ left: 8, right: 36, top: 4, bottom: 4 }}>
            <CartesianGrid {...gridProps} horizontal={false} vertical />
            <XAxis type="number" {...axisProps} />
            <YAxis type="category" dataKey="name" width={170} {...axisProps} interval={0} tickFormatter={(v: string) => (v.length > 26 ? `${v.slice(0, 25)}…` : v)} />
            <Tooltip content={<ChartTooltip unit={unit} />} cursor={{ fill: "hsl(var(--muted) / .4)" }} />
            <Bar dataKey="value" radius={[0, 3, 3, 0]} isAnimationActive={false}>{data.map((d, i) => <Cell key={i} fill={d.fill ?? color ?? SIZE_COLOR} />)}</Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Section>
  );
}

const avCols: Col<DbBloatRow>[] = [
  { key: "table", label: "Table", get: (r) => r.table },
  { key: "live", label: "Live Tuples (est.)", get: (r) => r.live, align: "right", render: (r) => r.live.toLocaleString() },
  { key: "dead", label: "Dead Tuples (est.)", get: (r) => r.dead, align: "right", render: (r) => r.dead.toLocaleString() },
  { key: "trig", label: "Est. Trigger", get: (r) => r.vacuum_trigger, align: "right", render: (r) => r.vacuum_trigger.toLocaleString() },
  { key: "av", label: "Last Autovacuum", get: (r) => r.last_autovacuum ?? "None recorded" },
  { key: "an", label: "Last Autoanalyze", get: (r) => r.last_autoanalyze ?? "None recorded" },
  { key: "st", label: "Review Status", get: (r) => r.av_label, render: (r) => <Badge tone={AV_TONE[r.av_status]}>{r.av_label}</Badge> },
  { key: "why", label: "Reason", get: (r) => r.av_reason },
];

function AutovacuumEvidence({ d }: { d: DbStats }) {
  const w = d.thresholds?.autovacuum_window_days ?? 7;
  const rows = useMemo(() => d.bloat.filter((r) => r.material && (r.no_recent_autovacuum || r.av_status === "unknown")), [d.bloat]);
  if (!rows.length) return null;
  const s = d.summary;
  return (
    <details className="rounded-lg border bg-card" data-testid="autovacuum-evidence">
      <summary className="cursor-pointer select-none px-4 py-3 text-sm font-medium">
        Autovacuum evidence · {s.vacuum_review.toLocaleString()} requiring vacuum review · {s.no_recent_autovacuum.toLocaleString()} without recent autovacuum (last {w} days)
        {s.autovacuum_unknown > 0 && <> · {s.autovacuum_unknown.toLocaleString()} unknown</>}
      </summary>
      <p className="border-t px-4 py-2 text-xs text-muted-foreground">
        The estimated trigger uses the PostgreSQL defaults (50 rows plus 20% of the estimated live rows). The collected data contains neither the server's autovacuum settings, table-level overrides nor the last manual vacuum,
        so these tables are indicators for review, not confirmed maintenance failures.
      </p>
      <DataTable rows={rows} cols={avCols} name="autovacuum-evidence-table" aria="Autovacuum evidence" initialSort={{ key: "dead", dir: -1 }}
        filters={[{ key: "review", label: "Vacuum review", test: (r) => r.av_status === "review" }, { key: "below", label: "Below estimated trigger", test: (r) => r.av_status === "below_trigger" }, { key: "unknown", label: "Unknown", test: (r) => r.av_status === "unknown" }]} />
    </details>
  );
}

function Overview({ d }: { d: DbStats }) {
  const s = d.summary; const w = d.thresholds?.autovacuum_window_days ?? 7;
  const top15 = d.tables.slice(0, 15).map((t) => ({ name: t.table, value: Math.round(t.mb * 10) / 10 }));
  const bloat15 = d.top_bloated.slice(0, 15).map((r) => ({ name: r.table, value: Math.round(r.bloat_pct * 10) / 10, fill: CLASS_COLOR[r.rating] }));
  const top8 = d.tables.slice(0, 8); const rest = Math.max((s.db_mb ?? 0) - top8.reduce((a, t) => a + t.mb, 0), 0);
  const pie = [...top8.map((t) => ({ name: t.table, value: Math.round(t.mb) })), ...(rest > 0 ? [{ name: "Others", value: Math.round(rest) }] : [])];
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Kpi label="Total QRadar DB Size" value={s.db_size_text ?? "Not reported"} tone={s.db_severity === "critical" ? "critical" : s.db_severity === "medium" ? "medium" : "ok"} sub={s.db_severity === "info" ? "Healthy (under 20 GB)" : s.db_severity === "medium" ? "20-100 GB" : "Over 100 GB"} />
        <Kpi label="Total Tables" value={s.total_tables.toLocaleString()} />
        <Kpi label="Bloat Tables" value={s.bloated_tables.toLocaleString()} sub={`${s.over_20} above 20% · ${s.over_30} above 30%`} tone={s.over_20 ? "high" : "ok"} />
        <Kpi label="Large Tables > 500 MB" value={s.large_tables} sub={s.large_tables ? `${s.large_share_pct}% of database` : "None"} />
        <Kpi label="Tables Without Recent Autovacuum" value={s.no_recent_autovacuum} sub={`none recorded in the last ${w} days${s.autovacuum_unknown ? ` · ${s.autovacuum_unknown} unknown` : ""}`} tone={s.no_recent_autovacuum ? "low" : "ok"} />
        <Kpi label="Tables Requiring Vacuum Review" value={s.vacuum_review} sub="dead tuples above the estimated trigger" tone={s.vacuum_review ? "medium" : "ok"} />
      </div>
      <Section title="PSQL Database Analysis" bodyClassName="py-3"><ul className="space-y-1">{d.executive_summary.map((l, i) => <li key={i} className="flex gap-2 text-sm"><span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" /><span>{l}</span></li>)}</ul></Section>
      <AutovacuumEvidence d={d} />
      <div className="grid gap-4 lg:grid-cols-2">
        <BarCard title="Top 15 Tables by Size" data={top15} unit=" MB" />
        <BarCard title="Top 15 Bloated Tables (Bloat %)" data={bloat15} unit="%" />
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_1.4fr]">
        <Section title="Database Growth Usage" description="Top tables' contribution to database size" bodyClassName="py-3">
          <div className="grid items-center gap-4 sm:grid-cols-[1fr_1.3fr]"><Donut data={pie} centerLabel="Database" centerValue={s.db_size_text ?? ""} height={220} colors={pie.map((p, i) => (p.name === "Others" ? "#8d8d8d" : PALETTE[i % PALETTE.length]))} />
            <Legend items={pie.map((p, i) => ({ name: p.name, value: `${sizeText(p.value)} (${(((p.value) / (s.db_mb || 1)) * 100).toFixed(0)}%)`, color: p.name === "Others" ? "#8d8d8d" : PALETTE[i % PALETTE.length] }))} /></div>
        </Section>
        <Section title="Findings and recommendations" bodyClassName="p-0">
          <ul className="divide-y" aria-label="Recommendations">{d.recommendations.map((r, i) => <li key={i} className="flex items-start gap-3 px-4 py-2 text-sm"><Badge tone={PRIO_TONE[r.priority]} className="mt-0.5 w-24 justify-center">{r.priority}</Badge><span>{r.text}</span></li>)}</ul>
        </Section>
      </div>
      {d.actions.length > 0 && (
        <Section title="Suggested actions" description="Recommendations only. This tool never runs VACUUM or REINDEX; run them in a maintenance window after a backup." bodyClassName="py-3">
          <ul className="space-y-1.5" aria-label="Suggested statements">{d.actions.map((a, i) => <li key={i} className="flex flex-wrap items-baseline gap-x-3 text-sm"><code className="rounded bg-muted px-2 py-0.5 font-mono text-xs">{a.statement}</code><span className="text-muted-foreground">{a.reason}</span></li>)}</ul>
        </Section>
      )}
    </div>
  );
}

const sizeCols: Col<DbTable>[] = [
  { key: "table", label: "Table", get: (r) => r.table }, { key: "schema", label: "Schema", get: (r) => r.schema },
  { key: "mb", label: "Size MB", get: (r) => r.mb, align: "right", render: (r) => <span title={r.size_text}>{r.mb.toLocaleString(undefined, { maximumFractionDigits: 3 })}</span> },
  { key: "pct", label: "% of DB", get: (r) => r.pct_of_db, align: "right", render: (r) => `${r.pct_of_db.toFixed(2)}%` },
];
const bloatCols: Col<DbBloatRow>[] = [
  { key: "table", label: "Table", get: (r) => r.table }, { key: "live", label: "Live Tuples", get: (r) => r.live, align: "right", render: (r) => r.live.toLocaleString() },
  { key: "dead", label: "Dead Tuples", get: (r) => r.dead, align: "right", render: (r) => r.dead.toLocaleString() },
  { key: "bloat", label: "Bloat %", get: (r) => r.bloat_pct, align: "right", render: (r) => <span className="inline-flex items-center justify-end gap-2"><span className="h-1.5 w-16 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full" style={{ width: `${Math.min(100, r.bloat_pct)}%`, background: CLASS_COLOR[r.rating] }} /></span>{r.bloat_pct.toFixed(1)}%</span> },
  { key: "class", label: "Rating", get: (r) => r.rating, render: (r) => <span title={r.material ? undefined : "Small table: under 1,000 rows and 1 MB, so the percentage is not material"}><Badge tone={CLASS_TONE[r.rating]}>{r.rating}</Badge></span> },
  { key: "vac", label: "Last Autovacuum", get: (r) => r.last_autovacuum ?? "Never", render: (r) => <span className={cn(r.vacuum_review && "text-sev-medium")} title={r.vacuum_review ? r.av_reason : undefined}>{r.last_autovacuum ?? "Never"}</span> },
  { key: "an", label: "Last Analyze", get: (r) => r.last_autoanalyze ?? "Never" },
];

export default function DbStatsPage() {
  const { id } = useAssessmentCtx();
  const q = useDbStats(id, true);
  const [tab, setTab] = useState("overview");
  return (
    <div>
      <PageHeader title="PSQL DB Stats" description="QRadar PostgreSQL size, table size and bloat from q_db_size, q_table_size and q_table_bloat, with consultant recommendations. The same analysis is included in the PDF, DOCX and PPTX reports." />
      <Async q={q} rows={2}>
        {(d) => {
          if (!d.available) return <EmptyState title="No PostgreSQL statistics" description="The collected bundle did not contain DB_Text/q_db_size, q_table_size or q_table_bloat." />;
          return (
            <div className="space-y-4">
              <Segmented layoutId="dbstats-tabs" value={tab} onChange={setTab} items={[{ key: "overview", label: "Overview" }, { key: "sizes", label: `Table Sizes (${d.tables.length.toLocaleString()})` }, { key: "bloat", label: `Table Bloat (${d.bloat.length.toLocaleString()})` }]} />
              {tab === "overview" && <Overview d={d} />}
              {tab === "sizes" && <Section title="Table Sizes" bodyClassName="p-0"><DataTable rows={d.tables} cols={sizeCols} name="table-sizes" aria="Table sizes" initialSort={{ key: "mb", dir: -1 }}
                filters={[{ key: "large", label: "Over 500 MB", test: (r) => r.large }, { key: "gt10", label: "Over 10 MB", test: (r) => r.mb > 10 }, { key: "empty", label: "Empty", test: (r) => r.mb === 0 }]} /></Section>}
              {tab === "bloat" && <Section title="Table Bloat" description="Tables under 1,000 rows and 1 MB are listed but are not rated above Moderate: a few dead rows give a high percentage with no real cost." bodyClassName="p-0">
                <DataTable rows={d.bloat} cols={bloatCols} name="table-bloat" aria="Table bloat" initialSort={{ key: "bloat", dir: -1 }}
                  filters={[{ key: "crit", label: "Critical", test: (r) => r.rating === "Critical" && r.material }, { key: "high", label: "High", test: (r) => r.rating === "High" && r.material }, { key: "mod", label: "Moderate", test: (r) => r.rating === "Moderate" && r.material }, { key: "noav", label: "No recent autovacuum", test: (r) => r.no_recent_autovacuum && r.material }, { key: "review", label: "Vacuum review", test: (r) => r.vacuum_review && r.material }]} /></Section>}
            </div>
          );
        }}
      </Async>
    </div>
  );
}
