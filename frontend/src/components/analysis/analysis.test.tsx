import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StageRow } from "@/components/analysis/AnalysisScreen";
import { Celebration } from "@/components/analysis/Celebration";
import { ExportProgress } from "@/components/analysis/ExportProgress";
import { activityText, buildTimeline, exportSteps, insights, liveStats, parseDetails, truncateMessage } from "@/lib/analysis";
import { AID, fx, json, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import type { StageInfo } from "@/types";

afterEach(() => signOut());

const st = (name: string, status: StageInfo["status"], message: string | null = null, progress = status === "done" ? 1 : 0): StageInfo =>
  ({ name, label: name, order: 1, status, progress, attempts: 1, message, warnings: [] });

const PERF = "2 host(s); 2 with logs; 131 performance files; 66062 CPU / 66062 memory / 34012 disk / 21000 network samples";

describe("analysis helpers", () => {
  it("parses the performance message into key/value details", () => {
    const d = Object.fromEntries(parseDetails("performance", PERF).map((x) => [x.label, x.value]));
    expect(d).toMatchObject({ "Performance Files": "131", Hosts: "2", "CPU Samples": "66,062", "Memory Samples": "66,062", "Disk Samples": "34,012", "Network Samples": "21,000" });
  });
  it("parses licensing and generic messages", () => {
    expect(parseDetails("licensing", "2 licence(s) via xml (confidence 0.9); 5 files reference licensing").map((d) => d.label)).toEqual(["Licences", "Discovery Method", "Confidence", "Files Referencing Licensing"]);
    expect(parseDetails("deployment", "3 hosts in deployment.xml; 2 capability file(s)")).toEqual([{ label: "Hosts In Deployment.xml", value: "3" }, { label: "Capability Files", value: "2" }]);
    expect(parseDetails("x", null)).toEqual([]);
  });
  it("truncates on a word boundary only when over the limit", () => {
    expect(truncateMessage("short")).toBe("short");
    const t = truncateMessage(PERF);
    expect(t.length).toBeLessThan(PERF.length);
    expect(t.endsWith("…")).toBe(true);
  });
  it("groups the 11 pipeline stages into the 7 timeline steps", () => {
    const stages = [st("extract", "done"), st("database", "done"), st("deployment", "running", null, 0.5), st("performance", "pending")];
    const t = Object.fromEntries(buildTimeline(stages).map((s) => [s.key, s.state]));
    expect(t).toMatchObject({ extraction: "done", deployment: "running", performance: "pending", licensing: "pending", reporting: "pending" });
    expect(buildTimeline(stages)).toHaveLength(7);
    expect(buildTimeline([st("extract", "done"), st("database", "running", null, 0.2)]).find((s) => s.key === "extraction")?.state).toBe("running");
    expect(buildTimeline([st("licensing", "failed")]).find((s) => s.key === "licensing")?.state).toBe("failed");
    expect(buildTimeline([], true).every((s) => s.state === "done")).toBe(true);
  });
  it("derives live stats and only the insights that were detected", () => {
    const stats = liveStats([
      st("extract", "done", "1669 files extracted of 2221"), st("deployment", "done", "2 hosts in deployment.xml; 1 capability file(s)"),
      st("database", "done", "22 tables, 15037 rows"), st("performance", "done", PERF), st("notifications", "done", "26 notifications, 79 log sources"),
      st("applications", "running", "4 application records"),
    ]);
    expect(stats).toMatchObject({ files: 1669, hosts: 2, dbRecords: 15037, cpuSamples: 66062, notifications: 26, logSources: 79, applications: 4, hostsWithPerf: 2 });
    const txt = insights(stats).map((i) => i.text);
    expect(txt).toEqual(expect.arrayContaining(["Detected: 2 Hosts", "Detected: 79 Log Sources", "Detected: 26 Notifications", "Detected: Performance Data From Multiple Hosts"]));
    expect(insights(liveStats([]))).toEqual([]);
    expect(insights({ ...stats, hosts: 1, hostsWithPerf: 1 }).map((i) => i.text)).toContain("Detected: 1 Host");
  });
  it("maps the running stage to AI-engine copy and export steps", () => {
    expect(activityText({ status: "processing", current_stage: "licensing", stages: [] })).toBe("Analyzing Licensing & Capacity Data");
    expect(activityText({ status: "queued", current_stage: null, stages: [] })).toMatch(/waiting/i);
    expect(activityText({ status: "processing", current_stage: null, stages: [st("custom", "running")] })).toBe("Analyzing custom");
    expect(exportSteps("pdf")).not.toContain("Creating PowerPoint Slides");
    expect(exportSteps("pptx")).toEqual(["Generating Executive Report", "Building Deployment Diagrams", "Preparing AI Findings", "Creating PowerPoint Slides", "Finalizing Export"]);
  });
});

describe("StageRow overflow handling", () => {
  it("wraps long results, collapses them and expands to a key/value list", async () => {
    render(<ul><StageRow s={st("performance", "done", PERF)} /></ul>);
    const btn = screen.getByRole("button", { name: /view details for performance/i });
    expect(btn).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Performance Files")).not.toBeInTheDocument();
    expect(btn.closest("p")).toHaveClass("break-words", "whitespace-normal");
    await userEvent.click(btn);
    expect(await screen.findByText("Performance Files")).toBeInTheDocument();
    expect(screen.getAllByText("66,062", { selector: "dd" })).toHaveLength(2);
    expect(screen.getByRole("button", { name: /hide details/i })).toHaveAttribute("aria-expanded", "true");
  });
  it("shows short results inline without a toggle", () => {
    render(<ul><StageRow s={st("applications", "done", "4 application records")} /></ul>);
    expect(screen.getByText("4 application records")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
  it("falls back to the raw message when nothing is structured", async () => {
    const msg = "Something unusual happened while reading a very long archive member path that cannot be parsed".repeat(1);
    render(<ul><StageRow s={st("custom", "done", msg)} /></ul>);
    await userEvent.click(screen.getByRole("button", { name: /view details/i }));
    expect(await screen.findAllByText(msg, { exact: false })).not.toHaveLength(0);
  });
});

describe("Celebration & ExportProgress", () => {
  it("celebrates completion with the key counts and can be dismissed", async () => {
    const onDismiss = vi.fn();
    render(<Celebration onDismiss={onDismiss} stats={{ files: 10, hosts: 2, notifications: 26, logSources: 79, applications: 4, dbRecords: 15037, cpuSamples: 1, performanceFiles: 1, hostsWithPerf: 2, findings: 3 }} />);
    expect(screen.getByText("Assessment Completed")).toBeInTheDocument();
    expect(screen.getByText("Health Report Ready")).toBeInTheDocument();
    expect(screen.getByText("15,037")).toBeInTheDocument();
    expect(screen.getByText("Hosts Analyzed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /dismiss/i }));
    await waitFor(() => expect(onDismiss).toHaveBeenCalled());
  });
  it("walks through the staged export messages", async () => {
    vi.useFakeTimers();
    try {
      const { rerender } = render(<ExportProgress format="pptx" label="PowerPoint" stepMs={100} />);
      expect(screen.getAllByText(/Generating Executive Report/).length).toBeGreaterThan(0);
      await vi.advanceTimersByTimeAsync(350);
      rerender(<ExportProgress format="pptx" label="PowerPoint" stepMs={100} />);
      expect(screen.getAllByText(/Creating PowerPoint Slides/).length).toBeGreaterThan(0);
      await vi.advanceTimersByTimeAsync(1000);
      expect(screen.getAllByText(/Finalizing Export/).length).toBeGreaterThan(0);
      expect(screen.getByRole("progressbar", { name: /export progress/i })).toBeInTheDocument();
    } finally { vi.useRealTimers(); }
  });
});

describe("analysis screen", () => {
  const stages = [
    st("extract", "done", "1669 files extracted of 2221"), st("deployment", "done", "2 hosts in deployment.xml"), st("database", "done", "22 tables, 15037 rows"),
    st("performance", "done", PERF), st("applications", "done", "4 application records"), st("licensing", "running", null, 0.4),
  ];
  it("renders hero, AI status, live stats, timeline and insights while processing", async () => {
    mockApi({ [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "processing", progress: 55, current_stage: "licensing", stages } });
    signIn(); renderApp(`/assessments/${AID}`);
    expect(await screen.findByText("AI-Powered QRadar Assessment")).toBeInTheDocument();
    expect(screen.getByText(/Analyzing architecture, performance, notifications, licensing and health indicators/)).toBeInTheDocument();
    expect(screen.getByText("AI Engine Active")).toBeInTheDocument();
    expect(screen.getAllByText("Analyzing Licensing & Capacity Data")[0]).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: /analysis progress/i })).toHaveAttribute("aria-valuenow", "55");
    expect(screen.getByText("55% complete")).toBeInTheDocument();
    expect(screen.getByText("Files Processed")).toBeInTheDocument();
    const tl = screen.getByRole("list", { name: /analysis stages/i });
    expect(tl.querySelectorAll("li")).toHaveLength(7);
    expect(tl.querySelector('[data-state="running"]')).toHaveTextContent("Licensing");
    expect(tl.querySelector('[data-state="done"]')).toHaveTextContent("Extraction");
    expect(await screen.findByText("Detected: Performance Data From Multiple Hosts")).toBeInTheDocument();
    expect(screen.getByText("Detected: 2 Hosts")).toBeInTheDocument();
  });
  it("shows the queued state without a running indicator", async () => {
    mockApi({ [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "queued", progress: 0, current_stage: null, stages: [] } });
    signIn(); renderApp(`/assessments/${AID}`);
    expect(await screen.findByText("Queued for analysis")).toBeInTheDocument();
    expect(screen.getByText("AI Engine Standing By")).toBeInTheDocument();
  });
  it("celebrates once when a running analysis completes", async () => {
    let status = "processing";
    mockApi({ [`GET /api/assessments/${AID}`]: () => json({ ...fx.assessment, status, progress: status === "completed" ? 100 : 40, stages }) });
    signIn(); renderApp(`/assessments/${AID}`);
    expect(await screen.findByText("AI-Powered QRadar Assessment")).toBeInTheDocument();
    status = "completed";
    await waitFor(() => expect(screen.getByText("Assessment Completed")).toBeInTheDocument(), { timeout: 5000 });
    expect(screen.getByText("Health Report Ready")).toBeInTheDocument();
  }, 10000);
});
