import { Bot, ChevronDown, ChevronRight, Database } from "lucide-react";
import { Fragment, useState } from "react";
import { Async, EmptyState, KV, Kpi, PageHeader, RecoList, Section } from "@/components/common";
import { Badge } from "@/components/ui/badges";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { useReferenceSets } from "@/lib/queries";
import { cn } from "@/lib/utils";
import type { RefSetItem } from "@/types";

const RISK_TONE: Record<string, string> = { Critical: "critical", High: "high", Warning: "medium", Low: "ok" };
const BAR: Record<string, string> = { Critical: "bg-sev-critical", High: "bg-sev-high", Warning: "bg-sev-medium", Low: "bg-primary" };
export const entries = (n: number) => n.toLocaleString();

function RiskBadge({ risk }: { risk: string }) {
  return <Badge tone={RISK_TONE[risk] ?? "unknown"}>{risk}</Badge>;
}

function SetRow({ s, max, open, onToggle }: { s: RefSetItem; max: number; open: boolean; onToggle: () => void }) {
  const pct = max > 0 ? Math.max(2, Math.round((s.current_count / max) * 100)) : 0;
  return (
    <Fragment>
      <tr className="cursor-pointer border-b hover:bg-muted/40 [&>td]:px-3 [&>td]:py-1.5" onClick={onToggle} data-testid="refset-row">
        <td className="w-8">
          <button type="button" aria-expanded={open} aria-label={`${open ? "Collapse" : "Expand"} ${s.name}`} onClick={(e) => { e.stopPropagation(); onToggle(); }}>
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        </td>
        <td className="max-w-[320px] truncate font-medium" title={s.name}>{s.name}</td>
        <td>
          <div className="flex items-center gap-2">
            <span className="w-[84px] shrink-0 text-right font-mono text-xs tabular-nums">{entries(s.current_count)}</span>
            <div className="h-1.5 w-32 overflow-hidden rounded-full bg-muted"><div className={cn("h-full rounded-full", BAR[s.risk] ?? "bg-primary")} style={{ width: `${pct}%` }} /></div>
          </div>
        </td>
        <td className={cn(!s.has_ttl && "text-muted-foreground")}>{s.ttl_display}</td>
        <td><RiskBadge risk={s.risk} /></td>
        <td className="text-muted-foreground">{s.action}</td>
      </tr>
      {open && (
        <tr className="border-b bg-muted/20" data-testid="refset-detail">
          <td />
          <td colSpan={5} className="px-3 py-3">
            <div className="grid gap-4 lg:grid-cols-2">
              <div className="space-y-3"><KV label="Observation">{s.observation}</KV><KV label="Risk">{s.risk_text}</KV></div>
              <div className="space-y-3"><KV label="TTL review">{s.ttl_review}</KV><KV label="Recommendation"><RecoList items={s.recommendation_list} /></KV></div>
            </div>
          </td>
        </tr>
      )}
    </Fragment>
  );
}

export default function ReferenceSets() {
  const { id } = useAssessmentCtx();
  const q = useReferenceSets(id, true);
  const [open, setOpen] = useState<Set<string | number>>(new Set());
  const toggle = (k: string | number) => setOpen((o) => { const n = new Set(o); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  return (
    <div>
      <PageHeader title="Reference Set Assessment" description="Expensive reference sets from reference_data: size, TTL review, risk and consultant recommendations. The same assessment is included in the PDF, DOCX and PPTX reports." />
      <Async q={q} rows={2}>
        {(d) => {
          if (!d.available) return <EmptyState title="No reference set data" description="The collected bundle did not contain a reference_data table." />;
          const rows = d.report_sets;
          const max = Math.max(0, ...rows.map((r) => r.current_count));
          return (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                <Kpi label="Reference Sets" value={d.total_reference_sets} sub={`${entries(d.total_elements)} entries`} />
                <Kpi label="Over 100K Entries" value={d.over_100k_count} tone={d.over_100k_count ? "high" : "ok"} />
                <Kpi label="Over 500K (Critical)" value={d.over_500k_count} tone={d.over_500k_count ? "critical" : "ok"} />
                <Kpi label="Large Sets Without TTL" value={d.large_without_ttl_count} tone={d.large_without_ttl_count ? "critical" : "ok"} />
                <Kpi label="Without TTL (All)" value={`${d.without_ttl_count} / ${d.total_reference_sets}`} sub={`${d.ttl_coverage_pct}% have a TTL`} />
              </div>

              {d.consultant_attention.length > 0 && (
                <div role="alert" className="rounded-lg border border-sev-critical/40 bg-sev-critical/10 px-4 py-2.5 text-sm font-medium text-sev-critical">
                  Consultant Attention Required: {d.consultant_attention.join(", ")} {d.consultant_attention.length > 1 ? "exceed" : "exceeds"} 1,000,000 entries.
                </div>
              )}
              {d.tomcat_correlation.detected && (
                <div role="note" className="rounded-lg border border-sev-high/40 bg-sev-high/10 px-4 py-2.5 text-sm" data-testid="refset-correlation">
                  <span className="font-semibold">Correlated finding: </span>{d.tomcat_correlation.message}
                </div>
              )}

              <Section title="Top risk reference sets" description={`The ${d.top_10_largest.length} largest sets plus every High and Critical set · ${rows.length} shown of ${d.total_reference_sets} · click a row for the consultant analysis`} bodyClassName="p-0" data-testid="refset-table-section">
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[820px] text-sm" aria-label="Top risk reference sets">
                    <thead className="bg-card"><tr className="border-b text-left [&>th]:px-3 [&>th]:py-2"><th className="w-8" aria-label="Expand" />{["Reference Set", "Entries", "TTL", "Risk", "Status"].map((h) => <th key={h} scope="col" className="label-caps">{h}</th>)}</tr></thead>
                    <tbody>{rows.map((s) => <SetRow key={s.id} s={s} max={max} open={open.has(s.id)} onToggle={() => toggle(s.id)} />)}</tbody>
                  </table>
                </div>
              </Section>

              <div className="grid gap-4 lg:grid-cols-[1.3fr_1fr]">
                <Section title="AI Reference Set Assessment" actions={<Bot className="size-4 text-primary" />} bodyClassName="py-3">
                  <ul className="space-y-1">{[...d.executive_summary, ...d.narrative].map((l, i) => <li key={i} className="flex gap-2 text-sm"><span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" /><span>{l}</span></li>)}</ul>
                </Section>
                <Section title="Recommendations" actions={<Database className="size-4 text-primary" />} bodyClassName="py-3">
                  <RecoList items={d.recommendations} />
                  <p className="mt-3 text-xs text-muted-foreground">{d.ibm_guidance.summary}</p>
                </Section>
              </div>
            </div>
          );
        }}
      </Async>
    </div>
  );
}
