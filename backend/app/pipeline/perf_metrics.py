"""Performance metric model: canonical samples -> time-bucketed series + statistics (per host and fleet-wide).

All timestamps are converted to UTC epoch seconds when the source printed a time-zone label that we can resolve
(``IST``/``EDT``/...); labelless sources (sar text) are assumed UTC and the host is flagged ``tz_assumed``.
Statistics (avg / min / max / p95) are computed on the *raw* samples; the series handed to the UI/reports are
bucket means (+ bucket peaks for CPU) so a multi-day history stays small without hiding spikes.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from app.parsers import perfdata as P
from app.parsers.common import percentile

UTC = timezone.utc
TARGET_POINTS = 300

# source priority per metric class (first source that has samples wins; others are kept only for the inventory)
PRIORITY = {
    "cpu": ("sar", "mpstat", "dstat", "vmstat_csv", "vmstat"),
    "mem": ("sar", "dstat", "vmstat_csv", "vmstat"),
    "swap": ("sar", "dstat", "vmstat_csv", "vmstat"),
    "load": ("sar", "uptime_csv", "dstat"),
    "disk": ("sar", "iostat_csv", "iostat", "dstat"),
    "net": ("sar", "dstat"),
}


# ---------------------------------------------------------------------------------------------------------------------
def epoch(iso: str | None, tz: str | None) -> float | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is None:
        off = P.tz_offset_minutes(tz)
        dt = dt.replace(tzinfo=UTC)
        if off:
            dt -= timedelta(minutes=off)
    return dt.timestamp()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat()


def _r(v: float | None, n: int = 3) -> float | None:
    return None if v is None else round(v, n)


def stats(vals: Iterable[float | None]) -> dict[str, float] | None:
    v = [x for x in vals if x is not None]
    if not v:
        return None
    return {"avg": sum(v) / len(v), "min": min(v), "max": max(v), "p95": percentile(v, 0.95), "count": len(v)}


def bucket_size(rows: list[dict[str, Any]], target: int = TARGET_POINTS) -> int:
    ts = [r["t"] for r in rows if r.get("t") is not None]
    if len(ts) < 2:
        return 60
    return max(60, int(math.ceil((max(ts) - min(ts)) / target / 60.0)) * 60)


def bucketize(rows: list[dict[str, Any]], fields: Iterable[str], bucket: int, max_fields: Iterable[str] = (),
              sum_fields: Iterable[str] = ()) -> list[dict[str, Any]]:
    fields, max_fields, sum_fields = list(fields), list(max_fields), set(sum_fields)
    acc: dict[int, dict[str, Any]] = {}
    for r in rows:
        t = r.get("t")
        if t is None:
            continue
        a = acc.setdefault(int(t // bucket), {"n": defaultdict(int), "s": defaultdict(float), "m": {}})
        for f in fields:
            v = r.get(f)
            if v is not None:
                a["n"][f] += 1
                a["s"][f] += v
        for f in max_fields:
            v = r.get(f)
            if v is not None and (f not in a["m"] or v > a["m"][f]):
                a["m"][f] = v
    out = []
    for k in sorted(acc):
        a = acc[k]
        rec: dict[str, Any] = {"ts": iso(k * bucket)}
        for f in fields:
            rec[f] = _r(a["s"][f] / a["n"][f]) if a["n"][f] else None
        for f in max_fields:
            rec[f"{f}_max"] = _r(a["m"].get(f))
        out.append(rec)
    return out


def _span(rows_lists: Iterable[list[dict[str, Any]]]) -> tuple[float | None, float | None]:
    ts = [r["t"] for rows in rows_lists for r in rows if r.get("t") is not None]
    return (min(ts), max(ts)) if ts else (None, None)


# ---------------------------------------------------------------------------------------------------------------------
class HostSamples:
    """Canonical raw samples of one host, grouped by metric class and source."""

    def __init__(self, label: str = "") -> None:
        self.label = label
        self.cpu: dict[str, list[dict]] = defaultdict(list)
        self.mem: dict[str, list[dict]] = defaultdict(list)
        self.swap: dict[str, list[dict]] = defaultdict(list)
        self.load: dict[str, list[dict]] = defaultdict(list)
        self.disk: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
        self.net: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
        self.httpd: list[dict] = []
        self.fs_latest: list[dict] = []
        self.fs_latest_ts: str | None = None
        self.fs_series: dict[str, list[dict]] = {}
        self.agg_cpu = P.ProcessAggregator()
        self.agg_mem = P.ProcessAggregator()
        self.counters: dict[str, dict[str, Any]] = {}
        self.cores: set[int] = set()
        self.cpus_banner: int | None = None
        self.tz_labels: set[str] = set()
        self.tz_assumed = False
        self.undated: Counter = Counter()
        self.total_hint_kb: float | None = None          # RAM total from free/meminfo/top when the sampler omits it
        self.total_hint_src: str | None = None

    # -- ingestion -------------------------------------------------------------------------------------------------
    def _t(self, rec: dict[str, Any]) -> float | None:
        tz = rec.get("tz")
        if tz:
            self.tz_labels.add(tz)
        t = epoch(rec.get("ts"), tz)
        if t is not None and P.tz_offset_minutes(tz) is None:
            self.tz_assumed = True
        return t

    def add_dstat(self, rows: list[dict]) -> None:
        for r in rows:
            t = self._t(r)
            if t is None:
                continue
            self.cpu["dstat"].append({"t": t, "user": r["user"], "system": r["system"], "idle": r["idle"], "iowait": r["iowait"], "steal": r["steal"]})
            tot = r["mem_used_kb"] + r["mem_free_kb"] + r["mem_buff_kb"] + r["mem_cache_kb"]
            self.mem["dstat"].append({"t": t, "used_kb": r["mem_used_kb"], "free_kb": r["mem_free_kb"], "buff_kb": r["mem_buff_kb"],
                                      "cache_kb": r["mem_cache_kb"], "total_kb": tot, "derived_total": True})
            su, sf = r["swap_used_bytes"] / 1024.0, r["swap_free_bytes"] / 1024.0
            self.swap["dstat"].append({"t": t, "used_kb": su, "total_kb": su + sf})
            self.load["dstat"].append({"t": t, "l1": r["l1"], "l5": r["l5"], "l15": r["l15"], "runq": r["procs_run"], "blocked": r["procs_blk"]})
            self.net["dstat"]["all"].append({"t": t, "rx_kBps": r["net_rx_Bps"] / 1024.0, "tx_kBps": r["net_tx_Bps"] / 1024.0})
            self.disk["dstat"]["all"].append({"t": t, "read_kBps": r["disk_read_kBps"], "write_kBps": r["disk_write_kBps"]})

    def add_vmstat(self, rows: list[dict], source: str) -> None:
        for r in rows:
            t = self._t(r)
            if t is None:
                self.undated[source] += 1
                continue
            self.cpu[source].append({"t": t, "user": r.get("user"), "system": r.get("system"), "idle": r.get("idle"),
                                     "iowait": r.get("iowait"), "steal": r.get("steal")})
            self.mem[source].append({"t": t, "free_kb": r.get("mem_free_kb"), "buff_kb": r.get("mem_buff_kb"), "cache_kb": r.get("mem_cache_kb")})
            self.swap[source].append({"t": t, "used_kb": r.get("swap_used_kb"), "si": r.get("si"), "so": r.get("so")})
            self.load[source].append({"t": t, "runq": r.get("procs_run"), "blocked": r.get("procs_blk")})

    def add_uptime(self, rows: list[dict]) -> None:
        for r in rows:
            t = self._t(r)
            if t is not None:
                self.load["uptime_csv"].append({"t": t, "l1": r["l1"], "l5": r["l5"], "l15": r["l15"]})

    def add_httpd(self, rows: list[dict]) -> None:
        for r in rows:
            t = self._t(r)
            if t is not None:
                self.httpd.append({"t": t, "count": r["count"]})

    def add_iostat(self, rows: list[dict], source: str) -> None:
        for r in rows:
            t = self._t(r)
            if t is None:
                self.undated[source] += 1
                continue
            if r.get("since_boot"):
                continue                                   # first `iostat` block is an average since boot, not a sample
            rec = {k: r.get(k) for k in ("r_iops", "w_iops", "read_kBps", "write_kBps", "await", "r_await", "w_await", "avgrq", "avgqu", "svctm", "util")}
            rec["t"] = t
            if rec["r_iops"] is not None and rec["w_iops"] is not None:
                rec["tps"] = rec["r_iops"] + rec["w_iops"]
            self.disk[source][r["device"]].append(rec)

    def add_disk_usage(self, d: dict[str, Any]) -> None:
        if d["latest"] and (self.fs_latest_ts is None or (d["latest_ts"] or "") >= self.fs_latest_ts):
            self.fs_latest, self.fs_latest_ts = d["latest"], d["latest_ts"]
        for m, pts in d["series"].items():
            self.fs_series.setdefault(m, []).extend(pts)

    def add_sar(self, series: dict[str, list[dict]], cpus: int | None, source: str = "sar") -> None:
        self.cpus_banner = self.cpus_banner or cpus
        for r in series.get("cpu", []):
            t = epoch(r["ts"], None)
            self.tz_assumed = True
            cpu_id = r.get("CPU")
            if cpu_id not in ("all", None, -1.0):
                if isinstance(cpu_id, (int, float)):
                    self.cores.add(int(cpu_id))
                continue
            self.cpu[source].append({"t": t, "user": r.get("%user"), "nice": r.get("%nice"), "system": r.get("%system"),
                                     "iowait": r.get("%iowait"), "steal": r.get("%steal"), "idle": r.get("%idle")})
        for r in series.get("memory", []):
            t = epoch(r["ts"], None)
            free, used = r.get("kbmemfree"), r.get("kbmemused")
            tot = (free or 0) + (used or 0) or None
            avail = r.get("kbavail")
            buff, cache = r.get("kbbuffers"), r.get("kbcached")
            real_used = (tot - avail) if (tot and avail is not None) else ((used - (buff or 0) - (cache or 0)) if used is not None else None)
            self.mem[source].append({"t": t, "used_kb": real_used, "free_kb": free, "buff_kb": buff, "cache_kb": cache, "avail_kb": avail,
                                     "total_kb": tot})
        for r in series.get("swap", []):
            used, free = r.get("kbswpused"), r.get("kbswpfree")
            self.swap[source].append({"t": epoch(r["ts"], None), "used_kb": used, "total_kb": (used + free) if used is not None and free is not None else None})
        paging = {r["ts"]: r for r in series.get("paging", [])}
        if paging and self.swap[source]:
            for srow, raw in zip(self.swap[source], series.get("swap", [])):
                pg = paging.get(raw["ts"])
                if pg:
                    srow["si"], srow["so"] = pg.get("pswpin/s"), pg.get("pswpout/s")
        for r in series.get("load", []):
            self.load[source].append({"t": epoch(r["ts"], None), "l1": r.get("ldavg-1"), "l5": r.get("ldavg-5"), "l15": r.get("ldavg-15"),
                                      "runq": r.get("runq-sz"), "tasks": r.get("plist-sz")})
        net: dict[tuple[str, str], dict] = {}
        for r in series.get("net", []):
            iface = str(r.get("IFACE"))
            rx = r.get("rxkB/s") if r.get("rxkB/s") is not None else (r["rxbyt/s"] / 1024.0 if r.get("rxbyt/s") is not None else None)
            tx = r.get("txkB/s") if r.get("txkB/s") is not None else (r["txbyt/s"] / 1024.0 if r.get("txbyt/s") is not None else None)
            net[(iface, r["ts"])] = {"t": epoch(r["ts"], None), "rx_kBps": rx, "tx_kBps": tx, "rx_pps": r.get("rxpck/s"), "tx_pps": r.get("txpck/s")}
        for r in series.get("neterr", []):
            rec = net.setdefault((str(r.get("IFACE")), r["ts"]), {"t": epoch(r["ts"], None)})
            rec.update(rx_err=r.get("rxerr/s"), tx_err=r.get("txerr/s"), rx_drop=r.get("rxdrop/s"), tx_drop=r.get("txdrop/s"), coll=r.get("coll/s"))
        for (iface, _), rec in net.items():
            if iface != "lo":
                self.net[source][iface].append(rec)
        for r in series.get("disk", []):
            rd = r["rkB/s"] if r.get("rkB/s") is not None else (r["rd_sec/s"] / 2 if r.get("rd_sec/s") is not None else None)
            wr = r["wkB/s"] if r.get("wkB/s") is not None else (r["wr_sec/s"] / 2 if r.get("wr_sec/s") is not None else None)
            self.disk[source][str(r.get("DEV"))].append({
                "t": epoch(r["ts"], None), "tps": r.get("tps"), "read_kBps": rd, "write_kBps": wr, "await": r.get("await"),
                "r_await": r.get("r_await"), "w_await": r.get("w_await"), "avgrq": r.get("avgrq-sz", r.get("areq-sz")),
                "avgqu": r.get("avgqu-sz", r.get("aqu-sz")), "svctm": r.get("svctm"), "util": r.get("%util")})

    # -- selection -------------------------------------------------------------------------------------------------
    def finalize(self) -> "HostSamples":
        """Sort every sample list by time and drop duplicate timestamps (a rotated file can overlap its neighbour)."""
        def clean(rows: list[dict]) -> None:
            if not rows:
                return
            rows.sort(key=lambda r: r["t"])
            out, last = [], None
            for r in rows:
                if r["t"] != last:
                    out.append(r)
                    last = r["t"]
            rows[:] = out
        for store in (self.cpu, self.mem, self.swap, self.load):
            for rows in store.values():
                rows[:] = [r for r in rows if r.get("t") is not None]
                clean(rows)
        for store in (self.disk, self.net):
            for devs in store.values():
                for rows in devs.values():
                    rows[:] = [r for r in rows if r.get("t") is not None]
                    clean(rows)
        clean(self.httpd)
        return self

    def _pick(self, store: dict, cls: str) -> tuple[str | None, Any]:
        for s in PRIORITY[cls]:
            if store.get(s):
                return s, store[s]
        for s, v in store.items():                      # e.g. the synthetic "fleet" source
            if v:
                return s, v
        return None, None

    def n_samples(self) -> dict[str, int]:
        out = {}
        for cls, store in (("cpu", self.cpu), ("memory", self.mem), ("swap", self.swap), ("load", self.load)):
            _, rows = self._pick(store, {"memory": "mem"}.get(cls, cls))
            if rows:
                out[cls] = len(rows)
        _, d = self._pick(self.disk, "disk")
        if d:
            out["disk"] = sum(len(v) for v in d.values())
        _, n = self._pick(self.net, "net")
        if n:
            out["network"] = sum(len(v) for v in n.values())
        if self.httpd:
            out["httpd"] = len(self.httpd)
        if self.agg_cpu.blocks or self.agg_mem.blocks:
            out["process"] = max(self.agg_cpu.rows, self.agg_mem.rows)
        return out

    def has_data(self) -> bool:
        return bool(self.n_samples() or self.fs_latest)

    # -- build -----------------------------------------------------------------------------------------------------
    def build(self, bucket: int | None = None) -> dict[str, Any]:
        self.finalize()
        out: dict[str, Any] = {"series": {}, "summary": {}, "disks": {}, "interfaces": {}, "sources": {}}
        sources, series, summ = out["sources"], out["series"], out["summary"]
        all_rows: list[list[dict]] = []

        # ---- CPU
        s, rows = self._pick(self.cpu, "cpu")
        if rows:
            all_rows.append(rows)
            sources["cpu"] = s
            for r in rows:
                r["used"] = None if r.get("idle") is None else max(0.0, 100.0 - r["idle"])
            b = bucket or bucket_size(rows)
            series["cpu"] = bucketize(rows, ("user", "system", "iowait", "idle", "steal", "nice", "used"), b, max_fields=("used", "iowait"))
            used = [r["used"] for r in rows if r["used"] is not None]
            st = stats(used) or {}
            iw = stats(r.get("iowait") for r in rows) or {}
            summ["cpu"] = {
                "avg": st.get("avg"), "min": st.get("min"), "max": st.get("max"), "p95": st.get("p95"), "count": len(used),
                "iowait_avg": iw.get("avg"), "iowait_max": iw.get("max"), "iowait_p95": iw.get("p95"),
                "user_avg": (stats(r.get("user") for r in rows) or {}).get("avg"), "system_avg": (stats(r.get("system") for r in rows) or {}).get("avg"),
                "steal_avg": (stats(r.get("steal") for r in rows) or {}).get("avg"), "nice_avg": (stats(r.get("nice") for r in rows) or {}).get("avg"),
                "idle_avg": (stats(r.get("idle") for r in rows) or {}).get("avg"),
                "saturation_pct": 100.0 * sum(1 for u in used if u >= 90) / len(used) if used else 0.0,
                "nice_reported": any(r.get("nice") is not None for r in rows), "source": s}

        # ---- memory
        s, rows = self._pick(self.mem, "mem")
        if rows:
            all_rows.append(rows)
            sources["memory"] = s
            reported = [r["total_kb"] for r in rows if r.get("total_kb") and not r.get("derived_total")]
            derived = [r["total_kb"] for r in rows if r.get("total_kb") and r.get("derived_total")]
            hinted = bool(self.total_hint_kb) and not reported
            if hinted:                                   # kernel-derived total (free / meminfo / top RES÷%MEM) beats a re-summed one
                for r in rows:
                    r["total_kb"] = self.total_hint_kb
                    if r.get("used_kb") is not None:
                        r["used_reported_kb"] = r["used_kb"]
                    if r.get("free_kb") is not None:
                        r["used_kb"] = max(0.0, self.total_hint_kb - r["free_kb"] - (r.get("buff_kb") or 0) - (r.get("cache_kb") or 0))
                    r["derived_total"] = False
            totals = [r["total_kb"] for r in rows if r.get("total_kb")]
            total_med = sorted(totals)[len(totals) // 2] if totals else None
            if derived and not hinted:
                total_note = "sum of used+free+buffers+cache (RAM size is not stated by the sampler)"
            elif hinted:
                total_note = self.total_hint_src
            else:
                total_note = "reported"
            pts = []
            for r in rows:
                tot = r.get("total_kb") or total_med
                used = r.get("used_kb")
                if tot and used is None and r.get("free_kb") is not None:
                    used = tot - r["free_kb"] - (r.get("buff_kb") or 0) - (r.get("cache_kb") or 0)
                r["used_kb"], r["total_kb"] = used, tot
                if tot and used is not None:
                    r["used_pct"] = max(0.0, 100.0 * used / tot)
                    r["cache_pct"] = 100.0 * ((r.get("cache_kb") or 0) + (r.get("buff_kb") or 0)) / tot
                    r["free_pct"] = 100.0 * (r.get("free_kb") or 0) / tot
                    r["avail_pct"] = 100.0 * (r["avail_kb"] if r.get("avail_kb") is not None else (r.get("free_kb") or 0) + (r.get("buff_kb") or 0) + (r.get("cache_kb") or 0)) / tot
                pts.append(r)
            b = bucket or bucket_size(rows)
            series["memory"] = bucketize(pts, ("used_pct", "cache_pct", "free_pct", "avail_pct", "used_kb", "free_kb", "cache_kb", "buff_kb", "total_kb"), b, max_fields=("used_pct",))
            for p in series["memory"]:
                p["cached_kb"], p["buffers_kb"] = p.get("cache_kb"), p.get("buff_kb")
            up = [r["used_pct"] for r in pts if r.get("used_pct") is not None]
            if up:
                st = stats(up) or {}
                summ["memory"] = {"avg": st["avg"], "min": st["min"], "max": st["max"], "p95": st["p95"], "count": len(up), "source": s,
                                  "total_kb": total_med, "total_derived": total_note != "reported",
                                  "total_source": total_note,
                                  "used_formula": "total - free - buffers - cache" if hinted else "as reported by the source",
                                  "sampler_used_pct_avg": (100.0 * (stats(r.get("used_reported_kb") for r in rows) or {}).get("avg", 0) / total_med) if hinted and total_med and any(r.get("used_reported_kb") is not None for r in rows) else None,
                                  "used_kb_avg": (stats(r.get("used_kb") for r in pts) or {}).get("avg"),
                                  "free_kb_avg": (stats(r.get("free_kb") for r in pts) or {}).get("avg"),
                                  "cache_kb_avg": (stats(r.get("cache_kb") for r in pts) or {}).get("avg"),
                                  "buff_kb_avg": (stats(r.get("buff_kb") for r in pts) or {}).get("avg"),
                                  "avail_pct_min": min((r["avail_pct"] for r in pts if r.get("avail_pct") is not None), default=None),
                                  "cache_pct_avg": (stats(r.get("cache_pct") for r in pts) or {}).get("avg"),
                                  "min_avail_kb": min((r["avail_kb"] for r in pts if r.get("avail_kb") is not None), default=None)}
            else:
                summ["memory_partial"] = {"source": s, "count": len(rows), "reason": "total memory not reported by this source"}

        # ---- swap
        s, rows = self._pick(self.swap, "swap")
        if rows:
            all_rows.append(rows)
            sources["swap"] = s
            mem_total_swap = next((r["total_kb"] for r in rows if r.get("total_kb")), None)
            for r in rows:
                tot = r.get("total_kb") or mem_total_swap
                r["total_kb"] = tot
                r["used_pct"] = 100.0 * r["used_kb"] / tot if tot and r.get("used_kb") is not None else None
            b = bucket or bucket_size(rows)
            series["swap"] = bucketize(rows, ("used_pct", "used_kb", "total_kb", "si", "so"), b, max_fields=("used_pct", "so"))
            pcts = [r["used_pct"] for r in rows if r["used_pct"] is not None]
            st = stats(pcts)
            summ["swap"] = {"avg": st["avg"] if st else None, "max": st["max"] if st else None, "count": len(rows), "source": s,
                            "total_kb": mem_total_swap, "used_kb_max": max((r["used_kb"] for r in rows if r.get("used_kb") is not None), default=None),
                            "si_max": max((r["si"] for r in rows if r.get("si") is not None), default=None),
                            "so_max": max((r["so"] for r in rows if r.get("so") is not None), default=None)}
            if mem_total_swap == 0:
                summ["swap"]["avg"] = summ["swap"]["max"] = None
                summ["swap"]["note"] = "no swap configured"

        # ---- load
        s, rows = self._pick(self.load, "load")
        if rows:
            all_rows.append(rows)
            sources["load"] = s
            b = bucket or bucket_size(rows)
            series["load"] = bucketize(rows, ("l1", "l5", "l15", "runq"), b, max_fields=("l1",))
            l1, l5, l15 = (stats(r.get(k) for r in rows) for k in ("l1", "l5", "l15"))
            q = stats(r.get("runq") for r in rows) or stats(r.get("runq") for r in self.load.get("dstat", []))
            if l1:
                summ["load"] = {"avg1": l1["avg"], "max1": l1["max"], "p95_1": l1["p95"], "avg5": (l5 or {}).get("avg"), "max5": (l5 or {}).get("max"),
                                "avg15": (l15 or {}).get("avg"), "max15": (l15 or {}).get("max"), "max_runq": (q or {}).get("max") or 0.0,
                                "count": l1["count"], "source": s}

        # ---- disk
        s, devs = self._pick(self.disk, "disk")
        if devs:
            sources["disk"] = s
            for dev, rows in devs.items():
                if not rows:
                    continue
                all_rows.append(rows)
                b = bucket or bucket_size(rows)
                col = lambda k: [r.get(k) for r in rows]  # noqa: E731
                aw, rw, ww = stats(col("await")), stats(col("r_await")), stats(col("w_await"))
                ut = stats(col("util"))
                rd, wr = stats(col("read_kBps")), stats(col("write_kBps"))
                out["disks"][dev] = {
                    "tps_avg": (stats(col("tps")) or {}).get("avg"), "r_iops_avg": (stats(col("r_iops")) or {}).get("avg"),
                    "w_iops_avg": (stats(col("w_iops")) or {}).get("avg"),
                    "r_iops_max": (stats(col("r_iops")) or {}).get("max"), "w_iops_max": (stats(col("w_iops")) or {}).get("max"),
                    "read_kBps_avg": (rd or {}).get("avg"), "write_kBps_avg": (wr or {}).get("avg"),
                    "read_kBps_max": (rd or {}).get("max") or 0.0, "write_kBps_max": (wr or {}).get("max") or 0.0,
                    "avgrq_sz": (stats(col("avgrq")) or {}).get("avg"), "avgqu_sz": (stats(col("avgqu")) or {}).get("avg"),
                    "avgqu_sz_max": (stats(col("avgqu")) or {}).get("max") or 0.0,
                    "await_avg": (aw or {}).get("avg"), "await_max": (aw or {}).get("max") or 0.0, "await_p95": (aw or {}).get("p95"),
                    "r_await_avg": (rw or {}).get("avg"), "w_await_avg": (ww or {}).get("avg"),
                    "r_await_max": (rw or {}).get("max") or 0.0, "w_await_max": (ww or {}).get("max") or 0.0,
                    "svctm_avg": (stats(col("svctm")) or {}).get("avg"), "util_avg": (ut or {}).get("avg"), "util_max": (ut or {}).get("max") or 0.0,
                    "util_p95": (ut or {}).get("p95"), "count": len(rows), "source": s, "legacy_sectors": False,
                    "series": bucketize(rows, ("read_kBps", "write_kBps", "r_iops", "w_iops", "tps", "await", "r_await", "w_await", "avgrq", "avgqu", "svctm", "util"),
                                        b, max_fields=("await", "util")),
                }
                for p in out["disks"][dev]["series"]:
                    p["queue"] = p.get("avgqu")
            if out["disks"]:
                def _key(kv):
                    d = kv[1]
                    return ((d.get("await_avg") or 0), (d.get("read_kBps_avg") or 0) + (d.get("write_kBps_avg") or 0))
                worst = max(out["disks"].items(), key=_key)
                series["disk"] = worst[1]["series"]
                tot_r = sum(d.get("read_kBps_avg") or 0 for d in out["disks"].values())
                tot_w = sum(d.get("write_kBps_avg") or 0 for d in out["disks"].values())
                summ["disk"] = {"worst_device": worst[0], "await_avg": worst[1]["await_avg"], "await_max": worst[1]["await_max"],
                                "util_max": max(d["util_max"] for d in out["disks"].values()), "devices": len(out["disks"]),
                                "read_kBps_avg": tot_r, "write_kBps_avg": tot_w, "source": s,
                                "has_latency": any(d.get("await_avg") is not None for d in out["disks"].values())}

        # ---- network
        s, ifs = self._pick(self.net, "net")
        if ifs:
            sources["network"] = s
            for iface, rows in ifs.items():
                if not rows:
                    continue
                all_rows.append(rows)
                b = bucket or bucket_size(rows)
                col = lambda k: [r.get(k) for r in rows]  # noqa: E731
                rx, tx = stats(col("rx_kBps")), stats(col("tx_kBps"))
                has_err = any(r.get("rx_err") is not None or r.get("rx_drop") is not None for r in rows)
                out["interfaces"][iface] = {
                    "rx_kBps_avg": (rx or {}).get("avg"), "rx_kBps_max": (rx or {}).get("max") or 0.0,
                    "tx_kBps_avg": (tx or {}).get("avg"), "tx_kBps_max": (tx or {}).get("max") or 0.0,
                    "rx_pps_avg": (stats(col("rx_pps")) or {}).get("avg"), "tx_pps_avg": (stats(col("tx_pps")) or {}).get("avg"),
                    "rx_err_max": max((x for x in col("rx_err") if x is not None), default=0.0), "tx_err_max": max((x for x in col("tx_err") if x is not None), default=0.0),
                    "rx_drop_max": max((x for x in col("rx_drop") if x is not None), default=0.0), "tx_drop_max": max((x for x in col("tx_drop") if x is not None), default=0.0),
                    "coll_max": max((x for x in col("coll") if x is not None), default=0.0), "error_counters": has_err, "count": len(rows), "source": s,
                    "series": bucketize(rows, ("rx_kBps", "tx_kBps", "rx_pps", "tx_pps", "rx_err", "tx_err", "rx_drop", "tx_drop"), b, max_fields=("rx_kBps", "tx_kBps")),
                }
            if out["interfaces"]:
                top_if = max(out["interfaces"].items(), key=lambda kv: (kv[1]["rx_kBps_avg"] or 0) + (kv[1]["tx_kBps_avg"] or 0))[0]
                series["network"] = out["interfaces"][top_if]["series"]
                summ["network"] = {
                    "rx_kBps_avg": sum(v["rx_kBps_avg"] or 0 for v in out["interfaces"].values()),
                    "tx_kBps_avg": sum(v["tx_kBps_avg"] or 0 for v in out["interfaces"].values()),
                    "rx_kBps_max": max(v["rx_kBps_max"] for v in out["interfaces"].values()), "tx_kBps_max": max(v["tx_kBps_max"] for v in out["interfaces"].values()),
                    "errors_max": max(max(v["rx_err_max"], v["tx_err_max"]) for v in out["interfaces"].values()),
                    "drops_max": max(max(v["rx_drop_max"], v["tx_drop_max"]) for v in out["interfaces"].values()),
                    "error_counters": any(v["error_counters"] for v in out["interfaces"].values()), "primary_iface": top_if, "source": s}

        # ---- httpd / QRadar services
        if self.httpd:
            all_rows.append(self.httpd)
            sources["httpd"] = "httpd_count"
            b = bucket or bucket_size(self.httpd)
            series["httpd"] = bucketize(self.httpd, ("count",), b, max_fields=("count",))
            st = stats(r["count"] for r in self.httpd)
            summ["httpd"] = {"avg": st["avg"], "max": st["max"], "min": st["min"], "p95": st["p95"], "latest": self.httpd[-1]["count"], "count": st["count"]}
        svc = self.agg_cpu.services or self.agg_mem.services
        if svc:
            rows = [{"t": epoch(x["ts"], None), **{k: x[k] for k in ("httpd", "tomcat", "qradar")}} for x in svc]
            b = bucket or bucket_size(rows)
            series["services"] = bucketize(rows, ("httpd", "tomcat", "qradar"), b)
            summ["services"] = {"httpd_avg": (stats(r["httpd"] for r in rows) or {}).get("avg"), "tomcat_avg": (stats(r["tomcat"] for r in rows) or {}).get("avg"),
                                "qradar_avg": (stats(r["qradar"] for r in rows) or {}).get("avg"), "count": len(rows),
                                "note": "counted from the top-10 process snapshots (processes outside the top 10 are not visible)"}

        # ---- filesystem
        if self.fs_latest:
            fs_ser = {}
            for m, pts in self.fs_series.items():
                rows = [{"t": epoch(p["ts"], None), "use_pct": p["use_pct"]} for p in pts if p.get("ts")]
                if rows:
                    fs_ser[m] = bucketize(rows, ("use_pct",), bucket or bucket_size(rows, 144), max_fields=("use_pct",))
            out["fs_series"] = fs_ser

        lo, hi = _span(all_rows)
        out["span"] = {"start": iso(lo) if lo else None, "end": iso(hi) if hi else None, "days": round((hi - lo) / 86400, 2) if lo else 0}
        out["samples"] = self.n_samples()
        out["cpus"] = self.cpus_banner or (len(self.cores) or None)
        out["tz"] = {"labels": sorted(self.tz_labels), "assumed_utc": self.tz_assumed}
        out["undated"] = dict(self.undated)
        return out


# ---------------------------------------------------------------------------------------------------------------------
# fleet aggregate
# ---------------------------------------------------------------------------------------------------------------------
def _combine(per_host: list[list[dict]], mean_f: Iterable[str], sum_f: Iterable[str], bucket: int) -> list[dict]:
    mean_f, sum_f = list(mean_f), list(sum_f)
    grid: dict[int, dict[str, Any]] = {}
    for rows in per_host:
        buckets = bucketize(rows, mean_f + sum_f, bucket)
        for b in buckets:
            t = datetime.fromisoformat(b["ts"]).timestamp()
            g = grid.setdefault(int(t // bucket), {"t": t, "n": 0, "v": defaultdict(list)})
            g["n"] += 1
            for f in mean_f + sum_f:
                if b.get(f) is not None:
                    g["v"][f].append(b[f])
    out = []
    for k in sorted(grid):
        g = grid[k]
        rec: dict[str, Any] = {"t": g["t"]}
        for f in mean_f:
            rec[f] = sum(g["v"][f]) / len(g["v"][f]) if g["v"][f] else None
        for f in sum_f:
            rec[f] = sum(g["v"][f]) if g["v"][f] else None
        out.append(rec)
    return out


def build_fleet(hosts: list[HostSamples]) -> HostSamples:
    """Fleet-wide view: percentages are averaged across hosts, rates / capacities are summed."""
    g = HostSamples("fleet")
    for h in hosts:
        h.finalize()
    bounds = [_span([h._pick(h.cpu, "cpu")[1] or [], h._pick(h.mem, "mem")[1] or []]) for h in hosts]
    los, his = [b[0] for b in bounds if b[0]], [b[1] for b in bounds if b[1]]
    bucket = max(60, int(math.ceil((max(his) - min(los)) / TARGET_POINTS / 60.0)) * 60) if los and his else 600

    def per(cls: str, store_name: str):
        return [h._pick(getattr(h, store_name), cls)[1] for h in hosts if h._pick(getattr(h, store_name), cls)[1]]

    cpu = per("cpu", "cpu")
    if cpu:
        g.cpu["fleet"] = _combine(cpu, ("user", "system", "iowait", "idle", "steal", "nice"), (), bucket)
    mem = [rows for rows in per("mem", "mem") if rows and rows[0].get("total_kb") or any(r.get("total_kb") for r in rows)]
    if mem:
        # make sure per-host totals are known before summing
        fixed = []
        for rows in mem:
            tot = next((r["total_kb"] for r in rows if r.get("total_kb")), None)
            fixed.append([{**r, "total_kb": r.get("total_kb") or tot} for r in rows])
        comb = _combine(fixed, (), ("used_kb", "free_kb", "buff_kb", "cache_kb", "total_kb", "avail_kb"), bucket)
        for r in comb:
            r["derived_total"] = True
        g.mem["fleet"] = comb
    swap = per("swap", "swap")
    if swap:
        g.swap["fleet"] = _combine(swap, ("si", "so"), ("used_kb", "total_kb"), bucket)
    load = per("load", "load")
    if load:
        g.load["fleet"] = _combine(load, ("l1", "l5", "l15"), ("runq",), bucket)
    disks = []
    for h in hosts:
        s, d = h._pick(h.disk, "disk")
        if d:
            merged: dict[float, dict] = {}
            for rows in d.values():
                for r in rows:
                    m = merged.setdefault(r["t"], {"t": r["t"]})
                    for f in ("read_kBps", "write_kBps", "r_iops", "w_iops", "tps"):
                        if r.get(f) is not None:
                            m[f] = m.get(f, 0.0) + r[f]
                    for f in ("await", "r_await", "w_await", "util", "svctm", "avgrq", "avgqu"):
                        if r.get(f) is not None:
                            m.setdefault("_" + f, []).append(r[f])
            rows = []
            for t in sorted(merged):
                m = merged[t]
                rec = {k: v for k, v in m.items() if not k.startswith("_")}
                for f in ("await", "r_await", "w_await", "util", "svctm", "avgrq", "avgqu"):
                    vals = m.get("_" + f)
                    rec[f] = max(vals) if f == "util" and vals else (sum(vals) / len(vals) if vals else None)
                rows.append(rec)
            disks.append(rows)
    if disks:
        g.disk["sar"]["fleet"] = _combine(disks, ("await", "r_await", "w_await", "util", "svctm", "avgrq", "avgqu"),
                                          ("read_kBps", "write_kBps", "r_iops", "w_iops", "tps"), bucket)
    nets = []
    for h in hosts:
        s, n = h._pick(h.net, "net")
        if n:
            merged = {}
            for rows in n.values():
                for r in rows:
                    m = merged.setdefault(r["t"], {"t": r["t"]})
                    for f in ("rx_kBps", "tx_kBps", "rx_pps", "tx_pps", "rx_err", "tx_err", "rx_drop", "tx_drop"):
                        if r.get(f) is not None:
                            m[f] = m.get(f, 0.0) + r[f]
            nets.append([merged[t] for t in sorted(merged)])
    if nets:
        g.net["sar"]["fleet"] = _combine(nets, (), ("rx_kBps", "tx_kBps", "rx_pps", "tx_pps", "rx_err", "tx_err", "rx_drop", "tx_drop"), bucket)
    if any(h.httpd for h in hosts):
        g.httpd = _combine([h.httpd for h in hosts if h.httpd], (), ("count",), bucket)
    g.tz_labels = set().union(*(h.tz_labels for h in hosts)) if hosts else set()
    g.tz_assumed = any(h.tz_assumed for h in hosts)
    return g
