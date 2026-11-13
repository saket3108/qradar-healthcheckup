import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { AlertTriangle, AppWindow, Bell, Brain, CheckCircle2, ChevronDown, Circle, Cpu, Database, FileArchive, Loader2, RotateCw, ScrollText, Server, Sparkles, XCircle } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { CountUp } from "@/components/analysis/CountUp";
import { activityText, buildTimeline, insights, liveStats, MESSAGE_LIMIT, parseDetails, truncateMessage, type LiveStats, type TimelineState } from "@/lib/analysis";
import { useResume } from "@/lib/queries";
import { cn } from "@/lib/utils";
import type { Assessment, StageInfo } from "@/types";

/* ------------------------------------------------------------------ progress bar */

export function GlowBar({ value, className }: { value: number; className?: string }) {
  const reduce = useReducedMotion();
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div role="progressbar" aria-label="Analysis progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct)} className={cn("relative h-3 w-full rounded-full bg-muted/70 p-[2px]", className)}>
      <motion.div className="relative h-full overflow-hidden rounded-full bg-ai-gradient bg-[length:200%_100%] shadow-[0_0_18px_hsl(var(--primary)/.65)]" initial={false} animate={{ width: `${pct}%` }} transition={reduce ? { duration: 0 } : { type: "spring", stiffness: 70, damping: 20 }}
        style={{ minWidth: pct > 0 ? 8 : 0 }}>
        {!reduce && pct < 100 && <span aria-hidden className="absolute inset-y-0 left-0 w-1/3 animate-sheen bg-gradient-to-r from-transparent via-white/50 to-transparent" />}
      </motion.div>
      {!reduce && pct > 0 && pct < 100 && <motion.span aria-hidden className="pointer-events-none absolute top-1/2 size-4 -translate-x-1/2 -translate-y-1/2 rounded-full bg-white shadow-[0_0_14px_3px_hsl(var(--primary)/.8)]" initial={false} animate={{ left: `${pct}%` }} transition={{ type: "spring", stiffness: 70, damping: 20 }} />}
    </div>
  );
}

/* ------------------------------------------------------------------ hero */

function AiOrb({ failed, active }: { failed: boolean; active: boolean }) {
  return (
    <div aria-hidden className="relative grid size-14 shrink-0 place-items-center">
      {active && <><span className="absolute inset-0 animate-ringPing rounded-full bg-primary/30" /><span className="absolute inset-1 animate-glowPulse rounded-full bg-info/30 blur-md" /></>}
      <span className={cn("relative grid size-12 place-items-center rounded-full text-white", failed ? "bg-sev-critical" : "bg-ai-gradient shadow-[0_0_26px_hsl(var(--primary)/.6)]")}>
        {failed ? <AlertTriangle className="size-6" /> : active ? <Brain className="size-6" /> : <Sparkles className="size-6" />}
      </span>
    </div>
  );
}

const CHIPS: { key: keyof LiveStats; label: string; icon: typeof Server }[] = [
  { key: "files", label: "Files Processed", icon: FileArchive },
  { key: "hosts", label: "Hosts Found", icon: Server },
  { key: "notifications", label: "Notifications Found", icon: Bell },
  { key: "logSources", label: "Log Sources Found", icon: ScrollText },
  { key: "applications", label: "Applications Found", icon: AppWindow },
];

function Hero({ a, stats }: { a: Assessment; stats: LiveStats }) {
  const failed = a.status === "failed";
  const queued = a.status === "queued";
  const active = !failed && !queued;
  const pct = Math.round(a.progress);
  return (
    <section aria-label="Analysis status" className="ai-glass ai-border relative overflow-hidden rounded-xl p-5 sm:p-7">
      <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-80" />
      <div className="relative">
        <div className="flex flex-wrap items-start gap-4">
          <AiOrb failed={failed} active={active} />
          <div className="min-w-0 flex-1">
            <h2 className="text-2xl font-semibold tracking-tight sm:text-3xl lg:text-4xl">
              {failed ? "Analysis failed" : queued ? <span className="text-gradient">Queued for analysis</span> : <span className="text-gradient">AI-Powered QRadar Assessment</span>}
            </h2>
            <p className="mt-1.5 max-w-3xl text-sm text-muted-foreground sm:text-base">
              {failed ? "The job stopped. Completed stages are checkpointed, so you can resume without starting over."
                : "Analyzing architecture, performance, notifications, licensing and health indicators."}
            </p>
          </div>
        </div>

        {!failed && (
          <>
            <div aria-live="polite" className="mt-6 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-background/40 px-3.5 py-2.5">
              <span className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-primary">
                <span className="relative flex size-2.5"><span className="absolute inline-flex size-full animate-ringPing rounded-full bg-primary/60" /><span className="relative inline-flex size-2.5 rounded-full bg-primary" /></span>
                {queued ? "AI Engine Standing By" : "AI Engine Active"}
              </span>
              <span className="min-w-0 break-words text-sm font-medium sm:text-base">{activityText(a)}</span>
            </div>
            <div className="mt-5">
              <div className="mb-2 flex items-baseline justify-between gap-3">
                <span className="label-caps">Overall progress</span>
                <span className="text-2xl font-semibold tabular-nums sm:text-3xl">{pct}% complete</span>
              </div>
              <GlowBar value={a.progress} />
            </div>
            <dl className="mt-5 grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
              {CHIPS.map((c) => (
                <div key={c.key} className="min-w-0 rounded-lg border bg-background/40 px-3 py-2">
                  <dt className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground"><c.icon className="size-3.5 shrink-0 text-primary" /><span className="truncate">{c.label}</span></dt>
                  <dd className="mt-0.5 text-lg font-semibold tabular-nums"><CountUp value={stats[c.key]} /></dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ live cards */

const CARDS: { key: keyof LiveStats; label: string; icon: typeof Server; tone: string }[] = [
  { key: "hosts", label: "Hosts", icon: Server, tone: "from-primary/25 to-primary/5 text-primary" },
  { key: "logSources", label: "Log Sources", icon: ScrollText, tone: "from-info/25 to-info/5 text-info" },
  { key: "notifications", label: "Notifications", icon: Bell, tone: "from-[hsl(174_70%_45%/.25)] to-[hsl(174_70%_45%/.05)] text-[hsl(174_70%_40%)]" },
  { key: "dbRecords", label: "Database Records", icon: Database, tone: "from-primary/25 to-info/5 text-primary" },
  { key: "cpuSamples", label: "CPU Samples", icon: Cpu, tone: "from-info/25 to-primary/5 text-info" },
];

function LiveCards({ stats, running }: { stats: LiveStats; running: boolean }) {
  return (
    <ul aria-label="Live analysis" className="grid grid-cols-1 gap-3 min-[480px]:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-5">
      {CARDS.map((c, i) => {
        const known = stats[c.key] != null;
        return (
          <motion.li key={c.key} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.06, duration: 0.35 }}
            className="ai-glass relative min-w-0 overflow-hidden rounded-xl p-4">
            <div className={cn("mb-3 grid size-9 place-items-center rounded-lg bg-gradient-to-br", c.tone)}><c.icon className="size-[18px]" /></div>
            <div className="truncate text-3xl font-semibold tabular-nums tracking-tight sm:text-4xl"><CountUp value={stats[c.key]} /></div>
            <div className="mt-1 flex items-center gap-2"><span className="label-caps truncate">{c.label}</span>
              {running && !known && <span aria-hidden className="h-1.5 w-8 animate-pulseDot rounded-full bg-muted-foreground/30" />}
            </div>
            {running && known && <span aria-hidden className="absolute right-3 top-3 size-1.5 animate-pulseDot rounded-full bg-primary" />}
          </motion.li>
        );
      })}
    </ul>
  );
}

/* ------------------------------------------------------------------ stage timeline */

function StepIcon({ state }: { state: TimelineState["state"] }) {
  if (state === "done") return <motion.span initial={{ scale: 0.3 }} animate={{ scale: 1 }} transition={{ type: "spring", stiffness: 380, damping: 16 }} className="grid size-8 place-items-center rounded-full bg-sev-ok text-white"><CheckCircle2 className="size-[18px]" /></motion.span>;
  if (state === "running") return (
    <span className="relative grid size-8 place-items-center">
      <span aria-hidden className="absolute inset-0 animate-ringPing rounded-full bg-primary/40" />
      <span className="relative grid size-8 place-items-center rounded-full bg-ai-gradient text-white shadow-[0_0_14px_hsl(var(--primary)/.7)]"><Loader2 className="size-4 animate-spin" /></span>
    </span>
  );
  if (state === "failed") return <span className="grid size-8 place-items-center rounded-full bg-sev-critical text-white"><XCircle className="size-[18px]" /></span>;
  return <span className="grid size-8 place-items-center rounded-full border-2 border-dashed border-muted-foreground/30 text-muted-foreground/50"><Circle className="size-3" /></span>;
}

const STATE_LABEL = { done: "Completed", running: "Running", pending: "Pending", failed: "Failed" } as const;

function Timeline({ steps }: { steps: TimelineState[] }) {
  return (
    <ol aria-label="Analysis stages" className="relative">
      {steps.map((s, i) => (
        <li key={s.key} data-state={s.state} className="relative flex min-w-0 gap-3 pb-4 last:pb-0">
          {i < steps.length - 1 && <span aria-hidden className="absolute left-4 top-8 -ml-px h-[calc(100%-2rem)] w-0.5 overflow-hidden rounded-full bg-muted"><motion.span className="block w-full bg-ai-gradient" initial={false} animate={{ height: s.state === "done" ? "100%" : s.state === "running" ? `${Math.round(s.progress * 100)}%` : "0%" }} transition={{ duration: 0.5 }} /></span>}
          <StepIcon state={s.state} />
          <div className="min-w-0 flex-1 pt-1">
            <div className="flex flex-wrap items-center gap-x-2">
              <span className={cn("text-sm font-semibold", s.state === "pending" && "text-muted-foreground")}>{s.label}</span>
              <span className={cn("rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide",
                s.state === "done" && "bg-sev-ok/15 text-sev-ok", s.state === "running" && "bg-primary/15 text-primary", s.state === "failed" && "bg-sev-critical/15 text-sev-critical", s.state === "pending" && "bg-muted text-muted-foreground")}>{STATE_LABEL[s.state]}</span>
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}

/* ------------------------------------------------------------------ AI insights */

function Insights({ stats }: { stats: LiveStats }) {
  const list = useMemo(() => insights(stats), [stats]);
  return (
    <div aria-live="polite">
      {list.length === 0
        ? <p className="text-sm text-muted-foreground">Findings will appear here as the archive is analysed…</p>
        : <ul className="grid gap-2">
          <AnimatePresence initial={false}>
            {list.map((it) => (
              <motion.li key={it.key} layout initial={{ opacity: 0, x: -12 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0 }} className="flex min-w-0 items-start gap-2.5 rounded-lg border bg-background/40 px-3 py-2 text-sm">
                <Sparkles className="mt-0.5 size-4 shrink-0 text-info" /><span className="min-w-0 break-words">{it.text}</span>
              </motion.li>
            ))}
          </AnimatePresence>
        </ul>}
    </div>
  );
}

/* ------------------------------------------------------------------ stage rows (overflow-safe) */

const DOT: Record<StageInfo["status"], string> = { done: "bg-sev-ok", running: "animate-pulseDot bg-primary", failed: "bg-sev-critical", skipped: "bg-sev-medium", pending: "bg-muted-foreground/30" };

export function StageRow({ s }: { s: StageInfo }) {
  const [open, setOpen] = useState(false);
  const message = (s.message ?? "").trim();
  const long = message.length > MESSAGE_LIMIT;
  const details = useMemo(() => parseDetails(s.name, message), [s.name, message]);
  const summary = s.status === "running" ? `${Math.round(s.progress * 100)}%${message ? ` · ${long ? truncateMessage(message) : message}` : ""}` : message ? (long ? truncateMessage(message) : message) : s.status;
  const expandable = long || (details.length > 0 && message.length > 0 && details.length > 2);
  return (
    <li data-stage={s.name} className="grid min-w-0 gap-1 rounded-lg px-2.5 py-2 text-sm odd:bg-background/30 sm:grid-cols-[minmax(0,15rem)_minmax(0,1fr)] sm:gap-4">
      <div className="flex min-w-0 items-center gap-2.5"><span className={cn("size-2 shrink-0 rounded-full", DOT[s.status])} /><span className={cn("min-w-0 break-words", s.status === "pending" && "text-muted-foreground")}>{s.label}</span></div>
      <div className="min-w-0 pl-[18px] sm:pl-0">
        <p className="min-w-0 whitespace-normal break-words text-xs text-muted-foreground [overflow-wrap:anywhere]">
          {summary}
          {expandable && (
            <button type="button" aria-expanded={open} aria-label={`${open ? "Hide" : "View"} details for ${s.label}`} onClick={() => setOpen((o) => !o)}
              className="ml-2 inline-flex items-center gap-0.5 rounded font-medium text-primary hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
              {open ? "Hide Details" : "View Details"}<ChevronDown className={cn("size-3 transition-transform", open && "rotate-180")} />
            </button>
          )}
        </p>
        <AnimatePresence initial={false}>
          {open && (
            <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.22 }} className="overflow-hidden">
              {details.length > 0
                ? <dl className="mt-2 grid grid-cols-1 gap-x-6 gap-y-1 rounded-md border bg-background/50 p-3 min-[420px]:grid-cols-2 xl:grid-cols-3">
                  {details.map((d) => (
                    <div key={d.label} className="flex min-w-0 items-baseline justify-between gap-3 text-xs">
                      <dt className="min-w-0 break-words text-muted-foreground">{d.label}</dt><dd className="shrink-0 font-semibold tabular-nums text-foreground">{d.value}</dd>
                    </div>
                  ))}
                </dl>
                : <p className="mt-2 whitespace-normal break-words rounded-md border bg-background/50 p-3 text-xs [overflow-wrap:anywhere]">{message}</p>}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </li>
  );
}

/* ------------------------------------------------------------------ screen */

function Panel({ title, children, className }: { title: string; children: ReactNode; className?: string }) {
  return <section className={cn("ai-glass min-w-0 rounded-xl p-4 sm:p-5", className)}><h3 className="label-caps mb-3">{title}</h3>{children}</section>;
}

export function AnalysisScreen({ a }: { a: Assessment }) {
  const resume = useResume(a.id);
  const failed = a.status === "failed";
  const running = a.status === "processing";
  const stats = useMemo(() => liveStats(a.stages), [a.stages]);
  const steps = useMemo(() => buildTimeline(a.stages), [a.stages]);
  return (
    <div className="mx-auto w-full max-w-7xl space-y-4 overflow-x-hidden pb-6">
      <Hero a={a} stats={stats} />
      {failed && a.error && <div role="alert" className="break-words rounded-lg border border-sev-critical/40 bg-sev-critical/10 p-3 text-sm [overflow-wrap:anywhere]">{a.error}</div>}
      {!failed && <LiveCards stats={stats} running={running} />}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Panel title="Stage timeline"><Timeline steps={steps} /></Panel>
        <div className="grid min-w-0 gap-4 content-start">
          {!failed && <Panel title="Interesting findings"><Insights stats={stats} /></Panel>}
          <Panel title="Stage details">
            {(a.stages ?? []).length === 0 ? <p className="text-sm text-muted-foreground">No stages reported yet.</p> : <ol className="grid gap-0.5">{(a.stages ?? []).map((s) => <StageRow key={s.name} s={s} />)}</ol>}
          </Panel>
        </div>
      </div>
      {failed && <Button onClick={() => resume.mutate(undefined)} disabled={resume.isPending}><RotateCw className={cn(resume.isPending && "animate-spin")} />Resume analysis</Button>}
    </div>
  );
}
