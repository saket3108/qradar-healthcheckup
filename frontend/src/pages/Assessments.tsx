import { motion, useReducedMotion } from "framer-motion";
import { AlertCircle, CheckCircle2, CloudUpload, FileArchive, Loader2, RotateCw, Search, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input, Label, Select, Skeleton } from "@/components/ui/primitives";
import { StatusBadge } from "@/components/ui/badges";
import { EmptyState, ErrorState, PageHeader } from "@/components/common";
import { Meter } from "@/components/charts/gauges";
import { FeatureHighlights } from "@/components/brand/FeatureHighlights";
import { OrbitalS } from "@/components/brand/OrbitalS";
import { UploadProgressPanel } from "@/components/upload/UploadProgressPanel";
import { summarize, type UploadItemState } from "@/components/upload/summary";
import { uploadFile, type UploadProgress } from "@/lib/api";
import { useAssessments, useCreateAssessment, useDeleteAssessment } from "@/lib/queries";
import { cn, errMsg, fmtBytes, fmtDate, scoreColor, timeAgo } from "@/lib/utils";
import { useAppSelector } from "@/store/hooks";
import { can } from "@/store/auth";
import { useResume } from "@/lib/queries";
import type { Assessment } from "@/types";

const ACCEPT = [".tar", ".tar.gz", ".tgz", ".gz", ".zip"];
export const isSupported = (name: string) => ACCEPT.some((e) => name.toLowerCase().endsWith(e));

/** How long the completed Orbital S is shown before the existing analysis screen opens (0 when the user prefers reduced motion). */
export const OPEN_DELAY_MS = 500;

interface QueueItem { id: number; file: File; customer: string; consultant: string; progress?: UploadProgress; state: UploadItemState; attempted?: boolean; error?: string }

const pctOf = (p?: UploadProgress) => (p && p.total > 0 ? Math.min(100, Math.floor((p.loaded / p.total) * 100 + 1e-6)) : 0);

function ItemStatus({ it }: { it: QueueItem }) {
  const p = it.progress;
  if (it.state === "ready") return <>{fmtBytes(it.file.size)} · Ready to upload</>;
  if (it.state === "uploading" && !p) return <>{fmtBytes(it.file.size)} · Preparing…</>;
  if (it.state === "uploading" && p && p.phase === "uploading") return <>{fmtBytes(p.loaded)} / {fmtBytes(it.file.size)} · {pctOf(p)}% · {fmtBytes(p.speed)}/s</>;
  if (it.state === "uploading") return <>{fmtBytes(it.file.size)} · Verifying upload…</>;
  if (it.state === "analysing") return <>{fmtBytes(it.file.size)} · Upload complete · starting analysis…</>;
  if (it.state === "done") return <>{fmtBytes(it.file.size)} · Completed</>;
  return <>{fmtBytes(it.file.size)}</>;
}

function UploadPanel({ onCreated }: { onCreated: (id: string) => void }) {
  const user = useAppSelector((s) => s.auth.user);
  const create = useCreateAssessment();
  const reduce = useReducedMotion();
  const [items, setItems] = useState<QueueItem[]>([]);
  const [drag, setDrag] = useState(false);
  const [defaults, setDefaults] = useState({ customer: "", consultant: user?.full_name ?? "" });
  const seq = useRef(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const aborts = useRef(new Map<number, AbortController>());
  const opening = useRef(false);                                   // only the first finished upload opens an assessment; later ones appear in the list
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const patch = (id: number, p: Partial<QueueItem>) => setItems((xs) => xs.map((x) => (x.id === id ? { ...x, ...p } : x)));

  const add = useCallback((files: FileList | File[]) => {
    const next: QueueItem[] = [];
    for (const f of Array.from(files)) {
      const ok = isSupported(f.name);
      next.push({ id: ++seq.current, file: f, customer: defaults.customer, consultant: defaults.consultant, state: ok ? "ready" : "error", error: ok ? undefined : `Unsupported file type. Allowed: ${ACCEPT.join(", ")}` });
    }
    setItems((xs) => [...xs, ...next]);
  }, [defaults]);

  async function start(it: QueueItem) {
    const ac = new AbortController();
    aborts.current.set(it.id, ac);
    patch(it.id, { state: "uploading", attempted: true, error: undefined, progress: undefined });
    try {
      const up = await uploadFile(it.file, (p) => patch(it.id, { progress: p }), ac.signal);
      patch(it.id, { state: "analysing" });
      const a = await create.mutateAsync({ upload_id: up.upload_id, customer_name: it.customer || undefined, consultant_name: it.consultant || undefined });
      patch(it.id, { state: "done" });
      if (!opening.current) {
        opening.current = true;
        timer.current = window.setTimeout(() => onCreated(a.id), reduce ? 0 : OPEN_DELAY_MS);
      }
    } catch (e) {
      patch(it.id, { state: "error", error: (e as Error).name === "AbortError" ? "Upload cancelled" : errMsg(e) });
    } finally { aborts.current.delete(it.id); }
  }
  const startAll = () => items.filter((i) => i.state === "ready").forEach((i) => void start(i));
  const cancel = (id: number) => { aborts.current.get(id)?.abort(); setItems((xs) => xs.filter((x) => x.id !== id)); };

  const view = items.map((i) => ({ name: i.file.name, size: i.file.size, state: i.state, attempted: i.attempted, progress: i.progress }));
  const finishing = items.some((i) => i.state === "done");
  const summary = summarize(finishing ? view.filter((i) => i.state === "done") : view);   // once an upload has finished, the panel shows that one completing
  const active = summary.status !== "idle";

  return (
    <section aria-label="Start a new assessment" data-testid="upload-card" className="ai-glass ai-border relative overflow-hidden rounded-xl">
      <div aria-hidden className="pointer-events-none absolute inset-0"
        style={{ background: "radial-gradient(520px 260px at 10% 0%, hsl(216 100% 62% / .16), transparent 70%), radial-gradient(420px 260px at 96% 8%, hsl(268 85% 68% / .14), transparent 70%), radial-gradient(360px 220px at 58% 112%, hsl(310 75% 62% / .08), transparent 70%)" }} />
      <div className="relative grid gap-6 p-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-8 lg:p-7">
        <div className="lg:border-r lg:pr-8">
          {active ? <UploadProgressPanel summary={summary} /> : (
            <div className="flex flex-col items-center text-center lg:items-start lg:text-left" data-testid="upload-welcome">
              <div className="relative my-1">
                <div aria-hidden className="pointer-events-none absolute -inset-12" style={{ background: "radial-gradient(closest-side, hsl(190 95% 58% / .10), hsl(268 85% 68% / .08) 55%, transparent 100%)" }} />
                <OrbitalS size={166} className="relative" />
              </div>
              <h2 className="mt-3 text-2xl font-semibold leading-tight tracking-tight">Start a New <span className="block bg-gradient-to-r from-[hsl(221_83%_45%)] via-[hsl(190_90%_36%)] to-[hsl(268_70%_52%)] bg-clip-text text-transparent dark:from-[hsl(216_100%_66%)] dark:via-[hsl(190_95%_58%)] dark:to-[hsl(268_85%_74%)]">QRadar Assessment</span></h2>
              <p className="mt-2 max-w-sm text-sm text-muted-foreground">Transform QRadar diagnostic data into clear insights, actionable recommendations, and customer-ready reports.</p>
              <FeatureHighlights className="mt-3" />
            </div>
          )}
        </div>

        <div className="flex min-w-0 flex-col">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5"><Label htmlFor="cust">Customer name</Label><Input id="cust" placeholder="e.g. Contoso Bank" value={defaults.customer} onChange={(e) => setDefaults({ ...defaults, customer: e.target.value })} /></div>
            <div className="space-y-1.5"><Label htmlFor="cons">Consultant name</Label><Input id="cons" placeholder="Your name" value={defaults.consultant} onChange={(e) => setDefaults({ ...defaults, consultant: e.target.value })} /></div>
          </div>
          <div
            role="group" aria-label="get_logs upload area"
            onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) add(e.dataTransfer.files); }}
            className={cn("mt-4 grid place-items-center lg:flex-1 rounded-xl border-2 border-dashed bg-background/20 px-6 py-7 text-center transition-[background-color,border-color,box-shadow] duration-200 motion-reduce:transition-none", drag ? "border-primary bg-primary/10 shadow-[0_0_0_3px_hsl(var(--primary)/.18),0_0_32px_-8px_hsl(var(--primary)/.6)]" : "hover:border-primary/50")}
          >
            <div>
              <motion.div animate={{ y: drag && !reduce ? -4 : 0 }} className="mx-auto mb-2 grid size-11 place-items-center rounded-full bg-primary/15 text-primary"><CloudUpload className="size-5" /></motion.div>
              <p className="font-medium">Drop one or more get_logs packages here</p>
              <p className="mt-1 text-sm text-muted-foreground">.tar · .tar.gz · .gz · .zip — large bundles (10 GB+) are uploaded in resumable chunks</p>
              <Button className="mt-3" variant="secondary" onClick={() => inputRef.current?.click()}>Browse files</Button>
              <input ref={inputRef} data-testid="file-input" type="file" multiple hidden accept={ACCEPT.join(",")} onChange={(e) => { if (e.target.files) add(e.target.files); e.target.value = ""; }} />
            </div>
          </div>

          {items.length > 0 && (
            <div className="mt-4 space-y-2">
              <ul aria-label="Selected files" className="max-h-72 space-y-2 overflow-y-auto pr-1">
                {items.map((it) => (
                  <li key={it.id} data-testid="upload-item" data-state={it.state} className="rounded-lg border bg-background/40 p-3">
                    <div className="flex items-center gap-3">
                      {it.state === "done" ? <CheckCircle2 className="size-5 shrink-0 text-sev-ok" /> : <FileArchive className="size-5 shrink-0 text-muted-foreground" />}
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium">{it.file.name}</div>
                        <div className="text-xs text-muted-foreground"><ItemStatus it={it} /></div>
                      </div>
                      {it.state === "ready" && <Button size="sm" onClick={() => void start(it)}>Upload &amp; analyse</Button>}
                      {(it.state === "uploading" || it.state === "analysing") && <Loader2 className="size-4 animate-spin text-primary motion-reduce:animate-none" />}
                      <Button size="icon" variant="ghost" className="size-8" aria-label={`Remove ${it.file.name}`} onClick={() => cancel(it.id)}><X /></Button>
                    </div>
                    {it.state === "uploading" && it.progress && (
                      <div role="progressbar" aria-label={`Upload progress for ${it.file.name}`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pctOf(it.progress)} className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-muted">
                        <div className="bg-ai-gradient h-full rounded-full transition-[width] duration-300 ease-linear" style={{ width: `${pctOf(it.progress)}%` }} />
                      </div>
                    )}
                    {it.error && <p role="alert" className="mt-2 flex items-center gap-1.5 text-xs text-sev-critical"><AlertCircle className="size-3.5" />{it.error}</p>}
                    {it.state === "error" && isSupported(it.file.name) && (
                      <Button size="sm" variant="outline" className="mt-2" title="Interrupted chunks are retried automatically during an upload; this starts the file again" onClick={() => void start(it)}>Retry upload</Button>
                    )}
                  </li>
                ))}
              </ul>
              {items.filter((i) => i.state === "ready").length > 1 && <Button onClick={startAll}>Upload &amp; analyse all</Button>}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

const COLS = "grid-cols-[3rem_minmax(0,1fr)] lg:grid-cols-[3rem_minmax(0,2.2fr)_7.5rem_8.5rem_11rem]";

function AssessmentRow({ a, canUpload, canDelete, onOpen }: { a: Assessment; canUpload: boolean; canDelete: boolean; onOpen: () => void }) {
  const del = useDeleteAssessment();
  const resume = useResume(a.id);
  const active = a.status === "queued" || a.status === "processing";
  const title = a.customer_name || a.name;
  return (
    <motion.li layout initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} data-testid="assessment-row" className="card-surface group flex flex-wrap items-center gap-3 px-3 py-2 transition-colors hover:border-primary/40 hover:bg-primary/[0.06] sm:flex-nowrap">
      <button onClick={onOpen} className={cn("grid min-w-0 flex-1 items-center gap-x-4 gap-y-1 rounded-md text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60", COLS)} aria-label={`Open ${title}`}>
        <div className="row-span-2 grid size-12 place-items-center rounded-xl border bg-background/50 tabular-nums lg:row-span-1" style={{ color: a.overall_score != null ? scoreColor(a.overall_score) : undefined }} title="Health score">
          {a.overall_score != null ? <span className="text-lg font-semibold"><span className="sr-only">Health score </span>{Math.round(a.overall_score)}</span> : active ? <Loader2 className="size-5 animate-spin text-primary motion-reduce:animate-none" /> : <span className="text-xs font-medium text-muted-foreground"><span className="sr-only">Health score </span>N/A</span>}
        </div>
        <div className="min-w-0">
          <div className="truncate font-medium">{title}</div>
          <div className="truncate text-xs text-muted-foreground">{a.source_filename} · {fmtBytes(a.source_size)}{a.consultant_name ? ` · ${a.consultant_name}` : ""}</div>
          {active && <div className="mt-1.5 max-w-sm"><Meter value={a.progress} color="hsl(var(--primary))" /><div className="mt-1 text-[11px] text-muted-foreground">{Math.round(a.progress)}% · {a.current_stage ?? "queued"}</div></div>}
          {a.status === "failed" && a.error && <div className="mt-1 max-w-xl truncate text-xs text-sev-critical" title={a.error}>{a.error}</div>}
          {a.status === "unsupported" && a.error && <div className="mt-1 max-w-xl truncate text-xs text-sev-medium" title={a.error}>{a.error}</div>}
        </div>
        <div className="col-start-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground lg:contents">
          <span className="lg:text-sm">{a.qradar_version ? `QRadar ${a.qradar_version}` : "QRadar version —"}</span>
          <span><StatusBadge status={a.status} /></span>
          <span className="lg:leading-tight" title={fmtDate(a.updated_at)}><span className="lg:block">{fmtDate(a.updated_at)}</span><span className="lg:block"> ({timeAgo(a.updated_at)})</span></span>
        </div>
      </button>
      <div className="flex items-center justify-end gap-1 sm:w-28">
        {(a.status === "failed" || a.status === "partial") && canUpload && (
          <Button size="sm" variant="outline" onClick={() => resume.mutate(undefined)} disabled={resume.isPending}><RotateCw className={cn(resume.isPending && "animate-spin")} />Resume</Button>
        )}
        {canDelete && !active && (
          <Button size="icon" variant="ghost" aria-label={`Delete ${title}`} onClick={() => { if (window.confirm(`Delete "${title}" and all of its data?`)) del.mutate(a.id); }}><Trash2 /></Button>
        )}
      </div>
    </motion.li>
  );
}

export default function Assessments() {
  const nav = useNavigate();
  const user = useAppSelector((s) => s.auth.user);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const list = useAssessments(q.trim() || undefined, status || undefined);
  const canUpload = can(user?.role, "upload");

  return (
    <div className="space-y-6">
      <PageHeader title="Assessments" description="Start a new health check, or open a previous one." />
      {canUpload && <UploadPanel onCreated={(id) => nav(`/assessments/${id}`)} />}
      <section aria-labelledby="history-title">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h2 id="history-title" className="text-base font-semibold tracking-tight">Previous Assessments</h2>
          <span className="text-xs text-muted-foreground">{list.data ? `${list.data.length} assessment${list.data.length === 1 ? "" : "s"}` : ""}</span>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <div className="relative w-64 max-w-full"><Search className="absolute left-3 top-2.5 size-4 text-muted-foreground" /><Input aria-label="Search assessments" className="pl-9" placeholder="Search customer or file…" value={q} onChange={(e) => setQ(e.target.value)} /></div>
            <Select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All statuses</option>{["completed", "processing", "queued", "partial", "failed", "unsupported"].map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
          </div>
        </div>
        {list.isLoading && <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-16" />)}</div>}
        {list.error && <ErrorState error={list.error} retry={() => void list.refetch()} />}
        {list.data && list.data.length === 0 && (
          <EmptyState icon={<CheckCircle2 />} title={q || status ? "No assessments match your filters" : "No assessments yet"} description={canUpload ? "Drop a get_logs package above to run your first health check." : "Ask an administrator or consultant to upload a package."} />
        )}
        {list.data && list.data.length > 0 && (
          <>
            <div aria-hidden className="hidden items-center gap-3 px-3 pb-1 lg:flex">
              <div className={cn("grid min-w-0 flex-1 gap-x-4", COLS)}>
                <span className="label-caps">Score</span><span className="label-caps">Assessment</span><span className="label-caps">QRadar</span><span className="label-caps">Status</span><span className="label-caps">Last updated</span>
              </div>
              <div className="w-28" />
            </div>
            <ul aria-label="Previous assessments" className="space-y-2">
              {list.data.map((a) => <AssessmentRow key={a.id} a={a} canUpload={canUpload} canDelete={can(user?.role, "delete")} onOpen={() => nav(`/assessments/${a.id}`)} />)}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}
