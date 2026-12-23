import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PulseCore } from "@/components/brand/PulseCore";
import { AID, json, mkUser, mockApi, renderApp, signIn, signOut } from "@/test/harness";

beforeEach(() => signOut());
afterEach(() => { vi.unstubAllGlobals(); signOut(); });

const user = (role: "administrator" | "consultant") => ({ access_token: "T", user: mkUser(role) });

describe("login page content", () => {
  it("shows the product name, tagline, welcome copy and the three capabilities", () => {
    mockApi(); renderApp("/login");
    expect(screen.getByRole("heading", { level: 1, name: "Welcome Back" })).toBeInTheDocument();
    expect(screen.getByText("Sign in to access your assessments.")).toBeInTheDocument();
    expect(screen.getByText("QRadar Health Checkup")).toBeInTheDocument();
    expect(screen.getByText("Intelligent insights. Confident decisions.")).toBeInTheDocument();
    const caps = within(screen.getByTestId("login-capabilities"));
    for (const [t, d] of [["Analyze", "Deployment, performance, and health."], ["Discover", "Identify risks and operational issues."], ["Report", "Customer-ready technical and executive reports."]]) {
      expect(caps.getByText(t)).toBeInTheDocument(); expect(caps.getByText(d)).toBeInTheDocument();
    }
  });

  it("keeps exactly Email and Password fields, a labelled form, a Sign In button and no password toggle", () => {
    mockApi(); renderApp("/login");
    expect(screen.getByRole("form", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveAttribute("type", "email");
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Sign In" })).toBeEnabled();
  });

  it("does not animate the login card and uses the glass surface", () => {
    mockApi(); renderApp("/login");
    const card = screen.getByTestId("login-card");
    expect(card.getAttribute("style") ?? "").not.toMatch(/opacity|transform/);
    expect(card.className).toContain("ai-glass");
  });

  it("is responsive: stacked by default, two columns from md, brand then form then capabilities", () => {
    mockApi(); renderApp("/login");
    const card = screen.getByTestId("login-card");
    expect(card.className).toMatch(/md:grid-cols-\[/);
    const order = Array.from(card.children).map((c) => c.getAttribute("data-testid") ?? c.tagName.toLowerCase());
    expect(order.filter((o) => o !== "div")).toEqual(["login-brand", "form", "login-capabilities"]);
  });
});

describe("login behaviour", () => {
  it("links each field to its validation error with aria-describedby", async () => {
    mockApi(); renderApp("/login");
    await userEvent.click(screen.getByRole("button", { name: "Sign In" }));
    const email = screen.getByLabelText("Email"), pw = screen.getByLabelText("Password");
    expect(await screen.findByText("Email is required")).toHaveAttribute("id", email.getAttribute("aria-describedby"));
    expect(screen.getByText("Password is required")).toHaveAttribute("id", pw.getAttribute("aria-describedby"));
    expect(email).toHaveAttribute("aria-invalid", "true");
  });

  it("shows invalid credentials, links the error to the password field and allows another attempt", async () => {
    mockApi({ "POST /api/auth/login": () => json({ detail: "Invalid credentials" }, 401) });
    renderApp("/login");
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "wrongwrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign In" }));
    const alert = await screen.findByText("Invalid credentials");
    expect(alert).toHaveAttribute("role", "alert");
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-describedby", alert.id);
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign In" })).toBeEnabled());
    expect(screen.getByRole("heading", { name: "Welcome Back" })).toBeInTheDocument();
  });

  it("prevents duplicate submissions: two quick clicks send one request and the button is disabled while signing in", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => { release = r; });
    const { calls } = mockApi({ "POST /api/auth/login": async () => { await gate; return user("administrator"); } });
    renderApp("/login");
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "goodgood");
    const btn = screen.getByRole("button", { name: "Sign In" });
    fireEvent.click(btn); fireEvent.click(btn);
    await waitFor(() => expect(btn).toBeDisabled());
    release();
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/api/auth/login")).toHaveLength(1);
  });

  it("sends the credentials unchanged and lands on the Assessments page", async () => {
    const { calls } = mockApi({ "POST /api/auth/login": () => user("administrator") });
    renderApp("/login");
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "goodgood");
    await userEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/auth/login")?.body).toEqual({ email: "a@b.co", password: "goodgood" });
  });

  it("signs an administrator in from a protected route and shows the Admin link", async () => {
    mockApi({ "POST /api/auth/login": () => user("administrator") });
    renderApp("/admin");
    expect(await screen.findByRole("heading", { name: "Welcome Back" })).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "goodgood");
    await userEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /admin/i })).toBeInTheDocument();
  });

  it("gives a consultant no Admin link", async () => {
    mockApi({ "POST /api/auth/login": () => user("consultant") });
    renderApp("/login");
    await userEvent.type(screen.getByLabelText("Email"), "c@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "goodgood");
    await userEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /admin/i })).toBeNull();
  });

  it("an expired session (401 on a data call) returns to the login page", async () => {
    signIn("administrator");
    mockApi({ "GET /api/assessments": () => json({ detail: "Token expired" }, 401) });
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Welcome Back" })).toBeInTheDocument();
  });

  it("redirects a signed-in user away from the login page", async () => {
    signIn("administrator"); mockApi(); renderApp("/login");
    expect(await screen.findByRole("heading", { name: "Assessments" })).toBeInTheDocument();
    expect(AID).toBeTruthy();
  });
});

describe("Security Pulse identity", () => {
  it("is decorative, has no letters (no Q, S or QS mark) and only text-free graphics", () => {
    const { container } = render(<PulseCore className="size-40" />);
    const core = screen.getByTestId("pulse-core");
    expect(core).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelectorAll("text, tspan, img, image")).toHaveLength(0);
    expect(core.textContent).toBe("");
  });

  it("has a stationary core, one rotating ring, a breathing glow and six nodes with two waveforms", () => {
    render(<PulseCore />);
    const core = screen.getByTestId("pulse-core");
    expect(screen.getByTestId("pulse-core-orb").getAttribute("class")).not.toMatch(/animate-/);
    expect(screen.getByTestId("pulse-ring").className).toContain("animate-orbit");
    expect(screen.getByTestId("pulse-glow").querySelector(".animate-breathe")).not.toBeNull();
    expect(screen.getAllByTestId("pulse-node-halo")).toHaveLength(6);
    expect(screen.getAllByTestId("pulse-wave")).toHaveLength(2);
    // only the ring may rotate
    const rotating = Array.from(core.querySelectorAll("[class*='animate-orbit']"));
    expect(rotating).toHaveLength(1);
  });

  it("every animated element opts out under prefers-reduced-motion", () => {
    render(<PulseCore />);
    const animated = Array.from(screen.getByTestId("pulse-core").querySelectorAll("[class*='animate-']"));
    expect(animated.length).toBeGreaterThan(0);
    for (const el of animated) expect(el.getAttribute("class")).toContain("motion-reduce:animate-none");
  });

  it("is slightly smaller than the previous emblem on desktop (160-176 px) and compact on mobile", () => {
    mockApi(); renderApp("/login");
    const cls = screen.getByTestId("pulse-core").className;
    expect(cls).toContain("size-16");
    expect(cls).toContain("md:size-40"); // 160 px
    expect(cls).toContain("lg:size-44"); // 176 px
  });

  it("decorative login visuals never take focus and the whole page tabs email -> password -> Sign In", async () => {
    mockApi(); renderApp("/login");
    await userEvent.tab(); expect(screen.getByLabelText("Email")).toHaveFocus();
    await userEvent.tab(); expect(screen.getByLabelText("Password")).toHaveFocus();
    await userEvent.tab(); expect(screen.getByRole("button", { name: "Sign In" })).toHaveFocus();
  });
});
