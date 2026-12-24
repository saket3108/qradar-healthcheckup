import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => { signIn("administrator"); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });
const open = () => renderApp(`/assessments/${AID}/report`);

describe("Report Builder: Legal Notes and Disclaimer", () => {
  it("shows the template, version and an 'approval required' status without claiming approval", async () => {
    mockApi(); open();
    const h = await screen.findByText("Legal Disclaimer Template");
    expect(h).toBeInTheDocument();
    expect(screen.getByText("IBM Legal Notes and Disclaimer")).toBeInTheDocument();
    expect(screen.getByTestId("legal-approval")).toHaveTextContent("Approval required");
    expect(screen.getByRole("note")).toHaveTextContent(/IBM Legal approval is required/);
    expect(screen.getByRole("checkbox", { name: "Include Legal Disclaimer" })).toBeChecked();
  });

  it("previews the disclaimer text before the report is generated", async () => {
    mockApi(); open();
    fireEvent.click(await screen.findByRole("button", { name: "Preview Disclaimer" }));
    const p = within(await screen.findByTestId("legal-preview"));
    expect(p.getByText("Legal notes and disclaimer")).toBeInTheDocument();
    for (const t of fx.reportconfig.legal.paragraphs) expect(p.getByText(t)).toBeInTheDocument();
    expect(p.queryByText(/approval is required|Template 0\.1-reference/)).not.toBeInTheDocument();
  });

  it("saves the include toggle", async () => {
    const { calls } = mockApi({ [`PUT /api/assessments/${AID}/report-config`]: { ok: true } });
    open();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Include Legal Disclaimer" }));
    await userEvent.click(screen.getByRole("button", { name: /save report settings/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")!.body).toMatchObject({ include_legal: false });
  });
});
