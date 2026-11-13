"""Notification Deduplication Service.

A QRadar bundle routinely contains the same condition raised many times ("Disk capacity threshold exceeded" every day,
"Auto Update failed" after every scheduled run ...).  Listing each occurrence is noise, but *title* equality is not
evidence of duplication: the same title on a different host, file system, application or managed host is a different
problem.  This service therefore decides on the **impacted object**:

1. every notification is classified into a category (storage, auto update, application, managed host, DSM,
   log source, SAR, generic);
2. the impacted entities are extracted from the notification and **validated against the bundle** (deployment /
   managed host inventory, ``df`` output per host, installed applications, log sources, auto update history and the
   ``[NOT:nnnnnnnnnn]`` lines in qradar.log);
3. a category specific fingerprint is built from *notification type + impacted object(s) + host*;
4. notifications with an identical fingerprint collapse into one group represented by the most recent occurrence,
   carrying ``occurrence_count`` / ``first_seen`` / ``last_seen``.

Whenever a discriminating entity cannot be established the fingerprint falls back to the normalised message text
(the "error signature"), and when the host is ambiguous in the logs the notification is never merged.  The service
errs on the side of keeping notifications apart.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

DEDUPE_VERSION = 1
VIEWS = ("grouped", "unique", "repeated", "all")
MAX_MEMBERS = 500

_CLOSED = ("closed", "resolved", "dismissed")
SEV_ORDER = ["critical", "high", "medium", "low", "info"]
_RANK = {s: i for i, s in enumerate(SEV_ORDER)}

# --------------------------------------------------------------------------- helpers
_IP_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d]|\.\d)")


def ts_key(ts: Any) -> float:
    if not ts:
        return 0.0
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _clean(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return None if s in ("", "-", "None", "null") else s


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


_SIG_STRIP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), " "),
    (re.compile(r"\b[A-Za-z]{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\b"), " "),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}\b"), " "),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), " "),
    (re.compile(r"\b\d+(?:\.\d+)?\s*%"), "#%"),
    (re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|secs?|seconds?|minutes?|mins?|hours?|intervals?|days?)\b", re.I), "# time"),
]


def error_signature(message: str) -> str:
    """Message text with the volatile parts (timestamps, percentages, durations) removed.  Identifiers are kept so two
    messages only share a signature when they describe the same thing."""
    s = str(message or "")
    for rx, rep in _SIG_STRIP:
        s = rx.sub(rep, s)
    return re.sub(r"[\s\.:;,]+$", "", re.sub(r"\s+", " ", s).strip().lower())


# --------------------------------------------------------------------------- inventory context
def _host_aliases(name: str | None, ip: str | None) -> list[str]:
    out: list[str] = []
    if name:
        n = name.lower()
        out.append(n)
        short = n.split(".")[0]
        if short and short != n and not short.isdigit():
            out.append(short)
    if ip:
        out.append(ip.lower())
    return out


class HostIndex:
    """alias (hostname, short hostname, IP) -> canonical host record ``{id, name, ip}``."""

    def __init__(self) -> None:
        self._by_alias: dict[str, dict[str, Any]] = {}
        self._rx: re.Pattern[str] | None = None

    def add(self, hid: Any = None, name: Any = None, ip: Any = None) -> None:
        name, ip, hid = _clean(name), _clean(ip), _clean(hid)
        if name and _IP_RE.fullmatch(name):
            name, ip = None, ip or name
        aliases = _host_aliases(name, ip)
        if not aliases:
            return
        rec = next((self._by_alias[a] for a in aliases if a in self._by_alias), None)
        if rec is None:
            rec = {"id": None, "name": None, "ip": None}
        rec["id"] = rec["id"] or hid
        rec["name"] = rec["name"] or name
        rec["ip"] = rec["ip"] or ip
        for a in _host_aliases(rec["name"], rec["ip"]):
            self._by_alias.setdefault(a, rec)
        self._rx = None

    def canon(self, token: Any) -> dict[str, Any] | None:
        t = _clean(token)
        if not t:
            return None
        low = t.lower()
        rec = self._by_alias.get(low) or self._by_alias.get(low.split(".")[0])
        if rec:
            return rec
        if _IP_RE.fullmatch(t):
            return {"id": None, "name": None, "ip": t}
        return {"id": None, "name": t, "ip": None}

    def scan(self, text: str) -> list[dict[str, Any]]:
        """Known hosts mentioned in *text* (host names of >= 3 chars, or IPs), in order of appearance."""
        if not self._by_alias:
            return []
        if self._rx is None:
            toks = sorted({a for a in self._by_alias if len(a) >= 3}, key=len, reverse=True)
            self._rx = re.compile(r"(?<![\w.\-])(" + "|".join(re.escape(t) for t in toks) + r")(?![\w\-]|\.\d)", re.I) if toks else None
        if self._rx is None:
            return []
        seen: list[dict[str, Any]] = []
        for m in self._rx.finditer(text):
            rec = self._by_alias.get(m.group(1).lower())
            if rec is not None and not any(rec is s for s in seen):
                seen.append(rec)
        return seen

    def known(self, rec: dict[str, Any]) -> bool:
        """True when *rec* is a host registered from the bundle inventory (not one synthesised from free text)."""
        return self._by_alias.get(self.key_of(rec)) is rec

    @staticmethod
    def key_of(rec: dict[str, Any]) -> str:
        return str(rec.get("name") or rec.get("ip") or "?").lower()

    @staticmethod
    def label_of(rec: dict[str, Any]) -> str:
        return str(rec.get("name") or rec.get("ip") or "?")


@dataclass
class DedupeContext:
    """Bundle-derived knowledge used to validate and resolve the impacted object of a notification."""

    hosts: HostIndex = field(default_factory=HostIndex)
    mounts: dict[str, dict[str, str]] = field(default_factory=dict)          # host key -> {mount: filesystem device}
    fs: dict[str, dict[str, Any]] = field(default_factory=dict)              # host key -> {df, mounts:{mount:{device,fstype,options}}, series, as_of}
    apps: list[dict[str, Any]] = field(default_factory=list)                 # {name, id, hosts:set[str]}
    log_sources: list[dict[str, Any]] = field(default_factory=list)          # {id, name, identifier, type}
    dsm_types: list[str] = field(default_factory=list)
    packages: set[str] = field(default_factory=set)
    log_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def build(cls, *, dep: dict[str, Any] | None = None, managed_hosts: list[dict[str, Any]] | None = None,
              host_perf: dict[str, Any] | None = None, log_sources: list[dict[str, Any]] | None = None,
              applications: list[dict[str, Any]] | None = None, autoupdate: dict[str, Any] | None = None,
              log_evidence: dict[str, Any] | None = None) -> "DedupeContext":
        c = cls()
        for h in (dep or {}).get("hosts", []) or []:
            c.hosts.add(h.get("id"), h.get("hostname"), h.get("ip"))
        for h in managed_hosts or []:
            c.hosts.add(h.get("id"), h.get("hostname"), h.get("ip"))
        for p in (host_perf or {}).values():
            ident = (p or {}).get("identity") or {}
            c.hosts.add(None, ident.get("hostname"), ident.get("ip"))
        for p in (host_perf or {}).values():
            ident = (p or {}).get("identity") or {}
            rec = c.hosts.canon(ident.get("hostname") or ident.get("ip"))
            if not rec:
                continue
            key = HostIndex.key_of(rec)
            m = c.mounts.setdefault(key, {})
            for f in (p or {}).get("df") or []:
                if f.get("mount"):
                    m.setdefault(str(f["mount"]), str(f.get("filesystem") or ""))
            if (p or {}).get("df") or (p or {}).get("mounts"):
                e = c.fs.setdefault(key, {"df": [], "mounts": {}, "series": {}, "as_of": None})
                e["df"] += [dict(f) for f in (p or {}).get("df") or []]
                e["mounts"].update((p or {}).get("mounts") or {})
                e["series"].update((((p or {}).get("metrics") or {}).get("fs_series")) or {})
                e["as_of"] = e["as_of"] or (p or {}).get("df_as_of")
        types: set[str] = set()
        for ls in log_sources or []:
            c.log_sources.append({"id": _clean(ls.get("id")), "name": _clean(ls.get("name")), "identifier": _clean(ls.get("identifier")),
                                  "type": _clean(ls.get("type"))})
            if _clean(ls.get("type")) and ls.get("type") != "Unknown":
                types.add(str(ls["type"]))
        c.dsm_types = sorted(types, key=len, reverse=True)
        for a in applications or []:
            name = _clean(a.get("name"))
            if not name or name == "Unknown App":
                continue
            rec = c.hosts.canon(a.get("host"))
            c.apps.append({"name": name, "id": _clean(a.get("app_id")), "hosts": {HostIndex.key_of(rec)} if rec else set()})
        c.apps.sort(key=lambda a: len(a["name"]), reverse=True)
        for e in (autoupdate or {}).get("history", []) or []:
            if _clean(e.get("type")):
                c.packages.add(str(e["type"]).lower())
        c.log_evidence = log_evidence or {}
        return c

    # ---- lookups (all return None when nothing in the bundle confirms the entity)
    def match_app(self, text: str) -> dict[str, Any] | None:
        low = text.lower()
        for a in self.apps:
            n = a["name"].lower()
            if len(n) >= 3 and n in low and re.search(r"(?<![\w\-])" + re.escape(n) + r"(?![\w\-])", low):
                return a
        return None

    def match_log_source(self, text: str) -> dict[str, Any] | None:
        low = text.lower()
        m = re.search(r"log ?source(?: id)?\s*[#:=]?\s*(\d+)\b", low)
        if m:
            hit = next((s for s in self.log_sources if s["id"] == m.group(1)), None)
            if hit:
                return hit
        for s in sorted(self.log_sources, key=lambda s: len(s["name"] or ""), reverse=True):
            n = (s["name"] or "").lower()
            if len(n) >= 3 and n in low and re.search(r"(?<![\w\-])" + re.escape(n) + r"(?![\w\-])", low):
                return s
        for ip in _IP_RE.findall(text):
            hit = next((s for s in self.log_sources if s["identifier"] == ip), None)
            if hit:
                return hit
        return None

    def match_dsm(self, text: str) -> str | None:
        low = text.lower()
        return next((t for t in self.dsm_types if len(t) >= 3 and t.lower() in low), None)

    def evidence_for(self, n: dict[str, Any]) -> dict[str, Any] | None:
        if not n.get("qradar_code"):
            return None
        return self.log_evidence.get(f"{n['qradar_code']}|{str(n.get('message') or '')[:160]}")


# --------------------------------------------------------------------------- entity extraction
_STORAGE_CODES = {"DISK_CAPACITY", "NOTIF_BACKUP_PARTITION_FULL"}
_SAR_CODES = {"SAR_ALERT", "NOTIF_SAR_THRESHOLD"}
_MANAGED_HOST_CODES = {"DEPLOY_CONNECTIVITY", "NOTIF_REPLICATION_STALE"}
_LOGSOURCE_CODES = {"LOGSOURCE_NO_EVENTS", "NOTIF_LOG_SOURCE_UNKNOWN_IP", "DSM_ERRORS", "PARSING_ERRORS"}
_KNOWN_MOUNTS = ["/var/log/audit", "/var/log", "/var/tmp", "/var", "/storetmp", "/store", "/transient", "/opt", "/home", "/boot", "/tmp",
                 "/recovery", "/media"]
_PATH_RE = re.compile(r"(?<![\w:/.\-])(/(?:[A-Za-z0-9_.\-]+/?)+)")
_ROOT_RE = re.compile(r"(?:^|[\s(\"'])/(?=$|[\s,.:;)\"'])")
_DEV_RE = re.compile(r"(/dev/[A-Za-z0-9_./\-]+)")
_PKG_RE = re.compile(r"\b([A-Za-z][\w.+\-]*\.(?:rpm|zip|tgz|tar\.gz|pkg|bin))\b")
_VER_KW_RE = re.compile(r"\bversion\s*[:=]?\s*v?(\d+(?:\.\d+)+[\w.\-]*)", re.I)
_VER_RE = re.compile(r"(?<![\w.])v?(\d+\.\d+(?:\.\d+){0,3}(?:-\d+)?)(?![\w.]*\d\.\d)")
_APP_NAME_RES = [
    re.compile(r"\bapp(?:lication)?\s+['\"]?([A-Za-z0-9][\w.\-]*(?: [A-Za-z0-9][\w.\-]*){0,3}?)['\"]?\s+(?:container|has|have|failed|is|was|were|restarted|crashed|stopped|cannot|could|status)\b", re.I),
    re.compile(r"\b(?:app|application)\s*[:=]\s*['\"]?([A-Za-z0-9][\w.\-]*)", re.I),
    re.compile(r"\bprocess\s+['\"]?([A-Za-z0-9][\w.\-]*)", re.I),
]
_APP_ID_RE = re.compile(r"\bapp(?:lication)?[ _-]?id\s*[:=#]?\s*(\d+)", re.I)
_SAR_DEVICE_RE = re.compile(r"\b(sd[a-z]+\d*|vd[a-z]+\d*|xvd[a-z]+\d*|nvme\d+n\d+(?:p\d+)?|dm-\d+|md\d+|eth\d+|ens\w+|eno\d+|bond\d+)\b", re.I)
_SAR_METRICS: list[tuple[str, re.Pattern[str]]] = [
    ("disk_await", re.compile(r"\b(?:r_|w_)?await\b|disk\s+(?:i/?o\s+)?(?:wait|latency)|\bavgqu-sz\b", re.I)),
    ("cpu_iowait", re.compile(r"%?iowait|cpu\s+i/?o\s*wait|i/?o\s*wait", re.I)),
    ("disk_util", re.compile(r"%util|disk\s+util", re.I)),
    ("swap", re.compile(r"\bswap", re.I)),
    ("memory", re.compile(r"\bmemory\b|%memused|kbmemfree", re.I)),
    ("load", re.compile(r"load\s+average|system\s+load|ldavg|\bload\b", re.I)),
    ("cpu", re.compile(r"\bcpu\b|%user|%system", re.I)),
    ("network", re.compile(r"\brx(?:kb|pck)|\btx(?:kb|pck)|network|packets", re.I)),
]
_LS_PROTO_RE = re.compile(r"\b(syslog|tls syslog|jdbc|snmp|wincollect|sftp|ftp|opsec|leef|rest api|aws|azure|office ?365)\b", re.I)


def _classify(n: dict[str, Any], msg: str) -> str:
    code = n.get("kb_code") or ""
    low = msg.lower()
    if code in _SAR_CODES or re.search(r"\bsar\b|sentinel|exceeded the configured threshold", low):
        return "sar"
    if code in _STORAGE_CODES or (_PATH_RE.search(msg) and re.search(r"\bdisk\b|file ?system|partition|\bspace\b|capacity|\bfull\b|usage", low)):
        return "storage"
    if code.startswith(("AUTOUPDATE", "NOTIF_AUTOUPDATE")) or re.search(r"auto[ -]?update", low):
        return "autoupdate"
    if code.startswith(("APP_", "NOTIF_APP_")) or n.get("domain") == "Application":
        return "application"
    if code in _MANAGED_HOST_CODES or "managed host" in low:
        return "managed_host"
    if code in _LOGSOURCE_CODES or n.get("domain") in ("DSM", "Parsing", "WinCollect"):
        return "logsource"
    return "generic"


def _resolve_hosts(n: dict[str, Any], msg: str, ctx: DedupeContext, fallback: set[str] | None = None) -> tuple[list[dict[str, Any]], str, bool]:
    """Impacted host(s): hosts named in the message (validated against the inventory) > host fields on the notification
    > host the qradar.log line was written for > hosts of the matched application.  Returns (hosts, source, ambiguous)."""
    named = ctx.hosts.scan(msg)
    if named:
        return named, "message", False
    recs: list[dict[str, Any]] = []
    for tok in [n.get("host")] + list(n.get("hosts") or []) + [n.get("host_ip")]:
        rec = ctx.hosts.canon(tok)
        if rec and not any(HostIndex.key_of(rec) == HostIndex.key_of(r) for r in recs):
            recs.append(rec)
    if recs:
        return recs, "field", False
    ev = ctx.evidence_for(n)
    if ev:
        ips = [h for h in ev.get("hosts", []) if _clean(h)]
        if len(ips) == 1:
            return [ctx.hosts.canon(ips[0])], "log", False
        if len(ips) > 1:
            return [], "log", True        # identical text logged for several hosts: cannot attribute this record to one of them
    if fallback:
        return [r for r in (ctx.hosts.canon(k) for k in sorted(fallback)) if r], "inventory", False
    return [], "none", False


def _mounts_in(msg: str, host_keys: list[str], ctx: DedupeContext) -> tuple[list[str], str | None, bool]:
    """(mount points, filesystem device, verified-against-df)."""
    known: dict[str, str] = {}
    for k in host_keys:
        known.update(ctx.mounts.get(k, {}))
    paths = [p.rstrip("/") or "/" for p in _PATH_RE.findall(msg) if not p.startswith("/dev/")]
    mounts: list[str] = []
    verified = False
    for p in paths:
        cand = sorted((m for m in known if m != "/" and (p == m or p.startswith(m.rstrip("/") + "/"))), key=len, reverse=True)
        if cand:
            mount, verified = cand[0], True
        elif known and "/" in known:
            mount, verified = "/", True
        else:
            mount = next((m for m in _KNOWN_MOUNTS if p == m or p.startswith(m + "/")), "/" + p.strip("/").split("/")[0])
        if mount not in mounts:
            mounts.append(mount)
    if not mounts and _ROOT_RE.search(msg):
        mounts, verified = ["/"], "/" in known
    dm = _DEV_RE.search(msg)
    dev = dm.group(1).rstrip(".,;:)") if dm else None
    if dev and not mounts:
        mounts = sorted([m for m, d in known.items() if d == dev])
        verified = bool(mounts)
    return sorted(mounts), dev, verified


def _first_version(msg: str) -> str | None:
    m = _VER_KW_RE.search(msg)
    if m:
        return m.group(1)
    ips = set(_IP_RE.findall(msg))
    for m in _VER_RE.finditer(msg):
        if m.group(1) not in ips and not any(m.group(1) in ip for ip in ips):
            return m.group(1)
    return None


@dataclass
class Fingerprint:
    kind: str
    ntype: str
    parts: dict[str, str]
    affected: dict[str, str]
    unresolved: list[str]
    key: str
    digest: str
    host_source: str
    verified: bool
    basis: str


def fingerprint(n: dict[str, Any], ctx: DedupeContext) -> Fingerprint:
    msg = str(n.get("message") or n.get("title") or "")
    kind = _classify(n, msg)
    ntype = n.get("kb_code") or (f"qr:{n['qradar_code']}" if n.get("qradar_code") else "unmatched")
    parts: dict[str, str] = {}
    affected: dict[str, str] = {}
    unresolved: list[str] = []
    verified = False

    app = ctx.match_app(msg) if kind == "application" else None
    hosts, host_src, ambiguous = _resolve_hosts(n, msg, ctx, app["hosts"] if app else None)
    keys = sorted({HostIndex.key_of(h) for h in hosts})
    parts["host"] = ",".join(keys) or "?"
    if hosts:
        affected["host"] = ", ".join(HostIndex.label_of(h) for h in hosts)
        verified = all(ctx.hosts.known(h) for h in hosts)
    else:
        unresolved.append("host")

    if kind == "storage":
        mounts, dev, mv = _mounts_in(msg, keys, ctx)
        parts["mount"], parts["filesystem"] = ",".join(mounts), (dev or "")
        if mounts:
            affected["filesystem"] = ", ".join(mounts)
        if dev:
            affected["device"] = dev
        if not mounts and not dev:
            unresolved.append("mount")
        verified = verified and mv if mounts else verified
    elif kind == "autoupdate":
        pm = _PKG_RE.search(msg)
        pkg = pm.group(1) if pm else next((p for p in sorted(ctx.packages, key=len, reverse=True) if len(p) >= 4 and p in msg.lower()), None)
        ver = _first_version(msg)
        parts["package"], parts["version"] = _norm(pkg), _norm(ver)
        if pkg:
            affected["package"] = pkg
            if ver:
                affected["version"] = ver
        else:
            unresolved.append("package")
    elif kind == "application":
        name = app["name"] if app else None
        if not name:
            for rx in _APP_NAME_RES:
                m = rx.search(msg)
                if m:
                    name = m.group(1).strip()
                    break
        im = _APP_ID_RE.search(msg)
        app_id = im.group(1) if im else (app or {}).get("id")
        parts["application"], parts["application_id"] = _norm(name), _norm(app_id)
        if name:
            affected["application"] = name
            verified = verified or app is not None
        else:
            unresolved.append("application")
        if app_id:
            affected["application_id"] = str(app_id)
    elif kind == "managed_host":
        ids = sorted({str(h["id"]) for h in hosts if h.get("id")})
        parts["host_id"] = ",".join(ids)
        if ids:
            affected["host_id"] = ", ".join(ids)
    elif kind == "sar":
        metric = next((name for name, rx in _SAR_METRICS if rx.search(msg)), "")
        dm = _SAR_DEVICE_RE.search(msg)
        parts["metric"], parts["device"] = metric, _norm(dm.group(1) if dm else "")
        if metric:
            affected["metric"] = metric.replace("_", " ")
        else:
            unresolved.append("metric")
        if dm:
            affected["device"] = dm.group(1)
    elif kind == "logsource":
        ls = ctx.match_log_source(msg)
        if ls:
            parts["log_source_id"], parts["log_source"] = _norm(ls["id"]), _norm(ls["name"])
            affected["log_source"] = f"{ls['name']} (ID {ls['id']})" if ls.get("id") else str(ls["name"])
            verified = True
        else:
            dsm = ctx.match_dsm(msg)
            if dsm:
                kind = "dsm"
                pm = _LS_PROTO_RE.search(msg)
                parts["dsm"], parts["log_source_type"] = _norm(dsm), _norm(pm.group(1) if pm else "")
                affected["dsm"] = dsm
                verified = True
            else:
                unresolved.append("log_source")
    else:
        unresolved.append("object")          # generic: nothing but the text itself identifies the object
        parts["component"] = _norm(n.get("component"))
        if _clean(n.get("component")):
            affected["component"] = str(n["component"])

    sig = error_signature(msg)
    basis = "entity" if not unresolved else "signature"
    key = f"{kind}|{ntype}|" + "|".join(f"{k}={v}" for k, v in parts.items())
    if unresolved:
        key += f"|sig={sig}"
    if ambiguous:
        key += f"|uniq={n.get('id')}"
        basis = "unique (host ambiguous in logs)"
    return Fingerprint(kind, ntype, parts, affected, unresolved, key, hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16],
                       host_src, verified, basis)


# --------------------------------------------------------------------------- grouping
def _member(n: dict[str, Any]) -> dict[str, Any]:
    return {"id": str(n.get("id")), "timestamp": n.get("timestamp"), "first_seen": n.get("first_seen") or n.get("timestamp"),
            "last_seen": n.get("last_seen") or n.get("timestamp"), "status": n.get("status"), "host": n.get("host"), "host_ip": n.get("host_ip"),
            "hosts": list(n.get("hosts") or []), "severity": n.get("effective_severity") or n.get("severity"),
            "count": max(int(n.get("count") or 0), 1), "message": str(n.get("message") or "")[:500], "qradar_code": n.get("qradar_code")}


def _extreme(values: list[Any], fn) -> Any:
    vals = [v for v in values if v]
    return fn(vals, key=ts_key) if vals else None


def _make_group(bucket: list[tuple[int, dict[str, Any], Fingerprint]], ctx: DedupeContext) -> dict[str, Any]:
    ordered = sorted(bucket, key=lambda b: (ts_key(b[1].get("last_seen") or b[1].get("timestamp")), b[0]))
    _, rep, fp = ordered[-1]
    members = [_member(b[1]) for b in ordered]
    first = _extreme([m["first_seen"] for m in members] + [m["timestamp"] for m in members], min)
    last = _extreme([m["last_seen"] for m in members] + [m["timestamp"] for m in members], max)
    occ = sum(m["count"] for m in members)
    open_any = any(str(m["status"] or "").lower() not in _CLOSED for m in members)
    hosts: list[str] = []
    for b in ordered:
        for h in list(b[1].get("hosts") or []) + [b[1].get("host_ip")]:
            if h and h not in hosts:
                hosts.append(h)
    ev = [e for e in (ctx.evidence_for(b[1]) for b in ordered) if e]
    affected_object = " · ".join(v for k, v in fp.affected.items() if k not in ("host_id", "application_id")) or "-"
    g = {**rep}
    g.update({
        "status": "open" if open_any and str(rep.get("status") or "").lower() in _CLOSED else (rep.get("status") or "open"),
        "timestamp": last or rep.get("timestamp"), "first_seen": first, "last_seen": last, "count": occ, "occurrence_count": occ,
        "member_count": len(members), "is_grouped": occ > 1, "parent_notification_id": None, "hosts": hosts or rep.get("hosts") or [],
        "dedupe_key": fp.digest, "dedupe_kind": fp.kind, "fingerprint": {"type": fp.ntype, **fp.parts}, "affected": fp.affected,
        "affected_object": affected_object,
        "validation": {"basis": fp.basis, "host_source": fp.host_source, "validated_against_bundle": fp.verified, "unresolved": fp.unresolved,
                       "log_corroborated": bool(ev), "log_occurrences": sum(int(e.get("count") or 0) for e in ev)},
        "members": members[-MAX_MEMBERS:], "members_truncated": len(members) > MAX_MEMBERS,
    })
    return g


def sort_key(item: dict[str, Any]) -> tuple[int, float, str]:
    return (_RANK.get(item.get("effective_severity"), 5), -ts_key(item.get("last_seen") or item.get("timestamp")), str(item.get("id")))


def deduplicate(items: list[dict[str, Any]], ctx: DedupeContext | None = None) -> list[dict[str, Any]]:
    """Collapse analysed notifications into groups (severity, then newest first)."""
    ctx = ctx or DedupeContext()
    buckets: dict[str, list[tuple[int, dict[str, Any], Fingerprint]]] = {}
    for i, n in enumerate(items):
        fp = fingerprint(n, ctx)
        buckets.setdefault(fp.key, []).append((i, n, fp))
    groups = [_make_group(b, ctx) for b in buckets.values()]
    groups.sort(key=sort_key)
    return groups


def select_view(groups: list[dict[str, Any]], view: str = "grouped") -> list[dict[str, Any]]:
    """grouped: one row per group | unique: groups that never repeated | repeated: groups seen more than once |
    all: every raw notification record, un-collapsed."""
    if view == "unique":
        return [g for g in groups if g["occurrence_count"] <= 1]
    if view == "repeated":
        return [g for g in groups if g["occurrence_count"] > 1]
    if view != "all":
        return list(groups)
    rows: list[dict[str, Any]] = []
    for g in groups:
        base = {k: v for k, v in g.items() if k != "members"}
        for m in g["members"]:
            rows.append({**base, "id": m["id"], "timestamp": m["timestamp"], "first_seen": m["first_seen"], "last_seen": m["last_seen"],
                         "status": m["status"] or g["status"], "message": m["message"] or g["message"], "host": m["host"] or g["host"],
                         "host_ip": m["host_ip"], "hosts": m["hosts"] or g["hosts"], "effective_severity": m["severity"] or g["effective_severity"],
                         "count": m["count"], "occurrence_count": m["count"], "is_grouped": False, "members": [], "member_count": 1,
                         "parent_notification_id": g["id"] if m["id"] != str(g["id"]) else None, "group_id": g["id"]})
    rows.sort(key=sort_key)
    return rows
