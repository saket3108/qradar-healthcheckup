import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AID, fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => { signIn("administrator"); mockApi({}); });
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("Licensing - Overall Average EPS and EPS history", () => {
  it("shows the Overall Average EPS card with its observation period, next to Current and Peak EPS", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    const card = await screen.findByTestId("overall-average-eps");
    expect(within(card).getByText("Overall Average EPS")).toBeInTheDocument();
    expect(card).toHaveTextContent("125 EPS");
    expect(card).toHaveTextContent("Observation period: December 1");
    expect(card).toHaveTextContent("All available historical EPS samples");
    for (const l of ["Licensed EPS", "Current EPS", "Peak EPS", "Current utilization", "Peak utilization"]) expect(screen.getAllByText(new RegExp(`^${l}$`, "i")).length).toBeGreaterThan(0);
    expect(card).not.toHaveTextContent("60-Second");
  });

  it("draws the EPS Utilization vs License Threshold chart and enables only the periods the data supports", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByText("EPS Utilization vs License Threshold")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "All Available History", selected: true })).toBeInTheDocument();
    for (const l of ["Last 24 Hours", "Last 3 Days", "Last 7 Days", "Last 30 Days"]) expect(screen.getByRole("tab", { name: l })).toBeInTheDocument();
    expect(screen.getByTestId("eps-period-note")).toHaveTextContent("covers only 6 minutes");
  });

  it("does not change the Overall Average EPS or the selected period when an unsupported period is clicked", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    const card = await screen.findByTestId("overall-average-eps");
    fireEvent.click(screen.getByRole("tab", { name: "Last 7 Days" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "All Available History", selected: true })).toBeInTheDocument());
    expect(card).toHaveTextContent("125 EPS");
  });

  it("shows the AI assessment that matches the numbers (Scenario A: no purchase)", async () => {
    renderApp(`/assessments/${AID}/licensing`);
    const a = await screen.findByTestId("eps-assessment");
    expect(a).toHaveTextContent("Scenario A");
    expect(a).toHaveTextContent("do not indicate an immediate requirement for additional EPS entitlement");
    expect(a).not.toHaveTextContent(/critical license shortage/i);
    expect(a).toHaveTextContent("destination queue problem, not an EPS licence limit");
    expect(a).toHaveTextContent("does not prove it was the entitlement");
  });

  it("says Not Available when the bundle holds no historical EPS", async () => {
    mockApi({ [`GET /api/assessments/${AID}/licensing`]: { licensing: fx.licensing.licensing, eps_history: { available: false, views: [], default: null, notes: [], unavailable: "No usable historical EPS samples were found.", licensed: null } } });
    renderApp(`/assessments/${AID}/licensing`);
    expect(await screen.findByTestId("eps-history-unavailable")).toHaveTextContent("Overall Average EPS: Not Available");
    expect(screen.queryByTestId("overall-average-eps")).toBeNull();
  });
});
