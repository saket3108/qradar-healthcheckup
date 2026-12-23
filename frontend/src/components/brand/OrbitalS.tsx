import { Check } from "lucide-react";
import { useId } from "react";
import { cn } from "@/lib/utils";

export type OrbitalState = "idle" | "uploading" | "complete";

/** The emblem's S: one continuous stroke, drawn in a 120 x 120 box. */
export const S_PATH = "M 78 40 C 73 29, 43 27, 43 44 C 43 60, 78 56, 78 75 C 78 93, 46 91, 41 80";

const CYAN = "hsl(190 95% 58%)";
const BLUE = "hsl(216 100% 62%)";
const PURPLE = "hsl(268 85% 68%)";
const MAGENTA = "hsl(310 75% 62%)";

/**
 * Orbital S - the decorative signature of the pre-analysis screens.
 *
 * Layers, back to front: breathing glow, progress track + arc (fixed), orbit ring with glowing points (the ONLY rotating layer), the S (fixed).
 * Motion is pure CSS on transform/opacity and is switched off by prefers-reduced-motion (motion-reduce:animate-none).
 * `progress` (0-1) is drawn exactly; the caller supplies it from real transferred bytes.
 */
export function OrbitalS({ size = 144, state = "idle", progress = 0, className }: { size?: number; state?: OrbitalState; progress?: number; className?: string }) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  const pct = state === "complete" ? 1 : state === "idle" ? 0 : Math.max(0, Math.min(1, Number.isFinite(progress) ? progress : 0));
  const complete = state === "complete";
  return (
    <div data-testid="orbital-s" data-state={state} data-progress={Math.floor(pct * 100 + 1e-6)} aria-hidden="true" className={cn("relative shrink-0 select-none", className)} style={{ width: size, height: size }}>
      {/* glow: the wrapper grows briefly on completion, the inner layer breathes */}
      <div data-testid="orbital-glow" className={cn("pointer-events-none absolute -inset-[14%] transition-all duration-500 ease-out", complete ? "scale-125 opacity-100" : "scale-100 opacity-80")}>
        <div className="size-full animate-breathe rounded-full motion-reduce:animate-none"
          style={{ background: `radial-gradient(circle, hsl(216 100% 62% / .30) 0%, hsl(190 95% 58% / .14) 30%, hsl(268 85% 68% / .20) 50%, hsl(310 75% 62% / .06) 64%, transparent 74%)` }} />
      </div>

      {/* progress track and arc: fixed, starts at 12 o'clock */}
      <svg viewBox="0 0 120 120" className="absolute inset-0 size-full overflow-visible">
        <defs>
          <linearGradient id={`${id}p`} x1="0" y1="0" x2="120" y2="120" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor={CYAN} /><stop offset="0.55" stopColor={BLUE} /><stop offset="1" stopColor={PURPLE} />
          </linearGradient>
        </defs>
        <circle cx="60" cy="60" r="50" fill="none" stroke="hsl(var(--border))" strokeOpacity="0.55" strokeWidth="2.5" />
        <circle data-testid="orbital-progress" cx="60" cy="60" r="50" fill="none" stroke={`url(#${id}p)`} strokeWidth="3.2" strokeLinecap="round" pathLength={100}
          strokeDasharray="100" strokeDashoffset={100 - pct * 100} transform="rotate(-90 60 60)"
          className={cn("transition-[stroke-dashoffset,opacity] duration-300 ease-linear", state === "idle" ? "opacity-0" : "opacity-100")}
          style={{ filter: complete ? `drop-shadow(0 0 4px ${BLUE})` : undefined }} />
      </svg>

      {/* orbit: the only layer that rotates */}
      <div data-testid="orbital-ring" className={cn("absolute inset-0 will-change-transform motion-reduce:animate-none", state === "uploading" ? "animate-orbitFast" : "animate-orbit")}>
        <svg viewBox="0 0 120 120" className="size-full overflow-visible">
          <defs>
            <linearGradient id={`${id}o`} x1="0" y1="0" x2="120" y2="0" gradientUnits="userSpaceOnUse">
              <stop offset="0" stopColor={PURPLE} stopOpacity="0.2" /><stop offset="1" stopColor={CYAN} />
            </linearGradient>
          </defs>
          <circle cx="60" cy="60" r="57" fill="none" stroke={PURPLE} strokeOpacity="0.28" strokeWidth="0.8" />
          <circle cx="60" cy="60" r="57" fill="none" stroke={`url(#${id}o)`} strokeWidth="1.8" strokeLinecap="round" pathLength={100} strokeDasharray="22 78" />
          <circle cx="70.9" cy="116" r="2.9" fill={CYAN} style={{ filter: `drop-shadow(0 0 3px ${CYAN})` }} />
          <circle cx="6.4" cy="40.5" r="2.3" fill={PURPLE} style={{ filter: `drop-shadow(0 0 3px ${PURPLE})` }} />
          <circle cx="74.8" cy="4.9" r="1.9" fill={MAGENTA} style={{ filter: `drop-shadow(0 0 3px ${MAGENTA})` }} />
        </svg>
      </div>

      {/* the S: never animated */}
      <svg data-testid="orbital-s-mark" viewBox="0 0 120 120" className="absolute inset-0 size-full overflow-visible">
        <defs>
          <linearGradient id={`${id}s`} x1="78" y1="30" x2="41" y2="90" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor={CYAN} /><stop offset="0.5" stopColor={BLUE} /><stop offset="1" stopColor={PURPLE} />
          </linearGradient>
          <filter id={`${id}g`} x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation={complete ? 4.5 : 2.6} /></filter>
        </defs>
        <path d={S_PATH} fill="none" stroke={`url(#${id}s)`} strokeWidth="11" strokeLinecap="round" strokeLinejoin="round" opacity={complete ? 0.7 : 0.4} filter={`url(#${id}g)`} />
        <path d={S_PATH} transform="translate(1.6 2.2)" fill="none" stroke="hsl(225 40% 6%)" strokeOpacity="0.45" strokeWidth="9.5" strokeLinecap="round" strokeLinejoin="round" />
        <path d={S_PATH} fill="none" stroke={`url(#${id}s)`} strokeWidth="9.5" strokeLinecap="round" strokeLinejoin="round" />
        <path d={S_PATH} transform="translate(-1.1 -1.4)" fill="none" stroke="#fff" strokeOpacity="0.38" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      </svg>

      <span data-testid="orbital-check" className={cn("absolute bottom-[4%] right-[4%] grid place-items-center rounded-full text-white shadow-[0_0_14px_hsl(var(--ok)/.7)] transition-all duration-300", complete ? "scale-100 opacity-100" : "scale-50 opacity-0")}
        style={{ width: size * 0.2, height: size * 0.2, background: "hsl(var(--ok))" }}>
        <Check style={{ width: "62%", height: "62%" }} strokeWidth={3} />
      </span>
    </div>
  );
}
