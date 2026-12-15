import { useSearchParams } from "react-router-dom";
import { Server } from "lucide-react";
import { Async, CommentBox, EmptyState, Kpi, PageHeader, Section } from "@/components/common";
import { ComplianceBars, SizingStatusBadge } from "@/components/sizing";
import { Badge, SeverityBadge } from "@/components/ui/badges";
import { Segmented } from "@/components/ui/tabs";
import { CapacityTabs } from "@/pages/CapacityPlanning";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useComments, useSaveComment, useSizing } from "@/lib/queries";
import { scoreColor } from "@/lib/utils";
import type { SizingHost, SizingMetric } from "@/types";

const NA_BUNDLE = "Not Available in Bundle";
const n = (v: number | null | undefined) => (v == null ? "n/a" : Number.isInteger(v) ? String(v) : v.toFixed(1));

function Cell({ m, unit = "" }: { m: SizingMetric; unit?: string }) {
  return <span className="tabular-nums">{n(m.actual)}{m.actual != null ? unit : ""}</span>;
}

export function ComplianceMatrix({ hosts }: { hosts: SizingHost[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" aria-label="Host compliance matrix">
        <thead><tr className="border-b text-left [&>th]:py-2 [&>th]:pr-3">
          {["Host", "Role", "Platform", "Hypervisor", "Virtualization", "Hardware Type", "CPU", "IBM CPU", "RAM (GB)", "IBM RAM", "Storage", "Status"].map((h) => <th key={h} className="label-caps">{h}</th>)}
        </tr></thead>
        <tbody>
          {hosts.map((h) => (
            <tr key={h.hostname} className="border-b last:border-0 align-top [&>td]:py-2.5 [&>td]:pr-3">
              <td className="font-medium">{h.hostname}</td>
              <td>{h.role_name}</td>
              <td className="text-muted-foreground">{h.platform_label}</td><td className="text-muted-foreground">{h.hypervisor ?? "Unable to Determine"}</td>
              <td className="text-muted-foreground" data-testid={`sz-virt-${h.hostname}`}>{h.virtualization_technology ?? NA_BUNDLE}</td><td className="text-muted-foreground" data-testid={`sz-hw-${h.hostname}`}>{h.hardware_class ?? NA_BUNDLE}</td>
              <td><div className="flex items-center gap-1.5"><Cell m={h.cpu} /><SizingStatusBadge status={h.cpu.status} label="" /></div></td>
              <td className="tabular-nums">{n(h.cpu.rec)} <span className="text-xs text-muted-foreground">(min {n(h.cpu.min)})</span></td>
              <td><div className="flex items-center gap-1.5"><Cell m={h.ram} /><SizingStatusBadge status={h.ram.status} label="" /></div></td>
              <td className="tabular-nums">{n(h.ram.rec)} GB <span className="text-xs text-muted-foreground">(min {n(h.ram.min)})</span></td>
              <td title={h.storage.detail}><div className="flex items-center gap-1.5"><span className="tabular-nums">{h.storage.actual != null ? `${n(h.storage.actual)} GB` : "n/a"}</span><SizingStatusBadge status={h.storage.status} label="" /></div>
                {h.store?.use_pct != null && <div className="text-[11px] text-muted-foreground">/store {h.store.use_pct.toFixed(0)}% used</div>}</td>
              <td><SizingStatusBadge status={h.status} label={h.status_label} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FindingCard({ h }: { h: SizingHost }) {
  return (
    <div className="space-y-3">
      {h.findings.map((f) => (
        <div key={f.metric} className="rounded-lg border p-4" data-testid={`sizing-finding-${h.hostname}-${f.metric}`}>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <span className="font-semibold">{h.hostname}</span><Badge tone="neutral">{{ cpu: "CPU", ram: "Memory", storage: "Storage" }[f.metric]}</Badge>
            <SizingStatusBadge status={f.status} /><SeverityBadge severity={f.severity} />
          </div>
          <dl className="space-y-2 text-sm">
            <div><dt className="label-caps">Observation</dt><dd>{f.observation}</dd></div>
            <div><dt className="label-caps">Impact</dt><dd>{f.impact}</dd></div>
            {f.correlation && <div className="rounded-md border border-sev-high/30 bg-sev-high/10 px-3 py-2"><dt className="label-caps">Performance correlation</dt><dd className="font-medium">{f.correlation} <span className="font-normal text-muted-foreground">{f.evidence}</span></dd></div>}
            <div><dt className="label-caps">Recommendation</dt><dd><ul className="list-disc space-y-1 pl-5">{f.recommendation.map((r, i) => <li key={i}>{r}</li>)}</ul></dd></div>
          </dl>
        </div>
      ))}
    </div>
  );
}

function HardwareSizing() {
  const { id, canEdit } = useAssessmentCtx();
  const q = useSizing(id, true);
  const comments = useComments(id, "sizing");
  const save = useSaveComment(id);
  return (
    <div>
      <Async q={q} rows={3}>
        {({ sizing: z }) => {
          if (!z.available) return <EmptyState icon={<Server />} title="Sizing validation unavailable" description={z.version.note ?? "The QRadar version or the host hardware inventory was not found in the bundle."} />;
          const s = z.summary, bad = z.hosts.filter((h) => h.status === "below_recommendation" || h.status === "below_minimum");
          return (
            <div className="space-y-8">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <Kpi label="Infrastructure health" value={s.health_score ?? "n/a"} sub={s.grade ? `grade ${s.grade}` : undefined} />
                <Kpi label="IBM guidance" value={`QRadar ${z.version.ibm_table}`} sub={`detected ${z.version.detected ?? "unknown"} · ${z.platform ?? "platform unknown"}`} />
                <Kpi label="Compliant hosts" value={`${s.compliant}/${s.hosts_total}`} tone={s.compliant === s.hosts_total ? "ok" : undefined} />
                <Kpi label="Below recommendation / minimum" value={`${s.below_recommendation} / ${s.below_minimum}`} tone={s.below_minimum ? "critical" : s.below_recommendation ? "medium" : "ok"} />
              </div>
              <div className="grid gap-4 lg:grid-cols-[1fr_2fr]">
                <Section title="IBM Infrastructure Compliance" description="Share of assessed hosts meeting the IBM recommended value."><ComplianceBars s={s} />
                  {s.health_score != null && <div className="mt-4 border-t pt-3 text-sm"><span className="text-muted-foreground">Infrastructure health score </span><span className="font-semibold tabular-nums" style={{ color: scoreColor(s.health_score) }}>{s.health_score}/100</span></div>}
                </Section>
                <Section title="Legend" description={z.source}>
                  <ul className="space-y-2 text-sm">
                    <li className="flex items-center gap-2"><SizingStatusBadge status="compliant" /> meets the IBM recommended value</li>
                    <li className="flex items-center gap-2"><SizingStatusBadge status="below_recommendation" /> meets the IBM minimum but not the recommended value</li>
                    <li className="flex items-center gap-2"><SizingStatusBadge status="below_minimum" /> below the IBM minimum</li>
                  </ul>
                </Section>
              </div>
              <Section title="Host Compliance Matrix" description="Actual allocation against the IBM minimum / suggested value for each host's role and EPS/FPM tier."><ComplianceMatrix hosts={z.hosts} /></Section>
              {z.correlations.length > 0 && <Section title="Performance correlation" description="Measured utilisation linked to a sizing deficit.">
                <ul className="space-y-2 text-sm">{z.correlations.map((c, i) => <li key={i}><span className="font-semibold">{c.host}:</span> {c.text} <span className="text-muted-foreground">{c.evidence}</span></li>)}</ul></Section>}
              <Section title="Non-compliant systems" description={bad.length ? `${bad.length} host(s) operate below IBM recommended resource allocations.` : undefined}>
                {bad.length === 0 ? <p className="text-sm text-muted-foreground">All assessed hosts meet the IBM recommended CPU, memory and storage allocations.</p> : <div className="space-y-4">{bad.map((h) => <FindingCard key={h.hostname} h={h} />)}</div>}
              </Section>
              {(z.notes.length > 0 || z.assumptions.length > 0) && <Section title="Assumptions and notes"><ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">{[...z.notes, ...z.assumptions].map((t, i) => <li key={i}>{t}</li>)}</ul></Section>}
              <Section title="Consultant notes" description="Included in the Infrastructure Assessment section of the report.">
                <CommentBox label="Infrastructure comment" value={comments.data?.find((c) => c.target_key === "sizing")?.text ?? ""} readOnly={!canEdit} onSave={(text) => save.mutateAsync({ type: "sizing", key: "sizing", text })} />
              </Section>
            </div>
          );
        }}
      </Async>
    </div>
  );
}

const TABS = [{ key: "sizing", label: "Hardware Sizing" }, { key: "eps", label: "EPS Capacity" }, { key: "storage", label: "Storage Forecast" }, { key: "optimize", label: "Optimization Recommendations" }];
const DESC: Record<string, string> = {
  sizing: "Every host compared with the IBM QRadar sizing guidance for the detected version: CPU, memory and storage.",
  eps: "EPS & Capacity Planning: licensed, allocated and measured EPS, licence decision, collectors and processors - from the evidence in the bundle only.",
  storage: "Storage forecast from measured EPS, retention and editable planning assumptions, with LVM and Data Node reasoning.",
  optimize: "Evidence-based recommendations grouped as Optimize, Increase or Additional Investment.",
};

export default function Sizing() {
  const [sp, setSp] = useSearchParams();
  const tab = TABS.some((t) => t.key === sp.get("tab")) ? (sp.get("tab") as string) : "sizing";
  return (
    <div>
      <PageHeader title={tab === "sizing" ? "Infrastructure Assessment" : "EPS & Capacity Planning"} description={DESC[tab]} />
      <Segmented items={TABS} value={tab} onChange={(k) => setSp(k === "sizing" ? {} : { tab: k }, { replace: true })} layoutId="infra-tabs" className="mb-6" />
      {tab === "sizing" ? <HardwareSizing /> : <CapacityTabs tab={tab as "eps" | "storage" | "optimize"} />}
    </div>
  );
}
