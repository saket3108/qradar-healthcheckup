import { ChevronDown } from "lucide-react";
import { useState } from "react";
import { Section } from "@/components/common";
import { Badge } from "@/components/ui/badges";
import type { KeyValue, Retention, RetentionCard, RetentionStatus } from "@/types";

const DOT: Record<RetentionStatus, { color: string; label: string; tone: string }> = {
  ok: { color: "hsl(var(--ok))", label: "Green", tone: "ok" },
  warning: { color: "hsl(var(--medium))", label: "Yellow", tone: "medium" },
  critical: { color: "hsl(var(--critical))", label: "Red", tone: "critical" },
  unknown: { color: "hsl(var(--muted-foreground) / .5)", label: "Grey", tone: "neutral" },
};
const NA = "Data Not Available";

function Facts({ rows }: { rows: KeyValue[] }) {
  if (!rows.length) return null;
  return (
    <dl className="space-y-1 text-xs">
      {rows.map((r) => <div key={r.label} className="flex items-start justify-between gap-3"><dt className="text-muted-foreground">{r.label}</dt><dd className="text-right font-medium">{r.value}</dd></div>)}
    </dl>
  );
}

function RetentionCardView({ c }: { c: RetentionCard }) {
  const [open, setOpen] = useState(false);
  const d = DOT[c.status];
  const notes = [...c.warnings, ...c.findings];
  return (
    <div className="card-surface flex flex-col p-4" data-testid={`retention-${c.key}`} data-status={c.status}>
      <div className="flex items-center justify-between gap-2">
        <span className="label-caps">{c.title}</span>
        <span className="flex items-center gap-1.5" title={`${d.label}: ${c.status_label}`}>
          <span aria-hidden className="size-2.5 rounded-full" style={{ background: d.color }} />
          <Badge tone={d.tone}>{c.status_label}</Badge>
        </span>
      </div>

      <div className="mt-3">
        <div className="text-[11px] uppercase tracking-wide text-muted-foreground">Configured retention</div>
        <div className="text-2xl font-semibold tabular-nums leading-tight" style={{ color: c.configured_days == null ? "hsl(var(--muted-foreground))" : undefined }} data-testid={`retention-${c.key}-configured`}>{c.configured_text || NA}</div>
        {c.configured_source && <div className="mt-0.5 break-all text-[11px] text-muted-foreground">Source: {c.configured_source}</div>}
      </div>

      <div className="mt-3 rounded-md bg-muted/50 px-3 py-2">
        <div className="text-[11px] uppercase tracking-wide text-muted-foreground">Actual observed retention</div>
        {c.observed.available
          ? <div className="mt-0.5 text-sm font-medium" data-testid={`retention-${c.key}-observed`}>{c.observed.text}</div>
          : <div className="mt-0.5 text-sm font-medium text-muted-foreground" data-testid={`retention-${c.key}-observed`}>{NA}</div>}
        {c.observed.available && <div className="mt-1.5"><Facts rows={c.observed.details} /></div>}
        {!c.observed.available && c.observed.missing && <div className="mt-1 text-[11px] text-muted-foreground">Missing: {c.observed.missing}</div>}
      </div>

      {(c.policy.length > 0 || c.storage.length > 0) && (
        <div className="mt-3 space-y-2 border-t pt-3">
          <Facts rows={c.policy} />
          <Facts rows={c.storage} />
        </div>
      )}

      {c.summary && <p className="mt-3 border-t pt-3 text-xs leading-relaxed" data-testid={`retention-${c.key}-summary`}>{c.summary}</p>}

      {notes.length > 0 && (
        <ul className="mt-3 space-y-1.5 border-t pt-3 text-xs" aria-label={`${c.title} findings`}>
          {notes.map((n, i) => <li key={i} className="flex gap-2"><span aria-hidden className="mt-1.5 size-1.5 shrink-0 rounded-full" style={{ background: c.warnings.includes(n) || c.status !== "ok" ? d.color : "hsl(var(--muted-foreground))" }} /><span>{n}</span></li>)}
        </ul>
      )}

      {c.missing.length > 0 && (
        <div className="mt-auto pt-3">
          <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex items-center gap-1 text-[11px] font-medium text-muted-foreground hover:text-foreground">
            <ChevronDown className={`size-3.5 transition-transform ${open ? "rotate-180" : ""}`} />Data not available ({c.missing.length})
          </button>
          {open && <ul className="mt-1.5 space-y-1 text-[11px] text-muted-foreground">{c.missing.map((m, i) => <li key={i}>{m}</li>)}</ul>}
        </div>
      )}
    </div>
  );
}

export function RetentionOverview({ r }: { r?: Retention | null }) {
  return (
    <Section title="Data Retention Overview" description="Configured retention is what QRadar is set to keep; observed retention is what is actually on disk">
      {!r ? (
        <div className="rounded-lg border border-dashed px-4 py-8 text-center text-sm text-muted-foreground" data-testid="retention-unavailable">
          <div className="font-medium text-foreground">{NA}</div>
          Retention was not analysed for this assessment. Re-run the analysis to collect it from opt/qradar/conf/nva.conf and backup-recovery-config.xml.
        </div>
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">{r.cards.map((c) => <RetentionCardView key={c.key} c={c} />)}</div>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
            {(["ok", "warning", "critical", "unknown"] as RetentionStatus[]).map((s) => <span key={s} className="flex items-center gap-1.5"><span aria-hidden className="size-2 rounded-full" style={{ background: DOT[s].color }} />{DOT[s].label}: {s === "ok" ? "configured, no issue" : s === "warning" ? "partial information or needs attention" : s === "critical" ? "configuration issue" : "unavailable or not collected"}</span>)}
          </div>
          <p className="mt-2 text-[11px] text-muted-foreground">{r.note}</p>
        </>
      )}
    </Section>
  );
}
