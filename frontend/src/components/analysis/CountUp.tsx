import { animate, useReducedMotion } from "framer-motion";
import { useEffect, useRef, useState } from "react";
import { fmtCount } from "@/lib/analysis";

/** Number that counts up to `value` (and re-counts when it changes). Renders "—" until known. */
export function CountUp({ value, className, duration = 0.9 }: { value: number | null | undefined; className?: string; duration?: number }) {
  const reduce = useReducedMotion();
  const [shown, setShown] = useState<number>(value ?? 0);
  const cur = useRef<number>(value ?? 0);

  useEffect(() => {
    if (value == null) return;
    if (reduce || cur.current === value) { cur.current = value; setShown(value); return; }
    const c = animate(cur.current, value, {
      duration, ease: "easeOut",
      onUpdate: (v) => { cur.current = v; setShown(Math.round(v)); },
      onComplete: () => { cur.current = value; setShown(value); },
    });
    return () => c.stop();
  }, [value, reduce, duration]);

  return <span className={className} data-value={value ?? ""}>{value == null ? "—" : fmtCount(shown)}</span>;
}
