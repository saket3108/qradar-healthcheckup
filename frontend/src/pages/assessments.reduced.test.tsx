import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fx, mockApi, renderApp, signIn, signOut } from "@/test/harness";
import { OPEN_DELAY_MS } from "@/pages/Assessments";

// The user asks the OS for reduced motion. Installed before anything renders (framer-motion reads it on first use).
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (q: string) => ({ matches: q.includes("prefers-reduced-motion"), media: q, addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn() }),
});

beforeEach(() => signIn("administrator"));
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); signOut(); });

describe("reduced motion", () => {
  it("every decorative animation on the landing page opts out via motion-reduce", async () => {
    mockApi(); renderApp("/");
    const card = await screen.findByTestId("upload-card");
    const animated = Array.from(card.querySelectorAll("[class*='animate-']"));
    expect(animated.length).toBeGreaterThan(0);
    for (const el of animated) expect(el.className).toContain("motion-reduce:animate-none");
  });

  it("skips the completion pause: the processing screen opens straight away", async () => {
    const spy = vi.spyOn(window, "setTimeout");
    mockApi({ "POST /api/uploads": { upload_id: "U1", chunk_size: 1048576 }, "PUT /api/uploads/U1": { received: 1 }, "POST /api/uploads/U1/complete": { upload_id: "U1", sha256: "h" }, "POST /api/assessments": { ...fx.assessment } });
    renderApp("/");
    fireEvent.change(await screen.findByTestId("file-input"), { target: { files: [new File(["x"], "g.tar")] } });
    await userEvent.click(await screen.findByRole("button", { name: /^upload & analyse$/i }));
    expect(await screen.findByText("Executive Health Dashboard")).toBeInTheDocument();
    expect(spy.mock.calls.filter((c) => c[1] === OPEN_DELAY_MS)).toHaveLength(0);
    expect(spy.mock.calls.some((c) => c[1] === 0)).toBe(true);
  });
});
