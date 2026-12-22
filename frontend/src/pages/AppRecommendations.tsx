import { Bot, ChevronDown, ExternalLink, Search } from "lucide-react";
import { Fragment, useMemo, useState } from "react";
import { EmptyState, KV, Kpi, RecoList, Section } from "@/components/common";
import { Badge } from "@/components/ui/badges";
import { Input } from "@/components/ui/primitives";
import { PRIORITY_TONE, RECO_FILTERS, STATUS_TONE, searchReco } from "@/lib/appReco";
import { cn } from "@/lib/utils";
import type { AppReco, AppRecoItem } from "@/types";

function Detail({ i }: { i: AppRecoItem }) {
  const verified = i.verification_status === "VERIFIED" && !!i.official_name;
  // the official-name field is filled only from the verified catalog record, never from the internal capability label
  const rows: [string, string][] = [
    ["Official Name", verified ? i.official_name! : "Not Verified"], ["Publisher", verified ? i.publisher ?? "Not Verified" : "Not Verified"], ["Classification", verified ? i.type : "Capability suggestion (not an installable application)"],
    ["Catalog Verification", verified ? "Verified" : "Not Verified"], ["Source", verified ? i.catalog_source ?? "IBM Application Exchange" : "No Application Exchange listing"],
    ["Installation Status", i.current_status], ["Detected Version", i.installed_version ?? (i.status === "Installation Status Unknown" ? "Unable to verify" : "Not installed")],
    ["Available Version", verified ? i.available_version ?? "Not available" : "Not Verified"], ["Supported QRadar", verified ? i.supported_qradar ?? "Not documented" : "Not Verified"],
    ["Priority", i.priority === "-" ? "Not applicable" : i.priority]];
  return (
    <div className="grid gap-4 lg:grid-cols-2" data-testid="reco-detail">
      <div className="space-y-3">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-lg border bg-muted/30 p-3 text-sm sm:grid-cols-3">
          {rows.map(([k, v]) => <div key={k} className="min-w-0"><dt className="label-caps">{k}</dt><dd className="break-words font-medium">{v}</dd></div>)}
        </dl>
        <KV label="Purpose">{i.technical_benefit}</KV>
        <KV label="Why Recommended / Relevant Finding">{i.why}</KV>
        <KV label="Compatibility Status">{i.compatibility.text}</KV>
        {verified && i.app_exchange_url && (
          <div className="pt-1">
            <a href={i.app_exchange_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 text-xs font-semibold text-primary hover:underline">
              View Official Listing on IBM Application Exchange <ExternalLink className="size-3.5" />
            </a>
          </div>
        )}
        {i.dependencies.length > 0 && <KV label="Dependencies"><ul className="text-sm">{i.dependencies.map((d) => <li key={d.name}>{d.name}: {d.state}</li>)}</ul></KV>}
        {i.prerequisites && i.prerequisites.length > 0 && <KV label="Prerequisites"><RecoList items={i.prerequisites} /></KV>}
      </div>
      <div className="space-y-3">
        <KV label="Recommended Action"><RecoList items={i.recommendation} /></KV>
        <KV label="Business Value">{i.business_benefit}</KV>
        <KV label="Evidence & Context"><ul className="list-disc space-y-0.5 pl-4 text-sm">{i.evidence.map((e, k) => <li key={k}>{e}</li>)}</ul></KV>
        <KV label="Authoritative Catalog Source">{i.ibm_reference}</KV>
        {i.technical_details && i.technical_details.length > 0 && (
          <details className="rounded-lg border bg-muted/20 px-3 py-2 text-sm" data-testid="reco-technical">
            <summary className="cursor-pointer text-xs font-semibold text-muted-foreground">Technical validation details</summary>
            <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">{i.technical_details.map((t, k) => <li key={k}>{t}</li>)}</ul>
          </details>
        )}
      </div>
    </div>
  );
}

export function AppRecommendations({ reco }: { reco: AppReco }) {
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const f = RECO_FILTERS.find((x) => x.key === filter) ?? RECO_FILTERS[0]!;
  const rows = useMemo(() => searchReco(reco.items.filter(f.match), q), [reco.items, f, q]);
  const toggle = (k: string) => setOpen((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const S = reco.summary;
  const inv = reco.content_inventory;
  return (
    <div className="space-y-4" data-testid="app-reco-section">
      <Section title="AI Application & Content Recommendations" actions={<Bot className="size-4 text-primary" />}
        description={`QRadar ${reco.qradar_version} · only missing, relevant and verified items are recommended; installed applications are never re-recommended`} bodyClassName="space-y-3 py-3">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          <Kpi label="Already Installed" value={S.already_installed} tone="ok" />
          <Kpi label="Installed - Needs Attention" value={S.needs_attention} tone={S.needs_attention ? "critical" : undefined} />
          <Kpi label="Recommended" value={S.recommended} />
          <Kpi label="Optional" value={S.optional} />
          <Kpi label="Compatibility Review Required" value={S.compatibility_review} tone={S.compatibility_review ? "medium" : undefined} />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-64"><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
            <Input aria-label="Search recommendations" placeholder="Search application, content, status…" className="pl-8" value={q} onChange={(e) => setQ(e.target.value)} /></div>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Recommendation filters">
            {RECO_FILTERS.map((x) => { const on = x.key === filter; return (
              <button key={x.key} type="button" aria-pressed={on} onClick={() => setFilter(x.key)}
                className={cn("rounded-full border px-3 py-0.5 text-xs font-medium transition-colors", on ? "border-primary bg-primary/10 text-foreground" : "text-muted-foreground hover:text-foreground")}>
                {x.label} <span className="tabular-nums opacity-70">{reco.items.filter(x.match).length}</span></button>); })}
          </div>
        </div>
        {rows.length === 0 ? <EmptyState title="No recommendations match" description="Try a different search term or filter." /> : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full min-w-[900px] text-sm" aria-label="Application and content recommendations">
              <thead className="bg-card"><tr className="border-b text-left [&>th]:px-3 [&>th]:py-2"><th className="w-8" aria-label="Expand" />
                {["Application / Content", "Type", "Installation Status", "Priority", "Business Benefit", "Recommendation"].map((h) => <th key={h} scope="col" className="label-caps">{h}</th>)}</tr></thead>
              <tbody>
                {rows.map((i) => { const isOpen = open.has(i.id); return (
                  <Fragment key={i.id}>
                    <tr data-testid="reco-row" className={cn("cursor-pointer border-b align-top hover:bg-accent/40 [&>td]:px-3 [&>td]:py-1.5", isOpen && "bg-accent/30")} onClick={() => toggle(i.id)}>
                      <td><button type="button" aria-expanded={isOpen} aria-label={`${isOpen ? "Collapse" : "Expand"} ${i.name}`} className="text-muted-foreground" onClick={(e) => { e.stopPropagation(); toggle(i.id); }}>
                        <ChevronDown className={cn("size-4 transition-transform", isOpen && "rotate-180")} /></button></td>
                      <td className="font-medium">
                        <div className="flex flex-col gap-0.5">
                          <span className="font-medium text-foreground">{i.name}</span>
                          <div className="flex flex-wrap items-center gap-1">
                            <span className="text-[11px] text-muted-foreground">{i.verification_status === "VERIFIED" ? i.publisher : "Not verified: capability suggestion"}</span>
                            {i.qualifiers.map((x) => <Badge key={x} tone="neutral" className="ml-1 text-[10px]">{x}</Badge>)}
                          </div>
                        </div>
                      </td>
                      <td><Badge tone={i.type.includes("Extension") ? "medium" : i.type.includes("Capability") ? "neutral" : "ok"}>{i.type}</Badge></td>
                      <td><Badge tone={STATUS_TONE[i.status]} dot>{i.status}</Badge></td>
                      <td>{i.priority === "-" ? <span className="text-xs text-muted-foreground">-</span> : <Badge tone={PRIORITY_TONE[i.priority] ?? "neutral"}>{i.priority}</Badge>}</td>
                      <td className="max-w-[240px] text-xs">{i.business_benefit}</td>
                      <td className="max-w-[300px] text-xs">{i.recommendation[0]}</td>
                    </tr>
                    {isOpen && <tr className="border-b bg-muted/20"><td /><td colSpan={6} className="px-4 py-4"><Detail i={i} /></td></tr>}
                  </Fragment>); })}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Rollout plan" description="Order adjusted for what is already installed" bodyClassName="space-y-2 py-3">
          {reco.plan.map((p) => (
            <div key={p.phase} className="rounded-lg border p-2.5 text-sm">
              <div className="font-semibold">{p.phase === 0 ? "Stabilise existing applications" : `Phase ${p.phase}: ${p.name}`}</div>
              <div className="text-xs text-muted-foreground">{p.items.length ? p.items.map((x) => `${x.name} (${x.action.toLowerCase()})`).join(", ") : "Nothing to install"}{p.note ? ` · ${p.note}` : ""}</div>
            </div>))}
        </Section>
        <Section title="Content extension inventory" description="Handled separately from App Framework applications" bodyClassName="space-y-2 py-3" data-testid="content-inventory">
          {!inv.available ? <p className="text-sm text-sev-medium">{inv.status}</p> : (
            <>
              <p className="text-sm text-muted-foreground">{inv.installed_count} installed · {inv.removed_count} previously removed</p>
              {inv.failed.length > 0 && <p className="text-xs text-sev-medium">Failed installs: {inv.failed.map((x) => `${x.name} ${x.version}${x.on ? ` (${x.on.slice(0, 10)})` : ""}`).join("; ")}</p>}
              <ul className="max-h-40 space-y-0.5 overflow-y-auto text-xs">{inv.installed.map((x) => <li key={`${x.name}-${x.version}`} className="flex justify-between gap-2"><span className="truncate" title={x.name}>{x.name}</span><span className="font-mono text-muted-foreground">{x.version}</span></li>)}</ul>
            </>)}
        </Section>
      </div>
      <p className="text-xs text-muted-foreground">{reco.privacy}</p>
    </div>
  );
}
