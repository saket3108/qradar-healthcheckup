import { Info } from "lucide-react";
import { useState } from "react";
import { Kpi, Section } from "@/components/common";
import { Meter } from "@/components/charts/gauges";
import { Badge } from "@/components/ui/badges";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/primitives";
import { toast } from "@/components/ui/toast";
import { useClearOffenseCounts, useSaveOffenseCounts } from "@/lib/queries";
import { errMsg, fmtDate, fmtNum } from "@/lib/utils";
import type { OffenseLevel, OffensePanel, Offenses } from "@/types";

const NA = "Data Not Available";
const LEVEL: Record<OffenseLevel, { color: string; tone: string }> = {
  ok: { color: "hsl(var(--ok))", tone: "ok" },
  warning: { color: "hsl(var(--medium))", tone: "medium" },
  high: { color: "hsl(var(--high))", tone: "high" },
  critical: { color: "hsl(var(--critical))", tone: "critical" },
  unknown: { color: "hsl(var(--muted-foreground) / .5)", tone: "neutral" },
};
const REC_TONE: Record<string, string> = { ok: "ok", warning: "medium", high: "high", critical: "critical", unknown: "neutral" };
/** Only a warning-or-worse threshold colours a summary card. */
const alertTone = (l: OffenseLevel) => (l === "ok" || l === "unknown" ? undefined : LEVEL[l].tone);
const n = (v: number | null | undefined) => (v == null ? NA : fmtNum(v));

function Threshold({ p }: { p: OffensePanel }) {
  const l = LEVEL[p.status];
  const lb = p.count == null ? p.lower_bound : undefined; // exact count unknown: the Magistrate-tracked offenses are a lower bound
  return (
    <div className="card-surface p-4" data-testid={`offense-${p.key}`} data-status={p.status}>
      <div className="flex items-center justify-between gap-2"><span className="label-caps">{p.title} threshold</span><Badge tone={l.tone} dot>{p.status_label}</Badge></div>
      <div className="mt-3 flex items-end justify-between gap-3">
        <div><div className="text-[11px] uppercase tracking-wide text-muted-foreground">Current count</div><div className="text-2xl font-semibold tabular-nums leading-tight" data-testid={`offense-${p.key}-count`}>{lb != null ? `At least ${fmtNum(lb)}` : n(p.count)}</div></div>
        <div className="text-right"><div className="text-[11px] uppercase tracking-wide text-muted-foreground">IBM default limit</div><div className="text-lg font-semibold tabular-nums">{fmtNum(p.limit)}</div></div>
      </div>
      <div className="mt-3">
        <div className="mb-1 flex items-center justify-between text-xs"><span className="text-muted-foreground">Utilization</span><span className="font-semibold tabular-nums" style={{ color: p.utilization_pct == null ? undefined : l.color }} data-testid={`offense-${p.key}-pct`}>{p.utilization_pct != null ? `${p.utilization_pct.toFixed(1)}%` : lb != null ? `≥ ${(p.lower_bound_pct ?? 0).toFixed(1)}%` : NA}</span></div>
        <Meter value={p.utilization_pct ?? (lb != null ? (p.lower_bound_pct ?? 0) : 0)} color={lb != null ? LEVEL.ok.color : l.color} />
        <div className="mt-1.5 flex items-center justify-between text-xs"><span className="text-muted-foreground">Remaining capacity</span><span className="font-medium tabular-nums" data-testid={`offense-${p.key}-remaining`}>{lb != null && p.upper_remaining != null ? `At most ${fmtNum(p.upper_remaining)}` : n(p.remaining)}</span></div>
      </div>
      {p.notes.length > 0 && <ul className="mt-3 space-y-1 border-t pt-2 text-[11px] text-muted-foreground">{p.notes.map((x, i) => <li key={i}>{x}</li>)}</ul>}
    </div>
  );
}

function CountsForm({ id, o }: { id: string; o: Offenses }) {
  const save = useSaveOffenseCounts(id);
  const clear = useClearOffenseCounts(id);
  const s = o.counts_source?.type === "consultant" ? o.stats : { total: null, active: null, inactive: null, dormant: null };
  const [f, setF] = useState({ total: s.total?.toString() ?? "", active: s.active?.toString() ?? "", inactive: s.inactive?.toString() ?? "", dormant: s.dormant?.toString() ?? "", note: o.counts_source?.note ?? "" });
  const num = (v: string) => (v.trim() === "" ? null : Number(v));
  const bad = (v: string) => { const x = num(v); return x != null && (!Number.isInteger(x) || x < 0); };
  const total = num(f.total), active = num(f.active), inactive = num(f.inactive), dormant = num(f.dormant);
  const complete = total != null && active != null && inactive != null;
  const sum = (active ?? 0) + (inactive ?? 0) + (dormant ?? 0);
  const mismatch = complete && sum !== total;
  const invalid = bad(f.total) || bad(f.active) || bad(f.inactive) || bad(f.dormant);
  const submit = async () => {
    try { await save.mutateAsync({ total: total!, active: active!, inactive: inactive!, dormant, note: f.note.trim() || null }); toast.success("Offense counts saved"); } catch (e) { toast.error(errMsg(e)); }
  };
  const field = (k: "total" | "active" | "inactive" | "dormant", label: string, hint?: string) => (
    <div className="space-y-1"><Label htmlFor={`oc-${k}`}>{label}</Label><Input id={`oc-${k}`} inputMode="numeric" value={f[k]} aria-invalid={bad(f[k])} placeholder={hint} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></div>
  );
  return (
    <div className="rounded-lg border bg-muted/30 p-4" data-testid="offense-form">
      <div className="text-sm font-medium">Enter offense counts</div>
      <p className="mt-1 text-xs text-muted-foreground">{o.missing[0] ?? "Counts were supplied by the consultant. Update them here after re-reading the console."}</p>
      <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">{field("total", "Total offenses")}{field("active", "Active")}{field("inactive", "Inactive")}{field("dormant", "Dormant", "optional")}</div>
      <div className="mt-3 space-y-1"><Label htmlFor="oc-note">Note (where the counts were read, date/time)</Label><Input id="oc-note" value={f.note} maxLength={500} onChange={(e) => setF({ ...f, note: e.target.value })} /></div>
      {mismatch && <p role="alert" className="mt-2 text-xs text-sev-critical">Active + {dormant != null ? "dormant + " : ""}inactive = {fmtNum(sum)} but total = {fmtNum(total!)}. The categories must be mutually exclusive and add up to the total.</p>}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!complete || mismatch || invalid || save.isPending} onClick={() => void submit()}>Save counts</Button>
        {o.counts_source?.type === "consultant" && <Button size="sm" variant="outline" disabled={clear.isPending} onClick={() => void clear.mutateAsync().then(() => toast.success("Offense counts cleared")).catch((e) => toast.error(errMsg(e)))}>Clear counts</Button>}
      </div>
    </div>
  );
}

export function OffenseOverview({ id, o, canEdit }: { id: string; o?: Offenses | null; canEdit: boolean }) {
  if (!o) {
    return (
      <Section title="Offense Overview" description="Offense volume compared with IBM's default process limits">
        <div className="rounded-lg border border-dashed px-4 py-8 text-center text-sm text-muted-foreground" data-testid="offense-unavailable"><div className="font-medium text-foreground">{NA}</div>Offense data could not be loaded.</div>
      </Section>
    );
  }
  const s = o.stats, src = o.counts_source;
  const hasDormant = s.dormant != null;
  const lb = s.total == null ? o.thresholds.total.lower_bound : undefined;
  return (
    <Section title="Offense Overview" description="Offense volume compared with IBM's default process limits">
      <div className={`grid gap-3 ${hasDormant ? "grid-cols-2 lg:grid-cols-4" : "grid-cols-1 sm:grid-cols-3"}`}>
        <Kpi label="Total offenses" value={<span data-testid="offense-kpi-total">{s.total == null && lb != null ? `≥ ${fmtNum(lb)}` : n(s.total)}</span>} tone={alertTone(o.thresholds.total.status)} sub={s.total == null && lb != null ? "Active + dormant; exact total not logged" : undefined} />
        <Kpi label="Active offenses" value={<span data-testid="offense-kpi-active">{n(s.active)}</span>} tone={s.active == null ? undefined : "ok"} sub="Receiving event updates" />
        <Kpi label="Inactive offenses" value={<span data-testid="offense-kpi-inactive">{n(s.inactive)}</span>} sub="No updates for five days" />
        {hasDormant && <Kpi label="Dormant offenses" value={<span data-testid="offense-kpi-dormant">{n(s.dormant)}</span>} tone="medium" sub="No update for 30 minutes" />}
      </div>
      {o.reconciliation.checked && (
        <p className={`mt-2 text-xs ${o.reconciliation.ok ? "text-muted-foreground" : "text-sev-critical"}`} data-testid="offense-reconciliation">
          {o.reconciliation.ok ? `Categories reconcile with the total (${hasDormant ? "active + dormant + inactive" : "active + inactive"} = total).` : o.warnings[0]}
        </p>
      )}
      {src?.type === "consultant" && <p className="mt-1 text-[11px] text-muted-foreground" data-testid="offense-source">Counts supplied by {src.entered_by ?? "a consultant"}{src.entered_at ? ` on ${fmtDate(src.entered_at)}` : ""}{src.note ? ` · ${src.note}` : ""}. They are not part of the get_logs bundle.</p>}
      {src?.type === "magistrate_log" && <p className="mt-1 text-[11px] text-muted-foreground" data-testid="offense-source">Active and dormant offenses come from the Console Magistrate log ({src.file}), last sampled {src.sampled_at ? fmtDate(src.sampled_at) : "n/a"}; {fmtNum(src.samples ?? 0)} samples{src.first_seen ? ` since ${fmtDate(src.first_seen)}` : ""}, peak active {fmtNum(src.peak_active ?? 0)}. Total, inactive and closed offenses are not logged.</p>}
      {(o.activity || o.purge) && <p className="mt-1 text-[11px] text-muted-foreground" data-testid="offense-activity">
        {o.activity ? `In the logged period ${fmtNum(o.activity.made_dormant)} active offenses became dormant and ${fmtNum(o.activity.set_inactive)} dormant offenses became inactive. ` : ""}
        {o.purge ? `The offense purge job ran ${fmtNum(o.purge.runs)} times, purged ${fmtNum(o.purge.purged)} offenses and applied a retention period of ${Math.round(o.purge.retention_seconds / 86400)} days.` : ""}</p>}

      <div className="mt-4 grid gap-4 lg:grid-cols-2"><Threshold p={o.thresholds.active} /><Threshold p={o.thresholds.total} /></div>
      <p className="mt-2 flex items-start gap-1.5 text-[11px] text-muted-foreground"><Info className="mt-0.5 size-3 shrink-0" />{o.limits_note}</p>

      {o.limit_notifications.length > 0 && (
        <ul className="mt-3 space-y-1 text-xs" aria-label="QRadar offense limit notifications">
          {o.limit_notifications.map((x) => <li key={x.metric}><Badge tone="critical">QRadar notification</Badge> <span className="ml-1">The {x.metric === "active" ? "maximum number of active offenses" : "maximum number of offenses"} has been reached ({x.occurrences}× in the collected logs{x.last_seen ? `, last ${fmtDate(x.last_seen)}` : ""}).</span></li>)}
        </ul>
      )}

      <div className="mt-4"><div className="label-caps mb-2">Recommendations</div>
        <ul className="space-y-2" aria-label="Offense recommendations">
          {o.recommendations.map((r, i) => (
            <li key={i} className="flex items-start gap-3 rounded-md border px-3 py-2 text-sm" data-testid="offense-reco" data-level={r.level}>
              <Badge tone={REC_TONE[r.level] ?? "neutral"}>{r.level === "unknown" ? NA : r.level === "ok" ? "OK" : r.level === "critical" ? "Critical" : "Attention"}</Badge>
              <span><span className="font-medium">{r.title}. </span>{r.text}</span>
            </li>
          ))}
        </ul>
      </div>

      <details className="mt-4 rounded-md border px-3 py-2 text-sm">
        <summary className="cursor-pointer font-medium">Offense lifecycle definitions</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-muted-foreground">{o.lifecycle.map((x, i) => <li key={i}>{x}</li>)}</ul>
        <p className="mt-2 text-xs text-muted-foreground">Dormant offenses are not inactive offenses: a dormant offense becomes active again when it receives an event update.</p>
      </details>

      {canEdit
        ? <div className="mt-4"><CountsForm key={`${src?.entered_at ?? "none"}`} id={id} o={o} /></div>
        : o.missing.length > 0 && <p className="mt-4 text-xs text-muted-foreground" data-testid="offense-readonly">{o.missing[0]} A user with edit permission can enter them.</p>}
    </Section>
  );
}
