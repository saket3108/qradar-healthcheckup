import { Cpu, HardDrive, MemoryStick, Network as NetIcon, RefreshCw, Server } from "lucide-react";
import { Async, Kpi, PageHeader, Section } from "@/components/common";
import { Meter } from "@/components/charts/gauges";
import { LicenseGauge, usagePct } from "@/components/license";
import { Donut, Legend, PALETTE } from "@/components/charts/ChartKit";
import { Badge, StatusBadge } from "@/components/ui/badges";
import { OffenseSummaryCard } from "@/components/offenses";
import { RetentionOverview } from "@/components/retention";
import { ComplianceBars, SizingStatusBadge } from "@/components/sizing";
import { HostStatusBadge, TopProblematicHosts } from "@/components/hosts";
import { Link } from "react-router-dom";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useOverview, usePerformance } from "@/lib/queries";
import { fmtBytes, fmtDate, fmtNum, scoreColor, sevColor, UNABLE } from "@/lib/utils";
import { consoleHost, consoleHosting, NOT_DETERMINED } from "@/lib/hosting";
import type { Environment, OverviewValidation, PerfHost, TopoNode, ValidatedField, Virtualization } from "@/types";

const Row = ({ k, v }: { k: string; v: React.ReactNode }) => (
  <div className="flex items-center justify-between gap-3 border-b py-2 text-sm last:border-0"><span className="text-muted-foreground">{k}</span><span className="text-right font-medium">{v ?? "—"}</span></div>
);

/** One plain "Field: Value" row. The source, section and reason stay in the hover text; nothing else is rendered. */
function VRow({ f, k, na = UNABLE }: { f?: ValidatedField; k: string; na?: string }) {
  const ok = f?.status === "validated";
  const tip = f ? `Source: ${f.source ?? "none"}${f.record ? `\nRecord: ${f.record}` : ""}${f.detail?.section ? `\nSection: ${String(f.detail.section)}` : ""}${!ok && f.reason ? `\nReason: ${f.reason}` : ""}` : "No validation data";
  return (
    <div className="flex items-center justify-between gap-3 border-b py-2 text-sm last:border-0" title={tip} data-testid={`env-${k}`}>
      <span className="text-muted-foreground">{k}</span>
      <span className="text-right font-medium">{ok ? f!.display : <span className="text-muted-foreground">{f?.display ?? na}</span>}</span>
    </div>
  );
}

/** Hypervisor row: the Console's own evidence-based classification (Physical Hardware, a named hypervisor, or Not Determined). */
function HypervisorRow({ v, consoleId }: { v?: Virtualization; consoleId?: string | number | null }) {
  const text = consoleHosting(v, consoleId);
  const c = consoleHost(v, consoleId);
  const tip = c?.source ? `Source: ${c.source}${c.record ? `\nEvidence: ${c.record}` : ""}` : "No host-specific hardware evidence";
  return (
    <div className="flex items-center justify-between gap-3 border-b py-2 text-sm last:border-0" title={tip} data-testid="env-Hypervisor">
      <span className="text-muted-foreground">Hypervisor</span>
      <span className="text-right font-medium">{text === NOT_DETERMINED ? <span className="text-muted-foreground">{text}</span> : text}</span>
    </div>
  );
}

function EnvCard({ e }: { e: Environment }) {
  const F = e.validation?.fields ?? {};
  const ver = F.version?.status === "validated" && e.version_source ? { ...F.version, display: `${F.version.display} (${e.version_source})` } : F.version;
  const NA = "Not Available";
  return (
    <Section title="Environment information">
      <VRow k="QRadar version" f={ver} /><VRow k="Fix pack" f={F.fix_pack} /><VRow k="Build" f={F.build} /><VRow k="Operating system" f={F.os} />
      <VRow k="Deployment type" f={F.deployment_type} /><VRow k="Installation type" f={F.install_type} na={NA} /><VRow k="Appliance Model" f={F.appliance_model} na={NA} />
      <VRow k="CPU Architecture" f={F.cpu_architecture} na={NA} /><VRow k="Hardware Type" f={F.hardware_class} na={NA} />
      <HypervisorRow v={e.validation?.virtualization} consoleId={e.validation?.hosts?.console_id} />
      <VRow k="Console count" f={F.console_count} /><VRow k="Managed hosts" f={F.managed_hosts} /><VRow k="App hosts" f={F.app_hosts} />
      {e.supported_line === false && <div role="alert" className="mt-2"><Badge tone="critical">Version is outside the supported QRadar 7.4 or later line</Badge></div>}
    </Section>
  );
}

function AuditPanel({ v }: { v?: OverviewValidation }) {
  if (!v) return null;
  return (
    <Section title="Overview Data Validation" description="Every Overview value must be traced to a bundle file and validated before it is shown or exported">
      <ul className="grid gap-x-6 gap-y-1 sm:grid-cols-2" aria-label="Overview data validation">
        {v.audit.map((a) => (
          <li key={a.key} className="flex items-start gap-2 border-b py-1.5 text-sm last:border-0" title={a.ok ? `Source: ${a.source ?? "n/a"}` : a.reason ?? ""} data-testid={`audit-${a.key}`}>
            <span aria-label={a.ok ? "validated" : "not validated"} className={a.ok ? "text-emerald-600" : "text-red-600"}>{a.ok ? "✅" : "❌"}</span>
            <span className="flex-1"><span className="font-medium">{a.label}</span><span className="block text-xs text-muted-foreground">{a.ok ? `${a.display} · ${Math.round(a.confidence * 100)}% · ${a.source ?? ""}` : `${UNABLE}${a.reason ? ` - ${a.reason}` : ""}`}</span></span>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Appliances({ nodes, perf }: { nodes: TopoNode[]; perf?: Record<string, PerfHost> }) {
  return (
    <Section title="Appliance information" description="Per managed host" bodyClassName="overflow-x-auto p-0">
      <table className="w-full min-w-[800px] text-sm" data-testid="appliance-table">
        <thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2.5"><th className="label-caps w-[26%]">Hostname</th><th className="label-caps w-[16%]">IP address</th><th className="label-caps">Role</th><th className="label-caps">CPU</th><th className="label-caps">RAM</th><th className="label-caps">Disk</th><th className="label-caps">Managed host ID</th><th className="label-caps">Status</th></tr></thead>
        <tbody>
          {nodes.map((n) => {
            const hw = Object.values(perf ?? {}).find((p) => p.identity.hostname === n.hostname)?.hardware;
            const cpu = n.cpu_cores ?? hw?.cpus, mem = n.memory_bytes ?? hw?.memory_bytes, disk = n.disk_bytes ?? hw?.disk_bytes;
            return (
              <tr key={n.id} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2.5 hover:bg-accent/40">
                <td className="font-medium">{n.hostname}</td><td className="font-mono text-xs">{n.ip ?? "—"}</td><td><Badge tone="primary">{n.role}</Badge></td>
                <td className="tabular-nums">{cpu ? `${cpu} cores` : "—"}</td><td className="tabular-nums">{fmtBytes(mem, 0)}</td><td className="tabular-nums">{fmtBytes(disk, 1)}</td>
                <td className="font-mono text-xs">{n.id}</td><td><StatusBadge status={n.status} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Section>
  );
}

export default function Overview() {
  const { id } = useAssessmentCtx();
  const q = useOverview(id, true);
  const perf = usePerformance(id, true);
  return (
    <div>
      <PageHeader title="Overview" description="Environment, licensing and summaries across every analysed dataset." />
      <Async q={q} rows={3}>
        {(o) => {
          const lic = o.licensing, ls = o.logsources, wc = o.wincollect, ap = o.applications, au = o.autoupdate;
          const sev = o.scores.overall.severity_totals;
          const hosts = Object.values(perf.data?.hosts ?? {});
          const avg = (f: (h: PerfHost) => number | null | undefined) => { const v = hosts.map(f).filter((x): x is number => typeof x === "number"); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
          const cpuAvg = avg((h) => h.sar_summary.cpu?.avg), memAvg = avg((h) => h.sar_summary.memory?.avg), swapAvg = avg((h) => h.sar_summary.swap?.avg);
          const diskMax = hosts.flatMap((h) => h.df.map((d) => d.use_pct)).reduce((a, b) => Math.max(a, b), 0);
          const rx = avg((h) => h.sar_summary.network?.rx_kBps_avg), tx = avg((h) => h.sar_summary.network?.tx_kBps_avg);
          return (
            <div className="space-y-6">
              <div className="grid gap-4 lg:grid-cols-2"><EnvCard e={o.environment} />
                <Section title="License information" description={lic.expiry_days != null ? `${lic.license_type ?? "License"} ${lic.expiry_days < 0 ? "expired" : `expires in ${lic.expiry_days} days`} (${fmtDate(lic.expiry, false)})` : undefined}>
                  <div className="grid grid-cols-2 gap-2">
                    <LicenseGauge m={lic.eps} />
                    <LicenseGauge m={lic.fpm} />
                  </div>
                  <div className="mt-3 grid grid-cols-3 gap-3 border-t pt-3 text-center">
                    <div><div className="label-caps">App framework</div><div className="mt-1 font-semibold">{lic.app_framework.licensed ?? "—"}</div></div>
                    <div><div className="label-caps">EPS usage</div><div className="mt-1 font-semibold tabular-nums">{usagePct(lic.eps)}</div></div>
                    <div><div className="label-caps">FPM usage</div><div className="mt-1 font-semibold tabular-nums">{usagePct(lic.fpm)}</div></div>
                  </div>
                </Section>
              </div>

              <AuditPanel v={o.environment.validation} />

              <Appliances nodes={o.topology.nodes} perf={perf.data?.hosts} />

              {o.sizing?.available && (
                <Section title="IBM Infrastructure Compliance" description={`Hosts compared with IBM QRadar ${o.sizing.version.ibm_table} sizing guidance`}
                  actions={<Link to="../sizing" className="text-xs font-medium text-primary hover:underline">Open Infrastructure Assessment</Link>}>
                  <div className="grid gap-6 md:grid-cols-[2fr_1fr]">
                    <ComplianceBars s={o.sizing.summary} />
                    <div className="space-y-2 text-sm">
                      <div className="flex items-center justify-between"><span className="text-muted-foreground">Infrastructure health</span><span className="font-semibold tabular-nums">{o.sizing.summary.health_score ?? "n/a"}{o.sizing.summary.health_score != null ? "/100" : ""}</span></div>
                      <div className="flex items-center justify-between"><SizingStatusBadge status="compliant" label="" /><span className="tabular-nums">{o.sizing.summary.compliant}</span></div>
                      <div className="flex items-center justify-between"><SizingStatusBadge status="below_recommendation" label="" /><span className="tabular-nums">{o.sizing.summary.below_recommendation}</span></div>
                      <div className="flex items-center justify-between"><SizingStatusBadge status="below_minimum" label="" /><span className="tabular-nums">{o.sizing.summary.below_minimum}</span></div>
                    </div>
                  </div>
                </Section>
              )}

              {o.hosts?.available && (
                <Section title="Managed Host Health" description="Environment summary and the hosts that need attention first"
                  actions={<Link to="../hosts" className="text-xs font-medium text-primary hover:underline">Open Host Health</Link>}>
                  <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                    <Kpi label="Total hosts" value={o.hosts.summary.total} />
                    <Kpi label="Healthy" value={o.hosts.summary.healthy} tone="ok" />
                    <Kpi label="Warning" value={o.hosts.summary.warning} tone={o.hosts.summary.warning ? "medium" : undefined} />
                    <Kpi label="Critical" value={o.hosts.summary.critical} tone={o.hosts.summary.critical ? "critical" : undefined} />
                  </div>
                  <div className="mt-4"><TopProblematicHosts s={o.hosts.summary} /></div>
                  {o.hosts.summary.unknown > 0 && <div className="mt-2 flex items-center gap-2 text-xs text-muted-foreground"><HostStatusBadge status="unknown" />{o.hosts.summary.unknown} host(s) have no collected logs or performance data.</div>}
                </Section>
              )}

              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                <Section title="Log sources"><div className="grid grid-cols-2 gap-3"><Kpi label="Total" value={fmtNum(ls.total)} /><Kpi label="Enabled" value={fmtNum(ls.enabled)} tone="ok" /><Kpi label="Disabled" value={fmtNum(ls.disabled)} /><Kpi label="Error" value={fmtNum(ls.error)} tone="critical" /></div><div className="mt-2 text-xs text-muted-foreground">Unknown: {ls.unknown} · {fmtNum(ls.total_eps)} EPS total</div></Section>
                <Section title="WinCollect"><div className="grid grid-cols-2 gap-3"><Kpi label="Agents" value={fmtNum(wc.total)} /><Kpi label="Managed" value={fmtNum(wc.managed)} tone="ok" /><Kpi label="Standalone" value={fmtNum(wc.standalone)} /><Kpi label="Outdated" value={fmtNum(wc.outdated)} tone="high" /></div><div className="mt-2 text-xs text-muted-foreground">Error/disconnected: {wc.error}/{wc.disconnected}</div></Section>
                <Section title="Notifications"><div className="grid grid-cols-2 gap-3"><Kpi label="Critical" value={sev.critical} tone="critical" /><Kpi label="High" value={sev.high} tone="high" /><Kpi label="Medium" value={sev.medium} tone="medium" /><Kpi label="Low" value={sev.low} tone="low" /></div><div className="mt-2 text-xs text-muted-foreground">Finding counts by severity</div></Section>
                <Section title="Applications"><div className="grid grid-cols-2 gap-3"><Kpi label="Running" value={ap.running} tone="ok" /><Kpi label="Stopped" value={ap.stopped} /><Kpi label="Degraded" value={ap.degraded} tone="medium" /><Kpi label="Error" value={ap.error} tone="critical" /></div></Section>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Section title="Auto update summary" actions={<RefreshCw className="size-4 text-muted-foreground" />}>
                  <Row k="Current version" v={au.current_version ?? o.environment.version} /><Row k="Latest version" v={au.latest_version ?? "Unknown"} /><Row k="Pending updates" v={au.pending_updates} />
                  <Row k="Repository connectivity" v={<Badge tone={au.repo_reachable ? "ok" : "critical"} dot>{au.repo_reachable ? "Reachable" : "Unreachable / failing"}</Badge>} />
                  <Row k="Last run" v={au.last_run ? `${fmtDate(au.last_run)} (${au.last_status ?? "n/a"})` : "—"} />
                  {au.history.slice(0, 3).map((h, i) => <div key={i} className="mt-2 rounded-md bg-muted/50 px-3 py-2 text-xs"><StatusBadge status={h.status} /> <span className="ml-1 text-muted-foreground">{h.type} {h.version} · {h.message}</span></div>)}
                </Section>
                <Section title="Hardware summary" description="Average across hosts from SAR / system data">
                  {hosts.length === 0 ? <div className="text-sm text-muted-foreground">No performance data available.</div> : (
                    <div className="grid gap-4 sm:grid-cols-2">
                      {[{ icon: <Cpu />, label: "CPU", v: cpuAvg }, { icon: <MemoryStick />, label: "Memory", v: memAvg }, { icon: <HardDrive />, label: "Disk (worst mount)", v: diskMax || null }, { icon: <Server />, label: "Swap", v: swapAvg }].map((m) => (
                        <div key={m.label}><div className="mb-1.5 flex items-center justify-between text-sm"><span className="flex items-center gap-1.5 text-muted-foreground [&_svg]:size-4">{m.icon}{m.label}</span><span className="font-semibold tabular-nums" style={{ color: m.v != null ? scoreColor(100 - m.v) : undefined }}>{m.v != null ? `${m.v.toFixed(0)}%` : "—"}</span></div><Meter value={m.v ?? 0} color={m.v != null ? scoreColor(100 - m.v) : undefined} /></div>
                      ))}
                      <div className="sm:col-span-2"><div className="flex items-center gap-1.5 text-sm text-muted-foreground"><NetIcon className="size-4" />Network (avg per host)</div><div className="mt-1 text-sm font-medium tabular-nums">↓ {fmtBytes((rx ?? 0) * 1024)}/s &nbsp; ↑ {fmtBytes((tx ?? 0) * 1024)}/s</div></div>
                    </div>
                  )}
                </Section>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Section title="Log source status distribution"><div className="grid items-center gap-4 sm:grid-cols-2">
                  <Donut centerLabel="Log sources" data={[{ name: "Enabled", value: ls.enabled - ls.error }, { name: "Error", value: ls.error }, { name: "Disabled", value: ls.disabled }, { name: "Unknown", value: ls.unknown }].filter((d) => d.value > 0)} colors={[sevColor("ok"), sevColor("critical"), sevColor("unknown"), sevColor("info")]} />
                  <Legend items={[{ name: "Healthy", value: ls.enabled - ls.error, color: sevColor("ok") }, { name: "Error", value: ls.error, color: sevColor("critical") }, { name: "Disabled", value: ls.disabled, color: sevColor("unknown") }, { name: "Unknown", value: ls.unknown, color: sevColor("info") }]} /></div></Section>
                <Section title="Top log source types by EPS"><Legend items={ls.types.slice(0, 8).map((t, i) => ({ name: t.name, value: `${fmtNum(t.eps)} EPS`, color: PALETTE[i % PALETTE.length]! }))} /></Section>
              </div>

              <RetentionOverview r={o.retention} />

              <OffenseSummaryCard id={id} o={o.offenses} />
            </div>
          );
        }}
      </Async>
    </div>
  );
}
