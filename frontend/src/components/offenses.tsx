import { ArrowRight, Info } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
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
export const LEVEL: Record<OffenseLevel, { color: string; tone: string }> = {
  ok: { color: "hsl(var(--ok))", tone: "ok" },
  warning: { color: "hsl(var(--medium))", tone: "medium" },
  high: { color: "hsl(var(--high))", tone: "high" },
  critical: { color: "hsl(var(--critical))", tone: "critical" },
  unknown: { color: "hsl(var(--muted-foreground) / .5)", tone: "neutral" },
};
const REC_TONE: Record<string, string> = { ok: "ok", warning: "medium", high: "high", critical: "critical", unknown: "neutral" };
export const alertTone = (l: OffenseLevel) => (l === "ok" || l === "unknown" ? undefined : LEVEL[l].tone);
export const n = (v: number | null | undefined) => (v == null ? NA : fmtNum(v));
/** Utilization: one decimal from 1 % (and for 0), three below it - 101 of 100,000 is 0.101 %, not 0.1 %. */
export const fmtPct = (v: number) => `${v === 0 || v >= 1 ? v.toFixed(1) : v.toFixed(3)}%`;

/* ------------------------------------------------------------------ Overview Summary Card */

export function OffenseSummaryCard({ id, o }: { id: string; o?: Offenses | null }) {
  if (!o) {
    return (
      <Section title="Offenses" description="Offense volume & health status" data-testid="offense-summary-card">
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">Status</span>
          <Badge tone="neutral">Data Not Available</Badge>
        </div>
        <div className="mt-4 flex items-center justify-between text-xs text-muted-foreground">
          <span>Counts not in get_logs</span>
          <Link to={`/assessments/${id}/offenses`} className="inline-flex items-center gap-1 font-medium text-primary hover:underline">
            View Details <ArrowRight className="size-3" />
          </Link>
        </div>
      </Section>
    );
  }

  const s = o.stats;
  const act = o.thresholds.active;
  const tot = o.thresholds.total;
  const overallStatus = act.status === "critical" || tot.status === "critical" ? "critical"
    : act.status === "high" || tot.status === "high" ? "high"
    : act.status === "warning" || tot.status === "warning" ? "warning"
    : act.status === "ok" ? "ok" : "unknown";

  const statusLabel = act.status === "critical" || tot.status === "critical" ? "Critical"
    : act.status === "high" || tot.status === "high" ? "High Volume"
    : act.status === "warning" || tot.status === "warning" ? "Warning"
    : act.status === "ok" ? "Within limits" : "Data Not Available";

  const lb = s.total == null ? tot.lower_bound : undefined;
  const totalDisplay = s.total == null && lb != null ? `≥ ${fmtNum(lb)}` : n(s.total);

  return (
    <Section title="Offenses" description="Offense volume & health overview" data-testid="offense-summary-card" actions={<Badge tone={LEVEL[overallStatus].tone} dot>{statusLabel}</Badge>}>
      <div className="grid grid-cols-3 gap-3">
        <div className="rounded-md border bg-muted/20 p-2.5">
          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Total</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-foreground">{totalDisplay}</div>
        </div>
        <div className="rounded-md border bg-muted/20 p-2.5">
          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Active</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-foreground">{n(s.active)}</div>
        </div>
        <div className="rounded-md border bg-muted/20 p-2.5">
          <div className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">{s.dormant != null ? "Dormant" : "Inactive"}</div>
          <div className="mt-1 text-lg font-bold tabular-nums text-foreground">{s.dormant != null ? n(s.dormant) : n(s.inactive)}</div>
        </div>
      </div>
      <div className="mt-3 flex items-center justify-between border-t pt-2.5 text-xs">
        <span className="text-muted-foreground">
          {act.utilization_pct != null ? `Active utilization: ${fmtPct(act.utilization_pct)}` : "Dedicated threshold & tuning analysis"}
        </span>
        <Link
          to={`/assessments/${id}/offenses`}
          className="inline-flex items-center gap-1 font-semibold text-primary hover:underline"
          data-testid="offense-view-details"
        >
          View Details <ArrowRight className="size-3.5" />
        </Link>
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ Threshold Component */

export function Threshold({ p }: { p: OffensePanel }) {
  const l = LEVEL[p.status];
  const lb = p.count == null ? p.lower_bound : undefined; // exact count unknown: the Magistrate-tracked offenses are a lower bound
  return (
    <div className="card-surface p-4" data-testid={`offense-${p.key}`} data-status={p.status}>
      <div className="flex items-center justify-between gap-2">
        <span className="label-caps">{p.title} threshold</span>
        <Badge tone={l.tone} dot>{p.status_label}</Badge>
      </div>
      <div className="mt-3 flex items-end justify-between gap-3">
        <div>
          <div className="text-[11px] uppercase tracking-wide text-muted-foreground">Current count</div>
          <div className="text-2xl font-semibold tabular-nums leading-tight" data-testid={`offense-${p.key}-count`}>
            {lb != null ? `At least ${fmtNum(lb)}` : n(p.count)}
          </div>
        </div>
        <div className="text-right">
          <div className="text-[11px] uppercase tracking-wide text-muted-foreground">IBM default limit</div>
          <div className="text-lg font-semibold tabular-nums">{fmtNum(p.limit)}</div>
        </div>
      </div>
      <div className="mt-3">
        <div className="mb-1 flex items-center justify-between text-xs">
          <span className="text-muted-foreground">Utilization</span>
          <span className="font-semibold tabular-nums" style={{ color: p.utilization_pct == null ? undefined : l.color }} data-testid={`offense-${p.key}-pct`}>
            {p.utilization_pct != null ? fmtPct(p.utilization_pct) : lb != null ? `≥ ${(p.lower_bound_pct ?? 0).toFixed(1)}%` : NA}
          </span>
        </div>
        <Meter value={p.utilization_pct ?? (lb != null ? (p.lower_bound_pct ?? 0) : 0)} color={lb != null ? LEVEL.ok.color : l.color} />
        <div className="mt-1.5 flex items-center justify-between text-xs">
          <span className="text-muted-foreground">Remaining capacity</span>
          <span className="font-medium tabular-nums" data-testid={`offense-${p.key}-remaining`}>
            {lb != null && p.upper_remaining != null ? `At most ${fmtNum(p.upper_remaining)}` : n(p.remaining)}
          </span>
        </div>
      </div>
      {p.notes.length > 0 && (
        <ul className="mt-3 space-y-1 border-t pt-2 text-[11px] text-muted-foreground">
          {p.notes.map((x, i) => (
            <li key={i}>{x}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Counts Form */

export function CountsForm({ id, o }: { id: string; o: Offenses }) {
  const save = useSaveOffenseCounts(id);
  const clear = useClearOffenseCounts(id);
  const s = o.counts_source?.type === "consultant" ? o.stats : { total: null, active: null, inactive: null, dormant: null };
  const [f, setF] = useState({
    total: s.total?.toString() ?? "",
    active: s.active?.toString() ?? "",
    inactive: s.inactive?.toString() ?? "",
    dormant: s.dormant?.toString() ?? "",
    note: o.counts_source?.note ?? "",
  });
  const num = (v: string) => (v.trim() === "" ? null : Number(v));
  const bad = (v: string) => {
    const x = num(v);
    return x != null && (!Number.isInteger(x) || x < 0);
  };
  const total = num(f.total), active = num(f.active), inactive = num(f.inactive), dormant = num(f.dormant);
  const complete = total != null && active != null && inactive != null;
  const sum = (active ?? 0) + (inactive ?? 0) + (dormant ?? 0);
  const mismatch = complete && sum !== total;
  const invalid = bad(f.total) || bad(f.active) || bad(f.inactive) || bad(f.dormant);
  const submit = async () => {
    try {
      await save.mutateAsync({ total: total!, active: active!, inactive: inactive!, dormant, note: f.note.trim() || null });
      toast.success("Offense counts saved");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const field = (k: "total" | "active" | "inactive" | "dormant", label: string, hint?: string) => (
    <div className="space-y-1">
      <Label htmlFor={`oc-${k}`}>{label}</Label>
      <Input
        id={`oc-${k}`}
        inputMode="numeric"
        value={f[k]}
        aria-invalid={bad(f[k])}
        placeholder={hint}
        onChange={(e) => setF({ ...f, [k]: e.target.value })}
      />
    </div>
  );
  return (
    <div className="rounded-lg border bg-muted/30 p-4" data-testid="offense-form">
      <div className="text-sm font-medium">Enter offense counts</div>
      <p className="mt-1 text-xs text-muted-foreground">
        {o.missing[0] ?? "Counts were supplied by the consultant. Update them here after re-reading the console."}
      </p>
      <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
        {field("total", "Total offenses")}
        {field("active", "Active")}
        {field("inactive", "Inactive")}
        {field("dormant", "Dormant", "optional")}
      </div>
      <div className="mt-3 space-y-1">
        <Label htmlFor="oc-note">Note (where the counts were read, date/time)</Label>
        <Input id="oc-note" value={f.note} maxLength={500} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </div>
      {mismatch && (
        <p role="alert" className="mt-2 text-xs text-sev-critical">
          Active + {dormant != null ? "dormant + " : ""}inactive = {fmtNum(sum)} but total = {fmtNum(total!)}. The categories must be mutually exclusive and add up to the total.
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!complete || mismatch || invalid || save.isPending} onClick={() => void submit()}>
          Save counts
        </Button>
        {o.counts_source?.type === "consultant" && (
          <Button
            size="sm"
            variant="outline"
            disabled={clear.isPending}
            onClick={() => void clear.mutateAsync().then(() => toast.success("Offense counts cleared")).catch((e) => toast.error(errMsg(e)))}
          >
            Clear counts
          </Button>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Dedicated Offense Analysis View */

export function OffenseDetailView({ id, o, canEdit }: { id: string; o?: Offenses | null; canEdit: boolean }) {
  if (!o) {
    return (
      <div className="space-y-6">
        <Section title="Offense Overview" description="Offense volume compared with IBM's default process limits">
          <div className="rounded-lg border border-dashed px-4 py-8 text-center text-sm text-muted-foreground" data-testid="offense-unavailable">
            <div className="font-medium text-foreground">{NA}</div>
            Offense data could not be loaded.
          </div>
        </Section>
      </div>
    );
  }

  const s = o.stats, src = o.counts_source;
  const hasDormant = s.dormant != null;
  const lb = s.total == null ? o.thresholds.total.lower_bound : undefined;
  const act = o.thresholds.active;
  const tot = o.thresholds.total;

  const isHealthy = act.status === "ok" && (tot.status === "ok" || tot.status === "unknown");
  const healthLabel = isHealthy ? "Within Limits" : act.status === "critical" || tot.status === "critical" ? "Critical" : "Attention Required";
  const healthTone = isHealthy ? "ok" : act.status === "critical" || tot.status === "critical" ? "critical" : "medium";

  return (
    <div className="space-y-6">
      {/* SECTION 1: Executive Summary */}
      <Section title="Executive Summary" description="Overview of total, active, dormant and inactive offense counts">
        <div className={`grid gap-3 ${hasDormant ? "grid-cols-2 lg:grid-cols-4" : "grid-cols-1 sm:grid-cols-3"}`}>
          <Kpi
            label="Total offenses"
            value={<span data-testid="offense-kpi-total">{s.total == null && lb != null ? `≥ ${fmtNum(lb)}` : n(s.total)}</span>}
            tone={alertTone(o.thresholds.total.status)}
            sub={s.total == null && lb != null ? "Active + dormant; exact total not logged" : undefined}
          />
          <Kpi
            label="Active offenses"
            value={<span data-testid="offense-kpi-active">{n(s.active)}</span>}
            tone={s.active == null ? undefined : "ok"}
            sub="Receiving event updates"
          />
          <Kpi
            label="Inactive offenses"
            value={<span data-testid="offense-kpi-inactive">{n(s.inactive)}</span>}
            sub="No updates for five days"
          />
          {hasDormant && (
            <Kpi
              label="Dormant offenses"
              value={<span data-testid="offense-kpi-dormant">{n(s.dormant)}</span>}
              tone="medium"
              sub="No update for 30 minutes"
            />
          )}
        </div>

        {o.reconciliation.checked && (
          <p className={`mt-3 text-xs ${o.reconciliation.ok ? "text-muted-foreground" : "text-sev-critical font-medium"}`} data-testid="offense-reconciliation">
            {o.reconciliation.ok
              ? `Categories reconcile with the total (${hasDormant ? "active + dormant + inactive" : "active + inactive"} = total).`
              : o.warnings[0]}
          </p>
        )}

        <p className="mt-2 text-xs font-semibold text-foreground" data-testid="offense-source-label">
          {o.source_label ?? "Offense Inventory: Not Available"}
        </p>

        {src?.type === "database" && (
          <div className="mt-1 space-y-1 text-xs text-muted-foreground" data-testid="offense-source">
            <p>
              Current offense inventory by status read from the PostgreSQL <span className="font-mono">offense</span> table
              {src.snapshot_date ? ` (snapshot ${src.snapshot_date})` : ""}{src.file ? ` · ${src.file}` : ""}. Magistrate log samples are historical trends and are shown separately.
            </p>
            {src.nested_only && <p>The export comes from a nested managed-host package, not the Console bundle root.</p>}
            {o.warnings.slice(o.reconciliation.ok === false ? 1 : 0).map((w, i) => (
              <p key={i} className="font-medium text-sev-critical" role="alert">{w}</p>
            ))}
          </div>
        )}

        {src?.type === "consultant" && (
          <p className="mt-2 text-xs text-muted-foreground" data-testid="offense-source">
            Counts supplied by {src.entered_by ?? "a consultant"}{src.entered_at ? ` on ${fmtDate(src.entered_at)}` : ""}{src.note ? ` · ${src.note}` : ""}. They are not part of the get_logs bundle.
          </p>
        )}

        {src?.type === "magistrate_log" && (
          <p className="mt-2 text-xs text-muted-foreground" data-testid="offense-source">
            Active and dormant offenses are observed in the Console Magistrate log ({src.file}) - historical samples, not an inventory - last sampled {src.sampled_at ? fmtDate(src.sampled_at) : "n/a"}; {fmtNum(src.samples ?? 0)} samples{src.first_seen ? ` since ${fmtDate(src.first_seen)}` : ""}, peak active {fmtNum(src.peak_active ?? 0)}. Total, inactive and closed offenses are not logged.
          </p>
        )}
      </Section>

      {/* SECTION 2: Offense Health */}
      <Section title="Offense Health" description="Health evaluation, threshold utilization, and activity indicators">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="card-surface p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between">
              <span className="label-caps">Threshold Status</span>
              <Badge tone={healthTone} dot>{healthLabel}</Badge>
            </div>
            <div className="mt-2">
              <div className="text-2xl font-bold">{healthLabel}</div>
              <p className="text-xs text-muted-foreground mt-1">
                {isHealthy
                  ? "Offense counts are below IBM's default limits. This is threshold utilization only; it does not assess offense quality or tuning."
                  : "Threshold warnings or volume limits detected."}
              </p>
            </div>
          </div>

          <div className="card-surface p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between">
              <span className="label-caps">Active Utilization</span>
              <span className="text-sm font-bold tabular-nums" style={{ color: act.utilization_pct == null ? undefined : LEVEL[act.status].color }}>
                {act.utilization_pct != null ? fmtPct(act.utilization_pct) : NA}
              </span>
            </div>
            <div className="mt-2">
              <Meter value={act.utilization_pct ?? 0} color={LEVEL[act.status].color} />
              <div className="mt-2 text-xs text-muted-foreground flex justify-between">
                <span>Process limit: 2,500</span>
                <span>{act.remaining != null ? `${fmtNum(act.remaining)} remaining` : ""}</span>
              </div>
            </div>
          </div>

          <div className="card-surface p-4 flex flex-col justify-between sm:col-span-2 lg:col-span-1">
            <div className="flex items-center justify-between">
              <span className="label-caps">Total Utilization</span>
              <span className="text-sm font-bold tabular-nums" style={{ color: tot.utilization_pct == null ? undefined : LEVEL[tot.status].color }}>
                {tot.utilization_pct != null ? fmtPct(tot.utilization_pct) : lb != null ? `≥ ${(tot.lower_bound_pct ?? 0).toFixed(1)}%` : NA}
              </span>
            </div>
            <div className="mt-2">
              <Meter value={tot.utilization_pct ?? (lb != null ? (tot.lower_bound_pct ?? 0) : 0)} color={LEVEL[tot.status].color} />
              <div className="mt-2 text-xs text-muted-foreground flex justify-between">
                <span>Process limit: 100,000</span>
                <span>{tot.remaining != null ? `${fmtNum(tot.remaining)} remaining` : lb != null && tot.upper_remaining != null ? `≤ ${fmtNum(tot.upper_remaining)} rem.` : ""}</span>
              </div>
            </div>
          </div>
        </div>

        {o.limit_notifications.length > 0 && (
          <div className="mt-4 rounded-lg border border-sev-critical/30 bg-sev-critical/10 p-3">
            <ul className="space-y-1.5 text-xs" aria-label="QRadar offense limit notifications">
              {o.limit_notifications.map((x) => (
                <li key={x.metric} className="flex items-center gap-2">
                  <Badge tone="critical">QRadar notification</Badge>
                  <span className="text-foreground">
                    The {x.metric === "active" ? "maximum number of active offenses" : "maximum number of offenses"} has been reached ({x.occurrences}× in the collected logs{x.last_seen ? `, last ${fmtDate(x.last_seen)}` : ""}).
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {(o.activity || o.purge) && (
          <p className="mt-3 text-xs text-muted-foreground" data-testid="offense-activity">
            {o.activity ? `In the logged period ${fmtNum(o.activity.made_dormant)} active offenses became dormant and ${fmtNum(o.activity.set_inactive)} dormant offenses became inactive. ` : ""}
            {o.purge ? `The offense purge job ran ${fmtNum(o.purge.runs)} times, purged ${fmtNum(o.purge.purged)} offenses and applied a retention period of ${Math.round(o.purge.retention_seconds / 86400)} days.` : ""}
          </p>
        )}
      </Section>

      {/* SECTION 3: Threshold Analysis */}
      <Section title="Threshold Analysis" description="Comparison with IBM's documented default process limits">
        <div className="grid gap-4 lg:grid-cols-2">
          <Threshold p={o.thresholds.active} />
          <Threshold p={o.thresholds.total} />
        </div>
        <p className="mt-3 flex items-start gap-1.5 text-xs text-muted-foreground">
          <Info className="mt-0.5 size-3.5 shrink-0" />
          {o.limits_note}
        </p>
      </Section>

      {/* SECTION 4: Recommendations */}
      <Section title="Recommendations & Tuning" description="Actionable recommendations and investigation guidance">
        <ul className="space-y-2.5" aria-label="Offense recommendations">
          {o.recommendations.map((r, i) => (
            <li key={i} className="flex items-start gap-3 rounded-lg border bg-card p-3 text-sm shadow-xs" data-testid="offense-reco" data-level={r.level}>
              <Badge tone={REC_TONE[r.level] ?? "neutral"}>
                {r.level === "unknown" ? NA : r.level === "ok" ? "OK" : r.level === "critical" ? "Critical" : "Attention"}
              </Badge>
              <div className="flex-1">
                <span className="font-semibold text-foreground">{r.title}. </span>
                <span className="text-muted-foreground">{r.text}</span>
              </div>
            </li>
          ))}
        </ul>
      </Section>

      {/* SECTION 5: Technical Details */}
      <Section title="Technical Details" description="Magistrate diagnostics, lifecycle definitions and counts entry">
        <details className="rounded-lg border bg-card p-4 text-sm" open={false}>
          <summary className="cursor-pointer font-semibold text-foreground flex items-center justify-between">
            <span>Magistrate Analysis & Lifecycle Definitions</span>
            <span className="text-xs text-muted-foreground font-normal">Click to expand</span>
          </summary>
          <div className="mt-4 space-y-4 border-t pt-3">
            <div>
              <div className="label-caps mb-1.5 text-xs">Offense Lifecycle Definitions</div>
              <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
                {o.lifecycle.map((x, i) => (
                  <li key={i}>{x}</li>
                ))}
              </ul>
              <p className="mt-2 text-xs text-muted-foreground">
                Dormant offenses are not inactive offenses: a dormant offense becomes active again when it receives an event update.
              </p>
            </div>

            {src?.type !== "magistrate_log" && o.historical && (
              <div className="rounded-md border bg-muted/20 p-3 text-xs space-y-1" data-testid="offense-historical">
                <div className="font-semibold text-foreground mb-1">Historical Magistrate Analysis</div>
                <div className="text-muted-foreground">{o.historical.note}</div>
                <div><span className="text-muted-foreground">Log File:</span> <span className="font-mono">{o.historical.files[0]}</span></div>
                <div><span className="text-muted-foreground">Total Samples:</span> {fmtNum(o.historical.samples ?? 0)}</div>
                {o.historical.first_seen && <div><span className="text-muted-foreground">First Seen:</span> {fmtDate(o.historical.first_seen)}</div>}
                {o.historical.last_seen && <div><span className="text-muted-foreground">Last Sampled:</span> {fmtDate(o.historical.last_seen)} - {n(o.historical.active)} active / {n(o.historical.dormant)} dormant</div>}
                <div><span className="text-muted-foreground">Peak Active Observed:</span> {fmtNum(o.historical.peak_active ?? 0)}</div>
                <div><span className="text-muted-foreground">Peak Dormant Observed:</span> {fmtNum(o.historical.peak_dormant ?? 0)}</div>
              </div>
            )}

            {src?.type === "magistrate_log" && (
              <div className="rounded-md border bg-muted/20 p-3 text-xs space-y-1">
                <div className="font-semibold text-foreground mb-1">Magistrate Log Metrics</div>
                <div><span className="text-muted-foreground">Log File:</span> <span className="font-mono">{src.file}</span></div>
                <div><span className="text-muted-foreground">Total Samples:</span> {fmtNum(src.samples ?? 0)}</div>
                {src.first_seen && <div><span className="text-muted-foreground">First Seen:</span> {fmtDate(src.first_seen)}</div>}
                {src.sampled_at && <div><span className="text-muted-foreground">Last Sampled:</span> {fmtDate(src.sampled_at)}</div>}
                <div><span className="text-muted-foreground">Peak Active Observed:</span> {fmtNum(src.peak_active ?? 0)}</div>
                <div><span className="text-muted-foreground">Peak Dormant Observed:</span> {fmtNum(src.peak_dormant ?? 0)}</div>
                {src.max_offense_id != null && <div><span className="text-muted-foreground">Max Offense ID:</span> #{src.max_offense_id}</div>}
              </div>
            )}
          </div>
        </details>

        <div className="mt-4">
          {canEdit && src?.type !== "database" ? (
            <CountsForm key={`${src?.entered_at ?? "none"}`} id={id} o={o} />
          ) : (
            o.missing.length > 0 && (
              <p className="text-xs text-muted-foreground" data-testid="offense-readonly">
                {o.missing[0]} A user with edit permission can enter them.
              </p>
            )
          )}
        </div>
      </Section>
    </div>
  );
}

/* Backwards compatibility export for existing tests / references */
export function OffenseOverview({ id, o, canEdit }: { id: string; o?: Offenses | null; canEdit: boolean }) {
  return (
    <div>
      <div className="mb-4">
        <h2 className="text-lg font-semibold tracking-tight">Offense Overview</h2>
      </div>
      <OffenseDetailView id={id} o={o} canEdit={canEdit} />
    </div>
  );
}
