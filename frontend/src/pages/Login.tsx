import { zodResolver } from "@hookform/resolvers/zod";
import { Activity, FileText, Loader2, Lock, Mail, Search } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { z } from "zod";
import { NetworkBackdrop } from "@/components/brand/NetworkBackdrop";
import { PulseCore } from "@/components/brand/PulseCore";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/primitives";
import { post } from "@/lib/api";
import { errMsg } from "@/lib/utils";
import { useAppDispatch, useAppSelector } from "@/store/hooks";
import { loggedIn } from "@/store/auth";
import type { User } from "@/types";

export const loginSchema = z.object({
  email: z.string().min(1, "Email is required").email("Enter a valid email address"),
  password: z.string().min(1, "Password is required"),
});
type Form = z.infer<typeof loginSchema>;

export const CAPABILITIES = [
  { icon: Activity, title: "Analyze", text: "Deployment, performance, and health." },
  { icon: Search, title: "Discover", text: "Identify risks and operational issues." },
  { icon: FileText, title: "Report", text: "Customer-ready technical and executive reports." },
];

export default function Login() {
  const dispatch = useAppDispatch();
  const nav = useNavigate();
  const loc = useLocation();
  const token = useAppSelector((s) => s.auth.token);
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<Form>({ resolver: zodResolver(loginSchema) });

  if (token) return <Navigate to="/" replace />;

  const onSubmit = handleSubmit(async (v) => {
    setError(null);
    try {
      const r = await post<{ access_token: string; user: User }>("/api/auth/login", v);
      dispatch(loggedIn({ token: r.access_token, user: r.user }));
      nav((loc.state as { from?: string } | null)?.from ?? "/", { replace: true });
    } catch (e) { setError(errMsg(e)); }
  });

  return (
    <div className="relative grid min-h-screen place-items-center overflow-hidden dark:bg-[radial-gradient(1100px_600px_at_50%_-10%,hsl(222_60%_14%),hsl(var(--background))_70%)] px-4 py-8">
      <div className="aurora bg-grid absolute inset-0" aria-hidden />
      <NetworkBackdrop />
      <main data-testid="login-card" className="ai-glass ai-border relative grid w-full max-w-5xl overflow-hidden rounded-2xl md:grid-cols-[1.05fr_1fr] md:grid-rows-[auto_1fr]">
        {/* decorative left surface, behind the brand and capability cells */}
        <div aria-hidden className="pointer-events-none hidden bg-gradient-to-br from-primary/25 via-[hsl(268_85%_68%/.08)] to-sev-info/15 md:col-start-1 md:row-span-2 md:row-start-1 md:block" />

        <section data-testid="login-brand" className="relative flex items-center gap-4 px-6 pb-2 pt-6 md:col-start-1 md:row-start-1 md:flex-col md:items-start md:gap-6 md:p-10 md:pb-4">
          <PulseCore className="size-16 md:size-40 lg:size-44" />
          <div>
            <p className="text-gradient text-xl font-semibold tracking-tight md:text-3xl">QRadar Health Checkup</p>
            <p className="mt-1 text-sm text-muted-foreground md:mt-2 md:text-base">Intelligent insights. Confident decisions.</p>
          </div>
        </section>

        <form onSubmit={onSubmit} noValidate className="relative space-y-5 p-6 md:col-start-2 md:row-span-2 md:row-start-1 md:flex md:flex-col md:justify-center md:space-y-5 md:p-12" aria-label="Sign in">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Welcome Back</h1>
            <p className="mt-1 text-sm text-muted-foreground">Sign in to access your assessments.</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="email" className="text-foreground">Email</Label>
            <div className="relative"><Mail aria-hidden className="absolute left-3 top-2.5 size-4 text-muted-foreground" />
              <Input id="email" type="email" autoComplete="username" className="pl-9" placeholder="you@company.com" aria-invalid={!!errors.email}
                aria-describedby={errors.email ? "email-error" : undefined} {...register("email")} /></div>
            {errors.email && <p id="email-error" role="alert" className="text-xs text-sev-critical">{errors.email.message}</p>}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="password" className="text-foreground">Password</Label>
            <div className="relative"><Lock aria-hidden className="absolute left-3 top-2.5 size-4 text-muted-foreground" />
              <Input id="password" type="password" autoComplete="current-password" className="pl-9" placeholder="••••••••••••" aria-invalid={!!errors.password}
                aria-describedby={errors.password ? "password-error" : error ? "login-error" : undefined} {...register("password")} /></div>
            {errors.password && <p id="password-error" role="alert" className="text-xs text-sev-critical">{errors.password.message}</p>}
          </div>
          {error && <div id="login-error" role="alert" className="rounded-md border border-sev-critical/40 bg-sev-critical/10 px-3 py-2 text-sm text-sev-critical">{error}</div>}
          <Button type="submit" size="lg" disabled={isSubmitting}
            className="w-full bg-gradient-to-r from-primary to-[hsl(var(--info))] transition hover:brightness-110 hover:shadow-[0_8px_24px_-8px_hsl(var(--primary)/.7)]">
            {isSubmitting && <Loader2 className="animate-spin motion-reduce:animate-none" />}Sign In
          </Button>
        </form>

        <section data-testid="login-capabilities" aria-label="Capabilities" className="relative px-6 pb-6 pt-2 md:col-start-1 md:row-start-2 md:p-10 md:pt-4">
          <ul className="space-y-3 md:space-y-4">
            {CAPABILITIES.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex items-start gap-3">
                <span aria-hidden className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-lg bg-primary/15 text-primary ring-1 ring-primary/30"><Icon className="size-4" /></span>
                <div><p className="text-sm font-semibold">{title}</p><p className="text-sm text-muted-foreground">{text}</p></div>
              </li>
            ))}
          </ul>
        </section>
      </main>
    </div>
  );
}
