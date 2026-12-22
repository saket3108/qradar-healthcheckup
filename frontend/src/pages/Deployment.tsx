import { CheckCircle2, AlertTriangle, XCircle, X } from "lucide-react";
import { useState } from "react";
import { Async, Kpi, PageHeader, RecoList, Section } from "@/components/common";
import { Badge, StatusBadge } from "@/components/ui/badges";
import { Button } from "@/components/ui/button";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useDeployment } from "@/lib/queries";
import { cn, fmtBytes, fmtNum } from "@/lib/utils";
import type { DeploymentCheck, TopoNode, Topology } from "@/types";
import { LEVEL_NAME } from "@/lib/hierarchy";
import { ArchitectureView, HostConnections } from "@/components/architecture";
import { HaCard } from "@/components/HaCard";
import { TopologyView } from "@/components/TopologyView";
import { ROLE_COLOR } from "@/lib/topologyGraph";

export { ROLE_COLOR };
const ROLE_ORDER = ["Console", "EP", "EC", "FP", "DN", "App Host", "Extension", "Unknown"];

const CHECK_ICON = { PASS: <CheckCircle2 className="size-4 text-sev-ok" />, WARNING: <AlertTriangle className="size-4 text-sev-medium" />, CRITICAL: <XCircle className="size-4 text-sev-critical" /> } as const;
const CHECK_TONE = { PASS: "ok", WARNING: "medium", CRITICAL: "critical" } as const;

function Detail({ n, onClose }: { n: TopoNode; onClose: () => void }) {
  const rows: [string, React.ReactNode][] = [["Hostname", n.hostname], ["IP", n.ip], ["Role", n.role], ["Hierarchy level", n.level != null ? `${n.level} (${LEVEL_NAME(n.level)})` : "Unlinked"], ["Role confidence", n.role_confidence != null ? `${Math.round(n.role_confidence * 100)}%` : "—"], ["Detected from", (n.role_sources ?? []).join(", ") || "—"], ["Components", n.components.join(", ") || "—"], ["Version", n.version], ["Raw status", n.status_raw],
    ["EPS / FPM", `${n.eps != null ? fmtNum(n.eps) : "—"} / ${n.fpm != null ? fmtNum(n.fpm) : "—"}`], ["CPU / RAM / Disk", `${n.cpu_cores ?? "—"} cores / ${fmtBytes(n.memory_bytes, 0)} / ${fmtBytes(n.disk_bytes, 0)}`],
    ["Encryption token", n.token == null ? "—" : n.token ? "Present" : "Missing"], ["HA", n.ha_role ? `${n.ha_role}${n.ha_peer ? ` ↔ ${n.ha_peer}` : ""} (${n.ha_status ?? "unknown"})` : "Not in an HA pair"], ["Open notifications", n.notifications], ["Last seen", n.last_seen]];
  return (
    <div className="card-surface p-4" role="region" aria-label={`Details for ${n.hostname}`}>
      <div className="mb-2 flex items-center justify-between"><div className="flex items-center gap-2 font-semibold">{n.hostname}<StatusBadge status={n.status} /></div><Button variant="ghost" size="icon" className="size-7" aria-label="Close details" onClick={onClose}><X /></Button></div>
      {rows.map(([k, v]) => <div key={k} className="flex justify-between gap-3 border-b py-1.5 text-sm last:border-0"><span className="text-muted-foreground">{k}</span><span className="text-right font-medium">{v ?? "—"}</span></div>)}
    </div>
  );
}

function HierarchyPanels({ h }: { h: NonNullable<Topology["hierarchy"]> }) {
  const tone = { valid: "ok", invalid: "critical", unlinked: "medium" } as const;
  const rows = [...h.diagnostics].sort((a, b) => (a.level ?? 99) - (b.level ?? 99) || (a.hostname ?? "").localeCompare(b.hostname ?? ""));
  return (
    <>
      <Section title="Deployment diagnostics" description="Parent/child relationships read from deployment.xml. A host with no evidenced parent is shown as Unlinked — nothing is assumed."
        actions={<Badge tone={h.integrity.status === "PASS" ? "ok" : h.integrity.status === "WARNING" ? "medium" : "critical"}>Topology integrity: {h.integrity.status}</Badge>}>
        <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Deployment diagnostics">
          <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Host</th><th className="label-caps">Role</th><th className="label-caps">Level</th><th className="label-caps">Parent</th><th className="label-caps">Children</th><th className="label-caps">Source</th><th className="label-caps text-right">Confidence</th></tr></thead>
          <tbody>{rows.map((d) => (
            <tr key={d.id} className="border-b align-top last:border-0 [&>td]:py-2 [&>td]:pr-3">
              <td className="font-medium">{d.hostname}<div className="font-mono text-[11px] text-muted-foreground">id {d.managed_host_id}{d.ip ? ` · ${d.ip}` : ""}</div></td>
              <td><span className="rounded px-1.5 py-0.5 text-[11px] font-bold text-white" style={{ background: ROLE_COLOR[d.role] ?? ROLE_COLOR.Unknown }}>{d.role}</span></td>
              <td className="tabular-nums">{d.level ?? "—"}</td>
              <td>{d.parent ?? (d.state === "root" ? <span className="text-muted-foreground">Root</span> : <Badge tone="medium">Unlinked</Badge>)}</td>
              <td>{d.children.filter(Boolean).join(", ") || "—"}</td>
              <td className="text-muted-foreground">{d.source}</td>
              <td className="text-right tabular-nums">{d.confidence}%</td>
            </tr>))}</tbody>
        </table></div>
      </Section>
      <Section title="Topology validation" description="Each relationship is checked against the deployment evidence and the expected QRadar component hierarchy.">
        <ul className="divide-y" aria-label="Topology validation">
          {h.relationship_checks.map((c) => (
            <li key={c.id} className="flex gap-3 py-2.5">
              <span className="mt-0.5">{c.status === "valid" ? <CheckCircle2 className="size-4 text-sev-ok" /> : c.status === "invalid" ? <XCircle className="size-4 text-sev-critical" /> : <AlertTriangle className="size-4 text-sev-medium" />}</span>
              <div className="min-w-0 flex-1"><div className="flex items-center gap-2"><span className="text-sm font-medium">{c.rule}</span><Badge tone={tone[c.status]}>{c.status === "valid" ? "Valid" : c.status === "invalid" ? "Invalid" : "Unlinked"}</Badge></div>
                <p className="mt-0.5 text-sm text-muted-foreground">{c.detail}</p></div>
            </li>))}
          {h.relationship_checks.length === 0 && <li className="py-2.5 text-sm text-muted-foreground">deployment.xml declares no host-to-host relationship.</li>}
        </ul>
        <ul className="mt-3 space-y-1 border-t pt-3 text-sm" aria-label="Topology integrity">
          {h.integrity.checks.map((c) => <li key={c.id} className="flex items-start gap-2"><Badge tone={c.status === "PASS" ? "ok" : c.status === "WARNING" ? "medium" : "critical"}>{c.status}</Badge><span><span className="font-medium">{c.name}.</span> <span className="text-muted-foreground">{c.detail}</span></span></li>)}
        </ul>
      </Section>
    </>
  );
}

export default function Deployment() {
  const { id } = useAssessmentCtx();
  const q = useDeployment(id, true);
  const [sel, setSel] = useState<string | null>(null);
  const [view, setView] = useState<"architecture" | "technical">("architecture");
  const topo = q.data?.topology;
  const selected = topo?.nodes.find((n) => n.id === sel) ?? null;

  const tabs = (
    <div role="tablist" aria-label="Diagram view" className="flex gap-1 border-b p-2">
      {([["architecture", "Architecture View"], ["technical", "Technical Topology View"]] as const).map(([k, label]) => (
        <button key={k} role="tab" aria-selected={view === k} onClick={() => setView(k)} className={cn("rounded-md px-3 py-1.5 text-sm font-medium transition-colors", view === k ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted")}>{label}</button>
      ))}
    </div>
  );

  return (
    <div>
      <PageHeader title="Deployment" description="Managed host topology, high-availability analysis and automated deployment validation." />
      <Async q={q} rows={2}>
        {({ topology, checks, environment }) => {
          const counts = { PASS: 0, WARNING: 0, CRITICAL: 0 };
          checks.forEach((c) => { counts[c.status]++; });
          const ha = topology.ha;
          return (
            <div className="space-y-6">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
                {ROLE_ORDER.map((r) => <Kpi key={r} label={r} value={topology.role_counts[r] ?? 0} tone={undefined} icon={<span className="size-2.5 rounded-sm" style={{ background: ROLE_COLOR[r] }} />} />)}
              </div>
              {view === "architecture" ? (
                <div className="grid gap-4 xl:grid-cols-[1fr_320px]">
                  <div className="card-surface overflow-hidden">
                    {tabs}
                    <div className="p-3"><ArchitectureView id={id} selected={sel} onSelectHost={(h) => setSel(h === sel ? null : h)} /></div>
                  </div>
                  <div className="space-y-4">
                    {selected ? <><Detail n={selected} onClose={() => setSel(null)} /><HostConnections id={id} hostId={selected.id} onSelectHost={setSel} /></> : <div className="card-surface p-4 text-sm text-muted-foreground">Select a host in the diagram to see its details.</div>}
                    {q.data?.ha_assessment && <HaCard ha={q.data.ha_assessment} evidence={ha.evidence ?? []} />}
                  </div>
                </div>
              ) : (
                <div className="space-y-4">
                  <div className="card-surface">{tabs}</div>
                  <TopologyView id={id} />
                  {q.data?.ha_assessment && <HaCard ha={q.data.ha_assessment} evidence={ha.evidence ?? []} />}
                </div>
              )}

              <Section title="Deployment summary" description="Version and the evidence behind the host roles shown above.">
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Kpi label="QRadar version" value={topology.version?.value ?? environment?.version ?? "—"} sub={topology.version?.source ?? environment?.version_source ?? undefined} />
                  <Kpi label="Hosts" value={topology.nodes.length} /><Kpi label="Unclassified hosts" value={(topology.unknown ?? []).length} tone={(topology.unknown ?? []).length ? "high" : undefined} />
                  <Kpi label="Removed / excluded" value={(topology.excluded ?? []).length} />
                </div>
              </Section>
              {(topology.role_validation ?? []).length > 0 && (
                <Section title="Host role validation" description="Roles are derived from capabilities and assignments in the bundle, never from hostnames.">
                  <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Host role validation">
                    <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Hostname</th><th className="label-caps">Detected role</th><th className="label-caps">Detection source</th><th className="label-caps text-right">Confidence</th></tr></thead>
                    <tbody>{(topology.role_validation ?? []).map((r) => <tr key={r.id} className="border-b last:border-0 [&>td]:py-2 [&>td]:pr-3"><td className="font-medium">{r.hostname}</td><td><span className="rounded px-1.5 py-0.5 text-[11px] font-bold text-white" style={{ background: ROLE_COLOR[r.role] ?? ROLE_COLOR.Unknown }}>{r.role}</span></td><td className="text-muted-foreground">{r.detection_source || "—"}</td><td className="text-right tabular-nums">{Math.round(r.confidence * 100)}%</td></tr>)}</tbody>
                  </table></div>
                </Section>
              )}
              {(topology.unknown ?? []).length > 0 && (
                <Section title="Unclassified hosts" description="Hosts for which no role evidence was found.">
                  <div className="overflow-x-auto"><table className="w-full text-sm" aria-label="Unclassified hosts">
                    <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3"><th className="label-caps">Hostname</th><th className="label-caps">Reason not classified</th><th className="label-caps">Data sources searched</th><th className="label-caps">Missing capability</th></tr></thead>
                    <tbody>{(topology.unknown ?? []).map((u) => <tr key={u.id} className="border-b last:border-0 align-top [&>td]:py-2 [&>td]:pr-3"><td className="font-medium">{u.hostname}</td><td>{u.reason}</td><td className="text-muted-foreground">{u.searched.join(", ")}</td><td className="text-muted-foreground">{u.missing.join(", ")}</td></tr>)}</tbody>
                  </table></div>
                </Section>
              )}
              {(topology.excluded ?? []).length > 0 && (
                <Section title="Removed hosts not shown in the topology" description="These managed host rows are not part of the active deployment and are not counted.">
                  <ul className="divide-y text-sm">{(topology.excluded ?? []).map((x) => <li key={x.id} className="flex flex-wrap justify-between gap-2 py-2"><span className="font-medium">{x.hostname || `(unnamed host ${x.id})`}{x.ip ? ` · ${x.ip}` : ""}</span><span className="text-muted-foreground">{x.reason}</span></li>)}</ul>
                </Section>
              )}

              {topology.hierarchy && <HierarchyPanels h={topology.hierarchy} />}

              <Section title="Deployment validation" description="Automated consistency checks run against deployment.xml, managed host data and tunnel configuration."
                actions={<div className="flex gap-1.5"><Badge tone="ok">{counts.PASS} pass</Badge><Badge tone="medium">{counts.WARNING} warning</Badge><Badge tone="critical">{counts.CRITICAL} critical</Badge></div>}>
                <ul className="divide-y">
                  {checks.map((c: DeploymentCheck) => (
                    <li key={c.id} className="flex gap-3 py-3">
                      <span className="mt-0.5">{CHECK_ICON[c.status]}</span>
                      <div className="min-w-0 flex-1"><div className="flex items-center gap-2"><span className="text-sm font-medium">{c.name}</span><Badge tone={CHECK_TONE[c.status]}>{c.status}</Badge></div>
                        <p className="mt-0.5 text-sm text-muted-foreground">{c.detail}</p>
                        {c.recommendation && c.status !== "PASS" && <div className="mt-2"><RecoList items={[c.recommendation]} /></div>}</div>
                    </li>
                  ))}
                </ul>
              </Section>
            </div>
          );
        }}
      </Async>
    </div>
  );
}
