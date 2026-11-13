import { CheckCircle2, X, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

type Kind = "success" | "error";
interface ToastItem { id: number; kind: Kind; message: string }

let seq = 0;
let items: ToastItem[] = [];
const listeners = new Set<(t: ToastItem[]) => void>();
const emit = () => listeners.forEach((l) => l(items));

function push(kind: Kind, message: string) {
  const t = { id: ++seq, kind, message };
  items = [...items, t];
  emit();
  setTimeout(() => dismiss(t.id), kind === "error" ? 6000 : 3500);
}
function dismiss(id: number) { items = items.filter((t) => t.id !== id); emit(); }

/** Fire-and-forget notifications: `toast.success("Saved")`, `toast.error(errMsg(e))`. Rendered by <Toaster/>. */
export const toast = {
  success: (m: string) => push("success", m),
  error: (m: string) => push("error", m),
  clear: () => { items = []; emit(); },
};

export function Toaster() {
  const [list, setList] = useState<ToastItem[]>(items);
  useEffect(() => { listeners.add(setList); return () => { listeners.delete(setList); }; }, []);
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-[100] flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2" aria-live="polite">
      {list.map((t) => (
        <div key={t.id} role={t.kind === "error" ? "alert" : "status"}
          className={cn("pointer-events-auto flex items-start gap-2.5 rounded-lg border bg-card px-3 py-2.5 text-sm shadow-lg", t.kind === "error" ? "border-sev-critical/50" : "border-sev-ok/50")}>
          {t.kind === "error" ? <XCircle className="mt-0.5 size-4 shrink-0 text-sev-critical" /> : <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-sev-ok" />}
          <span className="flex-1">{t.message}</span>
          <button type="button" aria-label="Dismiss notification" className="text-muted-foreground hover:text-foreground" onClick={() => dismiss(t.id)}><X className="size-4" /></button>
        </div>
      ))}
    </div>
  );
}
