import * as Dialog from "@radix-ui/react-dialog";
import { BarChart3, Check, ClipboardList, Loader2, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";

export type ReportType = "executive" | "detailed";

export const REPORT_TYPES: { key: ReportType; title: string; pages: string; badge?: string; blurb: string; icon: typeof BarChart3; features: string[] }[] = [
  {
    key: "executive", title: "Executive Health Check", pages: "20–25 pages", badge: "Recommended", icon: BarChart3,
    blurb: "A concise, decision-ready report for management and sponsors.",
    features: ["Executive dashboard", "Critical and High findings", "Environment summary", "Deployment architecture", "Key performance graphs",
      "Licensing and EPS", "Storage and capacity", "Prioritized recommendations", "Remediation roadmap"],
  },
  {
    key: "detailed", title: "Detailed Technical Health Check", pages: "No page limit", icon: ClipboardList,
    blurb: "The full technical analysis for administrators and engineers.",
    features: ["All modules", "Host-specific findings", "Detailed metrics", "Application inventory", "Log source analysis", "Reference sets",
      "Capacity planning", "Supporting evidence", "Technical recommendations"],
  },
];

/** Premium dark report-type chooser shown when "Generate PDF" is clicked.  Resolves with the chosen type; the caller does the request. */
export function ReportTypeDialog({ open, busy, onCancel, onGenerate }: { open: boolean; busy: boolean; onCancel: () => void; onGenerate: (t: ReportType) => void }) {
  const [sel, setSel] = useState<ReportType>("executive");
  return (
    <Dialog.Root open={open} onOpenChange={(o) => { if (!o && !busy) onCancel(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/70 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content aria-label="Choose report type" data-testid="report-type-dialog"
          className="fixed left-1/2 top-1/2 z-[91] max-h-[92vh] w-[calc(100vw-2rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-white/10 bg-[#0b1220] p-6 text-slate-100 shadow-2xl focus:outline-none data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95">
          <div className="mb-5 flex items-start justify-between gap-4">
            <div>
              <Dialog.Title className="flex items-center gap-2 text-lg font-semibold"><Sparkles className="size-5 text-sky-400" />Choose your PDF report</Dialog.Title>
              <Dialog.Description className="mt-1 text-sm text-slate-400">Both reports are built from the same validated assessment data and the same findings.</Dialog.Description>
            </div>
            <Dialog.Close asChild><button type="button" aria-label="Close" disabled={busy} className="rounded-md p-1 text-slate-400 hover:bg-white/10 hover:text-white disabled:opacity-40"><X className="size-5" /></button></Dialog.Close>
          </div>
          <div role="radiogroup" aria-label="Report type" className="grid gap-4 md:grid-cols-2">
            {REPORT_TYPES.map((r) => {
              const on = sel === r.key;
              return (
                <button key={r.key} type="button" role="radio" aria-checked={on} aria-label={r.title} onClick={() => setSel(r.key)} disabled={busy} data-testid={`report-type-${r.key}`}
                  className={`group relative rounded-xl border p-5 text-left transition-all duration-200 hover:-translate-y-0.5 ${on ? "border-sky-400 bg-sky-500/10 shadow-[0_0_0_1px_rgba(56,189,248,0.5),0_12px_32px_-12px_rgba(56,189,248,0.45)]" : "border-white/10 bg-white/[0.03] hover:border-white/30"}`}>
                  <div className="mb-3 flex items-center justify-between">
                    <span className={`flex size-10 items-center justify-center rounded-lg ${on ? "bg-sky-500/20 text-sky-300" : "bg-white/5 text-slate-300"}`}><r.icon className="size-5" /></span>
                    {r.badge && <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-emerald-300">{r.badge}</span>}
                  </div>
                  <div className="text-base font-semibold">{r.title}</div>
                  <div className="text-xs font-medium text-sky-300">{r.pages}</div>
                  <p className="mt-2 text-sm text-slate-400">{r.blurb}</p>
                  <ul className="mt-3 space-y-1.5 text-sm text-slate-300">
                    {r.features.map((f) => <li key={f} className="flex items-center gap-2"><Check className={`size-3.5 shrink-0 ${on ? "text-sky-400" : "text-slate-500"}`} />{f}</li>)}
                  </ul>
                </button>
              );
            })}
          </div>
          <div className="mt-6 flex items-center justify-end gap-3">
            <Button type="button" variant="ghost" onClick={onCancel} disabled={busy} className="text-slate-300 hover:bg-white/10 hover:text-white">Cancel</Button>
            <Button type="button" onClick={() => onGenerate(sel)} disabled={busy} aria-label={`Generate ${sel === "executive" ? "Executive" : "Detailed"} report`}>
              {busy ? <><Loader2 className="animate-spin" />Generating…</> : "Generate"}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
