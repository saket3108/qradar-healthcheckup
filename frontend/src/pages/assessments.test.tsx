import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, json, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import { fmtDate } from "@/lib/utils";
import { OPEN_DELAY_MS } from "@/pages/Assessments";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); signOut(); });

const MB = 1048576;
const file = (name: string, mb: number) => new File([new Uint8Array(Math.round(mb * MB))], name);
const deferred = () => { let resolve!: () => void; const promise = new Promise<void>((r) => { resolve = r; }); return { promise, resolve }; };

/** PUT chunks are held until the test lets them through, so every intermediate state of the real uploadFile() can be observed. */
function chunkGate(total: number) {
  let cur = deferred(); let puts = 0;
  return {
    handler: async (url: URL) => { puts++; const g = cur; await g.promise; return { received: Math.min(Number(url.searchParams.get("offset")) + MB, total) }; },
    puts: () => puts,
    pass: () => { const g = cur; cur = deferred(); g.resolve(); },
  };
}
const processing = { ...fx.assessment, status: "processing", progress: 10, current_stage: "extract", overall_score: null,
  stages: [{ name: "extract", label: "Extract archive", order: 1, status: "running", progress: 0.3, attempts: 1, message: null, warnings: [] }] };

describe("assessments landing page", () => {
  it("shows the welcome upload card with the idle Orbital S, the two existing fields and the history - and no analysis tabs", async () => {
    mockApi(); renderApp("/");
    expect(await screen.findByRole("heading", { name: "Start a New QRadar Assessment" })).toBeInTheDocument();
    expect(screen.getByText("Transform QRadar diagnostic data into clear insights, actionable recommendations, and customer-ready reports.")).toBeInTheDocument();
    expect(screen.getByLabelText("Customer name")).toBeInTheDocument();
    expect(screen.getByLabelText("Consultant name")).toHaveValue("Test administrator");
    expect(screen.getByRole("button", { name: "Browse files" })).toBeInTheDocument();
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-state", "idle");
    expect(screen.getByTestId("orbital-ring").className).toContain("animate-orbit");
    expect(screen.getByRole("heading", { name: "Previous Assessments" })).toBeInTheDocument();
    expect(screen.queryByTestId("assessment-nav")).toBeNull();
    for (const tab of ["Dashboard", "Deployment", "Report Builder", "AI Assistant"]) expect(screen.queryByRole("link", { name: tab })).toBeNull();
    expect(within(screen.getByRole("navigation", { name: "Primary" })).getAllByRole("link").map((l) => l.textContent)).toEqual(["Assessments", "Admin"]);
  });

  it("does not add required fields: an upload still needs no customer or consultant", async () => {
    const { calls } = mockApi({ "POST /api/uploads": { upload_id: "U1", chunk_size: MB }, "PUT /api/uploads/U1": { received: 1 }, "POST /api/uploads/U1/complete": { upload_id: "U1", sha256: "h" }, "POST /api/assessments": { ...fx.assessment } });
    renderApp("/");
    await userEvent.clear(await screen.findByLabelText("Consultant name"));
    fireEvent.change(screen.getByTestId("file-input"), { target: { files: [new File(["x"], "g.tar")] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/assessments")).toBe(true));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("hides the upload card from read-only users but keeps the history", async () => {
    signIn("read_only"); mockApi(); renderApp("/");
    expect(await screen.findByText("ACME Corp")).toBeInTheDocument();
    expect(screen.queryByTestId("upload-card")).toBeNull();
    expect(screen.queryByTestId("orbital-s")).toBeNull();
  });

  it("uses a responsive, content-height layout (stacked by default, two columns from lg) with no fixed viewport height", async () => {
    mockApi(); renderApp("/");
    await screen.findByTestId("assessment-row");
    const card = screen.getByTestId("upload-card");
    expect(card.innerHTML).toMatch(/lg:grid-cols-\[/);
    expect(card.className + card.innerHTML).not.toMatch(/(^|[\s"])(h-screen|min-h-screen|h-\[\d+(px|vh))/);
    const row = screen.getByTestId("assessment-row");
    expect(row.innerHTML).toMatch(/grid-cols-\[3rem_minmax\(0,1fr\)\].*lg:grid-cols-\[/);
    expect(row.className).toContain("flex-wrap");
  });
});

describe("upload progress", () => {
  it("is driven by the bytes actually transferred, step by step, through to the existing processing screen", async () => {
    const gate = chunkGate(3 * MB);
    const done = deferred(); const created = deferred();
    mockApi({
      "POST /api/uploads": { upload_id: "U1", chunk_size: MB }, "PUT /api/uploads/U1": gate.handler,
      "POST /api/uploads/U1/complete": async () => { await done.promise; return { upload_id: "U1", sha256: "h" }; },
      "POST /api/assessments": async () => { await created.promise; return processing; },
      [`GET /api/assessments/${AID}`]: processing,
    });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [file("g.tar.gz", 3)] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));

    // preparing: no bytes yet, nothing invented
    expect(await screen.findByTestId("upload-status")).toHaveTextContent("Preparing upload");
    expect(screen.getByTestId("upload-percent")).toHaveTextContent("0%");
    await waitFor(() => expect(gate.puts()).toBe(1));

    gate.pass();                                                                    // 1 of 3 chunks arrived
    await waitFor(() => expect(screen.getByTestId("upload-percent")).toHaveTextContent("33%"));
    expect(screen.getByTestId("upload-status")).toHaveTextContent("Uploading get_logs");
    expect(screen.getByTestId("upload-transferred")).toHaveTextContent("1.0 MB / 3.0 MB");
    expect(screen.getByTestId("upload-speed").textContent).toMatch(/\/s$/);
    expect(screen.getByTestId("upload-current")).toHaveTextContent("g.tar.gz");
    expect(screen.getByRole("progressbar", { name: "Overall upload progress" })).toHaveAttribute("aria-valuenow", "33");
    expect(screen.getByRole("progressbar", { name: "Upload progress for g.tar.gz" })).toHaveAttribute("aria-valuenow", "33");
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-progress", "33");
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-state", "uploading");

    await waitFor(() => expect(gate.puts()).toBe(2)); gate.pass();                  // 2 of 3
    await waitFor(() => expect(screen.getByTestId("upload-percent")).toHaveTextContent("66%"));
    expect(screen.getByTestId("upload-transferred")).toHaveTextContent("2.0 MB / 3.0 MB");
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-progress", "66");

    await waitFor(() => expect(gate.puts()).toBe(3)); gate.pass();                  // all bytes sent; the server is verifying
    await waitFor(() => expect(screen.getByTestId("upload-status")).toHaveTextContent("Verifying upload on the server"));
    expect(screen.getByTestId("upload-transferred")).toHaveTextContent("3.0 MB / 3.0 MB");
    expect(screen.getByTestId("upload-speed")).toHaveTextContent("—");
    expect(screen.getByTestId("orbital-s")).not.toHaveAttribute("data-state", "complete");   // 100% of bytes is not 'complete' yet

    done.resolve();
    await waitFor(() => expect(screen.getByTestId("upload-status")).toHaveTextContent("Starting analysis"));

    created.resolve();                                                              // assessment exists -> completion state
    await waitFor(() => expect(screen.getByTestId("upload-status")).toHaveTextContent("Upload complete"));
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-state", "complete");
    expect(screen.getByTestId("orbital-check").className).toContain("opacity-100");
    expect(screen.queryByText("AI-Powered QRadar Assessment")).toBeNull();           // not opened instantly: the completion is shown first

    // then the existing, unchanged AI-Powered processing screen - without any assessment tabs
    expect(await screen.findByText("AI-Powered QRadar Assessment", undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByTestId("assessment-nav")).toBeNull();
    expect(screen.queryByTestId("orbital-s")).toBeNull();                           // the S never appears on the processing screen
  });

  it("waits OPEN_DELAY_MS (400-700 ms) before opening, and the delay is a single timeout", async () => {
    expect(OPEN_DELAY_MS).toBeGreaterThanOrEqual(400); expect(OPEN_DELAY_MS).toBeLessThanOrEqual(700);
    const spy = vi.spyOn(window, "setTimeout");
    mockApi({ "POST /api/uploads": { upload_id: "U1", chunk_size: MB }, "PUT /api/uploads/U1": { received: 1 }, "POST /api/uploads/U1/complete": { upload_id: "U1", sha256: "h" }, "POST /api/assessments": { ...fx.assessment } });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [new File(["x"], "g.tar")] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    expect(await screen.findByText("Executive Health Dashboard", undefined, { timeout: 3000 })).toBeInTheDocument();
    expect(spy.mock.calls.filter((c) => c[1] === OPEN_DELAY_MS)).toHaveLength(1);
  });

  it("tracks several packages at once: per-file progress, overall bytes, combined speed and file counts", async () => {
    const gate = chunkGate(2 * MB);
    mockApi({ "POST /api/uploads": { upload_id: "U1", chunk_size: MB }, "PUT /api/uploads/U1": gate.handler, "POST /api/uploads/U1/complete": () => new Promise(() => {}) });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [file("console.tar.gz", 2), file("host2.zip", 2)] } });
    await userEvent.click(await screen.findByRole("button", { name: /upload & analyse all/i }));
    await waitFor(() => expect(gate.puts()).toBe(2));
    gate.pass();
    await waitFor(() => expect(screen.getByTestId("upload-percent")).toHaveTextContent("50%"));
    expect(screen.getByTestId("upload-transferred")).toHaveTextContent("2.0 MB / 4.0 MB");
    expect(screen.getByTestId("upload-counts")).toHaveTextContent("0 completed · 2 in progress");
    const rows = screen.getAllByTestId("upload-item");
    expect(rows).toHaveLength(2);
    for (const r of rows) expect(within(r).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");
    expect(within(rows[0]!).getByText(/1\.0 MB \/ 2\.0 MB · 50%/)).toBeInTheDocument();
    expect(within(rows[1]!).getByText(/1\.0 MB \/ 2\.0 MB · 50%/)).toBeInTheDocument();
  });

  it("cancelling an upload stops it, creates nothing and returns to the welcome card", async () => {
    const gate = chunkGate(3 * MB);
    const { calls } = mockApi({ "POST /api/uploads": { upload_id: "U1", chunk_size: MB }, "PUT /api/uploads/U1": gate.handler, "POST /api/assessments": { ...fx.assessment } });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [file("g.tar", 3)] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    await waitFor(() => expect(gate.puts()).toBe(1)); gate.pass();
    await waitFor(() => expect(screen.getByTestId("upload-percent")).toHaveTextContent("33%"));
    const inFlight = gate.puts();                                                    // the next chunk was already on its way when the user cancelled
    await userEvent.click(screen.getByRole("button", { name: "Remove g.tar" }));
    expect(screen.queryByTestId("upload-item")).toBeNull();
    expect(screen.getByTestId("upload-welcome")).toBeInTheDocument();
    gate.pass();                                                                    // the in-flight chunk returns, but the upload does not continue
    await new Promise((r) => setTimeout(r, 150));
    expect(gate.puts()).toBe(inFlight);                                              // ...and nothing further is sent after it
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(inFlight);
    expect(calls.some((c) => c.path === "/api/assessments" && c.method === "POST")).toBe(false);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows a failure on the file, counts it, and a retry starts the file again", async () => {
    let refuse = true;
    const { calls } = mockApi({
      "POST /api/uploads": () => (refuse ? json({ detail: "Quota exceeded" }, 413) : { upload_id: "U1", chunk_size: MB }),
      "PUT /api/uploads/U1": { received: 1 }, "POST /api/uploads/U1/complete": { upload_id: "U1", sha256: "h" }, "POST /api/assessments": { ...fx.assessment },
    });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [new File(["x"], "g.zip")] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    expect(await screen.findByText("Quota exceeded")).toBeInTheDocument();
    expect(screen.getByTestId("upload-item")).toHaveAttribute("data-state", "error");
    expect(screen.getByTestId("upload-welcome")).toBeInTheDocument();                // nothing is in flight, so the welcome card returns
    expect(screen.queryByText(/resumes from server/i)).toBeNull();                   // no claim the backend does not support
    refuse = false;
    await userEvent.click(screen.getByRole("button", { name: /retry upload/i }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.path === "/api/uploads")).toHaveLength(2));
    expect(await screen.findByText("Executive Health Dashboard", undefined, { timeout: 3000 })).toBeInTheDocument();
  });

  it("rejects unsupported file types without starting anything", async () => {
    const { calls } = mockApi(); renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [new File(["x"], "notes.txt")] } });
    expect(await screen.findByText(/Unsupported file type/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /retry upload/i })).toBeNull();
    expect(screen.getByTestId("upload-welcome")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });
});

describe("assessment history", () => {
  const list = [
    { ...fx.assessment, id: "a1", customer_name: "ACME Corp", overall_score: 48, status: "completed", qradar_version: "7.6.0 FP1", updated_at: "2026-10-30T12:59:39" },
    { ...fx.assessment, id: "a2", customer_name: "Globex", overall_score: null, status: "failed", error: "boom", qradar_version: null },
    { ...fx.assessment, id: "a3", customer_name: "Initech", overall_score: null, status: "processing", progress: 40, current_stage: "parse", qradar_version: null },
  ];

  it("shows score, QRadar version, status and last-updated per compact row, and N/A when no score exists", async () => {
    mockApi({ "GET /api/assessments": list }); renderApp("/");
    const rows = await screen.findAllByTestId("assessment-row");
    expect(rows).toHaveLength(3);
    const acme = within(rows[0]!);
    expect(acme.getByText("ACME Corp")).toBeInTheDocument();
    expect(acme.getByText("48")).toBeInTheDocument();
    expect(acme.getByText("QRadar 7.6.0 FP1")).toBeInTheDocument();
    expect(acme.getByText("Completed")).toBeInTheDocument();
    expect(acme.getByText(fmtDate("2026-10-30T12:59:39"))).toBeInTheDocument();
    const globex = within(rows[1]!);
    expect(globex.getByText("N/A")).toBeInTheDocument();                              // never an invented score
    expect(globex.getByText("QRadar version —")).toBeInTheDocument();
    expect(globex.getByText("boom")).toBeInTheDocument();
    const initech = within(rows[2]!);
    expect(initech.queryByText("N/A")).toBeNull();                                   // running: progress instead
    expect(initech.getByText(/40% · parse/)).toBeInTheDocument();
    expect(screen.getByText("3 assessments")).toBeInTheDocument();
  });

  it("keeps open, resume and delete (with confirmation) and the permission rules", async () => {
    const { calls } = mockApi({ "GET /api/assessments": list, "POST /api/assessments/a2/resume": { ...fx.assessment }, "DELETE /api/assessments/a1": new Response(null, { status: 204 }) });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/");
    await screen.findAllByTestId("assessment-row");
    expect(screen.getAllByRole("button", { name: /^Resume/ })).toHaveLength(1);       // only the failed one
    expect(screen.queryByRole("button", { name: "Delete Initech" })).toBeNull();       // not while processing
    await userEvent.click(screen.getByRole("button", { name: /^Resume/ }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/assessments/a2/resume")).toBe(true));
    await userEvent.click(screen.getByRole("button", { name: "Delete ACME Corp" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/api/assessments/a1")).toBe(true));
  });

  it("does not offer resume or delete to roles without the permission", async () => {
    signIn("read_only"); mockApi({ "GET /api/assessments": list }); renderApp("/");
    await screen.findAllByTestId("assessment-row");
    expect(screen.queryByRole("button", { name: /^Resume/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Delete/ })).toBeNull();
  });

  it("searches and filters through the API and says so when nothing matches", async () => {
    const { calls } = mockApi({ "GET /api/assessments": (url: URL) => (url.searchParams.get("q") === "zzz" ? [] : list) });
    renderApp("/");
    await screen.findAllByTestId("assessment-row");
    await userEvent.type(screen.getByLabelText("Search assessments"), "zzz");
    expect(await screen.findByText("No assessments match your filters")).toBeInTheDocument();
    expect(calls.some((c) => c.search.includes("q=zzz"))).toBe(true);
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "failed");
    await waitFor(() => expect(calls.some((c) => c.search.includes("status=failed"))).toBe(true));
  });

  it("opens an assessment from its row", async () => {
    mockApi({ "GET /api/assessments": [{ ...fx.assessment }] }); renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Open ACME Corp/ }));
    expect(await screen.findByText("Executive Health Dashboard")).toBeInTheDocument();
    expect(screen.getByTestId("assessment-nav")).toBeInTheDocument();                 // tabs appear only once an assessment is open
  });
});
