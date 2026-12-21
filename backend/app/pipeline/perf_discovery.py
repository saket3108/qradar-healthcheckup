"""Performance Discovery Service.

Walks the *whole* extracted file index (no hard-coded locations) and recognises every performance-related source
by file name and, where a name is ambiguous, by a content signature: sar / sysstat, top, vmstat, iostat, pidstat,
mpstat, free, df, netstat, ss, ps, ifconfig, ip, QRadar systemStabMon collector files (dstat, systemStats, uptime,
httpd_count, iostat_<dev>, top10cpu/mem, diskUsage) and the pipeline performance CSVs.

It also owns the *parser inventory* (Source Found / Records Found / Records Parsed / Records Rejected) that is shown
in the Performance diagnostics panel, and the report of which well-known candidate locations exist in the bundle.
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# kinds whose records feed the metric model (others are informational / handled by the legacy snapshot parsers)
METRIC_KINDS = ("sar", "mpstat", "pidstat", "dstat", "vmstat_csv", "vmstat", "uptime_csv", "httpd_count", "iostat_csv",
                "iostat", "top_blocks", "top", "ps", "disk_usage", "ifconfig", "ip_link", "netstat", "ss")
SNAPSHOT_KINDS = ("free", "df", "mount", "meminfo", "lscpu", "cpuinfo", "uptime")
ALL_KINDS = METRIC_KINDS + SNAPSHOT_KINDS + ("pipeline_csv",)

KIND_LABEL = {
    "sar": "sar (sysstat text)", "mpstat": "mpstat", "pidstat": "pidstat", "dstat": "dstat (systemStabMon)",
    "vmstat_csv": "systemStats (vmstat CSV)", "vmstat": "vmstat", "uptime_csv": "uptime.log (load average)",
    "httpd_count": "httpd_count", "iostat_csv": "iostat_<dev> (systemStabMon)", "iostat": "iostat -x",
    "top_blocks": "top10cpu / top10mem", "top": "top", "ps": "ps", "disk_usage": "diskUsage (df -k -i)",
    "ifconfig": "ifconfig", "ip_link": "ip -s link / ip addr", "netstat": "netstat", "ss": "ss", "free": "free",
    "df": "df", "mount": "mount (device / filesystem type)", "meminfo": "/proc/meminfo", "lscpu": "lscpu", "cpuinfo": "/proc/cpuinfo", "uptime": "uptime",
    "pipeline_csv": "pipelinePerformance CSV",
}

# directories that, when they exist in the bundle, are reported in the diagnostics panel ("where we looked")
CANDIDATE_LOCATIONS = [
    ("/var/log/sa", r"(^|/)var/log/sa/"), ("/store/tmp", r"(^|/)store/tmp/"), ("/store/configservices", r"(^|/)store/configservices/"),
    ("/performance", r"(^|/)performance/"), ("/sysstat", r"(^|/)sysstat/"), ("systemStabMon", r"(^|/)systemStabMon/"),
    ("PERFDATA_LOGS", r"(^|/)PERFDATA_LOGS/"), ("pipelinePerformanceCsvFiles", r"(^|/)pipelinePerformanceCsvFiles/"),
    ("hostcontext", r"hostcontext"),
]
_PERF_DIR = re.compile(r"(^|/)(var/log/sa|sysstat|performance|perf_?data|PERFDATA_LOGS|systemStabMon|store/tmp|pipelinePerformanceCsvFiles|opt/qradar/support)(/|$)", re.I)
# a path component that marks "this subtree belongs to one host" - everything before it is the host's bundle prefix
_PERF_ROOT_MARK = re.compile(r"(^|/)(PERFDATA_LOGS|var/log/systemStabMon|var/log/sa|sysstat|performance|perf_?data|pipelinePerformanceCsvFiles|opt/qradar/support)(/|$)", re.I)

_NAME_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("top_blocks", re.compile(r"^top10(cpu|mem)(\.log)?$")),
    ("disk_usage", re.compile(r"^diskusage(\.log)?$")),
    ("dstat", re.compile(r"^dstat([._-].*)?$")),
    ("vmstat_csv", re.compile(r"^systemstats(\.log)?$")),
    ("uptime_csv", re.compile(r"^uptime\.log$")),
    ("httpd_count", re.compile(r"^httpd_count([._-].*)?$")),
    ("iostat", re.compile(r"^iostat([._-].*)?$")),
    ("mpstat", re.compile(r"^mpstat([._-].*)?$")),
    ("pidstat", re.compile(r"^pidstat([._-].*)?$")),
    ("vmstat", re.compile(r"^vmstat([._-].*)?$")),
    ("sar", re.compile(r"^(sar|sa)\d*([._-].*)?$|^sysstat([._-].*)?$")),
    ("top", re.compile(r"^top([._-](b|out|txt|output|snapshot).*|\.\w+)?$")),
    ("ps", re.compile(r"^ps([._-](aux|ef|output|txt|elf).*|\.\w+)?$")),
    ("free", re.compile(r"^free([._-].*)?$")),
    ("df", re.compile(r"^df([._-].*)?$")),
    ("mount", re.compile(r"^mounts?([._-].*)?$")),
    ("meminfo", re.compile(r"^meminfo$")),
    ("lscpu", re.compile(r"^lscpu([._-].*)?$")),
    ("cpuinfo", re.compile(r"^cpuinfo$")),
    ("uptime", re.compile(r"^uptime([._-].*)?$")),
    ("ifconfig", re.compile(r"^ifconfig([._-].*)?$")),
    ("ip_link", re.compile(r"^ip[_-]?(addr|a|link|s|stats?)?(\.\w+)?$|^ip[_-]addr")),
    ("netstat", re.compile(r"^netstat([._-].*)?$")),
    ("ss", re.compile(r"^ss([._-].*)?$")),
    ("pipeline_csv", re.compile(r"^pipeline_performance_.*\.csv$")),
]
_SKIP_EXT = re.compile(r"\.(conf|cfg|xml|json|ya?ml|properties|py|sh|jar|rpm|html?|png|jpe?g)$", re.I)

# content signatures used to confirm / reclassify a candidate
_SIG = {
    "sar": re.compile(r"%idle|kbmemfree|kbmemused|ldavg-1|\bawait\b.*%util|rxpck/s|%user\s+%nice|%usr\s+%nice|proc/s|cswch/s"),
    "dstat": re.compile(r"^\d{1,2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2}[^,]*,[\d.]+,[\d.]+,", re.M),
    "vmstat_csv": re.compile(r"^Date,r,b,swpd", re.M),
    "uptime_csv": re.compile(r"^Date,1 min", re.M),
    "iostat_csv": re.compile(r"^Date,Device,", re.M),
    "iostat": re.compile(r"^Device[: ].*(r/s|tps)", re.M),
    "vmstat": re.compile(r"^\s*r\s+b\s+swpd", re.M),
    "top": re.compile(r"^\s*(UNIT\s+)?PID\s+USER\b", re.M),
    "ps": re.compile(r"^\s*USER\s+PID\s+%CPU", re.M),
    "free": re.compile(r"^\s*Mem:", re.M),
    "df": re.compile(r"^\s*Filesystem\s", re.M | re.I),
    "mount": re.compile(r"^\S+ on \S.*? type \S+|^\S+ /\S* \S+ \S+ \d+ \d+\s*$", re.M),
    "ifconfig": re.compile(r"flags=\d+<|Link encap", re.M),
    "ip_link": re.compile(r"^\d+:\s+\S+:\s+<.*>\s+mtu", re.M),
    "netstat": re.compile(r"^Iface\s+MTU|^Active Internet connections", re.M),
    "ss": re.compile(r"^Total:\s+\d+|^(State|Netid)\s+Recv-Q", re.M),
    "mpstat": re.compile(r"%usr\s+%nice\s+%sys\s+%iowait", re.M),
    "pidstat": re.compile(r"\bPID\b.*%CPU.*\bCommand\b", re.M),
}


@dataclass(frozen=True)
class PerfSource:
    path: str
    kind: str
    host_root: str          # bundle prefix that owns the file ('' = bundle root)
    binary: bool = False    # e.g. binary sa files that need `sadf`


def _norm_name(path: str) -> str:
    b = posixpath.basename(path).lower()
    b = re.sub(r"\.dup\d+", "", b)
    b = re.sub(r"\.gz$", "", b)
    return b


def _sniff(root: Path, rel: str, n: int = 6000) -> tuple[str, bool]:
    import gzip

    p = root / rel
    try:
        with (gzip.open(p, "rb") if p.suffix == ".gz" else open(p, "rb")) as fh:
            head = fh.read(n)
    except OSError:
        return "", False
    return head.decode("utf-8", errors="replace"), b"\x00" in head[:2000]


def host_root_of(path: str) -> str:
    """Bundle prefix of ``path``: the part before the PERFDATA_LOGS / var/log/sa / sysstat ... component, else the directory."""
    m = _PERF_ROOT_MARK.search(path)
    if m:
        return path[:m.start()].strip("/")
    return ""


def classify_source(root: Path, path: str) -> PerfSource | None:
    base = _norm_name(path)
    if _SKIP_EXT.search(base) and not base.endswith(".csv"):
        return None
    in_perf_dir = bool(_PERF_DIR.search(path))
    kind = next((k for k, rx in _NAME_RULES if rx.match(base)), None)
    if kind is None:
        if not in_perf_dir:
            return None
        head, binary = _sniff(root, path)
        if binary:
            return PerfSource(path, "sar", host_root_of(path), True) if re.match(r"^sa\d+$", base) else None
        kind = next((k for k in ("dstat", "vmstat_csv", "uptime_csv", "iostat_csv", "sar", "mpstat", "top", "ps", "iostat", "vmstat")
                     if _SIG[k].search(head)), None)
        return PerfSource(path, kind, host_root_of(path)) if kind else None
    if kind == "pipeline_csv":
        return PerfSource(path, kind, host_root_of(path))
    head, binary = _sniff(root, path)
    if binary:                                      # binary sysstat file (needs `sadf -d`): found but cannot be parsed as text
        return PerfSource(path, "sar", host_root_of(path), True) if kind == "sar" else None
    if not head.strip():
        return PerfSource(path, kind, host_root_of(path)) if in_perf_dir else None
    if kind == "iostat":
        kind = "iostat_csv" if _SIG["iostat_csv"].search(head) else "iostat"
    if kind == "ip_link" and not _SIG["ip_link"].search(head) and "inet " not in head:
        return None
    # name matched but the content must also look right (guards `top`, `ps`, `ss`, `df` ... names reused by other tools)
    check = {"sar": "sar", "dstat": "dstat", "vmstat_csv": "vmstat_csv", "uptime_csv": "uptime_csv", "iostat": "iostat", "vmstat": "vmstat",
             "top": "top", "ps": "ps", "free": "free", "df": "df", "mount": "mount", "ifconfig": "ifconfig", "netstat": "netstat", "ss": "ss",
             "mpstat": "mpstat", "pidstat": "pidstat"}.get(kind)
    if check and not _SIG[check].search(head):
        if kind == "uptime_csv":
            kind = "uptime"
        elif kind == "sar" and _SIG["mpstat"].search(head):
            kind = "mpstat"
        elif kind == "uptime":
            pass
        elif kind in ("sar", "top", "ps", "ss", "df", "free") and in_perf_dir is False:
            return None
        elif kind in ("top", "ps", "ss", "df", "mount", "free", "ifconfig", "netstat", "iostat", "vmstat", "pidstat", "mpstat"):
            return None
    if kind == "top" and "top - " not in head and "UNIT" not in head and not _SIG["top"].search(head):
        return None
    return PerfSource(path, kind, host_root_of(path))


def discover(root: Path, paths: list[str]) -> list[PerfSource]:
    """Recursively classify every extracted file; returns only performance sources."""
    out: list[PerfSource] = []
    for p in paths:
        s = classify_source(root, p)
        if s:
            out.append(s)
    return out


def candidate_locations(paths: list[str]) -> list[dict[str, Any]]:
    out = []
    for label, rx in CANDIDATE_LOCATIONS:
        c = re.compile(rx, re.I)
        n = sum(1 for p in paths if c.search(p))
        out.append({"location": label, "files": n, "present": n > 0})
    return out


class Inventory:
    """Source x host record counters: files found, records found / parsed / rejected."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: {"files": 0, "parsed_files": 0, "found": 0, "parsed": 0, "rejected": 0})
        self.errors: list[str] = []

    def file(self, host: str, kind: str, stat: dict[str, int] | None, ok: bool = True) -> None:
        r = self._rows[(host, kind)]
        r["files"] += 1
        if ok:
            r["parsed_files"] += 1
        if stat:
            for k in ("found", "parsed", "rejected"):
                r[k] += int(stat.get(k, 0))

    def unparsed(self, host: str, kind: str, reason: str) -> None:
        r = self._rows[(host, kind)]
        r["files"] += 1
        self.errors.append(f"{kind}: {reason}")

    def rows(self) -> list[dict[str, Any]]:
        return [{"host": h, "kind": k, "source": KIND_LABEL.get(k, k), **v} for (h, k), v in sorted(self._rows.items())]

    def parsed_files(self, kinds: tuple[str, ...]) -> int:
        return sum(v["parsed_files"] for (_, k), v in self._rows.items() if k in kinds)

    def total(self, kinds: tuple[str, ...] | None = None, key: str = "parsed") -> int:
        return sum(v[key] for (_, k), v in self._rows.items() if kinds is None or k in kinds)
