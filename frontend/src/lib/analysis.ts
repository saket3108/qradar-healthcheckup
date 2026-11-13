/**
 * Pure helpers behind the analysis (processing) screen.
 *
 * The backend reports progress as 11 pipeline stages, each with a short human message
 * ("2 host(s); 2 with logs; 131 performance files; ..."). Everything here derives the
 * premium UI's structure — timeline steps, live statistics, key/value details and AI
 * insights — from those messages alone, so no extra API round-trip is required.
 */
import type { Assessment, StageInfo } from "@/types";

export type StepState = "done" | "running" | "pending" | "failed";

export interface TimelineStep { key: string; label: string; stages: readonly string[] }
export interface TimelineState extends TimelineStep { state: StepState; progress: number }

/** The 7 customer-facing steps mapped onto the backend's pipeline stages. */
export const TIMELINE: readonly TimelineStep[] = [
  { key: "extraction", label: "Extraction", stages: ["extract", "database"] },
  { key: "deployment", label: "Deployment", stages: ["deployment"] },
  { key: "applications", label: "Applications", stages: ["applications", "wincollect"] },
  { key: "performance", label: "Performance", stages: ["performance"] },
  { key: "licensing", label: "Licensing", stages: ["licensing"] },
  { key: "ai", label: "AI Analysis", stages: ["notifications", "findings"] },
  { key: "reporting", label: "Reporting", stages: ["recommendations", "summary"] },
];

const isDone = (s: StageInfo) => s.status === "done" || s.status === "skipped";

export function buildTimeline(stages: readonly StageInfo[] | undefined | null, assessmentDone = false): TimelineState[] {
  const byName = new Map((stages ?? []).map((s) => [s.name, s]));
  return TIMELINE.map((step) => {
    const present = step.stages.map((n) => byName.get(n)).filter((s): s is StageInfo => !!s);
    if (assessmentDone) return { ...step, state: "done" as const, progress: 1 };
    if (present.length === 0) return { ...step, state: "pending" as const, progress: 0 };
    const progress = present.reduce((t, s) => t + (isDone(s) ? 1 : s.status === "running" ? s.progress : 0), 0) / present.length;
    let state: StepState;
    if (present.some((s) => s.status === "failed")) state = "failed";
    else if (present.every(isDone)) state = "done";
    else if (present.some((s) => s.status === "running") || present.some(isDone)) state = "running";
    else state = "pending";
    return { ...step, state, progress };
  });
}

/** Headline copy for the "AI Engine Active" area, keyed by backend stage name. */
const ACTIVITY: Record<string, string> = {
  extract: "Extracting Support Archive Contents",
  deployment: "Analyzing Deployment Architecture",
  database: "Analyzing Database Records",
  performance: "Analyzing Performance Metrics",
  applications: "Analyzing Installed Applications",
  wincollect: "Analyzing WinCollect Agents",
  notifications: "Analyzing Notifications & Log Sources",
  licensing: "Analyzing Licensing & Capacity Data",
  findings: "Generating AI Findings",
  recommendations: "Building Recommendations & Health Score",
  summary: "Composing Executive Summary",
};

export function activityText(a: Pick<Assessment, "status" | "current_stage" | "stages">): string {
  if (a.status === "queued") return "Waiting for an analysis worker";
  const stages = a.stages ?? [];
  const cur = stages.find((s) => s.name === a.current_stage) ?? stages.find((s) => s.status === "running");
  const name = cur?.name ?? a.current_stage ?? "";
  if (ACTIVITY[name]) return ACTIVITY[name]!;
  if (cur) return `Analyzing ${cur.label}`;
  return a.current_stage ? `Analyzing ${a.current_stage}` : "Preparing analysis";
}

// ---------------------------------------------------------------------------------------------
// Message parsing
// ---------------------------------------------------------------------------------------------

export interface Detail { label: string; value: string }

const num = (s: string | undefined) => (s == null ? NaN : Number(s.replace(/,/g, "")));
const fmt = (n: number) => n.toLocaleString("en-US");
const titleCase = (s: string) => s.replace(/\(s\)/g, "s").replace(/\s+/g, " ").trim().replace(/(^|\s)([a-z])/g, (_, a: string, b: string) => a + b.toUpperCase());

/** Key/value breakdown of a stage message (empty when nothing is structured). */
export function parseDetails(stage: string, message: string | null | undefined): Detail[] {
  const m = (message ?? "").trim();
  if (!m) return [];
  if (stage === "performance") {
    const out: Detail[] = [];
    const hosts = /([\d,]+)\s+host\(s\)/.exec(m);
    const logs = /([\d,]+)\s+with logs/.exec(m);
    const files = /([\d,]+)\s+performance files/.exec(m);
    const samples = /([\d,]+)\s+CPU\s*\/\s*([\d,]+)\s+memory\s*\/\s*([\d,]+)\s+disk\s*\/\s*([\d,]+)\s+network/i.exec(m);
    if (files) out.push({ label: "Performance Files", value: fmt(num(files[1])) });
    if (hosts) out.push({ label: "Hosts", value: fmt(num(hosts[1])) });
    if (logs) out.push({ label: "Hosts With Logs", value: fmt(num(logs[1])) });
    if (samples) out.push(
      { label: "CPU Samples", value: fmt(num(samples[1])) }, { label: "Memory Samples", value: fmt(num(samples[2])) },
      { label: "Disk Samples", value: fmt(num(samples[3])) }, { label: "Network Samples", value: fmt(num(samples[4])) });
    if (out.length) return out;
  }
  if (stage === "licensing") {
    const l = /([\d,]+)\s+licen[cs]e\(s\)\s+via\s+(.+?)\s+\(confidence\s+([\d.]+)\)(?:;\s*([\d,]+)\s+files)?/i.exec(m);
    if (l) {
      const out: Detail[] = [{ label: "Licences", value: fmt(num(l[1])) }, { label: "Discovery Method", value: l[2]! }, { label: "Confidence", value: l[3]! }];
      if (l[4]) out.push({ label: "Files Referencing Licensing", value: fmt(num(l[4])) });
      return out;
    }
  }
  const out: Detail[] = [];
  for (const piece of m.split(/[;,]/)) {
    const p = /^\s*([\d,]+(?:\.\d+)?)\s+(.+?)\s*$/.exec(piece);
    if (p) out.push({ label: titleCase(p[2]!), value: fmt(num(p[1])) });
  }
  return out;
}

/** Messages longer than this are collapsed behind "View Details". */
export const MESSAGE_LIMIT = 64;

export function truncateMessage(message: string, limit = MESSAGE_LIMIT): string {
  if (message.length <= limit) return message;
  const cut = message.slice(0, limit);
  const sp = cut.lastIndexOf(" ");
  return `${(sp > limit * 0.5 ? cut.slice(0, sp) : cut).replace(/[\s;,/]+$/, "")}…`;
}

// ---------------------------------------------------------------------------------------------
// Live statistics
// ---------------------------------------------------------------------------------------------

export interface LiveStats {
  files: number | null;
  hosts: number | null;
  notifications: number | null;
  logSources: number | null;
  applications: number | null;
  dbRecords: number | null;
  cpuSamples: number | null;
  performanceFiles: number | null;
  hostsWithPerf: number | null;
  findings: number | null;
}

const first = (re: RegExp, s: string): number | null => { const r = re.exec(s); return r ? num(r[1]) : null; };

export function liveStats(stages: readonly StageInfo[] | undefined | null): LiveStats {
  const st: LiveStats = { files: null, hosts: null, notifications: null, logSources: null, applications: null, dbRecords: null, cpuSamples: null, performanceFiles: null, hostsWithPerf: null, findings: null };
  for (const s of stages ?? []) {
    const msg = s.message ?? "";
    if (!msg || (s.status !== "done" && s.status !== "running")) continue;
    switch (s.name) {
      case "extract": st.files = first(/([\d,]+)\s+files? extracted/, msg) ?? st.files; break;
      case "deployment": st.hosts = first(/([\d,]+)\s+hosts?/, msg) ?? st.hosts; break;
      case "database": st.dbRecords = first(/([\d,]+)\s+rows/, msg) ?? st.dbRecords; break;
      case "performance":
        st.hostsWithPerf = first(/([\d,]+)\s+host\(s\)/, msg) ?? st.hostsWithPerf;
        st.performanceFiles = first(/([\d,]+)\s+performance files/, msg) ?? st.performanceFiles;
        st.cpuSamples = first(/([\d,]+)\s+CPU/i, msg) ?? st.cpuSamples; break;
      case "applications": st.applications = first(/([\d,]+)\s+application/, msg) ?? st.applications; break;
      case "notifications":
        st.notifications = first(/([\d,]+)\s+notifications?/, msg) ?? st.notifications;
        st.logSources = first(/([\d,]+)\s+log sources?/, msg) ?? st.logSources; break;
      case "findings": st.findings = first(/([\d,]+)\s+findings?/, msg) ?? st.findings; break;
    }
  }
  if (st.hosts == null && st.hostsWithPerf != null) st.hosts = st.hostsWithPerf;
  return st;
}

export interface Insight { key: string; text: string }

/** "Interesting findings" — only facts that were really detected. */
export function insights(s: LiveStats): Insight[] {
  const out: Insight[] = [];
  const n = (v: number | null, one: string, many: string, key: string) => { if (v != null && v > 0) out.push({ key, text: `Detected: ${fmt(v)} ${v === 1 ? one : many}` }); };
  n(s.hosts, "Host", "Hosts", "hosts");
  n(s.logSources, "Log Source", "Log Sources", "logSources");
  n(s.notifications, "Notification", "Notifications", "notifications");
  n(s.applications, "Application", "Applications", "applications");
  if ((s.hostsWithPerf ?? 0) > 1) out.push({ key: "perf", text: "Detected: Performance Data From Multiple Hosts" });
  else if ((s.performanceFiles ?? 0) > 0) out.push({ key: "perf", text: `Detected: ${fmt(s.performanceFiles!)} Performance Files` });
  n(s.findings, "AI Finding", "AI Findings", "findings");
  return out;
}

export const fmtCount = fmt;

/** Staged messages shown while an export is being generated. */
export function exportSteps(format: string): string[] {
  const steps = ["Generating Executive Report", "Building Deployment Diagrams", "Preparing AI Findings"];
  if (format === "pptx") steps.push("Creating PowerPoint Slides");
  steps.push("Finalizing Export");
  return steps;
}
