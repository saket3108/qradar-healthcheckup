import { useMemo, useState } from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend as RLegend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Activity, AlertTriangle, Cpu, Gauge as GaugeIcon, HardDrive, MemoryStick, Network as NetIcon, Stethoscope } from "lucide-react";
import { Async, Disclosure, EmptyState, KV, Kpi, PageHeader, RecoList, Section } from "@/components/common";
import { ChartTooltip, axisProps, gridProps } from "@/components/charts/ChartKit";
import { Meter, SemiGauge } from "@/components/charts/gauges";
import { PriorityBadge, SeverityBadge } from "@/components/ui/badges";
import { Select } from "@/components/ui/primitives";
import { Segmented } from "@/components/ui/tabs";
import { useAssessmentCtx } from "@/pages/AssessmentLayout";
import { usePerformance } from "@/lib/queries";
import { fmtBytes, fmtNum, sevColor, sevRank } from "@/lib/utils";
import type { DiskStat, IfaceStat, PerfAssessment, PerfDiagnostics, PerfHost, PerfProc, PerfState } from "@/types";

const hhmm = (ts: string | number) => { const d = new Date(String(ts)); return isNaN(d.getTime()) ? String(ts) : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); };
const C = { primary: "#4589ff", violet: "#8a3ffc", cyan: "#33b1ff", teal: "#08bdba", orange: "#ff832b", red: "#fa4d56", yellow: "#f1c21b", green: "#42be65" };
const GLOBAL = "Global";
const UNAVAILABLE = "Performance assessment unavailable. Required source data not found.";

const f1 = (v: number | null | undefined, d = 1, unit = "") => (v == null || !isFinite(v) ? "n/a" : `${v.toFixed(d)}${unit}`);
const tone = (v: number | null | undefined, w: number, hi: number, cr: number) => (v == null ? undefined : v >= cr ? "critical" : v >= hi ? "high" : v >= w ? "medium" : "ok");
const fsColor = (p: number) => (p >= 95 ? sevColor("critical") : p >= 85 ? sevColor("high") : p >= 75 ? sevColor("medium") : sevColor("ok"));
const VERDICT_TONE: Record<PerfState, string | undefined> = { unavailable: undefined, partial: "medium", healthy: "ok", warning: "medium", high: "high", critical: "critical" };
const hasPts = (rows: unknown[] | undefined, ...keys: string[]) => !!rows && rows.some((r) => keys.some((k) => (r as Record<string, unknown>)[k] != null));

function Grad({ id, color }: { id: string; color: string }) {
  return <defs><linearGradient id={id} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color} stopOpacity={0.45} /><stop offset="100%" stopColor={color} stopOpacity={0.02} /></linearGradient></defs>;
}

/** Shown instead of an empty chart: says exactly which source is missing. */
function NoData({ what, why }: { what: string; why?: string }) {
  return <EmptyState title={`No ${what} data`} description={why ?? "The source files for this metric are not in the bundle, so nothing is drawn rather than estimated."} />;
}

function Chart({ label, h = 240, children }: { label: string; h?: number; children: React.ReactElement }) {
  return <div style={{ height: h }} role="img" aria-label={label}><ResponsiveContainer>{children}</ResponsiveContainer></div>;
}

const xAxis = <XAxis dataKey="ts" tickFormatter={hhmm} {...axisProps} minTickGap={50} />;

/** Top-N processes: name, PID, CPU % and MEM % (average over every top snapshot in the bundle). */
function TopProcs({ rows, metric, showHost }: { rows: PerfProc[]; metric: "cpu" | "mem"; showHost?: boolean }) {
  const data = rows.slice(0, 10);
  if (!data.length) return <EmptyState title="No process data" description="No top / ps / pidstat output was found for this host." />;
  const max = Math.max(...data.map((d) => d[metric]), 1);
  return (
    <div className="overflow-x-auto" role="table" aria-label={`Top ${metric === "cpu" ? "CPU" : "memory"} processes`}>
      <table className="w-full text-xs">
        <thead><tr className="text-left text-muted-foreground"><th className="py-1 pr-2 font-medium">#</th><th className="pr-2 font-medium">Process</th>{showHost && <th className="pr-2 font-medium">Host</th>}<th className="pr-2 font-medium">PID</th><th className="pr-2 text-right font-medium">CPU %</th><th className="pr-2 text-right font-medium">MEM %</th><th className="w-20" /></tr></thead>
        <tbody>
          {data.map((d, i) => (
            <tr key={`${d.name}-${d.host ?? ""}-${i}`} className="border-t">
              <td className="py-1 pr-2 tabular-nums text-muted-foreground">{i + 1}</td>
              <td className="max-w-[170px] truncate pr-2 font-mono" title={d.full_command ?? d.name}>{d.name}</td>
              {showHost && <td className="pr-2 text-muted-foreground">{d.host}</td>}
              <td className="pr-2 tabular-nums">{d.pid ?? "—"}</td>
              <td className="pr-2 text-right tabular-nums">{d.cpu.toFixed(1)}</td>
              <td className="pr-2 text-right tabular-nums">{d.mem.toFixed(1)}{metric === "mem" && d.rss_kb ? <span className="ml-1 text-[10px] text-muted-foreground">({fmtBytes(d.rss_kb * 1024, 0)})</span> : null}</td>
              <td><div className="h-1.5 overflow-hidden rounded-full bg-muted"><div className="h-full rounded-full" style={{ width: `${(d[metric] / max) * 100}%`, background: `linear-gradient(90deg, ${C.primary}, ${C.violet})` }} /></div></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CpuSection({ h, global }: { h: PerfHost; global: boolean }) {
  const s = h.sar_summary.cpu, series = h.series.cpu ?? [];
  if (!s || !series.length) return <NoData what="CPU" why={h.coverage.cpu?.snapshot_only ? "Only a single top snapshot exists; a trend needs sar, dstat, vmstat or mpstat samples." : undefined} />;
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Kpi label="Avg CPU" value={f1(s.avg, 1, "%")} tone={tone(s.avg, 70, 85, 95)} icon={<Cpu />} sub={`${fmtNum(s.count)} samples`} />
        <Kpi label="Peak CPU" value={f1(s.max, 1, "%")} tone={tone(s.max, 70, 85, 95)} />
        <Kpi label="p95 CPU" value={f1(s.p95, 1, "%")} tone={tone(s.p95, 70, 85, 95)} />
        <Kpi label="I/O wait (avg)" value={f1(s.iowait_avg, 2, "%")} tone={tone(s.iowait_avg, 5, 10, 20)} sub={`peak ${f1(s.iowait_max, 1, "%")}`} />
        <Kpi label="Saturation" value={f1(s.saturation_pct, 1, "%")} sub="of samples ≥ 90% busy" tone={tone(s.saturation_pct, 10, 25, 50)} />
        <Kpi label="Steal / nice" value={`${f1(s.steal_avg, 2, "%")} / ${s.nice_reported ? f1(s.nice_avg, 2, "%") : "n/a"}`} sub={s.nice_reported ? undefined : "nice not reported by source"} />
      </div>
      <div className="grid gap-4 xl:grid-cols-[2fr_1fr]">
        <Section title="CPU utilisation trend" description={`User / system / I/O wait (stacked) · source ${s.source}`}>
          <Chart label="CPU utilisation trend" h={280}><AreaChart data={series} margin={{ left: -10, right: 8 }}>
            <Grad id="gu" color={C.primary} /><Grad id="gs" color={C.violet} /><Grad id="gw" color={C.orange} />
            <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} domain={[0, 100]} unit="%" />
            <Tooltip content={<ChartTooltip unit="%" labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            <ReferenceLine y={85} stroke={C.red} strokeDasharray="4 4" label={{ value: "85%", fill: C.red, fontSize: 10, position: "right" }} />
            <Area type="monotone" dataKey="user" name="User" stackId="1" stroke={C.primary} fill="url(#gu)" strokeWidth={1.5} connectNulls />
            <Area type="monotone" dataKey="system" name="System" stackId="1" stroke={C.violet} fill="url(#gs)" strokeWidth={1.5} connectNulls />
            <Area type="monotone" dataKey="iowait" name="I/O wait" stackId="1" stroke={C.orange} fill="url(#gw)" strokeWidth={1.5} connectNulls />
          </AreaChart></Chart>
        </Section>
        <Section title="Top 10 CPU processes" description={global ? "Across all hosts" : "Average over all top snapshots"}><TopProcs rows={h.top_cpu} metric="cpu" showHost={global} /></Section>
      </div>
    </div>
  );
}

function MemorySection({ h, global }: { h: PerfHost; global: boolean }) {
  const s = h.sar_summary.memory, sw = h.sar_summary.swap, series = h.series.memory ?? [];
  const m = h.memory;
  if (!s || !series.length) return <NoData what="memory" />;
  const swap = h.series.swap ?? [];
  const merged = series.map((p, i) => ({ ...p, swap: swap[i]?.used_pct ?? null }));
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Kpi label="Avg memory used" value={f1(s.avg, 1, "%")} icon={<MemoryStick />} tone={tone(s.avg, 75, 85, 95)} sub={`${fmtNum(s.count)} samples`} />
        <Kpi label="Peak memory" value={f1(s.max, 1, "%")} tone={tone(s.max, 75, 85, 95)} />
        <Kpi label="Page cache (avg)" value={f1(s.cache_pct_avg, 0, "%")} sub="reclaimable, not counted as used" />
        <Kpi label="Min available" value={f1(s.avail_pct_min, 0, "%")} />
        <Kpi label="Swap used (avg / max)" value={sw ? `${f1(sw.avg, 1, "%")} / ${f1(sw.max, 1, "%")}` : "n/a"} tone={sw ? tone(sw.max, 5, 30, 60) : undefined} />
        <Kpi label="Total RAM" value={s.total_kb ? fmtBytes(s.total_kb * 1024, 1) : m?.total ? fmtBytes(m.total, 1) : "n/a"} sub={s.total_derived ? s.total_source : m?.total ? "from free / meminfo" : undefined} />
      </div>
      <div className="grid gap-4 xl:grid-cols-[2fr_1fr]">
        <Section title="Memory utilisation trend" description={`Used (excl. cache) and page cache · pressure line at 85% · source ${s.source}`}>
          <Chart label="Memory utilisation trend" h={260}><ComposedChart data={merged} margin={{ left: -10, right: 8 }}>
            <Grad id="gm" color={C.teal} /><CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} domain={[0, 100]} unit="%" />
            <Tooltip content={<ChartTooltip unit="%" labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            <ReferenceLine y={85} stroke={C.red} strokeDasharray="4 4" label={{ value: "pressure", fill: C.red, fontSize: 10, position: "right" }} />
            <Area type="monotone" dataKey="used_pct" name="Memory used" stroke={C.teal} fill="url(#gm)" strokeWidth={2} connectNulls />
            <Line type="monotone" dataKey="cache_pct" name="Page cache" stroke={C.cyan} strokeWidth={1.5} dot={false} connectNulls />
          </ComposedChart></Chart>
        </Section>
        <Section title="Top 10 memory processes" description={global ? "Across all hosts" : "Average over all top snapshots"}><TopProcs rows={h.top_mem} metric="mem" showHost={global} /></Section>
      </div>
      {swap.length > 0 && (
        <Section title="Swap trend" description={sw?.total_kb ? `Swap size ${fmtBytes(sw.total_kb * 1024, 1)}` : undefined}>
          <Chart label="Swap usage" h={200}><AreaChart data={swap} margin={{ left: -10, right: 8 }}>
            <Grad id="gsw" color={C.yellow} /><CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} domain={[0, (max: number) => Math.max(5, Math.ceil(max))]} unit="%" />
            <Tooltip content={<ChartTooltip unit="%" labelFormatter={(x) => hhmm(x)} />} />
            <Area type="monotone" dataKey="used_pct" name="Swap used" stroke={C.yellow} fill="url(#gsw)" strokeWidth={2} connectNulls />
          </AreaChart></Chart>
        </Section>
      )}
    </div>
  );
}

function DiskSection({ h, global }: { h: PerfHost; global: boolean }) {
  const devs = Object.entries(h.disks);
  const [dev, setDev] = useState(devs[0]?.[0] ?? "");
  const d: DiskStat | undefined = h.disks[dev] ?? devs[0]?.[1];
  const fs = [...h.df].sort((a, b) => b.use_pct - a.use_pct);
  const top = h.top_disks ?? [];
  return (
    <div className="space-y-4">
      <div className="grid gap-4 xl:grid-cols-[1fr_2fr]">
        <Section title="Top 10 disk utilisation" description="Highest filesystem use first">
          {top.length === 0 ? <NoData what="filesystem" why="No df / diskUsage output was found." /> : (
            <div className="space-y-2">{top.map((f, i) => (
              <div key={`${f.host ?? ""}${f.mount}${i}`} className="grid grid-cols-[1fr_auto] items-center gap-2 text-xs">
                <span className="truncate font-mono" title={f.filesystem}>{global && f.host ? `${f.host}:` : ""}{f.mount}</span>
                <span className="tabular-nums font-semibold" style={{ color: fsColor(f.use_pct) }}>{f.use_pct.toFixed(0)}%</span>
                <Meter className="col-span-2" value={f.use_pct} color={fsColor(f.use_pct)} />
              </div>
            ))}</div>
          )}
        </Section>
        <Section title="Filesystems" description="Size, used, free and use % · warning ≥ 75%, high ≥ 85%, critical ≥ 95%">
          {fs.length === 0 ? <NoData what="filesystem" why={global ? "Select a host to see its filesystems." : "No df / diskUsage output was found."} /> : (
            <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th className="py-1 pr-2 font-medium">Mount</th><th className="pr-2 font-medium">Filesystem</th><th className="pr-2 text-right font-medium">Size</th><th className="pr-2 text-right font-medium">Used</th><th className="pr-2 text-right font-medium">Free</th><th className="text-right font-medium">Use %</th></tr></thead>
              <tbody>{fs.map((f) => (
                <tr key={f.mount} className="border-t"><td className="py-1 pr-2 font-mono">{f.mount}</td><td className="max-w-[200px] truncate pr-2 text-muted-foreground" title={f.filesystem}>{f.filesystem}</td><td className="pr-2 text-right tabular-nums">{fmtBytes(f.size_bytes)}</td><td className="pr-2 text-right tabular-nums">{fmtBytes(f.used_bytes)}</td><td className="pr-2 text-right tabular-nums">{fmtBytes(f.avail_bytes)}</td><td className="text-right font-semibold tabular-nums" style={{ color: fsColor(f.use_pct) }}>{f.use_pct.toFixed(0)}%</td></tr>
              ))}</tbody></table></div>
          )}
        </Section>
      </div>
      {d ? (
        <>
          <div className="flex items-center gap-2"><HardDrive className="size-4 text-muted-foreground" /><span className="text-sm text-muted-foreground">Device</span><Select aria-label="Disk device" value={dev} onChange={(e) => setDev(e.target.value)}>{devs.map(([k]) => <option key={k} value={k}>{k}</option>)}</Select><span className="text-xs text-muted-foreground">source {d.source} · {fmtNum(d.count)} samples</span></div>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
            <Kpi label="Read" value={`${fmtNum(d.read_kBps_avg, 0)} kB/s`} sub={`peak ${fmtNum(d.read_kBps_max, 0)}`} />
            <Kpi label="Write" value={`${fmtNum(d.write_kBps_avg, 0)} kB/s`} sub={`peak ${fmtNum(d.write_kBps_max, 0)}`} />
            <Kpi label="Read IOPS" value={f1(d.r_iops_avg, 1)} />
            <Kpi label="Write IOPS" value={f1(d.w_iops_avg, 1)} />
            <Kpi label="await (avg)" value={f1(d.await_avg, 2, " ms")} tone={d.await_avg == null ? undefined : d.await_avg >= 50 ? "critical" : d.await_avg >= 20 ? "high" : d.await_avg >= 10 ? "medium" : "ok"} sub={`p95 ${f1(d.await_p95, 1)} · max ${f1(d.await_max, 0)}`} />
            <Kpi label="%util (avg / max)" value={`${f1(d.util_avg, 1)} / ${f1(d.util_max, 0)}`} tone={tone(d.util_max, 75, 90, 98)} />
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <Section title="Read / write throughput" description="kB/s">
              <Chart label="Disk read and write throughput"><AreaChart data={d.series} margin={{ left: -6, right: 8 }}>
                <Grad id="gr" color={C.cyan} /><Grad id="gwr" color={C.violet} /><CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} />
                <Tooltip content={<ChartTooltip unit=" kB/s" labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
                <Area type="monotone" dataKey="read_kBps" name="Read" stroke={C.cyan} fill="url(#gr)" strokeWidth={1.5} connectNulls /><Area type="monotone" dataKey="write_kBps" name="Write" stroke={C.violet} fill="url(#gwr)" strokeWidth={1.5} connectNulls />
              </AreaChart></Chart>
            </Section>
            <Section title="IOPS" description="Read and write operations per second">
              <Chart label="Disk IOPS"><LineChart data={d.series} margin={{ left: -6, right: 8 }}>
                <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} /><Tooltip content={<ChartTooltip labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
                <Line type="monotone" dataKey="r_iops" name="Read IOPS" stroke={C.cyan} strokeWidth={1.5} dot={false} connectNulls /><Line type="monotone" dataKey="w_iops" name="Write IOPS" stroke={C.violet} strokeWidth={1.5} dot={false} connectNulls />
              </LineChart></Chart>
            </Section>
            <Section title="Latency and utilisation" description="await / r_await / w_await (ms) and %util">
              <Chart label="Disk latency and utilisation"><ComposedChart data={d.series} margin={{ left: -6, right: 8 }}>
                <CartesianGrid {...gridProps} />{xAxis}<YAxis yAxisId="l" {...axisProps} unit="ms" /><YAxis yAxisId="r" orientation="right" {...axisProps} domain={[0, 100]} unit="%" />
                <Tooltip content={<ChartTooltip labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
                <ReferenceLine yAxisId="l" y={20} stroke={C.red} strokeDasharray="4 4" />
                <Line yAxisId="l" type="monotone" dataKey="await" name="await" stroke={C.orange} strokeWidth={2} dot={false} connectNulls />
                <Line yAxisId="l" type="monotone" dataKey="r_await" name="r_await" stroke={C.cyan} strokeWidth={1} dot={false} connectNulls />
                <Line yAxisId="l" type="monotone" dataKey="w_await" name="w_await" stroke={C.violet} strokeWidth={1} dot={false} connectNulls />
                <Line yAxisId="r" type="monotone" dataKey="util" name="%util" stroke={C.primary} strokeWidth={1.5} dot={false} connectNulls />
              </ComposedChart></Chart>
            </Section>
            {global ? null : (h.fs_series && Object.keys(h.fs_series).length > 0) ? (
              <FsTrend h={h} />
            ) : null}
          </div>
          <Section title="Advanced disk metrics" description={`Device ${dev} · averages over the capture window`}>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
              {([["await", d.await_avg, "ms"], ["r_await", d.r_await_avg, "ms"], ["w_await", d.w_await_avg, "ms"], ["avgrq-sz", d.avgrq_sz, "sectors"], ["avgqu-sz", d.avgqu_sz, "requests"], ["svctm", d.svctm_avg, "ms"], ["%util", d.util_avg, "%"]] as const).map(([k, v, u]) => (
                <Kpi key={k} label={k} value={v == null ? "n/a" : fmtNum(v, 2)} sub={v == null ? "not reported by source" : u} />
              ))}
            </div>
          </Section>
        </>
      ) : <NoData what="disk I/O" why={global ? "Select a host to see per-device I/O." : "No iostat / sar -d output was found in this bundle."} />}
    </div>
  );
}

function FsTrend({ h }: { h: PerfHost }) {
  const mounts = Object.keys(h.fs_series);
  const [m, setM] = useState(mounts.includes("/store") ? "/store" : mounts[0]!);
  return (
    <Section title="Filesystem use trend" description="Use % over time" actions={<Select aria-label="Mount" value={m} onChange={(e) => setM(e.target.value)}>{mounts.map((k) => <option key={k} value={k}>{k}</option>)}</Select>}>
      <Chart label="Filesystem use trend"><LineChart data={h.fs_series[m]} margin={{ left: -6, right: 8 }}>
        <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} domain={[0, 100]} unit="%" /><Tooltip content={<ChartTooltip unit="%" labelFormatter={(l) => hhmm(l)} />} />
        <ReferenceLine y={85} stroke={C.red} strokeDasharray="4 4" /><Line type="stepAfter" dataKey="use_pct" name="Use" stroke={C.teal} strokeWidth={2} dot={false} />
      </LineChart></Chart>
    </Section>
  );
}

function NetworkSection({ h }: { h: PerfHost }) {
  const ifs = Object.entries(h.interfaces);
  const [ifn, setIfn] = useState(h.sar_summary.network?.primary_iface ?? ifs[0]?.[0] ?? "");
  const n: IfaceStat | undefined = h.interfaces[ifn] ?? ifs[0]?.[1];
  if (!n) return <NoData what="network" why="No sar -n, dstat, ifconfig or netstat output with traffic counters was found." />;
  const errs = n.error_counters, pkts = hasPts(n.series, "rx_pps", "tx_pps");
  const nc = Object.entries(h.net_counters ?? {});
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2"><NetIcon className="size-4 text-muted-foreground" /><span className="text-sm text-muted-foreground">Interface</span><Select aria-label="Network interface" value={ifn} onChange={(e) => setIfn(e.target.value)}>{ifs.map(([k]) => <option key={k} value={k}>{k}</option>)}</Select><span className="text-xs text-muted-foreground">source {n.source} · {fmtNum(n.count)} samples</span></div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Kpi label="Inbound (avg)" value={`${fmtBytes((n.rx_kBps_avg ?? 0) * 1024)}/s`} sub={`peak ${fmtBytes((n.rx_kBps_max ?? 0) * 1024)}/s`} />
        <Kpi label="Outbound (avg)" value={`${fmtBytes((n.tx_kBps_avg ?? 0) * 1024)}/s`} sub={`peak ${fmtBytes((n.tx_kBps_max ?? 0) * 1024)}/s`} />
        <Kpi label="Bandwidth (avg)" value={`${fmtNum((((n.rx_kBps_avg ?? 0) + (n.tx_kBps_avg ?? 0)) * 8) / 1000, 2)} Mbit/s`} sub="in + out" />
        <Kpi label="Packets in/out" value={pkts ? `${fmtNum(n.rx_pps_avg)} / ${fmtNum(n.tx_pps_avg)}` : "n/a"} sub={pkts ? "per second" : "not in source"} />
        <Kpi label="Errors (max)" value={errs ? fmtNum((n.rx_err_max ?? 0) + (n.tx_err_max ?? 0), 1) : "n/a"} tone={errs ? ((n.rx_err_max ?? 0) + (n.tx_err_max ?? 0) > 0 ? "high" : "ok") : undefined} sub={errs ? undefined : "counters not in bundle"} />
        <Kpi label="Drops (max)" value={errs ? fmtNum((n.rx_drop_max ?? 0) + (n.tx_drop_max ?? 0), 1) : "n/a"} tone={errs ? ((n.rx_drop_max ?? 0) + (n.tx_drop_max ?? 0) > 0 ? "critical" : "ok") : undefined} sub={errs ? undefined : "counters not in bundle"} />
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        <Section title="RX / TX throughput" description="kB/s">
          <Chart label="Network throughput"><AreaChart data={n.series} margin={{ left: -6, right: 8 }}>
            <Grad id="gi" color={C.teal} /><Grad id="go" color={C.primary} /><CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} />
            <Tooltip content={<ChartTooltip unit=" kB/s" labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            <Area type="monotone" dataKey="rx_kBps" name="RX" stroke={C.teal} fill="url(#gi)" strokeWidth={1.5} connectNulls /><Area type="monotone" dataKey="tx_kBps" name="TX" stroke={C.primary} fill="url(#go)" strokeWidth={1.5} connectNulls />
          </AreaChart></Chart>
        </Section>
        <Section title="Packets per second">
          {pkts ? <Chart label="Network packets"><LineChart data={n.series} margin={{ left: -6, right: 8 }}>
            <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} /><Tooltip content={<ChartTooltip unit=" pps" labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            <Line type="monotone" dataKey="rx_pps" name="Packets in" stroke={C.cyan} strokeWidth={1.5} dot={false} connectNulls /><Line type="monotone" dataKey="tx_pps" name="Packets out" stroke={C.violet} strokeWidth={1.5} dot={false} connectNulls />
          </LineChart></Chart> : <NoData what="packet-rate" why={`${n.source} does not report packet counts for this host.`} />}
        </Section>
        <Section title="Errors and drops" className="xl:col-span-2">
          {errs ? <Chart label="Network errors and drops" h={200}><LineChart data={n.series} margin={{ left: -6, right: 8 }}>
            <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} /><Tooltip content={<ChartTooltip labelFormatter={(l) => hhmm(l)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            <Line type="monotone" dataKey="rx_err" name="RX errors" stroke={C.orange} dot={false} connectNulls /><Line type="monotone" dataKey="tx_err" name="TX errors" stroke={C.yellow} dot={false} connectNulls />
            <Line type="monotone" dataKey="rx_drop" name="RX drops" stroke={C.red} dot={false} connectNulls /><Line type="monotone" dataKey="tx_drop" name="TX drops" stroke={C.violet} dot={false} connectNulls />
          </LineChart></Chart> : <NoData what="error / drop counter" why="The throughput source (dstat) has no error or drop counters; sar -n EDEV or ifconfig output is required to chart them." />}
          {nc.length > 0 && (
            <div className="mt-3 overflow-x-auto"><table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th className="py-1 font-medium">Interface (cumulative since boot)</th><th className="text-right font-medium">RX errors</th><th className="text-right font-medium">TX errors</th><th className="text-right font-medium">RX dropped</th><th className="text-right font-medium">TX dropped</th></tr></thead>
              <tbody>{nc.map(([k, c]) => <tr key={k} className="border-t"><td className="py-1 font-mono">{k}</td><td className="text-right tabular-nums">{fmtNum(c.rx_errors)}</td><td className="text-right tabular-nums">{fmtNum(c.tx_errors)}</td><td className="text-right tabular-nums">{fmtNum(c.rx_dropped)}</td><td className="text-right tabular-nums">{fmtNum(c.tx_dropped)}</td></tr>)}</tbody></table></div>
          )}
        </Section>
      </div>
    </div>
  );
}

function SystemSection({ h }: { h: PerfHost }) {
  const l = h.sar_summary.load, series = h.series.load ?? [], cores = h.hardware.cpus ?? 0;
  const sv = h.sar_summary.services, hd = h.sar_summary.httpd;
  const httpd = h.series.httpd ?? [], services = h.series.services ?? [];
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Kpi label="Load avg 1 / 5 / 15" value={l ? `${l.avg1.toFixed(1)} / ${l.avg5.toFixed(1)} / ${l.avg15.toFixed(1)}` : "n/a"} icon={<Activity />} sub={cores ? `${cores} cores` : "CPU core count not in bundle"} tone={l && cores && l.avg1 > cores ? "critical" : undefined} />
        <Kpi label="Load peak (1m)" value={l ? l.max1.toFixed(1) : "n/a"} />
        <Kpi label="Run queue max" value={l?.max_runq != null ? fmtNum(l.max_runq) : "n/a"} />
        <Kpi label="httpd (avg / peak)" value={hd ? `${hd.avg.toFixed(0)} / ${hd.max}` : h.httpd_count != null ? String(h.httpd_count) : "n/a"} tone={hd ? tone(hd.p95, 40, 80, 150) : undefined} sub={hd ? `latest ${hd.latest}` : undefined} />
        <Kpi label="Tomcat (avg in top 10)" value={sv ? sv.tomcat_avg.toFixed(2) : "n/a"} />
        <Kpi label="QRadar svc (avg in top 10)" value={sv ? sv.qradar_avg.toFixed(2) : "n/a"} />
      </div>
      <div className="grid gap-4 xl:grid-cols-2">
        <Section title="System load" description="1, 5 and 15 minute load averages">
          {series.length ? <Chart label="Load average"><LineChart data={series} margin={{ left: -10, right: 8 }}>
            <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} /><Tooltip content={<ChartTooltip labelFormatter={(x) => hhmm(x)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            {cores > 0 && <ReferenceLine y={cores} stroke={C.red} strokeDasharray="4 4" label={{ value: `${cores} cores`, fill: C.red, fontSize: 10, position: "right" }} />}
            <Line type="monotone" dataKey="l1" name="1 min" stroke={C.primary} strokeWidth={2} dot={false} connectNulls /><Line type="monotone" dataKey="l5" name="5 min" stroke={C.violet} strokeWidth={1.5} dot={false} connectNulls /><Line type="monotone" dataKey="l15" name="15 min" stroke={C.cyan} strokeWidth={1.5} dot={false} connectNulls />
          </LineChart></Chart> : <NoData what="load average" />}
        </Section>
        <Section title="httpd process count" description="Historical trend (average per bucket)">
          {httpd.length ? <Chart label="httpd process count"><AreaChart data={httpd} margin={{ left: -10, right: 8 }}>
            <Grad id="gh" color={C.orange} /><CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} /><Tooltip content={<ChartTooltip labelFormatter={(x) => hhmm(x)} />} />
            <Area type="monotone" dataKey="count" name="httpd" stroke={C.orange} fill="url(#gh)" strokeWidth={2} connectNulls /><Line type="monotone" dataKey="count_max" name="peak" stroke={C.red} strokeWidth={1} dot={false} connectNulls />
          </AreaChart></Chart> : <NoData what="httpd count" why="No httpd_count log was found for this host." />}
        </Section>
        <Section title="Tomcat / QRadar service presence" description={sv?.note ?? "Average number of instances in the top-10 process lists"} className="xl:col-span-2">
          {services.length ? <Chart label="Service counts" h={200}><LineChart data={services} margin={{ left: -10, right: 8 }}>
            <CartesianGrid {...gridProps} />{xAxis}<YAxis {...axisProps} /><Tooltip content={<ChartTooltip labelFormatter={(x) => hhmm(x)} />} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
            <Line type="monotone" dataKey="httpd" name="httpd" stroke={C.orange} dot={false} connectNulls /><Line type="monotone" dataKey="tomcat" name="Tomcat" stroke={C.green} dot={false} connectNulls /><Line type="monotone" dataKey="qradar" name="QRadar services" stroke={C.primary} dot={false} connectNulls />
          </LineChart></Chart> : <NoData what="service" />}
        </Section>
      </div>
    </div>
  );
}

function DiagnosticsSection({ d, h }: { d: PerfDiagnostics | null; h: PerfHost }) {
  if (!d) return <NoData what="diagnostics" />;
  const kv: [string, number | string][] = [
    ["Performance files found", d.performance_files_found], ["SAR files found / parsed", `${d.sar_files_found} / ${d.sar_files_parsed}`],
    ["CPU records parsed", d.cpu_records], ["Memory records parsed", d.memory_records], ["Disk records parsed", d.disk_records], ["Network records parsed", d.network_records],
    ["Process records parsed", d.process_records], ["Hosts with data", d.hosts_with_data],
  ];
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{kv.map(([k, v]) => <Kpi key={k} label={k} value={typeof v === "number" ? fmtNum(v) : v} />)}</div>
      {d.sar_binary_unparsed > 0 && <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">{d.sar_binary_unparsed} binary sysstat (sa) file(s) were found but cannot be read directly. Convert them with <code>sar -f</code> and re-upload.</div>}
      <Section title="Parser inventory" description={`${fmtNum(d.records_found)} records found · ${fmtNum(d.records_parsed)} parsed · ${fmtNum(d.records_rejected)} rejected`}>
        <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="text-left text-muted-foreground"><th className="py-1 pr-2 font-medium">Host</th><th className="pr-2 font-medium">Source found</th><th className="pr-2 text-right font-medium">Files</th><th className="pr-2 text-right font-medium">Records found</th><th className="pr-2 text-right font-medium">Records parsed</th><th className="text-right font-medium">Records rejected</th></tr></thead>
          <tbody>{d.inventory.map((r, i) => <tr key={i} className="border-t"><td className="py-1 pr-2">{r.host}</td><td className="pr-2">{r.source}</td><td className="pr-2 text-right tabular-nums">{r.parsed_files}/{r.files}</td><td className="pr-2 text-right tabular-nums">{fmtNum(r.found)}</td><td className="pr-2 text-right tabular-nums">{fmtNum(r.parsed)}</td><td className="text-right tabular-nums" style={{ color: r.rejected ? sevColor("medium") : undefined }}>{fmtNum(r.rejected)}</td></tr>)}</tbody></table></div>
        {d.inventory.length === 0 && <NoData what="parsed" why="No performance source was recognised in this bundle." />}
      </Section>
      <div className="grid gap-4 xl:grid-cols-2">
        <Section title="Candidate locations searched" description="Discovery is recursive; these are the well-known QRadar / sysstat locations">
          <div className="space-y-1 text-xs">{d.locations.map((l) => <div key={l.location} className="flex items-center justify-between border-b py-1"><span className="font-mono">{l.location}</span><span className={l.present ? "text-foreground" : "text-muted-foreground"}>{l.present ? `${l.files} file(s)` : "not present"}</span></div>)}</div>
        </Section>
        <Section title="Selected host" description={`${h.identity.hostname}${h.role ? ` · ${h.role}` : ""}`}>
          <div className="space-y-1 text-xs">
            {Object.entries(h.sources ?? {}).map(([k, v]) => <div key={k} className="flex items-center justify-between border-b py-1"><span className="capitalize">{k}</span><span className="font-mono text-muted-foreground">{v}</span></div>)}
            {Object.keys(h.sources ?? {}).length === 0 && <div className="text-muted-foreground">No metric source was parsed for this host.</div>}
            {h.span && <div className="pt-2 text-muted-foreground">Window {hhmm(h.span.start)} → {hhmm(h.span.end)} ({h.span.days} days){h.tz?.labels.length ? ` · source time zone ${h.tz.labels.join("/")}` : ""}{h.tz?.assumed_utc ? " (assumed UTC)" : ""}</div>}
          </div>
        </Section>
      </div>
      {d.parser_errors.length > 0 && <Section title="Parser errors"><ul className="list-disc pl-5 text-xs">{d.parser_errors.map((e, i) => <li key={i}>{e}</li>)}</ul></Section>}
    </div>
  );
}

function AssessmentList({ items, state }: { items: PerfAssessment[]; state: PerfState }) {
  const [open, setOpen] = useState<string | null>(null);
  const [filter, setFilter] = useState("issues");
  const rows = useMemo(() => items.filter((a) => filter === "all" || (a.severity !== "ok" && a.severity !== "info")).sort((a, b) => sevRank(a.severity) - sevRank(b.severity) || a.label.localeCompare(b.label)), [items, filter]);
  const empty = state === "unavailable"
    ? { title: "Performance assessment unavailable", description: UNAVAILABLE }
    : state === "partial"
      ? { title: "Insufficient data to confirm health", description: "No issues were found in the data that exists, but CPU or memory could not be measured." }
      : { title: "No performance issues detected", description: "All measured metrics are within thresholds." };
  return (
    <Section title="Performance AI assessment" description="Finding, risk, root cause, recommendation and priority for every metric." actions={<Segmented layoutId="pa-filter" value={filter} onChange={setFilter} items={[{ key: "issues", label: "Issues" }, { key: "all", label: "All metrics" }]} />}>
      {rows.length === 0 ? <EmptyState title={empty.title} description={empty.description} /> : (
        <div className="space-y-2">{rows.map((a) => (
          <Disclosure key={a.key} open={open === a.key} onToggle={() => setOpen(open === a.key ? null : a.key)}
            header={<div className="flex flex-wrap items-center gap-2.5"><SeverityBadge severity={a.severity === "ok" || a.severity === "info" ? "low" : a.severity} /><PriorityBadge priority={a.priority} /><span className="text-sm font-medium">{a.label}</span><span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[11px]">{a.host}</span>{a.status === "unavailable" && <span className="rounded bg-muted px-1.5 py-0.5 text-[11px]">unavailable</span>}<span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">{a.finding}</span></div>}>
            <div className="grid gap-5 lg:grid-cols-2">
              <div className="space-y-3.5"><KV label="Finding">{a.finding}</KV><KV label="Risk">{a.risk}</KV><KV label="Impact">{a.impact}</KV><KV label="Root cause">{a.root_cause}</KV></div>
              <div className="space-y-3.5"><KV label="Recommendation"><RecoList items={a.recommendation} /></KV><KV label="Threshold">{a.threshold}</KV><KV label="IBM best practice">{a.best_practice}</KV></div>
            </div>
          </Disclosure>
        ))}</div>
      )}
    </Section>
  );
}

const hostLabel = (n: string, h: PerfHost) => (n === GLOBAL ? "Global (all hosts)" : h.role ? `${n} — ${h.role}` : n);

export default function Performance() {
  const { id } = useAssessmentCtx();
  const q = usePerformance(id, true);
  const [host, setHost] = useState("");
  const [tab, setTab] = useState("cpu");
  return (
    <div>
      <PageHeader title="Performance Analysis" description="System resource utilisation from SAR, systemStabMon (dstat / vmstat / iostat / top), df and related data collected on every managed host." />
      <Async q={q} rows={3}>
        {(d) => {
          const all: Record<string, PerfHost> = d.fleet ? { [GLOBAL]: d.fleet, ...d.hosts } : { ...d.hosts };
          const names = Object.keys(all);
          if (!names.length) {
            return (
              <div className="space-y-6">
                <EmptyState title="Performance assessment unavailable" description={UNAVAILABLE} icon={<AlertTriangle />} />
                {d.diagnostics && <Section title="Diagnostics"><DiagnosticsSection d={d.diagnostics} h={{ identity: { hostname: "—", ip: null }, sources: {}, files: {} } as PerfHost} /></Section>}
              </div>
            );
          }
          const name = names.includes(host) ? host : names[0]!;
          const h = all[name]!;
          const isGlobal = name === GLOBAL;
          const hostAssess = isGlobal ? d.assessments : d.assessments.filter((a) => a.host === name);
          const v = h.verdict;
          const cpu = h.sar_summary.cpu, mem = h.sar_summary.memory;
          const cores = h.hardware.cpus;
          return (
            <div className="space-y-6">
              <div className="grid gap-4 lg:grid-cols-[auto_1fr]">
                <div className="card-surface flex flex-col items-center gap-2 p-4">
                  <Select aria-label="Host" value={name} onChange={(e) => setHost(e.target.value)} className="w-full">{names.map((n) => <option key={n} value={n}>{hostLabel(n, all[n]!)}</option>)}</Select>
                  <SemiGauge size={200} value={cpu?.avg ?? null} label="CPU utilisation (avg)" sublabel={isGlobal ? `${h.hosts?.length ?? 0} hosts` : `${cores ? `${cores} cores` : "core count not in bundle"}${h.identity.ip ? ` · ${h.identity.ip}` : ""}`} warn={70} crit={95} />
                </div>
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Kpi label="Host posture" value={<span style={{ color: VERDICT_TONE[v.state] ? `hsl(var(--${VERDICT_TONE[v.state]}))` : undefined }}>{v.label}</span>} icon={<GaugeIcon />} sub={v.state === "unavailable" ? UNAVAILABLE : v.message} />
                  <Kpi label="Memory" value={mem?.total_kb ? fmtBytes(mem.total_kb * 1024, 0) : h.hardware.memory_bytes ? fmtBytes(h.hardware.memory_bytes, 0) : "n/a"} sub={mem ? `${mem.avg.toFixed(0)}% avg used${mem.total_derived ? " · size derived" : ""}` : undefined} />
                  <Kpi label="Storage" value={h.hardware.disk_bytes ? fmtBytes(h.hardware.disk_bytes, 0) : "n/a"} sub={isGlobal ? undefined : `${h.df.length} filesystems`} />
                  <Kpi label="Samples" value={fmtNum(h.samples.cpu ?? 0)} sub={h.span ? `${h.span.days} days · ${hhmm(h.span.start)} → ${hhmm(h.span.end)}` : h.identity.ip ?? undefined} />
                </div>
              </div>
              {(v.state === "unavailable" || v.state === "partial") && (
                <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm" role="alert"><AlertTriangle className="mt-0.5 size-4 shrink-0" /><span>{v.state === "unavailable" ? UNAVAILABLE : v.message}</span></div>
              )}
              {h.tz && !isGlobal && h.tz.labels.length > 1 && <div className="text-xs text-muted-foreground">Source clock changed between {h.tz.labels.join(" and ")} (daylight-saving); all timestamps are normalised to UTC offsets and shown in your local time.</div>}
              <Segmented layoutId="perf-tab" value={tab} onChange={setTab} items={[{ key: "cpu", label: "CPU", icon: <Cpu /> }, { key: "mem", label: "Memory", icon: <MemoryStick /> }, { key: "disk", label: "Disk", icon: <HardDrive /> }, { key: "net", label: "Network", icon: <NetIcon /> }, { key: "sys", label: "Load & services", icon: <Activity /> }, { key: "diag", label: "Diagnostics", icon: <Stethoscope /> }]} />
              {tab === "cpu" && <CpuSection h={h} global={isGlobal} />}{tab === "mem" && <MemorySection h={h} global={isGlobal} />}{tab === "disk" && <DiskSection key={name} h={h} global={isGlobal} />}{tab === "net" && <NetworkSection key={name} h={h} />}{tab === "sys" && <SystemSection h={h} />}{tab === "diag" && <DiagnosticsSection d={d.diagnostics} h={h} />}
              <AssessmentList items={hostAssess} state={v.state} />
              {Object.keys(d.hosts).length > 1 && (
                <Section title="Fleet comparison" description="Average CPU and memory utilisation across hosts"><Chart label="Fleet comparison" h={260}><BarChart data={Object.keys(d.hosts).map((n) => ({ name: n, cpu: d.hosts[n]!.sar_summary.cpu?.avg ?? null, memory: d.hosts[n]!.sar_summary.memory?.avg ?? null }))} margin={{ left: -10 }}>
                  <CartesianGrid {...gridProps} /><XAxis dataKey="name" {...axisProps} /><YAxis {...axisProps} domain={[0, 100]} unit="%" /><Tooltip content={<ChartTooltip unit="%" />} cursor={{ fill: "hsl(var(--accent))" }} /><RLegend iconType="circle" wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="cpu" name="CPU" fill={C.primary} radius={[6, 6, 0, 0]}>{Object.keys(d.hosts).map((n, i) => <Cell key={i} fill={n === name || isGlobal ? C.primary : `${C.primary}88`} />)}</Bar><Bar dataKey="memory" name="Memory" fill={C.teal} radius={[6, 6, 0, 0]} />
                </BarChart></Chart></Section>
              )}
            </div>
          );
        }}
      </Async>
    </div>
  );
}
