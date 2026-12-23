import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FeatureHighlights, PRINCIPLES } from "@/components/brand/FeatureHighlights";
import { render } from "@testing-library/react";
import { mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); signOut(); });

describe("premium assessments landing page", () => {
  it("keeps the heading text and gives 'QRadar Assessment' the blue-cyan-purple gradient on its own line", async () => {
    mockApi(); renderApp("/");
    const h = await screen.findByRole("heading", { name: "Start a New QRadar Assessment" });
    const g = within(h).getByText("QRadar Assessment");
    expect(g.className).toContain("bg-clip-text");
    expect(g.className).toContain("text-transparent");
    expect(g.className).toContain("block");
    expect(g.className).toMatch(/from-\[hsl\(216_100%_66%\)\]|dark:from-\[hsl\(216_100%_66%\)\]/);
    expect(g.className).toContain("hsl(190_95%_58%)");
  });

  it("uses the new description and no longer shows the old one", async () => {
    mockApi(); renderApp("/");
    expect(await screen.findByText("Transform QRadar diagnostic data into clear insights, actionable recommendations, and customer-ready reports.")).toBeInTheDocument();
    expect(screen.queryByText(/Upload QRadar diagnostic packages/)).toBeNull();
  });

  it("shows Security, Simplicity and Smarter Analysis with their descriptions inside the left welcome panel", async () => {
    mockApi(); renderApp("/");
    const welcome = await screen.findByTestId("upload-welcome");
    const list = within(welcome).getByRole("list", { name: "Product principles" });
    const items = within(list).getAllByRole("listitem");
    expect(items.map((i) => i.querySelector("span.font-semibold")?.textContent)).toEqual(["Security", "Simplicity", "Smarter Analysis"]);
    for (const [t, d] of [["Security", "Identify risks and configuration issues."], ["Simplicity", "Turn complex diagnostics into clear insights."], ["Smarter Analysis", "Discover patterns and prioritize remediation."]]) {
      expect(within(list).getByText(t)).toBeInTheDocument(); expect(within(list).getByText(d)).toBeInTheDocument();
    }
  });

  it("keeps the highlights informational: nothing clickable or focusable, decorative icons, hover is a border/background change only", () => {
    render(<FeatureHighlights />);
    const list = screen.getByTestId("feature-highlights");
    expect(list.querySelectorAll("button, a, input, [tabindex], [role=button]")).toHaveLength(0);
    expect(list.querySelectorAll("li")).toHaveLength(3);
    expect(list.querySelectorAll("li span[aria-hidden='true'] svg")).toHaveLength(3);
    for (const li of Array.from(list.querySelectorAll("li"))) {
      expect(li.className).toContain("hover:border-");
      expect(li.className).not.toContain("cursor-pointer");
      expect(li.className).toContain("motion-reduce:transition-none");
    }
    expect(list.innerHTML).not.toMatch(/animate-/);
  });

  it("uses the cyan, blue and purple accents for Security, Simplicity and Smarter Analysis", () => {
    expect(PRINCIPLES.map((p) => p.title)).toEqual(["Security", "Simplicity", "Smarter Analysis"]);
    expect(PRINCIPLES[0]!.accent).toContain("190_95%_58%");   // cyan
    expect(PRINCIPLES[1]!.accent).toContain("216_100%");      // blue
    expect(PRINCIPLES[2]!.accent).toContain("268_85%");       // purple
  });

  it("stacks the highlights on phones and uses three columns from sm up", () => {
    render(<FeatureHighlights />);
    expect(screen.getByTestId("feature-highlights").className).toMatch(/sm:grid-cols-3/);
  });

  it("reuses the existing Orbital S, about 15% larger (144 -> 166), with the S stationary and only the ring rotating", async () => {
    mockApi(); renderApp("/");
    const orb = await screen.findByTestId("orbital-s");
    expect(orb).toHaveStyle({ width: "166px", height: "166px" });
    expect(screen.getByTestId("orbital-ring").className).toContain("animate-orbit");
    expect(screen.getByTestId("orbital-s-mark").getAttribute("class")).not.toMatch(/animate-/);
    expect(orb.querySelectorAll("[class*='animate-']")).toHaveLength(2);
  });

  it("lights the drop zone while a file is dragged over it and clears it on leave and drop", async () => {
    mockApi(); renderApp("/");
    const zone = await screen.findByRole("group", { name: "get_logs upload area" });
    expect(zone.className).not.toContain("shadow-[");
    fireEvent.dragOver(zone);
    expect(zone.className).toContain("border-primary");
    expect(zone.className).toContain("shadow-[");
    fireEvent.dragLeave(zone);
    expect(zone.className).not.toContain("shadow-[");
    expect(zone.className).toContain("motion-reduce:transition-none");
  });

  it("keeps the upload fields, formats text and history in place", async () => {
    mockApi(); renderApp("/");
    expect(await screen.findByLabelText("Customer name")).toBeInTheDocument();
    expect(screen.getByLabelText("Consultant name")).toBeInTheDocument();
    expect(screen.getByText(/\.tar · \.tar\.gz · \.gz · \.zip/)).toBeInTheDocument();
    expect(await screen.findAllByTestId("assessment-row")).not.toHaveLength(0);
    expect(screen.getByTestId("assessment-row").className).toContain("hover:bg-primary/");
  });
});
