"""Per-host log evidence: qradar.log / qradar.error, systemd journal dumps, /var/log/messages, qradar-ha.log and the pipeline CSVs.

Every file is attributed to the host tree (``root``) it was collected from, so an Event Processor's errors are never mixed with the
Console's.  Nothing is inferred here - only counted, dated and quoted; interpretation lives in :mod:`app.analysis.hosts`.

``qradar.error`` is a subset of ``qradar.log``; events present in both are counted once.
"""
from __future__ import annotations

import gzip
import hashlib
import posixpath
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.parsers import envinfo

MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
SERVICES = ("hostcontext", "ecs-ec", "ecs-ep", "tomcat", "postgres", "hostservices", "accumulator", "ariel_proxy_server")
_SVC_ALIAS = {"hostcontext": "hostcontext", "ecs-ec": "ecs-ec", "ecs-ec-ingress": "ecs-ec", "ecs-ep": "ecs-ep", "tomcat": "tomcat", "postgres": "postgres",
              "postgresql": "postgres", "postgresql-qrd": "postgres", "hostservices": "hostservices", "accumulator": "accumulator",
              "ariel_proxy": "ariel_proxy_server", "ariel_proxy_server": "ariel_proxy_server"}

CATEGORY_LABEL = {
    "ingestion": "Event Collection / Processing Errors", "backlog": "EPS Backlog / Dropped Events", "connectivity": "Service Connectivity Errors", "hostcontext": "Hostcontext Errors", "deployment": "Deployment Errors", "token": "Token Errors", "hostservices": "Host Service Errors",
    "tomcat": "Tomcat Errors", "postgresql": "PostgreSQL Errors", "replication": "Replication Errors", "synchronization": "Synchronization Errors",
    "tunnel": "Tunnel Errors", "oom": "Out-of-Memory Events", "disk": "Disk / Filesystem Errors", "other": "Other Errors",
}
# first match wins, most specific first
_CATS: list[tuple[str, re.Pattern[str]]] = [(c, re.compile(p, re.I)) for c, p in (
    ("oom", r"out of memory|oom-killer|outofmemoryerror|killed process \d+"),
    ("token", r"token.{0,60}(invalid|expired|fail|denied|unauthori|reject|mismatch|not valid)|(invalid|expired|failed|unauthori[sz]ed).{0,40}token|authentication token"),
    ("tunnel", r"tunnel|autossh|ssh.{0,40}(refused|timed out|closed|reset)"),
    ("replication", r"replicat"),
    ("connectivity", r"connection (refused|reset)|can'?t communicate|unable to connect|connectexception|no route to host|connect timed out|broken pipe"),
    ("synchronization", r"out of sync|synchroni[sz]|sync (fail|error)"),
    ("deployment", r"deploy(ment)?\b.{0,60}(fail|error|invalid|incomplete|roll ?back|timed? ?out)|(fail|error).{0,60}\bdeploy|deployment manager"),
    ("hostservices", r"hostservices"),
    ("postgresql", r"postgres|psqlexception|org\.postgresql|could not connect to server|deadlock detected"),
    ("disk", r"no space left|disk full|read-only file system|i/o error"),
    ("backlog", r"backlog|spillover|dropp(ed|ing) (event|flow)|throttl|queue (is )?full|events? (were )?dropped|license.{0,20}exceed"),
)]
_COMP_CAT = {"hostcontext": "hostcontext", "tomcat": "tomcat", "postgres": "postgresql", "hostservices": "hostservices", "ecs-ec": "ingestion", "ecs-ep": "ingestion"}

_LINE = re.compile(r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<time>\d\d:\d\d:\d\d)\s+(?P<src>\S+)\s+(?P<rest>.*)$")
_LEVEL = re.compile(r"\[(INFO|WARN|WARNING|ERROR|FATAL)\]")
_COMP = re.compile(r"^\[(?P<c>[A-Za-z0-9_.\-]+)\]|^(?P<p>[A-Za-z][A-Za-z0-9_.\-]*)\[\d+\]:")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_LEAD = re.compile(r"^(\[NOT:\d+\])?(\[[^\]]*\]\s*){0,3}")
_QLOG = re.compile(r"^qradar\.(log|error)([.\-]\d+)?(\.gz)?$")
_JOURNAL = re.compile(r"(^|/)journalctlDump/(?P<unit>[^/]+)\.service\.log$")
_PIPE = re.compile(r"(^|/)pipelinePerformanceCsvFiles/pipeline_performance_(?P<k>ecs_ep|ecs_ec|ecs_ec_ingress|events_giveback)\.csv$")
_SYSD = re.compile(r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<time>\d\d:\d\d:\d\d)\s+\S+\s+systemd\[1\]:\s+(?P<msg>.*)$")
_OS = (("oom", re.compile(r"Out of memory|oom-kill|Killed process \d+", re.I)), ("segfault", re.compile(r"segfault", re.I)),
       ("io_error", re.compile(r"I/O error|Buffer I/O", re.I)), ("fs_error", re.compile(r"EXT4-fs error|XFS \(.*\).*(error|corrupt)", re.I)),
       ("hung_task", re.compile(r"blocked for more than \d+ seconds", re.I)))
_HA = re.compile(r"split.?brain|out of sync|standalone|inconsistent|disconnect|failover|fail(ed|ure)|not (in )?sync", re.I)
_HA_NOISE = re.compile(r"not configured|no ha|ha is not|0 failures", re.I)
_ACT = re.compile(r"\[(hostcontext|ecs-ep|ecs-ec-ingress|ecs-ec|tomcat|ariel_proxy|accumulator|hostservices)[.\]]")
_PIDSVC = re.compile(r"\s([a-z][a-z0-9_\-]+)\[(\d{2,8})\]: ")
_ANCHOR = re.compile(r"(^|/)(var/log|journalctlDump|pipelinePerformanceCsvFiles)/")
_SCAN_CAP = 400 * 1024 * 1024


def service_of(name: str | None) -> str | None:
    if not name:
        return None
    return _SVC_ALIAS.get(name.split(".")[0])


def _open(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def _lines(path: Path) -> Iterator[str]:
    try:
        size = path.stat().st_size
    except OSError:
        return
    read = 0
    try:
        with _open(path) as fh:
            for line in fh:
                read += len(line)
                if read > _SCAN_CAP:
                    return
                yield line
    except (OSError, EOFError):
        return


class Clock:
    """Syslog timestamps carry no year: the bundle's collection date supplies it (rolling back across a new year)."""

    def __init__(self, ref: datetime | None) -> None:
        self.ref = (ref or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(tzinfo=None)

    def at(self, mon: str, day: str, hms: str) -> datetime | None:
        m = MONTHS.get(mon)
        if not m:
            return None
        h, mi, s = (int(x) for x in hms.split(":"))
        for year in (self.ref.year, self.ref.year - 1):
            try:
                dt = datetime(year, m, int(day), h, mi, s)
            except ValueError:
                continue
            if dt <= self.ref + timedelta(days=2):
                return dt
        return None


def _split_ts(ts: str) -> tuple[str, str, str]:
    p = ts.split()
    return p[0], p[1], p[2]


def iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=timezone.utc).isoformat() if dt else None


def _norm_msg(msg: str) -> str:
    msg = _UUID.sub("<id>", msg)
    msg = re.sub(r"\b\d+(\.\d+)*\b", "N", msg)
    return re.sub(r"\s+", " ", msg).strip()[:200]


def _categorise(comp_service: str | None, msg: str) -> str:
    for cat, rx in _CATS:
        if rx.search(msg):
            return cat
    return _COMP_CAT.get(comp_service or "", "other")


class HostLogAcc:
    """Accumulates one host's qradar.log / qradar.error evidence."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.levels: Counter[str] = Counter()
        self.cats: dict[str, dict[str, Any]] = {}
        self.components: dict[str, Counter[str]] = defaultdict(Counter)
        self.starts: dict[str, list[datetime]] = defaultdict(list)
        self.seen: set[int] = set()
        self.first: datetime | None = None
        self.last: datetime | None = None
        self.eps_log: list[float] = []
        self.eps_peak_log = 0.0
        self.lines = 0
        self.active: dict[str, dict[str, Any]] = {}        # service -> {"lines", "last_ts"}  (any log level: proves the service was running)
        self.pids: dict[str, set[str]] = defaultdict(set)  # service -> distinct process ids seen in syslog-prefixed lines
        self.catalina_starts: list[str] = []

    def feed(self, path: Path, is_error_file: bool) -> None:
        for line in _lines(path):
            self.lines += 1
            if line[:3] not in MONTHS:
                continue
            a = None if is_error_file else _ACT.search(line, 15, 150)
            if a:
                svc_a = service_of(a.group(1))
                if svc_a:
                    e = self.active.setdefault(svc_a, {"lines": 0, "last_ts": None})
                    e["lines"] += 1
                    e["last_ts"] = line[:15]
            elif not is_error_file:
                pm = _PIDSVC.search(line, 15, 120)
                if pm:
                    svc_p = service_of(pm.group(1))
                    if svc_p:
                        self.pids[svc_p].add(pm.group(2))
                        e = self.active.setdefault(svc_p, {"lines": 0, "last_ts": None})
                        e["lines"] += 1
                        e["last_ts"] = line[:15]
                        if "Server startup in [" in line:
                            self.catalina_starts.append(line[:15])
            quick_start = "Initializing with URL" in line
            quick_eps = "EPMonitor" in line and "Incoming Event Rate (60s:" in line
            lvl = _LEVEL.search(line)
            if not (lvl or quick_start or quick_eps or is_error_file):
                continue
            m = _LINE.match(line)
            if not m:
                continue
            rest = m["rest"]
            cm = _COMP.match(rest)
            if not cm:                                          # "::ffff:127.0.0.1 [comp] ..." - the address is part of rest
                cm = _COMP.search(rest[:80])
            comp = (cm["c"] or cm["p"]) if cm else None
            svc = service_of(comp)
            if quick_start and svc and not is_error_file:
                dt = self.clock.at(m["mon"], m["day"], m["time"])
                if dt:
                    self.starts[svc].append(dt)
                continue
            if quick_eps:
                em = re.search(r"\(60s:\s*([\d.]+)\s*eps\).*?Max Seen\s*([\d.]+)\s*eps", rest)
                if em:
                    self.eps_log.append(float(em[1]))
                    self.eps_peak_log = max(self.eps_peak_log, float(em[2]))
                continue
            lvl = _LEVEL.search(rest)
            level = (lvl[1] if lvl else None)
            body = rest[lvl.end():] if lvl else rest
            body = _LEAD.sub("", body.strip(), count=1).strip()
            if body.startswith(("at ", "... ", "Caused by")) or not body:
                continue
            if level is None:                                   # qradar.error line without an explicit level: an error only if it reads like one
                if not re.search(r"fail|error|exception|refused|denied|timed out|unable|cannot|could not", body, re.I):
                    continue
                level = "ERROR"
            level = "WARN" if level == "WARNING" else level
            if level not in ("WARN", "ERROR", "FATAL"):
                continue
            key = hash((m["mon"], m["day"], m["time"], rest[:160]))
            if key in self.seen:
                continue
            self.seen.add(key)
            dt = self.clock.at(m["mon"], m["day"], m["time"])
            if dt:
                self.first = dt if not self.first or dt < self.first else self.first
                self.last = dt if not self.last or dt > self.last else self.last
            self.levels[level] += 1
            if comp:
                self.components[comp.split(".")[0]][level] += 1
            cat = _categorise(svc, body)
            c = self.cats.setdefault(cat, {"count": 0, "errors": 0, "warnings": 0, "first": None, "last": None, "days": Counter(), "msgs": {}})
            c["count"] += 1
            c["errors" if level != "WARN" else "warnings"] += 1
            if dt:
                c["first"] = dt if not c["first"] or dt < c["first"] else c["first"]
                c["last"] = dt if not c["last"] or dt > c["last"] else c["last"]
                c["days"][dt.date().isoformat()] += 1
            nm = _norm_msg(body)
            e = c["msgs"].get(nm)
            if e is None:
                if len(c["msgs"]) < 40:
                    c["msgs"][nm] = {"message": body[:240], "count": 1, "component": comp.split(".")[0] if comp else None, "level": level}
            else:
                e["count"] += 1

    def result(self) -> dict[str, Any]:
        cats = {}
        for cat, c in self.cats.items():
            top = sorted(c["msgs"].values(), key=lambda x: -x["count"])[:3]
            peak = c["days"].most_common(1)
            cats[cat] = {"label": CATEGORY_LABEL[cat], "count": c["count"], "errors": c["errors"], "warnings": c["warnings"], "first": iso(c["first"]), "last": iso(c["last"]),
                         "peak_day": ({"date": peak[0][0], "count": peak[0][1]} if peak else None), "samples": top}
        starts = {}
        for svc, times in self.starts.items():
            times = sorted(times)
            merged: list[datetime] = []
            for t in times:                                      # one process start may print several initialisation lines
                if not merged or (t - merged[-1]).total_seconds() > 120:
                    merged.append(t)
            starts[svc] = [iso(t) for t in merged]
        comps = {c: dict(v) for c, v in sorted(self.components.items(), key=lambda kv: -sum(kv[1].values()))[:12]}
        services: dict[str, Any] = {}
        for svc in set(self.active) | set(self.pids) | set(starts):
            act = self.active.get(svc) or {}
            ts = act.get("last_ts")
            m = _LINE.match(ts + " x y") if ts else None
            services[svc] = {"lines": act.get("lines", 0), "last_seen": iso(self.clock.at(m["mon"], m["day"], m["time"])) if m else None,
                             "pids": len(self.pids.get(svc, ())), "initialised": starts.get(svc, []),
                             "server_starts": [iso(self.clock.at(*(_split_ts(t)))) for t in self.catalina_starts] if svc == "tomcat" else []}
        eps = None
        if self.eps_log:
            eps = {"average": sum(self.eps_log) / len(self.eps_log), "peak": max(self.eps_peak_log, max(self.eps_log)), "current": self.eps_log[-1],
                   "samples": len(self.eps_log), "source": "qradar.log EPMonitor (60s rate)"}
        return {"levels": dict(self.levels), "categories": cats, "components": comps, "starts": starts, "services": services, "eps_log": eps,
                "window": {"start": iso(self.first), "end": iso(self.last)}, "lines": self.lines}


# ------------------------------------------------------------------------------------------------ journal / messages / HA
def scan_journal(path: Path, unit: str, clock: Clock) -> dict[str, Any]:
    out: dict[str, Any] = {"unit": unit, "starts": 0, "stops": 0, "failures": 0, "restart_counter": 0, "first_failure": None, "last_failure": None,
                           "last_state": None, "reasons": Counter(), "last_event": None, "entries": 0}
    first = last = None
    for line in _lines(path):
        if line[:3] in MONTHS:
            out["entries"] += 1
            lm = _LINE.match(line)
            if lm:
                out["last_entry"] = clock.at(lm["mon"], lm["day"], lm["time"]) or out.get("last_entry")
        m = _SYSD.match(line)
        if not m:
            continue
        msg = m["msg"]
        low = msg.lower()
        ev = None
        if low.startswith("started "):
            out["starts"] += 1
            out["last_state"], ev = "active", "started"
        elif low.startswith(("stopped ", "stopping ")) and low.startswith("stopped "):
            out["stops"] += 1
            out["last_state"], ev = "stopped", "stopped"
        elif "failed to start" in low or "failed with result" in low or "entered failed state" in low or "main process exited" in low and "status=0" not in low and "status=143" not in low:
            out["failures"] += 1
            out["last_state"], ev = "failed", "failed"
            r = re.search(r"(Failed to load environment files:[^,]*|Failed to run '[^']*' task:[^,]*|Main process exited[^,]*, status=[^ ]*|Failed with result '[^']*')", msg)
            if r:
                out["reasons"][r[1][:140]] += 1
        rc = re.search(r"restart counter is at (\d+)", msg)
        if rc:
            out["restart_counter"] = max(out["restart_counter"], int(rc[1]))
        if ev:
            dt = clock.at(m["mon"], m["day"], m["time"])
            if dt:
                out["last_event"] = dt
                if ev == "failed":
                    first = dt if not first or dt < first else first
                    last = dt if not last or dt > last else last
    out["first_failure"], out["last_failure"] = iso(first), iso(last)
    out["last_event"] = iso(out["last_event"])
    out["last_entry"] = iso(out.get("last_entry"))
    out["reasons"] = [{"reason": k, "count": v} for k, v in out["reasons"].most_common(3)]
    return out


def scan_messages(path: Path, clock: Clock) -> dict[str, Any]:
    out: dict[str, dict[str, Any]] = {}
    for line in _lines(path):
        if line[:3] not in MONTHS:
            continue
        for kind, rx in _OS:
            if rx.search(line):
                m = _LINE.match(line)
                dt = clock.at(m["mon"], m["day"], m["time"]) if m else None
                e = out.setdefault(kind, {"count": 0, "first": None, "last": None, "example": line.strip()[:240]})
                e["count"] += 1
                if dt:
                    e["first"] = dt if not e["first"] or dt < e["first"] else e["first"]
                    e["last"] = dt if not e["last"] or dt > e["last"] else e["last"]
                break
    for e in out.values():
        e["first"], e["last"] = iso(e["first"]), iso(e["last"])
    return out


def scan_ha(path: Path) -> dict[str, Any]:
    hits = []
    n = 0
    for line in _lines(path):
        if _HA.search(line) and not _HA_NOISE.search(line):
            n += 1
            if len(hits) < 8:
                hits.append(line.strip()[:220])
    return {"issues": n, "samples": hits}


def scan_pipeline_csv(path: Path, kind: str) -> dict[str, Any] | None:
    try:
        rows = envinfo.read_pipeline_csv(path.read_text(errors="replace"))
    except OSError:
        return None
    if kind == "ecs_ep":
        s = envinfo.summarise_series(rows, "60sEventRate", ("MaxSeen",))
    elif kind in ("ecs_ec", "ecs_ec_ingress"):
        s = envinfo.summarise_series(rows, "60sRawEventRate", ("60sPeak", "MaxSeen"))
        if s:
            thr = [envinfo._num(r["raw"].get("TotalEcThrottles")) for r in rows]
            thr = [t for t in thr if t is not None]
            s["throttles_total"] = max(thr) if thr else 0.0
            s["throttles_60s_max"] = max([envinfo._num(r["raw"].get("60sEcThrottles")) or 0.0 for r in rows] or [0.0])
    else:
        vals = [envinfo._num(r["raw"].get("EventsDropped")) for r in rows]
        vals = [v for v in vals if v is not None]
        return {"dropped_total": sum(vals), "dropped_max": max(vals) if vals else 0.0, "samples": len(vals)} if vals else None
    if s:
        s["kind"] = kind
    return s


# ------------------------------------------------------------------------------------------------ collection
def collect_host_logs(idx, perf_keys: list[str], resolve_identity, ref: datetime | None) -> dict[str, dict[str, Any]]:
    """``{root: evidence}`` for every host tree that contributed a log, journal or pipeline file.

    ``perf_keys`` are the keys of the performance hosts, so a host's logs and its sar/df data end up under the same key.
    ``resolve_identity(root, files)`` returns ``{hostname, ip, managed_host_id, console}``.
    """
    clock = Clock(ref)
    keys = sorted((k for k in perf_keys if k and k != "console"), key=len, reverse=True)

    def root_of(path: str) -> str:
        """Host tree a file belongs to: the directory that contains var/log, journalctlDump or pipelinePerformanceCsvFiles, matched to the
        performance host key when one covers it, so logs and sar/df data of one host share a key."""
        am = _ANCHOR.search(path)
        anchor = path[:am.start()] if am else posixpath.dirname(path)
        for k in keys:
            if anchor == k or anchor.startswith(k + "/"):
                return k
        return anchor

    files: dict[str, dict[str, Any]] = defaultdict(lambda: {"qlog": [], "messages": [], "journal": [], "ha": [], "pipe": []})
    for f in idx.files:
        p = f["path"]
        base = posixpath.basename(p)
        if _QLOG.match(base):
            files[root_of(p)]["qlog"].append(p)
        elif re.match(r"^messages(-\d+)?$", base):
            files[root_of(p)]["messages"].append(p)
        elif base == "qradar-ha.log":
            files[root_of(p)]["ha"].append(p)
        elif _JOURNAL.search(p):
            files[root_of(p)]["journal"].append(p)
        elif _PIPE.search(p):
            files[root_of(p)]["pipe"].append(p)

    out: dict[str, dict[str, Any]] = {}
    for root, fl in files.items():
        acc = HostLogAcc(clock)
        names = []
        for p in sorted(fl["qlog"], key=lambda x: (0 if posixpath.basename(x).startswith("qradar.log") else 1, x)):
            acc.feed(idx.root / p, posixpath.basename(p).startswith("qradar.error"))
            names.append(posixpath.basename(p))
        rec = acc.result()
        journal = {}
        for p in fl["journal"]:
            unit = _JOURNAL.search(p)["unit"]                    # type: ignore[index]
            journal[unit] = scan_journal(idx.root / p, unit, clock)
        tunnels = [j for u, j in journal.items() if u.startswith(("managed-tunnel@", "tunnel_manager"))]
        failing = [j for j in tunnels if j["failures"]]
        rec["journal"] = {u: j for u, j in journal.items() if not u.startswith("managed-tunnel@")}
        rec["tunnels"] = {"units": len(tunnels), "failing_units": len(failing), "failures": sum(j["failures"] for j in failing),
                          "restart_counter_max": max([j["restart_counter"] for j in tunnels] or [0]),
                          "first_failure": min([j["first_failure"] for j in failing if j["first_failure"]] or [None]),
                          "last_failure": max([j["last_failure"] for j in failing if j["last_failure"]] or [None]),
                          "reasons": (failing[0]["reasons"] if failing else [])} if tunnels else None
        os_ev: dict[str, Any] = {}
        for p in fl["messages"]:
            for k, v in scan_messages(idx.root / p, clock).items():
                cur = os_ev.setdefault(k, {"count": 0, "first": None, "last": None, "example": v["example"]})
                cur["count"] += v["count"]
                cur["first"] = min([x for x in (cur["first"], v["first"]) if x] or [None])
                cur["last"] = max([x for x in (cur["last"], v["last"]) if x] or [None])
        rec["os"] = os_ev
        rec["ha_log"] = scan_ha(idx.root / fl["ha"][0]) if fl["ha"] else None
        pipe: dict[str, Any] = {}
        for p in fl["pipe"]:
            kind = _PIPE.search(p)["k"]                          # type: ignore[index]
            s = scan_pipeline_csv(idx.root / p, kind)
            if s:
                pipe[kind] = s
        rec["pipeline"] = pipe
        ident = resolve_identity(root, [p for k in ("qlog", "messages", "journal", "ha", "pipe") for p in fl[k]])
        rec.update({"key": root or "console", "identity": ident, "files": {"logs": names, "journal_units": len(journal), "messages": len(fl["messages"]),
                                                                           "pipeline_csv": sorted(pipe)}})
        out[root or "console"] = rec
    return out
