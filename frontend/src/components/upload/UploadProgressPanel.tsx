import { OrbitalS } from "@/components/brand/OrbitalS";
import { fmtBytes } from "@/lib/utils";
import { STATUS_LABEL, type UploadSummary } from "./summary";

/** Left-hand panel of the upload card while files are in flight: the Orbital S driven by real transferred bytes, plus the numbers behind it. */
export function UploadProgressPanel({ summary: s }: { summary: UploadSummary }) {
  const complete = s.status === "complete";
  const pct = complete ? 100 : Math.min(100, Math.floor(s.fraction * 100 + 1e-6));
  const sending = s.status === "uploading" && s.speed > 0;
  return (
    <div data-testid="upload-progress-panel" className="flex flex-col items-center text-center lg:items-start lg:text-left">
      <OrbitalS size={200} state={complete ? "complete" : "uploading"} progress={s.fraction} className="my-3" />
      <p className="label-caps" data-testid="upload-status">{STATUS_LABEL[s.status]}</p>
      <div role="progressbar" aria-label="Overall upload progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-valuetext={`${pct} percent. ${STATUS_LABEL[s.status]}`} className="mt-1 flex items-baseline gap-1.5">
        <span className="text-gradient text-4xl font-semibold tabular-nums tracking-tight" data-testid="upload-percent">{pct}%</span>
        <span className="text-sm text-muted-foreground">{complete ? "complete" : "transferred"}</span>
      </div>
      <dl className="mt-3 grid w-full max-w-xs grid-cols-2 gap-x-4 gap-y-2 text-left text-sm">
        <div><dt className="label-caps">Transferred</dt><dd className="tabular-nums" data-testid="upload-transferred">{fmtBytes(s.loaded)} / {fmtBytes(s.total)}</dd></div>
        <div><dt className="label-caps">Upload speed</dt><dd className="tabular-nums" data-testid="upload-speed">{sending ? `${fmtBytes(s.speed)}/s` : "—"}</dd></div>
        <div className="col-span-2 min-w-0"><dt className="label-caps">Current file</dt><dd className="truncate" title={s.current ?? undefined} data-testid="upload-current">{s.current ?? "—"}</dd></div>
        {s.files > 1 && (
          <div className="col-span-2" data-testid="upload-counts"><dt className="label-caps">Files</dt>
            <dd className="tabular-nums">{s.completed} completed · {s.inFlight} in progress{s.failed > 0 && <span className="text-sev-critical"> · {s.failed} failed</span>}</dd></div>
        )}
      </dl>
      <p className="sr-only" role="status" aria-live="polite">{`${STATUS_LABEL[s.status]}, ${Math.floor(pct / 10) * 10} percent`}</p>
    </div>
  );
}
