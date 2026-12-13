"""Log source + WinCollect + application analysis."""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from app.analysis import coalescing as co_an
from app.analysis import kb
from app.parsers.logsources import FAMILY_ORDER, UNKNOWN

PROTOCOL_ORDER = FAMILY_ORDER
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "healthy": 4}
SOURCE_CAP = 5000                  # sources embedded in the analysis payload (search / filters / inventory)
TOP_N = 20                         # sources listed in the customer report unless the full inventory is requested

# Severity model (per log source)
#   critical: no events > 7 days (or never), disabled source, parsing / DSM / authentication failure
#   high:     no events > 24 hours, high event delay, frequent disconnects
#   medium:   intermittent events, configuration warning
#   low:      minor recommendation
CRITICAL_SILENT_H = 7 * 24
HIGH_SILENT_H = 24
INTERMITTENT_H = 6
HIGH_EPS_ABS = 500
_GENERIC_DSM = re.compile(r"generic|stored|unknown", re.I)
_AUTH = re.compile(r"auth|credential|password|login|denied|forbidden|unauthori[sz]ed|token|certificate", re.I)
_PARSE = re.compile(r"pars|dsm|unrecogni[sz]ed", re.I)

# Protocol-specific remediation, used for the grouped, evidence-based recommendations
SILENT_ACTIONS: dict[str, str] = {
    "Syslog": "validate network path, firewall rules and rsyslog forwarding",
    "TCP Syslog": "validate network path, firewall rules and rsyslog forwarding",
    "UDP Syslog": "validate network path, firewall rules and rsyslog forwarding",
    "TLS Syslog": "validate the TLS certificate chain, listener port and forwarder configuration",
    "WinCollect": "validate agent service, config-server communication and certificate trust",
    "Windows Event Log": "validate WinRM/MSRPC reachability, service account permissions and event log access",
    "JDBC": "validate database connectivity, credentials and the polling query / schedule",
    "SNMP": "validate SNMP credentials, trap forwarding and UDP 162 reachability",
    "SMB": "validate share reachability, credentials and the file pattern",
    "SFTP": "validate remote host reachability, SSH credentials / keys and the file path",
    "FTP": "validate remote host reachability, credentials and the file path",
    "Log File": "validate remote host reachability, credentials and the file path / pattern",
    "OPSEC": "validate the OPSEC/LEA certificate pull and Check Point management connectivity",
    "AWS": "validate IAM credentials, permissions and outbound connectivity to AWS",
    "Amazon S3": "validate IAM credentials, bucket permissions and outbound connectivity to AWS",
    "CloudWatch": "validate IAM credentials, log group permissions and outbound connectivity to AWS",
    "Azure": "validate the Event Hub connection string / consumer group and outbound connectivity",
    "Office365": "validate the application registration, secret expiry and API permissions",
    "Microsoft Graph": "validate the application registration, secret expiry and API permissions",
    "REST API": "validate API credentials / token expiry, permissions and outbound connectivity",
    "Cisco eStreamer": "validate the eStreamer certificate and the FMC connection",
    "Universal DSM": "validate the sender configuration and the DSM extension event matching",
    "SEM": "verify the QRadar component is running on the Event Collector / Processor",
}
_DEFAULT_ACTION = "validate the sender configuration, network path and the collection protocol settings"


def _dt(s: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(s) if s else None
    except ValueError:
        return None
    if d is not None and d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


def _age_text(h: float | None) -> str:
    if h is None:
        return "never"
    return f"{h / 24:.1f} days" if h >= 48 else f"{h:.0f} hours"


def silent_action(family: str) -> str:
    return SILENT_ACTIONS.get(family, _DEFAULT_ACTION)


def assess_source(s: dict[str, Any], now: datetime, high_eps: bool) -> dict[str, Any]:
    """Severity, flags, issue / impact / recommendation for one log source."""
    le = _dt(s.get("last_event"))
    age_h = max(0.0, (now - le).total_seconds() / 3600) if le else None
    issues: list[tuple[str, str, str]] = []             # (severity, kind, text)
    internal = bool(s.get("internal"))
    fam = s.get("protocol_group") or UNKNOWN
    raw = str(s.get("status_raw") or "")
    if s["status"] == "disabled":
        issues.append(("critical", "disabled", "Log source is disabled - no events are collected"))
    if s["status"] == "error":
        kind = "auth" if _AUTH.search(raw) else "parsing" if _PARSE.search(raw) else "error"
        txt = {"auth": "Authentication failure", "parsing": "Parsing / DSM failure", "error": "Log source in ERROR state (DSM / protocol failure)"}[kind]
        issues.append(("critical", kind, txt + (f" ({raw})" if raw else "")))
    if s["status"] == "enabled" and not internal:
        if age_h is None and s["eps"] == 0:
            issues.append(("critical", "no_events", "Enabled but has never reported events"))
        elif age_h is not None and age_h > CRITICAL_SILENT_H:
            issues.append(("critical", "no_events", f"No events for {_age_text(age_h)}"))
        elif age_h is not None and age_h > HIGH_SILENT_H:
            issues.append(("high", "no_events", f"No events for {_age_text(age_h)}"))
        elif age_h is not None and age_h > INTERMITTENT_H and s["eps"] == 0:
            issues.append(("medium", "intermittent", f"Intermittent events - last event {_age_text(age_h)} ago"))
    if s["status"] == "enabled" and _GENERIC_DSM.search(str(s.get("type_name") or "")) and not internal:
        issues.append(("medium", "generic_dsm", f"Configuration warning: generic DSM '{s.get('type_name')}' - events may not be fully parsed"))
    if s["status"] == "unknown":
        issues.append(("low", "unknown_status", "Status could not be determined from the bundle"))
    if fam == UNKNOWN:
        issues.append(("low", "unknown_protocol", "Protocol could not be determined (" + (s.get("protocol_unknown_reason") or "no metadata") + ")"))
    if high_eps:
        issues.append(("low", "high_eps", f"High event rate ({s['eps']:.0f} EPS) - review for tuning / coalescing"))
    issues.sort(key=lambda i: SEV_RANK[i[0]])
    sev = issues[0][0] if issues else "healthy"
    kinds = {k for _, k, _ in issues}
    flags = sorted(kinds)
    if "auth" in kinds or "error" in kinds:
        flags.append("status_error")
    if "parsing" in kinds or "generic_dsm" in kinds:
        flags.append("parsing_error")
    top = issues[0] if issues else None
    k = top[1] if top else None
    impact = {
        "disabled": "No events are collected - the technology is a monitoring blind spot.",
        "no_events": "Security telemetry from this source is missing - attacks on it would go undetected and compliance logging may be incomplete.",
        "intermittent": "Gaps in telemetry may hide short-lived activity.",
        "auth": "Events cannot be collected until authentication is restored.",
        "parsing": "Events are missing or stored unparsed, so rules and reports miss them.",
        "error": "Events are missing, delayed or incorrectly normalised.",
        "generic_dsm": "Events are normalised generically; detections and reports may not match them.",
        "high_eps": "Consumes a disproportionate share of the EPS licence and pipeline capacity.",
    }.get(k or "", "")
    reco = {
        "disabled": "Confirm whether the source is still required; re-enable it or delete it to keep the inventory accurate.",
        "no_events": f"{silent_action(fam).capitalize()}.",
        "intermittent": f"Monitor the source; if it is expected to be continuous, {silent_action(fam)}.",
        "auth": "Renew / re-enter the credentials and run the protocol Test Connection.",
        "parsing": "Install the latest DSM and protocol updates and confirm the log source type matches the device.",
        "error": "Review the status message, run Test Connection and verify credentials, certificates and firewall rules.",
        "generic_dsm": "Assign the correct DSM, or build a DSM extension / Universal DSM for the device.",
        "high_eps": "Filter or route noisy low-value events and enable event coalescing.",
        "unknown_status": "Verify the log source in Log Source Management.",
        "unknown_protocol": "Open the log source in Log Source Management and confirm its protocol.",
    }.get(k or "", "")
    return {"severity": sev, "health": "critical" if sev == "critical" else "warning" if sev in ("high", "medium") else "healthy",
            "flags": flags, "issues": [t for _, _, t in issues], "issue_kinds": [kk for _, kk, _ in issues],
            "issue": top[2] if top else "", "impact": impact, "recommendation": reco,
            "age_hours": round(age_h, 1) if age_h is not None else None}


def health_score(total: int, critical: int, warning: int, low: int) -> dict[str, Any]:
    """Log Source Health Score: 100 all healthy / 90 minor / 75 moderate / 50 significant / 25 critical."""
    if not total:
        return {"score": None, "label": "No data", "basis": "No log sources"}
    bad = (critical + 0.5 * warning) / total
    if critical == 0 and warning == 0 and low == 0:
        score, label = 100, "All healthy"
    elif bad <= 0.05:
        score, label = 90, "Minor issues"
    elif bad <= 0.15:
        score, label = 75, "Moderate issues"
    elif bad <= 0.30:
        score, label = 50, "Significant issues"
    else:
        score, label = 25, "Critical"
    return {"score": score, "label": label, "critical_pct": round(100 * critical / total, 1), "warning_pct": round(100 * warning / total, 1),
            "basis": f"{critical} critical and {warning} warning of {total} log sources"}


GROUP_TITLES = {
    "no_events": "not reporting", "disabled": "disabled", "error": "in error state", "auth": "failing authentication", "parsing": "failing to parse events",
    "generic_dsm": "using a generic DSM", "intermittent": "reporting intermittently", "high_eps": "generating a high event rate",
}


def group_findings(sources: list[dict[str, Any]], total: int) -> list[dict[str, Any]]:
    """Findings grouped by problem and protocol, e.g. '12 Syslog sources not reporting' with a protocol-specific action."""
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for s in sources:
        kinds = s.get("issue_kinds") or []
        main = next((k for k in kinds if k in GROUP_TITLES), None)
        if main:
            buckets[(main, s["protocol_group"])].append(s)
    out = []
    for (kind, fam), items in buckets.items():
        sev = min((i["severity"] for i in items), key=lambda x: SEV_RANK[x])
        if kind == "high_eps":
            sev = "low"
        n = len(items)
        label = "Agents" if fam == "WinCollect" and kind == "no_events" else "sources" if n != 1 else "source"
        if fam == "WinCollect" and kind == "no_events":
            title = f"{n} WinCollect Agents Disconnected" if n != 1 else "1 WinCollect Agent Disconnected"
        else:
            famname = fam if fam != UNKNOWN else "Unknown-protocol"
            title = f"{n} {famname} {label} {GROUP_TITLES[kind]}"
        if kind == "no_events":
            action = silent_action(fam)
        elif kind == "disabled":
            action = "confirm whether each source is still required, then re-enable or delete it"
        elif kind in ("auth",):
            action = "renew the credentials / tokens and run Test Connection"
        elif kind in ("parsing", "generic_dsm"):
            action = "install the latest DSM and protocol updates and assign the correct log source type"
        elif kind == "high_eps":
            action = "filter or route noisy events and enable coalescing"
        elif kind == "intermittent":
            action = "confirm the expected event cadence and " + silent_action(fam)
        else:
            action = "review the status message, run Test Connection and verify credentials and firewall rules"
        out.append({"key": f"{kind}:{fam}", "kind": kind, "protocol": fam, "count": n, "severity": sev, "title": title,
                    "action": action, "recommendation": f"{title} \u2192 {action}.", "pct": round(100 * n / total, 1) if total else 0.0,
                    "sources": [i["name"] for i in sorted(items, key=lambda x: (SEV_RANK[x["severity"]], -(x.get("peak_eps") or 0)))][:25]})
    out.sort(key=lambda g: (SEV_RANK[g["severity"]], -g["count"]))
    return out


def analyse_log_sources(sources: list[dict[str, Any]], now: datetime | None = None, silent_hours: int = 24, store_pct: float | None = None,
                        store: dict[str, Any] | None = None, retention: dict[str, Any] | None = None) -> dict[str, Any]:
    # Reference time: when the table was exported.  QRadar's own components update last-seen continuously, so the newest last-seen is
    # the collection moment; "now" would age every source by however long ago the bundle was captured.
    now = now or max((d for d in (_dt(s.get("last_event")) for s in sources) if d), default=datetime.now(timezone.utc))
    st = Counter(s["status"] for s in sources)
    total_eps = sum(s["eps"] for s in sources)
    active_eps = [s["eps"] for s in sources if s["status"] in ("enabled", "error") and s["eps"] > 0]
    mean_eps = statistics.fmean(active_eps) if active_eps else 0.0
    proto = defaultdict(lambda: {"count": 0, "eps": 0.0, "critical": 0, "warning": 0})
    types = defaultdict(lambda: {"count": 0, "eps": 0.0})
    catalog: dict[str, dict[str, Any]] = {}
    unknown_reasons: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    for s in sources:
        he = s["eps"] >= HIGH_EPS_ABS or (s["eps"] >= 100 and mean_eps > 0 and s["eps"] >= 4 * mean_eps)
        a = assess_source(s, now, he)
        row = {**s, **a, "high_eps": he}
        row["coalescing_status"] = co_an.status_of(s)
        row["coalescing_risk"] = co_an.assess(s, store_pct, store)["risk"]
        if he:
            row["flags"] = sorted({*row["flags"], "high_eps"})
        rows.append(row)
        p = proto[s["protocol_group"]]
        p["count"] += 1
        p["eps"] += s["eps"]
        p["critical"] += a["health"] == "critical"
        p["warning"] += a["health"] == "warning"
        t = types[s["type"]]
        t["count"] += 1
        t["eps"] += s["eps"]
        c = catalog.setdefault(s["protocol"], {"protocol": s["protocol"], "family": s["protocol_group"], "count": 0, "source_table": s.get("protocol_table"),
                                               "source_file": s.get("protocol_source_file"), "confidences": [], "methods": Counter(), "protocol_id": s.get("protocol_id")})
        c["count"] += 1
        c["confidences"].append(s.get("protocol_confidence") or 0)
        c["methods"][s.get("protocol_method") or "-"] += 1
        if s["protocol_group"] == UNKNOWN:
            unknown_reasons[s.get("protocol_unknown_reason") or "no metadata"] += 1

    total = len(rows)
    sev = Counter(r["severity"] for r in rows)
    health = Counter(r["health"] for r in rows)
    flag = Counter(f for r in rows for f in r["flags"])
    groups = group_findings(rows, total)
    problematic = sorted((r for r in rows if r["severity"] in ("critical", "high", "medium")), key=lambda r: (SEV_RANK[r["severity"]], -(r.get("peak_eps") or 0), -r["eps"]))
    prob_view = [{"id": r["id"], "name": r["name"], "type": r["type"], "protocol": r["protocol"], "status": r["status"], "eps": r["eps"], "last_event": r.get("last_event"),
                  "reasons": r["issues"], "severity": r["severity"], "impact": r["impact"], "recommendation": r["recommendation"], "flags": r["flags"]} for r in problematic]
    top = sorted(rows, key=lambda s: s["eps"], reverse=True)[:15]
    enabled = [s for s in sources if s["status"] in ("enabled", "error")]
    order = {n: i for i, n in enumerate(PROTOCOL_ORDER)}
    protocols = [{"name": n, "count": v["count"], "eps": round(v["eps"], 2), "critical": v["critical"], "warning": v["warning"]}
                 for n, v in sorted(proto.items(), key=lambda kv: (kv[0] == UNKNOWN, order.get(kv[0], 999), -kv[1]["count"]))]
    types_sorted = sorted(({"name": k, "count": v["count"], "eps": round(v["eps"], 2)} for k, v in types.items()), key=lambda x: (-x["eps"], -x["count"]))
    cat = sorted(({"protocol": c["protocol"], "family": c["family"], "count": c["count"], "source_table": c["source_table"], "source_file": c["source_file"],
                   "confidence": round(sum(c["confidences"]) / len(c["confidences"])), "protocol_id": c["protocol_id"],
                   "method": c["methods"].most_common(1)[0][0]} for c in catalog.values()), key=lambda x: -x["count"])
    hs = health_score(total, health.get("critical", 0), health.get("warning", 0), sev.get("low", 0))
    coalescing = co_an.analyse_coalescing(rows, store_pct, store, retention)
    hs = co_an.apply_to_health(hs, coalescing)
    inv = [{k: r.get(k) for k in ("id", "name", "identifier", "sending_ip", "target_host", "type", "type_name", "category", "protocol", "protocol_group", "protocol_id",
                                  "protocol_method", "protocol_table", "protocol_source_file", "protocol_confidence", "status", "enabled", "eps", "peak_eps", "last_event", "host",
                                  "severity", "health", "flags", "issue", "impact", "recommendation", "internal", "wincollect", "autodiscovered",
                                  "coalescing_enabled", "coalescing_status", "coalescing_risk")} for r in
           sorted(rows, key=lambda r: (SEV_RANK[r["severity"]], -r["eps"], str(r["name"])))[:SOURCE_CAP]]
    return {
        "total": total, "enabled": st.get("enabled", 0), "disabled": st.get("disabled", 0), "error": st.get("error", 0),
        "unknown": st.get("unknown", 0), "total_eps": round(total_eps, 2),
        "average_eps": round(total_eps / len(enabled), 2) if enabled else 0.0,
        "healthy": health.get("healthy", 0), "warning": health.get("warning", 0), "critical": health.get("critical", 0),
        "by_severity": {k: sev.get(k, 0) for k in ("critical", "high", "medium", "low", "healthy")},
        "counts": {"healthy": health.get("healthy", 0), "warning": health.get("warning", 0), "critical": health.get("critical", 0), "disabled": st.get("disabled", 0),
                   "no_events": flag.get("no_events", 0), "parsing_error": flag.get("parsing_error", 0), "unknown_status": st.get("unknown", 0),
                   "high_eps": flag.get("high_eps", 0), "status_error": flag.get("status_error", 0), "unknown_protocol": flag.get("unknown_protocol", 0)},
        "health_score": hs, "as_of": now.isoformat(), "coalescing": coalescing,
        "top_eps": [{"name": s["name"], "type": s["type"], "eps": s["eps"], "protocol": s["protocol"]} for s in top],
        "protocols": protocols, "protocol_catalog": cat, "types": types_sorted[:40],
        "unknown_protocols": {"count": proto.get(UNKNOWN, {}).get("count", 0), "reasons": [{"reason": k, "count": v} for k, v in unknown_reasons.most_common(5)]},
        "problematic": prob_view, "groups": groups, "sources": inv, "sources_truncated": total > SOURCE_CAP,
        "silent_count": flag.get("no_events", 0),
        "unparsed_types": sum(1 for r in rows if "generic_dsm" in r["issue_kinds"] or "parsing" in r["issue_kinds"]),
    }


# ---------------------------------------------------------------------------
# Search (shared semantics with the UI): every term must match one of the searchable fields
SEARCH_FIELDS = ("name", "type", "type_name", "protocol", "protocol_group", "identifier", "sending_ip", "target_host", "status", "host", "severity", "health", "id", "category")
_KEYWORDS = {
    "error": lambda s: s["status"] == "error" or any(f in s["flags"] for f in ("status_error", "parsing_error")) or bool(re.search(r"error|fail", s.get("issue") or "", re.I)),
    "errors": None, "failed": None, "failing": None,
    "problem": lambda s: s["severity"] in ("critical", "high", "medium"), "problems": None, "problematic": None,
    "silent": lambda s: "no_events" in s["flags"], "noevents": None,
    "healthy": lambda s: s["health"] == "healthy", "warning": lambda s: s["health"] == "warning", "critical": lambda s: s["health"] == "critical",
    "disabled": lambda s: s["status"] == "disabled",
}
for _k in ("errors", "failed", "failing"):
    _KEYWORDS[_k] = _KEYWORDS["error"]
for _k in ("problems", "problematic"):
    _KEYWORDS[_k] = _KEYWORDS["problem"]
_KEYWORDS["noevents"] = _KEYWORDS["silent"]


def search_sources(sources: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    terms = [t for t in re.split(r"\s+", (query or "").strip().lower()) if t]
    if not terms:
        return list(sources)
    out = []
    for s in sources:
        blob = " ".join(str(s.get(f) or "") for f in SEARCH_FIELDS).lower()
        if all((t in blob) or (t in _KEYWORDS and _KEYWORDS[t](s)) for t in terms):
            out.append(s)
    return out


FILTERS = {
    "all": lambda s: True, "healthy": lambda s: s["health"] == "healthy", "warning": lambda s: s["health"] == "warning",
    "critical": lambda s: s["health"] == "critical", "disabled": lambda s: s["status"] == "disabled",
    "no_events": lambda s: "no_events" in s["flags"], "parsing_error": lambda s: "parsing_error" in s["flags"],
    "unknown_status": lambda s: s["status"] == "unknown",
}


def report_view(ls: dict[str, Any], full_inventory: bool = False) -> dict[str, Any]:
    """What the customer report shows: executive summary, critical / high findings, recommendations and the Top-20 problematic sources.
    The full inventory is only included when explicitly requested."""
    srcs = ls.get("sources") or []
    prob = [s for s in srcs if s["severity"] in ("critical", "high", "medium") or "high_eps" in s["flags"]
            or "no_events" in s["flags"] or "parsing_error" in s["flags"] or s["status"] in ("disabled", "error")]
    def entry(s: dict[str, Any]) -> dict[str, Any]:
        return {"name": s["name"], "type": s["type"], "protocol": s["protocol"], "severity": s["severity"], "status": s["status"], "eps": s["eps"],
                "issue": s["issue"], "last_event": (s.get("last_event") or "")[:16].replace("T", " ") or "Never", "impact": s["impact"], "recommendation": s["recommendation"]}
    crit = [entry(s) for s in srcs if s["severity"] == "critical"]
    high = [entry(s) for s in srcs if s["severity"] == "high"]
    ranked = [entry(s) for s in sorted(prob, key=lambda s: (SEV_RANK[s["severity"]], -(s.get("peak_eps") or 0), -s["eps"]))]
    return {
        "summary": {"total": ls.get("total", 0), "healthy": ls.get("healthy", 0), "warning": ls.get("warning", 0), "critical": ls.get("critical", 0),
                    "disabled": ls.get("disabled", 0), "no_events": (ls.get("counts") or {}).get("no_events", 0), "health_score": (ls.get("health_score") or {}).get("score"),
                    "health_label": (ls.get("health_score") or {}).get("label")},
        "critical_findings": crit[:TOP_N], "critical_total": len(crit), "high_findings": high[:TOP_N], "high_total": len(high),
        "recommendations": [g["recommendation"] for g in (ls.get("groups") or []) if g["severity"] in ("critical", "high")][:10],
        "top_problematic": ranked[:TOP_N], "problematic_total": len(ranked),
        "inventory": [{**entry(s), "coalescing_status": s.get("coalescing_status", "Not Available")} for s in srcs] if full_inventory else [], "full_inventory": bool(full_inventory),
        "coalescing": ls.get("coalescing") or {},
    }


_VER_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def _ver_tuple(v: str | None) -> tuple[int, ...]:
    m = _VER_RE.search(v or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else (0,)


def analyse_wincollect(agents: list[dict[str, Any]], sources: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    wc_sources = [s for s in sources if s.get("wincollect")]
    versions = Counter((a.get("version") or "unknown") for a in agents)
    latest = max((_ver_tuple(a.get("version")) for a in agents), default=(0,))
    # a supported baseline: anything older than 10.x is legacy; also behind newest seen by 2 minors
    def outdated(a: dict[str, Any]) -> bool:
        v = _ver_tuple(a.get("version"))
        return bool(a.get("version")) and (v < (10, 0) or (len(latest) >= 2 and v[:2] < latest[:2] and (latest[0] - v[0]) * 100 + (latest[1] - v[1] if len(v) > 1 and len(latest) > 1 else 0) >= 2))
    old = [a for a in agents if outdated(a)]
    disc = [a for a in agents if a["status"] == "disconnected"]
    stale = []
    for a in agents:
        ci = _dt(a.get("last_checkin"))
        if ci and (now - ci).total_seconds() > 48 * 3600 and a["status"] != "disconnected":
            stale.append(a)
    errors = [a for a in agents if a["status"] == "error"]
    cfg = [a for a in agents if a.get("config_error")]
    no_dest = [a for a in agents if a["managed"] and not a.get("destination")]
    managed = [a for a in agents if a["mode"] == "managed"]
    standalone = [a for a in agents if a["mode"] == "standalone"]
    unmanaged = [a for a in agents if a["mode"] == "unknown"]
    return {
        "total": len(agents), "managed": len(managed), "standalone": len(standalone), "unmanaged": len(unmanaged),
        "disconnected": len(disc) + len(stale), "error": len(errors), "outdated": len(old), "connected": sum(1 for a in agents if a["status"] == "connected"),
        "wincollect_log_sources": len(wc_sources),
        "versions": [{"version": k, "count": v} for k, v in sorted(versions.items(), key=lambda kv: _ver_tuple(kv[0]), reverse=True)],
        "latest_seen": ".".join(map(str, latest)) if latest != (0,) else None,
        "old_versions": [_slim(a) for a in old],
        "communication_problems": [_slim(a, "Disconnected") for a in disc] + [_slim(a, "No check-in for >48h") for a in stale],
        "config_issues": [_slim(a, str(a.get("config_error"))[:160]) for a in cfg] + [_slim(a, "Error state") for a in errors],
        "deployment_problems": [_slim(a, "Managed agent has no event destination") for a in no_dest],
        "agents": agents[:2000],
    }


def _slim(a: dict[str, Any], reason: str | None = None) -> dict[str, Any]:
    return {"id": a["id"], "name": a["name"], "ip": a.get("ip"), "version": a.get("version"), "status": a["status"], "mode": a["mode"],
            "last_checkin": a.get("last_checkin"), "reason": reason}


# ---------------------------------------------------------------------------
LATEST_UNKNOWN = "latest"


def analyse_applications(apps: list[dict[str, Any]], df_by_host: dict[str, float] | None = None, host_roles: dict[str, str] | None = None) -> dict[str, Any]:
    from app.analysis.logsources import _ver_tuple as vt

    items = []
    latest_by_name: dict[str, tuple[int, ...]] = {}
    for a in apps:
        latest_by_name[a["name"]] = max(latest_by_name.get(a["name"], (0,)), vt(a.get("version")))

    for a in apps:
        issues: list[dict[str, Any]] = []
        raw_st = str(a.get("status") or "").strip()
        st_lower = raw_st.lower()
        err = str(a.get("last_error") or "")

        # Status & Error checks
        if st_lower in ("error", "failed", "crashed"):
            issues.append(_issue("APP_FRAMEWORK", f"Application is in error state ({raw_st})" + (f": {err[:120]}" if err else ""), "high"))
        elif st_lower in ("stopped", "exited"):
            issues.append(_issue("APP_FRAMEWORK", f"Application is stopped ({raw_st})", "high"))
        elif st_lower in ("degraded", "unhealthy"):
            issues.append(_issue("APP_FRAMEWORK", f"Application is degraded ({raw_st})", "high"))

        # Version & updates check
        if a.get("latest_version") and vt(a["latest_version"]) > vt(a.get("version")):
            issues.append(_issue("APP_OUTDATED", f"Installed {a.get('version')} - latest available {a['latest_version']}", "low"))
        elif a.get("version") and vt(a["version"]) < latest_by_name.get(a["name"], (0,)):
            issues.append(_issue("APP_OUTDATED", f"Installed {a.get('version')} - other instances run newer", "low"))

        # Memory pressure check
        if (a.get("memory_pct") or 0) >= 85 or re.search(r"out of memory|oom|137", err, re.I):
            issues.append(_issue("APP_MEMORY", f"Memory at {a.get('memory_pct') or 0:.0f}% of limit" if a.get("memory_pct") else "Memory related error: " + err[:100], "high" if (a.get("memory_pct") or 0) >= 95 or "oom" in err.lower() else "medium"))

        # Storage / Permission check
        du, dl = a.get("disk_used_bytes"), a.get("disk_limit_bytes")
        if (du and dl and du / dl >= 0.85) or re.search(r"no space|disk full|volume.*full|read-only file", err, re.I):
            issues.append(_issue("APP_STORAGE", "Application volume nearly full" if du and dl else "Storage error: " + err[:100], "high"))
        if re.search(r"permission denied|unauthori[sz]ed|forbidden|\b40[13]\b|token", err, re.I):
            issues.append(_issue("APP_PERMISSION", "Authorisation/permission error: " + err[:100], "medium"))

        sev_rank = {"high": 0, "medium": 1, "low": 2}
        issues.sort(key=lambda i: sev_rank[i["severity"]])
        obs = "; ".join(i["observation"] for i in issues) if issues else f"Application is {raw_st} and operational."
        top = issues[0] if issues else None
        e = kb.BY_CODE[top["code"]] if top else None

        # Health: Healthy = RUNNING with no errors; Warning = task pending / installing / unknown state; Critical = ERROR, FAILED or STOPPED
        task = str(a.get("task_status") or "").strip().lower()
        if st_lower in ("error", "failed", "crashed", "stopped", "exited"):
            health = "critical"
        elif top and top["severity"] == "high":
            health = "critical"
        elif st_lower in ("degraded", "installing", "unknown", "unhealthy") or (task and task not in ("completed", "complete", "success", "succeeded")) or issues:
            health = "warning"
        else:
            health = "healthy"

        reco = list(e.recommendation) if e else (["Review application logs and App Framework health."] if st_lower != "running" else ["Ensure application version is maintained on supported release."])

        items.append({
            **a,
            "issues": issues,
            "observation": obs,
            "impact": e.impact if e else "No impact identified",
            "recommendation": reco,
            "priority": ({"high": "P2", "medium": "P3", "low": "P4"}[top["severity"]] if top else "-"),
            "best_practice": e.best_practice if e else "Dedicate an App Host for production workloads (>3 applications) and keep apps on supported versions.",
            "health": health,
        })

    total = len(items)
    running = sum(1 for i in items if str(i.get("status", "")).lower() in ("running", "up", "completed", "active"))
    stopped = sum(1 for i in items if str(i.get("status", "")).lower() in ("stopped", "exited"))
    degraded = sum(1 for i in items if str(i.get("status", "")).lower() in ("degraded", "unhealthy", "installing"))
    error = sum(1 for i in items if str(i.get("status", "")).lower() in ("error", "failed", "crashed"))
    high_risk = sum(1 for i in items if i["health"] in ("critical", "high"))

    hosts_counter = Counter(a.get("host") or "Unknown" for a in items)
    roles = host_roles or {}
    dist: dict[str, dict[str, Any]] = {}
    for i in items:
        h = i.get("host") or "Unknown"
        d = dist.setdefault(h, {"host": h, "role": roles.get(h), "count": 0, "memory_mb": 0, "running": 0, "unhealthy": 0})
        d["count"] += 1
        d["memory_mb"] += i.get("memory_mb") or 0
        d["running"] += 1 if str(i.get("status", "")).lower() in ("running", "completed") else 0
        d["unhealthy"] += 1 if i["health"] != "healthy" else 0
    host_dist = sorted(dist.values(), key=lambda d: (-d["count"], d["host"]))
    by_role = dict(Counter({(d["role"] or "Unassigned"): 0 for d in host_dist}))
    for d in host_dist:
        by_role[d["role"] or "Unassigned"] += d["count"]
    mem = [(i["memory_mb"], i["name"]) for i in items if i.get("memory_mb") is not None]
    big = max(mem, key=lambda x: x[0]) if mem else None
    memory = {"total_mb": sum(m for m, _ in mem) if mem else None, "average_mb": round(sum(m for m, _ in mem) / len(mem)) if mem else None, "with_memory": len(mem),
              "largest": {"name": big[1], "memory_mb": big[0]} if big else None, "source": "installed_application_instance.memory"}
    health_n = Counter(i["health"] for i in items)

    # AI Assessment generation
    assessment: list[str] = []
    if total == 0:
        ai_summary = "No App Framework applications detected in the environment."
    else:
        err_msg = f"{error} application(s) report an error state." if error > 0 else ("All applications are operational." if running == total else f"{stopped} application(s) are stopped.")
        h_names = ", ".join(hosts_counter.keys())
        ai_summary = f"{total} application(s) detected ({running} operational). {err_msg} Applications are hosted on {h_names}."
        top_h = host_dist[0]
        assessment = [f"{total} application{'s' if total != 1 else ''} detected.", f"{running} operational.",
                      *([f"{error} application{'s' if error != 1 else ''} report{'' if error != 1 else 's'} an error: " + ", ".join(i["name"] for i in items if str(i.get('status', '')).lower() == 'error') + "."] if error else []),
                      f"Applications primarily hosted on {top_h['host']}" + (f" ({top_h['role']})" if top_h.get("role") else "") + f" - {top_h['count']} of {total}."]
        if big:
            assessment.append(f"Highest memory allocation: {big[1]} ({big[0]:,} MB). Total allocated: {memory['total_mb']:,} MB.")

    # Application Health Score (0-100) based on Running status, Error states, Version discovery success
    if total == 0:
        score = 100
        score_label = "No Applications"
    else:
        run_pct = (running / total) * 100.0
        err_penalty = (error / total) * 45.0
        score = max(0, min(100, round(run_pct - err_penalty)))
        score_label = "Optimal" if score >= 90 else ("Good" if score >= 75 else ("Needs Attention" if score >= 50 else "Critical"))

    return {
        "items": items,
        "total": total,
        "running": running,
        "stopped": stopped,
        "degraded": degraded,
        "error": error,
        "high_risk": high_risk,
        "unknown": sum(1 for i in items if str(i.get("status", "")).lower() not in ("running", "stopped", "degraded", "error", "completed")),
        "by_host": dict(hosts_counter),
        "by_role": by_role,
        "host_distribution": host_dist,
        "memory": memory,
        "healthy": health_n.get("healthy", 0), "warning": health_n.get("warning", 0), "critical": health_n.get("critical", 0),
        "assessment": assessment,
        "with_issues": sum(1 for i in items if i["issues"]),
        "restart_loops": sum(1 for i in items if any(x["code"] == "APP_RESTART_LOOP" for x in i["issues"])),
        "outdated": sum(1 for i in items if any(x["code"] == "APP_OUTDATED" for x in i["issues"])),
        "ai_summary": ai_summary,
        "health_score": {"score": score, "label": score_label},
    }


def _issue(code: str, observation: str, severity: str) -> dict[str, Any]:
    return {"code": code, "observation": observation, "severity": severity}
