import { Download, Maximize2, Minimize2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { downloadUrl } from "@/lib/api";
import { useArchitecture } from "@/lib/queries";
import type { ArchItem, ArchScene } from "@/types";

/** Plain SVG drawing of a server-built architecture scene: layered rows, role groups, orthogonal connectors. Clicking a group header or
 *  an aggregated card toggles collapse / expand; clicking a host card selects it. */
export function ArchitectureCanvas({ scene, onToggle, onSelectHost, selected }: { scene: ArchScene; onToggle: (key: string) => void; onSelectHost: (id: string) => void; selected: string | null }) {
  const render = (it: ArchItem, i: number) => {
    switch (it.t) {
      case "rect": {
        const host = it.ref?.host, group = it.ref?.group;
        const click = host ? () => onSelectHost(host) : group ? () => onToggle(group) : undefined;
        const testid = host ? `arch-host-${host}` : group ? `arch-group-${group}` : undefined;
        const isSel = host != null && host === selected;
        return (
          <rect key={i} x={it.x} y={it.y} width={it.w} height={it.h} rx={it.rx} fill={it.fill} stroke={isSel ? "#0f62fe" : it.stroke} strokeWidth={isSel ? 3 : it.sw}
            data-testid={testid} onClick={click} style={click ? { cursor: "pointer" } : undefined} role={click ? "button" : undefined} aria-label={click ? it.tip : undefined}>
            {it.tip && <title>{it.tip}</title>}
          </rect>
        );
      }
      case "text": return <text key={i} x={it.x} y={it.y} fontSize={it.size} fill={it.fill} fontWeight={it.bold ? 700 : 400} textAnchor={it.anchor} pointerEvents="none">{it.s}</text>;
      case "circle": return <circle key={i} cx={it.cx} cy={it.cy} r={it.r} fill={it.fill} />;
      case "path": return <polyline key={i} points={it.pts.map((p) => p.join(",")).join(" ")} fill="none" stroke={it.stroke} strokeWidth={it.sw} strokeLinejoin="round" />;
      case "poly": return <polygon key={i} points={it.pts.map((p) => p.join(",")).join(" ")} fill={it.fill} />;
    }
  };
  return (
    <div className="overflow-auto rounded-md bg-white p-2" data-testid="architecture-canvas">
      <svg viewBox={`0 0 ${scene.width} ${scene.height}`} width="100%" style={{ minWidth: Math.min(scene.width, 900), fontFamily: scene.font }} role="img" aria-label="Deployment architecture diagram">
        <rect width={scene.width} height={scene.height} fill="#ffffff" />
        {scene.items.map(render)}
      </svg>
    </div>
  );
}

export function ArchitectureView({ id, selected, onSelectHost }: { id: string; selected: string | null; onSelectHost: (id: string) => void }) {
  const [expand, setExpand] = useState<string[]>([]);
  const [collapse, setCollapse] = useState<string[]>([]);
  const q = useArchitecture(id, true, expand, collapse);
  const scene = q.data;
  const toggle = (key: string) => {
    const g = scene?.groups.find((x) => x.key === key);
    if (!g) return;
    if (g.collapsed) { setCollapse((c) => c.filter((k) => k !== key)); setExpand((e) => (e.includes(key) ? e : [...e, key])); }
    else { setExpand((e) => e.filter((k) => k !== key)); setCollapse((c) => (c.includes(key) ? c : [...c, key])); }
  };
  const groups = scene?.groups.filter((g) => g.toggle) ?? [];
  const allOpen = groups.length > 0 && groups.every((g) => !g.collapsed);
  const setAll = (open: boolean) => { const keys = groups.map((g) => g.key); setExpand(open ? keys : []); setCollapse(open ? [] : keys); };
  const qs = new URLSearchParams({ ...(expand.length ? { expand: expand.join(",") } : {}), ...(collapse.length ? { collapse: collapse.join(",") } : {}) });
  const dl = (fmt: "svg" | "png", target: string) => downloadUrl(`/api/assessments/${id}/deployment/architecture?${new URLSearchParams({ format: fmt, target, ...Object.fromEntries(qs) })}`);
  return (
    <div className="space-y-3" data-testid="architecture-view">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-xs text-muted-foreground">Connectors are drawn only from relationships declared in deployment.xml. Click a group to expand or collapse it.</p>
        <div className="ml-auto flex flex-wrap gap-2">
          {groups.length > 0 && <Button size="sm" variant="outline" onClick={() => setAll(!allOpen)}>{allOpen ? <Minimize2 /> : <Maximize2 />}{allOpen ? "Collapse all groups" : "Expand all groups"}</Button>}
          <Button size="sm" variant="outline" asChild><a href={dl("svg", "pptx")} download><Download />SVG</a></Button>
          <Button size="sm" variant="outline" asChild><a href={dl("png", "pptx")} download><Download />PNG</a></Button>
        </div>
      </div>
      {q.isLoading && <div className="card-surface p-6 text-sm text-muted-foreground">Building architecture view…</div>}
      {q.isError && <div className="card-surface p-6 text-sm text-sev-critical">The architecture view could not be built.</div>}
      {scene && (scene.groups.length ? <ArchitectureCanvas scene={scene} onToggle={toggle} onSelectHost={onSelectHost} selected={selected} /> : <div className="card-surface p-6 text-sm text-muted-foreground">No deployment information was found in the bundle.</div>)}
      {scene && (
        <div className="card-surface p-4" data-testid="architecture-summary">
          <div className="label-caps mb-2">Deployment architecture summary</div>
          <ul className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2 xl:grid-cols-3">{scene.summary.lines.map((l) => <li key={l} className="flex items-start gap-2"><span className="mt-2 size-1.5 shrink-0 rounded-full bg-primary" />{l}</li>)}</ul>
        </div>
      )}
    </div>
  );
}
