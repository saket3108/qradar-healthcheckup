import { useId } from "react";
import { cn } from "@/lib/utils";

const CYAN = "hsl(190 95% 58%)";
const BLUE = "hsl(216 100% 62%)";
const PURPLE = "hsl(268 85% 68%)";
const MAGENTA = "hsl(310 75% 62%)";

/** Six connected nodes on the mid ring (centre 100,100, r=62) and where each spoke meets the core (r=27). */
const NODES = [
  { x: 100, y: 38, sx: 100, sy: 73 },
  { x: 153.7, y: 69, sx: 123.4, sy: 86.5 },
  { x: 153.7, y: 131, sx: 123.4, sy: 113.5 },
  { x: 100, y: 162, sx: 100, sy: 127 },
  { x: 46.3, y: 131, sx: 76.6, sy: 113.5 },
  { x: 46.3, y: 69, sx: 76.6, sy: 86.5 },
];

const WAVE_LEFT = "M 30 100 H 50 L 56 88 L 63 114 L 69 94 L 73 100 H 76";
const WAVE_RIGHT = "M 124 100 H 128 L 134 89 L 141 112 L 147 96 L 151 100 H 170";
const ECG_GLYPH = "M 84 100 H 91 L 94.5 92 L 99 108 L 103 96 L 106 100 H 116";

/**
 * Security Pulse core - the decorative identity of the sign-in page. It contains no letters.
 *
 * Layers, back to front: breathing glow (5 s), network (static lines; node halos and a travelling pulse are opacity / dash-offset only),
 * analytical ring (the ONLY rotating layer, 16 s), and the stationary core with its ECG glyph.
 * Motion is pure CSS and is switched off by prefers-reduced-motion (motion-reduce:animate-none). Size comes from className.
 */
export function PulseCore({ className }: { className?: string }) {
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  return (
    <div data-testid="pulse-core" aria-hidden="true" className={cn("relative aspect-square shrink-0 select-none", className)}>
      <div data-testid="pulse-glow" className="pointer-events-none absolute -inset-[16%]">
        <div className="size-full animate-breathe rounded-full motion-reduce:animate-none"
          style={{ background: "radial-gradient(circle, hsl(216 100% 62% / .36) 0%, hsl(268 85% 68% / .20) 42%, hsl(190 95% 58% / .06) 62%, transparent 72%)" }} />
      </div>

      <svg data-testid="pulse-network" viewBox="0 0 200 200" className="absolute inset-0 size-full overflow-visible">
        <defs>
          <linearGradient id={`${id}n`} x1="0" y1="0" x2="200" y2="200" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor={CYAN} /><stop offset="0.55" stopColor={BLUE} /><stop offset="1" stopColor={PURPLE} />
          </linearGradient>
          <linearGradient id={`${id}w`} x1="30" y1="0" x2="170" y2="0" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor={CYAN} /><stop offset="1" stopColor={BLUE} />
          </linearGradient>
        </defs>
        <circle cx="100" cy="100" r="62" fill="none" stroke={`url(#${id}n)`} strokeOpacity="0.4" strokeWidth="1" />
        {NODES.map((n, i) => {
          const m = NODES[(i + 1) % NODES.length]!;
          return <line key={`e${i}`} x1={n.x} y1={n.y} x2={m.x} y2={m.y} stroke={BLUE} strokeOpacity="0.22" strokeWidth="0.8" />;
        })}
        {NODES.map((n, i) => <line key={`s${i}`} x1={n.sx} y1={n.sy} x2={n.x} y2={n.y} stroke={`url(#${id}n)`} strokeOpacity="0.55" strokeWidth="1" />)}

        {[WAVE_LEFT, WAVE_RIGHT].map((d, i) => (
          <g key={i} data-testid="pulse-wave">
            <path d={d} fill="none" stroke={`url(#${id}w)`} strokeOpacity="0.4" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            <path d={d} fill="none" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" pathLength={100} strokeDasharray="22 78"
              className="animate-pulseRun motion-reduce:animate-none" style={{ animationDelay: i ? "1.2s" : "0s", filter: `drop-shadow(0 0 3px ${CYAN})` }} />
          </g>
        ))}

        {NODES.map((n, i) => (
          <g key={`n${i}`}>
            <circle data-testid="pulse-node-halo" cx={n.x} cy={n.y} r="8" fill={i % 2 ? PURPLE : CYAN} opacity="0.5"
              className="animate-nodeGlow motion-reduce:animate-none" style={{ animationDelay: `${(i * 0.75).toFixed(2)}s`, filter: "blur(2.5px)" }} />
            <circle cx={n.x} cy={n.y} r="3.4" fill={i % 2 ? PURPLE : CYAN} />
            <circle cx={n.x} cy={n.y} r="1.3" fill="#fff" fillOpacity="0.85" />
          </g>
        ))}
      </svg>

      <div data-testid="pulse-ring" className="absolute inset-0 animate-orbit will-change-transform motion-reduce:animate-none">
        <svg viewBox="0 0 200 200" className="size-full overflow-visible">
          <defs>
            <linearGradient id={`${id}o`} x1="14" y1="0" x2="186" y2="0" gradientUnits="userSpaceOnUse">
              <stop offset="0" stopColor={PURPLE} stopOpacity="0.25" /><stop offset="1" stopColor={CYAN} />
            </linearGradient>
          </defs>
          <circle cx="100" cy="100" r="92" fill="none" stroke={PURPLE} strokeOpacity="0.3" strokeWidth="1" strokeDasharray="1.2 7.8" />
          <circle cx="100" cy="100" r="86" fill="none" stroke={PURPLE} strokeOpacity="0.28" strokeWidth="1" />
          <circle cx="100" cy="100" r="86" fill="none" stroke={`url(#${id}o)`} strokeWidth="2.6" strokeLinecap="round" pathLength={100} strokeDasharray="24 76" />
          <circle cx="180.8" cy="129.4" r="4.4" fill={CYAN} style={{ filter: `drop-shadow(0 0 4px ${CYAN})` }} />
          <circle cx="19.2" cy="70.6" r="3.4" fill={PURPLE} style={{ filter: `drop-shadow(0 0 4px ${PURPLE})` }} />
          <circle cx="57" cy="174.5" r="2.8" fill={MAGENTA} style={{ filter: `drop-shadow(0 0 4px ${MAGENTA})` }} />
        </svg>
      </div>

      <svg data-testid="pulse-core-orb" viewBox="0 0 200 200" className="absolute inset-0 size-full overflow-visible">
        <defs>
          <radialGradient id={`${id}c`} cx="38%" cy="32%" r="80%">
            <stop offset="0" stopColor="hsl(190 95% 62%)" /><stop offset="0.5" stopColor="hsl(216 100% 54%)" /><stop offset="1" stopColor="hsl(268 70% 40%)" />
          </radialGradient>
        </defs>
        <circle cx="100" cy="100" r="30" fill={BLUE} opacity="0.35" style={{ filter: "blur(6px)" }} />
        <circle cx="100" cy="100" r="26" fill={`url(#${id}c)`} />
        <circle cx="100" cy="100" r="26" fill="none" stroke="#fff" strokeOpacity="0.35" strokeWidth="1" />
        <circle cx="100" cy="100" r="21" fill="none" stroke="#fff" strokeOpacity="0.18" strokeWidth="0.8" />
        <path d={ECG_GLYPH} fill="none" stroke="#fff" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
        <ellipse cx="91" cy="85" rx="10" ry="5" fill="#fff" opacity="0.22" transform="rotate(-28 91 85)" />
      </svg>
    </div>
  );
}
