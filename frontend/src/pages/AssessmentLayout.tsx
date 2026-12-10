import { motion } from "framer-motion";
import { Activity, AppWindow, ArrowLeft, Bell, Bot, FileText, Gauge, Layers, LayoutDashboard, Network, ScrollText, Cpu, BadgeCheck, Server, HeartPulse, ShieldAlert, Database, HardDrive } from "lucide-react";
import { Link, NavLink, Outlet, useParams } from "react-router-dom";
import { StatusBadge } from "@/components/ui/badges";
import { ErrorState, LoadingGrid } from "@/components/common";
import { AnalysisScreen } from "@/components/analysis/AnalysisScreen";
import { Celebration } from "@/components/analysis/Celebration";
import { liveStats } from "@/lib/analysis";
import { useAssessment } from "@/lib/queries";
import { cn, fmtDate } from "@/lib/utils";
import { useAppSelector } from "@/store/hooks";
import { can } from "@/store/auth";
import { DiagnosticsPanel } from "@/components/DiagnosticsPanel";
import type { Assessment } from "@/types";
import { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";

export const TABS = [
  { to: "", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "overview", label: "Overview", icon: Layers },
  { to: "deployment", label: "Deployment", icon: Network },
  { to: "notifications", label: "Notifications", icon: Bell },
  { to: "offenses", label: "Offenses", icon: ShieldAlert },
  { to: "logsources", label: "Log Sources", icon: ScrollText },
  { to: "applications", label: "Applications", icon: AppWindow },
  { to: "referencesets", label: "Reference Sets", icon: Database },
  { to: "dbstats", label: "PSQL DB Stats", icon: HardDrive },
  { to: "performance", label: "Performance", icon: Cpu },
  { to: "sizing", label: "Infrastructure", icon: Server },
  { to: "hosts", label: "Host Health", icon: HeartPulse },
  { to: "licensing", label: "Licensing", icon: BadgeCheck },
  { to: "health", label: "Health Score", icon: Gauge },
  { to: "assistant", label: "AI Assistant", icon: Bot },
  { to: "report", label: "Report Builder", icon: FileText },
] as const;

interface Ctx { id: string; assessment: Assessment; canEdit: boolean; canExport: boolean }
const AssessmentCtx = createContext<Ctx | null>(null);
export function useAssessmentCtx(): Ctx {
  const c = useContext(AssessmentCtx);
  if (!c) throw new Error("useAssessmentCtx must be used inside AssessmentLayout");
  return c;
}

export default function AssessmentLayout() {
  const { id = "" } = useParams();
  const user = useAppSelector((s) => s.auth.user);
  const q = useAssessment(id);
  const isReady = q.data?.status === "completed" || q.data?.status === "partial";
  const sawRunning = useRef(false);                         // was this assessment observed mid-analysis in this session?
  const [celebrate, setCelebrate] = useState(false);
  const stages = q.data?.stages;
  const stats = useMemo(() => liveStats(stages), [stages]);
  useEffect(() => { sawRunning.current = false; setCelebrate(false); }, [id]);
  useEffect(() => {
    if (!q.data) return;
    if (q.data.status === "queued" || q.data.status === "processing") sawRunning.current = true;
    else if (isReady && sawRunning.current) { sawRunning.current = false; setCelebrate(true); }
  }, [q.data, isReady]);
  if (q.isLoading) return <LoadingGrid />;
  if (q.error || !q.data) return <div className="space-y-3"><Link to="/" className="text-sm text-primary">← Back to assessments</Link><ErrorState error={q.error ?? "Assessment not found"} retry={() => void q.refetch()} /></div>;
  const a = q.data;
  const ready = a.status === "completed" || a.status === "partial";

  return (
    <AssessmentCtx.Provider value={{ id, assessment: a, canEdit: can(user?.role, "edit"), canExport: can(user?.role, "export") }}>
      <div>
        <Link to="/" className="mb-3 inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"><ArrowLeft className="size-3.5" />All assessments</Link>
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold tracking-tight">{a.customer_name || a.name}</h1>
          <StatusBadge status={a.status} />
          <span className="text-xs text-muted-foreground">{a.qradar_version ? `QRadar ${a.qradar_version} · ` : ""}{a.source_filename} · {fmtDate(a.created_at)}{a.consultant_name ? ` · ${a.consultant_name}` : ""}</span>
        </div>
        {a.status === "unsupported" ? <DiagnosticsPanel id={id} /> : !ready ? <AnalysisScreen a={a} /> : (
          <>
            {celebrate && <Celebration stats={stats} onDismiss={() => setCelebrate(false)} />}
            {a.status === "partial" && <div role="status" className="mb-4 flex items-center gap-2 rounded-md border border-sev-medium/40 bg-sev-medium/10 px-3 py-2 text-sm"><Activity className="size-4 text-sev-medium" />Some analysis stages could not complete (missing or unreadable data). Available results are shown; you can resume to retry.</div>}
            <nav aria-label="Assessment sections" data-testid="assessment-nav" className="z-30 -mx-4 mb-6 border-b bg-background/80 px-4 py-2 backdrop-blur-md lg:-mx-6 lg:px-6 [@media(min-height:860px)]:sticky [@media(min-height:860px)]:top-14">
              <div className="flex flex-wrap gap-x-1.5 gap-y-1">
                {TABS.map((t) => (
                  <NavLink key={t.to} to={t.to} end={"end" in t ? t.end : false}
                    className={({ isActive }) => cn("relative flex items-center gap-1.5 whitespace-nowrap rounded-md border border-transparent px-3 py-2 text-sm text-muted-foreground transition-all duration-150 hover:bg-muted/60 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/60",
                      isActive && "border-primary/40 bg-primary/10 font-medium text-foreground shadow-[0_0_0_1px_hsl(var(--primary)/0.15),0_0_14px_hsl(var(--primary)/0.22)] hover:bg-primary/15")}>
                    {({ isActive }) => (<>
                      <t.icon className={cn("size-4 shrink-0", isActive && "text-primary")} />{t.label}
                      {isActive && <motion.span layoutId="tab-underline" className="absolute inset-x-2.5 -bottom-px h-0.5 rounded-full bg-primary" />}
                    </>)}
                  </NavLink>
                ))}
              </div>
            </nav>
            <motion.div key="content" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}><Outlet /></motion.div>
          </>
        )}
      </div>
    </AssessmentCtx.Provider>
  );
}
