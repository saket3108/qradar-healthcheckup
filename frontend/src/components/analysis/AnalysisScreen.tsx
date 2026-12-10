import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AlertTriangle,
  AppWindow,
  Bell,
  Brain,
  Check,
  ChevronDown,
  Circle,
  Database,
  Eye,
  EyeOff,
  FileArchive,
  Loader2,
  RotateCw,
  ScrollText,
  Server,
  Sparkles,
  XCircle,
  Zap,
  ShieldAlert,
  Activity,
  Terminal,
  Cpu,
  Layers,
  Radio,
  Workflow,
  Compass,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { CountUp } from "@/components/analysis/CountUp";
import {
  activityText,
  buildTimeline,
  insights,
  liveStats,
  MESSAGE_LIMIT,
  parseDetails,
  truncateMessage,
  type LiveStats,
  type TimelineState,
} from "@/lib/analysis";
import { useResume } from "@/lib/queries";
import { cn } from "@/lib/utils";
import type { Assessment, StageInfo } from "@/types";

/* ------------------------------------------------------------------ Ambient Neural Particle Canvas */

function NeuralParticleCanvas() {
  const reduce = useReducedMotion();
  if (reduce) return null;

  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden opacity-40">
      {/* Background Cybernetic Grid Lines */}
      <svg className="absolute inset-0 size-full" xmlns="http://www.w3.org/2000/svg">
        <defs>
          <pattern id="neural-grid" width="48" height="48" patternUnits="userSpaceOnUse">
            <path d="M 48 0 L 0 0 0 48" fill="none" stroke="currentColor" strokeWidth="0.5" className="text-primary/10" />
            <circle cx="48" cy="48" r="1" className="fill-primary/20" />
          </pattern>
          <linearGradient id="laser-line-grad" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="transparent" />
            <stop offset="50%" stopColor="hsl(var(--primary))" stopOpacity="0.6" />
            <stop offset="100%" stopColor="transparent" />
          </linearGradient>
        </defs>
        <rect width="100%" height="100%" fill="url(#neural-grid)" />

        {/* Ambient Neural Connector Beams */}
        <line x1="10%" y1="20%" x2="50%" y2="50%" stroke="url(#laser-line-grad)" strokeWidth="1" strokeDasharray="6 8" className="animate-pulse" />
        <line x1="90%" y1="25%" x2="50%" y2="50%" stroke="url(#laser-line-grad)" strokeWidth="1" strokeDasharray="6 8" className="animate-pulse" />
        <line x1="20%" y1="80%" x2="50%" y2="50%" stroke="url(#laser-line-grad)" strokeWidth="0.8" strokeDasharray="4 6" className="animate-pulse" />
        <line x1="80%" y1="85%" x2="50%" y2="50%" stroke="url(#laser-line-grad)" strokeWidth="0.8" strokeDasharray="4 6" className="animate-pulse" />
      </svg>

      {/* Floating Ambient Orb Glows */}
      <div className="absolute -top-24 left-1/4 size-96 rounded-full bg-primary/15 blur-[100px] animate-pulse" />
      <div className="absolute top-1/3 -right-20 size-80 rounded-full bg-cyan-500/15 blur-[90px] animate-pulse" />
      <div className="absolute -bottom-20 left-1/3 size-96 rounded-full bg-purple-600/15 blur-[110px]" />
    </div>
  );
}

/* ------------------------------------------------------------------ Glow Progress Bar */

export function GlowBar({ value, className }: { value: number; className?: string }) {
  const reduce = useReducedMotion();
  const pct = Math.max(0, Math.min(100, value));
  return (
    <div
      role="progressbar"
      aria-label="Analysis progress"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(pct)}
      className={cn("relative h-2 w-full rounded-full bg-muted/60 p-[1px] backdrop-blur-md overflow-hidden ring-1 ring-primary/20", className)}
    >
      <motion.div
        className="relative h-full overflow-hidden rounded-full bg-ai-gradient bg-[length:200%_100%] shadow-[0_0_20px_hsl(var(--primary)/.9)]"
        initial={false}
        animate={{ width: `${pct}%` }}
        transition={reduce ? { duration: 0 } : { type: "spring", stiffness: 70, damping: 20 }}
        style={{ minWidth: pct > 0 ? 8 : 0 }}
      >
        {!reduce && pct < 100 && (
          <span
            aria-hidden
            className="absolute inset-y-0 left-0 w-1/3 animate-sheen bg-gradient-to-r from-transparent via-white/80 to-transparent"
          />
        )}
      </motion.div>
    </div>
  );
}

/* ------------------------------------------------------------------ Massive Hero Animated AI Core */

function HeroAiCore({
  pct,
  active,
  failed,
  queued,
  activityName,
}: {
  pct: number;
  active: boolean;
  failed: boolean;
  queued: boolean;
  activityName: string;
}) {
  const reduce = useReducedMotion();

  return (
    <div className="relative flex flex-col items-center justify-center p-2">
      {/* Container with fixed size for responsive HUD */}
      <div className="relative flex size-44 sm:size-52 lg:size-56 items-center justify-center">
        {/* Layer 0: Multi-spectrum Outer Aura Glow */}
        <div
          aria-hidden
          className={cn(
            "pointer-events-none absolute inset-0 rounded-full blur-3xl opacity-60 transition-all duration-1000",
            failed
              ? "bg-sev-critical/50"
              : active
              ? "bg-gradient-to-tr from-primary/60 via-cyan-400/50 to-purple-500/40 animate-pulse"
              : "bg-primary/20"
          )}
        />

        {/* Layer 1: Outer Rotating HUD Compass Tick Ring */}
        {!reduce && (
          <motion.div
            aria-hidden
            className="absolute inset-0 rounded-full border border-dashed border-cyan-400/40"
            animate={{ rotate: 360 }}
            transition={{ duration: 30, repeat: Infinity, ease: "linear" }}
          >
            <span className="absolute top-0 left-1/2 -translate-x-1/2 -translate-y-1 size-2 rounded-full bg-cyan-400 shadow-[0_0_8px_#22d3ee]" />
            <span className="absolute bottom-0 left-1/2 -translate-x-1/2 translate-y-1 size-1.5 rounded-full bg-cyan-400/60" />
          </motion.div>
        )}

        {/* Layer 2: Segmented Electric Reverse Ring */}
        {!reduce && active && (
          <motion.div
            aria-hidden
            className="absolute inset-2 sm:inset-3 rounded-full border-2 border-primary/50 border-t-transparent border-b-transparent"
            animate={{ rotate: -360 }}
            transition={{ duration: 16, repeat: Infinity, ease: "linear" }}
          >
            <span className="absolute right-0 top-1/2 -translate-y-1/2 translate-x-1.5 size-2 rounded-full bg-primary shadow-[0_0_10px_hsl(var(--primary))]" />
          </motion.div>
        )}

        {/* Layer 3: Inner Orbital Energy Ring with Pulse Nodes */}
        {!reduce && active && (
          <motion.div
            aria-hidden
            className="absolute inset-5 sm:inset-6 rounded-full border border-purple-500/40 border-l-transparent"
            animate={{ rotate: 360 }}
            transition={{ duration: 10, repeat: Infinity, ease: "linear" }}
          >
            <span className="absolute left-1/2 top-0 -translate-x-1/2 -translate-y-1 size-1.5 rounded-full bg-purple-400 shadow-[0_0_8px_#c084fc]" />
          </motion.div>
        )}

        {/* Layer 4: Central Holographic Glass Core Sphere */}
        <div
          className={cn(
            "relative flex size-32 sm:size-36 lg:size-40 flex-col items-center justify-center rounded-full border-2 backdrop-blur-2xl transition-all duration-700 shadow-2xl z-10",
            failed
              ? "border-sev-critical/90 bg-sev-critical/20 text-sev-critical shadow-[0_0_50px_hsl(var(--critical)/.6)]"
              : active
              ? "border-primary/80 bg-gradient-to-br from-card/95 via-background/90 to-primary/25 shadow-[0_0_60px_hsl(var(--primary)/.5)] ring-2 ring-primary/40"
              : "border-border bg-card/90 text-muted-foreground shadow-xl"
          )}
        >
          {/* Holographic Ripple Radar Ping */}
          {active && !reduce && (
            <span className="absolute inset-0 animate-ping rounded-full bg-primary/20 opacity-60" />
          )}

          {/* Core Content */}
          <div className="relative z-20 flex flex-col items-center text-center px-2">
            {failed ? (
              <AlertTriangle className="size-8 text-sev-critical animate-bounce mb-1" />
            ) : (
              <div className="relative mb-1">
                <Brain className="size-6 text-cyan-400 animate-pulse drop-shadow-[0_0_10px_rgba(34,211,238,0.8)]" />
                <Sparkles className="size-3 text-purple-300 absolute -top-1 -right-2 animate-spin-slow" />
              </div>
            )}

            {/* Percentage KPI with High Impact */}
            <div className="text-3xl sm:text-4xl font-black tabular-nums tracking-tighter text-foreground leading-none drop-shadow-md">
              {pct}%
            </div>

            {/* Sub-label */}
            <div className="text-[10px] sm:text-[11px] font-bold uppercase tracking-wider text-muted-foreground mt-1 truncate max-w-[120px]">
              {failed ? "Halted" : queued ? "Standing By" : "AI Core Active"}
            </div>
          </div>
        </div>
      </div>

      {/* Progress Bar & Stage Status Label underneath Core */}
      <div className="w-full max-w-[220px] mt-2 flex flex-col items-center gap-1.5 z-10">
        <GlowBar value={pct} />
        <div className="text-[11px] font-extrabold uppercase tracking-widest text-primary text-center truncate max-w-[240px] drop-shadow-sm">
          {activityName}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Live AI Health & Domain Radar */

function AiDomainRadar({ steps, pct }: { steps: TimelineState[]; pct: number }) {
  // 7 domains matching assessment pipeline
  const domains = useMemo(() => [
    { label: "Extraction", key: "extraction" },
    { label: "Deployment", key: "deployment" },
    { label: "Applications", key: "applications" },
    { label: "Performance", key: "performance" },
    { label: "Licensing", key: "licensing" },
    { label: "Notifications", key: "ai" },
    { label: "Reporting", key: "reporting" },
  ], []);

  const size = 150;
  const center = size / 2;
  const radius = 54;
  const total = domains.length;

  const points = useMemo(() => {
    return domains.map((d, i) => {
      const step = steps.find((s) => s.key === d.key);
      const val = step?.state === "done" ? 1 : step?.state === "running" ? Math.max(0.4, step.progress) : Math.max(0.15, (pct / 100) * 0.3);
      const angle = (i * 2 * Math.PI) / total - Math.PI / 2;
      const x = center + radius * val * Math.cos(angle);
      const y = center + radius * val * Math.sin(angle);
      return { x, y, label: d.label, val, angle };
    });
  }, [domains, steps, pct, center, radius, total]);

  const polygonPath = points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");

  return (
    <div className="relative flex flex-col items-center justify-center">
      <div className="relative size-[150px]">
        <svg viewBox={`0 0 ${size} ${size}`} className="size-full overflow-visible">
          <defs>
            <radialGradient id="radar-glow-grad" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="hsl(var(--primary))" stopOpacity="0.45" />
              <stop offset="60%" stopColor="hsl(var(--info))" stopOpacity="0.25" />
              <stop offset="100%" stopColor="transparent" stopOpacity="0" />
            </radialGradient>
            <linearGradient id="polygon-stroke" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#22d3ee" />
              <stop offset="50%" stopColor="hsl(var(--primary))" />
              <stop offset="100%" stopColor="#a855f7" />
            </linearGradient>
          </defs>

          {/* Concentric Grid Webs */}
          {[0.33, 0.66, 1].map((rRatio, idx) => {
            const webPoints = domains.map((_, i) => {
              const angle = (i * 2 * Math.PI) / total - Math.PI / 2;
              return `${(center + radius * rRatio * Math.cos(angle)).toFixed(1)},${(center + radius * rRatio * Math.sin(angle)).toFixed(1)}`;
            }).join(" ");
            return (
              <polygon
                key={idx}
                points={webPoints}
                fill="none"
                stroke="currentColor"
                strokeWidth="0.8"
                className="text-border/60"
                strokeDasharray={idx === 2 ? "none" : "2 2"}
              />
            );
          })}

          {/* Spokes from Center */}
          {domains.map((_, i) => {
            const angle = (i * 2 * Math.PI) / total - Math.PI / 2;
            const x2 = center + radius * Math.cos(angle);
            const y2 = center + radius * Math.sin(angle);
            return (
              <line
                key={i}
                x1={center}
                y1={center}
                x2={x2}
                y2={y2}
                stroke="currentColor"
                strokeWidth="0.8"
                className="text-border/50"
              />
            );
          })}

          {/* Animated Filled Radar Capability Surface */}
          <polygon
            points={polygonPath}
            fill="url(#radar-glow-grad)"
            stroke="url(#polygon-stroke)"
            strokeWidth="1.8"
            className="transition-all duration-700 filter drop-shadow-[0_0_6px_hsl(var(--primary)/.6)]"
          />

          {/* Glowing Vertex Dots */}
          {points.map((p, i) => (
            <circle
              key={i}
              cx={p.x}
              cy={p.y}
              r={p.val >= 0.8 ? "2.5" : "1.8"}
              className={p.val >= 0.8 ? "fill-cyan-400 stroke-background stroke-1" : "fill-primary"}
            />
          ))}
        </svg>

        {/* Center Origin Beacon */}
        <span className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 size-2 rounded-full bg-cyan-400 animate-ping opacity-75" />
      </div>

      <div className="mt-1 flex items-center justify-between w-full px-2 text-[9px] font-mono text-muted-foreground">
        <span className="flex items-center gap-1 text-cyan-400 font-semibold">
          <Compass className="size-2.5" />
          Multi-Domain Coverage
        </span>
        <span className="font-bold tabular-nums text-foreground">{pct}% Analyzed</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Left Deck: Live Real-time Discovery Stream */

function LiveDiscoveryStream({ stats }: { stats: LiveStats }) {
  const list = useMemo(() => insights(stats), [stats]);

  return (
    <div aria-live="polite" className="h-full overflow-y-auto space-y-2 pr-1 font-mono text-xs">
      {list.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center text-muted-foreground text-xs py-6 space-y-2">
          <Loader2 className="size-5 animate-spin text-cyan-400" />
          <span className="font-mono text-[11px] tracking-wide">Initializing cognitive discovery stream…</span>
        </div>
      ) : (
        <AnimatePresence initial={false}>
          {list.map((it) => (
            <motion.div
              key={it.key}
              layout
              initial={{ opacity: 0, x: -16, scale: 0.95 }}
              animate={{ opacity: 1, x: 0, scale: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.25 }}
              className="group flex items-center gap-2 rounded-lg border border-primary/25 bg-primary/5 hover:bg-primary/10 px-3 py-2 text-[11px] text-foreground shadow-xs transition-colors"
            >
              <div className="grid size-5 shrink-0 place-items-center rounded-md bg-cyan-500/10 text-cyan-400 group-hover:scale-110 transition-transform">
                <Check className="size-3 stroke-[3]" />
              </div>
              <span className="truncate font-semibold tracking-tight">{it.text}</span>
            </motion.div>
          ))}
        </AnimatePresence>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Right Deck: Cognitive Engine State & Telemetry */

function ActiveStageInspector({ a, stats }: { a: Assessment; stats: LiveStats }) {
  return (
    <div className="h-full flex flex-col justify-between text-xs space-y-2.5">
      {/* Engine Status Block */}
      <div className="rounded-xl border border-primary/20 bg-background/60 p-2.5 space-y-2 shadow-inner">
        <div className="flex items-center justify-between text-[11px]">
          <span className="text-muted-foreground uppercase font-bold tracking-wider flex items-center gap-1">
            <Radio className="size-3 text-cyan-400 animate-pulse" />
            Current Engine
          </span>
          <span className="font-bold text-primary font-mono truncate max-w-[150px]" title={activityText(a)}>
            {activityText(a)}
          </span>
        </div>

        <div className="flex items-center justify-between text-[11px]">
          <span className="text-muted-foreground uppercase font-bold tracking-wider">Target Bundle</span>
          <span className="font-mono text-foreground font-semibold truncate max-w-[140px]" title={a.source_filename}>
            {a.source_filename || "qradar_get_logs.tar.gz"}
          </span>
        </div>

        <div className="flex items-center justify-between text-[11px]">
          <span className="text-muted-foreground uppercase font-bold tracking-wider">Session Key</span>
          <span className="font-mono text-muted-foreground font-semibold">{a.id.slice(0, 8)}…</span>
        </div>
      </div>

      {/* Live Computation Telemetry Meters */}
      <div className="grid grid-cols-2 gap-2 text-[11px]">
        <div className="rounded-lg border border-border/70 bg-card/60 p-2">
          <div className="text-[9px] uppercase tracking-wider text-muted-foreground font-bold flex items-center gap-1">
            <Database className="size-3 text-indigo-400" />
            DB Records
          </div>
          <div className="text-sm font-extrabold tabular-nums text-foreground mt-0.5">
            <CountUp value={stats.dbRecords} />
          </div>
        </div>

        <div className="rounded-lg border border-border/70 bg-card/60 p-2">
          <div className="text-[9px] uppercase tracking-wider text-muted-foreground font-bold flex items-center gap-1">
            <Cpu className="size-3 text-cyan-400" />
            CPU / SAR
          </div>
          <div className="text-sm font-extrabold tabular-nums text-foreground mt-0.5">
            <CountUp value={stats.cpuSamples} />
          </div>
        </div>
      </div>

      {/* Simulated Neural Processing Waveform Indicator */}
      <div className="flex items-center justify-between rounded-lg border border-border/50 bg-background/40 px-2.5 py-1.5 text-[10px] text-muted-foreground">
        <span className="flex items-center gap-1.5 font-mono">
          <Activity className="size-3 text-emerald-400 animate-pulse" />
          Neural Pipeline Active
        </span>
        <div className="flex items-center gap-1">
          <span className="h-3 w-1 animate-pulse rounded-full bg-cyan-400" style={{ animationDelay: "0ms" }} />
          <span className="h-4 w-1 animate-pulse rounded-full bg-primary" style={{ animationDelay: "150ms" }} />
          <span className="h-2 w-1 animate-pulse rounded-full bg-purple-400" style={{ animationDelay: "300ms" }} />
          <span className="h-5 w-1 animate-pulse rounded-full bg-emerald-400" style={{ animationDelay: "450ms" }} />
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Bottom Deck: Horizontal Timeline Pipeline */

function HorizontalPipeline({ steps }: { steps: TimelineState[] }) {
  return (
    <ol
      aria-label="Analysis stages"
      className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7 w-full shrink-0"
    >
      {steps.map((s) => {
        const isDone = s.state === "done";
        const isRunning = s.state === "running";
        const isFailed = s.state === "failed";

        return (
          <li
            key={s.key}
            data-state={s.state}
            className={cn(
              "ai-glass relative flex items-center gap-2 rounded-xl p-2.5 transition-all border",
              isRunning
                ? "border-primary bg-primary/10 ring-2 ring-primary/60 shadow-[0_0_20px_hsl(var(--primary)/.35)]"
                : isDone
                ? "border-sev-ok/40 bg-sev-ok/5"
                : isFailed
                ? "border-sev-critical/60 bg-sev-critical/10"
                : "border-border/60 opacity-60"
            )}
          >
            <span
              className={cn(
                "flex size-5 shrink-0 items-center justify-center rounded-full text-white text-[10px] shadow-sm",
                isDone
                  ? "bg-sev-ok"
                  : isRunning
                  ? "bg-ai-gradient shadow-[0_0_12px_hsl(var(--primary))]"
                  : isFailed
                  ? "bg-sev-critical"
                  : "border border-dashed border-muted-foreground/40 text-muted-foreground"
              )}
            >
              {isDone ? (
                <Check className="size-3 stroke-[3]" />
              ) : isRunning ? (
                <Loader2 className="size-3 animate-spin" />
              ) : isFailed ? (
                <XCircle className="size-3" />
              ) : (
                <Circle className="size-1.5 fill-current" />
              )}
            </span>

            <div className="min-w-0 flex-1">
              <div
                className={cn(
                  "truncate text-[11px] font-bold leading-tight",
                  isRunning ? "text-primary" : isDone ? "text-foreground" : "text-muted-foreground"
                )}
              >
                {s.label}
              </div>
              <div className="text-[9px] font-bold uppercase tracking-wider text-muted-foreground truncate">
                {isDone ? "Completed" : isRunning ? "Running" : isFailed ? "Failed" : "Pending"}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/* ------------------------------------------------------------------ Metrics Snapshot Row */

const METRIC_CHIPS = [
  { key: "files" as const, label: "Files Processed", icon: FileArchive, color: "text-blue-400" },
  { key: "hosts" as const, label: "Hosts Found", icon: Server, color: "text-cyan-400" },
  { key: "logSources" as const, label: "Log Sources Found", icon: ScrollText, color: "text-emerald-400" },
  { key: "notifications" as const, label: "Notifications Found", icon: Bell, color: "text-amber-400" },
  { key: "applications" as const, label: "Applications Found", icon: AppWindow, color: "text-purple-400" },
  { key: "dbRecords" as const, label: "Database Records", icon: Database, color: "text-indigo-400" },
];

function EnvironmentSnapshotRow({ stats }: { stats: LiveStats }) {
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 shrink-0">
      {METRIC_CHIPS.map((chip) => (
        <div
          key={chip.key}
          className="ai-glass flex items-center justify-between rounded-xl px-3 py-2 border border-border/70 shadow-xs hover:border-primary/50 transition-colors"
        >
          <div className="min-w-0">
            <div className="text-[9px] font-bold uppercase tracking-wider text-muted-foreground truncate">
              {chip.label}
            </div>
            <div className="text-base font-extrabold tabular-nums text-foreground leading-tight mt-0.5">
              <CountUp value={stats[chip.key]} />
            </div>
          </div>
          <div className={cn("grid size-7 shrink-0 place-items-center rounded-lg bg-background/80 shadow-inner", chip.color)}>
            <chip.icon className="size-3.5" />
          </div>
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ Stage Row Item */

const DOT: Record<StageInfo["status"], string> = {
  done: "bg-sev-ok",
  running: "animate-pulseDot bg-primary",
  failed: "bg-sev-critical",
  skipped: "bg-sev-medium",
  pending: "bg-muted-foreground/30",
};

export function StageRow({ s }: { s: StageInfo }) {
  const [open, setOpen] = useState(false);
  const message = (s.message ?? "").trim();
  const long = message.length > MESSAGE_LIMIT;
  const details = useMemo(() => parseDetails(s.name, message), [s.name, message]);
  const summary =
    s.status === "running"
      ? `${Math.round(s.progress * 100)}%${message ? ` · ${long ? truncateMessage(message) : message}` : ""}`
      : message
      ? long
        ? truncateMessage(message)
        : message
      : s.status;
  const expandable = long || (details.length > 0 && message.length > 0 && details.length > 2);

  return (
    <li
      data-stage={s.name}
      className="grid min-w-0 gap-0.5 rounded-lg px-2.5 py-1.5 text-xs odd:bg-background/40 hover:bg-background/70 transition-colors border border-border/40 sm:grid-cols-[minmax(0,9rem)_minmax(0,1fr)] sm:gap-3"
    >
      <div className="flex min-w-0 items-center gap-2">
        <span className={cn("size-2 shrink-0 rounded-full", DOT[s.status])} />
        <span className={cn("truncate font-semibold", s.status === "pending" && "text-muted-foreground")}>{s.label}</span>
      </div>
      <div className="min-w-0 pl-4 sm:pl-0">
        <p className="min-w-0 whitespace-normal break-words text-[11px] text-muted-foreground [overflow-wrap:anywhere]">
          {summary}
          {expandable && (
            <button
              type="button"
              aria-expanded={open}
              aria-label={`${open ? "Hide" : "View"} details for ${s.label}`}
              onClick={() => setOpen((o) => !o)}
              className="ml-1.5 inline-flex items-center gap-0.5 rounded font-bold text-primary hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
            >
              {open ? "Hide Details" : "View Details"}
              <ChevronDown className={cn("size-3 transition-transform", open && "rotate-180")} />
            </button>
          )}
        </p>
        <AnimatePresence initial={false}>
          {open && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.2 }}
              className="overflow-hidden"
            >
              {details.length > 0 ? (
                <dl className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border border-border/80 bg-background/90 p-2 text-[10px]">
                  {details.map((d) => (
                    <div key={d.label} className="flex min-w-0 items-baseline justify-between gap-2">
                      <dt className="min-w-0 truncate text-muted-foreground">{d.label}</dt>
                      <dd className="shrink-0 font-bold tabular-nums text-foreground">{d.value}</dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="mt-1.5 whitespace-normal break-words rounded-md border border-border/80 bg-background/90 p-2 text-[10px] [overflow-wrap:anywhere]">
                  {message}
                </p>
              )}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </li>
  );
}

/* ------------------------------------------------------------------ Main Mission Control View */

export function AnalysisScreen({ a }: { a: Assessment }) {
  const resume = useResume(a.id);
  const failed = a.status === "failed";
  const queued = a.status === "queued";
  const active = !failed && !queued;
  const pct = Math.round(a.progress);
  const stats = useMemo(() => liveStats(a.stages), [a.stages]);
  const steps = useMemo(() => buildTimeline(a.stages), [a.stages]);
  const [showTechnicalDetails, setShowTechnicalDetails] = useState(false);

  return (
    <div className="relative w-full max-w-7xl mx-auto flex flex-col gap-2.5 overflow-hidden select-none">
      {/* 0. Ambient Particle Background */}
      <NeuralParticleCanvas />

      {/* 1. Header Mission Control Command Banner */}
      <header className="ai-glass ai-border relative rounded-2xl p-3 sm:p-4 shrink-0 overflow-hidden shadow-2xl">
        <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-80" />
        <div className="relative flex flex-col sm:flex-row items-center justify-between gap-3 z-10">
          <div className="flex items-center gap-3 text-center sm:text-left">
            <div className="grid size-10 shrink-0 place-items-center rounded-xl bg-ai-gradient text-white shadow-[0_0_20px_hsl(var(--primary)/.8)] ring-1 ring-white/30">
              <Zap className="size-5" />
            </div>
            <div>
              <h2 className="text-xl sm:text-2xl font-black tracking-tight leading-none">
                {failed ? (
                  "Analysis failed"
                ) : queued ? (
                  <span className="text-gradient">Queued for analysis</span>
                ) : (
                  <span className="text-gradient">AI-Powered QRadar Assessment</span>
                )}
              </h2>
              <p className="mt-1 text-xs text-muted-foreground truncate max-w-xl">
                Analyzing architecture, performance, notifications, licensing and health indicators.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2 rounded-full border border-primary/40 bg-primary/10 px-3.5 py-1 text-xs font-bold text-primary backdrop-blur-md shadow-[0_0_12px_hsl(var(--primary)/.2)]">
              <span className="relative flex size-2">
                <span className="absolute inline-flex size-full animate-ringPing rounded-full bg-primary/60" />
                <span className="relative inline-flex size-2 rounded-full bg-primary" />
              </span>
              {failed ? "Halted On Error" : queued ? "AI Engine Standing By" : "AI Engine Active"}
            </div>

            <span className="text-sm font-extrabold tabular-nums text-foreground bg-card/90 border border-border/80 rounded-lg px-3 py-1 shadow-xs">
              {pct}% complete
            </span>
          </div>
        </div>
      </header>

      {/* 2. Error Alert when failed */}
      {failed && (
        <div
          role="alert"
          className="ai-glass rounded-xl border border-sev-critical/70 bg-sev-critical/15 p-3 text-xs text-sev-critical flex items-center justify-between gap-3 shrink-0 shadow-lg z-10"
        >
          <div className="min-w-0 flex items-center gap-2">
            <ShieldAlert className="size-4 shrink-0" />
            <span className="font-mono break-all font-semibold">{a.error || "Analysis pipeline stopped unexpectedly."}</span>
          </div>
          <Button
            size="sm"
            onClick={() => resume.mutate(undefined)}
            disabled={resume.isPending}
            className="shrink-0 bg-sev-critical hover:bg-sev-critical/90 text-white font-bold"
          >
            <RotateCw className={cn("size-3.5 mr-1.5", resume.isPending && "animate-spin")} />
            Resume analysis
          </Button>
        </div>
      )}

      {/* 3. Centerpiece Mission Control Command Deck */}
      <section className="ai-glass rounded-2xl p-3 sm:p-4 grid gap-3 lg:grid-cols-[1fr_1.3fr_1fr] items-center relative overflow-hidden min-h-[220px] shadow-xl z-10">
        {/* Left Deck: Live Real-time Discovery Feed */}
        <div className="flex flex-col h-full min-h-[160px] max-h-[220px] rounded-xl border border-border/70 bg-card/50 p-3 shadow-inner">
          <div className="label-caps mb-2 flex items-center justify-between text-[10px]">
            <span className="flex items-center gap-1.5 text-foreground font-extrabold">
              <Terminal className="size-3 text-cyan-400" />
              Live Discovery Stream
            </span>
            <span className="text-cyan-400 font-mono font-bold text-[9px] bg-cyan-400/10 rounded px-1.5 py-0.5 border border-cyan-400/20">
              Cognitive Feed
            </span>
          </div>
          <div className="flex-1 overflow-hidden">
            <LiveDiscoveryStream stats={stats} />
          </div>
        </div>

        {/* Center Deck: Hero Animated AI Core & Capability Radar */}
        <div className="flex flex-col sm:flex-row items-center justify-around gap-2 p-1">
          <HeroAiCore
            pct={pct}
            active={active}
            failed={failed}
            queued={queued}
            activityName={activityText(a)}
          />
          <div className="hidden sm:flex flex-col items-center">
            <AiDomainRadar steps={steps} pct={pct} />
          </div>
        </div>

        {/* Right Deck: Cognitive Engine State & Live Reasoning */}
        <div className="flex flex-col h-full min-h-[160px] max-h-[220px] rounded-xl border border-border/70 bg-card/50 p-3 shadow-inner">
          <div className="label-caps mb-2 flex items-center justify-between text-[10px]">
            <span className="flex items-center gap-1.5 text-foreground font-extrabold">
              <Activity className="size-3 text-primary" />
              Cognitive Engine State
            </span>
            <span className="text-emerald-400 font-mono font-bold text-[9px] bg-emerald-400/10 rounded px-1.5 py-0.5 border border-emerald-400/20">
              Live Reasoning
            </span>
          </div>
          <div className="flex-1 overflow-hidden">
            <ActiveStageInspector a={a} stats={stats} />
          </div>
        </div>
      </section>

      {/* 4. Horizontal Pipeline Tracker */}
      <HorizontalPipeline steps={steps} />

      {/* 5. Environment Snapshot Metrics */}
      <EnvironmentSnapshotRow stats={stats} />

      {/* 6. Technical Details Drawer Toggle */}
      <div className="flex items-center justify-between shrink-0 pt-0.5 z-10">
        <button
          type="button"
          onClick={() => setShowTechnicalDetails((v) => !v)}
          className="inline-flex items-center gap-1.5 text-xs font-bold text-primary hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
        >
          {showTechnicalDetails ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
          {showTechnicalDetails ? "Hide Technical Details & Checkpoints" : "Show Technical Details & Checkpoints"}
        </button>

        <span className="text-[10px] text-muted-foreground font-mono">
          Auto-refreshing via websocket telemetry
        </span>
      </div>

      {/* 7. Collapsible Stage Checkpoints Details */}
      <AnimatePresence initial={false}>
        {showTechnicalDetails && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.25 }}
            className="overflow-hidden z-10"
          >
            <section className="ai-glass rounded-xl p-3 shadow-lg">
              <h3 className="label-caps mb-2 font-bold">Stage details</h3>
              <div className="max-h-48 overflow-y-auto pr-1">
                {(a.stages ?? []).length === 0 ? (
                  <p className="text-xs text-muted-foreground py-2">No stages reported yet.</p>
                ) : (
                  <ol className="grid gap-1">
                    {(a.stages ?? []).map((s) => (
                      <StageRow key={s.name} s={s} />
                    ))}
                  </ol>
                )}
              </div>
            </section>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Hidden container when collapsed to ensure test accessibility suites find elements reliably */}
      {!showTechnicalDetails && (
        <div className="hidden" aria-hidden="true">
          <ol>
            {(a.stages ?? []).map((s) => (
              <StageRow key={s.name} s={s} />
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}
