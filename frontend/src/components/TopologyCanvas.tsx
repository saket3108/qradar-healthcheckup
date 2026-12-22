/** SVG drawing of the Technical Topology View.  The same scene component draws the live canvas and the exported SVG / PNG, so an export is exactly
 *  what is on screen (current filters, collapsed branches and selection) plus a title band, a legend and the validation summary.
 *  Colour is never the only signal: relationship types differ by dash pattern, host state by border style and marker shape. */
import { renderToStaticMarkup } from "react-dom/server";
import { REL_ORDER, REL_STYLE, ROLE_COLOR, UNRESOLVED_STYLE, type Highlight, type VEdge, type VNode, type View } from "@/lib/topologyGraph";
import type { IssueCategory, TopologyGraph } from "@/types";

export const THEME = { bg: "#0b0e15", panel: "#121723", card: "#161c2a", border: "#2a3247", text: "#eef1f6", muted: "#97a1b5", amber: UNRESOLVED_STYLE.color, red: "#fa4d56", green: "#42be65", blue: "#4589ff", lane: "#1b2233" };
export const FONT = "Helvetica, Arial, sans-serif";
export const MARKER: Record<IssueCategory, { label: string; glyph: string; color: string; shape: "diamond" | "triangle" | "circle" }> = {
  confirmed_problem: { label: "Confirmed configuration problem", glyph: "!", color: THEME.red, shape: "diamond" },
  unresolved: { label: "Unresolved relationship", glyph: "?", color: THEME.amber, shape: "triangle" },
  insufficient_data: { label: "Insufficient data", glyph: "i", color: "#8d8d8d", shape: "circle" },
  valid_independent: { label: "Valid independent component", glyph: "✓", color: THEME.green, shape: "circle" },
};
const truncate = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
/** A long host name wraps onto two lines (after a . - _ when one is near the break) instead of being cut off; the full name is always in the tooltip. */
export function nameLines(s: string, n: number): [string, string?] {
  if (s.length <= n) return [s];
  let cut = n;
  for (let j = n; j > n - 10 && j > 4; j--) if (".-_".includes(s[j - 1]!)) { cut = j; break; }
  return [s.slice(0, cut), truncate(s.slice(cut), n)];
}

function Marker({ cat, x, y }: { cat: IssueCategory; x: number; y: number }) {
  const m = MARKER[cat];
  const shape = m.shape === "diamond" ? <polygon points={`${x},${y - 9} ${x + 9},${y} ${x},${y + 9} ${x - 9},${y}`} fill={m.color} />
    : m.shape === "triangle" ? <polygon points={`${x},${y - 9} ${x + 9},${y + 8} ${x - 9},${y + 8}`} fill={m.color} /> : <circle cx={x} cy={y} r={8} fill={m.color} />;
  return <g>{shape}<text x={x} y={y + (m.shape === "triangle" ? 6 : 4)} fontSize={11} fontWeight={700} textAnchor="middle" fill="#0b0e15" fontFamily={FONT} pointerEvents="none">{m.glyph}</text><title>{m.label}</title></g>;
}

/** Arrow head with its tip at (x, y); `dir` is the direction the line runs away from the tip, along x (or along y for `vertical` lines). */
function Arrow({ x, y, dir, color, vertical }: { x: number; y: number; dir: 1 | -1; color: string; vertical?: boolean }) {
  const pts = vertical ? `${x},${y} ${x - 5},${y + dir * 10} ${x + 5},${y + dir * 10}` : `${x},${y} ${x + dir * 10},${y - 5} ${x + dir * 10},${y + 5}`;
  return <polygon points={pts} fill={color} pointerEvents="none" />;
}

export function EdgeShape({ e, dim, selected, onClick, label }: { e: VEdge; dim: boolean; selected: boolean; onClick?: () => void; label?: string }) {
  const st = REL_STYLE[e.relationship];
  const color = e.unresolved ? UNRESOLVED_STYLE.color : st.color;
  const dash = e.unresolved ? UNRESOLVED_STYLE.dash : st.dash;
  return (
    <g opacity={dim ? 0.12 : 1} data-testid={`edge-${e.id}`} data-relationship={e.relationship} data-unresolved={e.unresolved ? "true" : "false"}>
      {onClick && <path d={e.geom.d} fill="none" stroke="transparent" strokeWidth={14} style={{ cursor: "pointer" }} onClick={(ev) => { ev.stopPropagation(); onClick(); }} role="button" aria-label={`${st.label}${e.count > 1 ? ` (${e.count} relationships)` : ""}`} />}
      {selected && <path d={e.geom.d} fill="none" stroke={color} strokeWidth={st.width + 5} opacity={0.25} pointerEvents="none" />}
      <path d={e.geom.d} fill="none" stroke={color} strokeWidth={selected ? st.width + 1 : st.width} strokeDasharray={dash || undefined} strokeLinecap="round" pointerEvents="none" />
      {(st.arrow === "source" || st.arrow === "both") && <Arrow x={e.geom.s.x} y={e.geom.s.y} dir={e.geom.s.dir} color={color} vertical={e.geom.vertical ?? e.geom.sv} />}
      {st.arrow === "both" && <Arrow x={e.geom.t.x} y={e.geom.t.y} dir={e.geom.t.dir} color={color} vertical={e.geom.vertical ?? e.geom.tv} />}
      {(e.count > 1 || label) && (
        <g pointerEvents="none">
          <rect x={e.geom.mid.x - (label ? label.length * 3.2 + 8 : 14)} y={e.geom.mid.y - 9} width={label ? label.length * 6.4 + 16 : 28} height={18} rx={9} fill={THEME.panel} stroke={color} strokeWidth={1} />
          <text x={e.geom.mid.x} y={e.geom.mid.y + 4} fontSize={10.5} fontWeight={700} textAnchor="middle" fill={THEME.text} fontFamily={FONT}>{label ?? `×${e.count}`}</text>
        </g>
      )}
    </g>
  );
}

export function NodeShape({ n, dim, selected, partner, onSelect, onToggle }: { n: VNode; dim: boolean; selected: boolean; partner: boolean; onSelect?: () => void; onToggle?: () => void }) {
  const color = ROLE_COLOR[n.role] ?? ROLE_COLOR.Unknown!;
  const hist = n.status === "historical", unres = n.status === "unresolved";
  const stroke = selected ? "#ffffff" : partner ? "#a56eff" : unres ? THEME.amber : hist ? "#6f7890" : n.match ? "#ffffff" : THEME.border;
  const dash = hist ? "5 3" : unres ? "2 3" : undefined;
  const sw = selected || partner || n.match ? 2.6 : 1.4;
  const label = n.kind === "group" ? n.label : n.label;
  const status = n.kind === "group" ? n.sub : hist ? "Historical - not active" : unres ? "Not in deployment.xml" : "";
  const kind = n.kind === "group" ? "Historical hosts are not drawn as active" : n.host?.version ? `${n.type} · v${n.host.version}` : n.type;
  return (
    <g transform={`translate(${n.x} ${n.y})`} opacity={dim ? 0.2 : hist ? 0.75 : 1} data-testid={n.kind === "group" ? `group-${n.lane}` : `node-${n.label}`} data-status={n.status} data-node-id={n.id}
      onClick={onSelect ? (ev) => { ev.stopPropagation(); onSelect(); } : undefined} style={onSelect ? { cursor: "pointer" } : undefined}>
      {n.kind === "group" && <><rect x={8} y={-8} width={n.w - 16} height={n.h} rx={10} fill={THEME.lane} stroke={THEME.border} /><rect x={4} y={-4} width={n.w - 8} height={n.h} rx={10} fill={THEME.lane} stroke={THEME.border} /></>}
      <rect width={n.w} height={n.h} rx={10} fill={THEME.card} stroke={stroke} strokeWidth={sw} strokeDasharray={dash}
        role={onSelect ? "button" : undefined} tabIndex={onSelect ? 0 : undefined} aria-label={onSelect ? (n.kind === "group" ? `${n.label}: expand` : `Select ${n.label}`) : undefined}
        onKeyDown={onSelect ? (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); onSelect(); } } : undefined} />
      <rect width={n.w} height={n.h} rx={10} fill={n.kind === "group" ? "#6f7890" : color} opacity={0.07} pointerEvents="none" />
      <rect width={6} height={n.h} rx={3} fill={n.kind === "group" ? "#6f7890" : color} pointerEvents="none" />
      <title>{n.kind === "group" ? label : `${label}${n.sub ? ` · ${n.sub}` : ""}`}</title>
      {(() => {
        const [l1, l2] = nameLines(label, 28);
        return l2 === undefined
          ? <text x={18} y={26} fontSize={12.5} fontWeight={700} fill={THEME.text} fontFamily={FONT} pointerEvents="none">{l1}</text>
          : <><text x={18} y={20} fontSize={11.5} fontWeight={700} fill={THEME.text} fontFamily={FONT} pointerEvents="none">{l1}</text><text x={18} y={34} fontSize={11.5} fontWeight={700} fill={THEME.text} fontFamily={FONT} pointerEvents="none">{l2}</text></>;
      })()}
      <text x={18} y={51} fontSize={10.5} fill={THEME.text} fontFamily={FONT} pointerEvents="none">{n.kind === "group" ? n.sub : truncate(n.sub, 30)}</text>
      <text x={18} y={66} fontSize={10.5} fill={THEME.muted} fontFamily={FONT} pointerEvents="none">{truncate(kind, 38)}</text>
      {status && n.kind === "host" && <text x={18} y={79} fontSize={10} fill={unres ? THEME.amber : THEME.muted} fontFamily={FONT} fontWeight={700} pointerEvents="none">{truncate(status, 36)}</text>}
      {n.ha && <g pointerEvents="none"><rect x={n.w - 40} y={39} width={30} height={16} rx={8} fill="none" stroke="#a56eff" strokeWidth={1.6} strokeDasharray="4 2" /><text x={n.w - 25} y={51} fontSize={10} fontWeight={700} textAnchor="middle" fill="#c4a4ff" fontFamily={FONT}>HA</text></g>}
      {n.worst && n.kind === "host" && <Marker cat={n.worst} x={n.w - 16} y={16} />}
      {n.kind === "host" && n.host && (n.host.downstream.length > 0 || n.hiddenBelow > 0) && onToggle && (
        <g onClick={(ev) => { ev.stopPropagation(); onToggle(); }} style={{ cursor: "pointer" }} role="button" aria-label={n.hiddenBelow ? `Expand ${n.label}: ${n.hiddenBelow} hosts hidden` : `Collapse branch of ${n.label}`} data-testid={`toggle-${n.label}`}>
          <rect x={n.w / 2 - (n.hiddenBelow ? 20 : 11)} y={n.h - 9} width={n.hiddenBelow ? 40 : 22} height={18} rx={9} fill={THEME.panel} stroke={n.hiddenBelow ? THEME.blue : THEME.border} strokeWidth={1.4} />
          <text x={n.w / 2} y={n.h + 4} fontSize={10.5} fontWeight={700} textAnchor="middle" fill={THEME.text} fontFamily={FONT} pointerEvents="none">{n.hiddenBelow ? `+${n.hiddenBelow}` : "−"}</text>
        </g>
      )}
      <title>{n.kind === "group" ? `${n.label} - click to expand` : `${n.label} (${n.type}) ${n.sub}`}</title>
    </g>
  );
}

/** The drawing itself: lane headings, edges, then host cards.  `hl` dims everything outside the highlighted chain. */
export function Scene({ view, hl, selNode, selEdge, interactive, onNode, onEdge, onToggleBranch, onToggleLane }: {
  view: View; hl: Highlight | null; selNode?: string | null; selEdge?: string | null; interactive: boolean
  onNode?: (n: VNode) => void; onEdge?: (e: VEdge) => void; onToggleBranch?: (id: string) => void; onToggleLane?: (lane: string) => void
}) {
  const selectedEdge = selEdge ? view.edges.find((e) => e.id === selEdge) : undefined;
  return (
    <g>
      {view.lanes.map((l) => {
        const title = `${l.title} (${l.count})`, bx = Math.min(title.length * 7.4 + 24, 640);
        return (
          <g key={l.lane} transform={`translate(0 ${l.y})`}>
            <text x={0} y={14} fontSize={12} fontWeight={700} fill={THEME.muted} fontFamily={FONT} letterSpacing={0.4}>{title}</text>
            {interactive && l.toggle && onToggleLane && (
              <g onClick={(ev) => { ev.stopPropagation(); onToggleLane(`lane:${l.lane}`); }} style={{ cursor: "pointer" }} role="button" aria-label={`${l.collapsed ? "Expand" : "Collapse"} ${l.title}`} data-testid={`lane-toggle-${l.lane}`}>
                <rect x={bx} y={0} width={64} height={18} rx={9} fill={THEME.panel} stroke={THEME.border} />
                <text x={bx + 32} y={13} fontSize={10.5} fontWeight={700} textAnchor="middle" fill={THEME.text} fontFamily={FONT} pointerEvents="none">{l.collapsed ? "Expand" : "Collapse"}</text>
              </g>
            )}
          </g>
        );
      })}
      <g>{view.edges.map((e) => <EdgeShape key={e.id} e={e} dim={!!hl && !hl.edges.has(e.id)} selected={selEdge === e.id} onClick={interactive && onEdge ? () => onEdge(e) : undefined} />)}</g>
      {selectedEdge && <EdgeShape key={`sel-${selectedEdge.id}`} e={selectedEdge} dim={false} selected label={REL_STYLE[selectedEdge.relationship].label} />}
      <g>{view.nodes.map((n) => <NodeShape key={n.id} n={n} dim={!!hl && !hl.nodes.has(n.id)} selected={selNode === n.id} partner={hl?.partner === n.id}
        onSelect={interactive && onNode ? () => onNode(n) : undefined} onToggle={interactive ? () => onToggleBranch?.(n.id) : undefined} />)}</g>
    </g>
  );
}

/** Legend: relationship types (dash pattern + arrow + text), unresolved, host-state borders and validation markers. */
export function LegendSvg({ x, y, width, types }: { x: number; y: number; width: number; types: { key: string; label: string; count: number }[] }) {
  const items = REL_ORDER.filter((k) => types.some((t) => t.key === k));
  const colW = Math.max(250, Math.floor(width / 3));
  const cols = Math.max(1, Math.floor(width / colW));
  let row = 0, col = 0;
  const cell = () => { const p = { x: x + col * colW, y: y + 26 + row * 22 }; col += 1; if (col >= cols) { col = 0; row += 1; } return p; };
  return (
    <g fontFamily={FONT} data-testid="export-legend">
      <text x={x} y={y + 8} fontSize={11.5} fontWeight={700} fill={THEME.muted} letterSpacing={0.5}>LEGEND</text>
      {items.map((k) => {
        const s = REL_STYLE[k], p = cell(), t = types.find((q) => q.key === k)!;
        return <g key={k}><line x1={p.x} y1={p.y} x2={p.x + 42} y2={p.y} stroke={s.color} strokeWidth={s.width} strokeDasharray={s.dash || undefined} strokeLinecap="round" />
          {s.arrow !== "none" && <Arrow x={p.x} y={p.y} dir={1} color={s.color} />}
          <text x={p.x + 52} y={p.y + 4} fontSize={11.5} fill={THEME.text}>{s.label} ({t.count})</text></g>;
      })}
      {(() => { const p = cell(); return <g><line x1={p.x} y1={p.y} x2={p.x + 42} y2={p.y} stroke={UNRESOLVED_STYLE.color} strokeWidth={2.2} strokeDasharray={UNRESOLVED_STYLE.dash} strokeLinecap="round" /><text x={p.x + 52} y={p.y + 4} fontSize={11.5} fill={THEME.text}>Unresolved relationship</text></g>; })()}
      {(() => { const p = cell(); return <g><rect x={p.x} y={p.y - 8} width={42} height={16} rx={6} fill={THEME.card} stroke="#6f7890" strokeDasharray="5 3" strokeWidth={1.4} /><text x={p.x + 52} y={p.y + 4} fontSize={11.5} fill={THEME.text}>Historical host (dashed)</text></g>; })()}
      {(() => { const p = cell(); return <g><rect x={p.x} y={p.y - 8} width={42} height={16} rx={6} fill={THEME.card} stroke={THEME.amber} strokeDasharray="2 3" strokeWidth={1.4} /><text x={p.x + 52} y={p.y + 4} fontSize={11.5} fill={THEME.text}>Unresolved host (dotted amber)</text></g>; })()}
      {(Object.keys(MARKER) as IssueCategory[]).map((c) => { const p = cell(); return <g key={c}><Marker cat={c} x={p.x + 9} y={p.y} /><text x={p.x + 52} y={p.y + 4} fontSize={11.5} fill={THEME.text}>{MARKER[c].label}</text></g>; })}
    </g>
  );
}
export const legendHeight = (nTypes: number, width: number) => {
  const cols = Math.max(1, Math.floor(width / Math.max(250, Math.floor(width / 3))));
  return 34 + Math.ceil((nTypes + 3 + 4) / cols) * 22 + 6;
};

/** Self-contained SVG document of the current view: title band, validation summary, the diagram and the legend. */
export function buildExportSvg(g: TopologyGraph, view: View, opts: { title: string; filtersText: string; hl: Highlight | null; selNode: string | null; selEdge: string | null; rels?: ReadonlySet<string> }): { svg: string; width: number; height: number } {
  const PAD = 28, HEAD = 78;
  const width = Math.max(view.width + PAD * 2, 1200);
  const legendTypes = opts.rels ? g.relationship_types.filter((t) => opts.rels!.has(t.key)) : g.relationship_types;     // hidden relationship types are not in the legend either
  const lh = legendHeight(legendTypes.length, width - PAD * 2);
  const top = HEAD + PAD / 2, diagramH = view.height + 40;
  const height = top + diagramH + lh + PAD;
  const c = g.validation.counts, s = g.summary;
  const dx = PAD + (width - PAD * 2 - view.width) / 2;
  const svg = renderToStaticMarkup(
    <svg xmlns="http://www.w3.org/2000/svg" width={width} height={height} viewBox={`0 0 ${width} ${height}`} fontFamily={FONT} role="img" aria-label={opts.title}>
      <rect width={width} height={height} fill={THEME.bg} />
      <text x={PAD} y={34} fontSize={20} fontWeight={700} fill={THEME.text}>{opts.title}</text>
      <text x={PAD} y={54} fontSize={12} fill={THEME.muted}>{`Source: ${s.deployment_configuration.file ?? "deployment.xml not available"} · ${s.total_hosts} hosts (${s.active_hosts} active, ${s.historical_hosts} historical, ${s.unresolved_hosts} unresolved) · ${s.edges} relationships`}</text>
      <text x={PAD} y={71} fontSize={12} fill={THEME.muted}>{`Validation: ${c.confirmed_problem} confirmed problem · ${c.unresolved} unresolved · ${c.insufficient_data} insufficient data · ${c.valid_independent} valid independent · ${opts.filtersText}`}</text>
      <g transform={`translate(${dx} ${top})`}><Scene view={view} hl={opts.hl} selNode={opts.selNode} selEdge={opts.selEdge} interactive={false} /></g>
      <line x1={PAD} y1={top + diagramH + 4} x2={width - PAD} y2={top + diagramH + 4} stroke={THEME.border} />
      <LegendSvg x={PAD} y={top + diagramH + 14} width={width - PAD * 2} types={legendTypes} />
    </svg>,
  );
  return { svg: `<?xml version="1.0" encoding="UTF-8"?>\n${svg}`, width, height };
}

export function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
export function downloadSvg(svg: string, name: string) { downloadBlob(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }), name); }
/** Rasterise an exported SVG (same document, so the PNG matches the SVG) at up to 2x, capped at 8000 px. */
export async function downloadPng(svg: string, width: number, height: number, name: string) {
  const scale = Math.min(2, 8000 / Math.max(width, height));
  const img = new Image();
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
  try {
    await new Promise<void>((ok, bad) => { img.onload = () => ok(); img.onerror = () => bad(new Error("The diagram could not be rendered to an image.")); img.src = url; });
    const cv = document.createElement("canvas");
    cv.width = Math.round(width * scale); cv.height = Math.round(height * scale);
    const ctx = cv.getContext("2d");
    if (!ctx) throw new Error("Canvas is not available in this browser.");
    ctx.fillStyle = THEME.bg; ctx.fillRect(0, 0, cv.width, cv.height);
    ctx.drawImage(img, 0, 0, cv.width, cv.height);
    const blob = await new Promise<Blob | null>((ok) => cv.toBlob(ok, "image/png"));
    if (!blob) throw new Error("The PNG could not be created.");
    downloadBlob(blob, name);
  } finally { URL.revokeObjectURL(url); }
}
