"""Parsers for QRadar ``systemStabMon`` (PERFDATA_LOGS) collector output and standard Linux performance tools.

Every ``parse_*`` function returns ``(records, stat)`` where ``stat = {"found", "parsed", "rejected"}`` so the
discovery service can report - per source - how many records were seen, how many were turned into samples and
how many had to be rejected (truncated / malformed).  Nothing is invented: a field that a source does not
carry is simply absent (``None``).

Timestamps are returned as *host-local naive ISO strings* (``2026-11-01T00:00:17``) together with the time-zone
label that was printed next to them (``IST``/``EDT``/...), so hosts logged in different zones can be aligned
later (see ``tz_offset_minutes``).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterator

# ---------------------------------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
# Only unambiguous-enough abbreviations are mapped; anything else is left un-shifted (offset None).
_TZ_OFFSETS = {"UTC": 0, "GMT": 0, "Z": 0, "IST": 330, "EDT": -240, "EST": -300, "CDT": -300, "CST": -360, "MDT": -360,
               "MST": -420, "PDT": -420, "PST": -480, "BST": 60, "CET": 60, "CEST": 120, "JST": 540, "SGT": 480,
               "AEST": 600, "AEDT": 660}
_DATE_LINE = re.compile(r"^\s*(?:[A-Za-z]{3},?\s+)?([A-Za-z]{3})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s+(?:([A-Za-z]{1,5})\s+)?(\d{4})\s*$")
_DSTAT_TS = re.compile(r"^\s*(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})\s+(\d{2}):(\d{2}):(\d{2})(?:\s+([A-Za-z]{1,5}))?\s*$")
_ISO_TS = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\s*([A-Za-z]{1,5}))?\s*$")


def _stat(found: int = 0, parsed: int = 0, rejected: int = 0) -> dict[str, int]:
    return {"found": found, "parsed": parsed, "rejected": rejected}


def parse_ts(s: str) -> tuple[str, str | None] | None:
    """Parse the timestamp styles written by systemStabMon / date(1) / dstat -> (naive ISO, tz label)."""
    s = s.strip().strip('"')
    try:
        m = _DATE_LINE.match(s)
        if m:
            mon = _MONTHS.get(m.group(1).lower())
            if mon:
                return datetime(int(m.group(7)), mon, int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))).isoformat(), m.group(6)
        m = _DSTAT_TS.match(s)
        if m:
            mon = _MONTHS.get(m.group(2).lower())
            if mon:
                return datetime(int(m.group(3)), mon, int(m.group(1)), int(m.group(4)), int(m.group(5)), int(m.group(6))).isoformat(), m.group(7)
        m = _ISO_TS.match(s)
        if m:
            return datetime(*(int(m.group(i)) for i in range(1, 7))).isoformat(), m.group(7)
    except ValueError:
        return None
    return None


def tz_offset_minutes(label: str | None) -> int | None:
    return _TZ_OFFSETS.get((label or "").upper()) if label else None


def _f(v: Any) -> float | None:
    try:
        return float(str(v).strip().replace(",", "")) if str(v).strip() not in ("", "-") else None
    except ValueError:
        return None


def res_kb(v: str | None) -> float | None:
    """``top`` RES/VIRT column (KiB by default, ``m``/``g``/``t`` suffixed) -> KiB."""
    if not v:
        return None
    m = re.match(r"^([\d.]+)([kmgtp]?)$", v.strip(), re.I)
    if not m:
        return None
    return float(m.group(1)) * {"": 1, "k": 1, "m": 1024, "g": 1024 ** 2, "t": 1024 ** 3, "p": 1024 ** 4}[m.group(2).lower()]


def _csv_header(line: str) -> list[str] | None:
    cols = [c.strip() for c in line.strip().split(",")]
    return cols if len(cols) >= 3 and cols[0].lower() in ("date", "time", "timestamp") else None


# ---------------------------------------------------------------------------------------------------------------------
# dstat.log  (systemStabMon: headerless CSV written by `dstat -cdglmsynp --output`)
# ---------------------------------------------------------------------------------------------------------------------
DSTAT_FIELDS = ["user", "system", "idle", "iowait", "steal", "disk_read_kBps", "disk_write_kBps", "pgin", "pgout",
                "l1", "l5", "l15", "mem_used_kb", "mem_free_kb", "mem_buff_kb", "mem_cache_kb", "swap_used_bytes",
                "swap_free_bytes", "intr", "csw", "net_rx_Bps", "net_tx_Bps", "procs_run", "procs_blk", "procs_new"]


def parse_dstat(text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Columns (verified against iostat/vmstat/top from the same bundle):
    cpu usr,sys,idl,wai,stl | dsk read,writ (KiB/s) | paging in,out | load 1m,5m,15m | mem used,free,buff,cach (KiB) |
    swap used,free (bytes) | int,csw | net recv,send (bytes/s) | procs run,blk,new."""
    rows: list[dict[str, Any]] = []
    found = rejected = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        f = line.rstrip().split(",")
        ts = parse_ts(f[0])
        if ts is None and (len(f) < 2 or _f(f[1]) is None):
            continue                                   # header / comment line - not a record
        found += 1
        if ts is None or len(f) < 1 + len(DSTAT_FIELDS):
            rejected += 1
            continue
        vals = [_f(x) for x in f[1:1 + len(DSTAT_FIELDS)]]
        if any(v is None for v in vals):
            rejected += 1
            continue
        rec: dict[str, Any] = {"ts": ts[0], "tz": ts[1]}
        rec.update(zip(DSTAT_FIELDS, vals))
        rows.append(rec)
    return rows, _stat(found, len(rows), rejected)


# ---------------------------------------------------------------------------------------------------------------------
# systemStats.log  (vmstat CSV with Date column)  and plain `vmstat` output
# ---------------------------------------------------------------------------------------------------------------------
_VM_MAP = {"r": "procs_run", "b": "procs_blk", "swpd": "swap_used_kb", "free": "mem_free_kb", "buff": "mem_buff_kb",
           "cache": "mem_cache_kb", "si": "si", "so": "so", "bi": "blk_in", "bo": "blk_out", "in": "intr", "cs": "csw",
           "us": "user", "sy": "system", "id": "idle", "wa": "iowait", "st": "steal", "gu": "guest"}


def parse_vmstat(text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    found = rejected = 0
    header: list[str] | None = None
    csv_mode = False
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        h = _csv_header(s)
        if h:
            header, csv_mode = [c.lower() for c in h[1:]], True
            continue
        toks = s.split()
        if not csv_mode and toks[:3] == ["r", "b", "swpd"]:
            header = toks
            continue
        if header is None:
            continue
        if csv_mode:
            f = [x.strip() for x in s.split(",")]
            ts = parse_ts(f[0])
            if ts is None:
                continue
            found += 1
            vals = f[1:]
        else:
            if not re.match(r"^\d+\s", s):
                continue
            ts, vals = None, toks
            found += 1
        if len(vals) != len(header):
            rejected += 1
            continue
        nums = [_f(v) for v in vals]
        if any(n is None for n in nums):
            rejected += 1
            continue
        rec: dict[str, Any] = {"ts": ts[0] if ts else None, "tz": ts[1] if ts else None}
        for k, v in zip(header, nums):
            if k in _VM_MAP:
                rec[_VM_MAP[k]] = v
        rows.append(rec)
    return rows, _stat(found, len(rows), rejected)


# ---------------------------------------------------------------------------------------------------------------------
# uptime.log / httpd_count
# ---------------------------------------------------------------------------------------------------------------------
def parse_uptime_csv(text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    found = rejected = 0
    for line in text.splitlines():
        if not line.strip() or _csv_header(line):
            continue
        f = line.strip().split(",")
        ts = parse_ts(f[0])
        if ts is None:
            continue
        found += 1
        v = [_f(x) for x in f[1:4]]
        if len(v) < 3 or any(x is None for x in v):
            rejected += 1
            continue
        rows.append({"ts": ts[0], "tz": ts[1], "l1": v[0], "l5": v[1], "l15": v[2]})
    return rows, _stat(found, len(rows), rejected)


def parse_httpd_count(text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    found = rejected = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        if "," not in line:
            continue
        a, _, b = line.strip().rpartition(",")
        ts = parse_ts(a)
        if ts is None:
            continue
        found += 1
        n = _f(b)
        if n is None:
            rejected += 1
            continue
        rows.append({"ts": ts[0], "tz": ts[1], "count": int(n)})
    return rows, _stat(found, len(rows), rejected)


# ---------------------------------------------------------------------------------------------------------------------
# iostat  (systemStabMon CSV `iostat_<dev>` and plain `iostat -x`)
# ---------------------------------------------------------------------------------------------------------------------
def _io_record(g: dict[str, float | None], ts: tuple[str, str | None] | None, dev: str) -> dict[str, Any]:
    r_s, w_s = g.get("r/s"), g.get("w/s")
    read = g.get("rkB/s") if g.get("rkB/s") is not None else (g["rMB/s"] * 1024 if g.get("rMB/s") is not None else None)
    write = g.get("wkB/s") if g.get("wkB/s") is not None else (g["wMB/s"] * 1024 if g.get("wMB/s") is not None else None)
    ra, wa = g.get("r_await"), g.get("w_await")
    aw = g.get("await")
    if aw is None and ra is not None and wa is not None:
        tot = (r_s or 0) + (w_s or 0)
        aw = (ra * (r_s or 0) + wa * (w_s or 0)) / tot if tot > 0 else 0.0
    avgrq = g.get("avgrq-sz") if g.get("avgrq-sz") is not None else g.get("areq-sz")
    if avgrq is None and (g.get("rareq-sz") is not None or g.get("wareq-sz") is not None):
        tot = (r_s or 0) + (w_s or 0)
        avgrq = ((g.get("rareq-sz") or 0) * (r_s or 0) + (g.get("wareq-sz") or 0) * (w_s or 0)) / tot if tot > 0 else 0.0
    qu = g.get("aqu-sz") if g.get("aqu-sz") is not None else g.get("avgqu-sz")
    return {"ts": ts[0] if ts else None, "tz": ts[1] if ts else None, "device": dev, "r_iops": r_s, "w_iops": w_s,
            "read_kBps": read, "write_kBps": write, "await": aw, "r_await": ra, "w_await": wa, "avgrq": avgrq,
            "avgqu": qu, "svctm": g.get("svctm"), "util": g.get("%util")}


def parse_iostat_csv(text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    rows: list[dict[str, Any]] = []
    found = rejected = 0
    header: list[str] | None = None
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        h = _csv_header(s)
        if h:
            header = h
            continue
        if header is None:
            continue
        f = [x.strip() for x in s.split(",")]
        ts = parse_ts(f[0])
        if ts is None:
            continue
        found += 1
        if len(f) != len(header):                      # last line of a live-written file is frequently truncated
            rejected += 1
            continue
        g = {header[i]: _f(f[i]) for i in range(2, len(header))}
        rows.append(_io_record(g, ts, f[1]))
    return rows, _stat(found, len(rows), rejected)


def parse_iostat_text(text: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Plain ``iostat -x`` / ``iostat -dx`` output (all sample blocks; the first block is since-boot so it is kept
    but flagged ``since_boot``)."""
    rows: list[dict[str, Any]] = []
    found = rejected = 0
    header: list[str] | None = None
    block = 0
    cur_ts: tuple[str, str | None] | None = None
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        t = parse_ts(s)
        if t:
            cur_ts = t
            continue
        if s.lower().startswith("device"):
            header = s.split()
            block += 1
            continue
        if header is None:
            continue
        p = s.split()
        if len(p) != len(header):
            if re.match(r"^[A-Za-z][\w\-./]*\s+[\d.]+", s):
                found += 1
                rejected += 1
            continue
        found += 1
        g = {header[i]: _f(p[i]) for i in range(1, len(header))}
        if all(v is None for v in g.values()):
            rejected += 1
            continue
        rec = _io_record(g, cur_ts, p[0])
        rec["since_boot"] = block == 1
        rows.append(rec)
    return rows, _stat(found, len(rows), rejected)


# ---------------------------------------------------------------------------------------------------------------------
# top / ps / pidstat process snapshots
# ---------------------------------------------------------------------------------------------------------------------
_TOP_HDR = re.compile(r"^\s*(UNIT\s+)?PID\s+USER\b")


_CONTAINER_UNIT = re.compile(r"^(libpod|docker|crio|cri-containerd)-([0-9a-f]{8,})\.scope$")


def process_name(command: str, unit: str | None = None) -> str:
    cmd = (command or "").strip()
    toks = cmd.split()
    m = re.search(r"-Dapplication\.name=([\w.\-]+)", cmd)
    if m:
        return m.group(1)
    if "-Dcatalina.base=/opt/tomcat" in cmd or re.search(r"\btomcat\b", unit or ""):
        return "tomcat"
    cont = _CONTAINER_UNIT.match(unit or "")
    base = (toks[0].rsplit("/", 1)[-1].rstrip(":") if toks else "") or "?"
    if base in ("java", "python", "python3", "perl", "node", "bash", "sh") and len(toks) > 1:
        jar = re.search(r"-jar\s+(\S+)", cmd)
        arg = next((t for t in toks[1:] if not t.startswith("-")), None)
        base = f"{base} {jar.group(1).rsplit('/', 1)[-1]}" if jar else (f"{base} {arg.rsplit('/', 1)[-1]}" if arg else base)
    if cont:
        return f"{base[:40]} [container {cont.group(2)[:6]}]"
    if unit and unit != "NA":
        return re.sub(r"\.service$", "", unit)
    return base[:60]


def service_class(name: str, command: str) -> str | None:
    n = name.lower()
    if n.startswith("httpd") or "/usr/sbin/httpd" in command:
        return "httpd"
    if n == "tomcat":
        return "tomcat"
    if re.match(r"(ecs-|ariel|hostcontext|qradar|dsm|vis|offline_forwarder|reporting|asset|tunnel|autoupdate)", n) or \
            "/opt/qradar" in command or "/opt/ibm/si" in command:
        return "qradar"
    return None


def iter_top_blocks(text: str) -> Iterator[tuple[str | None, str | None, list[dict[str, Any]], int]]:
    """Yield ``(ts, tz, processes, rejected_rows)`` per snapshot of ``top10cpu.log``/``top10mem.log``/``top -b``."""
    header: list[str] | None = None
    ts: tuple[str, str | None] | None = None
    rows: list[dict[str, Any]] = []
    rejected = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        if _TOP_HDR.match(line):
            header = line.split()
            continue
        if line.startswith("top - "):
            if rows or rejected:
                yield (ts[0] if ts else None, ts[1] if ts else None, rows, rejected)
            rows, rejected, ts, header = [], 0, None, None
            continue
        t = parse_ts(line) if len(line) < 64 else None
        if t:
            if rows or rejected:
                yield (ts[0] if ts else None, ts[1] if ts else None, rows, rejected)
            rows, rejected, ts = [], 0, t
            continue
        if header is None:
            continue
        p = line.split(None, len(header) - 1)
        if len(p) < len(header) or not re.match(r"^\d+$", p[header.index("PID")]):
            if re.match(r"^\s*(\S+\s+)?\d+\s+\w", line):
                rejected += 1
            continue
        rec = dict(zip(header, p))
        unit = rec.get("UNIT")
        cmd = (rec.get("COMMAND") or "").strip()
        rows.append({"pid": int(rec["PID"]), "user": rec.get("USER"), "unit": unit, "cpu": _f(rec.get("%CPU")) or 0.0,
                     "mem": _f(rec.get("%MEM")) or 0.0, "res_kb": res_kb(rec.get("RES")), "command": cmd,
                     "name": process_name(cmd, unit)})
    if rows or rejected:
        yield (ts[0] if ts else None, ts[1] if ts else None, rows, rejected)


_SAMPLER_RX = re.compile(r"^(/usr/bin/)?top\s+-b\b|^(/usr/bin/)?(ps|iostat|vmstat|dstat|sar|mpstat|pidstat)(\s|$)|/opt/qradar/perf/systemStabMon")


def _is_sampler(command: str) -> bool:
    """The collector's own probes (``top -b``, ``systemStabMon`` ...) are measurement overhead, not workload."""
    return bool(_SAMPLER_RX.search(command))


class ProcessAggregator:
    """Aggregates many top/ps/pidstat snapshots into a per-process ranking (average over *all* snapshots, so a process
    that burst once is not reported as a steady consumer; peaks are kept separately)."""

    def __init__(self) -> None:
        self.blocks = 0
        self.rows = 0
        self.rejected = 0
        self.procs: dict[str, dict[str, Any]] = {}
        self.services: list[dict[str, Any]] = []
        self._res_sum = 0.0
        self._mem_sum = 0.0
        self._ratio_rows = 0

    def add_block(self, ts: str | None, procs: list[dict[str, Any]], rejected: int = 0) -> None:
        self.blocks += 1
        self.rejected += rejected
        per: dict[str, dict[str, Any]] = {}
        cls = {"httpd": 0, "tomcat": 0, "qradar": 0}
        for p in procs:
            self.rows += 1
            if _is_sampler(p.get("command") or ""):
                continue                              # the collector's own `top -b` is not workload
            e = per.setdefault(p["name"], {"cpu": 0.0, "mem": 0.0, "rss": 0.0, "n": 0, "top": p, "unit": p.get("unit"), "user": p.get("user")})
            e["cpu"] += p["cpu"]
            e["mem"] += p["mem"]
            e["rss"] += p.get("res_kb") or 0.0
            e["n"] += 1
            if p["cpu"] + 0.0001 > e["top"]["cpu"]:
                e["top"] = p
            c = service_class(p["name"], p.get("command") or "")
            if c:
                cls[c] += 1
            if p["mem"] >= 1 and p.get("res_kb"):
                self._res_sum += p["res_kb"]
                self._mem_sum += p["mem"] / 100.0
                self._ratio_rows += 1
        if ts and procs:
            self.services.append({"ts": ts, **cls})
        for name, e in per.items():
            a = self.procs.setdefault(name, {"name": name, "cpu_sum": 0.0, "mem_sum": 0.0, "rss_sum": 0.0, "seen": 0,
                                             "cpu_peak": 0.0, "mem_peak": 0.0, "pid": None, "unit": None, "user": None,
                                             "command": "", "instances_peak": 0})
            a["cpu_sum"] += e["cpu"]
            a["mem_sum"] += e["mem"]
            a["rss_sum"] += e["rss"]
            a["seen"] += 1
            a["cpu_peak"] = max(a["cpu_peak"], e["cpu"])
            a["mem_peak"] = max(a["mem_peak"], e["mem"])
            a["instances_peak"] = max(a["instances_peak"], e["n"])
            a["pid"], a["unit"], a["user"] = e["top"]["pid"], e["unit"], e["user"]
            a["command"] = (e["top"].get("command") or "")[:200]

    def total_mem_kb(self) -> float | None:
        """Machine memory implied by ``RES / (%MEM/100)`` - top's %MEM is relative to MemTotal."""
        return self._res_sum / self._mem_sum if self._ratio_rows >= 20 and self._mem_sum else None

    def ranking(self, by: str = "cpu", n: int = 10) -> list[dict[str, Any]]:
        out = []
        b = max(self.blocks, 1)
        for a in self.procs.values():
            seen = max(a["seen"], 1)
            out.append({
                "name": a["name"], "command": a["name"], "pid": a["pid"], "unit": a["unit"], "user": a["user"],
                "cpu": round(a["cpu_sum"] / b, 2) if by == "cpu" else round(a["cpu_sum"] / seen, 2),
                "mem": round(a["mem_sum"] / seen, 2) if by == "cpu" else round(a["mem_sum"] / b, 2),
                "cpu_peak": round(a["cpu_peak"], 1), "mem_peak": round(a["mem_peak"], 1),
                "rss_kb": int(a["rss_sum"] / seen), "count": a["seen"], "samples": self.blocks,
                "instances_peak": a["instances_peak"], "full_command": a["command"],
            })
        out.sort(key=lambda x: x[by], reverse=True)
        return out[:n]

    @property
    def stat(self) -> dict[str, int]:
        return _stat(self.rows + self.rejected, self.rows, self.rejected)


def aggregate_top(text: str, agg: ProcessAggregator | None = None) -> ProcessAggregator:
    agg = agg or ProcessAggregator()
    for ts, _tz, procs, rej in iter_top_blocks(text):
        agg.add_block(ts, procs, rej)
    return agg


def aggregate_ps(procs_in: list[dict[str, Any]], agg: ProcessAggregator | None = None) -> ProcessAggregator:
    """Feed the output of ``system.parse_ps`` (a single snapshot) into an aggregator."""
    agg = agg or ProcessAggregator()
    procs = []
    for p in procs_in:
        cmd = p.get("command") or ""
        procs.append({"pid": p.get("pid"), "user": p.get("user"), "unit": None, "cpu": p.get("cpu") or 0.0, "mem": p.get("mem") or 0.0,
                      "res_kb": p.get("rss_kb") or p.get("res_kb"), "command": cmd, "name": process_name(cmd)})
    agg.add_block(None, procs)
    return agg


def parse_pidstat(text: str, agg: ProcessAggregator | None = None) -> ProcessAggregator:
    """``pidstat`` (-u [-r]) rows: ``HH:MM:SS [AM|PM] UID PID %usr %system %guest %wait %CPU CPU Command``."""
    agg = agg or ProcessAggregator()
    header: list[str] | None = None
    block: list[dict[str, Any]] = []
    rejected = 0

    def flush() -> None:
        nonlocal block, rejected
        if block or rejected:
            agg.add_block(None, block, rejected)
        block, rejected = [], 0

    for line in text.splitlines():
        s = line.strip()
        if not s:
            flush()
            continue
        toks = s.split()
        if "PID" in toks and ("Command" in toks):
            flush()
            i = toks.index("PID")
            header = toks[i - 1:] if i >= 1 and toks[i - 1] in ("UID", "USER") else toks[i:]
            continue
        if header is None or s.startswith(("Linux ", "Average")) and "PID" not in toks:
            if s.startswith("Average:") and header:
                pass
            else:
                continue
        t = toks[1:] if toks[0] != "Average:" else toks[1:]
        if t and t[0] in ("AM", "PM"):
            t = t[1:]
        if len(t) < len(header):
            rejected += 1
            continue
        rec = dict(zip(header, t[:len(header) - 1] + [" ".join(t[len(header) - 1:])]))
        if not str(rec.get("PID", "")).isdigit():
            continue
        cmd = rec.get("Command", "")
        block.append({"pid": int(rec["PID"]), "user": rec.get("UID") or rec.get("USER"), "unit": None,
                      "cpu": _f(rec.get("%CPU")) or 0.0, "mem": _f(rec.get("%MEM")) or 0.0,
                      "res_kb": _f(rec.get("RSS")), "command": cmd, "name": process_name(cmd)})
    flush()
    return agg


# ---------------------------------------------------------------------------------------------------------------------
# diskUsage.log  (repeated `df -k -i` style blocks, each preceded by a date line)
# ---------------------------------------------------------------------------------------------------------------------
PSEUDO_FS = {"devtmpfs", "tmpfs", "overlay", "shm", "none", "cgroup", "sysfs", "proc", "squashfs", "efivarfs"}


def is_pseudo_fs(filesystem: str, mount: str) -> bool:
    return filesystem in PSEUDO_FS or mount.startswith(("/dev", "/sys", "/proc", "/run", "/var/lib/docker/overlay", "/var/lib/containers")) \
        or mount.startswith("/var/lib/kubelet")


def parse_disk_usage(text: str, min_interval_s: int = 900) -> tuple[dict[str, Any], dict[str, int]]:
    """Returns ``({"latest": [rows], "latest_ts", "series": {mount: [{ts, use_pct}]}, "blocks"}, stat)``.
    The per-mount series is thinned to one point per ``min_interval_s``; the *latest* block is always complete."""
    ts: tuple[str, str | None] | None = None
    series: dict[str, list[dict[str, Any]]] = {}
    latest: list[dict[str, Any]] = []
    latest_ts = None
    cur: list[dict[str, Any]] = []
    found = parsed = rejected = blocks = 0
    in_table = False
    last_kept: datetime | None = None

    def flush() -> None:
        nonlocal cur, latest, latest_ts, blocks, last_kept
        if cur:
            blocks += 1
            now = datetime.fromisoformat(ts[0]) if ts else None
            keep = now is None or last_kept is None or (now - last_kept).total_seconds() >= min_interval_s or now < last_kept
            if keep:
                last_kept = now
            for r in cur if keep else []:
                if not is_pseudo_fs(r["filesystem"], r["mount"]):
                    series.setdefault(r["mount"], []).append({"ts": ts[0] if ts else None, "use_pct": r["use_pct"]})
            if ts is None or latest_ts is None or ts[0] >= latest_ts:
                latest, latest_ts = cur, ts[0] if ts else None
        cur = []

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.lower().startswith("filesystem"):
            in_table = True
            continue
        t = parse_ts(s) if len(s) < 64 else None
        if t:
            flush()
            ts, in_table = t, False
            continue
        if not in_table:
            continue
        p = s.split()
        found += 1
        if len(p) < 6:
            rejected += 1
            continue
        pct = None
        # `df -kiP`-like: Filesystem 1K Used Avail Use% [Inodes IUsed IFree IUse%] Mount
        idx_pct = next((i for i, x in enumerate(p) if re.fullmatch(r"\d+(?:\.\d+)?%", x)), None)
        if idx_pct is None or idx_pct < 4:
            rejected += 1
            continue
        try:
            size, used, avail = (float(p[idx_pct - 3]) * 1024, float(p[idx_pct - 2]) * 1024, float(p[idx_pct - 1]) * 1024)
            pct = float(p[idx_pct].rstrip("%"))
        except ValueError:
            rejected += 1
            continue
        rec = {"filesystem": p[0], "mount": p[-1], "size_bytes": int(size), "used_bytes": int(used), "avail_bytes": int(avail), "use_pct": pct}
        if len(p) >= idx_pct + 5 and re.fullmatch(r"\d+(?:\.\d+)?%", p[-2] if p[-2].endswith("%") else ""):
            rec["inode_use_pct"] = float(p[-2].rstrip("%"))
        cur.append(rec)
        parsed += 1
    flush()
    return {"latest": latest, "latest_ts": latest_ts, "series": series, "blocks": blocks}, _stat(found, parsed, rejected)


# ---------------------------------------------------------------------------------------------------------------------
# network snapshots: ifconfig / ip -s link / netstat -i / ss -s
# ---------------------------------------------------------------------------------------------------------------------
def parse_ifconfig(text: str) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    out: dict[str, dict[str, Any]] = {}
    cur: str | None = None
    found = 0
    for line in text.splitlines():
        m = re.match(r"^([\w.\-:@]+?):?\s+(?:flags=|Link encap)", line)
        if m:
            cur = m.group(1)
            out[cur] = {}
            found += 1
            continue
        if cur is None:
            continue
        for rx, keys in ((r"RX packets[: ]+(\d+)(?:\s+bytes[: ]+(\d+))?", ("rx_packets", "rx_bytes")),
                         (r"TX packets[: ]+(\d+)(?:\s+bytes[: ]+(\d+))?", ("tx_packets", "tx_bytes"))):
            mm = re.search(rx, line)
            if mm:
                out[cur][keys[0]] = int(mm.group(1))
                if mm.group(2):
                    out[cur][keys[1]] = int(mm.group(2))
        mm = re.search(r"(RX|TX) packets.*?errors[: ]+(\d+)\s+dropped[: ]+(\d+)", line)
        if mm:
            p = mm.group(1).lower()
            out[cur][f"{p}_errors"], out[cur][f"{p}_dropped"] = int(mm.group(2)), int(mm.group(3))
        mm = re.search(r"(RX|TX) errors[: ]+(\d+)\s+dropped[: ]+(\d+)", line)
        if mm:
            p = mm.group(1).lower()
            out[cur][f"{p}_errors"], out[cur][f"{p}_dropped"] = int(mm.group(2)), int(mm.group(3))
        mm = re.search(r"RX bytes:(\d+).*TX bytes:(\d+)", line)
        if mm:
            out[cur]["rx_bytes"], out[cur]["tx_bytes"] = int(mm.group(1)), int(mm.group(2))
    out = {k: v for k, v in out.items() if v}
    return out, _stat(found, len(out), found - len(out))


def parse_ip_link(text: str) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    """``ip -s link`` (statistics blocks)."""
    out: dict[str, dict[str, Any]] = {}
    lines = text.splitlines()
    cur = None
    found = 0
    for i, line in enumerate(lines):
        m = re.match(r"^\d+:\s+([\w.\-@]+?)(?:@\S+)?:\s", line)
        if m:
            cur = m.group(1)
            out[cur] = {}
            continue
        if cur and re.match(r"^\s+RX:\s+bytes", line) and i + 1 < len(lines):
            v = lines[i + 1].split()
            found += 1
            if len(v) >= 4:
                out[cur].update(rx_bytes=int(v[0]), rx_packets=int(v[1]), rx_errors=int(v[2]), rx_dropped=int(v[3]))
        elif cur and re.match(r"^\s+TX:\s+bytes", line) and i + 1 < len(lines):
            v = lines[i + 1].split()
            if len(v) >= 4:
                out[cur].update(tx_bytes=int(v[0]), tx_packets=int(v[1]), tx_errors=int(v[2]), tx_dropped=int(v[3]))
    out = {k: v for k, v in out.items() if len(v) > 1}
    return out, _stat(found, len(out), max(found - len(out), 0))


def parse_netstat_i(text: str) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    out: dict[str, dict[str, Any]] = {}
    hdr: list[str] | None = None
    found = rejected = 0
    for line in text.splitlines():
        p = line.split()
        if p[:1] == ["Iface"]:
            hdr = p
            continue
        if hdr is None or not p:
            continue
        found += 1
        if len(p) < len(hdr):
            rejected += 1
            continue
        r = dict(zip(hdr, p))
        try:
            out[r["Iface"]] = {"rx_packets": int(r["RX-OK"]), "rx_errors": int(r["RX-ERR"]), "rx_dropped": int(r["RX-DRP"]),
                               "tx_packets": int(r["TX-OK"]), "tx_errors": int(r["TX-ERR"]), "tx_dropped": int(r["TX-DRP"])}
        except (KeyError, ValueError):
            rejected += 1
    return out, _stat(found, len(out), rejected)


def parse_ss_summary(text: str) -> tuple[dict[str, Any], dict[str, int]]:
    out: dict[str, Any] = {}
    m = re.search(r"Total:\s+(\d+)", text)
    if m:
        out["total"] = int(m.group(1))
    m = re.search(r"TCP:\s+(\d+)\s+\(estab\s+(\d+),\s+closed\s+(\d+),\s+orphaned\s+(\d+),\s+timewait\s+(\d+)\)", text)
    if m:
        out.update(tcp=int(m.group(1)), estab=int(m.group(2)), closed=int(m.group(3)), orphaned=int(m.group(4)), timewait=int(m.group(5)))
    n = 1 if out else 0
    if not out:                                # plain `ss`/`netstat -an`: count established sockets
        est = len(re.findall(r"\bESTAB(?:LISHED)?\b", text))
        lis = len(re.findall(r"\bLISTEN\b", text))
        if est or lis:
            out.update(estab=est, listen=lis)
            n = est + lis
    return out, _stat(n, 1 if out else 0, 0 if out else n)
