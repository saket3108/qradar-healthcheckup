import { zodResolver } from "@hookform/resolvers/zod";
import { Download, FileText, FileType2, Image as ImageIcon, Loader2, Presentation, Save, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { z } from "zod";
import { ExportProgress } from "@/components/analysis/ExportProgress";
import { Async, EmptyState, PageHeader, Section } from "@/components/common";
import { Button } from "@/components/ui/button";
import * as Dialog from "@radix-ui/react-dialog";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ReportTypeDialog, type ReportType } from "@/components/ReportTypeDialog";
import { toast } from "@/components/ui/toast";
import { Checkbox, Input, Label, Textarea } from "@/components/ui/primitives";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { api, downloadUrl } from "@/lib/api";
import { useCreateExport, useDeleteExport, useExports, useReportConfig, useSaveReportConfig } from "@/lib/queries";
import { errMsg, fmtBytes, fmtDate } from "@/lib/utils";
import type { ExportRow, LegalTemplate, ReportConfigResp } from "@/types";

export const reportSchema = z.object({
  customer_name: z.string().trim().min(1, "Customer name is required").max(255),
  consultant_name: z.string().trim().max(255),
  title: z.string().trim().min(1, "Title is required").max(255),
  classification: z.string().trim().max(64),
  notes: z.string().max(20000),
  next_steps: z.string().max(20000),
  sections: z.array(z.string()).min(1, "Select at least one section"),
  full_log_source_inventory: z.boolean().optional(),
  coalescing_summary: z.boolean().optional(),
  coalescing_high_risk: z.boolean().optional(),
  coalescing_recommendations: z.boolean().optional(),
  include_legal: z.boolean().optional(),
});
export type ReportForm = z.infer<typeof reportSchema>;

const FORMATS = [
  { key: "pdf", label: "PDF report", desc: "Executive or Detailed customer deliverable", icon: FileText },
  { key: "docx", label: "Word report", desc: "Editable DOCX with tables and charts", icon: FileType2 },
  { key: "pptx", label: "PowerPoint", desc: "Executive presentation with infrastructure sizing", icon: Presentation },
] as const;

function LogoCard({ id, has, canEdit }: { id: string; has: boolean; canEdit: boolean }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [ver, setVer] = useState(0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let revoked: string | null = null;
    if (!has) { setUrl(null); return; }
    api<Response>(`/api/assessments/${id}/logo`, { raw: true }).then((r) => r.blob()).then((b) => { revoked = URL.createObjectURL(b); setUrl(revoked); }).catch(() => setUrl(null));
    return () => { if (revoked) URL.revokeObjectURL(revoked); };
  }, [id, has, ver]);

  async function upload(f: File) {
    setErr(null);
    if (f.size > 2 * 1024 * 1024) { setErr("Logo must be smaller than 2 MB"); return; }
    if (!/\.(png|jpe?g)$/i.test(f.name)) { setErr("Logo must be a PNG or JPEG image"); return; }
    setBusy(true);
    try { const fd = new FormData(); fd.append("file", f); await api(`/api/assessments/${id}/logo`, { method: "POST", body: fd }); setVer((v) => v + 1); window.dispatchEvent(new Event("qhc-logo")); }
    catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  }
  return (
    <div className="space-y-2">
      <Label>Company logo</Label>
      <div className="flex items-center gap-3">
        <div className="grid size-16 place-items-center overflow-hidden rounded-lg border bg-white">{url ? <img src={url} alt="Company logo preview" className="max-h-full max-w-full object-contain" /> : <ImageIcon className="size-6 text-muted-foreground" />}</div>
        {canEdit && <><Button type="button" variant="secondary" size="sm" disabled={busy} onClick={() => input.current?.click()}>{busy && <Loader2 className="animate-spin" />}{has ? "Replace logo" : "Upload logo"}</Button>
          <input ref={input} data-testid="logo-input" hidden type="file" accept="image/png,image/jpeg" onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ""; }} /></>}
        <span className="text-xs text-muted-foreground">PNG or JPEG, up to 2 MB</span>
      </div>
      {err && <p role="alert" className="text-xs text-sev-critical">{err}</p>}
    </div>
  );
}

function ExportsPanel({ id, canExport }: { id: string; canExport: boolean }) {
  const list = useExports(id);
  const create = useCreateExport(id);
  const remove = useDeleteExport(id);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [pending, setPending] = useState<string[] | null>(null);          // export ids awaiting delete confirmation
  const [deleting, setDeleting] = useState(false);
  const rows = list.data ?? [];
  const toggle = (eid: string, on: boolean) => setSelected((s) => (on ? [...s, eid] : s.filter((x) => x !== eid)));

  async function confirmDelete() {
    if (!pending) return;
    setDeleting(true);
    const results = await Promise.allSettled(pending.map((eid) => remove.mutateAsync(eid)));
    setDeleting(false);
    const failed = results.flatMap((r, i) => (r.status === "rejected" ? [{ eid: pending[i]!, e: r.reason }] : []));
    const ok = pending.length - failed.length;
    if (ok > 0) toast.success(ok === 1 ? "Export deleted successfully" : `${ok} exports deleted successfully`);
    if (failed.length > 0) toast.error(`Could not delete ${failed.length === 1 ? "the export" : `${failed.length} exports`}: ${errMsg(failed[0]!.e)}`);
    setSelected(failed.map((f) => f.eid));                                  // failed rows stay listed (and selected) for a retry
    setPending(null);
  }
  const [chooser, setChooser] = useState(false);                              // PDF report-type dialog
  async function gen(fmt: string, report_type?: ReportType) {
    setErr(null); setBusy(fmt);
    try { const r = await create.mutateAsync({ fmt, report_type }); window.location.assign(downloadUrl(r.download)); setChooser(false); } catch (e) { setErr(errMsg(e)); } finally { setBusy(null); }
  }
  return (
    <Section title="Export" description="Generated from the saved report settings. Save your changes first.">
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-1 xl:grid-cols-3">
        {FORMATS.map((f) => (
          <button key={f.key} onClick={() => (f.key === "pdf" ? setChooser(true) : void gen(f.key))} disabled={!canExport || busy !== null} aria-label={`Generate ${f.label}`}
            className="group rounded-lg border bg-background/40 p-4 text-left transition-all hover:-translate-y-0.5 hover:border-primary/50 disabled:opacity-50 disabled:hover:translate-y-0">
            <f.icon className="mb-2 size-6 text-primary" /><div className="text-sm font-semibold">{f.label}</div><div className="text-xs text-muted-foreground">{f.desc}</div>
            <div className="mt-3 flex items-center gap-1.5 text-xs font-medium text-primary">{busy === f.key ? <><Loader2 className="size-3.5 animate-spin" />In progress…</> : <><Download className="size-3.5" />Generate &amp; download</>}</div>
          </button>
        ))}
      </div>
      <ReportTypeDialog open={chooser} busy={busy === "pdf"} onCancel={() => setChooser(false)} onGenerate={(t) => void gen("pdf", t)} />
      {busy && <ExportProgress format={busy} label={FORMATS.find((f) => f.key === busy)?.label ?? busy} />}
      {!canExport && <p className="mt-3 text-xs text-muted-foreground">Your role cannot generate exports.</p>}
      {err && <p role="alert" className="mt-3 text-sm text-sev-critical">{err}</p>}
      <div className="mt-5">
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="label-caps">Previous exports</div>
          {canExport && rows.length > 0 && (
            <div className="flex items-center gap-3">
              <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
                <Checkbox aria-label="Select all exports" checked={selected.length === rows.length} onCheckedChange={(v) => setSelected(v ? rows.map((r) => r.id) : [])} />Select all</label>
              {selected.length > 0 && <Button type="button" size="sm" variant="destructive" onClick={() => setPending(selected)}><Trash2 />Delete selected ({selected.length})</Button>}
            </div>
          )}
        </div>
        {list.data && rows.length === 0 ? <p className="text-sm text-muted-foreground">No previous exports available</p> : (
          <ul className="divide-y rounded-lg border">{rows.map((e: ExportRow) => (
            <li key={e.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              {canExport && <Checkbox aria-label={`Select ${e.format.toUpperCase()} export from ${fmtDate(e.created_at)}`} checked={selected.includes(e.id)} onCheckedChange={(v) => toggle(e.id, v)} />}
              <span className="w-12 font-mono text-xs font-semibold uppercase">{e.format}</span>{e.report_type && <span className="rounded-full bg-primary/15 px-2 py-0.5 text-[11px] font-medium capitalize text-primary" data-testid="export-type">{e.report_type}</span>}<span className="text-muted-foreground">{fmtBytes(e.size)}</span><span className="text-xs text-muted-foreground">{fmtDate(e.created_at)} · {e.created_by}</span>
              {canExport && (
                <span className="ml-auto flex items-center gap-2">
                  <a className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline" href={downloadUrl(e.download)} download><Download className="size-3.5" />Download</a>
                  <Button type="button" variant="ghost" size="icon" className="size-7 text-muted-foreground hover:bg-sev-critical/15 hover:text-sev-critical" aria-label={`Delete ${e.format.toUpperCase()} export from ${fmtDate(e.created_at)}`} title="Delete export" onClick={() => setPending([e.id])}><Trash2 className="size-4" /></Button>
                </span>
              )}
            </li>
          ))}</ul>
        )}
      </div>
      <ConfirmDialog open={pending !== null} title="Delete Export" busy={deleting} confirmLabel="Delete" onCancel={() => setPending(null)} onConfirm={() => void confirmDelete()}
        message={pending && pending.length > 1 ? `Are you sure you want to permanently delete these ${pending.length} exported files? This action cannot be undone.` : "Are you sure you want to permanently delete this exported file? This action cannot be undone."} />
    </Section>
  );
}

function LegalPreview({ legal }: { legal: LegalTemplate }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Button type="button" variant="secondary" size="sm" onClick={() => setOpen(true)}><FileText />Preview Disclaimer</Button>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/60 backdrop-blur-sm" />
        <Dialog.Content aria-label="Legal Notes and Disclaimer preview" className="fixed left-1/2 top-1/2 z-[91] max-h-[90vh] w-[calc(100vw-2rem)] max-w-4xl -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-lg border bg-white p-8 text-neutral-900 shadow-2xl focus:outline-none">
          <Dialog.Title className="sr-only">Legal Notes and Disclaimer preview</Dialog.Title>
          <Dialog.Description className="sr-only">Preview of the page inserted after the cover in the PDF, Word and PowerPoint reports.</Dialog.Description>
          <div className="grid gap-8 md:grid-cols-[1fr_2fr]" data-testid="legal-preview">
            <h2 className="text-4xl font-normal leading-tight">{legal.title.charAt(0).toUpperCase() + legal.title.slice(1)}</h2>
            <div className="space-y-3 text-sm leading-relaxed">
              {legal.paragraphs.map((p, i) => <p key={i}>{p}</p>)}
              {legal.status_note && <p className="pt-2 text-xs italic text-neutral-500">{legal.status_note}</p>}
            </div>
          </div>
          <div className="mt-6 flex justify-end"><Button type="button" variant="secondary" onClick={() => setOpen(false)}>Close</Button></div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function Editor({ id, data, canEdit }: { id: string; data: ReportConfigResp; canEdit: boolean }) {
  const save = useSaveReportConfig(id);
  const c = data.config;
  const legal = data.legal;
  const defaults: ReportForm = { customer_name: c.customer_name ?? "", consultant_name: c.consultant_name ?? "", title: c.title, classification: c.classification, notes: c.notes, next_steps: c.next_steps.join("\n"), sections: c.sections, full_log_source_inventory: !!c.full_log_source_inventory, coalescing_summary: c.coalescing_summary !== false, coalescing_high_risk: c.coalescing_high_risk !== false, coalescing_recommendations: c.coalescing_recommendations !== false, include_legal: c.include_legal !== false };
  const { register, handleSubmit, control, reset, formState: { errors, isDirty, isSubmitting } } = useForm<ReportForm>({ resolver: zodResolver(reportSchema), defaultValues: defaults });
  const [saved, setSaved] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { reset(defaults); }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

  const onSubmit = handleSubmit(async (v) => {
    setErr(null); setSaved(false);
    try {
      await save.mutateAsync({ customer_name: v.customer_name, consultant_name: v.consultant_name, title: v.title, classification: v.classification, notes: v.notes, sections: v.sections, full_log_source_inventory: !!v.full_log_source_inventory, coalescing_summary: v.coalescing_summary !== false, coalescing_high_risk: v.coalescing_high_risk !== false, coalescing_recommendations: v.coalescing_recommendations !== false, include_legal: v.include_legal !== false, next_steps: v.next_steps.split("\n").map((s) => s.trim()).filter(Boolean) });
      setSaved(true); setTimeout(() => setSaved(false), 2200);
    } catch (e) { setErr(errMsg(e)); }
  });

  return (
    <form onSubmit={onSubmit} noValidate aria-label="Report settings" className="space-y-6">
      <Section title="Report details">
        <div className="grid gap-4 md:grid-cols-2">
          <div className="space-y-1.5"><Label htmlFor="rc-cust">Customer name</Label><Input id="rc-cust" disabled={!canEdit} aria-invalid={!!errors.customer_name} {...register("customer_name")} />{errors.customer_name && <p role="alert" className="text-xs text-sev-critical">{errors.customer_name.message}</p>}</div>
          <div className="space-y-1.5"><Label htmlFor="rc-cons">Consultant name</Label><Input id="rc-cons" disabled={!canEdit} {...register("consultant_name")} /></div>
          <div className="space-y-1.5"><Label htmlFor="rc-title">Report title</Label><Input id="rc-title" disabled={!canEdit} aria-invalid={!!errors.title} {...register("title")} />{errors.title && <p role="alert" className="text-xs text-sev-critical">{errors.title.message}</p>}</div>
          <div className="space-y-1.5"><Label htmlFor="rc-class">Classification</Label><Input id="rc-class" disabled={!canEdit} {...register("classification")} /></div>
        </div>
        <div className="mt-4"><LogoCard id={id} has={data.has_logo} canEdit={canEdit} /></div>
      </Section>
      <Section title="Sections" description="Choose which sections appear in the PDF, Word and PowerPoint exports.">
        <Controller control={control} name="sections" render={({ field }) => (
          <fieldset className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3" disabled={!canEdit}>
            <legend className="sr-only">Report sections</legend>
            {data.available_sections.map((s) => { const on = field.value.includes(s.key); return (
              <label key={s.key} className="flex cursor-pointer items-center gap-2.5 rounded-md border bg-background/40 px-3 py-2 text-sm hover:border-primary/40">
                <Checkbox aria-label={s.label} checked={on} onCheckedChange={(v) => field.onChange(v ? data.available_sections.map((x) => x.key).filter((k) => k === s.key || field.value.includes(k)) : field.value.filter((k) => k !== s.key))} />{s.label}</label>); })}
          </fieldset>)} />
        {errors.sections && <p role="alert" className="mt-2 text-xs text-sev-critical">{errors.sections.message}</p>}
        <Controller control={control} name="sections" render={({ field }) => {
          const prot = data.protected_sections ?? {};
          const label = (k: string) => data.available_sections.find((x) => x.key === k)?.label ?? k;
          const excluded = Object.entries(prot).filter(([k]) => !field.value.includes(k));
          return excluded.length === 0 ? <></> : (
            <div role="alert" aria-label="Excluded sections contain critical or high findings" className="mt-3 rounded-md border border-sev-high/50 bg-sev-high/10 p-3 text-xs">
              <p className="font-semibold">Warning: excluded sections contain Critical or High findings</p>
              <p className="text-muted-foreground">{excluded.map(([k, n]) => `${label(k)} (${n})`).join(", ")}. The Critical Findings Summary still lists every Critical and High finding, but the detailed section is left out of the report.</p>
            </div>);
        }} />
        <Controller control={control} name="sections" render={({ field }) => !field.value.includes("coalescing") ? <></> : (
          <fieldset className="mt-4 space-y-2 border-t pt-3" disabled={!canEdit}>
            <legend className="text-sm font-medium">Event Coalescing Assessment options</legend>
            {([["coalescing_summary", "Include Coalescing Summary", "Counts, evidence and the assessment narrative."],
               ["coalescing_high_risk", "Include High-Risk Sources", "Detailed analysis of every High and Critical coalescing finding."],
               ["coalescing_recommendations", "Include Recommendations", "Recommended review steps for the sources above."]] as const).map(([name, text, hint]) => (
              <Controller key={name} control={control} name={name} render={({ field: f }) => (
                <label className="flex items-start gap-2 text-sm"><Checkbox aria-label={text} checked={f.value !== false} onCheckedChange={f.onChange} />
                  <span><span className="font-medium">{text}</span><span className="block text-xs text-muted-foreground">{hint}</span></span></label>)} />))}
          </fieldset>)} />
        <Controller control={control} name="full_log_source_inventory" render={({ field }) => (
          <label className="mt-4 flex items-start gap-2 border-t pt-3 text-sm">
            <Checkbox aria-label="Include Full Log Source Inventory" checked={!!field.value} onCheckedChange={field.onChange} />
            <span><span className="font-medium">Include Full Log Source Inventory</span>
              <span className="block text-xs text-muted-foreground">Off by default. The report lists only critical, problematic, no-event, error, disabled, parsing and high-EPS sources (top 20 shown); turn this on to append every log source.</span></span>
          </label>)} />
      </Section>
      {legal && (
        <Section title="Legal Notes and Disclaimer" description="Placed on its own page / slide directly after the cover in the PDF, Word and PowerPoint exports.">
          <div className="space-y-3">
            <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
              <div><dt className="label-caps">Legal Disclaimer Template</dt><dd>{legal.name}</dd></div>
              <div><dt className="label-caps">Template version</dt><dd>{legal.template_version}</dd></div>
              <div><dt className="label-caps">Approval status</dt>
                <dd className={legal.approved ? "text-sev-ok" : "text-sev-high"} data-testid="legal-approval">{legal.approval_label}{legal.approved && legal.approved_by ? ` (${legal.approved_by})` : ""}</dd></div>
            </dl>
            {!legal.approved && <p role="note" className="rounded-md border border-sev-high/50 bg-sev-high/10 p-2.5 text-xs">IBM Legal approval is required before this page is used in a customer-facing report. The wording is the supplied reference text; the exports state this on the page until the approved template replaces it.</p>}
            <Controller control={control} name="include_legal" render={({ field }) => (
              <label className="flex items-start gap-2 text-sm"><Checkbox aria-label="Include Legal Disclaimer" checked={field.value !== false} onCheckedChange={field.onChange} />
                <span><span className="font-medium">Include Legal Disclaimer</span><span className="block text-xs text-muted-foreground">On by default. Copyright year follows the report date ({legal.year}).</span></span></label>)} />
            <LegalPreview legal={legal} />
          </div>
        </Section>)}
      <Section title="Notes and next steps" description="Notes appear in the executive summary; next steps replace the generated action plan (one per line).">
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="space-y-1.5"><Label htmlFor="rc-notes">Consultant notes</Label><Textarea id="rc-notes" rows={7} disabled={!canEdit} {...register("notes")} /></div>
          <div className="space-y-1.5"><Label htmlFor="rc-next">Next steps (one per line)</Label><Textarea id="rc-next" rows={7} disabled={!canEdit} {...register("next_steps")} /></div>
        </div>
      </Section>
      {canEdit && (
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={isSubmitting || !isDirty}>{isSubmitting ? <Loader2 className="animate-spin" /> : <Save />}Save report settings</Button>
          <Button type="button" variant="ghost" disabled={!isDirty} onClick={() => reset(defaults)}><Trash2 />Discard changes</Button>
          {saved && <span role="status" className="text-sm text-sev-ok">Saved</span>}{err && <span role="alert" className="text-sm text-sev-critical">{err}</span>}
          {isDirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
        </div>
      )}
    </form>
  );
}

export default function ReportBuilder() {
  const { id, canEdit, canExport } = useAssessmentCtx();
  const q = useReportConfig(id, true);
  return (
    <div>
      <PageHeader title="Report Builder" description="Configure the customer-ready report, then export it as PDF, Word or PowerPoint. Consultant comments added on other tabs are included automatically." />
      <Async q={q} rows={2}>
        {(d) => d.available_sections.length === 0 ? <EmptyState title="Report sections unavailable" /> : (
          <div className="grid gap-6 xl:grid-cols-[1fr_440px]"><Editor id={id} data={d} canEdit={canEdit} /><div className="xl:sticky xl:top-32 xl:self-start"><ExportsPanel id={id} canExport={canExport} /></div></div>
        )}
      </Async>
    </div>
  );
}
