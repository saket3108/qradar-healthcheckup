import { CheckCircle2, ChevronDown, ShieldAlert, ShieldCheck, ShieldOff, ShieldQuestion } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badges";
import { cn } from "@/lib/utils";
import type { HaAssessment, HaEvidence } from "@/types";

const STATUS = {
  configured: { icon: ShieldCheck, tone: "text-sev-ok bg-sev-ok/10 border-sev-ok/40" },
  partial: { icon: ShieldAlert, tone: "text-sev-medium bg-sev-medium/10 border-sev-medium/40" },
  not_configured: { icon: ShieldOff, tone: "text-sev-high bg-sev-high/10 border-sev-high/40" },
  unknown: { icon: ShieldQuestion, tone: "text-muted-foreground bg-muted border-border" },
} as const;
const RISK_TONE = { Low: "ok", Medium: "medium", High: "high", "Not Determined": "neutral" } as const;

/** Customer-facing High Availability assessment.  Parser evidence is hidden until "View Technical Evidence" is opened. */
export function HaCard({ ha, evidence }: { ha: HaAssessment; evidence: HaEvidence[] }) {
  const [open, setOpen] = useState(false);
  const s = STATUS[ha.status];
  const Icon = s.icon;
  return (
    <section className="card-surface min-w-0 p-4" aria-label="High Availability Assessment">
      <h3 className="mb-3 font-semibold">High Availability Assessment</h3>
      <div className="flex flex-wrap items-center gap-2">
        <div className={cn("inline-flex items-center gap-2 rounded-lg border px-3 py-2 text-base font-semibold", s.tone)} data-testid="ha-status"><Icon className="size-5" />{ha.status_label}</div>
        <Badge tone={RISK_TONE[ha.risk]} className="!text-xs">{ha.risk} risk</Badge>
      </div>
      <p className="mt-1.5 text-xs text-muted-foreground">{ha.risk_label}</p>

      <dl className="mt-3 grid grid-cols-2 gap-3">
        <div className="rounded-lg border bg-muted/30 px-3 py-2"><dt className="label-caps">HA Pairs</dt><dd className="text-2xl font-semibold tabular-nums">{ha.pairs}</dd></div>
        <div className="rounded-lg border bg-muted/30 px-3 py-2"><dt className="label-caps">Protected Hosts</dt><dd className="text-2xl font-semibold tabular-nums">{ha.protected_hosts.length}</dd></div>
      </dl>
      {ha.protected_hosts.length > 0
        ? <ul className="mt-2 space-y-1 text-sm" aria-label="Protected hosts">{ha.protected_hosts.map((h) => <li key={h.id} className="flex items-center gap-1.5"><CheckCircle2 className="size-4 text-sev-ok" /><span className="font-medium">{h.hostname}</span><span className="text-xs text-muted-foreground">{h.role}</span></li>)}</ul>
        : <p className="mt-2 text-sm text-muted-foreground">{ha.protected_text}</p>}

      <div className="mt-4">
        <div className="label-caps mb-1">High Availability Summary</div>
        <div className="space-y-1 text-sm">{ha.summary.map((t, i) => <p key={i}>{t}</p>)}</div>
      </div>
      <div className="mt-3 rounded-lg border border-primary/30 bg-primary/5 p-3 text-sm"><div className="label-caps mb-0.5">Recommendation</div>{ha.recommendation}</div>

      {evidence.length > 0 && (
        <div className="mt-3 border-t pt-2">
          <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
            {open ? "Hide Technical Evidence" : "View Technical Evidence"}<ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
          </button>
          {open && (
            <ul className="mt-2 space-y-1 text-xs text-muted-foreground" aria-label="HA evidence">
              {evidence.map((e, i) => <li key={i} className="break-words"><span className="font-medium text-foreground">{e.source}</span>: {e.checked} — {e.result}</li>)}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
