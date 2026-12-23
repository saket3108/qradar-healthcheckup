import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi, renderApp, signOut } from "@/test/harness";

// The user asks the OS for reduced motion. Installed before anything renders.
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (q: string) => ({ matches: q.includes("prefers-reduced-motion"), media: q, addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn() }),
});

beforeEach(() => signOut());
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

describe("login page with reduced motion", () => {
  it("every decorative animation opts out via motion-reduce and the form is still usable", () => {
    mockApi(); renderApp("/login");
    const animated = Array.from(screen.getByTestId("login-card").querySelectorAll("[class*='animate-']"));
    expect(animated.length).toBeGreaterThan(0);
    for (const el of animated) expect(el.getAttribute("class")).toContain("motion-reduce:animate-none");
    expect(screen.getByRole("button", { name: "Sign In" })).toBeEnabled();
    expect(screen.getByLabelText("Email")).toBeVisible();
  });
});
