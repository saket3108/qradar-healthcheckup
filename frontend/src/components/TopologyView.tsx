/** Technical Topology View: three panels (deployment validation | interactive topology | selected host / relationship) over the normalized
 *  graph served by GET /deployment/topology.  Nothing is drawn that deployment.xml (or the HA engine) does not state.  Both side panels collapse
 *  to leave the room to the diagram. */
import { select, zoom, zoomIdentity, zoomTransform, type ZoomBehavior } from "d3";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, Crosshair, Download, HelpCircle, Info, Maximize2, Minimize2, RotateCcw, Search, X, XCircle, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { buildExportSvg, downloadPng, downloadSvg, MARKER, Scene, THEME } from "@/components/TopologyCanvas";
import { Badge } from "@/components/ui/badges";
import { Button } from "@/components/ui/button";
import { useDeploymentTopology } from "@/lib/queries";
import { branchHosts, buildView, DEFAULT_RELS, defaultCollapsed, defaultFilters, edgesOfHost, highlightFor, ISSUE_RANK, laneOf, REL_ORDER, REL_STYLE, revealHost, ROLE_COLOR, UNRESOLVED_STYLE, type TopoFilters, type View } from "@/lib/topologyGraph";
import { cn } from "@/lib/utils";
import type { IssueCategory, RelKey, TgEdge, TgIssue, TgNode, TopologyGraph } from "@/types";

const CAT_TITLE: Record<IssueCategory, string> = { confirmed_problem: "Confirmed configuration problems", unresolved: "Unresolved relationships", insufficient_data: "Insufficient data", valid_independent: "Valid independent components" };
const CAT_TONE: Record<IssueCategory, string> = { confirmed_problem: "critical", unresolved: "medium", insufficient_data: "neutral", valid_independent: "ok" };
const CAT_HELP: Record<IssueCategory, string> = {
  confirmed_problem: "deployment.xml contradicts itself or the managed host data.",
  unresolved: "A relationship or host cannot be resolved from the data in the bundle. Not necessarily a fault.",
  insufficient_data: "The bundle does not contain enough evidence to decide.",
  valid_independent: "No relationship is expected for this component.",
};

function Dash({ rel, unresolved }: { rel?: RelKey; unresolved?: boolean }) {
  const s = rel ? REL_STYLE[rel] : null;
  const color = unresolved ? UNRESOLVED_STYLE.color : s?.color ?? "#fff";
  return <svg width="38" height="10" aria-hidden className="shrink-0"><line x1="1" y1="5" x2="37" y2="5" stroke={color} strokeWidth={s?.width ?? 2.2} strokeDasharray={unresolved ? UNRESOLVED_STYLE.dash : s?.dash || undefined} strokeLinecap="round" /></svg>;
}
const CatIcon = ({ c }: { c: IssueCategory }) => c === "confirmed_problem" ? <XCircle className="size-4 text-sev-critical" /> : c === "unresolved" ? <AlertTriangle className="size-4 text-sev-medium" /> : c === "insufficient_data" ? <HelpCircle className="size-4 text-muted-foreground" /> : <CheckCircle2 className="size-4 text-sev-ok" />;

function Row({ k, children }: { k: string; children: ReactNode }) {
  return <div className="flex justify-between gap-3 border-b py-1.5 text-sm last:border-0"><span className="shrink-0 text-muted-foreground">{k}</span><span className="min-w-0 break-words text-right font-medium">{children}</span></div>;
}
const linkBtn = "rounded text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/* ------------------------------------------------------------------------------------------------ left: validation */
function ValidationPanel({ g, names, onIssue, expanded, onToggle }: { g: TopologyGraph; names: Map<string, string>; onIssue: (i: TgIssue) => void; expanded: boolean; onToggle: () => void }) {
  const [open, setOpen] = useState<Record<string, boolean>>({ confirmed_problem: true, unresolved: true });
  const s = g.summary, c = g.validation.counts;
  const stat = (label: string, value: ReactNode, tone?: string) => <div className="rounded-md border bg-card/60 p-2"><div className="label-caps">{label}</div><div className={cn("text-lg font-semibold tabular-nums", tone)}>{value}</div></div>;
  const ha = s.ha;
  const status = <Badge tone={g.validation.status === "OK" ? "ok" : g.validation.status === "REVIEW" ? "medium" : "critical"}>{g.validation.status === "OK" ? "No open findings" : g.validation.status === "REVIEW" ? "Needs review" : "Problems found"}</Badge>;
  const toggle = <Button variant="ghost" size="icon" className="size-7 shrink-0" onClick={onToggle} aria-expanded={expanded} aria-label={expanded ? "Collapse validation details" : "Expand validation details"}>{expanded ? <ChevronLeft /> : <ChevronRight />}</Button>;
  if (!expanded) {
    const row = (label: string, value: ReactNode, tone?: string) => <div className="flex items-center justify-between gap-2 rounded-md border bg-card/60 px-2 py-1.5 text-xs"><span className="text-muted-foreground">{label}</span><span className={cn("font-semibold tabular-nums", tone)}>{value}</span></div>;
    return (
      <aside className="space-y-2" aria-label="Deployment validation" data-testid="validation-panel">
        <div className="flex items-center justify-between gap-1"><h3 className="text-sm font-semibold">Deployment validation</h3>{toggle}</div>
        <div className="space-y-1.5" data-testid="validation-summary">
          {row("Active Hosts", s.active_hosts)}
          {row("Unresolved Relationships", s.unresolved_relationships, s.unresolved_relationships ? "text-sev-medium" : undefined)}
          {row("HA Pairs", ha.configured ? ha.pairs : ha.conclusion === "unknown" ? "?" : 0)}
          <div className="flex items-center justify-between gap-2 rounded-md border bg-card/60 px-2 py-1.5 text-xs"><span className="text-muted-foreground">Validation Status</span>{status}</div>
        </div>
      </aside>
    );
  }
  return (
    <aside className="space-y-3" aria-label="Deployment validation" data-testid="validation-panel">
      <div className="flex items-center justify-between gap-1"><h3 className="text-sm font-semibold">Deployment validation</h3><div className="flex items-center gap-1">{status}{toggle}</div></div>
      <div className="rounded-md border bg-card/60 p-2 text-xs" data-testid="validation-config">
        <div className="label-caps mb-1">Deployment configuration</div>
        {s.deployment_configuration.file ? <>
          <div className="break-all font-mono text-[11px]" title={s.deployment_configuration.file}>{s.deployment_configuration.file}</div>
          <div className="mt-1 text-muted-foreground">{s.deployment_configuration.valid_xml === false ? "Invalid XML · " : ""}{s.deployment_configuration.hosts} hosts · {s.deployment_configuration.components} components · {s.deployment_configuration.connections} connections · {s.deployment_configuration.tunnels} SSH tunnels</div>
        </> : <div className="text-sev-medium">deployment.xml was not found in the bundle.</div>}
        {g.sources.notes.map((n) => <div key={n} className="mt-1 flex gap-1 text-muted-foreground"><Info className="mt-0.5 size-3 shrink-0" />{n}</div>)}
      </div>
      <div className="grid grid-cols-2 gap-2" data-testid="validation-stats">
        {stat("Total hosts", s.total_hosts)}
        {stat("Active hosts", s.active_hosts)}
        {stat("Unlinked hosts", s.unlinked_hosts, s.unlinked_hosts ? "text-sev-medium" : undefined)}
        {stat("Unresolved relationships", s.unresolved_relationships, s.unresolved_relationships ? "text-sev-medium" : undefined)}
      </div>
      <div className="rounded-md border bg-card/60 p-2 text-sm" data-testid="validation-ha">
        <div className="label-caps">HA configuration</div>
        <div className="font-medium">{ha.configured ? `${ha.pairs} HA pair${ha.pairs === 1 ? "" : "s"} · ${ha.protected_hosts} protected host${ha.protected_hosts === 1 ? "" : "s"}` : ha.conclusion === "unknown" ? "Could not be determined" : "Not configured"}</div>
      </div>
      <div className="space-y-1.5">
        {(Object.keys(CAT_TITLE) as IssueCategory[]).map((cat) => {
          const items = g.validation.issues.filter((i) => i.category === cat);
          return (
            <div key={cat} className="rounded-md border bg-card/40">
              <button className="flex w-full items-center gap-2 p-2 text-left text-sm" aria-expanded={!!open[cat]} onClick={() => setOpen((o) => ({ ...o, [cat]: !o[cat] }))} data-testid={`issues-${cat}`}>
                <CatIcon c={cat} /><span className="flex-1 font-medium">{CAT_TITLE[cat]}</span><Badge tone={c[cat] ? CAT_TONE[cat] : "neutral"}>{c[cat]}</Badge>
                <ChevronDown className={cn("size-4 text-muted-foreground transition-transform", open[cat] && "rotate-180")} />
              </button>
              {open[cat] && <div className="border-t px-2 pb-2">
                <p className="py-1.5 text-[11px] text-muted-foreground">{CAT_HELP[cat]}</p>
                {items.length === 0 && <p className="pb-1 text-xs text-muted-foreground">None.</p>}
                <ul className="space-y-1">{items.map((i) => (
                  <li key={i.id}>
                    <button className="w-full rounded-md border border-transparent p-1.5 text-left hover:border-border hover:bg-accent/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={() => onIssue(i)} data-testid={`issue-${i.code}`}>
                      <div className="flex items-center gap-1.5 text-xs font-semibold">{i.title}{i.count > 1 && <span className="text-muted-foreground">×{i.count}</span>}</div>
                      <div className="text-[11px] leading-snug text-muted-foreground">{i.detail}</div>
                      {i.hosts.length > 0 && <div className="mt-0.5 truncate text-[11px] text-primary">{i.hosts.slice(0, 3).map((h) => names.get(h) ?? h).join(", ")}{i.hosts.length > 3 ? ` +${i.hosts.length - 3}` : ""}</div>}
                    </button>
                  </li>))}</ul>
              </div>}
            </div>
          );
        })}
      </div>
    </aside>
  );
}

/* ------------------------------------------------------------------------------------------------ right: details */
function HostDetails({ g, n, names, onSelect, onEdge, onClose }: { g: TopologyGraph; n: TgNode; names: Map<string, string>; onSelect: (id: string) => void; onEdge: (id: string) => void; onClose: () => void }) {
  const edges = edgesOfHost(g, n.id);
  const issues = g.validation.issues.filter((i) => n.issues.includes(i.id));
  const host = (id: string) => <button key={id} className={linkBtn} onClick={() => onSelect(id)}>{names.get(id) ?? id}</button>;
  const list = (ids: string[]) => ids.length ? ids.map((id, i) => <span key={id}>{i > 0 && ", "}{host(id)}</span>) : "—";
  const ha = n.ha;
  return (
    <div className="space-y-3" role="region" aria-label={`Details for ${n.hostname}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0"><div className="truncate text-base font-semibold" title={n.hostname}>{n.hostname}</div>
          <div className="mt-1 flex flex-wrap gap-1.5"><span className="rounded px-1.5 py-0.5 text-[11px] font-bold text-white" style={{ background: ROLE_COLOR[n.role] ?? ROLE_COLOR.Unknown }}>{n.type}</span>
            <Badge tone={n.status === "active" ? "ok" : n.status === "historical" ? "neutral" : "medium"}>{n.status === "active" ? "Active" : n.status === "historical" ? "Historical" : "Unresolved"}</Badge></div></div>
        <Button variant="ghost" size="icon" className="size-7" aria-label="Close details" onClick={onClose}><X /></Button>
      </div>
      <div>
        <Row k="Hostname">{n.hostname}</Row>
        {n.ip && <Row k="IP address"><span className="font-mono">{n.ip}</span></Row>}
        {n.appliance_ips.length > 0 && <Row k="Appliance addresses"><span className="font-mono">{n.appliance_ips.join(", ")}</span></Row>}
        <Row k="Host type">{n.type}</Row>
        {n.version && <Row k="QRadar version">{n.version}</Row>}
        <Row k="Host ID">{n.id}{n.host_id ? ` (appliance ${n.host_id})` : ""}</Row>
        {n.components.length > 0 && <Row k="Components">{n.components.join(", ")}</Row>}
        {n.status_raw && <Row k="Managed host status">{n.status_raw}</Row>}
        {n.role_sources.length > 0 && <Row k="Type detected from">{n.role_sources.join(", ")}</Row>}
        <Row k="Upstream (parent)">{list(n.upstream)}</Row>
        <Row k="Downstream (children)">{n.downstream.length > 8 ? <span>{n.downstream.length} hosts</span> : list(n.downstream)}</Row>
      </div>
      {n.status_reason && <div className="rounded-md border border-sev-medium/40 bg-sev-medium/10 p-2 text-xs"><span className="font-semibold">{n.status === "historical" ? "Historical host. " : "Unresolved host. "}</span>{n.status_reason}.</div>}
      {n.unavailable_parents.length > 0 && <div className="rounded-md border bg-muted/40 p-2 text-xs">Its parent {list(n.unavailable_parents)} is not an active host, so this host's upstream path cannot be confirmed. This does not make the host itself faulty.</div>}
      <div data-testid="details-ha">
        <div className="label-caps mb-1">High availability</div>
        {!ha ? <p className="text-sm text-muted-foreground">No HA pair is declared for this host.</p> : (
          <div>
            <Row k="Mode">{ha.mode === "host_pair" ? "Host pair" : "Appliance pair (inside this managed host)"}</Row>
            {ha.partner && <Row k="HA partner">{host(ha.partner)}{ha.role ? ` (this host is ${ha.role})` : ""}</Row>}
            {ha.primary_appliance && <Row k="Primary appliance">{ha.primary_appliance.hostname ?? ha.primary_appliance.id}{ha.primary_appliance.ip ? ` · ${ha.primary_appliance.ip}` : ""}</Row>}
            {ha.secondary_appliance && <Row k="Secondary appliance">{ha.secondary_appliance.hostname ?? ha.secondary_appliance.id}{ha.secondary_appliance.ip ? ` · ${ha.secondary_appliance.ip}` : ""}</Row>}
            {ha.status && <Row k="HA status">{ha.status}</Row>}
            {ha.sync && <Row k="Sync">{ha.sync}</Row>}
            {ha.vip && <Row k="Virtual IP">{ha.vip}</Row>}
            {ha.basis.length > 0 && <p className="mt-1 text-[11px] text-muted-foreground">Evidence: {ha.basis.join("; ")}</p>}
          </div>)}
      </div>
      <div data-testid="details-relationships">
        <div className="label-caps mb-1">Relationships ({edges.length})</div>
        {edges.length === 0 ? <p className="text-sm text-muted-foreground">deployment.xml declares no relationship that resolves to this host.</p> : (
          <ul className="max-h-56 space-y-1 overflow-auto pr-1">{edges.map((e) => {
            const other = e.source === n.id ? e.target : e.source;
            return <li key={e.id}><button className="flex w-full items-center gap-2 rounded-md p-1 text-left text-xs hover:bg-accent/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" onClick={() => onEdge(e.id)}>
              <Dash rel={e.relationship} unresolved={e.validation.status !== "validated"} /><span className="min-w-0 flex-1 truncate"><span className="font-medium">{REL_STYLE[e.relationship].label}</span> · {e.source === n.id ? "to" : "from"} {names.get(other) ?? other}</span>
              {e.validation.status !== "validated" && <Badge tone="medium" className="!py-0">{e.validation.status}</Badge>}</button></li>;
          })}</ul>)}
      </div>
      {n.unresolved_refs.length > 0 && (
        <div data-testid="details-unresolved"><div className="label-caps mb-1 text-sev-medium">Unresolved references ({n.unresolved_refs.length})</div>
          <ul className="max-h-40 space-y-1 overflow-auto pr-1 text-xs text-muted-foreground">{n.unresolved_refs.slice(0, 25).map((u, i) => <li key={i}><span className="font-medium text-foreground">{u.kind ?? "reference"}</span>{u.other_component ? ` → ${u.other_component}` : ""}: {u.reason}</li>)}
            {n.unresolved_refs.length > 25 && <li>… and {n.unresolved_refs.length - 25} more</li>}</ul></div>)}
      {issues.length > 0 && <div><div className="label-caps mb-1">Validation</div><ul className="space-y-1">{issues.map((i) => <li key={i.id} className="flex items-start gap-1.5 text-xs"><CatIcon c={i.category} /><span><span className="font-medium">{i.title}.</span> <span className="text-muted-foreground">{i.detail}</span></span></li>)}</ul></div>}
    </div>
  );
}

function EdgeDetails({ g, ids, names, onSelect, onClose }: { g: TopologyGraph; ids: string[]; names: Map<string, string>; onSelect: (id: string) => void; onClose: () => void }) {
  const edges = ids.map((id) => g.edges.find((e) => e.id === id)).filter((e): e is TgEdge => !!e);
  const [i, setI] = useState(0);
  useEffect(() => setI(0), [ids.join("|")]);
  const e = edges[Math.min(i, edges.length - 1)];
  if (!e) return null;
  const nm = (id: string) => <button className={linkBtn} onClick={() => onSelect(id)}>{names.get(id) ?? id}</button>;
  const from = e.flows === "target_to_source" ? e.target : e.source, to = e.flows === "target_to_source" ? e.source : e.target;
  const direction = e.flows === "target_to_source" ? `${names.get(from)} sends to ${names.get(to)}` : e.flows === "both" ? "Both directions (pair)" : "No data direction (tunnel / association)";
  const st = e.validation.status;
  return (
    <div className="space-y-3" role="region" aria-label="Relationship details" data-testid="edge-details">
      <div className="flex items-start justify-between gap-2"><div><div className="flex items-center gap-2 text-base font-semibold"><Dash rel={e.relationship} unresolved={st !== "validated"} />{REL_STYLE[e.relationship].label}</div>
        {edges.length > 1 && <div className="mt-1 text-xs text-muted-foreground">{edges.length} relationships between the collapsed hosts</div>}</div>
        <Button variant="ghost" size="icon" className="size-7" aria-label="Close relationship" onClick={onClose}><X /></Button></div>
      {edges.length > 1 && <div className="flex flex-wrap gap-1">{edges.map((x, k) => <button key={x.id} className={cn("rounded border px-1.5 py-0.5 text-[11px]", k === i ? "border-primary bg-primary/15" : "hover:bg-accent")} onClick={() => setI(k)}>{names.get(x.source)} → {names.get(x.target)}</button>)}</div>}
      <div>
        <Row k="Source host">{nm(from)}</Row>
        <Row k="Destination host">{nm(to)}</Row>
        <Row k="Relationship type">{e.relationship_label}{e.kinds.length ? ` (${e.kinds.join(", ")})` : ""}</Row>
        <Row k="Direction">{direction}</Row>
        <Row k="Used for hierarchy">{e.structural ? "Yes - parent / child" : "No"}</Row>
        <Row k="Validation"><Badge tone={st === "validated" ? "ok" : "medium"}>{st === "validated" ? "Validated" : st === "review" ? "Needs review" : "Unresolved"}</Badge></Row>
      </div>
      <p className="text-xs text-muted-foreground">{e.validation.detail}</p>
      <div data-testid="edge-evidence"><div className="label-caps mb-1">Source configuration (deployment.xml)</div>
        <ul className="max-h-64 space-y-1.5 overflow-auto pr-1">{e.evidence.map((x, k) => <li key={k} className="rounded border bg-card/60 p-1.5 font-mono text-[11px] leading-snug">{x.text}</li>)}</ul>
        {e.evidence_total > e.evidence.length && <p className="mt-1 text-[11px] text-muted-foreground">Showing {e.evidence.length} of {e.evidence_total} declarations.</p>}</div>
    </div>
  );
}

/* ------------------------------------------------------------------------------------------------ center + orchestration */
type Tf = { k: number; x: number; y: number };
/** "Fit" never zooms out below this: a very large deployment is panned instead of shrunk until the host cards are unreadable. */
const MIN_FIT = 0.8, MAX_FIT = 1.15;
const PRIMARY_RELS = REL_ORDER.filter((k) => DEFAULT_RELS.includes(k));
const SECONDARY_RELS = REL_ORDER.filter((k) => !DEFAULT_RELS.includes(k) && k !== "ha_pairing");

export function TopologyView({ id }: { id: string }) {
  const q = useDeploymentTopology(id, true);
  // remount (and drop the selection) only when the graph itself changed: a background refetch that returns identical data keeps the same reference
  const ver = useRef({ data: q.data, n: 0 });
  if (ver.current.data !== q.data) ver.current = { data: q.data, n: ver.current.n + 1 };
  if (q.isLoading) return <div className="card-surface p-6 text-sm text-muted-foreground" data-testid="topology-loading">Building the deployment topology…</div>;
  if (q.isError || !q.data) return <div className="card-surface p-6 text-sm text-sev-critical" role="alert">The deployment topology could not be built.</div>;
  return <TopologyWorkspace key={`${id}:${ver.current.n}`} g={q.data} />;
}

const GRID: Record<string, string> = {
  "c-c": "xl:grid-cols-[230px_minmax(0,1fr)_44px]", "c-o": "xl:grid-cols-[230px_minmax(0,1fr)_320px]",
  "o-c": "xl:grid-cols-[330px_minmax(0,1fr)_44px]", "o-o": "xl:grid-cols-[330px_minmax(0,1fr)_320px]",
};

export function TopologyWorkspace({ g }: { g: TopologyGraph }) {
  const names = useMemo(() => new Map(g.nodes.map((n) => [n.id, n.hostname])), [g]);
  const [filters, setFilters] = useState<TopoFilters>(() => defaultFilters(g));
  const [collapsed, setCollapsed] = useState<Set<string>>(() => defaultCollapsed(g));
  const [selNode, setSelNode] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<string | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [direct, setDirect] = useState(false);
  const [leftOpen, setLeftOpen] = useState(false);
  const [rightOpen, setRightOpen] = useState(true);
  const [typesOpen, setTypesOpen] = useState(false);
  const [fullExport, setFullExport] = useState(false);
  const [showResults, setShowResults] = useState(false);
  const [tf, setTf] = useState<Tf>({ k: 1, x: 0, y: 0 });
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const zb = useRef<ZoomBehavior<SVGSVGElement, unknown> | null>(null);
  const mounted = useRef(false);

  const view: View = useMemo(() => buildView(g, { filters, collapsed, focus: focusId }), [g, filters, collapsed, focusId]);
  const selectedEdgeIds = useMemo(() => (selEdge ? view.edges.find((e) => e.id === selEdge)?.ids ?? [] : []), [view, selEdge]);
  const highlightOf = (v: View) => {
    const h = highlightFor(v, { node: selNode, edge: selEdge }, { direct });
    if (h || !v.matches.size) return h;
    const ids = new Set<string>([...v.matches].map((m) => v.rep.get(m) ?? m));
    return { nodes: ids, edges: new Set(v.edges.filter((e) => ids.has(e.source) || ids.has(e.target)).map((e) => e.id)), upstream: new Set<string>(), downstream: new Set<string>(), partner: null };
  };
  const hl = useMemo(() => highlightOf(view), [view, selNode, selEdge, direct]);   // eslint-disable-line react-hooks/exhaustive-deps
  const size = () => ({ w: box.current?.clientWidth || 900, h: box.current?.clientHeight || 620 });

  /** Fit the diagram to the canvas, but never below a readable zoom: a graph that is still too big is aligned left and centred on its root, and panned. */
  const fit = useCallback((v: View = view) => {
    const sv = svgRef.current, z = zb.current;
    if (!sv || !z) return;
    const { w, h } = size();
    const k = Math.min(MAX_FIT, Math.max(MIN_FIT, Math.min((w - 40) / v.width, (h - 40) / v.height)));
    const cards = v.nodes.filter((n) => n.lane === "topology");
    const left = cards.length ? Math.min(...cards.map((n) => n.x)) : 0, roots = cards.filter((n) => n.x === left);
    const rootY = roots.length ? roots.reduce((a, n) => a + n.y + n.h / 2, 0) / roots.length : v.height / 2;
    const tx = v.width * k + 40 <= w ? (w - v.width * k) / 2 : 20;
    const ty = v.height * k + 40 <= h ? (h - v.height * k) / 2 : Math.min(20, Math.max(h - v.height * k - 20, h / 2 - rootY * k));
    select(sv).call(z.transform, zoomIdentity.translate(tx, ty).scale(k));
  }, [view]);

  useEffect(() => {
    const sv = svgRef.current;
    if (!sv) return;
    const z = zoom<SVGSVGElement, unknown>().scaleExtent([0.04, 3]).extent(() => [[0, 0], [box.current?.clientWidth || 900, box.current?.clientHeight || 620]]).on("zoom", (ev) => setTf({ k: ev.transform.k, x: ev.transform.x, y: ev.transform.y }));
    zb.current = z;
    select(sv).call(z).on("dblclick.zoom", null).on("wheel.zoom", null);
    // wheel scrolls the diagram (shift: sideways); Ctrl / Cmd + wheel and trackpad pinch zoom
    const onWheel = (ev: WheelEvent) => {
      ev.preventDefault();
      const r = sv.getBoundingClientRect();
      if (ev.ctrlKey || ev.metaKey) select(sv).call(z.scaleBy, Math.pow(2, -ev.deltaY * 0.01), [ev.clientX - r.left, ev.clientY - r.top]);
      else { const k = zoomTransform(sv).k; select(sv).call(z.translateBy, -(ev.shiftKey ? ev.deltaY : ev.deltaX) / k, ev.shiftKey ? 0 : -ev.deltaY / k); }
    };
    sv.addEventListener("wheel", onWheel, { passive: false });
    return () => { select(sv).on(".zoom", null); sv.removeEventListener("wheel", onWheel); };
  }, []);
  // fit once on arrival; later changes (filters, collapsing) keep the user's pan / zoom
  useEffect(() => { fit(view); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  // collapsing or opening a side panel changes the canvas width: use the room
  useEffect(() => {
    if (!mounted.current) { mounted.current = true; return; }
    const t = setTimeout(() => fit(), 60);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leftOpen, rightOpen]);

  const zoomBy = (f: number) => { const sv = svgRef.current, z = zb.current; if (sv && z) select(sv).call(z.scaleBy, f); };
  const centerOn = useCallback((hostId: string, v: View) => {
    const sv = svgRef.current, z = zb.current;
    const nid = v.rep.get(hostId) ?? hostId, n = v.nodes.find((x) => x.id === nid);
    if (sv && z && n) select(sv).call(z.translateTo, n.x + n.w / 2, n.y + n.h / 2);
  }, []);
  const refit = (v: View, center?: string | null) => setTimeout(() => { fit(v); if (center) centerOn(center, v); }, 0);

  const selectHost = useCallback((hostId: string | null, opts: { reveal?: boolean; center?: boolean } = {}) => {
    setSelEdge(null);
    if (!hostId) { setSelNode(null); return; }
    let c = collapsed;
    if (opts.reveal) { c = revealHost(g, collapsed, hostId); if (c.size !== collapsed.size || [...c].some((x) => !collapsed.has(x))) setCollapsed(c); setRightOpen(true); }
    const foc = focusId && opts.reveal ? hostId : focusId;      // in focus mode, navigating to another host moves the focus with it
    if (foc !== focusId) setFocusId(foc);
    setSelNode(hostId);
    if (opts.center) {
      const v = c === collapsed && foc === focusId ? view : buildView(g, { filters, collapsed: c, focus: foc });
      setTimeout(() => { if (foc !== focusId) fit(v); centerOn(hostId, v); }, 0);
    }
  }, [g, collapsed, view, filters, focusId, fit, centerOn]);
  const selectEdge = (eid: string) => { setSelNode(null); setSelEdge(eid); };
  const toggle = (key: string) => setCollapsed((c) => { const n = new Set(c); if (n.has(key)) n.delete(key); else n.add(key); return n; });

  const enterFocus = () => { if (!selNode) return; setSelEdge(null); setFocusId(selNode); refit(buildView(g, { filters, collapsed, focus: selNode }), selNode); };
  const exitFocus = () => { setFocusId(null); refit(buildView(g, { filters, collapsed }), selNode); };
  const resetSelection = () => { const was = focusId; setSelNode(null); setSelEdge(null); setFocusId(null); if (was) refit(buildView(g, { filters, collapsed })); };

  const onIssue = (i: TgIssue) => { const h = i.hosts.find((x) => names.has(x)); if (h) selectHost(h, { reveal: true, center: true }); };
  const typeCounts = useMemo(() => { const m = new Map<string, number>(); g.nodes.forEach((n) => m.set(n.type, (m.get(n.type) ?? 0) + 1)); return [...m.entries()].sort((a, b) => b[1] - a[1]); }, [g]);
  const results = useMemo(() => g.nodes.filter((n) => view.matches.has(n.id)).sort((a, b) => a.hostname.localeCompare(b.hostname)), [g, view.matches]);
  const relOn = (k: RelKey) => filters.rels.has(k);
  const toggleRel = (k: RelKey) => setFilters((f) => { const r = new Set(f.rels); if (r.has(k)) r.delete(k); else r.add(k); return { ...f, rels: r }; });
  const toggleType = (t: string) => setFilters((f) => { const r = new Set(f.hiddenTypes); if (r.has(t)) r.delete(t); else r.add(t); return { ...f, hiddenTypes: r }; });
  const branches = useMemo(() => new Set(branchHosts(g)), [g]);
  const collapsible = g.nodes.filter((n) => branches.has(n.id) && n.upstream.length > 0 && laneOf(n) === "topology").map((n) => n.id);
  const anyCollapsed = collapsible.some((x) => collapsed.has(x));
  const reset = () => {
    const f = defaultFilters(g), c = defaultCollapsed(g);
    setFilters(f); setCollapsed(c); setSelNode(null); setSelEdge(null); setFocusId(null); setDirect(false);
    setTimeout(() => fit(buildView(g, { filters: f, collapsed: c })), 0);
  };

  /** The export is the whole diagram at 1:1 (never the viewport), with the current filters.  Folded historical hosts are left out unless their group is open;
   *  "full graph" additionally opens every collapsed branch. */
  const exportSvg = () => {
    const keep = fullExport ? new Set([...collapsed].filter((k) => k.startsWith("lane:"))) : collapsed;
    const ev = buildView(g, { filters, collapsed: keep, focus: focusId, omitCollapsedLanes: true });
    const filtersText = `Relationships: ${[...filters.rels].map((k) => REL_STYLE[k].label).join(", ") || "none"}${filters.hiddenTypes.size ? ` · hidden types: ${[...filters.hiddenTypes].join(", ")}` : ""}${focusId ? ` · focus: ${names.get(focusId)}` : ""}${filters.q ? ` · search "${filters.q}"` : ""}`;
    return buildExportSvg(g, ev, { title: "QRadar deployment - technical topology", filtersText, hl: highlightOf(ev), selNode, selEdge, rels: filters.rels });
  };
  const doSvg = () => { try { setError(null); downloadSvg(exportSvg().svg, "deployment-topology.svg"); } catch (e) { setError((e as Error).message); } };
  const doPng = async () => { try { setError(null); const x = exportSvg(); await downloadPng(x.svg, x.width, x.height, "deployment-topology.png"); } catch (e) { setError((e as Error).message); } };

  const selected = selNode ? g.nodes.find((n) => n.id === selNode) ?? null : null;
  const hidden = g.nodes.length - view.nodes.reduce((a, n) => a + (n.kind === "group" ? n.members.length : 1), 0);
  const empty = g.nodes.length === 0;
  const hiddenRels = selected ? edgesOfHost(g, selected.id).filter((e) => !filters.rels.has(e.relationship)).length : 0;
  const nameList = (ids: string[]) => (ids.length ? `${ids.slice(0, 4).map((i) => names.get(i) ?? i).join(", ")}${ids.length > 4 ? ` +${ids.length - 4}` : ""}` : "—");

  const relChip = (k: RelKey) => {
    const t = g.relationship_types.find((x) => x.key === k) ?? (k === "ha_pairing" ? { count: 0 } : null);     // the HA switch is always offered; it is disabled when no HA line exists
    if (!t) return null;
    const label = k === "ha_pairing" ? "Show HA relationships" : REL_STYLE[k].label;
    return (
      <label key={k} className={cn("flex cursor-pointer items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs transition-colors focus-within:ring-2 focus-within:ring-ring", relOn(k) ? "border-primary/50 bg-primary/10" : "opacity-60 hover:opacity-100")} title={REL_STYLE[k].note}>
        <input type="checkbox" className="sr-only" checked={relOn(k)} disabled={t.count === 0} onChange={() => toggleRel(k)} aria-label={`${label} (${t.count})`} />
        <Dash rel={k} />{label} <span className="text-muted-foreground">({t.count})</span></label>
    );
  };
  const hiddenTypeCount = filters.hiddenTypes.size;

  return (
    <div className={cn("grid gap-4", GRID[`${leftOpen ? "o" : "c"}-${rightOpen ? "o" : "c"}`])} data-testid="topology-workspace">
      <div className="card-surface max-h-[820px] min-w-0 overflow-auto p-3"><ValidationPanel g={g} names={names} onIssue={onIssue} expanded={leftOpen} onToggle={() => setLeftOpen((o) => !o)} /></div>

      <div className="card-surface min-w-0 overflow-hidden">
        <div className="space-y-2 border-b p-2">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[190px] flex-1" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setShowResults(false); }}>
              <label className="relative block"><span className="sr-only">Search hosts</span><Search className="pointer-events-none absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
                <input value={filters.q} onChange={(e) => { setFilters((f) => ({ ...f, q: e.target.value })); setShowResults(true); }} placeholder="Search hostname, IP or host ID"
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setShowResults(false);
                    if (e.key === "Enter") { const m = [...view.matches][0]; if (m) { setShowResults(false); selectHost(m, { reveal: true, center: true }); } }
                  }}
                  className="h-9 w-full rounded-md border bg-background pl-8 pr-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" data-testid="topology-search" /></label>
              {showResults && filters.q && results.length > 0 && (
                <ul className="absolute left-0 top-10 z-20 max-h-64 w-full min-w-[260px] overflow-auto rounded-md border bg-background p-1 shadow-lg" aria-label="Search results" data-testid="search-results">
                  {results.slice(0, 8).map((n) => (
                    <li key={n.id}><button type="button" className="flex w-full flex-col rounded px-2 py-1 text-left text-xs hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" onMouseDown={(e) => e.preventDefault()}
                      onClick={() => { setShowResults(false); selectHost(n.id, { reveal: true, center: true }); }}>
                      <span className="break-all font-medium">{n.hostname}</span><span className="text-muted-foreground">{[n.ip, n.type, `ID ${n.id}`].filter(Boolean).join(" · ")}</span></button></li>))}
                  {results.length > 8 && <li className="px-2 py-1 text-[11px] text-muted-foreground">{results.length - 8} more - refine the search</li>}
                </ul>)}
            </div>
            {filters.q && <span className="text-xs text-muted-foreground" data-testid="search-count">{view.matches.size} match{view.matches.size === 1 ? "" : "es"}</span>}
            <div className="ml-auto flex flex-wrap items-center gap-1">
              <Button size="icon" variant="outline" className="size-8" aria-label="Zoom in" onClick={() => zoomBy(1.3)}><ZoomIn /></Button>
              <Button size="icon" variant="outline" className="size-8" aria-label="Zoom out" onClick={() => zoomBy(1 / 1.3)}><ZoomOut /></Button>
              <Button size="sm" variant="outline" onClick={() => fit()} aria-label="Fit to screen">Fit</Button>
              <Button size="sm" variant="outline" onClick={reset} aria-label="Reset view"><RotateCcw />Reset</Button>
              {collapsible.length > 0 && <Button size="sm" variant="outline" onClick={() => setCollapsed((c) => { const n = new Set(c); collapsible.forEach((x) => (anyCollapsed ? n.delete(x) : n.add(x))); if (anyCollapsed) [...n].forEach((x) => x.startsWith("lane:") || n.delete(x)); return n; })}>
                {anyCollapsed ? <Maximize2 /> : <Minimize2 />}{anyCollapsed ? "Expand all" : "Collapse branches"}</Button>}
              <Button size="sm" variant="outline" onClick={doSvg} aria-label="Export SVG"><Download />SVG</Button>
              <Button size="sm" variant="outline" onClick={() => void doPng()} aria-label="Export PNG"><Download />PNG</Button>
              <label className="flex cursor-pointer items-center gap-1 text-[11px] text-muted-foreground" title="Export every branch expanded instead of the branches currently folded on screen">
                <input type="checkbox" className="size-3.5 accent-primary" checked={fullExport} onChange={(e) => setFullExport(e.target.checked)} aria-label="Export full graph" />Full graph</label>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5" role="group" aria-label="Relationship legend and filter" data-testid="topology-legend">
            <span className="label-caps">Relationships</span>
            {PRIMARY_RELS.map(relChip)}
            {SECONDARY_RELS.some((k) => g.relationship_types.some((t) => t.key === k)) && <><span className="mx-1 h-4 w-px bg-border" aria-hidden /><span className="text-[11px] text-muted-foreground">Hidden by default</span>{SECONDARY_RELS.map(relChip)}</>}
            <span className="mx-1 h-4 w-px bg-border" aria-hidden />{relChip("ha_pairing")}
            <span className="mx-1 h-4 w-px bg-border" aria-hidden />
            <span className="flex items-center gap-1.5 text-xs" title="A relationship whose far end or host cannot be fully resolved"><Dash unresolved />Unresolved</span>
            <button type="button" className="ml-auto flex items-center gap-1 rounded text-xs text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" aria-expanded={typesOpen} onClick={() => setTypesOpen((o) => !o)}>
              Host types{hiddenTypeCount ? ` (${hiddenTypeCount} hidden)` : ""}<ChevronDown className={cn("size-3.5 transition-transform", typesOpen && "rotate-180")} /></button>
          </div>
          {typesOpen && <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5" role="group" aria-label="Host type filter">
            {typeCounts.map(([t, n]) => <label key={t} className={cn("flex cursor-pointer items-center gap-1.5 text-xs", filters.hiddenTypes.has(t) && "opacity-50")}>
              <input type="checkbox" className="size-3.5 accent-primary" checked={!filters.hiddenTypes.has(t)} onChange={() => toggleType(t)} aria-label={`${t} (${n})`} />{t} <span className="text-muted-foreground">({n})</span></label>)}
          </div>}

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-md border bg-card/40 px-2 py-1.5" role="group" aria-label="Selection and focus" data-testid="selection-bar">
            <div className="min-w-0 flex-1 text-xs">
              {focusId && <span className="mr-2 rounded bg-primary/15 px-1.5 py-0.5 font-semibold text-primary" data-testid="focus-banner">Focus mode: {names.get(focusId)} and its direct connections</span>}
              {selected ? <span data-testid="selection-summary"><span className="font-semibold">{selected.hostname}</span>
                <span className="text-muted-foreground"> · Upstream: </span>{nameList(selected.upstream)}
                <span className="text-muted-foreground"> · Downstream: </span>{nameList(selected.downstream)}
                {selected.ha?.partner && <><span className="text-muted-foreground"> · HA partner: </span>{names.get(selected.ha.partner) ?? selected.ha.partner}</>}
                {hiddenRels > 0 && <span className="text-sev-medium"> · {hiddenRels} relationship{hiddenRels === 1 ? "" : "s"} hidden by the filters</span>}</span>
                : !focusId && <span className="text-muted-foreground">Select a host to highlight its upstream and downstream connections.</span>}
            </div>
            <div className="flex flex-wrap items-center gap-1">
              <Button size="sm" variant={direct ? "secondary" : "outline"} aria-pressed={direct} disabled={!selected} onClick={() => setDirect(true)}>Show Direct Connections</Button>
              <Button size="sm" variant={!direct ? "secondary" : "outline"} aria-pressed={!direct} disabled={!selected} onClick={() => setDirect(false)}>Show All Relationships</Button>
              <Button size="sm" variant={focusId ? "secondary" : "outline"} disabled={!selected && !focusId} onClick={focusId ? exitFocus : enterFocus}><Crosshair />{focusId ? "Exit Focus" : "Focus on Host"}</Button>
              <Button size="sm" variant="outline" disabled={!selNode && !selEdge && !focusId} onClick={resetSelection}>Reset Selection</Button>
            </div>
          </div>
        </div>

        <div ref={box} className="relative h-[calc(100vh-340px)] min-h-[520px] w-full overflow-hidden" style={{ background: THEME.bg }} data-testid="topology-canvas">
          {empty ? <div className="grid h-full place-items-center p-6 text-sm text-muted-foreground">No managed hosts were found in the bundle.</div> : (
            <svg ref={svgRef} className="size-full touch-none select-none" role="img" aria-label="Deployment technical topology" onClick={() => { setSelNode(null); setSelEdge(null); }} data-testid="topology-svg" data-k={tf.k.toFixed(3)} data-tx={tf.x.toFixed(1)} data-ty={tf.y.toFixed(1)}>
              <g transform={`translate(${tf.x} ${tf.y}) scale(${tf.k})`} data-testid="topology-viewport">
                <Scene view={view} hl={hl} selNode={selNode} selEdge={selEdge} interactive
                  onNode={(n) => { if (n.kind === "group") toggle(`lane:${n.lane}`); else selectHost(n.id === selNode ? null : n.id); }}
                  onEdge={(e) => selectEdge(e.id)} onToggleBranch={toggle} onToggleLane={toggle} />
              </g>
            </svg>)}
          <div className="pointer-events-none absolute bottom-2 left-2 flex flex-wrap gap-2 text-[11px] text-muted-foreground" data-testid="topology-status">
            <span className="rounded bg-background/80 px-1.5 py-0.5">{view.nodes.length} cards · {view.edges.length} lines · zoom {Math.round(tf.k * 100)}%</span>
            {(hidden > 0 || view.filteredOut > 0) && <span className="rounded bg-background/80 px-1.5 py-0.5">{hidden} hosts inside collapsed groups or hidden by filters</span>}
          </div>
          {error && <div role="alert" className="absolute right-2 top-2 rounded border border-sev-critical/40 bg-background/95 px-2 py-1 text-xs text-sev-critical">{error}</div>}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 border-t px-3 py-1.5 text-[11px] text-muted-foreground">
          {(Object.keys(MARKER) as IssueCategory[]).map((c) => <span key={c} className="flex items-center gap-1"><span className="inline-grid size-4 place-items-center rounded-sm text-[10px] font-bold text-black" style={{ background: MARKER[c].color }}>{MARKER[c].glyph}</span>{MARKER[c].label}</span>)}
          <span>Dashed card = historical · dotted amber card = not in deployment.xml · click a card or line · drag to pan · wheel to scroll · Ctrl / ⌘ + wheel to zoom</span>
        </div>
      </div>

      <div className="card-surface min-w-0 max-h-[820px] overflow-auto p-3" data-testid="details-panel">
        {!rightOpen ? (
          <button type="button" className="flex w-full items-center justify-center gap-2 rounded text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring xl:h-full xl:flex-col" aria-expanded={false} aria-label="Expand host details" onClick={() => setRightOpen(true)}>
            <ChevronLeft className="size-4" /><span className="xl:[writing-mode:vertical-rl]">Host details</span></button>
        ) : (
          <div className="space-y-2">
            <div className="flex items-center justify-between"><span className="label-caps">Host details</span>
              <Button variant="ghost" size="icon" className="size-7" aria-expanded aria-label="Collapse host details" onClick={() => setRightOpen(false)}><ChevronRight /></Button></div>
            {selected ? <HostDetails g={g} n={selected} names={names} onSelect={(i) => selectHost(i, { reveal: true, center: true })} onEdge={selectEdge} onClose={() => setSelNode(null)} />
              : selEdge && selectedEdgeIds.length ? <EdgeDetails g={g} ids={selectedEdgeIds} names={names} onSelect={(i) => selectHost(i, { reveal: true, center: true })} onClose={() => setSelEdge(null)} />
              : <p className="text-sm text-muted-foreground">Select a host or a line to see its details, upstream and downstream connections, HA partner and deployment.xml evidence.</p>}
          </div>)}
      </div>
    </div>
  );
}

export { ISSUE_RANK };
