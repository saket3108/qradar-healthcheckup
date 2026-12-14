import { Server } from "lucide-react";
import { useState } from "react";
import { Async, Disclosure, EmptyState, Kpi, PageHeader, Section } from "@/components/common";
import { HostStatusBadge, TopProblematicHosts } from "@/components/hosts";
import { Meter } from "@/components/charts/gauges";
import { Badge, SeverityBadge } from "@/components/ui/badges";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useHosts } from "@/lib/queries";
import { scoreColor } from "@/lib/utils";
import type { CpuTopology, HostDimensionKey, HostRecord } from "@/types";

const DIM_LABEL: Record<HostDimensionKey, string> = { cpu: "CPU", memory: "Memory", storage: "Storage", deployment: "Deployment", notifications: "Notifications", applications: "Applications", ha: "High Availability", license: "Licence", services: "Services" };
const DIM_ORDER = Object.keys(DIM_LABEL) as HostDimensionKey[];
const ts = (v: string | null | undefined) => (v ? v.slice(0, 16).replace("T", " ") : "-");
const dimTone = (score: number | null, status: string) => (score == null ? "neutral" : status === "critical" ? "critical" : status === "warning" ? "medium" : "ok");

export function HostsTable({ hosts, onSelect }: { hosts: HostRecord[]; onSelect?: (h: string) => void }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" aria-label="Managed host health">
        <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3">{["Host", "Role", "Health Score", "Status", "Critical Findings", "Warnings"].map((h) => <th key={h} className="label-caps">{h}</th>)}</tr></thead>
        <tbody>
          {hosts.map((h) => (
            <tr key={h.hostname} className="border-b last:border-0 align-top [&>td]:py-2.5 [&>td]:pr-3" data-testid={`host-row-${h.hostname}`}>
              <td><button type="button" className="font-medium text-primary hover:underline" onClick={() => onSelect?.(h.hostname)}>{h.hostname}</button>
                <div className="text-xs text-muted-foreground">{h.ip ?? "no IP"}</div></td>
              <td>{h.role_name ?? h.role ?? "-"}</td>
              <td className="tabular-nums">{h.score == null ? <span className="text-muted-foreground">n/a</span> : <span className="font-semibold" style={{ color: scoreColor(h.score) }}>{h.score}</span>}</td>
              <td><HostStatusBadge status={h.status} /></td>
              <td className="tabular-nums">{h.critical_findings.length}</td>
              <td className="tabular-nums">{h.warnings.length}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const NA_BUNDLE = "Not Available in Bundle";

/** Logical CPUs, sockets, cores per socket and threads per core stay separate (48 logical CPUs are not 48 cores). */
function cpuTopology(t?: CpuTopology | null): string | null {
  if (!t) return null;
  const bits = [t.cpus != null && `${t.cpus} logical CPU(s)`, t.sockets != null && `${t.sockets} socket(s)`, t.cores_per_socket != null && `${t.cores_per_socket} core(s) per socket`, t.threads_per_core != null && `${t.threads_per_core} thread(s) per core`].filter(Boolean);
  return bits.length ? bits.join(" · ") : null;
}

function HostDetail({ h }: { h: HostRecord }) {
  const c = h.cpu_data, m = h.memory_data;
  return (
    <div className="space-y-5" data-testid={`host-detail-${h.hostname}`}>
      <p className="text-xs text-muted-foreground">
        {[["IP", h.ip], ["Host ID", h.host_id], ["Managed host ID", h.managed_host_id], ["Version", h.version], ["Appliance", h.appliance_type], ["Platform", h.platform], ["Hypervisor", h.hypervisor], ["Hardware Type", h.hardware_class ?? NA_BUNDLE], ["Virtualization", h.virtualization_technology ?? NA_BUNDLE], ["CPU", h.hardware.cpu != null ? `${h.hardware.cpu} ${h.platform === "Virtual Machine" ? "vCPU" : h.platform === "Physical Appliance" ? "cores" : "CPU"}` : null], ["RAM", h.hardware.ram_gb != null ? `${h.hardware.ram_gb} GB` : null]].filter(([, v]) => v != null && v !== "").map(([k, v]) => `${k} ${v}`).join(" · ")}
        {cpuTopology(h.cpu_topology) && <span className="block" data-testid="host-cpu-topology">CPU topology: {cpuTopology(h.cpu_topology)}</span>}
        {h.bundle === "not_collected" && " · No logs or performance data were collected from this host."}
      </p>
      {h.correlations.length > 0 && <div className="space-y-2">{h.correlations.map((x, i) => (
        <div key={i} className="rounded-md border border-sev-high/30 bg-sev-high/10 px-3 py-2 text-sm"><span className="label-caps">Host correlation</span><div className="font-medium">{x.conclusion}</div><div className="text-xs text-muted-foreground">{x.evidence}</div></div>))}</div>}
      <div className="grid gap-2 sm:grid-cols-3" aria-label="Health dimensions">
        {DIM_ORDER.map((k) => { const d = h.dimensions[k]; return (
          <div key={k} className="rounded-lg border p-3" title={d.summary}>
            <div className="flex items-center justify-between text-xs"><span className="label-caps">{DIM_LABEL[k]}</span><Badge tone={dimTone(d.score, d.status)}>{d.score == null ? (d.status === "n/a" ? "n/a" : "not measured") : d.score}</Badge></div>
            {d.score != null && <Meter className="mt-2" value={d.score} color={scoreColor(d.score)} />}
            <p className="mt-2 text-xs text-muted-foreground">{d.summary}</p>
          </div>); })}
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <div className="rounded-lg border p-3 text-sm"><div className="label-caps mb-1">CPU</div>
          {c.measured ? <p>Average <b>{c.avg}%</b> · p95 <b>{c.p95 ?? "n/a"}%</b> · peak <b>{c.peak}%</b> · saturation (≥90%) {c.saturation_pct}% of samples</p> : <p className="text-muted-foreground">Not measured.</p>}</div>
        <div className="rounded-lg border p-3 text-sm"><div className="label-caps mb-1">Memory</div>
          {m.measured ? <p>Used <b>{m.avg ?? "n/a"}%</b>{m.used_gb != null && ` (${m.used_gb} GB)`}{m.available_gb != null && ` · available ${m.available_gb} GB`} · swap {m.swap_pct ?? "n/a"}%{m.pressure ? " · active swap-out (pressure)" : ""}</p> : <p className="text-muted-foreground">Not measured.</p>}</div>
      </div>
      {h.storage_rows.length > 0 && <div><div className="label-caps mb-1">Storage</div>
        <table className="w-full text-sm" aria-label={`Storage of ${h.hostname}`}><thead><tr className="border-b text-left [&>th]:py-1.5 [&>th]:pr-3">{["Filesystem", "Used", "Free", "Status"].map((x) => <th key={x} className="label-caps">{x}</th>)}</tr></thead>
          <tbody>{h.storage_rows.filter((r) => r.key).map((r) => <tr key={r.mount} className="border-b last:border-0 [&>td]:py-1.5 [&>td]:pr-3"><td className="font-mono text-xs">{r.mount}</td><td className="tabular-nums">{r.use_pct.toFixed(0)}%</td><td className="tabular-nums">{r.free_gb.toFixed(1)} GB</td>
            <td><Badge tone={r.status === "critical" ? "critical" : r.status === "warning" ? "medium" : "ok"}>{r.status}</Badge></td></tr>)}</tbody></table></div>}
      {h.service_rows.some((r) => r.expected || r.state !== "not_observed") && <div><div className="label-caps mb-1">Services</div>
        <table className="w-full text-sm" aria-label={`Services of ${h.hostname}`}><thead><tr className="border-b text-left [&>th]:py-1.5 [&>th]:pr-3">{["Service", "State", "Restarts", "Errors", "Status"].map((x) => <th key={x} className="label-caps">{x}</th>)}</tr></thead>
          <tbody>{h.service_rows.filter((r) => r.expected || r.state !== "not_observed").map((r) => <tr key={r.service} className="border-b last:border-0 [&>td]:py-1.5 [&>td]:pr-3" title={r.reason ?? undefined}><td className="font-mono text-xs">{r.service}</td><td>{r.state.replace("_", " ")}</td>
            <td className="tabular-nums">{r.restarts}</td><td className="tabular-nums">{r.errors}</td><td><Badge tone={r.status === "critical" ? "critical" : r.status === "warning" ? "medium" : "ok"}>{r.status}</Badge></td></tr>)}</tbody></table></div>}
      {h.log_findings.length > 0 && <div><div className="label-caps mb-1">qradar.log / qradar.error</div>
        <table className="w-full text-sm" aria-label={`Log errors of ${h.hostname}`}><thead><tr className="border-b text-left [&>th]:py-1.5 [&>th]:pr-3">{["Category", "Count", "First", "Last", "Severity"].map((x) => <th key={x} className="label-caps">{x}</th>)}</tr></thead>
          <tbody>{h.log_findings.map((l) => <tr key={l.category} className="border-b last:border-0 [&>td]:py-1.5 [&>td]:pr-3"><td>{l.label}</td><td className="tabular-nums">{l.count.toLocaleString()}</td><td>{ts(l.first)}</td><td>{ts(l.last)}</td><td><SeverityBadge severity={l.severity} /></td></tr>)}</tbody></table></div>}
      {h.eps && <p className="text-sm"><span className="label-caps">EPS </span>current <b>{h.eps.current ?? "n/a"}</b> · average <b>{h.eps.average ?? "n/a"}</b> · peak <b>{h.eps.peak ?? "n/a"}</b> <span className="text-xs text-muted-foreground">({h.eps.source})</span></p>}
      {h.applications.length > 0 && <p className="text-sm"><span className="label-caps">Applications </span>{h.applications.map((a) => `${a.name} (${a.status ?? "unknown"})`).join(", ")}</p>}
      {(h.critical_findings.length > 0 || h.warnings.length > 0) && <div className="space-y-1 text-sm">
        {h.critical_findings.map((f, i) => <div key={`c${i}`}><Badge tone="critical">Critical</Badge> <b>{f.title}</b> — {f.detail}</div>)}
        {h.warnings.map((f, i) => <div key={`w${i}`}><Badge tone="medium">Warning</Badge> <b>{f.title}</b> — {f.detail}</div>)}</div>}
      {h.recommendations.length > 0 && <div><div className="label-caps mb-1">Host-specific recommendations</div>
        <ul className="space-y-2 text-sm">{h.recommendations.map((r, i) => <li key={i} className="rounded-md border p-2.5"><div className="flex flex-wrap items-center gap-2"><span className="font-semibold">{r.host}</span><SeverityBadge severity={r.severity} /><span className="text-muted-foreground">{r.issue}</span></div>
          <div className="mt-1"><span className="label-caps">Recommendation </span>{r.recommendation}</div><div><span className="label-caps">Reason </span>{r.reason}</div></li>)}</ul></div>}
      {h.timeline.length > 0 && <div><div className="label-caps mb-1">Host timeline</div>
        <ol className="space-y-1 border-l pl-4 text-sm">{h.timeline.map((e, i) => <li key={i}><span className="tabular-nums text-muted-foreground">{ts(e.ts)}</span> — {e.event}</li>)}</ol></div>}
    </div>
  );
}

export default function Hosts() {
  const { id } = useAssessmentCtx();
  const q = useHosts(id, true);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div>
      <PageHeader title="Managed Host Health" description="The environment and every managed host assessed separately: CPU, memory, storage, deployment, notifications, applications, HA, licence and services." />
      <Async q={q} rows={3}>
        {({ hosts: z }) => {
          if (!z.available) return <EmptyState icon={<Server />} title="No managed hosts identified" description="The deployment topology did not list any managed host in this bundle." />;
          const s = z.summary;
          return (
            <div className="space-y-8">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
                <Kpi label="Total hosts" value={s.total} sub={`${s.collected} with collected data`} />
                <Kpi label="Healthy" value={s.healthy} tone="ok" />
                <Kpi label="Warning" value={s.warning} tone={s.warning ? "medium" : undefined} />
                <Kpi label="Critical" value={s.critical} tone={s.critical ? "critical" : undefined} />
                <Kpi label="Average host score" value={s.average_score ?? "n/a"} sub={s.unknown ? `${s.unknown} not assessed` : undefined} />
              </div>
              <Section title="Top Problematic Hosts" description="The managed hosts most likely to be causing issues, worst first."><TopProblematicHosts s={s} /></Section>
              <Section title="Host Health Overview" description="Select a host to see its evidence, correlations, recommendations and timeline."><HostsTable hosts={z.hosts} onSelect={(h) => setOpen(h)} /></Section>
              <Section title="Host Details">
                <div className="space-y-2">
                  {z.hosts.map((h) => (
                    <Disclosure key={h.hostname} open={open === h.hostname} onToggle={() => setOpen(open === h.hostname ? null : h.hostname)}
                      header={<div className="flex flex-wrap items-center gap-3"><span className="font-semibold">{h.hostname}</span><span className="text-xs text-muted-foreground">{h.role_name}</span><HostStatusBadge status={h.status} />
                        <span className="text-xs tabular-nums text-muted-foreground">{h.score == null ? "no score" : `score ${h.score}`}</span></div>}>
                      <HostDetail h={h} />
                    </Disclosure>
                  ))}
                </div>
              </Section>
              {z.notes.length > 0 && <Section title="Notes"><ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">{z.notes.map((t, i) => <li key={i}>{t}</li>)}</ul></Section>}
            </div>
          );
        }}
      </Async>
    </div>
  );
}
