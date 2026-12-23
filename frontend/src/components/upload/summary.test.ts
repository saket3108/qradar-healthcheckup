import { describe, expect, it } from "vitest";
import { summarize, type UploadItemView } from "./summary";

const MB = 1024 * 1024;
const item = (name: string, size: number, o: Partial<UploadItemView> = {}): UploadItemView => ({ name, size, state: "ready", ...o });
const sending = (name: string, size: number, loaded: number, speed = 10 * MB, phase: "uploading" | "finalising" | "done" = "uploading"): UploadItemView =>
  item(name, size, { state: "uploading", attempted: true, progress: { loaded, total: size, speed, phase } });

describe("summarize", () => {
  it("is idle when nothing has started", () => {
    const s = summarize([item("a.tar", 5 * MB), item("b.zip", 5 * MB)]);
    expect(s).toMatchObject({ status: "idle", loaded: 0, total: 0, fraction: 0, current: null, inFlight: 0, completed: 0, failed: 0, files: 2 });
  });

  it("is idle for an empty queue", () => {
    expect(summarize([])).toMatchObject({ status: "idle", fraction: 0 });
  });

  it("is 'preparing' until the first byte count arrives", () => {
    const s = summarize([item("a.tar", 5 * MB, { state: "uploading", attempted: true })]);
    expect(s.status).toBe("preparing");
    expect(s.loaded).toBe(0);
    expect(s.current).toBe("a.tar");
  });

  it("reports transferred bytes, fraction and speed straight from the upload telemetry", () => {
    const s = summarize([sending("a.tar", 10 * MB, 4 * MB, 25 * MB)]);
    expect(s).toMatchObject({ status: "uploading", loaded: 4 * MB, total: 10 * MB, speed: 25 * MB, inFlight: 1 });
    expect(s.fraction).toBeCloseTo(0.4, 10);
  });

  it("sums bytes and speeds over files in flight and ignores files that have not started", () => {
    const s = summarize([sending("a.tar", 10 * MB, 5 * MB, 8 * MB), sending("b.zip", 30 * MB, 15 * MB, 12 * MB), item("c.gz", 100 * MB)]);
    expect(s).toMatchObject({ loaded: 20 * MB, total: 40 * MB, speed: 20 * MB, inFlight: 2, files: 3, current: "a.tar" });
    expect(s.fraction).toBeCloseTo(0.5, 10);
  });

  it("never reports more than the file size", () => {
    expect(summarize([sending("a.tar", 10 * MB, 99 * MB)]).loaded).toBe(10 * MB);
  });

  it("is 'verifying' while the server checks the finished upload, with no speed claimed", () => {
    const s = summarize([sending("a.tar", 10 * MB, 10 * MB, 0, "finalising")]);
    expect(s).toMatchObject({ status: "verifying", fraction: 1, speed: 0 });
  });

  it("is 'starting' while the assessment is being created, then 'complete'", () => {
    expect(summarize([item("a.tar", 10 * MB, { state: "analysing" })])).toMatchObject({ status: "starting", fraction: 1, loaded: 10 * MB });
    expect(summarize([item("a.tar", 10 * MB, { state: "done" })])).toMatchObject({ status: "complete", completed: 1, inFlight: 0 });
  });

  it("counts completed, in-progress and failed files; rejected files are not 'failed'", () => {
    const s = summarize([
      item("done.tar", 1 * MB, { state: "done" }),
      sending("busy.tar", 4 * MB, 1 * MB),
      item("bad.tar", 2 * MB, { state: "error", attempted: true }),
      item("notes.txt", 1, { state: "error" }),                       // unsupported type: rejected before any upload
    ]);
    expect(s).toMatchObject({ completed: 1, inFlight: 1, failed: 1, files: 4 });
  });

  it("an errored file does not distort the overall bytes", () => {
    const s = summarize([sending("a.tar", 10 * MB, 5 * MB), item("b.tar", 50 * MB, { state: "error", attempted: true, progress: { loaded: 40 * MB, total: 50 * MB, speed: 1, phase: "uploading" } })]);
    expect(s).toMatchObject({ loaded: 5 * MB, total: 10 * MB });
  });
});
