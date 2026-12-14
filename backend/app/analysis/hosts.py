"""Managed-host aware health assessment.

The environment is analysed as a whole *and* host by host.  For every managed host (Console, Event/Flow Processor, Event Collector,
App Host, Data Node ...) this module builds one record that ties together everything the bundle says about that host:

    identity (Host Discovery)  ->  CPU / memory / storage  ->  services  ->  qradar.log / qradar.error categories  ->  EPS
    ->  deployment (tunnel, HA, connectivity)  ->  notifications  ->  applications  ->  licence  ->  IBM sizing
    ->  nine dimension scores + overall score + status  ->  findings  ->  timeline  ->  host-specific recommendations
    ->  correlated conclusions.

Principles: every statement is backed by a measured value from that host; a missing measurement is reported as "not measured" and is
excluded from scoring (never assumed healthy and never assumed bad); recommendations quote the host, the value and the reason.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from app.analysis import performance as perf_an
from app.analysis import storage_reco
from app.parsers.hostlogs import CATEGORY_LABEL, SERVICES

DIMENSIONS = ("cpu", "memory", "storage", "deployment", "notifications", "applications", "ha", "license", "services")
DIM_LABEL = {"cpu": "CPU", "memory": "Memory", "storage": "Storage", "deployment": "Deployment", "notifications": "Notifications",
             "applications": "Applications", "ha": "High Availability", "license": "License", "services": "Services"}
# weights of the nine dimensions in the host score (sum 1.0); dimensions with no data are dropped and the rest re-normalised
WEIGHTS = {"cpu": 0.16, "memory": 0.14, "storage": 0.16, "deployment": 0.14, "notifications": 0.08, "applications": 0.06, "ha": 0.08, "license": 0.06, "services": 0.12}
STATUS_ORDER = {"healthy": 0, "warning": 1, "critical": 2}
SEV_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
SEV_SCORE = {"ok": 100, "info": 100, "low": 92, "medium": 70, "high": 45, "critical": 15}
KEY_MOUNTS = ("/store", "/storetmp", "/var/log", "/", "/transient")
ROLE_NAME = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "DN": "Data Node", "App Host": "App Host",
             "Extension": "Extension"}
# services expected per role (a missing log trace for a service that does not run on the role is not a finding)
ROLE_SERVICES = {
    "Console": ("hostcontext", "ecs-ec", "ecs-ep", "tomcat", "postgres", "hostservices", "accumulator", "ariel_proxy_server"),
    "EP": ("hostcontext", "ecs-ep", "ecs-ec", "postgres", "hostservices", "accumulator", "ariel_proxy_server"),
    "EC": ("hostcontext", "ecs-ec", "hostservices"),
    "FP": ("hostcontext", "hostservices", "ecs-ec"),
    "DN": ("hostcontext", "postgres", "hostservices", "ariel_proxy_server"),
    "App Host": ("hostcontext", "hostservices"),
}
SERVICE_UNIT = {"hostcontext": "hostcontext", "ecs-ec": "ecs-ec", "ecs-ep": "ecs-ep", "tomcat": "tomcat", "postgres": "postgresql-qrd",
                "hostservices": "hostservices", "accumulator": "accumulator", "ariel_proxy_server": "ariel_proxy_server"}
# log-error categories that matter per dimension; (category, minimum count that is a warning, that is critical)
_CAT_RULES = {"token": (1, 25), "hostcontext": (10, 200), "deployment": (1, 20), "tunnel": (1, 50), "replication": (5, 100), "synchronization": (3, 50),
              "postgresql": (3, 50), "tomcat": (25, 500), "hostservices": (3, 50), "oom": (1, 1), "disk": (1, 5), "backlog": (1, 20),
              "connectivity": (500, 20000), "ingestion": (50, 2000)}
_CAT_TO_DIM = {"token": "services", "hostcontext": "services", "deployment": "deployment", "tunnel": "deployment", "replication": "ha",
               "synchronization": "ha", "postgresql": "services", "tomcat": "services", "hostservices": "services", "oom": "memory",
               "disk": "storage", "backlog": "services", "connectivity": "services", "ingestion": "services"}


def _fmt(v: float | None, nd: int = 1) -> str:
    return "n/a" if v is None else (f"{v:.0f}" if abs(v - round(v)) < 0.05 else f"{v:.{nd}f}")


def _sev_of_level(lv: int) -> str:
    return {0: "ok", 1: "medium", 2: "high", 3: "critical"}[lv]


def _dim(score: float | None, status: str, summary: str, details: list[str] | None = None) -> dict[str, Any]:
    return {"score": None if score is None else round(score), "status": status, "summary": summary, "details": details or []}


def _status_of_score(score: float | None) -> str:
    return "unknown" if score is None else "healthy" if score >= 80 else "warning" if score >= 60 else "critical"


# ------------------------------------------------------------------------------------------------ discovery
def discover(topo: dict[str, Any], perf_hosts: dict[str, Any], host_logs: dict[str, Any], lic: dict[str, Any], mh_rows: list[dict[str, Any]],
             apps: dict[str, Any]) -> list[dict[str, Any]]:
    """Host Discovery Engine: one identity per managed host - hostname, IP, role, host id, managed-host id, version, appliance type."""
    mh_by_id = {str(r.get("id")): r for r in mh_rows}
    out = []
    lic_by_host: dict[str, list[dict[str, Any]]] = {}
    for x in (lic or {}).get("licenses", []):
        lic_by_host.setdefault(str(x.get("hostname")).lower(), []).append(x)
    for n in topo.get("nodes", []):
        keys = {str(v).lower() for v in (n.get("hostname"), n.get("ip"), n.get("id")) if v}
        perf = next((p for k, p in perf_hosts.items() if k.lower() in keys or str((p.get("identity") or {}).get("ip")).lower() in keys), None)
        logs = next((l for l in host_logs.values() if {str((l.get("identity") or {}).get(f)).lower() for f in ("hostname", "ip", "managed_host_id")} & keys), None)
        mh = mh_by_id.get(str(n.get("id"))) or {}
        out.append({
            "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role"), "role_name": ROLE_NAME.get(n.get("role"), n.get("role")),
            "host_id": n.get("serverhost_id"), "managed_host_id": n.get("id"), "version": n.get("version"),
            "appliance_type": n.get("appliance_type") or mh.get("appliance_type") or None, "components": n.get("components") or [],
            "console": n.get("role") == "Console", "ha_role": n.get("ha_role"), "ha_peer": n.get("ha_peer"), "ha_status": n.get("ha_status"),
            "status_raw": n.get("status_raw"), "node": n, "perf": perf, "logs": logs, "licenses": lic_by_host.get(str(n.get("hostname")).lower(), []),
            "bundle": "collected" if (perf or logs) else "not_collected",
        })
    return out


# ------------------------------------------------------------------------------------------------ dimension builders
def _cpu(perf: dict[str, Any] | None, cores: int | None) -> tuple[dict[str, Any], dict[str, Any]]:
    s = ((perf or {}).get("sar_summary") or {}).get("cpu")
    if not s or not ((perf or {}).get("coverage") or {}).get("cpu", {}).get("available", True):
        return _dim(None, "unknown", "CPU was not measured for this host (no sar/dstat data in the bundle)."), {"measured": False, "cores": cores}
    avg, p95, mx, sat = s["avg"], s.get("p95"), s["max"], s.get("saturation_pct") or 0.0
    lv = max(perf_an.level("cpu", avg), perf_an.level("cpu", p95) if p95 is not None else 0, 2 if sat >= 25 else 0)
    if lv == 0 and sat >= 10:
        lv = 1
    sev = _sev_of_level(lv)
    score = SEV_SCORE[sev] - (0 if lv else 0)
    if lv == 0:
        score = max(88, 100 - avg * 0.2)
    data = {"measured": True, "avg": round(avg, 1), "peak": round(mx, 1), "p95": None if p95 is None else round(p95, 1), "saturation_pct": round(sat, 1),
            "iowait_avg": s.get("iowait_avg"), "steal_avg": s.get("steal_avg"), "cores": cores, "samples": s.get("count"), "source": s.get("source")}
    txt = f"Average {avg:.1f}%, 95th percentile {_fmt(p95)}%, peak {mx:.1f}%; at or above 90% in {sat:.1f}% of samples."
    return _dim(score, _status_of_score(score) if lv else "healthy", txt), data


def _memory(perf: dict[str, Any] | None, ram_bytes: int | None) -> tuple[dict[str, Any], dict[str, Any]]:
    mem = ((perf or {}).get("sar_summary") or {}).get("memory")
    swap = ((perf or {}).get("sar_summary") or {}).get("swap") or {}
    snap = (perf or {}).get("memory") or {}
    if not mem:
        if snap.get("total"):
            used_pct = 100.0 * (1 - snap.get("available", snap.get("free", 0)) / snap["total"])
            lv = perf_an.level("memory", used_pct)
            d = {"measured": True, "snapshot": True, "used_pct": round(used_pct, 1), "total_gb": round(snap["total"] / 1e9, 1), "swap_pct": None}
            return _dim(SEV_SCORE[_sev_of_level(lv)], _status_of_score(SEV_SCORE[_sev_of_level(lv)]), f"Snapshot: {used_pct:.0f}% of RAM in use (not a trend)."), d
        return _dim(None, "unknown", "Memory was not measured for this host (no sar/dstat/free data in the bundle)."), {"measured": False}
    avg, mx = mem["avg"], mem["max"]
    lv = max(perf_an.level("memory", avg), min(perf_an.level("memory", mx), 1) if perf_an.level("memory", avg) == 0 else 0)
    total_kb = mem.get("total_kb") or (ram_bytes / 1024 if ram_bytes else None)
    swap_pct = swap.get("avg")
    so_max = swap.get("so_max") or 0.0
    # a full-but-idle swap area with healthy RAM is not memory pressure; active swap-out is
    pressure = so_max > 0 and (avg >= 75 or (swap.get("si_max") or 0) > 0)
    score = SEV_SCORE[_sev_of_level(lv)] if lv else max(88, 100 - avg * 0.2)
    if pressure:
        score = min(score, 45)
    if swap_pct is not None and swap_pct >= 50 and not pressure and lv == 0:
        score = min(score, 88)        # swap occupied at idle: worth a note, not an incident
    d = {"measured": True, "avg": round(avg, 1), "peak": round(mx, 1), "used_gb": round(total_kb * avg / 100 / 1e6, 1) if total_kb else None,
         "available_gb": round(total_kb * (100 - avg) / 100 / 1e6, 1) if total_kb else None, "total_gb": round(total_kb / 1e6, 1) if total_kb else None,
         "cache_pct": mem.get("cache_pct_avg"), "swap_pct": None if swap_pct is None else round(swap_pct, 1), "swap_out_peak": so_max,
         "pressure": pressure, "samples": mem.get("count"), "source": mem.get("source")}
    txt = f"{avg:.1f}% in use on average (peak {mx:.1f}%)" + (f", {d['available_gb']:.1f} GB available" if d["available_gb"] is not None else "")
    txt += f"; swap {_fmt(swap_pct)}% used" + ("; active swap-out observed (memory pressure)." if pressure else ".")
    return _dim(score, _status_of_score(score), txt), d


def _storage(perf: dict[str, Any] | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    df = (perf or {}).get("df") or []
    series = (perf or {}).get("fs_series") or {}
    if not df:
        return _dim(None, "unknown", "No filesystem data (df / diskUsage) was collected for this host."), []
    rows = []
    for d in sorted(df, key=lambda x: (x["mount"] not in KEY_MOUNTS, KEY_MOUNTS.index(x["mount"]) if x["mount"] in KEY_MOUNTS else 99, x["mount"])):
        pct = d.get("use_pct")
        if pct is None:
            continue
        lv = perf_an.level("disk", pct)
        tr = storage_reco.trend(series.get(d["mount"]))
        if lv == 0 and tr and tr.get("days_to_full") is not None and tr["days_to_full"] <= 30:
            lv = 2
        elif lv == 0 and tr and tr.get("days_to_full") is not None and tr["days_to_full"] <= 90:
            lv = 1
        pseudo = d["mount"] in ("/media/cdrom", "/boot/efi") or (d["mount"].startswith("/media/") and pct >= 99)
        rows.append({"mount": d["mount"], "size_gb": round((d.get("size_bytes") or 0) / 1e9, 1), "used_gb": round((d.get("used_bytes") or 0) / 1e9, 1),
                     "free_gb": round((d.get("avail_bytes") or 0) / 1e9, 1), "use_pct": pct, "inode_pct": d.get("inode_use_pct"),
                     "status": "info" if pseudo else {0: "healthy", 1: "warning", 2: "critical", 3: "critical"}[lv], "level": 0 if pseudo else lv,
                     "key": d["mount"] in KEY_MOUNTS, "trend": tr, "read_only_media": pseudo})
    scored = [r for r in rows if r["level"] is not None and r["status"] != "info"]
    if not scored:
        return _dim(None, "unknown", "Only non-data filesystems were found."), rows
    worst = max(scored, key=lambda r: (r["level"], r["use_pct"]))
    # key data filesystems dominate: /store and /storetmp at their own level, others one step down
    key_lv = max([r["level"] for r in scored if r["mount"] in ("/store", "/storetmp", "/var/log", "/", "/transient")] or [0])
    other_lv = max([r["level"] - 1 for r in scored if r["mount"] not in ("/store", "/storetmp", "/var/log", "/", "/transient")] or [0])
    lv = max(key_lv, other_lv, 0)
    score = SEV_SCORE[_sev_of_level(lv)] if lv else max(90, 100 - worst["use_pct"] * 0.12)
    bad = [f"{r['mount']} {r['use_pct']:.0f}%" for r in scored if r["level"] >= 1]
    txt = f"Fullest key filesystem {worst['mount']} at {worst['use_pct']:.0f}%" + (f"; at or above threshold: {', '.join(bad)}." if bad else "; all within thresholds.")
    return _dim(score, _status_of_score(score), txt), rows


def _services(h: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    logs = h.get("logs") or {}
    if not logs:
        return _dim(None, "unknown", "No service logs were collected for this host."), []
    role = h.get("role") or ""
    expected = ROLE_SERVICES.get(role, ("hostcontext", "hostservices"))
    svc = logs.get("services") or {}
    jr = logs.get("journal") or {}
    comp_err = logs.get("components") or {}
    rows = []
    for name in SERVICES:
        j = jr.get(SERVICE_UNIT.get(name, name)) or {}
        s = svc.get(name) or {}
        expect = name in expected
        errs = sum((comp_err.get(c) or {}).get("ERROR", 0) + (comp_err.get(c) or {}).get("FATAL", 0) for c in _COMP_ALIASES.get(name, (name,)))
        starts = (s.get("initialised") or []) if name != "tomcat" else (s.get("server_starts") or s.get("initialised") or [])
        seen = bool(s.get("lines") or j.get("entries") or j.get("starts"))
        state = ("failed" if j.get("last_state") == "failed" else "running" if seen else "not_observed")
        status = "healthy"
        why = []
        if state == "failed":
            status = "critical"
            why.append(f"systemd reports {j.get('failures', 0)} failure(s)")
        restarts = max(len(starts) - 1, 0) if name == "tomcat" else max(len(starts), 0)
        if restarts >= 2 or (name == "hostcontext" and restarts >= 1):
            status = "warning" if status == "healthy" else status
            why.append(f"{restarts} restart(s) observed")
        if expect and not seen and name in ("hostcontext", "ecs-ep", "ecs-ec") and logs.get("lines"):
            status = "warning" if status == "healthy" else status
            why.append("no log activity found although the service is expected on this role")
        rows.append({"service": name, "expected": expect, "state": state, "status": status if (expect or seen) else "n/a", "last_seen": s.get("last_seen"),
                     "restarts": restarts, "restart_times": starts[1:] if name == "tomcat" else starts, "errors": errs, "failures": j.get("failures", 0),
                     "reason": "; ".join(why) or None})
    scored = [r for r in rows if r["expected"] or r["state"] != "not_observed"]
    if not scored:
        return _dim(None, "unknown", "No service evidence could be extracted."), rows
    worst = max((STATUS_ORDER.get(r["status"], 0) for r in scored), default=0)
    bad = [f"{r['service']} ({r['reason']})" for r in scored if r["status"] in ("warning", "critical")]
    score = 100 - 40 * sum(1 for r in scored if r["status"] == "critical") - 12 * sum(1 for r in scored if r["status"] == "warning")
    score = max(10, score)
    return _dim(score, _status_of_score(score), "All expected services show activity and no failures." if not bad else "Service issues: " + "; ".join(bad) + "."), rows


_COMP_ALIASES = {"ecs-ec": ("ecs-ec", "ecs-ec-ingress"), "postgres": ("postgres", "postgresql", "postgresql-qrd"), "ariel_proxy_server": ("ariel_proxy", "ariel_proxy_server")}


def _log_findings(logs: dict[str, Any] | None, hostname: str) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Categorised qradar.log / qradar.error findings for one host, with thresholds per category."""
    out, per_dim = [], {}
    for cat, c in ((logs or {}).get("categories") or {}).items():
        rule = _CAT_RULES.get(cat)
        if not rule:
            continue
        warn_n, crit_n = rule
        n = c["count"]
        if n < warn_n:
            continue
        sev = "critical" if n >= crit_n else "medium"
        if cat in ("oom",):
            sev = "critical"
        if cat in ("connectivity", "ingestion", "hostcontext") and sev == "critical":
            sev = "high"
        sample = (c.get("samples") or [{}])[0].get("message", "")
        out.append({"category": cat, "label": CATEGORY_LABEL[cat], "count": n, "severity": sev, "dimension": _CAT_TO_DIM.get(cat, "services"),
                    "first": c.get("first"), "last": c.get("last"), "peak_day": c.get("peak_day"), "sample": sample, "samples": c.get("samples"),
                    "observation": f"{n} {CATEGORY_LABEL[cat].lower()} on {hostname} between {(c.get('first') or '')[:10]} and {(c.get('last') or '')[:10]}"
                                   + (f"; most frequent: \"{sample[:140]}\"" if sample else "") + "."})
    return sorted(out, key=lambda x: (-SEV_RANK[x["severity"]], -x["count"])), per_dim


def _deployment(h: dict[str, Any], logs: dict[str, Any] | None, checks: list[dict[str, Any]], log_findings: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    node = h["node"]
    issues, score = [], 100.0
    raw = str(node.get("status_raw") or "").lower()
    status_known = bool(raw) and raw != "unknown"
    if raw in ("error", "failed", "down", "inactive", "unreachable", "lost", "disconnected", "offline"):
        issues.append(f"Managed host state is '{node.get('status_raw')}' in the deployment")
        score -= 70
    elif raw in ("warning", "degraded", "warn"):
        issues.append(f"Managed host state is '{node.get('status_raw')}'")
        score -= 35
    tun = (logs or {}).get("tunnels")
    tun_info = {"units": 0, "failing": 0, "failures": 0}
    if tun and tun.get("units"):
        tun_info = {"units": tun["units"], "failing": tun["failing_units"], "failures": tun["failures"], "first": tun.get("first_failure"), "last": tun.get("last_failure"),
                    "restart_counter_max": tun.get("restart_counter_max"), "reasons": tun.get("reasons")}
        if tun["failing_units"]:
            frac = tun["failing_units"] / max(tun["units"], 1)
            issues.append(f"{tun['failing_units']} of {tun['units']} managed tunnels are failing to start ({tun['failures']:,} failures"
                          + (f", last {tun['last_failure'][:16]}" if tun.get("last_failure") else "") + ")")
            score -= 25 + 45 * frac
    for lf in log_findings:
        if lf["dimension"] == "deployment":
            issues.append(lf["observation"].rstrip("."))
            score -= 30 if lf["severity"] == "critical" else 12
    if logs and (logs.get("pipeline") or {}).get("events_giveback"):
        gb = logs["pipeline"]["events_giveback"]
        if gb.get("dropped_total"):
            issues.append(f"{gb['dropped_total']:,.0f} events were dropped (events giveback)")
            score -= 25
    if not status_known and not logs and not tun:
        return _dim(None, "unknown", "Deployment state for this host could not be determined from the bundle."), tun_info
    score = max(5, score)
    return _dim(score, _status_of_score(score), "; ".join(issues) + "." if issues else "Managed host is active; no tunnel, routing or deployment errors found."), tun_info


def _ha(h: dict[str, Any], logs: dict[str, Any] | None, log_findings: list[dict[str, Any]]) -> dict[str, Any]:
    node = h["node"]
    if not (h.get("ha_role") or h.get("ha_peer") or h.get("ha_status")):
        ha_log = (logs or {}).get("ha_log") or {}
        if ha_log.get("issues"):
            return _dim(50, "warning", "HA-related warnings were logged on this host although no HA pair is configured for it.", ha_log.get("samples"))
        return _dim(None, "n/a", "High Availability is not configured for this host.")
    st = str(h.get("ha_status") or "").lower()
    score, issues = 100.0, []
    if st in ("failed", "error", "standalone", "split", "out of sync", "outofsync", "not synced"):
        score, issues = 25, [f"HA status is '{h.get('ha_status')}'"]
    elif st in ("degraded", "warning", "syncing", "synchronizing"):
        score, issues = 65, [f"HA status is '{h.get('ha_status')}'"]
    ha_log = (logs or {}).get("ha_log") or {}
    if ha_log.get("issues"):
        score = min(score, 55)
        issues.append("HA service warnings were logged on this host")
    for lf in log_findings:
        if lf["dimension"] == "ha":
            score = min(score, 55 if lf["severity"] != "critical" else 30)
            issues.append(lf["observation"].rstrip("."))
    return _dim(score, _status_of_score(score), "; ".join(issues) + "." if issues else f"HA {h.get('ha_role') or 'member'} with peer {h.get('ha_peer') or 'n/a'}; status {h.get('ha_status') or 'healthy'}.")


def _notifications(node: dict[str, Any], notifs: list[dict[str, Any]], keys: set[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    mine = []
    for n in notifs:
        if n.get("status") == "closed":
            continue
        hs = {str(x).lower() for x in ([n.get("host"), n.get("host_ip")] + list(n.get("hosts") or [])) if x}
        if hs & keys:
            mine.append(n)
    if not mine:
        return _dim(100, "healthy", "No open notifications reference this host."), []
    sev = Counter(n.get("severity") for n in mine)
    pen = 30 * sev.get("critical", 0) + 14 * sev.get("high", 0) + 6 * sev.get("medium", 0) + 2 * sev.get("low", 0)
    score = max(15, 100 - min(pen, 85))
    return _dim(score, _status_of_score(score), f"{len(mine)} open notification(s): " + ", ".join(f"{v} {k}" for k, v in sev.most_common()) + "."), mine


def _applications(h: dict[str, Any], apps: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    keys = {str(v).lower() for v in (h.get("hostname"), h.get("ip"), h.get("managed_host_id")) if v}
    mine = [a for a in apps if str(a.get("host") or "").lower() in keys]
    if h.get("role") != "App Host" and not mine:
        return _dim(None, "n/a", "No applications are assigned to this host."), []
    if not mine:
        return _dim(None, "unknown", "This is an App Host but the bundle does not attribute any application instance to it."), []
    bad = [a for a in mine if (a.get("status") or "").lower() in ("error", "degraded", "stopped", "failed") or a.get("issues")]
    sev_n = sum(1 for a in mine for i in (a.get("issues") or []) if i.get("severity") in ("high", "critical"))
    score = max(15, 100 - 28 * sum(1 for a in mine if (a.get("status") or "").lower() in ("error", "failed", "stopped")) - 12 * len(bad) - 10 * sev_n)
    return _dim(score, _status_of_score(score), f"{len(mine)} application(s), {len(bad)} with issues.") , mine


def _license(h: dict[str, Any]) -> dict[str, Any]:
    lic = h.get("licenses") or []
    if not lic:
        return _dim(None, "unknown", "No licence record is attributed to this host.")
    active = [x for x in lic if str(x.get("host_status") or "").lower() != "deleted" and str(x.get("status") or "").lower() != "disabled"]
    if not active:
        return _dim(None, "n/a", "Only disabled licences are recorded for this host.")
    expired = [x for x in active if x.get("expired") and not x.get("perpetual")]
    valid_core = [x for x in active if not x.get("expired")]
    if expired and not valid_core:
        names = ", ".join(sorted({x.get("identity") or "licence" for x in expired}))
        return _dim(20, "critical", f"All licences on this host are expired: {names}.")
    if expired:
        names = ", ".join(sorted({x.get("identity") or "licence" for x in expired}))
        return _dim(75, "warning", f"{len(expired)} licence(s) expired ({names}); {len(valid_core)} valid.")
    return _dim(100, "healthy", f"{len(active)} licence(s) valid.")


def _eps(h: dict[str, Any], logs: dict[str, Any] | None, node: dict[str, Any]) -> dict[str, Any] | None:
    pipe = (logs or {}).get("pipeline") or {}
    s = pipe.get("ecs_ep") or pipe.get("ecs_ec") or pipe.get("ecs_ec_ingress")
    if s:
        d = {"average": round(s["average"], 2), "peak": round(s["peak"], 2), "current": round(s["current"], 2), "window": f"{s.get('window_start')} - {s.get('window_end')}",
             "hours": s.get("window_hours"), "source": f"pipeline_performance_{s.get('kind')}.csv ({s.get('column')})"}
        thr = pipe.get("ecs_ec") or pipe.get("ecs_ec_ingress")
        if thr and thr.get("throttles_total"):
            d["throttles"] = thr["throttles_total"]
        return d
    e = (logs or {}).get("eps_log")
    if e:
        return {**{k: round(e[k], 2) for k in ("average", "peak", "current")}, "window": None, "hours": None, "source": e["source"]}
    if node.get("eps"):
        return {"average": None, "peak": None, "current": round(node["eps"], 2), "window": None, "hours": None, "source": "deployment / log-source rate"}
    return None


# ------------------------------------------------------------------------------------------------ recommendations / correlation
def _reco(host: str, issue: str, recommendation: str, reason: str, severity: str, dim: str) -> dict[str, Any]:
    return {"host": host, "issue": issue, "recommendation": recommendation, "reason": reason, "severity": severity, "dimension": dim}


def _correlate(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Host-level conclusions from independent signals that agree - never from one signal alone."""
    out: list[dict[str, Any]] = []
    cpu, mem, siz = rec["cpu_data"], rec["memory_data"], rec.get("sizing") or {}
    eps = rec.get("eps") or {}
    hot_cpu = cpu.get("measured") and ((cpu.get("p95") or 0) >= 85 or cpu["avg"] >= 85)
    hot_mem = mem.get("measured") and (mem.get("avg", 0) >= 85 or mem.get("pressure"))
    sz_cpu = siz.get("cpu", {}).get("status") in ("below_recommendation", "below_minimum")
    sz_ram = siz.get("ram", {}).get("status") in ("below_recommendation", "below_minimum")
    cats = rec["log_categories"]
    sig = []
    if hot_cpu:
        sig.append(f"CPU {cpu['avg']:.0f}% average / {_fmt(cpu.get('p95'))}% p95")
    if hot_mem:
        sig.append(f"memory {mem['avg']:.0f}%" + (" with active swap-out" if mem.get("pressure") else ""))
    if eps.get("peak"):
        sig.append(f"peak EPS {eps['peak']:,.0f}")
    if (hot_cpu or hot_mem) and (sz_cpu or sz_ram):
        below = []
        if sz_cpu:
            below.append(f"CPU {_fmt(siz['cpu']['actual'])} vs IBM {_fmt(siz['cpu']['rec'])}")
        if sz_ram:
            below.append(f"RAM {_fmt(siz['ram']['actual'])} GB vs IBM {_fmt(siz['ram']['rec'])} GB")
        role = rec["role_name"]
        out.append({"severity": "high", "conclusion": f"Likely undersized {role} causing sustained resource contention.",
                    "evidence": f"{'; '.join(sig)}; IBM sizing below recommendation ({'; '.join(below)})."})
    elif hot_cpu or hot_mem:
        out.append({"severity": "medium", "conclusion": "Resource saturation is not explained by allocation: the host meets IBM sizing, so look for workload growth, a runaway process or a noisy neighbour.",
                    "evidence": "; ".join(sig) + "."})
    if cats.get("backlog") and (hot_cpu or hot_mem):
        out.append({"severity": "high", "conclusion": "Event backlog is consistent with resource exhaustion on this host.", "evidence": f"{cats['backlog']['count']} backlog/dropped-event entries alongside {', '.join(sig)}."})
    if cats.get("connectivity") and rec["deployment_data"].get("failing"):
        out.append({"severity": "high", "conclusion": "Connection-refused errors are consistent with managed-tunnel failures: remote services cannot be reached through the tunnels that are down.",
                    "evidence": f"{cats['connectivity']['count']:,} connection errors and {rec['deployment_data']['failing']} failing tunnel(s)."})
    if cats.get("token") and cats.get("hostcontext"):
        out.append({"severity": "high", "conclusion": "Token authentication failures are the likely cause of the hostcontext errors on this host.",
                    "evidence": f"{cats['token']['count']} token errors and {cats['hostcontext']['count']} hostcontext errors."})
    return out


def _recommendations(rec: dict[str, Any]) -> list[dict[str, Any]]:
    name, out = rec["hostname"], []
    cpu, mem, siz = rec["cpu_data"], rec["memory_data"], rec.get("sizing") or {}
    if cpu.get("measured") and ((cpu.get("p95") or 0) >= 85 or cpu["avg"] >= 85):
        sc = siz.get("cpu") or {}
        if sc.get("status") in ("below_recommendation", "below_minimum"):
            out.append(_reco(name, "High CPU utilisation", f"Increase CPU allocation from {_fmt(sc['actual'])} to at least {_fmt(sc['rec'])} cores (IBM QRadar {rec.get('ibm_version') or ''} suggested size).".replace("  ", " "),
                             f"95th percentile CPU = {_fmt(cpu.get('p95'))}% and the allocation is below the IBM recommendation.", "high", "cpu"))
        else:
            out.append(_reco(name, "High CPU utilisation", "Identify the top CPU consumers (see Performance) and review rule/search load before adding CPU.",
                             f"95th percentile CPU = {_fmt(cpu.get('p95'))}% although the allocation meets IBM guidance.", "medium", "cpu"))
    if mem.get("measured") and (mem.get("avg", 0) >= 85 or mem.get("pressure")):
        sr = siz.get("ram") or {}
        why = f"Memory averages {mem['avg']:.0f}%" + (" with active swap-out" if mem.get("pressure") else "")
        if sr.get("status") in ("below_recommendation", "below_minimum"):
            out.append(_reco(name, "Memory pressure", f"Increase memory from {_fmt(sr['actual'])} GB to at least {_fmt(sr['rec'])} GB and reserve it in the hypervisor.", why + "; allocation is below the IBM recommendation.", "high", "memory"))
        else:
            out.append(_reco(name, "Memory pressure", "Review memory consumers (tomcat, ecs, PostgreSQL, applications) and swap activity.", why + ".", "medium", "memory"))
    for r in rec["storage_rows"]:
        if r["level"] >= 1 and r["key"]:
            tr = r.get("trend") or {}
            eta = f" At the observed growth the filesystem fills in about {tr['days_to_full']:.0f} days." if tr.get("days_to_full") else ""
            out.append(_reco(name, f"Disk usage high on {r['mount']}", f"Free or extend {r['mount']} (currently {r['use_pct']:.0f}% used, {r['free_gb']:.0f} GB free of {r['size_gb']:.0f} GB); review retention and cleanup jobs.",
                             f"{r['mount']} is {r['use_pct']:.0f}% full.{eta}", "critical" if r["level"] >= 3 else "high" if r["level"] == 2 else "medium", "storage"))
    for s in rec["service_rows"]:
        if s["status"] == "critical":
            out.append(_reco(name, f"Service {s['service']} failing", f"Check `systemctl status {SERVICE_UNIT.get(s['service'], s['service'])}` and the journal on {name}; restore the service.", s["reason"] or "systemd reports failures.", "critical", "services"))
        elif s["status"] == "warning" and s["restarts"]:
            out.append(_reco(name, f"Service {s['service']} restarted", f"Review why {s['service']} restarted on {name} (log around {(s['restart_times'] or [''])[-1][:16]}).", s["reason"] or "Restarts observed.", "medium", "services"))
    dep = rec["deployment_data"]
    if dep.get("failing"):
        out.append(_reco(name, "Managed tunnels failing", f"Restore the managed tunnels on {name}: check the tunnel_manager/managed-tunnel units, SSH reachability and the 'resources' failure cause.",
                         f"{dep['failing']} of {dep['units']} tunnels failing ({dep['failures']:,} failures).", "high", "deployment"))
    for lf in rec["log_findings"]:
        if lf["category"] in ("token", "deployment", "replication", "synchronization", "postgresql", "oom") and lf["severity"] in ("high", "critical"):
            out.append(_reco(name, lf["label"], f"Investigate the {lf['label'].lower()} on {name}; start with: \"{lf['sample'][:120]}\".", lf["observation"], lf["severity"], lf["dimension"]))
    sz = siz.get("storage") or {}
    if sz.get("status") in ("below_recommendation", "below_minimum") and not any(r["dimension"] == "storage" for r in out):
        out.append(_reco(name, "Storage below IBM guidance", sz.get("detail") or "Extend storage to the IBM minimum.", "IBM sizing guidance for this role.", "medium", "storage"))
    if rec["license_data"]["score"] is not None and rec["license_data"]["score"] <= 40:
        out.append(_reco(name, "Licence expired", "Apply a valid licence to this host.", rec["license_data"]["summary"], "high", "license"))
    seen, uniq = set(), []
    for r in sorted(out, key=lambda x: -SEV_RANK[x["severity"]]):
        k = (r["issue"], r["recommendation"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq


def _timeline(rec: dict[str, Any]) -> list[dict[str, Any]]:
    ev = []
    for s in rec["service_rows"]:
        for t in (s["restart_times"] or []):
            if t:
                ev.append({"ts": t, "event": f"{s['service']} restarted", "severity": "medium", "kind": "service"})
        if s["status"] == "critical" and s.get("last_seen"):
            ev.append({"ts": s["last_seen"], "event": f"{s['service']} failing: {s['reason']}", "severity": "high", "kind": "service"})
    for lf in rec["log_findings"]:
        if lf.get("first"):
            ev.append({"ts": lf["first"], "event": f"First {lf['label'].lower()} ({lf['count']:,} in total)", "severity": lf["severity"], "kind": "log"})
        pd = lf.get("peak_day")
        if pd and lf["count"] >= 100 and pd["date"] != (lf.get("first") or "")[:10]:
            ev.append({"ts": pd["date"] + "T00:00:00+00:00", "event": f"{lf['label']} peaked ({pd['count']:,} on the day)", "severity": lf["severity"], "kind": "log"})
    dep = rec["deployment_data"]
    if dep.get("first"):
        ev.append({"ts": dep["first"], "event": f"Managed tunnels began failing ({dep['failing']} of {dep['units']})", "severity": "high", "kind": "deployment"})
    for k, v in (rec.get("os_events") or {}).items():
        if v.get("first"):
            ev.append({"ts": v["first"], "event": f"OS event: {k.replace('_', ' ')} ({v['count']}x)", "severity": "high", "kind": "os"})
    cpu = rec["cpu_data"]
    if cpu.get("measured") and cpu.get("saturation_pct", 0) >= 5 and rec.get("cpu_peak_ts"):
        ev.append({"ts": rec["cpu_peak_ts"], "event": f"CPU exceeded 90% (peak {cpu['peak']:.0f}%)", "severity": "high", "kind": "cpu"})
    return sorted(ev, key=lambda e: e["ts"])


def _cpu_peak_ts(perf: dict[str, Any] | None) -> str | None:
    series = ((perf or {}).get("series") or {}).get("cpu") or []
    best = max(series, key=lambda p: p.get("used_max") or p.get("used") or 0, default=None)
    return best.get("ts") if best and (best.get("used_max") or 0) >= 90 else None


# ------------------------------------------------------------------------------------------------ entry point
def analyse_hosts(*, topo: dict[str, Any] | None, perf_hosts: dict[str, Any] | None, host_logs: dict[str, Any] | None, notifications: dict[str, Any] | None,
                  applications_raw: list[dict[str, Any]] | None, licensing: dict[str, Any] | None, sizing: dict[str, Any] | None,
                  checks: list[dict[str, Any]] | None, mh_rows: list[dict[str, Any]] | None = None, as_of: datetime | None = None) -> dict[str, Any]:
    topo = topo or {}
    perf_hosts, host_logs = perf_hosts or {}, host_logs or {}
    notifs = (notifications or {}).get("items", [])
    sizing = sizing or {}
    size_by = {str(h["hostname"]).lower(): h for h in sizing.get("hosts", [])}
    discovered = discover(topo, perf_hosts, host_logs, licensing or {}, mh_rows or [], {})
    hosts: list[dict[str, Any]] = []
    for h in discovered:
        node, perf, logs = h["node"], h["perf"], h["logs"]
        name = str(h["hostname"])
        keys = {str(v).lower() for v in (h.get("hostname"), h.get("ip"), h.get("managed_host_id")) if v}
        cpu_d, cpu_data = _cpu(perf, node.get("cpu_cores"))
        mem_d, mem_data = _memory(perf, node.get("memory_bytes"))
        sto_d, sto_rows = _storage(perf)
        svc_d, svc_rows = _services(h)
        lfs, _ = _log_findings(logs, name)
        dep_d, dep_data = _deployment(h, logs, checks or [], lfs)
        ha_d = _ha(h, logs, lfs)
        not_d, my_notifs = _notifications(node, notifs, keys)
        app_d, my_apps = _applications(h, applications_raw or [])
        lic_d = _license(h)
        lowering: dict[int, list[str]] = {}
        for lf in sorted(lfs, key=lambda x: -SEV_RANK[x["severity"]]):   # log categories lower the dimension they belong to
            d = {"memory": mem_d, "storage": sto_d, "services": svc_d}.get(lf["dimension"])
            if d and d["score"] is not None and lf["severity"] in ("high", "critical"):
                cap = 45 if lf["severity"] == "high" else 30
                if d["score"] > cap:
                    d["score"], d["status"] = cap, _status_of_score(cap)
                lowering.setdefault(id(d), []).append(f"{lf['label']} ({lf['count']:,})")
        for d in (mem_d, sto_d, svc_d):
            if id(d) in lowering:
                base = d["summary"].replace("All expected services show activity and no failures.", "All expected services show activity.")
                d["summary"] = f"{base} Lowered by log errors: {', '.join(lowering[id(d)])}."
        if svc_d["score"] is None and lfs:
            worst = max(lfs, key=lambda x: SEV_RANK[x["severity"]])
            svc_d = _dim(45 if worst["severity"] in ("high", "critical") else 75, "warning", f"{len(lfs)} error categories in the logs; no service state data.")
        dims = {"cpu": cpu_d, "memory": mem_d, "storage": sto_d, "deployment": dep_d, "notifications": not_d, "applications": app_d, "ha": ha_d, "license": lic_d, "services": svc_d}
        scored = {k: v for k, v in dims.items() if v["score"] is not None}
        wsum = sum(WEIGHTS[k] for k in scored)
        score = round(sum(v["score"] * WEIGHTS[k] for k, v in scored.items()) / wsum) if wsum else None
        # a single failing dimension must not be averaged away: the host cannot score better than its worst dimension + 40
        if score is not None and scored:
            score = min(score, min(v["score"] for v in scored.values()) + 40)
        worst_dim = min(scored.values(), key=lambda v: v["score"], default=None)
        crit_dims = [k for k, v in scored.items() if v["score"] < 50]
        warn_dims = [k for k, v in scored.items() if 50 <= v["score"] < 80]
        status = ("critical" if (score is not None and score < 60) or crit_dims else "warning" if (score is not None and score < 80) or warn_dims else "healthy") if score is not None else "unknown"
        limited = h["bundle"] == "not_collected"
        if limited and status == "healthy":                       # no CPU/memory/storage/log evidence: never certify a host as healthy or give it a number
            status, score = "unknown", None
        sz = size_by.get(name.lower())
        eps = _eps(h, logs, node)
        cats = {c["category"]: c for c in lfs}
        rec: dict[str, Any] = {
            "hostname": name, "ip": h["ip"], "role": h["role"], "role_name": h["role_name"], "host_id": h["host_id"], "managed_host_id": h["managed_host_id"],
            "version": h["version"], "appliance_type": h["appliance_type"], "components": h["components"], "console": h["console"],
            "ha_role": h["ha_role"], "ha_peer": h["ha_peer"], "ha_status": h["ha_status"], "platform": (node.get("virtualization") or {}).get("platform") or (sz or {}).get("platform_label"),
            "hypervisor": (node.get("virtualization") or {}).get("hypervisor") or "Unable to Determine", "virtualization": node.get("virtualization") or None,
            "virtualization_technology": (node.get("virtualization") or {}).get("virtualization_technology"),
            "hardware_class": (node.get("virtualization") or {}).get("hardware_class"), "cpu_topology": (node.get("virtualization") or {}).get("cpu_topology"),
            "bundle": h["bundle"], "hardware": {"cpu": node.get("cpu_cores"), "ram_gb": round(node["memory_bytes"] / 1e9, 1) if node.get("memory_bytes") else None,
                                                 "disk_gb": round(node["disk_bytes"] / 1e9, 1) if node.get("disk_bytes") else None},
            "dimensions": dims, "score": score, "status": status, "weakest": next((k for k, v in scored.items() if v is worst_dim), None),
            "cpu_data": cpu_data, "memory_data": mem_data, "storage_rows": sto_rows, "service_rows": svc_rows, "deployment_data": dep_data, "license_data": lic_d,
            "log_findings": lfs, "log_categories": cats, "log_window": (logs or {}).get("window"), "log_levels": (logs or {}).get("levels"), "eps": eps,
            "notifications": [{k: n.get(k) for k in ("id", "severity", "message", "count", "last_seen")} for n in my_notifs[:12]],
            "applications": [{k: a.get(k) for k in ("name", "version", "status", "restart_count", "memory_pct")} for a in my_apps],
            "sizing": {"cpu": (sz or {}).get("cpu"), "ram": (sz or {}).get("ram"), "storage": (sz or {}).get("storage"), "status": (sz or {}).get("status"),
                       "tier": (sz or {}).get("tier", {}).get("label")} if sz else None, "ibm_version": (sizing.get("version") or {}).get("ibm_table"),
            "os_events": (logs or {}).get("os") or {}, "cpu_peak_ts": _cpu_peak_ts(perf), "data_sources": {
                "performance": bool(perf), "logs": bool(logs), "log_files": ((logs or {}).get("files") or {}).get("logs", [])}}
        rec["correlations"] = _correlate(rec)
        rec["recommendations"] = _recommendations(rec)
        rec["timeline"] = _timeline(rec)
        crit = [{"title": lf["label"], "detail": lf["observation"], "dimension": lf["dimension"]} for lf in lfs if lf["severity"] in ("critical", "high")]
        crit += [{"title": f"{DIM_LABEL[k]} {_status_word(v)}", "detail": v["summary"], "dimension": k} for k, v in scored.items() if v["score"] < 50 and k not in {c["dimension"] for c in crit}]
        warn = [{"title": lf["label"], "detail": lf["observation"], "dimension": lf["dimension"]} for lf in lfs if lf["severity"] in ("medium", "low")]
        warn += [{"title": f"{DIM_LABEL[k]} {_status_word(v)}", "detail": v["summary"], "dimension": k} for k, v in scored.items() if 50 <= v["score"] < 80 and k not in {c["dimension"] for c in warn + crit}]
        rec["critical_findings"], rec["warnings"] = crit, warn
        rec["reasons"] = [c["title"] + ": " + c["detail"] for c in crit[:3]] or [w["title"] + ": " + w["detail"] for w in warn[:3]]
        hosts.append(rec)
    order = {"critical": 0, "warning": 1, "healthy": 2, "unknown": 3}
    hosts.sort(key=lambda r: (r["console"] is False, order[r["status"]], r["score"] if r["score"] is not None else 101))
    return {"available": bool(hosts), "hosts": hosts, "summary": _summary(hosts), "correlations": [{"host": r["hostname"], **c} for r in hosts for c in r["correlations"]],
            "dimensions": [{"key": k, "label": DIM_LABEL[k], "weight": WEIGHTS[k]} for k in DIMENSIONS], "notes": _notes(hosts, topo)}


def _status_word(d: dict[str, Any]) -> str:
    return "critical" if d["score"] < 50 else "needs attention"


def _notes(hosts: list[dict[str, Any]], topo: dict[str, Any]) -> list[str]:
    notes = []
    n_not = [h["hostname"] for h in hosts if h["bundle"] == "not_collected"]
    if n_not:
        notes.append(f"No logs or performance data were collected from {', '.join(n_not)}; those hosts are assessed on deployment, notification, licence and sizing evidence only. "
                     "Include each managed host's get_logs archive to assess it fully.")
    if any(h["dimensions"]["cpu"]["score"] is None for h in hosts if h["bundle"] == "collected"):
        notes.append("Where a dimension shows 'not measured' it is excluded from the host score rather than assumed healthy.")
    return notes


def _summary(hosts: list[dict[str, Any]]) -> dict[str, Any]:
    c = Counter(h["status"] for h in hosts)
    scored = [h for h in hosts if h["score"] is not None]
    problem = sorted([h for h in hosts if h["status"] in ("critical", "warning")], key=lambda h: (h["score"] if h["score"] is not None else 101))
    return {"total": len(hosts), "healthy": c.get("healthy", 0), "warning": c.get("warning", 0), "critical": c.get("critical", 0), "unknown": c.get("unknown", 0),
            "collected": sum(1 for h in hosts if h["bundle"] == "collected"), "average_score": round(sum(h["score"] for h in scored) / len(scored)) if scored else None,
            "lowest_score": min((h["score"] for h in scored), default=None),
            "top_problematic": [{"hostname": h["hostname"], "role": h["role_name"], "score": h["score"], "status": h["status"],
                                 "critical_findings": len(h["critical_findings"]), "warnings": len(h["warnings"]), "reasons": h["reasons"][:2]} for h in problem[:5]]}
