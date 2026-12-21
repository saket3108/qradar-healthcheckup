import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import { cn } from "@/lib/utils";
import { HOST_ORDER, HOST_STATUS, filterHosts, hostTitle, hostTypes } from "@/lib/hostData";
import type { HostDataEntry, HostDataStatus } from "@/types";

export const ENVIRONMENT = "environment";

/** Colour dot + text: a filled dot for known states, a ring for an uncertain package association. */
export function StatusDot({ status, className }: { status: HostDataStatus; className?: string }) {
  const m = HOST_STATUS[status];
  return <span aria-hidden="true" data-status={status} className={cn("inline-block size-2.5 shrink-0 rounded-full", className)} style={status === "UNKNOWN" ? { border: `2px solid ${m.color}` } : { backgroundColor: m.color }} />;
}

export function StatusLabel({ status }: { status: HostDataStatus }) {
  const m = HOST_STATUS[status];
  return <span className="inline-flex items-center gap-1.5 text-xs" title={m.label}><StatusDot status={status} /><span>{m.short}</span></span>;
}

export function HostLegend({ hosts }: { hosts: HostDataEntry[] }) {
  const order = HOST_ORDER.filter((s) => s !== "UNKNOWN" || hosts.some((h) => h.data_status === "UNKNOWN"));
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground" aria-label="Data availability legend" data-testid="host-legend">
      {order.map((s) => <li key={s} className="inline-flex items-center gap-1.5"><StatusDot status={s} className="size-2" />{HOST_STATUS[s].legend}</li>)}
    </ul>
  );
}

/** Searchable, filterable, keyboard-operable host picker (ARIA combobox + listbox).  Values are stable managed-host ids, never names. */
export function HostSelector({ hosts, value, onChange, environment, label = "Select Managed Host" }: {
  hosts: HostDataEntry[]; value: string; onChange: (id: string) => void; environment?: { label: string } | null; label?: string
}) {
  const uid = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [type, setType] = useState("all");
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null), input = useRef<HTMLInputElement>(null), trigger = useRef<HTMLButtonElement>(null), list = useRef<HTMLUListElement>(null);
  const types = useMemo(() => hostTypes(hosts), [hosts]);
  const dupNames = useMemo(() => { const c = new Map<string, number>(); hosts.forEach((h) => c.set((h.hostname ?? "").toLowerCase(), (c.get((h.hostname ?? "").toLowerCase()) ?? 0) + 1)); return c; }, [hosts]);
  const shown = useMemo(() => filterHosts(hosts, query, type), [hosts, query, type]);
  const showEnv = !!environment && !query.trim() && type === "all";
  const items: ({ id: string; env: true } | { id: string; env: false; h: HostDataEntry })[] = useMemo(
    () => [...(showEnv ? [{ id: ENVIRONMENT, env: true as const }] : []), ...shown.map((h) => ({ id: h.host_id, env: false as const, h }))], [showEnv, shown]);
  const sel = hosts.find((h) => h.host_id === value);
  const optId = (id: string) => `${uid}-opt-${id}`;

  useEffect(() => { setActive((a) => Math.min(a, Math.max(items.length - 1, 0))); }, [items.length]);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { if (root.current && !root.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);
  useEffect(() => { if (open) list.current?.querySelector<HTMLElement>(`[data-idx="${active}"]`)?.scrollIntoView?.({ block: "nearest" }); }, [active, open]);

  const openList = () => { const i = items.findIndex((x) => x.id === value); setActive(Math.max(i, 0)); setOpen(true); requestAnimationFrame(() => input.current?.focus()); };
  const close = (refocus = true) => { setOpen(false); if (refocus) trigger.current?.focus(); };
  const choose = (id: string) => { onChange(id); setOpen(false); setQuery(""); setType("all"); trigger.current?.focus(); };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, items.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Home") { e.preventDefault(); setActive(0); }
    else if (e.key === "End") { e.preventDefault(); setActive(Math.max(items.length - 1, 0)); }
    else if (e.key === "Enter") { e.preventDefault(); if (items[active]) choose(items[active].id); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "Tab") setOpen(false);
  };

  return (
    <div ref={root} className="relative" data-testid="host-selector">
      <label id={`${uid}-label`} className="label-caps mb-1.5 block">{label}</label>
      <button ref={trigger} type="button" aria-haspopup="listbox" aria-expanded={open} aria-labelledby={`${uid}-label ${uid}-trigger`} id={`${uid}-trigger`}
        onClick={() => (open ? close(false) : openList())} onKeyDown={(e) => { if (e.key === "ArrowDown" && !open) { e.preventDefault(); openList(); } }}
        className="flex h-10 w-full items-center gap-2 rounded-md border bg-background/60 px-3 text-left text-sm transition-colors hover:border-primary/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        {sel ? <><StatusDot status={sel.data_status} /><span className="truncate font-medium">{hostTitle(sel)}</span><span className="truncate text-muted-foreground">— {sel.host_type}</span><span className="ml-auto hidden shrink-0 text-xs text-muted-foreground sm:inline">{HOST_STATUS[sel.data_status].short}</span></>
          : <span className="truncate font-medium">{value === ENVIRONMENT && environment ? environment.label : "Select a host"}</span>}
        <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180", !sel && "ml-auto")} aria-hidden="true" />
      </button>
      {open && (
        <div className="absolute left-0 right-0 z-30 mt-1 rounded-lg border bg-card p-2 shadow-xl">
          <div className="flex gap-2">
            <div className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <input ref={input} role="combobox" aria-expanded="true" aria-controls={`${uid}-list`} aria-autocomplete="list" aria-label="Search hosts by name or IP address"
                aria-activedescendant={items[active] ? optId(items[active].id) : undefined} value={query} onChange={(e) => { setQuery(e.target.value); setActive(0); }} onKeyDown={onKey}
                placeholder="Search hostname or IP address" className="h-9 w-full rounded-md border bg-background/60 pl-8 pr-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" />
            </div>
            <select aria-label="Filter by host type" value={type} onChange={(e) => { setType(e.target.value); setActive(0); }} onKeyDown={(e) => { if (e.key === "Escape") close(); }}
              className="h-9 rounded-md border bg-background/60 px-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <option value="all">All host types</option>{types.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </div>
          <ul ref={list} id={`${uid}-list`} role="listbox" aria-label="Managed hosts" className="mt-2 max-h-72 overflow-y-auto" data-testid="host-listbox">
            {items.length === 0 && <li role="presentation" className="px-3 py-6 text-center text-sm text-muted-foreground">No managed host matches the search.</li>}
            {items.map((x, i) => {
              const selected = x.id === value;
              return (
                <li key={x.id} id={optId(x.id)} role="option" aria-selected={selected} data-idx={i} data-testid={`host-option-${x.id}`} onMouseEnter={() => setActive(i)} onClick={() => choose(x.id)}
                  className={cn("flex cursor-pointer items-center gap-2 rounded-md px-2.5 py-2 text-sm", i === active && "bg-muted", selected && "bg-primary/10 ring-1 ring-primary/40")}>
                  {x.env ? <><span className="size-2.5 shrink-0" aria-hidden="true" /><span className="font-medium">{environment!.label}</span></> : (() => {
                    const h = x.h, m = HOST_STATUS[h.data_status], dup = (dupNames.get((h.hostname ?? "").toLowerCase()) ?? 0) > 1;
                    return <>
                      <StatusDot status={h.data_status} />
                      <span className="min-w-0 flex-1 truncate" title={`${m.label}${h.reason ? ` - ${h.reason}` : ""}`}><span className="font-medium">{hostTitle(h)}</span> <span className="text-muted-foreground">— {h.host_type}</span>
                        {(h.ip || dup) && <span className="ml-2 font-mono text-[11px] text-muted-foreground">{h.ip ?? ""}{dup ? ` · id ${h.host_id}` : ""}</span>}</span>
                      <span className="shrink-0 text-[11px] text-muted-foreground">{m.short}</span>
                      {selected && <Check className="size-4 shrink-0 text-primary" aria-label="selected" />}
                    </>;
                  })()}
                </li>
              );
            })}
          </ul>
          <div className="mt-1.5 border-t px-1 pt-1.5 text-[11px] text-muted-foreground" aria-live="polite">{shown.length} of {hosts.length} managed hosts</div>
        </div>
      )}
    </div>
  );
}
