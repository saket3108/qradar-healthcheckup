import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "@/components/ui/toast";
import { AID, json, mockApi, renderApp, signIn, signOut } from "@/test/harness";

const row = (id: string, format: string, ts: string) => ({ id, format, size: 1024, created_at: ts, created_by: "admin@example.com", download: `/api/exports/${id}/download` });
const ROWS = [row("E1", "pptx", "2026-11-09T07:28:00Z"), row("E2", "docx", "2026-11-09T07:27:00Z")];

/** Stateful list so a refetch after a delete returns what the server would. */
function server(opts: { failFor?: string[] } = {}) {
  let rows = [...ROWS];
  return mockApi({
    [`GET /api/assessments/${AID}/exports`]: () => rows,
    ...Object.fromEntries(ROWS.map((r) => [`DELETE /api/reports/exports/${r.id}`, () => {
      if (opts.failFor?.includes(r.id)) return json({ detail: "Could not remove the export file: Permission denied" }, 500);
      rows = rows.filter((x) => x.id !== r.id);
      return new Response(null, { status: 204 });
    }])),
  });
}
const open = () => renderApp(`/assessments/${AID}/report`);
const delButtons = () => screen.findAllByRole("button", { name: /^Delete (PPTX|DOCX|PDF) export/ });

beforeEach(() => { signIn("administrator"); toast.clear(); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("previous exports - delete", () => {
  it("shows Download and Delete on every row", async () => {
    server(); open();
    expect(await delButtons()).toHaveLength(2);
    expect(screen.getAllByText("Download")).toHaveLength(2);
  });

  it("asks for confirmation, then deletes, removes the row and toasts", async () => {
    const { calls } = server(); open();
    await userEvent.click((await delButtons())[0]!);
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText("Delete Export")).toBeInTheDocument();
    expect(within(dlg).getByText("Are you sure you want to permanently delete this exported file? This action cannot be undone.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);                    // nothing is deleted before confirming
    await userEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Export deleted successfully")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole("button", { name: /^Delete (PPTX|DOCX) export/ })).toHaveLength(1));
    expect(calls.filter((c) => c.method === "DELETE").map((c) => c.path)).toEqual(["/api/reports/exports/E1"]);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("Cancel closes the dialog without deleting", async () => {
    const { calls } = server(); open();
    await userEvent.click((await delButtons())[0]!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    expect(await delButtons()).toHaveLength(2);
  });

  it("keeps the row and shows an error toast when deletion fails", async () => {
    server({ failFor: ["E1"] }); open();
    await userEvent.click((await delButtons())[0]!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText(/Could not delete the export: .*Permission denied/)).toBeInTheDocument();
    expect(screen.queryByText("Export deleted successfully")).not.toBeInTheDocument();
    expect(await delButtons()).toHaveLength(2);                                      // entry is still listed
  });

  it("shows the empty state once the last export is deleted", async () => {
    server(); open();
    await userEvent.click((await delButtons())[0]!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.getAllByRole("button", { name: /^Delete (PPTX|DOCX) export/ })).toHaveLength(1));
    await userEvent.click((await delButtons())[0]!);
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("No previous exports available")).toBeInTheDocument();
  });

  it("bulk-deletes the selected exports", async () => {
    const { calls } = server(); open();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Select all exports" }));
    await userEvent.click(screen.getByRole("button", { name: /Delete selected \(2\)/ }));
    const dlg = await screen.findByRole("dialog");
    expect(within(dlg).getByText(/delete these 2 exported files/)).toBeInTheDocument();
    await userEvent.click(within(dlg).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("2 exports deleted successfully")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(2);
    expect(await screen.findByText("No previous exports available")).toBeInTheDocument();
  });

  it("hides Delete for roles that cannot export", async () => {
    signIn("read_only"); server(); open();
    await screen.findByText("Your role cannot generate exports.");
    expect(screen.queryByRole("button", { name: /^Delete (PPTX|DOCX) export/ })).not.toBeInTheDocument();
  });
});
