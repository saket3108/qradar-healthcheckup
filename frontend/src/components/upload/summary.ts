import type { UploadProgress } from "@/lib/api";

export type UploadItemState = "ready" | "uploading" | "analysing" | "done" | "error";
export interface UploadItemView { name: string; size: number; state: UploadItemState; attempted?: boolean; progress?: UploadProgress }

/** What the overall panel can truthfully say about the uploads in flight. */
export type UploadStatus = "idle" | "preparing" | "uploading" | "verifying" | "starting" | "complete";

export interface UploadSummary {
  status: UploadStatus;
  /** Bytes the browser has actually sent to the server, across the files in flight (and files just completed). */
  loaded: number;
  total: number;
  /** 0-1 of `loaded / total`; never simulated. */
  fraction: number;
  /** Sum of the average speeds (bytes/s) reported by the uploads that are still sending. */
  speed: number;
  current: string | null;
  inFlight: number;
  completed: number;
  failed: number;
  files: number;
}

const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

/** Aggregates the queue. Only files that have started (or just finished) count towards the overall bytes; files still waiting, and files that were rejected, do not. */
export function summarize(items: UploadItemView[]): UploadSummary {
  const live = items.filter((i) => i.state === "uploading" || i.state === "analysing" || i.state === "done");
  const sending = live.filter((i) => i.state === "uploading");
  const total = sum(live.map((i) => i.size));
  const loaded = sum(live.map((i) => (i.state === "uploading" ? Math.min(i.progress?.loaded ?? 0, i.size) : i.size)));
  const speed = sum(sending.filter((i) => i.progress?.phase === "uploading").map((i) => i.progress!.speed));
  const completed = items.filter((i) => i.state === "done").length;
  const failed = items.filter((i) => i.state === "error" && i.attempted).length;
  const current = (sending[0] ?? live.find((i) => i.state === "analysing") ?? live[0])?.name ?? null;
  let status: UploadStatus = "idle";
  if (live.length) {
    if (sending.length === 0) status = completed === live.length ? "complete" : "starting";
    else if (sending.every((i) => !i.progress)) status = "preparing";
    else if (sending.every((i) => i.progress && i.progress.phase !== "uploading")) status = "verifying";
    else status = "uploading";
  }
  return { status, loaded, total, fraction: total > 0 ? loaded / total : 0, speed, current, inFlight: live.length - completed, completed, failed, files: items.length };
}

export const STATUS_LABEL: Record<UploadStatus, string> = {
  idle: "Ready",
  preparing: "Preparing upload",
  uploading: "Uploading get_logs",
  verifying: "Verifying upload on the server",
  starting: "Starting analysis",
  complete: "Upload complete",
};
