import type { Config } from "tailwindcss";
import animate from "tailwindcss-animate";

export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    container: { center: true, padding: "1.5rem" },
    extend: {
      fontFamily: { sans: ["Inter", "IBM Plex Sans", "ui-sans-serif", "system-ui", "-apple-system", "Segoe UI", "sans-serif"], mono: ["IBM Plex Mono", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"] },
      colors: {
        border: "hsl(var(--border))",
        input: "hsl(var(--border))",
        ring: "hsl(var(--ring))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",
        card: { DEFAULT: "hsl(var(--card))", foreground: "hsl(var(--foreground))" },
        muted: { DEFAULT: "hsl(var(--muted))", foreground: "hsl(var(--muted-foreground))" },
        primary: { DEFAULT: "hsl(var(--primary))", foreground: "hsl(var(--primary-foreground))" },
        accent: { DEFAULT: "hsl(var(--accent))", foreground: "hsl(var(--foreground))" },
        destructive: { DEFAULT: "hsl(var(--critical))", foreground: "#fff" },
        sev: { critical: "hsl(var(--critical))", high: "hsl(var(--high))", medium: "hsl(var(--medium))", low: "hsl(var(--low))", ok: "hsl(var(--ok))", info: "hsl(var(--info))" },
      },
      borderRadius: { lg: "0.75rem", md: "0.5rem", sm: "0.375rem" },
      keyframes: {
        shimmer: { "100%": { transform: "translateX(100%)" } },
        pulseDot: { "0%,100%": { opacity: "1" }, "50%": { opacity: ".35" } },
        sheen: { "0%": { transform: "translateX(-100%)" }, "100%": { transform: "translateX(300%)" } },
        glowPulse: { "0%,100%": { opacity: ".55", transform: "scale(1)" }, "50%": { opacity: "1", transform: "scale(1.08)" } },
        ringPing: { "0%": { transform: "scale(.8)", opacity: ".7" }, "100%": { transform: "scale(2.2)", opacity: "0" } },
        gradientShift: { "0%": { backgroundPosition: "0% 50%" }, "100%": { backgroundPosition: "200% 50%" } },
        orbit: { "100%": { transform: "rotate(360deg)" } },
        breathe: { "0%,100%": { opacity: ".5", transform: "scale(.94)" }, "50%": { opacity: ".95", transform: "scale(1.04)" } },
        pulseRun: { "0%": { strokeDashoffset: "22" }, "100%": { strokeDashoffset: "-78" } },
        nodeGlow: { "0%,100%": { opacity: ".35" }, "50%": { opacity: "1" } },
      },
      animation: {
        shimmer: "shimmer 1.6s infinite", pulseDot: "pulseDot 1.6s ease-in-out infinite",
        sheen: "sheen 2.2s ease-in-out infinite", glowPulse: "glowPulse 2s ease-in-out infinite",
        ringPing: "ringPing 2s cubic-bezier(0,0,.2,1) infinite", gradientShift: "gradientShift 3s linear infinite",
        orbit: "orbit 16s linear infinite", orbitFast: "orbit 9s linear infinite", breathe: "breathe 5s ease-in-out infinite",
        pulseRun: "pulseRun 5s linear infinite", nodeGlow: "nodeGlow 4.5s ease-in-out infinite",
      },
    },
  },
  plugins: [animate],
} satisfies Config;
