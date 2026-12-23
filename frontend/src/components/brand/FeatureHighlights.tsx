import { Layers, ShieldCheck, Sparkles, type LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

interface Principle { title: string; text: string; icon: LucideIcon; accent: string; hover: string }

/** The three product principles. Accents: Security cyan, Simplicity blue, Smarter Analysis purple. */
export const PRINCIPLES: Principle[] = [
  { title: "Security", text: "Identify risks and configuration issues.", icon: ShieldCheck, accent: "text-[hsl(190_95%_58%)] bg-[hsl(190_95%_58%/.12)] ring-[hsl(190_95%_58%/.35)]", hover: "hover:border-[hsl(190_95%_58%/.55)] hover:shadow-[0_0_18px_-6px_hsl(190_95%_58%/.55)]" },
  { title: "Simplicity", text: "Turn complex diagnostics into clear insights.", icon: Layers, accent: "text-[hsl(216_100%_66%)] bg-[hsl(216_100%_62%/.14)] ring-[hsl(216_100%_62%/.38)]", hover: "hover:border-[hsl(216_100%_62%/.55)] hover:shadow-[0_0_18px_-6px_hsl(216_100%_62%/.55)]" },
  { title: "Smarter Analysis", text: "Discover patterns and prioritize remediation.", icon: Sparkles, accent: "text-[hsl(268_85%_72%)] bg-[hsl(268_85%_68%/.14)] ring-[hsl(268_85%_68%/.38)]", hover: "hover:border-[hsl(268_85%_68%/.55)] hover:shadow-[0_0_18px_-6px_hsl(268_85%_68%/.55)]" },
];

/**
 * Security · Simplicity · Smarter Analysis, as compact glass tiles.
 * They are informational: no click or focus behaviour, the meaning is always visible, and hover only brightens the border.
 */
export function FeatureHighlights({ className }: { className?: string }) {
  return (
    <ul aria-label="Product principles" data-testid="feature-highlights" className={cn("grid w-full gap-2 sm:grid-cols-3", className)}>
      {PRINCIPLES.map(({ title, text, icon: Icon, accent, hover }) => (
        <li key={title} data-testid="feature-highlight"
          className={cn("rounded-lg border border-border/60 bg-background/30 px-2.5 py-2 text-left backdrop-blur-sm transition-[border-color,box-shadow,background-color] duration-200 hover:bg-foreground/[0.04] motion-reduce:transition-none", hover)}>
          <div className="flex items-center gap-1.5">
            <span aria-hidden className={cn("grid size-5 shrink-0 place-items-center rounded-md ring-1", accent)}><Icon className="size-3" /></span>
            <span className="text-xs font-semibold leading-tight">{title}</span>
          </div>
          <p className="mt-1 text-[11px] leading-snug text-muted-foreground">{text}</p>
        </li>
      ))}
    </ul>
  );
}
