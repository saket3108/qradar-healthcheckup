import { Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Async, CommentBox, EmptyState, Kpi, PageHeader, Section } from "@/components/common";
import { ChartTooltip, Donut, Legend, PALETTE, TreemapChart, axisProps, gridProps } from "@/components/charts/ChartKit";
import { Badge, SeverityBadge, StatusBadge } from "@/components/ui/badges";
import { Input } from "@/components/ui/primitives";
import { Segmented } from "@/components/ui/tabs";
import { FILTERS, applyFilter, filterCount, searchSources, type FilterKey } from "@/lib/logsourceSearch";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useComments, useLogSourceAnalysis, useSaveComment } from "@/lib/queries";
import { fmtDate, fmtNum, sevColor, timeAgo } from "@/lib/utils";
import type { CoalescingSummary, LogSourceRow, LogSourceSummary, WcAgent, WinCollectSummary } from "@/types";

export const PROTOCOL_GROUPS = ["Syslog", "TCP Syslog", "UDP Syslog", "TLS Syslog", "WinCollect", "JDBC", "SNMP", "SMB", "SFTP", "FTP", "Log File", "LEEF", "CEF", "REST API", "AWS", "Amazon S3", "CloudWatch", "Azure", "Office365", "Microsoft Graph", "OPSEC", "Cisco eStreamer", "NetFlow", "sFlow", "JFlow", "Universal DSM", "Raw TCP/UDP", "Security Directory Server", "SEM"];

export function generalRecommendation(ls: LogSourceSummary): string {
  const out: string[] = [];
  if (ls.groups?.length) {
    out.push(...ls.groups.filter((g) => g.severity !== "low").slice(0, 6).map((g) => g.recommendation));
    const top = ls.top_eps.slice(0, 3);
    if (top.length) out.push(`The highest-volume sources are ${top.map((t) => `${t.name} (${fmtNum(t.eps)} EPS)`).join(", ")}; review them for noise reduction and event coalescing.`);
    if (!ls.groups.some((g) => g.severity !== "low")) out.unshift("All log sources are reporting as expected.");
    return out.join("\n");
  }
  if (ls.error) out.push(`Investigate the ${ls.error} log source(s) in error state: verify credentials, network reachability and protocol configuration, then re-enable them.`);
  if (ls.silent_count) out.push(`${ls.silent_count} enabled log source(s) have stopped sending events. Confirm the source is still forwarding and add log source inactivity alerts.`);
  if (ls.unparsed_types) out.push(`${ls.unparsed_types} log source type(s) show parsing or unknown-event symptoms. Validate DSM versions and consider custom DSM extensions.`);
  if (ls.disabled) out.push(`Review ${ls.disabled} disabled log source(s) and remove those no longer required to simplify the deployment.`);
  const top = ls.top_eps.slice(0, 3);
  if (top.length) out.push(`The highest-volume sources are ${top.map((t) => `${t.name} (${fmtNum(t.eps)} EPS)`).join(", ")}; review them for noise reduction and event coalescing.`);
  out.push("Follow IBM guidance: keep log source names consistent, group by log source extension, and periodically audit sources against the asset inventory.");
  return out.join("\n");
}
export function wincollectRecommendation(wc: WinCollectSummary): string {
  const out: string[] = [];
  if (wc.outdated) out.push(`Upgrade the ${wc.outdated} outdated WinCollect agent(s) to ${wc.latest_seen ?? "the latest supported version"} using the WinCollect agent update workflow.`);
  if (wc.communication_problems.length) out.push(`Resolve connectivity for ${wc.communication_problems.length} agent(s) not checking in (verify service state, firewall rules on TCP 514/8413 and certificate validity).`);
  if (wc.config_issues.length) out.push(`Fix configuration errors reported by ${wc.config_issues.length} agent(s) and redeploy the agent configuration from the Console.`);
  if (wc.standalone) out.push(`Consider migrating ${wc.standalone} standalone agent(s) to managed mode so configuration and upgrades are centrally controlled.`);
  if (!out.length) out.push("WinCollect agents are healthy. Continue to review versions quarterly.");
  return out.join("\n");
}

function useRecoComment(id: string, key: string, fallback: string) {
  const c = useComments(id);
  const save = useSaveComment(id);
  const type = key === "wincollect-recommendation" ? "wincollect" : "logsource";
  const stored = c.data?.find((x) => x.target_type === type && x.target_key === key)?.text;
  return { value: stored ?? fallback, save: (text: string) => save.mutateAsync({ type, key, text }), loading: c.isLoading, edited: stored != null };
}

function ProtocolCharts({ ls }: { ls: LogSourceSummary }) {
  const [view, setView] = useState("bar");
  const [by, setBy] = useState<"count" | "eps">("count");
  const data = useMemo(() => ls.protocols.map((p) => ({ name: p.name, value: by === "count" ? p.count : p.eps, count: p.count, eps: p.eps })), [ls.protocols, by]);
  return (
    <Section title="Protocol analysis" description="Log sources grouped by integration protocol"
      actions={<div className="flex gap-2"><Segmented layoutId="proto-by" value={by} onChange={(v) => setBy(v as "count" | "eps")} items={[{ key: "count", label: "Count" }, { key: "eps", label: "EPS" }]} />
        <Segmented layoutId="proto-view" value={view} onChange={setView} items={[{ key: "bar", label: "Bar" }, { key: "pie", label: "Pie" }, { key: "tree", label: "Treemap" }]} /></div>}>
      {data.length === 0 ? <EmptyState title="No protocol data" /> : view === "bar" ? (
        <div className="h-[300px]" role="img" aria-label="Log sources by protocol"><ResponsiveContainer><BarChart data={data} margin={{ left: -10, right: 8 }}>
          <CartesianGrid {...gridProps} /><XAxis dataKey="name" {...axisProps} interval={0} angle={-25} textAnchor="end" height={60} /><YAxis {...axisProps} />
          <Tooltip content={<ChartTooltip />} cursor={{ fill: "hsl(var(--accent))" }} /><Bar dataKey="value" name={by === "count" ? "Log sources" : "EPS"} radius={[6, 6, 0, 0]}>{data.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Bar>
        </BarChart></ResponsiveContainer></div>
      ) : view === "pie" ? (
        <div className="grid items-center gap-4 sm:grid-cols-[1fr_260px]"><Donut height={280} data={data.map((d) => ({ name: d.name, value: d.value }))} centerLabel={by === "count" ? "Log sources" : "EPS"} /><Legend items={data.map((d, i) => ({ name: d.name, value: d.value, color: PALETTE[i % PALETTE.length]! }))} /></div>
      ) : <TreemapChart data={data.map((d) => ({ name: d.name, size: d.value }))} height={300} />}
    </Section>
  );
}

const SEV_TONE: Record<string, string> = { critical: "critical", high: "high", medium: "medium", low: "info", healthy: "ok" };
function HealthScoreCard({ ls }: { ls: LogSourceSummary }) {
  const hs = ls.health_score;
  if (!hs) return null;
  const tone = hs.score == null ? "neutral" : hs.score >= 90 ? "ok" : hs.score >= 75 ? "medium" : hs.score >= 50 ? "high" : "critical";
  return (
    <div className="card-surface flex flex-wrap items-center gap-4 p-4" data-testid="ls-health-score">
      <div><div className="label-caps">Log source health score</div>
        <div className="mt-1 text-4xl font-semibold tabular-nums" style={{ color: `hsl(var(--${tone === "neutral" ? "muted-foreground" : tone === "ok" ? "sev-ok" : `sev-${tone}`}))` }}>{hs.score ?? "n/a"}<span className="text-base text-muted-foreground">/100</span></div></div>
      <div className="min-w-[200px] flex-1 text-sm"><div className="font-medium">{hs.label}</div><div className="text-xs text-muted-foreground">{hs.basis}. Scale: 100 all healthy · 90 minor · 75 moderate · 50 significant · 25 critical.</div></div>
    </div>
  );
}

function ProtocolBadge({ s }: { s: LogSourceRow }) {
  const tip = s.protocol_group === "Unknown" ? "Protocol could not be determined from the bundle" : `${s.protocol_method} · ${s.protocol_table ?? "metadata"} · ${s.protocol_confidence}% confidence${s.protocol_id ? ` · protocol id ${s.protocol_id}` : ""}`;
  return <span title={tip} className="cursor-help text-xs">{s.protocol}<span className="ml-1 text-[10px] text-muted-foreground">{s.protocol_confidence}%</span></span>;
}

const COAL_TONE: Record<string, string> = { Enabled: "ok", Disabled: "medium", "Not Available": "neutral" };
function CoalescingBadge({ value }: { value?: string }) { const v = value ?? "Not Available"; return <Badge tone={COAL_TONE[v] ?? "neutral"}>{v}</Badge>; }
const RISK_TONE: Record<string, string> = { critical: "critical", high: "high", medium: "medium", low: "info", healthy: "ok" };

function CoalescingSection({ co }: { co: CoalescingSummary }) {
  return (
    <Section title="Event Coalescing Analysis" description={`Source: ${co.source}`}>
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-6" data-testid="coalescing-cards">
          <Kpi label="Total Log Sources" value={fmtNum(co.total)} /><Kpi label="Coalescing Enabled" value={fmtNum(co.enabled)} tone="ok" />
          <Kpi label="Coalescing Disabled" value={fmtNum(co.disabled)} tone="medium" /><Kpi label="Coalescing Not Available" value={fmtNum(co.not_available)} />
          <Kpi label="High EPS Sources Without Coalescing" value={fmtNum(co.high_eps_disabled)} tone={co.high_eps_disabled ? "critical" : "ok"} sub={`> ${co.high_eps_threshold} EPS`} />
        </div>
        {co.storage_optimization_score != null && <p className="text-xs text-muted-foreground">Storage Optimization Score: <span className="font-semibold tabular-nums text-foreground">{co.storage_optimization_score}/100</span></p>}
        <div className="space-y-1.5 rounded-lg border bg-muted/30 p-3 text-sm" aria-label="Event coalescing assessment">
          <p className="label-caps">Event Coalescing Assessment</p>
          {co.ai_findings.map((t, i) => <p key={i}>{t}</p>)}
          {co.storage_correlation && <p className="font-medium">{co.storage_correlation}</p>}
          {co.retention_correlation && <p className="font-medium">{co.retention_correlation}</p>}
        </div>
        {co.top_risk.length > 0 && (
          <div><p className="label-caps mb-2">High Volume Sources Without Coalescing</p>
            <div className="overflow-x-auto rounded-lg border"><table className="w-full text-sm" aria-label="High volume sources without coalescing">
              <thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2">{["Log Source", "EPS", "Coalescing", "Risk"].map((h) => <th key={h} className="label-caps">{h}</th>)}</tr></thead>
              <tbody>{co.top_risk.map((t) => <tr key={`${t.id}-${t.name}`} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2" title={t.recommendation}>
                <td className="font-medium">{t.name}</td><td className="tabular-nums">{fmtNum(t.eps, 0)} EPS</td><td><CoalescingBadge value={t.coalescing_status} /></td>
                <td><Badge tone={RISK_TONE[t.severity] ?? "neutral"}>{t.risk}</Badge></td></tr>)}</tbody></table></div></div>
        )}
        {co.recommendations.length > 0 && <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">{co.recommendations.map((r, i) => <li key={i}>{r}</li>)}</ul>}
      </div>
    </Section>
  );
}

const PAGE = 50;
function Inventory({ sources, truncated }: { sources: LogSourceRow[]; truncated: boolean }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<FilterKey>("all");
  const [limit, setLimit] = useState(PAGE);
  const rows = useMemo(() => applyFilter(searchSources(sources, q), filter), [sources, q, filter]);
  const shown = rows.slice(0, limit);
  return (
    <Section title="Log source inventory" description={`${rows.length} of ${sources.length} log sources${truncated ? " (inventory capped)" : ""}`}
      actions={<div className="relative w-64"><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
        <Input aria-label="Search log sources" placeholder="Search name, type, protocol, host, IP, status…" className="pl-8" value={q} onChange={(e) => { setQ(e.target.value); setLimit(PAGE); }} /></div>}
      bodyClassName="p-0">
      <div className="flex flex-wrap gap-1.5 border-b p-3" role="group" aria-label="Log source filters">
        {FILTERS.map((f) => { const on = filter === f.key; return (
          <button key={f.key} type="button" aria-pressed={on} onClick={() => { setFilter(f.key); setLimit(PAGE); }}
            className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${on ? "border-primary bg-primary/10 text-foreground" : "text-muted-foreground hover:text-foreground"}`}>
            {f.label} <span className="tabular-nums opacity-70">{filterCount(sources, f.key)}</span></button>); })}
      </div>
      {rows.length === 0 ? <div className="p-4"><EmptyState title="No log sources match" description="Try a different search term or filter." /></div> : (
        <div className="overflow-x-auto"><table className="w-full min-w-[1060px] text-sm" aria-label="Log sources">
          <thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2.5">{["Name", "Identifier", "Type", "Protocol", "Status", "Severity", "EPS", "Coalescing", "Last event", "Collector", "Issue"].map((h) => <th key={h} className="label-caps">{h}</th>)}</tr></thead>
          <tbody>{shown.map((p) => <tr key={p.id} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2 hover:bg-accent/40">
            <td className="font-medium">{p.name}</td><td className="font-mono text-xs">{p.target_host ?? p.identifier ?? "—"}</td><td className="max-w-[200px] truncate text-muted-foreground" title={p.type}>{p.type}</td>
            <td><ProtocolBadge s={p} /></td><td><StatusBadge status={p.status} /></td><td><Badge tone={SEV_TONE[p.severity] ?? "neutral"}>{p.severity}</Badge></td>
            <td className="tabular-nums">{fmtNum(p.eps, 1)}</td><td><CoalescingBadge value={p.coalescing_status} /></td><td className="text-xs" title={fmtDate(p.last_event)}>{p.last_event ? timeAgo(p.last_event) : "never"}</td>
            <td className="text-xs">{p.host ?? "—"}</td><td className="max-w-[260px] text-xs text-muted-foreground">{p.issue || "—"}</td></tr>)}</tbody></table></div>
      )}
      {rows.length > shown.length && <div className="border-t p-3 text-center"><button type="button" className="text-xs font-medium text-primary hover:underline" onClick={() => setLimit((l) => l + PAGE * 4)}>Show more ({rows.length - shown.length} remaining)</button></div>}
    </Section>
  );
}

function FindingGroups({ ls }: { ls: LogSourceSummary }) {
  if (!ls.groups?.length) return null;
  return (
    <Section title="Findings" description="Grouped by problem and protocol, generated from the actual log source data">
      <ul className="space-y-2">{ls.groups.slice(0, 12).map((g) => (
        <li key={g.key} className="flex items-start gap-3 rounded-lg border p-3 text-sm"><Badge tone={SEV_TONE[g.severity] ?? "neutral"}>{g.severity}</Badge>
          <div><div className="font-medium">{g.title}</div><div className="text-xs text-muted-foreground">{g.action}</div>
            {g.sources.length > 0 && <div className="mt-1 text-xs text-muted-foreground" title={g.sources.join(", ")}>{g.sources.slice(0, 4).join(", ")}{g.count > 4 ? ` +${g.count - 4} more` : ""}</div>}</div></li>))}</ul>
    </Section>
  );
}

function LogSourcePart({ ls, id, canEdit }: { ls: LogSourceSummary; id: string; canEdit: boolean }) {
  const reco = useRecoComment(id, "general-recommendation", generalRecommendation(ls));
  const [sev, setSev] = useState("all");
  const rows = ls.problematic.filter((p) => sev === "all" || p.severity === sev);
  return (
    <div className="space-y-6">
      <HealthScoreCard ls={ls} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
        <Kpi label="Total" value={fmtNum(ls.total)} /><Kpi label="Healthy" value={fmtNum(ls.healthy ?? ls.enabled)} tone="ok" /><Kpi label="Warning" value={fmtNum(ls.warning ?? 0)} tone="medium" />
        <Kpi label="Critical" value={fmtNum(ls.critical ?? ls.error)} tone="critical" /><Kpi label="Disabled" value={fmtNum(ls.disabled)} /><Kpi label="Unknown" value={fmtNum(ls.unknown)} />
        <Kpi label="Total EPS" value={fmtNum(ls.total_eps)} /><Kpi label="Average EPS" value={fmtNum(ls.average_eps, 1)} sub="per log source" />
      </div>
      {ls.unknown_protocols && ls.unknown_protocols.count > 0 && <p role="note" className="text-xs text-muted-foreground">{ls.unknown_protocols.count} log source(s) have a protocol that could not be determined: {ls.unknown_protocols.reasons.map((r) => r.reason).join(" | ")}</p>}
      {ls.coalescing?.available && <CoalescingSection co={ls.coalescing} />}
      {ls.sources && <Inventory sources={ls.sources} truncated={!!ls.sources_truncated} />}
      <FindingGroups ls={ls} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Top EPS sources" bodyClassName="p-0"><table className="w-full text-sm"><thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2"><th className="label-caps">Name</th><th className="label-caps">Type</th><th className="label-caps">Protocol</th><th className="label-caps text-right">EPS</th></tr></thead>
          <tbody>{ls.top_eps.slice(0, 10).map((t) => <tr key={t.name} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2"><td className="font-medium">{t.name}</td><td className="text-muted-foreground">{t.type}</td><td>{t.protocol}</td><td className="text-right tabular-nums">{fmtNum(t.eps, 1)}</td></tr>)}</tbody></table></Section>
        <ProtocolCharts ls={ls} />
      </div>
      <Section title="Problematic log sources" description={`${ls.problematic.length} flagged · ${ls.silent_count} silent`}
        actions={<Segmented layoutId="prob-sev" value={sev} onChange={setSev} items={[{ key: "all", label: "All" }, { key: "critical", label: "Critical" }, { key: "high", label: "High" }, { key: "medium", label: "Medium" }]} />} bodyClassName="overflow-x-auto p-0">
        {rows.length === 0 ? <div className="p-4"><EmptyState title="No problematic log sources" /></div> : (
          <table className="w-full min-w-[820px] text-sm"><thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2.5">{["Name", "Type", "Protocol", "Status", "EPS", "Last event received", "Severity", "Reason"].map((h) => <th key={h} className="label-caps">{h}</th>)}</tr></thead>
            <tbody>{rows.map((p) => <tr key={p.id} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2.5 hover:bg-accent/40"><td className="font-medium">{p.name}</td><td className="text-muted-foreground">{p.type}</td><td className="text-xs">{p.protocol}</td><td><StatusBadge status={p.status} /></td>
              <td className="tabular-nums">{fmtNum(p.eps, 1)}</td><td className="text-xs" title={fmtDate(p.last_event)}>{timeAgo(p.last_event)}</td><td><SeverityBadge severity={p.severity} /></td><td className="max-w-[260px] text-xs text-muted-foreground">{p.reasons.join("; ")}</td></tr>)}</tbody></table>
        )}
      </Section>
      <Section title="General recommendation" description="AI-generated from the analysis above. Edit it to tailor the message for your customer."><CommentBox label="Recommendation (editable)" value={reco.value} readOnly={!canEdit} onSave={reco.save} /></Section>
    </div>
  );
}

function AgentTable({ title, rows, empty }: { title: string; rows: WcAgent[]; empty: string }) {
  return (
    <Section title={title} description={`${rows.length} agent${rows.length === 1 ? "" : "s"}`} bodyClassName="max-h-[320px] overflow-auto p-0">
      {rows.length === 0 ? <div className="p-4 text-sm text-muted-foreground">{empty}</div> : (
        <table className="w-full text-sm"><thead className="sticky top-0 bg-card"><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2"><th className="label-caps">Agent</th><th className="label-caps">IP</th><th className="label-caps">Version</th><th className="label-caps">Last check-in</th><th className="label-caps">Detail</th></tr></thead>
          <tbody>{rows.map((a) => <tr key={a.id} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2"><td className="font-medium">{a.name}</td><td className="font-mono text-xs">{a.ip ?? "—"}</td><td>{a.version ?? "—"}</td><td className="text-xs">{timeAgo(a.last_checkin)}</td><td className="text-xs text-muted-foreground">{a.reason ?? a.config_error ?? a.status}</td></tr>)}</tbody></table>
      )}
    </Section>
  );
}

function WinCollectPart({ wc, id, canEdit }: { wc: WinCollectSummary; id: string; canEdit: boolean }) {
  const reco = useRecoComment(id, "wincollect-recommendation", wincollectRecommendation(wc));
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Kpi label="Total agents" value={fmtNum(wc.total)} /><Kpi label="Managed" value={fmtNum(wc.managed)} tone="ok" /><Kpi label="Standalone" value={fmtNum(wc.standalone)} /><Kpi label="Unmanaged" value={fmtNum(wc.unmanaged)} tone="medium" /><Kpi label="Disconnected" value={fmtNum(wc.disconnected)} tone="critical" />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Version distribution" description={wc.latest_seen ? `Latest version seen: ${wc.latest_seen}` : undefined}>
          <div className="h-[260px]" role="img" aria-label="WinCollect version distribution"><ResponsiveContainer><BarChart data={wc.versions} margin={{ left: -10 }}>
            <CartesianGrid {...gridProps} /><XAxis dataKey="version" {...axisProps} /><YAxis {...axisProps} allowDecimals={false} /><Tooltip content={<ChartTooltip />} cursor={{ fill: "hsl(var(--accent))" }} />
            <Bar dataKey="count" name="Agents" radius={[6, 6, 0, 0]}>{wc.versions.map((v, i) => <Cell key={i} fill={v.version === wc.latest_seen ? sevColor("ok") : sevColor("high")} />)}</Bar></BarChart></ResponsiveContainer></div>
        </Section>
        <Section title="Agent health"><div className="grid items-center gap-4 sm:grid-cols-2"><Donut data={[{ name: "Connected", value: wc.connected }, { name: "Disconnected", value: wc.disconnected }, { name: "Error", value: wc.error }].filter((d) => d.value)} centerLabel="Agents" colors={[sevColor("ok"), sevColor("high"), sevColor("critical")]} />
          <Legend items={[{ name: "Connected", value: wc.connected, color: sevColor("ok") }, { name: "Disconnected", value: wc.disconnected, color: sevColor("high") }, { name: "Error", value: wc.error, color: sevColor("critical") }, { name: "Outdated version", value: wc.outdated, color: sevColor("medium") }]} /></div></Section>
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        <AgentTable title="Old versions" rows={wc.old_versions} empty="All agents run a current version." />
        <AgentTable title="Communication problems" rows={wc.communication_problems} empty="All agents are checking in." />
        <AgentTable title="Configuration issues" rows={wc.config_issues} empty="No configuration errors reported." />
        <AgentTable title="Deployment problems" rows={wc.deployment_problems} empty="No deployment problems detected." />
      </div>
      <Section title="WinCollect recommendations" description="Generated from agent data. Editable."><CommentBox label="Recommendation (editable)" value={reco.value} readOnly={!canEdit} onSave={reco.save} /></Section>
    </div>
  );
}

export default function LogSources() {
  const { id, canEdit } = useAssessmentCtx();
  const q = useLogSourceAnalysis(id, true);
  const [tab, setTab] = useState("ls");
  return (
    <div>
      <PageHeader title="Log Source Analysis" description="Collection health, protocol mix and WinCollect agent status."
        actions={<Segmented layoutId="ls-tab" value={tab} onChange={setTab} items={[{ key: "ls", label: "Log sources" }, { key: "wc", label: "WinCollect", badge: q.data ? <Badge tone="neutral">{q.data.wincollect.total}</Badge> : undefined }]} />} />
      <Async q={q} rows={3}>{(d) => (tab === "ls" ? <LogSourcePart ls={d.logsources} id={id} canEdit={canEdit} /> : <WinCollectPart wc={d.wincollect} id={id} canEdit={canEdit} />)}</Async>
    </div>
  );
}
