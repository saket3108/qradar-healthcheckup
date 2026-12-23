import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { OrbitalS, S_PATH } from "./OrbitalS";

const ring = () => screen.getByTestId("orbital-ring");
const mark = () => screen.getByTestId("orbital-s-mark");
const arc = () => screen.getByTestId("orbital-progress");
const offset = () => Number(arc().getAttribute("stroke-dashoffset"));

describe("OrbitalS", () => {
  it("idle: the S is drawn, the orbit rotates slowly, and no progress is shown", () => {
    render(<OrbitalS />);
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-state", "idle");
    expect(mark().querySelector("path")?.getAttribute("d")).toBe(S_PATH);
    expect(ring().className).toContain("animate-orbit");
    expect(ring().className).not.toContain("animate-orbitFast");
    expect(arc().getAttribute("class")).toContain("opacity-0");
    expect(offset()).toBe(100);
  });

  it("only the orbit ring is animated - never the S - in every state", () => {
    for (const state of ["idle", "uploading", "complete"] as const) {
      const { unmount } = render(<OrbitalS state={state} progress={0.5} />);
      expect(ring().className).toMatch(/animate-orbit/);
      for (const el of [mark(), ...Array.from(mark().querySelectorAll("*"))]) expect(el.getAttribute("class") ?? "").not.toMatch(/animate-|transition-|rotate/);
      expect(mark().getAttribute("style") ?? "").not.toMatch(/animation|transform/);
      unmount();
    }
  });

  it("every animated layer opts out under prefers-reduced-motion", () => {
    render(<OrbitalS />);
    const animated = Array.from(screen.getByTestId("orbital-s").querySelectorAll("[class*='animate-']"));
    expect(animated).toHaveLength(2);                                   // the orbit and the breathing glow, nothing else
    for (const el of animated) expect(el.className).toContain("motion-reduce:animate-none");
  });

  it("uploading: the arc is drawn from the supplied fraction, exactly", () => {
    const { rerender } = render(<OrbitalS state="uploading" progress={0.42} />);
    expect(screen.getByTestId("orbital-s")).toHaveAttribute("data-progress", "42");
    expect(offset()).toBeCloseTo(58, 5);
    expect(ring().className).toContain("animate-orbitFast");
    expect(arc().getAttribute("class")).toContain("opacity-100");
    rerender(<OrbitalS state="uploading" progress={0.9} />);
    expect(offset()).toBeCloseTo(10, 5);
  });

  it("clamps out-of-range and invalid progress instead of drawing nonsense", () => {
    const { rerender } = render(<OrbitalS state="uploading" progress={7} />);
    expect(offset()).toBe(0);
    rerender(<OrbitalS state="uploading" progress={-3} />);
    expect(offset()).toBe(100);
    rerender(<OrbitalS state="uploading" progress={Number.NaN} />);
    expect(offset()).toBe(100);
  });

  it("complete: full ring, stronger glow and a visible check", () => {
    const { rerender } = render(<OrbitalS state="uploading" progress={0.5} />);
    expect(screen.getByTestId("orbital-check").className).toContain("opacity-0");
    rerender(<OrbitalS state="complete" progress={0.5} />);
    expect(offset()).toBe(0);
    expect(screen.getByTestId("orbital-glow").className).toContain("scale-125");
    expect(screen.getByTestId("orbital-check").className).toContain("opacity-100");
  });

  it("is decorative for assistive technology and sizes itself from the prop", () => {
    render(<OrbitalS size={200} />);
    const el = screen.getByTestId("orbital-s");
    expect(el).toHaveAttribute("aria-hidden", "true");
    expect(el).toHaveStyle({ width: "200px", height: "200px" });
  });
});
