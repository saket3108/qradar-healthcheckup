import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { CheckCircle2, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { exportSteps } from "@/lib/analysis";
import { cn } from "@/lib/utils";

/**
 * Staged "what is happening" feedback while an export is generated server-side.
 * The API call is a single request, so the stages advance on a timer and hold on the final
 * one ("Finalizing Export") until the request settles.
 */
export function ExportProgress({ format, label, stepMs = 2200 }: { format: string; label: string; stepMs?: number }) {
  const steps = exportSteps(format);
  const reduce = useReducedMotion();
  const [i, setI] = useState(0);
  useEffect(() => {
    setI(0);
    const t = setInterval(() => setI((n) => Math.min(n + 1, steps.length - 1)), stepMs);
    return () => clearInterval(t);
  }, [format, steps.length, stepMs]);
  const pct = Math.round(((i + 0.5) / steps.length) * 100);
  return (
    <div role="status" aria-live="polite" aria-label={`Generating ${label}`} className="ai-glass ai-border relative mt-4 overflow-hidden rounded-xl p-4 sm:p-5">
      <div aria-hidden className="aurora pointer-events-none absolute inset-0 opacity-60" />
      <div className="relative">
        <div className="flex items-center gap-3">
          <span className="relative grid size-10 shrink-0 place-items-center">
            <span aria-hidden className="absolute inset-0 animate-ringPing rounded-full bg-primary/35" />
            <span className="relative grid size-10 place-items-center rounded-full bg-ai-gradient text-white shadow-[0_0_20px_hsl(var(--primary)/.6)]"><Loader2 className="size-5 animate-spin" /></span>
          </span>
          <div className="min-w-0 flex-1">
            <div className="label-caps">{label}</div>
            <AnimatePresence mode="wait" initial={false}>
              <motion.div key={i} initial={reduce ? false : { opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={reduce ? { opacity: 0 } : { opacity: 0, y: -6 }} transition={{ duration: 0.18 }} className="break-words text-base font-semibold sm:text-lg">{steps[i]}…</motion.div>
            </AnimatePresence>
          </div>
          <span className="text-sm font-semibold tabular-nums text-muted-foreground">{i + 1}/{steps.length}</span>
        </div>
        <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-muted/70" role="progressbar" aria-label="Export progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <motion.div className="h-full rounded-full bg-ai-gradient shadow-[0_0_12px_hsl(var(--primary)/.7)]" initial={false} animate={{ width: `${pct}%` }} transition={{ duration: reduce ? 0 : 0.6 }} />
        </div>
        <ol className="mt-3 flex flex-wrap gap-x-4 gap-y-1">
          {steps.map((s, n) => (
            <li key={s} className={cn("flex items-center gap-1.5 text-xs", n < i ? "text-sev-ok" : n === i ? "font-medium text-foreground" : "text-muted-foreground/60")}>
              {n < i ? <CheckCircle2 className="size-3.5" /> : <span className={cn("size-1.5 rounded-full", n === i ? "animate-pulseDot bg-primary" : "bg-muted-foreground/30")} />}{s}
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}
