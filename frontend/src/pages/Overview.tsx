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
import type { Environment, OverviewValidation, PerfHost, TopoNode, ValidatedField, Virtualization } from "@/types";

const Row = ({ k, v }: { k: string; v: React.ReactNode }) => (
  <div className="flex items-center justify-between gap-3 border-b py-2 text-sm last:border-0"><span className="text-muted-foreground">{k}</span><span className="text-right font-medium">{v ?? "—"}</span></div>
);

const STATE_TONE: Record<string, "ok" | "critical" | "neutral"> = { Validated: "ok", "Conflicting Evidence": "critical", "Insufficient Evidence": "neutral", "Not Available": "neutral" }

type Hit = { source?: string; record?: string; value?: string; kind?: string; collected?: string | null }
type PerHost = { hostname?: string | null; role?: string | null; value?: string | null; source?: string; section?: string; record?: string }
const hits = (f: ValidatedField, k: "conflicts" | "evidence"): Hit[] => (Array.isArray(f.detail?.[k]) ? (f.detail[k] as Hit[]) : [])
const perHost = (f: ValidatedField): PerHost[] => (Array.isArray(f.detail?.per_host) ? (f.detail.per_host as PerHost[]).filter((h) => h.source && h.value) : [])

/** "View Source Evidence": host, source file, section, field, raw value and the exact supporting line a value was read from; for conflicting evidence every disagreeing record is kept. */
function EvidenceView({ f }: { f?: ValidatedField }) {
  if (!f || !(f.status === "validated" || f.state === "Conflicting Evidence") || !(f.source || f.record)) return null;
  const section = f.detail?.section ? String(f.detail.section) : null;
  const all = [...hits(f, "conflicts"), ...hits(f, "evidence")];
  const hosts = perHost(f);
  const host = f.detail?.host ? String(f.detail.host) : hosts.length === 1 ? hosts[0].hostname : null;
  const raw = f.detail?.raw_value ? String(f.detail.raw_value) : hosts.length === 1 ? hosts[0].value : null;
  return (
    <details className="mt-1 text-xs text-muted-foreground" data-testid={`evidence-${f.key}`}>
      <summary className="cursor-pointer select-none">View Source Evidence</summary>
      <div className="mt-1 space-y-0.5 pl-3">
        {host && <div>Host: <span className="font-mono">{host}</span></div>}
        {f.source && hosts.length <= 1 && <div>Source file: <span className="break-all font-mono">{f.source}</span></div>}
        {section && hosts.length <= 1 && <div>Section: <span className="font-mono">{section}</span></div>}
        {raw && <div>Raw value: <span className="font-mono">{raw}</span></div>}
        {f.record && hosts.length <= 1 && <div>Supporting line: <span className="break-all font-mono">{f.record}</span></div>}
        {hosts.length > 1 && hosts.map((h, i) => <div key={i}><span className="font-mono">{h.hostname}</span>{h.role ? ` (${h.role})` : ""}: <span className="font-mono">{h.value}</span> - <span className="break-all font-mono">{h.record}</span> <span className="opacity-70">({h.source}, section {h.section})</span></div>)}
        {all.length > 1 || f.state === "Conflicting Evidence" ? all.map((h, i) => <div key={i}>{h.value ? `'${h.value}'` : h.kind}: <span className="break-all font-mono">{h.record}</span> <span className="opacity-70">({h.source}{h.collected ? `, collected ${h.collected}` : ""})</span></div>) : null}
        <div>Validation status: {f.state ?? f.status}</div>
      </div>
    </details>
  );
}

/** One validated field. A value is rendered only when the Data Confidence Engine validated it; otherwise the field-level state and the reason are shown. */
function VRow({ f, k }: { f?: ValidatedField; k: string }) {
  const ok = f?.status === "validated";
  const state = f?.state ?? (ok ? "Validated" : "Insufficient Evidence");
  const tip = f ? `Source: ${f.source ?? "none"}${f.record ? `\nRecord: ${f.record}` : ""}\nStatus: ${state}${f.reason ? `\nReason: ${f.reason}` : ""}` : "No validation data";
  return (
    <div className="border-b py-2 text-sm last:border-0" title={tip} data-testid={`env-${k}`}>
      <div className="flex items-center justify-between gap-3">
        <span className="text-muted-foreground">{k}</span>
        <span className="flex items-center gap-2 text-right font-medium">
          {ok ? f!.display : <span className="text-muted-foreground">{f?.display ?? UNABLE}</span>}
          {f && (!ok || f.state) && <Badge tone={STATE_TONE[state] ?? "neutral"}>{state}</Badge>}
        </span>
      </div>
      {!ok && f?.reason && <p className="mt-1 text-xs text-muted-foreground" data-testid={`env-reason-${k}`}>Reason: {f.reason}</p>}
      <EvidenceView f={f} />
    </div>
  );
}

/** CPU virtualization technology (VT-x / AMD-V / SVM) and QRadar hardware class: a CPU capability / appliance class, never a hypervisor. */
function HwRow({ f, k }: { f?: ValidatedField; k: string }) {
  const ok = f?.status === "validated";
  const tip = f ? `Source: ${f.source ?? "none"}${f.record ? `\nRecord: ${f.record}` : ""}${f.detail?.section ? `\nSection: ${String(f.detail.section)}` : ""}` : "No validation data";
  return (
    <div className="border-b py-2 text-sm last:border-0" title={tip} data-testid={`env-${k}`}>
      <div className="flex items-center justify-between gap-3">
        <span className="text-muted-foreground">{k}</span>
        <span className="text-right font-medium">{ok ? f!.display : <span className="text-muted-foreground">{f?.display ?? "Not Available in Bundle"}</span>}</span>
      </div>
      <EvidenceView f={f} />
    </div>
  );
}

const VIRT_TONE: Record<string, "ok" | "medium" | "critical" | "neutral"> = { Confirmed: "ok", Inferred: "medium", "Insufficient Evidence": "neutral", "Conflicting Evidence": "critical" };

/** Hypervisor row: same layout as the other rows, but the badge states how well the evidence supports it (no percentages). */
function HypervisorRow({ f, v }: { f?: ValidatedField; v?: Virtualization }) {
  const ok = f?.status === "validated";
  const val = v?.summary.validation;
  const tip = f ? `Source: ${f.source ?? "none"}${ok && f.record ? `\nEvidence: ${f.record}` : ""}${f.reason ? `\nReason: ${f.reason}` : ""}` : "No validation data";
  return (
    <div className="border-b py-2 text-sm last:border-0" title={tip} data-testid="env-Hypervisor">
      <div className="flex items-center justify-between gap-3">
        <span className="text-muted-foreground">Hypervisor</span>
        <span className="flex items-center gap-2 text-right font-medium">
          {ok ? f!.display : <span className="text-muted-foreground">{f?.display ?? v?.summary.hypervisor ?? "Unable to Determine"}</span>}
          {val && <Badge tone={VIRT_TONE[val] ?? "neutral"}>{val}</Badge>}
        </span>
      </div>
      {!ok && f?.reason && <p className="mt-1 text-xs text-muted-foreground" data-testid="env-reason-Hypervisor">Reason: {f.reason}</p>}
      <EvidenceView f={f} />
    </div>
  );
}

/** Collapsed by default so the Overview stays clean; shows each host's own platform, hypervisor and the evidence that was used. */
function VirtualizationDetails({ v }: { v?: Virtualization }) {
  if (!v || v.hosts.length === 0) return null;
  const note = v.summary.hypervisor === "Unable to Determine" ? v.summary.reason : null;
  return (
    <details className="mt-3 rounded-md border px-3 py-2 text-sm" data-testid="virtualization-details">
      <summary className="cursor-pointer text-xs font-medium text-muted-foreground">Virtualization by host ({v.hosts.length}) and evidence</summary>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-xs" aria-label="Virtualization by host">
          <thead><tr className="border-b text-left [&>th]:py-1.5 [&>th]:pr-3">{["Host", "Role", "Platform", "Hypervisor", "Virtualization", "Hardware Type", "Validation"].map((x) => <th key={x} className="label-caps">{x}</th>)}</tr></thead>
          <tbody>
            {v.hosts.map((h) => (
              <tr key={String(h.host_id ?? h.hostname)} className="border-b align-top last:border-0 [&>td]:py-1.5 [&>td]:pr-3" data-testid={`virt-${h.hostname}`}>
                <td className="font-medium">{h.hostname}</td><td>{h.role ?? "-"}</td><td>{h.platform}</td><td>{h.hypervisor}</td><td data-testid={`virt-tech-${h.hostname}`}>{h.virtualization_technology ?? "Not Available in Bundle"}</td><td data-testid={`virt-hw-${h.hostname}`}>{h.hardware_class ?? "Not Available in Bundle"}</td>
                <td><Badge tone={VIRT_TONE[h.validation] ?? "neutral"}>{h.validation}</Badge></td>
              </tr>
            ))}
          </tbody>
        </table>
        <ul className="mt-2 space-y-1 text-xs text-muted-foreground" aria-label="Virtualization evidence">
          {v.hosts.map((h) => (
            <li key={`e-${h.host_id ?? h.hostname}`}>
              <span className="font-medium text-foreground">{h.hostname}</span>
              {h.evidence.length ? h.evidence.map((x, i) => <span key={i} className="block pl-3">{x.method}: {x.record} <span className="opacity-70">({x.source})</span></span>)
                : <span className="block pl-3">No virtualization evidence for this host was found in the bundle.</span>}
              {Object.entries(h.hw_sources ?? {}).filter(([k]) => k !== "cpu_topology").map(([k, x]) => <span key={`hw-${k}`} className="block pl-3">{({ hardware_class: "Hardware class", cpu_architecture: "CPU architecture", appliance_model: "Appliance model" } as Record<string, string>)[k] ?? "Virtualization technology"}: {x.record} <span className="opacity-70">({x.source}, section {x.section}, validated)</span></span>)}
              {["install_type", "appliance_type"].filter((k) => h.identity?.[k]).map((k) => <span key={`id-${k}`} className="block pl-3" data-testid={`virt-id-${k}-${h.hostname}`}>{k === "install_type" ? "Install type" : "Appliance type"}: {h.identity![k]!.value} <span className="opacity-70">({h.identity![k]!.source}, section {h.identity![k]!.section}, validated)</span></span>)}
              {Object.entries(h.identity_conflicts ?? {}).map(([k, rows]) => <span key={`ic-${k}`} className="block pl-3 text-red-500">Conflicting {k.replace("_", " ")}: {rows.map((r) => `'${r.value}' in ${r.source}${r.collected ? ` (${r.collected})` : ""}`).join("; ")}</span>)}
              {h.conflicts.map((c, i) => <span key={`c${i}`} className="block pl-3 text-red-500">Conflict: {c}</span>)}
              {h.reason && h.hypervisor === "Unable to Determine" && <span className="block pl-3">{h.reason}</span>}
              {h.note && <span className="block pl-3">{h.note}</span>}
            </li>
          ))}
        </ul>
        {note && <p className="mt-2 text-xs text-muted-foreground">The hypervisor is only named when collected evidence names it. This is not a configuration finding.</p>}
      </div>
    </details>
  );
}

function EnvCard({ e }: { e: Environment }) {
  const F = e.validation?.fields ?? {};
  const h = e.validation?.hosts;
  const ver = F.version?.status === "validated" && e.version_source ? { ...F.version, display: `${F.version.display} (${e.version_source})` } : F.version;
  const detected = h ? `Detected Hosts = ${h.detected}, Console = ${h.console}, App Host = ${h.app_hosts}, Managed Hosts = ${h.managed ?? "n/a"}` : null;
  return (
    <Section title="Environment information">
      <VRow k="QRadar version" f={ver} /><VRow k="Fix pack" f={F.fix_pack} /><VRow k="Build" f={F.build} /><VRow k="Operating system" f={F.os} />
      <VRow k="Deployment type" f={F.deployment_type} /><VRow k="Installation type" f={F.install_type} /><HwRow k="Appliance Model" f={F.appliance_model} /><VRow k="Platform" f={F.platform} /><HypervisorRow f={F.hypervisor} v={e.validation?.virtualization} />
      <HwRow k="CPU Architecture" f={F.cpu_architecture} /><HwRow k="Virtualization Technology" f={F.virtualization_technology} /><HwRow k="Hardware Type" f={F.hardware_class} />
      <VRow k="Console count" f={F.console_count} /><VRow k="Managed hosts" f={F.managed_hosts} /><VRow k="App hosts" f={F.app_hosts} />
      {h && <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-testid="host-validation">
        <Badge tone={h.result === "PASS" ? "ok" : h.result === "WARN" ? "medium" : "critical"}>Validation {h.result}</Badge>
        <span>{detected}</span>{h.console_hostname && <span>· Console host: <span className="font-mono">{h.console_hostname}</span></span>}
      </div>}
      <VirtualizationDetails v={e.validation?.virtualization} />
      {h?.corrections.map((c, i) => <div key={i} className="mt-1 text-xs text-muted-foreground">Auto-corrected: {c}</div>)}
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
      <table className="w-full min-w-[1000px] text-sm">
        <thead><tr className="border-b text-left [&>th]:px-4 [&>th]:py-2.5"><th className="label-caps">Hostname</th><th className="label-caps">IP address</th><th className="label-caps">Role</th><th className="label-caps">Platform</th><th className="label-caps">Hypervisor</th><th className="label-caps">CPU</th><th className="label-caps">RAM</th><th className="label-caps">Disk</th><th className="label-caps">Managed host ID</th><th className="label-caps">Status</th></tr></thead>
        <tbody>
          {nodes.map((n) => {
            const hw = Object.values(perf ?? {}).find((p) => p.identity.hostname === n.hostname)?.hardware;
            const cpu = n.cpu_cores ?? hw?.cpus, mem = n.memory_bytes ?? hw?.memory_bytes, disk = n.disk_bytes ?? hw?.disk_bytes;
            return (
              <tr key={n.id} className="border-b last:border-0 [&>td]:px-4 [&>td]:py-2.5 hover:bg-accent/40">
                <td className="font-medium">{n.hostname}</td><td className="font-mono text-xs">{n.ip ?? "—"}</td><td><Badge tone="primary">{n.role}</Badge></td>
                <td>{n.virtualization?.platform ?? "—"}</td><td>{n.virtualization?.hypervisor ?? "—"}</td>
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
