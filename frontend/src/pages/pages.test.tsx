import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, json, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const open = (tab = "") => renderApp(`/assessments/${AID}${tab ? `/${tab}` : ""}`);

describe("authentication and routing", () => {
  it("redirects anonymous users to the login page", async () => {
    signOut(); mockApi();
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Welcome Back" })).toBeInTheDocument();
  });

  it("validates the login form before calling the API", async () => {
    signOut(); const { calls } = mockApi();
    renderApp("/login");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByText("Email is required")).toBeInTheDocument();
    expect(screen.getByText("Password is required")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "not-an-email");
    await userEvent.type(screen.getByLabelText("Password"), "x");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByText("Enter a valid email address")).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/auth/login")).toBe(false);
  });

  it("shows the server error on bad credentials and signs in on success", async () => {
    signOut();
    let ok = false;
    mockApi({ "POST /api/auth/login": () => (ok ? { access_token: "T", user: { id: "1", email: "a@b.co", full_name: "A", role: "consultant", is_active: true, created_at: "", last_login: null } } : json({ detail: "Invalid credentials" }, 401)) });
    renderApp("/login");
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "wrongwrong");
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByText("Invalid credentials")).toBeInTheDocument();
    ok = true;
    await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
  });

  it("blocks the admin page for roles without the audit permission", async () => {
    signIn("read_only"); mockApi();
    renderApp("/admin");
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
  });

  it("renders the admin console with users and audit trail", async () => {
    const { calls } = mockApi();
    renderApp("/admin");
    expect(await screen.findByText("admin@example.com")).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/audit")).toBe(true);
  });

  it("toggles the theme and logs out from the shell", async () => {
    mockApi(); renderApp("/");
    await screen.findByRole("heading", { name: "Assessments" });
    const html = document.documentElement;
    await userEvent.click(screen.getByRole("button", { name: /switch to .* mode/i }));
    const wasDark = html.classList.contains("dark");
    await userEvent.click(screen.getByRole("button", { name: /switch to .* mode/i }));
    expect(html.classList.contains("dark")).toBe(!wasDark);
    await userEvent.click(screen.getByRole("button", { name: /sign out|log ?out/i }));
    expect(await screen.findByRole("heading", { name: "Welcome Back" })).toBeInTheDocument();
  });
});

describe("assessments list and upload", () => {
  it("lists assessments, filters and opens one", async () => {
    const { calls } = mockApi(); renderApp("/");
    expect(await screen.findByText("ACME Corp")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search assessments"), "acme");
    await waitFor(() => expect(calls.some((c) => c.search.includes("q=acme"))).toBe(true));
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "failed");
    await waitFor(() => expect(calls.some((c) => c.search.includes("status=failed"))).toBe(true));
  });

  it("navigates into an assessment", async () => {
    mockApi(); renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Open ACME Corp/ }));
    expect(await screen.findByText("Executive Health Dashboard")).toBeInTheDocument();
  });

  it("rejects unsupported file types and accepts get_logs archives", async () => {
    mockApi(); renderApp("/");
    const input = await screen.findByTestId("file-input");
    fireEvent.change(input, { target: { files: [new File(["x"], "notes.txt")] } });
    expect(await screen.findByText(/Unsupported file type/)).toBeInTheDocument();
    fireEvent.change(input, { target: { files: [new File(["x"], "getlogs.tar.gz"), new File(["y"], "other.zip")] } });
    expect(await screen.findByText("getlogs.tar.gz")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /upload & analyse all/i })).toBeInTheDocument();
  });

  it("uploads, creates the assessment and navigates to it", async () => {
    const { calls } = mockApi({
      "POST /api/uploads": { upload_id: "U1", chunk_size: 1048576 },
      "PUT /api/uploads/U1": { received: 1 },
      "POST /api/uploads/U1/complete": { upload_id: "U1", sha256: "h" },
      "POST /api/assessments": { ...fx.assessment },
    });
    renderApp("/");
    await userEvent.type(await screen.findByLabelText("Customer name"), "Contoso");
    fireEvent.change(screen.getByTestId("file-input"), { target: { files: [new File(["x"], "g.tar")] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    expect(await screen.findByText("Executive Health Dashboard")).toBeInTheDocument();
    const create = calls.find((c) => c.method === "POST" && c.path === "/api/assessments")!;
    expect(create.body).toMatchObject({ upload_id: "U1", customer_name: "Contoso" });
  });

  it("surfaces upload failures and allows retry", async () => {
    mockApi({ "POST /api/uploads": () => json({ detail: "Quota exceeded" }, 413) });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [new File(["x"], "g.zip")] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    expect(await screen.findByText("Quota exceeded")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("hides upload for read-only users and shows resume for failed jobs", async () => {
    signIn("read_only");
    mockApi({ "GET /api/assessments": [{ ...fx.assessment, status: "failed", error: "boom", overall_score: null }] });
    renderApp("/");
    expect(await screen.findByText("boom")).toBeInTheDocument();
    expect(screen.queryByTestId("file-input")).toBeNull();
    expect(screen.queryByRole("button", { name: /resume/i })).toBeNull();
  });

  it("resumes and deletes with confirmation", async () => {
    const list = [{ ...fx.assessment, status: "failed", error: "boom", overall_score: null }];
    const { calls } = mockApi({
      "GET /api/assessments": list,
      [`POST /api/assessments/${AID}/resume`]: fx.assessment,
      [`DELETE /api/assessments/${AID}`]: new Response(null, { status: 204 }),
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /resume/i }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/resume"))).toBe(true));
    await userEvent.click(screen.getByRole("button", { name: /^Delete/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });
});

describe("assessment layout", () => {
  it("shows live stage progress while processing", async () => {
    mockApi({ [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "processing", progress: 42, current_stage: "parse", stages: [{ name: "extract", label: "Extract archive", order: 1, status: "done", progress: 1, attempts: 1, message: null, warnings: [] }, { name: "parse", label: "Parse deployment", order: 2, status: "running", progress: 0.5, attempts: 1, message: null, warnings: [] }] } });
    open();
    expect(await screen.findByText("AI-Powered QRadar Assessment")).toBeInTheDocument();
    expect(screen.getByText("Parse deployment")).toBeInTheDocument();
    expect(screen.getByText("42% complete")).toBeInTheDocument();
  });

  it("offers resume for failed analysis", async () => {
    const { calls } = mockApi({
      [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "failed", error: "disk full", stages: [] },
      [`POST /api/assessments/${AID}/resume`]: fx.assessment,
    });
    open();
    expect(await screen.findByText("Analysis failed")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("disk full");
    await userEvent.click(screen.getByRole("button", { name: /resume/i }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/resume"))).toBe(true));
  });

  it("shows the diagnostics panel instead of a score for an unsupported archive", async () => {
    mockApi({
      [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "unsupported", overall_score: null, summary: null, error: "Archive extracted successfully but no supported QRadar artifacts were detected. See diagnostics.", stages: [] },
      [`GET /api/assessments/${AID}/diagnostics`]: {
        supported: false, layout: "unsupported", archive_type: "tar.gz", detected_kind: "QRadar hotfix / patch bundle (installable update, not a get_logs support export)", identifier: "QRADAR-36266",
        total_members: 11, total_bytes: 20_000_000, root_folders: [{ name: "QRADAR-36266-hotfix-non-QIF", files: 4 }], top_level_files: ["README"], categories: { other: 11 },
        extensions: { ".sh": 3, ".rpm": 6 }, nested_archives: ["QRADAR-36266-hotfix-non-QIF/signed-rpms.tar.gz"], indicators: {}, sample_files: ["QRADAR-36266-hotfix-non-QIF/install.sh"],
        guidance: ["Collect a support export on the QRadar Console with: /opt/qradar/support/get_logs.sh"],
      },
    });
    open();
    expect(await screen.findByText("No supported QRadar artifacts detected")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Archive extracted successfully but no supported QRadar artifacts were detected. See diagnostics.");
    expect(await screen.findByText("QRADAR-36266")).toBeInTheDocument();
    expect(screen.getByText("QRadar hotfix / patch bundle")).toBeInTheDocument();
    expect(screen.getByText("QRADAR-36266-hotfix-non-QIF/")).toBeInTheDocument();
    expect(screen.getByText("QRADAR-36266-hotfix-non-QIF/signed-rpms.tar.gz")).toBeInTheDocument();
    expect(screen.getByText("none")).toBeInTheDocument();
    expect(screen.getByText(/get_logs\.sh/)).toBeInTheDocument();
    expect(screen.queryByText("Category health")).not.toBeInTheDocument();     // no fabricated score / tabs
    expect(screen.queryByRole("navigation", { name: "Assessment sections" })).not.toBeInTheDocument();
  });

  it("copes with an empty diagnostics payload and a diagnostics load failure", async () => {
    mockApi({ [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "unsupported", overall_score: null, stages: [] }, [`GET /api/assessments/${AID}/diagnostics`]: {} });
    const view = open();
    expect(await screen.findByText("No supported QRadar artifacts detected")).toBeInTheDocument();
    expect(screen.getByText(/No folders - files are at the archive root/)).toBeInTheDocument();
    view.unmount();
    mockApi({ [`GET /api/assessments/${AID}`]: { ...fx.assessment, status: "unsupported", overall_score: null, stages: [] }, [`GET /api/assessments/${AID}/diagnostics`]: () => json({ detail: "boom" }, 500) });
    open();
    expect(await screen.findByText(/boom/)).toBeInTheDocument();
  });

  it("shows an error state when the assessment cannot be loaded", async () => {
    mockApi({ [`GET /api/assessments/${AID}`]: () => json({ detail: "Not found" }, 404) });
    open();
    expect(await screen.findByText(/Not found/)).toBeInTheDocument();
  });
});

describe("analysis tabs render real assessment data", () => {
  it("dashboard shows score, categories, risk summary and top 10 recommendations", async () => {
    mockApi(); open();
    expect(await screen.findByText("Category health")).toBeInTheDocument();
    for (const c of ["Deployment", "Applications", "Performance", "Notifications", "Log Sources", "WinCollect", "Licensing"]) expect(screen.getAllByText(c).length).toBeGreaterThan(0);
    expect(screen.getByText("Top 10 recommendations")).toBeInTheDocument();
    expect(screen.getAllByText(/critical findings/i).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("button", { name: /Disk capacity threshold exceeded/ }));
    expect(await screen.findAllByText(/Recommendation/i)).not.toHaveLength(0);
  });

  it("overview shows environment, appliances, licence gauges and summaries", async () => {
    mockApi(); open("overview");
    expect(await screen.findByText("Environment information")).toBeInTheDocument();
    expect(screen.getByText("Appliance information")).toBeInTheDocument();
    expect(screen.getByText("License information")).toBeInTheDocument();
    expect(screen.getByText("Auto update summary")).toBeInTheDocument();
    expect(screen.getByText("Hardware summary")).toBeInTheDocument();
    expect(screen.getAllByText("qr-console01").length).toBeGreaterThan(0);
  });

  it("deployment renders the topology, HA analysis and validation checks", async () => {
    mockApi(); open("deployment");
    expect(await screen.findByText("Deployment validation")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "High Availability Assessment" })).toBeInTheDocument();
    expect(screen.getByTestId("ha-status")).toHaveTextContent("Not Configured");
    expect(screen.getByText("No protected hosts detected.")).toBeInTheDocument();
    expect(screen.getByText("High risk")).toBeInTheDocument();
    expect(screen.getByText(/Consider implementing High Availability/)).toBeInTheDocument();
    expect(await screen.findByText("Managed Host Connectivity")).toBeInTheDocument();
    expect(screen.getAllByText(/critical/i).length).toBeGreaterThan(0);
  });

  it("deployment shows the diagnostics panel and topology validation from deployment.xml evidence", async () => {
    mockApi(); open("deployment");
    const diag = await screen.findByRole("table", { name: "Deployment diagnostics" });
    const row = (host: string) => within(diag).getAllByRole("row").find((r) => r.querySelector("td")?.firstChild?.textContent === host)!;
    expect(within(row("qr-ec01")).getByText("qr-ep01")).toBeInTheDocument();            // EC parent is the EP, not the Console
    expect(within(row("qr-ep01")).getByText("qr-console01")).toBeInTheDocument();
    expect(within(row("qr-console01")).getByText("Root")).toBeInTheDocument();
    expect(within(row("qr-ec01")).getByText("100%")).toBeInTheDocument();
    const val = screen.getByRole("list", { name: "Topology validation" });
    expect(within(val).getByText("EC child of EP")).toBeInTheDocument();
    expect(within(val).getByText("EP child of Console")).toBeInTheDocument();
    expect(within(val).queryByText("EC child of Console")).toBeNull();
    expect(within(screen.getByRole("list", { name: "Topology integrity" })).getByText(/No circular references/)).toBeInTheDocument();
  });

  it("notifications support filtering and editable comments", async () => {
    const { calls } = mockApi({ [`PUT /api/assessments/${AID}/comments/notification/${(fx.notifications as unknown as { items: { id: string }[] }).items[0]!.id}`]: { ok: true } });
    open("notifications");
    const rows = await screen.findAllByRole("button", { expanded: false });
    await userEvent.click(rows[0]!);
    const box = (await screen.findAllByLabelText("Consultant comment"))[0]!;
    await userEvent.type(box, "Customer informed");
    await userEvent.click(screen.getAllByRole("button", { name: /save comment/i })[0]!);
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.path.includes("/comments/notification/"))).toBe(true));
    expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ text: "Customer informed" });
  });

  it("notifications are grouped: unique KPIs, Repeated N Times badge, occurrence details and view filters", async () => {
    const { calls } = mockApi(); open("notifications");
    expect(await screen.findByText("Total Unique")).toBeInTheDocument();
    expect(screen.getByText("Hidden Duplicates: 2")).toBeInTheDocument();
    for (const k of ["Critical", "High", "Medium", "Low"]) expect(screen.getAllByText(k).length).toBeGreaterThan(0);
    expect(calls.some((c) => c.path.endsWith("/notifications") && c.search.includes("view=grouped"))).toBe(true);
    expect(await screen.findByText("Repeated 3 Times")).toBeInTheDocument();
    expect(screen.getAllByText(/Repeated \d+ Times/)).toHaveLength(1);                 // only the repeated group carries the badge
    expect(screen.getByText(/duplicates hidden/)).toBeInTheDocument();
    await userEvent.click(screen.getByText("Disk capacity threshold exceeded"));
    for (const l of ["Occurrences", "First seen", "Last seen", "Affected host", "Affected filesystem / object"]) expect(await screen.findByText(l)).toBeInTheDocument();
    expect(screen.getAllByText("/store").length).toBeGreaterThan(0);
    for (const [label, view] of [["Show Unique Only", "unique"], ["Show Repeated", "repeated"], ["Show All", "all"], ["Show Grouped", "grouped"]] as const) {
      await userEvent.selectOptions(screen.getByLabelText("Notification view"), label);
      await waitFor(() => expect(calls.some((c) => c.path.endsWith("/notifications") && c.search.includes(`view=${view}`))).toBe(true));
    }
  });

  it("log sources show KPIs, protocol chart switches and WinCollect analysis", async () => {
    mockApi(); open("logsources");
    expect(await screen.findByText("Top EPS sources")).toBeInTheDocument();
    expect(screen.getByText("Problematic log sources")).toBeInTheDocument();
    for (const n of ["Pie", "Treemap", "EPS", "Bar", "Count"]) await userEvent.click(screen.getByRole("tab", { name: n }));
    for (const n of ["Critical", "High", "Medium", "All"]) await userEvent.click(screen.getByRole("tab", { name: n }));
    await userEvent.click(screen.getByRole("tab", { name: /WinCollect/ }));
    expect(await screen.findByText(/Version distribution/i)).toBeInTheDocument();
  });

  it("assessment navigation keeps every tab visible and wraps instead of scrolling", async () => {
    mockApi(); open("referencesets");
    const nav = await screen.findByTestId("assessment-nav");
    const links = within(nav).getAllByRole("link");
    for (const l of ["Dashboard", "Overview", "Deployment", "Notifications", "Offenses", "Log Sources", "Applications", "Reference Sets", "PSQL DB Stats", "Performance", "Infrastructure", "Host Health", "Licensing", "Health Score", "AI Assistant", "Report Builder"])
      expect(within(nav).getByRole("link", { name: l })).toBeInTheDocument();
    expect(links).toHaveLength(16);
    expect(nav.className).not.toMatch(/overflow-x-(auto|scroll)/);
    expect(nav.firstElementChild?.className).toMatch(/\bflex-wrap\b/);
    expect(nav.firstElementChild?.className).not.toMatch(/min-w-max/);
    expect(within(nav).getByRole("link", { name: "Reference Sets" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Applications" })).not.toHaveAttribute("aria-current");
  });

  it("reference sets: KPIs, consultant alert, correlation, top-risk table and expandable analysis", async () => {
    mockApi(); open("referencesets");
    expect(await screen.findByText("Over 500K (Critical)")).toBeInTheDocument();
    expect(screen.getByText("Large Sets Without TTL")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Consultant Attention Required: Threat_IP_List exceeds 1,000,000 entries.");
    expect(screen.getByTestId("refset-correlation")).toHaveTextContent("Several large reference sets were identified");
    const table = screen.getByRole("table", { name: "Top risk reference sets" });
    const rows = within(table).getAllByTestId("refset-row");
    expect(rows).toHaveLength(10);
    expect(rows[0]).toHaveTextContent("Threat_IP_List"); expect(rows[0]).toHaveTextContent("1,200,000"); expect(rows[0]).toHaveTextContent("No TTL"); expect(rows[0]).toHaveTextContent("Critical");
    expect(rows[1]).toHaveTextContent("IOC_File_Hashes"); expect(rows[1]).toHaveTextContent("90 days");
    expect(screen.queryByTestId("refset-detail")).toBeNull();
    await userEvent.click(rows[0]);
    const detail = screen.getByTestId("refset-detail");
    for (const t of ["Observation", "Risk", "TTL review", "Recommendation", "No TTL configured. Entries may continue growing indefinitely."]) expect(detail).toHaveTextContent(t);
    await userEvent.click(rows[1]);
    expect(screen.getAllByTestId("refset-detail")[1]).toHaveTextContent("TTL is configured (90 days)");
  });

  it("reference sets: empty state when the bundle has no reference_data", async () => {
    mockApi({ [`GET /api/assessments/${AID}/referencesets`]: { available: false, items: [] } }); open("referencesets");
    expect(await screen.findByText("No reference set data")).toBeInTheDocument();
  });

  it("psql db stats: overview KPIs, charts, findings and never-executed notice", async () => {
    mockApi(); open("dbstats");
    expect(await screen.findByRole("heading", { name: "PSQL DB Stats" })).toBeInTheDocument();
    for (const t of ["Total Tables", "Bloat Tables", "Top 15 Tables by Size", "Top 15 Bloated Tables (Bloat %)", "Database Growth Usage", "PSQL Database Analysis", "Suggested actions"])
      expect((await screen.findAllByText(t)).length).toBeGreaterThan(0);
    expect(screen.getByText(/The QRadar PostgreSQL database size is 8\.2 GB/)).toBeInTheDocument();
    expect(screen.getByText(/never runs VACUUM or REINDEX/)).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Suggested statements" })).getByText('VACUUM ANALYZE asset."user";')).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Recommendations" })).getAllByText("Critical").length).toBeGreaterThan(0);
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
  });

  it("psql db stats: table sizes search, sort, filter, pagination and CSV export", async () => {
    mockApi(); open("dbstats");
    await userEvent.click(await screen.findByRole("tab", { name: /Table Sizes/ }));
    const count = () => screen.getByTestId("table-sizes-count").textContent;
    expect(count()).toContain("60 tables"); expect(count()).toContain("page 1 of 3");
    expect(screen.getAllByTestId("table-sizes-row")).toHaveLength(25);
    expect(screen.getAllByTestId("table-sizes-row")[0]).toHaveTextContent("public_vulnftindex");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(count()).toContain("page 2 of 3");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    const th = screen.getByRole("columnheader", { name: /Table/ });
    await userEvent.click(within(th).getByRole("button")); await userEvent.click(within(th).getByRole("button"));
    expect(th).toHaveAttribute("aria-sort", "ascending");
    const names = screen.getAllByTestId("table-sizes-row").map((r) => r.querySelector("td")!.textContent!);
    expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
    await userEvent.type(screen.getByRole("textbox", { name: "Search Table sizes" }), "vulnftindex");
    expect(count()).toContain("3 tables"); expect(count()).toContain("page 1 of 1");
    await userEvent.clear(screen.getByRole("textbox", { name: "Search Table sizes" }));
    await userEvent.click(within(screen.getByRole("group", { name: "Filter" })).getByRole("button", { name: /Over 500 MB/ }));
    expect(count()).toContain("1 tables");
    const create = vi.fn(() => "blob:x"); const revoke = vi.fn(); let blob: Blob | undefined;
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: (b: Blob) => { blob = b; return create(); }, revokeObjectURL: revoke }));
    await userEvent.click(screen.getByRole("button", { name: /Export CSV/ }));
    expect(create).toHaveBeenCalled();
    const csv = await blob!.text();
    expect(csv.split("\n")[0]).toContain("Table"); expect(csv).toContain("public_vulnftindex"); expect(csv.trim().split("\n")).toHaveLength(2);
  });

  it("psql db stats: table bloat columns, colour-coded ratings, search, filter and sort", async () => {
    mockApi(); open("dbstats");
    await userEvent.click(await screen.findByRole("tab", { name: /Table Bloat/ }));
    const table = screen.getByRole("table", { name: "Table bloat" });
    for (const h of ["Live Tuples", "Dead Tuples", "Last Autovacuum", "Last Analyze"]) expect(within(table).getByRole("columnheader", { name: new RegExp(h) })).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: /Bloat/ })).toBeInTheDocument();
    const rows = screen.getAllByTestId("table-bloat-row");
    expect(rows).toHaveLength(25); expect(rows[0]).toHaveTextContent("%");
    const bloatPct = rows.map((r) => parseFloat(r.querySelectorAll("td")[3]!.textContent!)); expect(bloatPct).toEqual([...bloatPct].sort((a, b) => b - a));   // default sort: Bloat % descending
    await userEvent.click(within(screen.getByRole("group", { name: "Filter" })).getByRole("button", { name: /^Critical/ }));
    const crit = screen.getAllByTestId("table-bloat-row"); expect(crit).toHaveLength(1); expect(crit[0]).toHaveTextContent("user"); expect(crit[0]).toHaveTextContent("Critical");
    await userEvent.click(within(screen.getByRole("group", { name: "Filter" })).getByRole("button", { name: /^All/ }));
    expect(screen.getByTestId("table-bloat-count").textContent).toContain("page 1 of 2");
    await userEvent.click(within(screen.getByRole("group", { name: "Filter" })).getByRole("button", { name: /^High/ }));
    const high = screen.getAllByTestId("table-bloat-row"); expect(high).toHaveLength(1); expect(high[0]).toHaveTextContent("ipaddress");
    await userEvent.click(within(screen.getByRole("group", { name: "Filter" })).getByRole("button", { name: /^All/ }));
    await userEvent.type(screen.getByRole("textbox", { name: "Search Table bloat" }), "zzz_no_such_table");
    expect(await screen.findByText("No tables match.")).toBeInTheDocument();
  });

  it("psql db stats: autovacuum is reported as evidence, never as a delay, and matches the stored counts", async () => {
    const s = (fx.dbstats as unknown as { summary: { no_recent_autovacuum: number; vacuum_review: number } }).summary;
    mockApi(); open("dbstats");
    expect(await screen.findByText("Tables Without Recent Autovacuum")).toBeInTheDocument();
    expect(screen.getByText("Tables Requiring Vacuum Review")).toBeInTheDocument();
    expect(screen.queryByText(/delayed/i)).not.toBeInTheDocument();
    const ev = screen.getByTestId("autovacuum-evidence");
    expect(ev).toHaveTextContent(`${s.vacuum_review} requiring vacuum review`); expect(ev).toHaveTextContent(`${s.no_recent_autovacuum} without recent autovacuum`);
    await userEvent.click(within(ev).getByText(/Autovacuum evidence/));
    const t = within(ev).getByRole("table", { name: "Autovacuum evidence" });
    for (const h of ["Table", "Live Tuples (est.)", "Dead Tuples (est.)", "Est. Trigger", "Last Autovacuum", "Review Status", "Reason"]) expect(within(t).getByRole("columnheader", { name: new RegExp(h.replace(/[().]/g, "\\$&")) })).toBeInTheDocument();
    expect(ev).toHaveTextContent(/not confirmed maintenance failures/);
    expect(within(ev).getByTestId("autovacuum-evidence-table-count").textContent).toContain(`${s.no_recent_autovacuum} tables`);
    await userEvent.click(within(within(ev).getByRole("group", { name: "Filter" })).getByRole("button", { name: /^Vacuum review/ }));
    expect(within(ev).getAllByTestId("autovacuum-evidence-table-row")).toHaveLength(s.vacuum_review);
  });

  it("psql db stats: empty state when the bundle has no q_db_size exports", async () => {
    mockApi({ [`GET /api/assessments/${AID}/dbstats`]: { available: false, tables: [], bloat: [], findings: [] } }); open("dbstats");
    expect(await screen.findByText("No PostgreSQL statistics")).toBeInTheDocument();
  });

  it("applications list status, resource usage and findings", async () => {
    mockApi(); open("applications");
    expect(await screen.findByText("Installed Applications")).toBeInTheDocument();
    expect((fx.applications as { items: { name: string }[] }).items.length).toBeGreaterThan(0);
    const first = (fx.applications as { items: { name: string }[] }).items[0]!.name;
    expect(screen.getAllByText(first).length).toBeGreaterThan(0);
  });

  const realApps = () => {
    const real = [
      { name: "IBM QRadar Hub", app_id: "1053", version: "3.9.0", memory_mb: 600 },
      { name: "QRadar Log Source Management", app_id: "1051", version: "7.0.14", memory_mb: 100 },
      { name: "Threat Intelligence", app_id: "1401", version: "2.6.0", memory_mb: 800 },
      { name: "QRadar Pulse", app_id: "1052", version: "2.2.14", memory_mb: 350 },
      { name: "IBM QRadar Data Synchronization", app_id: "1000", version: "4.0.1", memory_mb: 200 },
    ];
    const base = fx.applications as unknown as { items: Record<string, unknown>[] } & Record<string, unknown>;
    const payload = { ...base, total: 5, items: real.map((r, i) => ({ ...base.items[0], id: `${r.app_id}-${i}`, ...r, memory: `${r.memory_mb} MB`, host: "v1-8392554", status: "running", health: "healthy", issues: [] })) };
    return { real, payload };
  };
  const names = () => screen.getAllByTestId("app-row").map((r) => within(r).getAllByRole("cell")[1]!.textContent);

  it("applications render as a table with App ID, Version, Status, Host, Memory and Health columns holding the parsed values", async () => {
    const { real, payload } = realApps();
    mockApi({ [`GET /api/assessments/${AID}/applications`]: payload });
    open("applications");
    const table = await screen.findByRole("table", { name: "Installed applications" });
    for (const h of ["Application", "App ID", "Version", "Status", "Host", "Memory", "Health"]) expect(within(table).getByRole("button", { name: `Sort by ${h}` })).toBeInTheDocument();
    expect(table.textContent).not.toMatch(/\bCPU\b|restart/i);
    const rows = screen.getAllByTestId("app-row");
    expect(rows).toHaveLength(5);
    for (const r of real) {
      const row = rows.find((x) => x.textContent!.includes(r.name))!;
      for (const v of [r.version, `${r.memory_mb} MB`, r.app_id, "v1-8392554", "Running", "Healthy"]) expect(row.textContent).toContain(v);
      expect(row.textContent).not.toMatch(/Not reported|\b0 MB\b/);
      expect(within(row).getByRole("progressbar")).toBeInTheDocument();                    // memory bar
    }
  });

  it("applications table sorts, searches and filters", async () => {
    const { payload } = realApps();
    (payload.items[1] as Record<string, unknown>).status = "error"; (payload.items[1] as Record<string, unknown>).health = "critical"; (payload.items[1] as Record<string, unknown>).issues = [{ code: "X", severity: "high", observation: "boom" }];
    mockApi({ [`GET /api/assessments/${AID}/applications`]: payload });
    open("applications");
    await screen.findByRole("table", { name: "Installed applications" });
    expect(names()[0]).toBe("QRadar Log Source Management");                                // default: unhealthy first
    await userEvent.click(screen.getByRole("button", { name: "Sort by Memory" }));          // memory defaults to largest first
    expect(names()[0]).toBe("Threat Intelligence");
    await userEvent.click(screen.getByRole("button", { name: "Sort by Memory" }));
    expect(names()[0]).toBe("QRadar Log Source Management");
    await userEvent.click(screen.getByRole("button", { name: "Sort by Version" }));
    expect(names()[0]).toBe("QRadar Pulse");                                                // 2.2.14 is the lowest version
    await userEvent.click(screen.getByRole("button", { name: "Sort by Version" }));
    expect(names()[0]).toBe("QRadar Log Source Management");                                // 7.0.14 is the highest
    await userEvent.click(screen.getByRole("button", { name: "Sort by Application" }));
    expect(names()[0]).toBe("IBM QRadar Data Synchronization");
    await userEvent.type(screen.getByLabelText("Search applications"), "pulse");
    expect(names()).toEqual(["QRadar Pulse"]);
    await userEvent.clear(screen.getByLabelText("Search applications")); await userEvent.type(screen.getByLabelText("Search applications"), "1401");
    expect(names()).toEqual(["Threat Intelligence"]);
    await userEvent.clear(screen.getByLabelText("Search applications"));
    await userEvent.click(screen.getByRole("button", { name: /^Error/ }));
    expect(names()).toEqual(["QRadar Log Source Management"]);
    await userEvent.click(screen.getByRole("button", { name: /^Running/ }));
    expect(names()).toHaveLength(4);
  });

  it("applications rows expand to details and density can be switched", async () => {
    const { payload } = realApps();
    mockApi({ [`GET /api/assessments/${AID}/applications`]: payload });
    open("applications");
    const table = await screen.findByRole("table", { name: "Installed applications" });
    expect(table).toHaveAttribute("data-density", "compact");                              // compact is the default
    expect(screen.queryByTestId("app-detail")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Expand Threat Intelligence" }));
    const d = within(screen.getByTestId("app-detail"));
    for (const k of ["Application ID", "Installed Date", "Task Status", "Host", "Memory", "Version"]) expect(d.getAllByText(k).length).toBeGreaterThan(0);
    expect(d.getByText("1401")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Collapse Threat Intelligence" }));
    expect(screen.queryByTestId("app-detail")).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Comfortable" }));
    expect(table).toHaveAttribute("data-density", "comfortable");
    expect(screen.getByText("Total Application Memory")).toBeInTheDocument();
    expect(screen.getByText("App Host Distribution")).toBeInTheDocument();
  });

  it("performance renders CPU, memory, disk, network, load and diagnostics views with AI assessment", async () => {
    mockApi(); open("performance");
    expect(await screen.findByText("CPU utilisation trend")).toBeInTheDocument();
    expect(screen.getByText("Performance AI assessment")).toBeInTheDocument();
    expect(screen.getByText("Top 10 CPU processes")).toBeInTheDocument();
    for (const t of ["Memory", "Disk", "Network", "Load & services", "Diagnostics", "CPU"]) await userEvent.click(screen.getByRole("tab", { name: t }));
    await userEvent.click(screen.getByRole("tab", { name: "All metrics" }));
    await userEvent.click(screen.getByRole("tab", { name: "Issues" }));
  });

  it("licensing shows EPS/FPM consumption, forecast and risk", async () => {
    mockApi(); open("licensing");
    expect(await screen.findByRole("heading", { name: /Licens/ })).toBeInTheDocument();
    expect(screen.getAllByText(/EPS/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/FPM/).length).toBeGreaterThan(0);
  });

  it("licensing host selector: every card belongs to the selected host, deleted hosts are not offered, a host without history shows N/A", async () => {
    const lic = JSON.parse(JSON.stringify(fx.licensing));
    const metric = (alloc: number | null) => ({ ...lic.licensing.eps, allocated: alloc, capacity: alloc, licensed: alloc, series: [], forecast: [], risk: alloc ? "low" : "unknown" });
    const host = (id: string, name: string, role: string, label: string, eps: number | null, fpm: number | null, risk: string, hist: boolean) => ({
      host_id: id, hostname: name, ip: `10.0.0.${id}`, role, role_label: label, serverhost_ids: [],
      allocation: { eps, fpm, status: eps != null ? "validated" : "not_available", source: null, pool_record_ids: [], calculated_at: null },
      entitlement: { eps, fpm, records: [], expiry: null, perpetual: true, types: ["Appliance"], status: "Deployed" },
      usage: { eps: { current: eps ? 10 : null, peak: eps ? 20 : null, current_pct: null, peak_pct: eps ? 2 : null }, fpm: { current: null, peak: null, current_pct: null, peak_pct: null }, basis: "" },
      eps: metric(eps), fpm: metric(fpm), eps_history: hist ? { available: true } : { available: false, reason: "No pipeline files of this host" },
      risk, coverage: { licence_data: "available", allocation: "validated", eps_history: hist ? "available" : "not_available" }, notes: [], license_status: "Deployed", license_type: "Appliance", expiry: null, perpetual: true });
    lic.licensing.hosts = { hosts: [host("53", "console-1", "Console", "Console", 1000, 25000, "low", false), host("63", "ep-1", "EP", "Event Processor", 7500, 0, "high", false)], default: "53", skipped: [],
      excluded_hosts: [{ host_id: "99", hostname: "deleted-host", reason: "Deleted" }], unresolved_hosts: [],
      deployment: { hosts: 2, hosts_with_allocation: 2, allocated_eps: 8500, allocated_fpm: 25000, worst_risk: "high", label: "Sum." }, policy: "Per host." };
    lic.eps_history = { available: false, views: [], default: null, notes: [], unavailable: "none", licensed: null };
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: lic }); open("licensing");
    const sel = await screen.findByRole("combobox", { name: "Managed host" }) as HTMLSelectElement;
    expect(sel.value).toBe("53");                                                                 // the Console is the default
    expect([...sel.options].map((o) => o.textContent)).toEqual(expect.arrayContaining([expect.stringContaining("console-1"), expect.stringContaining("ep-1")]));
    expect([...sel.options].some((o) => /deleted-host/.test(o.textContent ?? ""))).toBe(false);   // deleted hosts are never offered
    const cards = await screen.findByTestId("lic-host-cards");
    expect(within(cards).getByText("1,000")).toBeInTheDocument();
    await userEvent.selectOptions(sel, "63");
    expect(within(await screen.findByTestId("lic-host-cards")).getByText("7,500")).toBeInTheDocument();
    expect(within(screen.getByTestId("lic-host-cards")).queryByText("1,000")).not.toBeInTheDocument();   // nothing of the Console remains
    expect(screen.getAllByText(/EPS history: Not Available/).length).toBeGreaterThan(0);
  });

  it("licensing shows the calculation details and a confirmation banner when the FPM total is unconfirmed", async () => {
    const lic = JSON.parse(JSON.stringify(fx.licensing));
    const rc = (status: string, licensed: number, allocated: number, note: string) => ({ licensed, allocated, unallocated: licensed - allocated, lower_bound: null, status, note });
    lic.licensing.eps = { ...lic.licensing.eps, licensed: 1144215, allocated: 1107000, unallocated: 37215 };
    lic.licensing.fpm = { ...lic.licensing.fpm, licensed: 10470048, allocated: 1105048, unallocated: 9365000 };
    lic.licensing.calculation = {
      records_read: 205, records_counted: 176, records_excluded: 143, rule: "Deployed, unexpired current licence_key rows.", removed_serverhost_note: null, excluded: [],
      excluded_summary: { expired_or_undeployed_or_removed: 21, add_on_licences_without_eps_fpm: 8, history_rows_not_counted: 114 },
      console_licences: 2, non_console_licences: 174, role_unknown_licences: 0, managed_hosts_with_multiple_licences: 37, temporary_counted: 0,
      on_removed_serverhost: { records: 60, eps: 408040, fpm: 1380000 }, template_value_records: { records: 45, eps: 450000, fpm: 9000000, lower_bound_eps: 694215, lower_bound_fpm: 1470048 },
      eps: rc("consistent", 1144215, 1107000, "ok"), fpm: rc("unconfirmed", 10470048, 1105048, "Licensed FPM is 10,470,048, of which 9,000,000 comes from temporary-key defaults."),
    };
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: lic }); open("licensing");
    const banner = await screen.findByTestId("lic-validation");
    expect(banner).toHaveTextContent("temporary-key defaults");
    const calc = screen.getByTestId("lic-calc");
    expect(calc).toHaveTextContent("176 of 205 current records");
    expect(calc).toHaveTextContent("Total EPS entitlement (licences feeding the pool)1,144,215");
    expect(calc).toHaveTextContent("Verify in License Pool Management");
    expect(screen.getAllByText(/1,144,215/).length).toBeGreaterThan(1);       // table, KPI and calculation agree
    expect(screen.queryByText("919,215")).not.toBeInTheDocument();
  });

  it("licensing measures utilisation against the allocation and shows entitlement and the App Host licence separately", async () => {
    const lic = JSON.parse(JSON.stringify(fx.licensing));
    const rc = (lic_: number, alloc: number) => ({ licensed: lic_, allocated: alloc, unallocated: lic_ - alloc, lower_bound: null, status: "consistent", note: "ok" });
    const metric = (m: any, unit: string, cap: number, cur: number, peak: number) => ({ ...m, licensed: cap, allocated: cap, unallocated: 0, capacity: cap, capacity_basis: "Allocated from the licence pool", deployed_capacity: cap * 6, current: cur, average: cur, peak,
      consumption_pct: Math.round((cur / cap) * 10000) / 100, peak_pct: Math.round((peak / cap) * 10000) / 100, series: [], forecast: [], trend: null, days_to_limit: null, risk: "low", usage: { ...m.usage, status: "validated", meter: true, reason: null }, reconciliation: rc(cap, cap), unit });
    lic.licensing.eps = metric(lic.licensing.eps, "EPS", 1000, 160, 625);
    lic.licensing.fpm = metric(lic.licensing.fpm, "FPM", 25000, 10, 29);
    lic.licensing.calculation = {
      records_read: 2, records_counted: 1, records_excluded: 5, rule: "rule", removed_serverhost_note: null, excluded: [], excluded_summary: { expired_or_undeployed_or_removed: 2, app_host_licences_not_in_pool: 1, add_on_licences_without_eps_fpm: 0, history_rows_not_counted: 4 },
      console_licences: 1, non_console_licences: 0, role_unknown_licences: 0, managed_hosts_with_multiple_licences: 0, temporary_counted: 0, on_removed_serverhost: { records: 0, eps: 0, fpm: 0 },
      template_value_records: { records: 0, eps: 0, fpm: 0, lower_bound_eps: null, lower_bound_fpm: null }, deployed_capacity: { eps: 6000, fpm: 225000, records: 2 },
      app_host_records: { records: 1, eps: 5000, fpm: 200000, ids: ["202"] }, eps: rc(1000, 1000), fpm: rc(25000, 25000),
    };
    lic.licensing.licenses = [{ id: "202", source: "license_key", hostname: "v1-8392554", host_status: "Active", identity: "QRadar SIEM App Host 4000", category: null, kind: "App Host", console_event_limit: 5000, non_console_event_limit: 5000, event_limit: 5000, flow_limit: 200000, expiration: null, perpetual: true,
      status: "Deployed", current: true, notes: [], is_app_host: true, pool_contribution: { counted: false, reason: "App Host licence: no EPS/FPM is allocated" } }];
    lic.licensing.evidence = [{ metric: "EPS", component: "allocated", source_file: "DB_Dumps/license_pool_allocation.sql", source_table: "license_pool_allocation", record_id: "1", host: "deep", extracted: "allocated_eps_rate=1000", normalised: 1000, method: "pool allocation of this host", status: "validated" }];
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: lic }); open("licensing");
    const table = await screen.findByRole("table", { name: "Licence usage" });
    expect(table).toHaveTextContent("Allocated");
    expect(table).toHaveTextContent("Entitlement");
    const eps = within(table).getByText("EPS").closest("tr")!;
    expect(eps).toHaveTextContent("1,000");
    expect(eps).toHaveTextContent("16.0%");
    expect(within(table).getByText("FPM").closest("tr")).toHaveTextContent("25,000");
    expect(table).not.toHaveTextContent("6,000");                                    // the App Host licence never becomes the denominator
    expect(screen.getByTestId("lic-calc")).toHaveTextContent("App Host licence (not counted)");
    expect(screen.getByTestId("lic-calc")).toHaveTextContent("6,000 EPS / 225,000 FPM");
    expect(screen.getByTestId("lic-evidence")).toHaveTextContent("license_pool_allocation");
    expect(screen.getByText("App Host · not in pool")).toBeInTheDocument();
    expect(screen.getAllByText("Allocated EPS").length).toBeGreaterThan(0);
  });

  it("health score tab shows engine breakdown", async () => {
    mockApi(); open("health");
    expect(await screen.findByRole("heading", { name: /Health Score/ })).toBeInTheDocument();
    expect(screen.getAllByText(/Maturity/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Risk/i).length).toBeGreaterThan(0);
  });

  it("health score shows N/A and Not Assessed for a category without data, never 100", async () => {
    const h = JSON.parse(JSON.stringify(fx.health));
    h.scores.categories.wincollect = { ...h.scores.categories.wincollect, score: null, grade: "N/A", data_available: false, assessment_status: "NOT_ASSESSED", findings: { critical: 0, high: 0, medium: 0, low: 0 } };
    mockApi({ [`GET /api/assessments/${AID}/health`]: h }); open("health");
    expect(await screen.findByRole("heading", { name: /Health Score/ })).toBeInTheDocument();
    const row = (await screen.findAllByRole("row")).find((r) => r.textContent?.startsWith("WinCollect"))!;
    expect(row).toHaveTextContent("N/A");
    expect(row).toHaveTextContent("Not Assessed");
    expect(row).not.toHaveTextContent("100");
  });
});

describe("WinCollect coverage", () => {
  const wcPartial = {
    total: 0, managed: 0, standalone: 0, unmanaged: 0, disconnected: 0, error: 0, outdated: 0, connected: 0, latest_seen: null, versions: [], old_versions: [], communication_problems: [], config_issues: [], deployment_problems: [], agents: [],
    wincollect_log_sources: 2, wincollect_agents: 0, coverage: "partial", coverage_label: "Partial", coverage_reason: "WinCollect-related log sources were identified, but the collected logs do not contain an agent inventory with runtime status, so agent-level health could not be validated.",
    log_sources: [{ id: "10", name: "Declan-WinCollect11", role: "agent_management", role_label: "Agent Management log source", protocol: "Agent Management", dsm: "Universal DSM", status: "enabled", enabled: true, last_event: null, eps: 0, collector: "ec1", issue: null }],
  };

  it("partial coverage shows log sources and the reason, never agents or a health score", async () => {
    const ls = { ...JSON.parse(JSON.stringify(fx.logsources)), wincollect: wcPartial };
    mockApi({ [`GET /api/assessments/${AID}/logsources-analysis`]: ls }); open("logsources");
    await userEvent.click(await screen.findByRole("tab", { name: /WinCollect/ }));
    const banner = await screen.findByTestId("wc-coverage");
    expect(banner).toHaveTextContent("Partially Assessed");
    expect(banner).toHaveTextContent("Health score: N/A");
    expect(screen.getByText("WinCollect log sources")).toBeInTheDocument();
    expect(screen.getByText("Declan-WinCollect11")).toBeInTheDocument();
    expect(screen.queryByText("Agent inventory")).not.toBeInTheDocument();
    expect(screen.queryByText(/Healthy/)).not.toBeInTheDocument();
  });

  it("agent inventory supports search and status filtering", async () => {
    const agents = [
      { id: "2", name: "WIN-A", version: "7.3.1", mode: "managed", status: "connected", status_label: "Running", mode_label: "Managed", health: "Healthy", last_checkin: "2026-11-30T10:00:00Z", log_sources: 2, ip: null },
      { id: "3", name: "WIN-B", version: null, mode: "managed", status: "disconnected", status_label: "Stopped", mode_label: "Managed", health: "Critical", last_checkin: null, log_sources: 0, ip: null },
    ];
    const wc = { ...wcPartial, total: 2, connected: 1, disconnected: 1, coverage: "assessed", coverage_label: "Assessed", agents, versions: [{ version: "7.3.1", count: 1 }] };
    mockApi({ [`GET /api/assessments/${AID}/logsources-analysis`]: { ...JSON.parse(JSON.stringify(fx.logsources)), wincollect: wc } }); open("logsources");
    await userEvent.click(await screen.findByRole("tab", { name: /WinCollect/ }));
    expect(await screen.findByText("WIN-A")).toBeInTheDocument();
    expect(screen.getAllByText("Not Available").length).toBeGreaterThan(0);          // missing version / heartbeat are never shown as 0
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "disconnected");
    expect(screen.queryByText("WIN-A")).not.toBeInTheDocument();
    expect(screen.getByText("WIN-B")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "all");
    await userEvent.type(screen.getByLabelText("Search agents"), "win-a");
    expect(screen.queryByText("WIN-B")).not.toBeInTheDocument();
  });
});

describe("AI assistant", () => {
  it("sends questions, shows answers and supports suggestions and clearing", async () => {
    const msgs: unknown[] = [];
    const { calls } = mockApi({
      [`GET /api/assessments/${AID}/assistant`]: () => msgs,
      [`POST /api/assessments/${AID}/assistant`]: (_u: URL, init: RequestInit) => {
        const q = JSON.parse(String(init.body)).message as string;
        msgs.push({ role: "user", content: q }, { role: "assistant", content: "The score is low because of 6 critical findings.", meta: { intent: "why_score_low" } });
        return { answer: "x", intent: "why_score_low" };
      },
      [`DELETE /api/assessments/${AID}/assistant`]: () => { msgs.length = 0; return new Response(null, { status: 204 }); },
    });
    open("assistant");
    expect(await screen.findByText("Ask anything about this health check")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Why is health score low?" }));
    expect(await screen.findByText(/6 critical findings/)).toBeInTheDocument();
    await userEvent.type(screen.getByPlaceholderText(/Ask about findings/), "Show critical findings.{enter}");
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.path.endsWith("/assistant")).length).toBe(2));
    const clear = screen.queryByRole("button", { name: /clear/i });
    if (clear) { await userEvent.click(clear); await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true)); }
  });
});

describe("report builder", () => {
  it("validates, saves settings and generates exports", async () => {
    const { calls } = mockApi({
      [`PUT /api/assessments/${AID}/report-config`]: { ok: true },
      [`POST /api/assessments/${AID}/exports/pdf`]: { id: "E1", download: "/api/exports/E1/download", size: 10 },
    });
    const assign = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, assign } });
    open("report");
    const cust = await screen.findByLabelText("Customer name");
    await userEvent.clear(cust);
    await userEvent.type(cust, "Globex");
    const cb = screen.getAllByRole("checkbox")[1]!;
    await userEvent.click(cb);
    await userEvent.click(screen.getByRole("button", { name: /save report settings/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.path.endsWith("/report-config"))).toBe(true));
    const put = calls.find((c) => c.method === "PUT" && c.path.endsWith("/report-config"))!;
    expect(put.body).toMatchObject({ customer_name: "Globex" });
    await userEvent.click(screen.getByRole("button", { name: "Generate PDF report" }));
    await userEvent.click(await screen.findByRole("button", { name: "Generate Executive report" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(expect.stringContaining("/api/exports/E1/download?token=tok")));
  });

  it("PDF opens a report-type dialog with both cards; the chosen type is sent to the backend", async () => {
    const { calls } = mockApi({
      [`POST /api/assessments/${AID}/exports/pdf`]: { id: "E2", download: "/api/exports/E2/download", size: 10, report_type: "detailed" },
      [`GET /api/assessments/${AID}/exports`]: [{ id: "E7", format: "pdf", report_type: "executive", size: 2048, created_at: "2026-03-01T10:00:00Z", created_by: "x", download: "/api/exports/E7/download" }],
    });
    const assign = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, assign } });
    open("report");
    expect(await screen.findByTestId("export-type")).toHaveTextContent("executive");          // history shows the type
    await userEvent.click(await screen.findByRole("button", { name: "Generate PDF report" }));
    expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/exports/pdf"))).toBe(false);          // choosing comes first
    const dlg = await screen.findByTestId("report-type-dialog");
    expect(dlg).toHaveTextContent("Executive Health Check");
    expect(dlg).toHaveTextContent("Recommended");
    expect(dlg).toHaveTextContent("20–25 pages");
    expect(dlg).toHaveTextContent("Detailed Technical Health Check");
    expect(dlg).toHaveTextContent("No page limit");
    expect(dlg).toHaveTextContent("Remediation roadmap");
    expect(dlg).toHaveTextContent("Supporting evidence");
    expect(screen.getByRole("radio", { name: "Executive Health Check" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("radio", { name: "Detailed Technical Health Check" }));
    expect(screen.getByRole("radio", { name: "Detailed Technical Health Check" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("button", { name: "Generate Detailed report" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(expect.stringContaining("/api/exports/E2/download")));
    const post = calls.find((c) => c.method === "POST" && c.path.endsWith("/exports/pdf"))!;
    expect(post.body).toEqual({ report_type: "detailed", format: "pdf" });
  });

  it("Word and PowerPoint are generated directly with no report type", async () => {
    const { calls } = mockApi({ [`POST /api/assessments/${AID}/exports/docx`]: { id: "E3", download: "/api/exports/E3/download", size: 10 } });
    const assign = vi.fn();
    Object.defineProperty(window, "location", { configurable: true, value: { ...window.location, assign } });
    open("report");
    await userEvent.click(await screen.findByRole("button", { name: "Generate Word report" }));
    await waitFor(() => expect(assign).toHaveBeenCalled());
    expect(screen.queryByTestId("report-type-dialog")).not.toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST" && c.path.endsWith("/exports/docx"))!.body).toBeUndefined();
  });

  it("disables exporting for read-only users", async () => {
    signIn("read_only"); mockApi(); open("report");
    expect(await screen.findByText("Your role cannot generate exports.")).toBeInTheDocument();
  });
});
