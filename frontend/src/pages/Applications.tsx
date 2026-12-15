import { Bot, ChevronDown, ChevronUp, ChevronsUpDown, Search, Server } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { Async, CommentBox, EmptyState, KV, Kpi, PageHeader, RecoList, Section } from "@/components/common";
import { Donut, Legend } from "@/components/charts/ChartKit";
import { Badge, PriorityBadge, SeverityBadge, StatusBadge } from "@/components/ui/badges";
import { Input } from "@/components/ui/primitives";
import { Segmented } from "@/components/ui/tabs";
import { FILTERS, STATUS_LABEL, filterCount, matchesFilter, searchApps, sortApps, statusKey, type AppFilter, type SortDir, type SortKey } from "@/lib/appTable";
import { AppRecommendations } from "@/pages/AppRecommendations";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useApplications, useSaveComment } from "@/lib/queries";
import { cn } from "@/lib/utils";
import type { AppHostDist, AppItem } from "@/types";

const NOT_REPORTED = "Not reported";
// Values are shown exactly as parsed; a missing value is labelled, never replaced by "-", "0 MB" or a guessed host.
export const memText = (a: Pick<AppItem, "memory_mb" | "memory">) => (a.memory_mb != null ? `${a.memory_mb.toLocaleString()} MB` : a.memory ?? NOT_REPORTED);
export const versionText = (a: Pick<AppItem, "version">) => a.version ?? NOT_REPORTED;
export const hostText = (a: Pick<AppItem, "host">) => a.host ?? NOT_REPORTED;
const dateText = (s?: string | null) => (s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : NOT_REPORTED);

const HEALTH_TONE: Record<string, string> = { critical: "critical", error: "critical", high: "critical", warning: "medium", healthy: "ok" };
const HEALTH_LABEL: Record<string, string> = { critical: "Critical", error: "Critical", high: "Critical", warning: "Warning", healthy: "Healthy" };
const BAR_COLOR: Record<string, string> = { critical: "bg-sev-critical", error: "bg-sev-critical", high: "bg-sev-critical", warning: "bg-sev-medium", healthy: "bg-primary" };
const HOST_COLORS = ["#0f62fe", "#8a3ffc", "#007d79", "#ff832b", "#da1e28"];

type Density = "compact" | "comfortable";
const COLS: { key: SortKey; label: string; className?: string }[] = [
  { key: "name", label: "Application" }, { key: "app_id", label: "App ID" }, { key: "version", label: "Version" }, { key: "status", label: "Status" },
  { key: "host", label: "Host" }, { key: "memory", label: "Memory", className: "w-[210px]" }, { key: "health", label: "Health" },
];

function SortTh({ col, sort, dir, onSort }: { col: (typeof COLS)[number]; sort: SortKey; dir: SortDir; onSort: (k: SortKey) => void }) {
  const active = sort === col.key;
  const Icon = !active ? ChevronsUpDown : dir === "asc" ? ChevronUp : ChevronDown;
  return (
    <th scope="col" aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"} className={cn("label-caps select-none", col.className)}>
      <button type="button" onClick={() => onSort(col.key)} className={cn("inline-flex items-center gap-1 hover:text-foreground", active && "text-foreground")} aria-label={`Sort by ${col.label}`}>
        {col.label}<Icon className={cn("size-3", !active && "opacity-40")} />
      </button>
    </th>
  );
}

function MemoryCell({ a, max }: { a: AppItem; max: number }) {
  if (a.memory_mb == null) return <span className="text-xs text-muted-foreground">{memText(a)}</span>;
  const pct = max > 0 ? Math.max(3, Math.round((a.memory_mb / max) * 100)) : 0;
  return (
    <div className="flex items-center gap-2" title={a.memory_source ? `${memText(a)} · source: ${a.memory_source}` : memText(a)}>
      <span className="w-[68px] shrink-0 text-right font-mono text-xs tabular-nums">{memText(a)}</span>
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted" role="progressbar" aria-label={`${a.name} memory relative to the largest application`} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className={cn("h-full rounded-full", BAR_COLOR[a.health.toLowerCase()] ?? "bg-primary")} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function Detail({ a, id, canEdit }: { a: AppItem; id: string; canEdit: boolean }) {
  const save = useSaveComment(id);
  const task = a.task_status ?? NOT_REPORTED;
  return (
    <div className="grid gap-5 lg:grid-cols-[1.1fr_1fr]">
      <div className="space-y-3">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-3">
          {([
            ["Application ID", <span className="font-mono">{a.app_id ?? NOT_REPORTED}</span>, undefined],
            ["Instance ID", <span className="font-mono">{a.instance_id ?? NOT_REPORTED}</span>, undefined],
            ["Version", <span className="font-mono">{versionText(a)}</span>, a.version_source ? `Source: ${a.version_source}` : undefined],
            ["Installed Date", dateText(a.installed_on), undefined],
            ["Installed By", a.installed_by ?? NOT_REPORTED, undefined],
            ["Task Status", task, undefined],
            ["Host", <>{hostText(a)}{a.host_ip ? <span className="ml-1 text-xs text-muted-foreground">{a.host_ip}</span> : null}</>, a.host_source ? `Source: ${a.host_source}` : undefined],
            ["Memory", memText(a), a.memory_source ? `Source: ${a.memory_source}` : undefined],
            ["Raw Status", a.status_raw ?? STATUS_LABEL[statusKey(a)], undefined],
          ] as [string, React.ReactNode, string | undefined][]).map(([k, v, tip]) => (
            <div key={k} className="min-w-0" title={tip}><dt className="label-caps">{k}</dt><dd className="break-words font-medium">{v}</dd></div>
          ))}
        </dl>
        <KV label="Observation">{a.observation}</KV>
        {a.issues.length > 0 && <KV label="Detected issues"><ul className="space-y-1">{a.issues.map((i, k) => <li key={k} className="flex items-start gap-2 text-sm"><SeverityBadge severity={i.severity} /><span className="mt-0.5">{i.observation}</span></li>)}</ul></KV>}
        {a.last_error && <KV label="Errors"><code className="block whitespace-pre-wrap rounded bg-muted px-2 py-1.5 text-xs">{a.last_error}</code></KV>}
      </div>
      <div className="space-y-3">
        {a.recommendation.length > 0 && <KV label="Recommendation"><RecoList items={a.recommendation} /></KV>}
        {a.issues.length > 0 && <KV label="Impact">{a.impact}</KV>}
        <KV label="IBM best practice">{a.best_practice}</KV>
        <CommentBox value={a.comment ?? ""} readOnly={!canEdit} onSave={(text) => save.mutateAsync({ type: "application", key: a.id, text })} />
      </div>
    </div>
  );
}

function AppTable({ items, all, id, canEdit }: { items: AppItem[]; all: AppItem[]; id: string; canEdit: boolean }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<AppFilter>("all");
  const [sort, setSort] = useState<SortKey>("health");
  const [dir, setDir] = useState<SortDir>("asc");
  const [density, setDensity] = useState<Density>("compact");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const maxMem = Math.max(0, ...all.map((a) => a.memory_mb ?? 0));
  const rows = useMemo(() => sortApps(searchApps(items.filter((a) => matchesFilter(a, filter)), q), sort, dir), [items, q, filter, sort, dir]);
  const onSort = (k: SortKey) => { if (k === sort) setDir(dir === "asc" ? "desc" : "asc"); else { setSort(k); setDir(k === "memory" ? "desc" : "asc"); } };
  const toggle = (k: string) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const cell = density === "compact" ? "[&>td]:px-3 [&>td]:py-1" : "[&>td]:px-4 [&>td]:py-3";
  return (
    <Section title="Installed applications" description={`${rows.length} of ${items.length} applications · click a row for details`} bodyClassName="p-0" data-testid="app-table-section"
      actions={<div className="flex flex-wrap items-center gap-2">
        <div className="relative w-56"><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
          <Input aria-label="Search applications" placeholder="Search name, ID, version, host…" className="pl-8" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <Segmented layoutId="app-density" value={density} onChange={(v) => setDensity(v as Density)} items={[{ key: "compact", label: "Compact" }, { key: "comfortable", label: "Comfortable" }]} />
      </div>}>
      <div className="flex flex-wrap gap-1.5 border-b px-3 py-2" role="group" aria-label="Application filters">
        {FILTERS.map((f) => { const on = filter === f.key; return (
          <button key={f.key} type="button" aria-pressed={on} onClick={() => setFilter(f.key)}
            className={cn("rounded-full border px-3 py-0.5 text-xs font-medium transition-colors", on ? "border-primary bg-primary/10 text-foreground" : "text-muted-foreground hover:text-foreground")}>
            {f.label} <span className="tabular-nums opacity-70">{filterCount(all, f.key)}</span></button>); })}
      </div>
      {rows.length === 0 ? <div className="p-4"><EmptyState title="No applications match" description="Try a different search term or filter." /></div> : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] text-sm" aria-label="Installed applications" data-density={density}>
            <thead className="sticky top-0 bg-card"><tr className="border-b text-left [&>th]:px-3 [&>th]:py-2"><th className="w-8" aria-label="Expand" />{COLS.map((c) => <SortTh key={c.key} col={c} sort={sort} dir={dir} onSort={onSort} />)}</tr></thead>
            <tbody>
              {rows.map((a) => { const isOpen = open.has(a.id); return (
                <Fragment key={a.id}>
                  <tr data-testid="app-row" data-open={isOpen} className={cn("cursor-pointer border-b hover:bg-accent/40", cell, isOpen && "bg-accent/30")} onClick={() => toggle(a.id)}>
                    <td className="w-8"><button type="button" aria-expanded={isOpen} aria-label={`${isOpen ? "Collapse" : "Expand"} ${a.name}`} className="text-muted-foreground" onClick={(e) => { e.stopPropagation(); toggle(a.id); }}>
                      <ChevronDown className={cn("size-4 transition-transform", isOpen && "rotate-180")} /></button></td>
                    <td className="font-medium">{a.name}</td>
                    <td className="font-mono text-xs">{a.app_id ?? NOT_REPORTED}</td>
                    <td className="font-mono text-xs">{versionText(a)}{a.latest_version && a.latest_version !== a.version && <span className="ml-1 text-sev-medium">→ {a.latest_version}</span>}</td>
                    <td><StatusBadge status={STATUS_LABEL[statusKey(a)] ?? a.status} /></td>
                    <td className="text-xs">{hostText(a)}</td>
                    <td><MemoryCell a={a} max={maxMem} /></td>
                    <td><div className="flex items-center gap-1.5"><Badge tone={HEALTH_TONE[a.health.toLowerCase()] ?? "ok"} dot>{HEALTH_LABEL[a.health.toLowerCase()] ?? a.health}</Badge>{a.priority && a.priority !== "-" ? <PriorityBadge priority={a.priority} /> : null}</div></td>
                  </tr>
                  {isOpen && <tr className="border-b bg-muted/20" data-testid="app-detail"><td /><td colSpan={COLS.length} className="px-4 py-4"><Detail a={a} id={id} canEdit={canEdit} /></td></tr>}
                </Fragment>); })}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

export default function Applications() {
  const { id, canEdit } = useAssessmentCtx();
  const q = useApplications(id, true);
  return (
    <div>
      <PageHeader title="Application Analysis" description="QRadar App Framework assessment: inventory, version currency, hosting architecture, memory allocation, and operational health from installed applications and qappmanager." />
      <Async q={q} rows={2}>
        {(d) => {
          const dist: AppHostDist[] = d.host_distribution ?? Object.entries(d.by_host || {}).map(([host, count]) => ({ host, count }));
          const risk = d.high_risk ?? d.error + (d.degraded || 0);
          const m = d.memory;
          return (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                <Kpi label="Installed Applications" value={d.total} />
                <Kpi label="Running" value={d.running} tone="ok" />
                <Kpi label="Stopped" value={d.stopped} tone="unknown" />
                <Kpi label="Error" value={d.error} tone={d.error ? "critical" : undefined} />
                <Kpi label="High Risk" value={risk} tone={risk ? "critical" : undefined} />
              </div>

              <AppTable items={d.items} all={d.items} id={id} canEdit={canEdit} />

              {d.reco?.available && <AppRecommendations reco={d.reco} />}

              <div className="grid gap-4 lg:grid-cols-[1.3fr_1fr_1fr]">
                <Section title="AI Application Assessment" actions={<Bot className="size-4 text-primary" />} bodyClassName="py-3">
                  {d.assessment && d.assessment.length > 0
                    ? <ul className="space-y-1">{d.assessment.map((l, i) => <li key={i} className="flex gap-2 text-sm"><span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" /><span>{l}</span></li>)}</ul>
                    : <p className="text-sm leading-relaxed text-foreground/90">{d.ai_summary || `${d.total} applications detected across the App Framework deployment. ${d.running} applications are operational.`}</p>}
                </Section>
                <Section title="Memory allocation" description={m?.source ? `Source: ${m.source}` : undefined} bodyClassName="py-3">
                  {m && m.total_mb != null ? (
                    <dl className="space-y-1.5 text-sm">
                      <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Total Application Memory</dt><dd className="font-mono font-semibold tabular-nums">{m.total_mb.toLocaleString()} MB</dd></div>
                      <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Average Memory</dt><dd className="font-mono font-semibold tabular-nums">{(m.average_mb ?? 0).toLocaleString()} MB</dd></div>
                      <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Largest App</dt><dd className="min-w-0 truncate text-right font-semibold" title={m.largest?.name}>{m.largest ? `${m.largest.name} (${m.largest.memory_mb.toLocaleString()} MB)` : "—"}</dd></div>
                    </dl>
                  ) : <div className="text-sm text-muted-foreground">No memory allocation was reported for these applications.</div>}
                </Section>
                <Section title="App Host Distribution" description={Object.entries(d.by_role ?? {}).map(([r, n]) => `${r}: ${n}`).join("   ") || undefined} bodyClassName="py-3">
                  <div className="grid grid-cols-[84px_1fr] items-center gap-3">
                    <Donut height={84} data={dist.filter((h) => h.count).map((h) => ({ name: h.host, value: h.count }))} colors={HOST_COLORS} />
                    <div className="space-y-1.5">
                      <Legend items={dist.map((h, i) => ({ name: h.host, value: `${h.count}${h.role ? ` · ${h.role}` : ""}`, color: HOST_COLORS[i % HOST_COLORS.length]! }))} />
                      {dist.some((h) => (h.unhealthy ?? 0) > 0) && <div className="flex items-center gap-1 text-xs text-sev-medium"><Server className="size-3" />{dist.reduce((n, h) => n + (h.unhealthy ?? 0), 0)} need attention</div>}
                    </div>
                  </div>
                </Section>
              </div>
            </div>
          );
        }}
      </Async>
    </div>
  );
}
