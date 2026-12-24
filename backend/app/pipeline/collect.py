"""Collector: maps extracted files to hosts and parses per-host system / sar / process data."""
from __future__ import annotations

import posixpath
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app.analysis import hwinfo as hwinfo_an
from app.analysis import storage_layout as storage_layout_an
from app.analysis import hypervisor as hypervisor_an
from app.parsers import envinfo
from app.parsers import perfdata as pd
from app.parsers import system as sysp
from app.parsers.common import IP_RE, read_text, size_to_bytes
from app.parsers.sar import parse_sar_rows
from app.pipeline import perf_discovery as disc
from app.pipeline.perf_metrics import HostSamples, build_fleet

_MARKERS = {"hostname", "uname", "df", "free", "ifconfig", "uptime", "lscpu", "meminfo", "cpuinfo", "top", "sar", "sysstat"}
_HOSTDIR_RE = re.compile(r"(?P<name>[A-Za-z0-9._\-]*?)[-_]?(?P<ip>(?:\d{1,3}\.){3}\d{1,3})")
# get_logs run on a managed host and collected by the console nests as  logs_<hostname>_<yyyymmdd>_<id>/ or logs_<hostname>_<timestamp>/
_BUNDLE_PREFIX = re.compile(r"^(?:.*?/)?(?P<dir>(?:logs|get_logs|diag|qradar_logs)_(?P<host>[^/]+?)_\d{6,14}(?:_\w+)?)(?:/|$)", re.I)


def _base(p: str) -> str:
    return posixpath.basename(p).lower().split(".")[0]


class FileIndex:
    def __init__(self, root: Path, files: list[dict[str, Any]]) -> None:
        self.root = root
        self.files = [f for f in files if f.get("extracted")]
        self.by_cat: dict[str, list[str]] = defaultdict(list)
        for f in self.files:
            self.by_cat[f["category"]].append(f["path"])
        self.host_roots = self._detect_host_roots()

    # ------------------------------------------------------------------
    def _detect_host_roots(self) -> list[str]:
        marker_dirs: set[str] = set()
        ip_dirs: set[str] = set()
        bundle_dirs: set[str] = set()
        for f in self.files:
            p = f["path"]
            d = posixpath.dirname(p)
            bp = _BUNDLE_PREFIX.match(p)
            if bp:
                bundle_dirs.add(bp.group("dir"))
            if "pipelinePerformanceCsvFiles" in p:
                prefix = p.split("pipelinePerformanceCsvFiles")[0].strip("/")
                if prefix:
                    bundle_dirs.add(prefix)
            # systemStabMon date folders (uptime.log ...) and journal dumps (sysstat.service.log) are not host directories
            if _base(p) in _MARKERS and f["category"] != "perfdata" and ".service." not in p:
                marker_dirs.add(d)
            for i, part in enumerate(p.split("/")[:-1]):
                if IP_RE.search(part):
                    ip_dirs.add("/".join(p.split("/")[: i + 1]))
        roots = set(ip_dirs) | set(bundle_dirs)
        for d in sorted(marker_dirs, key=lambda x: x.count("/")):
            if not any(d == r or d.startswith(r + "/") for r in roots):
                roots.add(d)
        return sorted(roots, key=lambda x: -len(x))   # longest first for matching

    def host_of(self, path: str) -> str | None:
        for r in self.host_roots:
            if path == r or path.startswith(r + "/") or posixpath.dirname(path) == r:
                return r
        return None

    def read(self, rel: str, max_bytes: int = 64 * 1024 * 1024) -> str:
        return read_text(self.root / rel, max_bytes)

    def find(self, pattern: str, cat: str | None = None) -> list[str]:
        rx = re.compile(pattern, re.I)
        pool = self.by_cat.get(cat, []) if cat else [f["path"] for f in self.files]
        return [p for p in pool if rx.search(p)]


def host_identity(idx: FileIndex, root: str | None, files: list[str]) -> dict[str, Any]:
    name, ip = None, None
    for p in files:
        base = _base(p)
        if base == "hostname" or p.endswith("/hostname") or p.endswith("/etc/hostname"):
            try:
                t = idx.read(p, 4096).strip().splitlines()
                if t:
                    first = t[0].strip()
                    if first and not first.startswith("#"):
                        name = first.split(".")[0]
            except OSError:
                pass
        elif "network" in p.lower() or "nva.conf" in p.lower():
            try:
                t = idx.read(p, 16384)
                m_hn = re.search(r"^\s*HOSTNAME\s*=\s*([A-Za-z0-9._\-]+)", t, re.M | re.I)
                if m_hn and not name:
                    name = m_hn.group(1).split(".")[0]
                m_ip = re.search(r"^\s*(?:NVA_IP|IPADDR|IP)\s*=\s*((?:\d{1,3}\.){3}\d{1,3})", t, re.M | re.I)
                if m_ip and not ip:
                    ip = m_ip.group(1)
            except OSError:
                pass
    bp = _BUNDLE_PREFIX.match((root or "") + "/")
    if bp and not name:
        name = bp.group("host")
    if root:
        m = _HOSTDIR_RE.search(posixpath.basename(root))
        if m:
            ip = ip or m.group("ip")
            name = name or (m.group("name") or None)
        name = name or (None if bp else posixpath.basename(root))
    for p in files:
        if _base(p) in ("ifconfig", "ip") or "ip_addr" in p.lower() or "ipaddr" in p.lower():
            try:
                t = idx.read(p, 256 * 1024)
                ips = [x for x in re.findall(r"inet (?:addr:)?((?:\d{1,3}\.){3}\d{1,3})", t) if not x.startswith("127.")]
                if ips and not ip:
                    ip = ips[0]
            except OSError:
                pass
    return {"hostname": name, "ip": ip}


_AUX_NAME = re.compile(r"(^|/)(os-release|redhat-release|system-release|dmidecode[^/]*|hardware[^/]*|lshw[^/]*|(qradar[_-]?)?version[^/]*|build[^/]*)$", re.I)


def _resolve_identity(root: str, ident: dict[str, Any], mh: list[dict[str, Any]], n_roots: int) -> dict[str, Any]:
    """Attach hostname / ip from the managedhost table: nested ``logs_<host>_...`` bundles by name, the bundle root = console."""
    ident = dict(ident)
    rows = [r for r in mh if str(r.get("status") or "").lower() != "deleted"]
    bp = _BUNDLE_PREFIX.match(root + "/") if root else None
    hit = None
    if bp:
        hn = bp.group("host").lower()
        hit = next((r for r in rows if (r.get("hostname") or "").lower() == hn or (r.get("hostname") or "").lower().split(".")[0] == hn.split(".")[0]), None)
        ident["hostname"] = (hit or {}).get("hostname") or ident.get("hostname") or bp.group("host")
    elif not root:
        hit = next((r for r in rows if str(r.get("isconsole") or "").lower() in ("t", "true", "1", "yes")), None)
        ident["hostname"] = ident.get("hostname") or (hit or {}).get("hostname") or "console"
        ident["console"] = True
    if not hit and ident.get("hostname"):
        hn = str(ident["hostname"]).lower()
        hit = next((r for r in rows if (r.get("hostname") or "").lower() == hn or (r.get("hostname") or "").lower().split(".")[0] == hn.split(".")[0]), None)
    if not hit and ident.get("ip"):
        hip = str(ident["ip"]).strip()
        hit = next((r for r in rows if (r.get("ip") or "").strip() == hip), None)
    if not hit and root:
        rlow = root.lower()
        hit = next((r for r in rows if (r.get("hostname") or "").lower() in rlow or (r.get("ip") or "") in rlow), None)
    if hit:
        ident["hostname"] = (hit or {}).get("hostname") or ident.get("hostname")
        ident["ip"] = ident.get("ip") or hit.get("ip")
        ident["managed_host_id"] = hit.get("id")
    return ident


def _read(idx: FileIndex, rel: str, limit: int = 320 * 1024 * 1024) -> str:
    return idx.read(rel, limit)


def _feed(idx: FileIndex, src: disc.PerfSource, hs: HostSamples, perf: dict[str, Any], inv: disc.Inventory, host: str) -> None:
    """Parse one discovered source into the host's sample store and legacy snapshot keys."""
    k, p = src.kind, src.path
    if src.binary:
        inv.unparsed(host, k, f"{p} is a binary sysstat data file; export it with `sadf -d` / `sar -f` to include it")
        return
    try:
        text = _read(idx, p)
    except OSError as e:
        inv.unparsed(host, k, f"{p}: {e}")
        return
    if not text.strip():
        inv.file(host, k, {"found": 0, "parsed": 0, "rejected": 0})
        return
    base = disc._norm_name(p)
    if k == "dstat":
        rows, st = pd.parse_dstat(text)
        hs.add_dstat(rows)
    elif k == "vmstat_csv":
        rows, st = pd.parse_vmstat(text)
        hs.add_vmstat(rows, "vmstat_csv")
    elif k == "vmstat":
        rows, st = pd.parse_vmstat(text)
        hs.add_vmstat(rows, "vmstat")
    elif k == "uptime_csv":
        rows, st = pd.parse_uptime_csv(text)
        hs.add_uptime(rows)
    elif k == "httpd_count":
        rows, st = pd.parse_httpd_count(text)
        hs.add_httpd(rows)
    elif k == "iostat_csv":
        rows, st = pd.parse_iostat_csv(text)
        hs.add_iostat(rows, "iostat_csv")
    elif k == "iostat":
        rows, st = pd.parse_iostat_text(text)
        hs.add_iostat(rows, "iostat")
    elif k in ("sar", "mpstat"):
        series, cpus, st = parse_sar_rows(text)
        if not sum(len(v) for v in series.values()):
            inv.file(host, k, st, ok=False)
            return
        hs.add_sar(series, cpus, "sar" if k == "sar" else "mpstat")
    elif k == "top_blocks":
        agg = hs.agg_mem if "mem" in base else hs.agg_cpu
        before = agg.stat
        pd.aggregate_top(text, agg)
        after = agg.stat
        st = {x: after[x] - before[x] for x in after}
    elif k == "top":
        before = hs.agg_cpu.stat
        pd.aggregate_top(text, hs.agg_cpu)
        after = hs.agg_cpu.stat
        st = {x: after[x] - before[x] for x in after}
        perf["top"] = sysp.parse_top(text)
    elif k == "ps":
        ps = sysp.parse_ps(text)
        pd.aggregate_ps(ps["processes"], hs.agg_cpu)
        perf["ps"] = ps
        perf["httpd_count_snapshot"] = ps["httpd_count"]
        st = {"found": len(ps["processes"]), "parsed": len(ps["processes"]), "rejected": 0}
    elif k == "pidstat":
        before = hs.agg_cpu.stat
        pd.parse_pidstat(text, hs.agg_cpu)
        after = hs.agg_cpu.stat
        st = {x: after[x] - before[x] for x in after}
    elif k == "disk_usage":
        d, st = pd.parse_disk_usage(text)
        hs.add_disk_usage(d)
    elif k == "df":
        df = sysp.parse_df(text)
        perf["df"] = _merge_df(perf["df"], df)
        st = {"found": len(df), "parsed": len(df), "rejected": 0}
    elif k == "mount":
        mounts = sysp.parse_mount(text)
        perf.setdefault("mounts", {}).update(mounts)
        st = {"found": len(mounts), "parsed": len(mounts), "rejected": 0}
    elif k == "free":
        mem = sysp.parse_free(text)
        perf["memory"] = {**perf["memory"], **mem}
        st = {"found": 1, "parsed": 1 if mem else 0, "rejected": 0 if mem else 1}
    elif k == "meminfo":
        mem = sysp.parse_meminfo(text)
        perf["memory"] = {**perf["memory"], **mem}
        st = {"found": 1, "parsed": 1 if mem else 0, "rejected": 0 if mem else 1}
    elif k == "lscpu":
        perf["hardware"].update({a: b for a, b in sysp.parse_lscpu(text).items() if b})
        st = {"found": 1, "parsed": 1, "rejected": 0}
    elif k == "cpuinfo":
        ci = sysp.parse_cpuinfo(text)
        perf["hardware"].setdefault("cpus", ci["cpus"])
        perf["hardware"].setdefault("model", ci["model"])
        st = {"found": 1, "parsed": 1, "rejected": 0}
    elif k == "uptime":
        up = sysp.parse_uptime(text)
        perf["uptime"] = up
        st = {"found": 1, "parsed": 1 if up.get("load") else 0, "rejected": 0 if up.get("load") else 1}
    elif k == "ifconfig":
        n, st = pd.parse_ifconfig(text)
        perf["net_counters"].update({a: b for a, b in n.items() if a != "lo"})
    elif k == "ip_link":
        n, st = pd.parse_ip_link(text)
        perf["net_counters"].update({a: b for a, b in n.items() if a != "lo"})
    elif k == "netstat":
        n, st = pd.parse_netstat_i(text)
        for a, b in n.items():
            if a != "lo":
                perf["net_counters"].setdefault(a, {}).update(b)
        conn, _ = pd.parse_ss_summary(text)
        if conn:
            perf["connections"] = conn
    elif k == "ss":
        conn, st = pd.parse_ss_summary(text)
        if conn:
            perf["connections"] = conn
    else:
        return
    inv.file(host, k, st, ok=bool(st.get("parsed")) or not st.get("found"))
    if st.get("parsed") or k in ("free", "df", "mount", "meminfo", "lscpu", "cpuinfo", "uptime"):
        perf["sources"].append(p)


def _aux(idx: FileIndex, files: list[str], perf: dict[str, Any]) -> None:
    """OS release, QRadar version and hardware product from small descriptive files (not performance samples)."""
    for p in files:
        if not _AUX_NAME.search(p):
            continue
        try:
            text = idx.read(p, 1024 * 1024)
        except OSError:
            continue
        osr = sysp.parse_os_release(text)
        if osr:
            perf["hardware"].setdefault("os", osr)
        vi = sysp.find_version_info(text) if re.search(r"(^|/)(version|qradar[_-]?version|build)", p, re.I) else {}
        if vi:
            perf["version_info"] = vi
            perf["version"] = vi.get("version")
        prod = re.search(r"Product Name:\s*(.+)", text)
        if prod:
            perf["hardware"]["model"] = perf["hardware"].get("model_hw") or prod.group(1).strip()
            perf["hardware"]["platform"] = prod.group(1).strip()


def collect_performance(idx: FileIndex, managed_hosts: list[dict[str, Any]] | None = None, progress=None) -> dict[str, Any]:
    """Discover + parse every performance source in the bundle.

    Returns ``{"hosts": {root: perf}, "fleet": perf|None, "inventory": {...}}`` - ``perf`` holds the legacy snapshot keys
    (df / memory / hardware / identity ...) plus ``metrics`` (time series + statistics), ``top_cpu`` / ``top_mem``.
    """
    mh = managed_hosts or []
    paths = [f["path"] for f in idx.files]
    sources = disc.discover(idx.root, paths)
    roots: dict[str, list[disc.PerfSource]] = defaultdict(list)
    for s in sources:
        r = s.host_root or (idx.host_of(s.path) or "")
        if not s.host_root and _BUNDLE_PREFIX.match(s.path):
            r = _BUNDLE_PREFIX.match(s.path).group(1)       # type: ignore[union-attr]
        roots[r].append(s)
    aux_by_root: dict[str, list[str]] = defaultdict(list)
    for f in idx.files:
        if f["category"] in ("system", "config", "hostcontext") and f["size"] < 1024 * 1024 and _AUX_NAME.search(f["path"]):
            m = _BUNDLE_PREFIX.match(f["path"])
            aux_by_root[m.group(1) if m else (idx.host_of(f["path"]) or "")].append(f["path"])

    inv = disc.Inventory()
    hosts: dict[str, dict[str, Any]] = {}
    samples: dict[str, HostSamples] = {}
    total = max(len(sources), 1)
    done = 0
    for root in sorted(roots):
        files_here = [s.path for s in roots[root]]
        ident = _resolve_identity(root, host_identity(idx, root or None, files_here + aux_by_root.get(root, [])), mh, len(roots))
        label = ident.get("hostname") or ident.get("ip") or root or "console"
        perf: dict[str, Any] = {"df": [], "memory": {}, "hardware": {}, "sources": [], "net_counters": {}}
        hs = HostSamples(label)
        for src in sorted(roots[root], key=lambda s: s.path):
            _feed(idx, src, hs, perf, inv, label)
            done += 1
            if progress and done % 10 == 0:
                progress(done / total, f"{done}/{total} performance files")
        _aux(idx, aux_by_root.get(root, []), perf)
        perf["key"] = root or "console"
        perf["identity"] = ident
        perf["files"] = dict(sorted(Counter(s.kind for s in roots[root]).items()))
        samples[root] = hs
        hosts[root] = perf

    # derive what the samplers do not state (total RAM) before building the series
    for root, hs in samples.items():
        perf = hosts[root]
        mem = perf["memory"]
        if mem.get("total"):
            hs.total_hint_kb, hs.total_hint_src = mem["total"] / 1024.0, "free / meminfo"
        else:
            tm = hs.agg_mem.total_mem_kb() or hs.agg_cpu.total_mem_kb()
            if tm:
                hs.total_hint_kb, hs.total_hint_src = tm, "derived from top RES / %MEM"
    fleet_hosts: list[HostSamples] = []
    for root, hs in samples.items():
        perf = hosts[root]
        m = hs.build()
        perf["metrics"] = m
        perf["has_metrics"] = bool(m["samples"])
        perf["top_cpu"] = hs.agg_cpu.ranking("cpu") if hs.agg_cpu.blocks else (hs.agg_mem.ranking("cpu") if hs.agg_mem.blocks else [])
        perf["top_mem"] = hs.agg_mem.ranking("mem") if hs.agg_mem.blocks else (hs.agg_cpu.ranking("mem") if hs.agg_cpu.blocks else [])
        perf["process_snapshots"] = {"cpu": hs.agg_cpu.blocks, "mem": hs.agg_mem.blocks}
        # filesystem table: diskUsage latest block is authoritative; `df` snapshot fills what is missing
        if hs.fs_latest:
            fs = [f for f in hs.fs_latest if not pd.is_pseudo_fs(f["filesystem"], f["mount"])]
            perf["df"] = _merge_df(fs, perf["df"])
            perf["df_as_of"] = hs.fs_latest_ts
        # hardware / memory snapshot gaps are filled from measured series, flagged as derived
        hw = perf["hardware"]
        msum = m["summary"].get("memory") or {}
        if not perf["memory"].get("total") and msum.get("total_kb"):
            last = (m["series"].get("memory") or [{}])[-1]
            tot = msum["total_kb"] * 1024
            used = (last.get("used_kb") or msum.get("used_kb_avg") or 0) * 1024
            free = (last.get("free_kb") or msum.get("free_kb_avg") or 0) * 1024
            avail = free + (msum.get("cache_kb_avg") or 0) * 1024 + (msum.get("buff_kb_avg") or 0) * 1024
            perf["memory"] = {"total": int(tot), "used": int(used), "free": int(free), "available": int(avail), "derived": msum.get("total_source")}
            ssum = m["summary"].get("swap") or {}
            if ssum.get("total_kb"):
                perf["memory"]["swap_total"] = int(ssum["total_kb"] * 1024)
                perf["memory"]["swap_used"] = int((ssum.get("used_kb_max") or 0) * 1024)
        if perf["memory"].get("total"):
            hw["memory_bytes"] = perf["memory"]["total"]
            if perf["memory"].get("derived"):
                hw["memory_derived"] = perf["memory"]["derived"]
        if not hw.get("cpus") and m.get("cpus"):
            hw["cpus"] = m["cpus"]
        hw["disk_bytes"] = sum(f["size_bytes"] or 0 for f in perf["df"] if f["mount"] in ("/store", "/", "/storetmp", "/transient")) or None
        hw["swap_bytes"] = perf["memory"].get("swap_total")
        perf["httpd_count"] = (m["summary"].get("httpd") or {}).get("latest")
        if perf["httpd_count"] is None:
            perf["httpd_count"] = perf.get("httpd_count_snapshot")
        perf["tz"] = m["tz"]
        if perf["has_metrics"] or perf["df"] or perf["memory"] or perf.get("top") or perf.get("ps"):
            fleet_hosts.append(hs)
        perf["__hs"] = hs

    # inventory (rows keyed by host label), candidate locations, headline counters
    parsed_by_kind = {k: inv.total((k,), "parsed") for k in disc.ALL_KINDS}
    cpu_n = mem_n = disk_n = net_n = proc_n = 0
    for root, perf in hosts.items():
        n = perf["metrics"]["samples"]
        cpu_n += n.get("cpu", 0)
        mem_n += n.get("memory", 0)
        disk_n += n.get("disk", 0)
        net_n += n.get("network", 0)
        proc_n += n.get("process", 0)
    diag = {
        "performance_files_found": len(sources),
        "sar_files_found": sum(1 for s in sources if s.kind in ("sar", "mpstat")),
        "sar_files_parsed": inv.parsed_files(("sar", "mpstat")),
        "sar_binary_unparsed": sum(1 for s in sources if s.binary),
        "cpu_records": cpu_n, "memory_records": mem_n, "disk_records": disk_n, "network_records": net_n, "process_records": proc_n,
        "records_found": inv.total(None, "found"), "records_parsed": inv.total(None, "parsed"), "records_rejected": inv.total(None, "rejected"),
        "locations": disc.candidate_locations(paths),
        "inventory": inv.rows(), "parser_errors": inv.errors[:50],
        "hosts_with_data": len(fleet_hosts),
        "files_by_kind": dict(sorted(Counter(s.kind for s in sources).items())),
        "parsed_by_kind": {k: v for k, v in parsed_by_kind.items() if v},
    }
    fleet = None
    if fleet_hosts:
        fh = build_fleet(fleet_hosts)
        fm = fh.build()
        fleet = {"metrics": fm, "has_metrics": bool(fm["samples"]), "hosts": [h.label for h in fleet_hosts],
                 "identity": {"hostname": "Global", "ip": None}, "key": "__global__"}
    out_hosts = {}
    for root, perf in hosts.items():
        perf.pop("__hs", None)
        if perf["has_metrics"] or perf["df"] or perf["memory"] or perf.get("top") or perf.get("ps") or perf["net_counters"]:
            out_hosts[root or "console"] = perf
    return {"hosts": out_hosts, "fleet": fleet, "inventory": diag}


def _merge_df(a: list[dict], b: list[dict]) -> list[dict]:
    seen = {f["mount"] for f in a}
    return a + [f for f in b if f["mount"] not in seen]


def collect_misc(idx: FileIndex) -> dict[str, Any]:
    """Version info, masterlist, tunnel errors, install type from anywhere in the bundle."""
    info: dict[str, Any] = {}
    candidates = idx.find(r"(^|/)(VERSION|version|qradar_version|build_info|qradar-release|system_info)[^/]*$") + \
        idx.find(r"/opt/qradar/conf/.*\.(properties|conf)$")
    for p in candidates[:40]:
        try:
            t = idx.read(p, 512 * 1024)
        except OSError:
            continue
        vi = sysp.find_version_info(t)
        for k, v in vi.items():
            info.setdefault(k, v)
    ml = idx.find(r"masterlist", None)
    if ml:
        t = idx.read(ml[0], 1024 * 1024)
        info["masterlist"] = sorted(set(IP_RE.findall(t)))
    tunnel_err = 0
    for p in idx.find(r"(tunnel|autossh|ssh).*log|qradar\.(error|log)|hostcontext", "log")[:20] + idx.by_cat.get("hostcontext", [])[:20]:
        try:
            t = idx.read(p, 8 * 1024 * 1024)
        except OSError:
            continue
        tunnel_err += len(re.findall(r"(tunnel|autossh|ssh).{0,80}(fail|refused|timed? ?out|down|error)", t, re.I))
    info["tunnel_errors"] = tunnel_err
    hw_text = ""
    for p in idx.find(r"dmidecode|hardware|lshw|system[_-]?info", None)[:6]:
        hw_text += idx.read(p, 512 * 1024)
    if hw_text:
        if re.search(r"VMware|KVM|Xen|Hyper-V|VirtualBox|Amazon EC2|Microsoft Corporation.*Virtual", hw_text, re.I):
            info["install_type"] = "Virtual appliance"
        elif re.search(r"IBM|Lenovo|Dell|HP|Hewlett|Supermicro", hw_text, re.I):
            info["install_type"] = "Physical appliance / hardware"
        pn = re.search(r"Product Name:\s*(.+)", hw_text)
        if pn:
            info["platform"] = pn.group(1).strip()
        mf = re.search(r"Manufacturer:\s*(.+)", hw_text)
        if mf:
            info["manufacturer"] = mf.group(1).strip()
    return info


_EVIDENCE_FILES: tuple[tuple[str, str, Any], ...] = (
    ("myver", r"(^|/)(.*myver.*|opt/qradar/bin/myver.*|system_info/.*|.*qradar_version.*|.*about.*)$", envinfo.parse_myver_text),
    ("myver", r"(^|/)log_qradar_info[^/]*\.(txt|log)$", hwinfo_an.parse_qradar_info_version),   # the SYSTEM INFO / MYVER sections of get_logs, per host tree
    ("nva", r"(^|/)opt/qradar/conf/nva\.conf$", envinfo.parse_nva_conf),
    ("install", r"(^|/)var/log/(install\.log|qradar_setup\.log|qradar_netsetup\.log|setup-[^/]+/.*\.log)$", envinfo.parse_install_log),
    ("versionfile", r"(^|/)(VERSION|qradar_version|build_info|buildinfo|qradar-release|version\.conf|etc/qradar-release|about\.txt|about\.log|system_info/about)$", envinfo.parse_version_file),
    ("hotfix", r"(^|/)var/log/hotfix_patcher\.log$", envinfo.parse_hotfix_log),
    ("updates_log", r"(^|/)var/log/(qradar_patches\.log|qradar_updates\.log|installed_updates\.log|update_history\.log|autoupdate\.log|.*patch.*\.log)$", envinfo.parse_updates_log),
    ("rpms", r"(^|/)(system_info/rpm.*\.txt|system_info/packages\.txt|installed-rpms|var/log/rpms\.log)$", envinfo.parse_rpms_text),
    ("pci", r"(^|/)var/log/setup-[^/]+/check-hardware\.log$", lambda t: envinfo.parse_hardware_text(t, "pci")),
    ("dmidecode", r"(^|/)([^/]*dmidecode[^/]*|lshw[^/]*|[^/]*hardware[_-]?info[^/]*)$", lambda t: envinfo.parse_hardware_text(t, "dmidecode")),
    ("os_release", r"(^|/)etc/(os-release|redhat-release)$", lambda t: {"pretty": sysp.parse_os_release(t)}),
    *hypervisor_an.EVIDENCE_FILES,
    ("qradar_info", r"(^|/)log_qradar_info[^/]*\.(txt|log)$", hwinfo_an.parse_qradar_info),
    ("qradar_storage", r"(^|/)log_qradar_info[^/]*\.(txt|log)$", storage_layout_an.parse),
)
_EVIDENCE_PREFIX = re.compile(r"^(?P<prefix>.*?)/?(?:opt/qradar/|var/log/|etc/|system_info/|proc/|sys/class/|VERSION|qradar_version|build_info|buildinfo|qradar-release|installed-rpms|myver)")


def collect_env_evidence(idx: FileIndex) -> dict[str, list[dict[str, Any]]]:
    """Every environment-identifying file in the bundle, parsed, each tagged with the bundle prefix of the host tree it came from
    (``""`` = the Console's own tree).  The validation layer decides which of these may be shown."""
    out: dict[str, list[dict[str, Any]]] = {k: [] for k, _, _ in _EVIDENCE_FILES}
    seen_myver_paths = set()
    for kind, rx, parse in _EVIDENCE_FILES:
        for p in idx.find(rx)[:50]:
            if p.endswith(".gz") or ".audit.log" in p.lower() or "backend.audit" in p.lower():
                continue
            try:
                t = idx.read(p, 4 * 1024 * 1024)
            except OSError:
                continue
            m = _EVIDENCE_PREFIX.match(p)
            parsed = parse(t)
            if parsed:
                out[kind].append({"path": p, "prefix": (m.group("prefix") if m else posixpath.dirname(p)).strip("/"), "parsed": parsed})
                if kind == "myver":
                    seen_myver_paths.add(p)

    # Search all extracted files for "Release name", "myver", "with patch ... applied", "upgraded to QRadar", or "Patch '..."
    has_p1_fp = any(e.get("parsed", {}).get("priority") == 1 and e.get("parsed", {}).get("fix_pack") and e.get("parsed", {}).get("fix_pack") != "GA" for e in out.get("myver", []))
    if not has_p1_fp:
        for f in idx.files:
            p = f["path"]
            if p in seen_myver_paths or p.endswith(".gz") or p.endswith(".sql") or p.endswith(".csv") or p.endswith(".bin") or ".audit.log" in p.lower() or "backend.audit" in p.lower():
                continue
            try:
                t = idx.read(p, 4 * 1024 * 1024)
            except OSError:
                continue
            if re.search(r"Release\s+name|myver|with\s+patch\s+.*?applied|upgraded\s+to\s+QRadar|Patch\s+['\"]?\d{4}\.\d+|About\s+to\s+install\s+QRadar|releaseName|\?version=", t, re.I):
                parsed = envinfo.parse_myver_text(t)
                if parsed and (parsed.get("release_name") or parsed.get("fix_pack")):
                    m = _EVIDENCE_PREFIX.match(p)
                    out["myver"].append({"path": p, "prefix": (m.group("prefix") if m else posixpath.dirname(p)).strip("/"), "parsed": parsed})
                    seen_myver_paths.add(p)
                    if parsed.get("priority") == 1 and parsed.get("fix_pack") and parsed.get("fix_pack") != "GA":
                        break
    return out


_CAP_RE = re.compile(r"(?P<prefix>.*?)(?:^|/)?opt/qradar/conf/capabilities/hostcapabilities\.xml$")
_PS_RE = re.compile(r"(?P<prefix>.*?)(?:^|/)?app-framework/[^/]+/docker_ps\.log$")
_VOL_RE = re.compile(r"(?P<prefix>.*?)(?:^|/)?(?:logs/)?store/docker/volumes/(?P<vol>qapp-\d+)/")


def _prefix(m: re.Match[str]) -> str:
    return m.group("prefix").strip("/")


def collect_deploy_files(idx: FileIndex) -> dict[str, Any]:
    """File-based deployment evidence: host capability files, docker/app-framework output per bundle, HA logs.

    Files are keyed by the bundle prefix they live under (``""`` for the console's own tree, ``logs_<host>_<date>_<id>`` for a
    managed host collected by the console) so every file is tied to the host whose tree it came from, via that host's IP."""
    caps: list[dict[str, Any]] = []
    for p in idx.find(r"(^|/)opt/qradar/conf/capabilities/hostcapabilities\.xml$"):
        try:
            t = idx.read(p, 64 * 1024)
        except OSError:
            continue
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', t))
        m = _CAP_RE.match(p)
        caps.append({"file": p, "prefix": _prefix(m) if m else "", "ip": attrs.get("IP"), "hostname": attrs.get("hostName"),
                     "console": attrs.get("isConsole", "").lower() == "true", "appliance_type": attrs.get("applianceType"),
                     "version": attrs.get("qradarVersion"), "serial": attrs.get("hardwareSerial")})
    ip_of = {c["prefix"]: c["ip"] for c in caps}
    dock: dict[str, dict[str, Any]] = {}
    for p in idx.find(r"(^|/)app-framework/[^/]+/docker_ps\.log$"):
        m = _PS_RE.match(p)
        pre = _prefix(m) if m else ""
        try:
            t = idx.read(p, 2 * 1024 * 1024)
        except OSError:
            continue
        containers = []
        for line in t.splitlines()[1:]:
            mm = re.search(r"qapp/(\d+):\S+", line)
            if mm:
                nm = line.split()[-1]
                containers.append({"app_id": mm.group(1), "name": nm, "status": " ".join(re.findall(r"Up [^ ]+ [^ ]+|Exited[^ ]*", line)[:1])})
        d = dock.setdefault(pre, {"prefix": pre, "ip": ip_of.get(pre), "containers": [], "volumes": [], "files": []})
        d["containers"] += containers
        d["files"].append(p)
    for p in idx.find(r"store/docker/volumes/qapp-\d+/"):
        m = _VOL_RE.match(p)
        if m:
            d = dock.setdefault(_prefix(m), {"prefix": _prefix(m), "ip": ip_of.get(_prefix(m)), "containers": [], "volumes": [], "files": []})
            if m.group("vol") not in d["volumes"]:
                d["volumes"].append(m.group("vol"))
    ha_logs = []
    for p in idx.find(r"(^|/)qradar-ha\.log(\.gz)?$"):
        try:
            t = idx.read(p, 8 * 1024 * 1024)
        except OSError:
            continue
        lines = [l for l in t.splitlines() if l.strip()]
        nc = sum(1 for l in lines if "HA is not configured" in l)
        act = [l for l in lines if re.search(r"drbd|heartbeat|failover|cluster|primary|secondary|standby", l, re.I) and "not configured" not in l]
        ha_logs.append({"file": p, "lines": len(lines), "not_configured": nc, "activity": len(act), "last": (act[-1][:120] if act else None)})
    ha_files = []
    for p in idx.find(r"(^|/)etc/(drbd\.conf|drbd\.d/[^/]+\.res|ha\.d/[^/]+)$")[:10]:
        try:
            t = idx.read(p, 256 * 1024)
        except OSError:
            continue
        res = re.findall(r"^\s*resource\s+(\S+)", t, re.M)           # a stub drbd.conf holding only a global{} block is NOT an HA setup
        ha_files.append({"file": p, "resources": res, "configured": bool(res)})

    qapp_data: list[dict[str, Any]] = []
    for p in idx.find(r"(^|/)(.*qappmanager.*|.*installed_application.*|opt/qradar/support/qappmanager.*)$")[:10]:
        try:
            t = idx.read(p, 4 * 1024 * 1024)
        except OSError:
            continue
        from app.parsers import domain as dom
        parsed = dom.parse_qappmanager_text(t)
        if parsed:
            qapp_data.extend(parsed)

    return {"capabilities": caps, "docker": list(dock.values()), "ha_logs": ha_logs, "ha_files": ha_files, "qappmanager": qapp_data}
