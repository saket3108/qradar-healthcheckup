import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { CheckCircle2, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { fmtCount, type LiveStats } from "@/lib/analysis";

const COLORS = ["hsl(var(--primary))", "hsl(var(--info))", "hsl(174 70% 45%)", "hsl(var(--ok))", "hsl(var(--medium))"];

/** Deterministic burst particles (no randomness, so renders are stable and testable). */
const PARTICLES = Array.from({ length: 28 }, (_, i) => {
  const angle = (i / 28) * Math.PI * 2 + (i % 3) * 0.17;
  const dist = 90 + ((i * 37) % 70);
  return { x: Math.cos(angle) * dist * 1.6, y: Math.sin(angle) * dist * 0.9 - 20, r: (i * 53) % 360, size: 5 + (i % 4) * 2, color: COLORS[i % COLORS.length]! , delay: (i % 7) * 0.025 };
});

function Burst() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center overflow-hidden">
      {PARTICLES.map((p, i) => (
        <motion.span key={i} className="absolute rounded-[2px]" style={{ width: p.size, height: p.size * 0.6, background: p.color }}
          initial={{ x: 0, y: 0, opacity: 1, rotate: 0, scale: 0.4 }}
          animate={{ x: p.x, y: p.y + 60, opacity: 0, rotate: p.r, scale: 1 }}
          transition={{ duration: 1.5, delay: p.delay, ease: "easeOut" }} />
      ))}
    </div>
  );
}

/**
 * Shown once, right after a running analysis finishes. Non-blocking: it sits above the
 * results and can be dismissed (or dismisses itself).
 */
export function Celebration({ stats, onDismiss, autoHideMs = 12000 }: { stats: LiveStats; onDismiss: () => void; autoHideMs?: number }) {
  const reduce = useReducedMotion();
  const [open, setOpen] = useState(true);
  useEffect(() => { const t = setTimeout(() => setOpen(false), autoHideMs); return () => clearTimeout(t); }, [autoHideMs]);

  const items: { label: string; value: string }[] = [
    { label: "Hosts Analyzed", value: stats.hosts != null ? fmtCount(stats.hosts) : "—" },
    { label: "Log Sources", value: stats.logSources != null ? fmtCount(stats.logSources) : "—" },
    { label: "Notifications", value: stats.notifications != null ? fmtCount(stats.notifications) : "—" },
    { label: "Database Records", value: stats.dbRecords != null ? fmtCount(stats.dbRecords) : "—" },
  ];
  return (
    <AnimatePresence onExitComplete={onDismiss}>
      {open && (
        <motion.section key="celebration" role="status" aria-label="Assessment completed" initial={{ opacity: 0, y: -12, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, height: 0, marginBottom: 0 }} transition={{ duration: 0.4 }}
          className="ai-glass ai-border relative mb-5 overflow-hidden rounded-xl p-5 sm:p-6">
          <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-70" />
          {!reduce && <Burst />}
          <div className="relative flex flex-wrap items-center gap-4">
            <motion.div initial={{ scale: 0.4, rotate: -20 }} animate={{ scale: 1, rotate: 0 }} transition={{ type: "spring", stiffness: 260, damping: 14 }}
              className="grid size-12 shrink-0 place-items-center rounded-full bg-ai-gradient text-white shadow-[0_0_28px_hsl(var(--primary)/.55)]"><CheckCircle2 className="size-6" /></motion.div>
            <div className="min-w-0 flex-1">
              <h2 className="text-xl font-semibold tracking-tight sm:text-2xl"><span className="text-gradient">Assessment Completed</span></h2>
              <p className="flex items-center gap-1.5 text-sm text-muted-foreground"><Sparkles className="size-3.5 text-primary" />Health Report Ready</p>
            </div>
            <Button type="button" variant="ghost" size="sm" onClick={() => setOpen(false)}>Dismiss</Button>
          </div>
          <dl className="relative mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            {items.map((it, i) => (
              <motion.div key={it.label} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 + i * 0.07 }} className="min-w-0 rounded-lg border bg-background/50 px-3 py-2.5">
                <dd className="truncate text-2xl font-semibold tabular-nums tracking-tight">{it.value}</dd>
                <dt className="label-caps truncate">{it.label}</dt>
              </motion.div>
            ))}
          </dl>
        </motion.section>
      )}
    </AnimatePresence>
  );
}
