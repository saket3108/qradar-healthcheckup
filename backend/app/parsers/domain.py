"""Normalise raw PostgreSQL table rows into typed domain records.

QRadar's internal schema differs between releases, so every field is resolved through an ordered alias
list.  Anything unresolved stays ``None`` rather than being invented.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.parsers import logsources as _ls
from app.parsers.common import parse_ts, pick, size_to_bytes, to_bool, to_float, to_int
from app.parsers.tables import Row

WANTED_TABLES = [
    "notification_view", "notification", "managedhost", "managed_host", "sensordevice", "sensordevicetype",
    "sensorprotocol", "sensorprotocolconfig", "installed_application", "installed_application_instance",
    "deployed_component", "license", "licensepool", "license_pool", "license_key", "licensekey", "license_usage",
    "autoupdate", "auto_update", "auto_update_history", "wincollect", "wincollect_agent", "wincollect_agents",
    "wincollect_destination", "host_license", "eps_usage", "eps_history", "fpm_history", "device_eps",
    "log_source_eps", "ha_cluster", "ha_status", "backup_config", "backup_history", "backup",
    # licensing, deployment roles, HA and app framework evidence
    "license_pool_allocation", "license_history", "license_temporary_files", "managedhostcapabilityxref", "serverhost", "component",
    "removed_deployment_components", "guiappframework_docker_config", "ha_pair", "ha_node", "ha_config", "hapair", "hacluster",
    "high_availability", "haoptions",
    # log source -> protocol / DSM / category / collector relationships
    "sensordeviceprotocols", "sensordevicecategory", "sensorprotocolconfigparameters", "sensorprotocolstatus",
]

# Tables whose authoritative copy lives on the Console.  A get_logs bundle can also nest a managed host's own bundle
# (logs_<host>_<date>_<id>/DB_Dumps) holding a stale local replica; for these tables the Console's rows win.
CONSOLE_AUTHORITATIVE = {
    "license_key", "license_history", "license_pool_allocation", "license", "license_temporary_files", "managedhost", "serverhost", "component",
    "deployed_component", "managedhostcapabilityxref", "removed_deployment_components", "installed_application",
    "installed_application_instance", "guiappframework_docker_config",
}
_NESTED_BUNDLE = re.compile(r"(^|/)logs_[^/]+_\d{8}_[0-9A-Za-z]+/")


def is_nested_bundle(rel: str) -> bool:
    return bool(_NESTED_BUNDLE.search(rel))


SEVERITY_MAP = {"critical": "critical", "emergency": "critical", "alert": "critical", "fatal": "critical",
                "error": "high", "err": "high", "high": "high", "major": "high", "warning": "medium",
                "warn": "medium", "medium": "medium", "minor": "low", "low": "low", "notice": "low",
                "info": "info", "information": "info", "informational": "info", "debug": "info"}


def norm_severity(v: Any) -> str:
    if v is None:
        return "medium"
    s = str(v).strip().lower()
    if s.isdigit():
        n = int(s)
        return "critical" if n >= 9 else "high" if n >= 7 else "medium" if n >= 4 else "low" if n >= 2 else "info"
    return SEVERITY_MAP.get(s, "medium")


# ---------------------------------------------------------------------------
_OCTAL_RE = re.compile(r"(?:\\[0-7]{3})+")
_NOT_RE = re.compile(r"\[NOT:(?P<code>\d+)\]")
_LEVEL_RE = re.compile(r"\[(?P<lvl>FATAL|ERROR|WARN(?:ING)?|INFO|DEBUG)\]")
_BRACKET_PREFIX_RE = re.compile(r"^(?:\s*\[[^\[\]]*\](?:\[[^\[\]]*\])*\s*)+")
_STRONG_ERROR = re.compile(r"\b(fail(ed|ure|ures)?|could not|unable to (download|start|connect|read|load)|exception|with errors|encountered an error|cannot|error)\b", re.I)
_STRONG_WARN = re.compile(r"\b(exceeded|above (the )?warning|deprecated|will expire|queue is full|nearing|is expired|has expired|expired)\b", re.I)
_STRONG_INFO = re.compile(r"\b(successfully|completed|back to normal|no longer violates|summary of|new ca certificate)\b", re.I)
_LEVEL_TO_SEV = {"FATAL": "critical", "ERROR": "high", "WARN": "medium", "WARNING": "medium", "INFO": "info", "DEBUG": "info"}


def _decode_octal(m: re.Match[str]) -> str:
    raw = bytes(int(x, 8) for x in re.findall(r"\\([0-7]{3})", m.group(0)))
    return raw.decode("utf-8", errors="replace")


def clean_notification_payload(payload: str) -> tuple[str, str | None, str | None]:
    """Reduce a raw notification payload (syslog line as stored in notification_view) to
    ``(message, qradar_code, level)``.  Handles `\\012`-style octal escapes, syslog headers, logger/thread tags and
    the `[NOT:nnnnnnnnnn][ip/- -] [-/- -]` marker.  Messages that carry no marker are returned unchanged."""
    text = payload or ""
    text = _OCTAL_RE.sub(_decode_octal, text)
    text = re.sub(r"\s+", " ", text).strip()
    lvl = _LEVEL_RE.search(text)
    code = _NOT_RE.search(text)
    msg = text
    if code:
        msg = text[code.end():]
        msg = re.sub(r"^\s*(\[[^\[\]]*\]\s*)+", "", msg).strip()     # [10.0.0.1/- -] [-/- -]
    msg = msg.strip(" \\")
    return msg, (code.group("code") if code else None), (lvl.group("lvl").upper() if lvl else None)


_INFO_OVERRIDE = re.compile(r"^log file name:|support logs have been successfully collected", re.I)


def _infer_severity(level: str | None, msg: str, category_vote: str | None) -> tuple[str, str]:
    """Severity precedence: explicit [LEVEL] token > known informational phrases > QRadar low-level-category consensus
    > message wording > medium."""
    if level:
        return _LEVEL_TO_SEV[level], "payload level"
    if _INFO_OVERRIDE.search(msg):
        return "info", "message wording"
    if category_vote:
        return category_vote, "category consensus"
    if _STRONG_ERROR.search(msg) and not _STRONG_INFO.search(msg):
        return "high", "message wording"
    if _STRONG_WARN.search(msg):
        return "medium", "message wording"
    if _STRONG_INFO.search(msg):
        return "info", "message wording"
    return "medium", "default"


def parse_notifications(rows: list[Row]) -> list[dict[str, Any]]:
    """One record per distinct notification (``qid`` - this is what the QRadar notification pane counts); the
    per-host rows of the same notification are folded into ``hosts`` / ``occurrences``.  Nothing is dropped for being
    old or dismissed - ``status`` is kept as data.  Exact duplicate rows (same id + payload, e.g. the same export
    present twice in a bundle) are collapsed."""
    # QRadar low-level-category -> severity consensus, learnt from rows that carry an explicit [LEVEL] token
    votes: dict[str, Counter] = {}
    for r in rows:
        _, _, lvl = clean_notification_payload(str(pick(r, "payload", "message", "description", default="") or ""))
        cat = pick(r, "lowlevelcategory", "low_level_category")
        if lvl and cat is not None:
            votes.setdefault(str(cat), Counter())[_LEVEL_TO_SEV[lvl]] += 1
    cat_vote = {c: v.most_common(1)[0][0] for c, v in votes.items() if len(v) == 1}     # only when unanimous

    groups: dict[str, dict[str, Any]] = {}
    seen: set[tuple[str, str]] = set()
    for i, r in enumerate(rows):
        raw = str(pick(r, "message", "description", "text", "notification", "notification_text", "payload", default="") or "")
        row_id = str(pick(r, "id", "notification_id", "notificationid", default=i))
        if (row_id, raw) in seen:
            continue
        seen.add((row_id, raw))
        msg, code, lvl = clean_notification_payload(raw)
        cat = pick(r, "lowlevelcategory", "low_level_category")
        explicit = pick(r, "severity", "sev", "level", "priority", "notification_severity")
        if explicit is not None:
            sev, how = norm_severity(explicit), "severity column"
        else:
            sev, how = _infer_severity(lvl, msg, cat_vote.get(str(cat)) if cat is not None else None)
        ts = parse_ts(pick(r, "create_time", "created", "creationdate", "creation_date", "creation_time", "time", "timestamp",
                           "last_time", "notification_time", "first_time", "creationtime"))
        host_ip = pick(r, "ip", "host_ip", "hostip", "ipaddress", "managed_host_ip")
        host_ip = None if host_ip in ("-", "") else host_ip
        closed = bool(to_bool(pick(r, "closed", "is_closed", "dismissed", "resolved")))
        qid = pick(r, "qid", "notification_id", "notificationid")
        key = f"q{qid}" if qid is not None else f"row{i}"
        count = to_int(pick(r, "count", "occurrences", "event_count", "codecount"), 1) or 1
        g = groups.get(key)
        if g is None:
            g = groups[key] = {
                "id": str(qid) if qid is not None else row_id, "row_ids": [], "severity": sev,
                "severity_raw": lvl or (str(explicit) if explicit is not None else None), "severity_source": how,
                "timestamp": ts, "first_seen": ts, "last_seen": parse_ts(pick(r, "last_time", "last_occurrence", "lasttime", "updated")) or ts,
                "status": "closed" if closed else str(pick(r, "status", "state", default="open")).lower(),
                "message": msg, "raw": raw[:1500], "qradar_code": code,
                "host": pick(r, "host", "hostname", "managed_host", "managedhost", "source_host", "host_name", "qradar_host"),
                "host_ip": host_ip, "hosts": [], "component": pick(r, "component", "source", "module", "process", "app", "origin"),
                "type": pick(r, "type", "notification_type", "category", "message_id", "msgid", "code") or code,
                "low_level_category": str(cat) if cat is not None else None, "count": 0, "occurrences": 0,
            }
        g["row_ids"].append(row_id)
        g["occurrences"] += 1
        g["count"] += count
        if host_ip and host_ip not in g["hosts"]:
            g["hosts"].append(host_ip)
        if ts and (g["timestamp"] is None or ts > g["timestamp"]):
            g["timestamp"] = g["last_seen"] = ts            # most recent occurrence
        if ts and (g["first_seen"] is None or ts < g["first_seen"]):
            g["first_seen"] = ts
        if not closed and g["status"] == "closed":
            g["status"] = "open"                              # any live occurrence keeps the notification open
        if g["message"] == "" and msg:
            g["message"] = msg
    out = list(groups.values())
    for g in out:
        g["host"] = g["host"] or (g["hosts"][0] if g["hosts"] else None)
    return out


_LOG_NOT_RE = re.compile(r"^(?P<ts>[A-Z][a-z]{2}\s+\d+\s[\d:]{8})\s.*?\[NOT:(?P<code>\d+)\](?:\[(?P<ip>\d{1,3}(?:\.\d{1,3}){3})/)?")


def notification_rows_from_log(text: str, source: str = "", max_codes: int = 500) -> list[dict[str, Any]]:
    """Fallback extraction: rebuild ``notification_view``-shaped rows from ``[NOT:nnnnnnnnnn]`` lines in qradar.log /
    qradar.error.  One row per distinct (code, message, host) with the *latest* timestamp seen and an occurrence count -
    the host written in the ``[ip/- -]`` marker is kept so identical text raised for different hosts stays apart."""
    seen: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for line in text.splitlines():
        if "[NOT:" not in line:
            continue
        m = _LOG_NOT_RE.match(line)
        if not m:
            continue
        msg, code, _ = clean_notification_payload(line)
        key = (m.group("code"), msg[:160], m.group("ip"))
        row = seen.get(key)
        if row is None:
            if len(seen) >= max_codes:
                continue
            seen[key] = {"qid": f"{m.group('code')}:{len(seen)}", "payload": line, "creationdate": m.group("ts"),
                         "codecount": 1, "dismissed": "f", "hostip": m.group("ip"), "_source": source}
        else:
            row["codecount"] += 1
            row["creationdate"] = m.group("ts")
    return list(seen.values())


def notification_log_evidence(text: str, into: dict[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """Index the ``[NOT:nnnnnnnnnn]`` lines of qradar.log / qradar.error as ``"code|message[:160]" -> {hosts, count}``.
    The deduplication service uses it to corroborate which host a notification was raised for."""
    ev = into if into is not None else {}
    for line in text.splitlines():
        if "[NOT:" not in line:
            continue
        m = _LOG_NOT_RE.match(line)
        if not m:
            continue
        msg, _, _ = clean_notification_payload(line)
        rec = ev.setdefault(f"{m.group('code')}|{msg[:160]}", {"hosts": [], "count": 0})
        rec["count"] += 1
        ip = m.group("ip")
        if ip and ip not in rec["hosts"] and len(rec["hosts"]) < 50:
            rec["hosts"].append(ip)
    return ev


# QRadar ``managedhost.appliancetype`` numeric codes that identify a role on their own
_APPLIANCE_ROLE = {"4000": "App Host"}


def _host_role_raw(r: Row) -> Any:
    """Console flag and numeric appliance type first (they are authoritative), then the free-text columns."""
    if str(pick(r, "isconsole", "is_console", default="") or "").strip().lower() in ("t", "true", "1", "yes"):
        return "Console"
    at = pick(r, "appliance_type", "appliancetype", "type", "role", "host_type", "applianceid", "appliance")
    return _APPLIANCE_ROLE.get(str(at).strip(), at) if at is not None else at


def parse_hosts(rows: list[Row]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        out.append({
            "id": str(pick(r, "id", "managed_host_id", "managedhostid", "hostid", "host_id", "mhid", default="")),
            "hostname": pick(r, "hostname", "host_name", "name", "managed_host", "host"),
            "ip": pick(r, "ip", "ipaddress", "ip_address", "address", "primary_ip", "managementip"),
            "role_raw": _host_role_raw(r),
            "isconsole": str(pick(r, "isconsole", "is_console", default="") or "").strip().lower() in ("t", "true", "1", "yes"),
            "status": pick(r, "status", "state", "connection_status"),
            "version": pick(r, "version", "software_version", "qradar_version", "qradarversion"),
            "appliance_code": str(pick(r, "appliance_type", "appliancetype", default="") or "").strip() or None,
            "primary_host": pick(r, "primary_host"), "secondary_host": pick(r, "secondary_host"),
            "haoptions": pick(r, "haoptions"),
            "cpu_cores": to_int(pick(r, "cpu", "cpus", "cpu_count", "cores", "num_cpus")),
            "memory_bytes": size_to_bytes(pick(r, "memory", "ram", "mem_total", "memory_bytes", "total_memory")),
            "disk_bytes": size_to_bytes(pick(r, "disk", "disk_size", "storage", "disk_total")),
            "eps": to_float(pick(r, "eps", "current_eps", "events_per_second")),
            "fpm": to_float(pick(r, "fpm", "current_fpm", "flows_per_minute")),
            "ha_role": pick(r, "ha_role", "harole"), "ha_peer": pick(r, "ha_peer", "peer", "ha_partner"),
            "ha_status": pick(r, "ha_status", "hastatus", "ha_state"),
            "last_seen": parse_ts(pick(r, "last_seen", "last_contact", "last_checkin", "heartbeat")),
            "compressed": to_bool(pick(r, "compression", "compressed")),
        })
    return out


# Log source parsing and protocol discovery live in app.parsers.logsources (re-exported for compatibility)
protocol_group = _ls.protocol_group
parse_log_sources = _ls.parse_log_sources


def parse_wincollect(rows: list[Row]) -> list[dict[str, Any]]:
    out = []
    for i, r in enumerate(rows):
        status_raw = str(pick(r, "status", "state", "connection_status", default="")).lower()
        mode = str(pick(r, "mode", "type", "management", "management_mode", "agent_type", default="")).lower()
        managed = to_bool(pick(r, "managed", "is_managed"))
        if managed is None and mode:
            managed = "stand" not in mode and "unman" not in mode
        if status_raw in ("connected", "ok", "active", "running", "online", "enabled"):
            status = "connected"
        elif status_raw in ("disconnected", "offline", "lost", "inactive", "stopped", "disabled", "unreachable"):
            status = "disconnected"
        elif status_raw in ("error", "failed", "failure"):
            status = "error"
        else:
            status = "unknown"
        out.append({
            "id": str(pick(r, "id", "agent_id", "agentid", default=i)),
            "name": pick(r, "name", "agent_name", "hostname", "host", "computer", "agent", default=f"Agent-{i}"),
            "ip": pick(r, "ip", "ipaddress", "ip_address"),
            "version": pick(r, "version", "agent_version", "wincollect_version"),
            "managed": managed, "mode": "managed" if managed else ("standalone" if managed is False else "unknown"),
            "status": status, "destination": pick(r, "destination", "event_collector", "managed_host", "target", "ec"),
            "last_checkin": parse_ts(pick(r, "last_checkin", "last_contact", "last_seen", "last_heartbeat", "lastcheckin")),
            "os": pick(r, "os", "operating_system"),
            "config_error": pick(r, "config_error", "last_error", "error", "error_message"),
            "log_sources": to_int(pick(r, "log_sources", "sources", "device_count")),
        })
    return out


def _parse_app_status(raw: Any, restarts: int | None = None) -> str:
    s = str(raw or "").strip().lower()
    if s in ("running", "up", "started", "active", "deployed", "ok"):
        return "running"
    if s in ("stopped", "exited", "down", "inactive", "disabled", "created"):
        return "stopped"
    if s in ("error", "failed", "failure", "crashed", "dead", "install_failed"):
        return "error"
    if s in ("degraded", "unhealthy", "restarting", "warning", "paused", "starting", "installing", "pending"):
        return "degraded"
    return "unknown"


def parse_applications(apps: list[Row], instances: list[Row]) -> list[dict[str, Any]]:
    app_idx: dict[str, Row] = {}
    for a in apps:
        k = str(pick(a, "id", "application_id", "app_id", "installed_application_id", default=""))
        app_idx[k] = a
    out: list[dict[str, Any]] = []
    seen_apps: set[str] = set()
    for i, inst in enumerate(instances):
        aid = str(pick(inst, "installed_application_id", "application_id", "app_id", "installedapplicationid", default=""))
        a = app_idx.get(aid, {})
        seen_apps.add(aid)
        out.append(_app_record(f"{aid}-{i}", a, inst))
    for k, a in app_idx.items():
        if k not in seen_apps:
            out.append(_app_record(k, a, {}))
    return out


def _app_record(rid: str, a: Row, inst: Row) -> dict[str, Any]:
    restarts = to_int(pick(inst, "restart_count", "restarts", "restartcount", "restart"), 0) or 0
    status_raw = pick(inst, "status", "state", "container_state", "health") or pick(a, "status", "state")
    mem_limit = size_to_bytes(pick(inst, "memory_limit", "mem_limit", "memory_limit_bytes", "memory"))
    mem_used = size_to_bytes(pick(inst, "memory_usage", "mem_usage", "memory_used", "mem_used"))
    mem_pct = to_float(pick(inst, "memory_percent", "mem_percent", "mem_pct"))
    if mem_pct is None and mem_limit and mem_used:
        mem_pct = 100.0 * mem_used / mem_limit
    return {
        "id": rid,
        "name": pick(a, "name", "application_name", "app_name", "title") or pick(inst, "name", "application_name", "app_name", default="Unknown App"),
        "version": pick(a, "version", "app_version", "application_version") or pick(inst, "version"),
        "latest_version": pick(a, "latest_version", "available_version", "update_version"),
        "host": pick(inst, "managed_host", "host", "hostname", "managedhost", "host_ip", "managed_host_id", "managed_host_name"),
        "status": _parse_app_status(status_raw),
        "status_raw": status_raw,
        "cpu_pct": to_float(pick(inst, "cpu_usage", "cpu_percent", "cpu", "cpu_pct")),
        "memory_pct": mem_pct, "memory_used_bytes": mem_used, "memory_limit_bytes": mem_limit,
        "restart_count": restarts,
        "uptime": pick(inst, "uptime", "running_for"),
        "last_error": pick(inst, "error", "last_error", "error_message", "status_message", "message"),
        "disk_used_bytes": size_to_bytes(pick(inst, "disk_usage", "storage_used", "volume_usage")),
        "disk_limit_bytes": size_to_bytes(pick(inst, "disk_limit", "storage_limit", "volume_size")),
        "app_id": pick(a, "application_id", "app_id", "id"),
        "created": parse_ts(pick(inst, "created", "create_time", "creation_date", "started_at")),
    }


def parse_licenses(rows: list[Row]) -> dict[str, Any]:
    """Aggregate license rows into EPS / FPM / App Framework entitlement."""
    lic: dict[str, Any] = {"eps_licensed": None, "fpm_licensed": None, "apps_licensed": None, "expiry": None,
                           "type": None, "rows": len(rows), "hosts": []}
    for r in rows:
        txt = " ".join(str(v) for v in r.values() if v is not None).lower()
        val = to_float(pick(r, "value", "limit", "licensed", "max", "capacity", "allowed", "entitlement"))
        kind = str(pick(r, "type", "name", "key", "metric", "license_type", "resource", default="")).lower()
        if val is None:
            for key, aliases in (("eps_licensed", ("eps", "events_per_second", "max_eps", "licensed_eps")),
                                 ("fpm_licensed", ("fpm", "flows_per_minute", "max_fpm", "licensed_fpm"))):
                for a in aliases:
                    v = to_float(r.get(a))
                    if v is not None:
                        lic[key] = (lic[key] or 0) + v
            continue
        if re.search(r"\beps\b|events?[_ ]per[_ ]sec", kind) or kind == "eps":
            lic["eps_licensed"] = (lic["eps_licensed"] or 0) + val
        elif re.search(r"\bfpm\b|flows?[_ ]per[_ ]min", kind) or kind == "fpm":
            lic["fpm_licensed"] = (lic["fpm_licensed"] or 0) + val
        elif re.search(r"app|framework|container", kind):
            lic["apps_licensed"] = val
        exp = pick(r, "expiry", "expires", "expiration", "expiration_date", "expire_date", "valid_until")
        if exp and not lic["expiry"]:
            lic["expiry"] = parse_ts(exp)
        t = pick(r, "license_type", "edition", "product")
        if t and not lic["type"]:
            lic["type"] = t
        _ = txt
    return lic


def parse_usage_history(rows: list[Row], metric: str) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        ts = parse_ts(pick(r, "ts", "time", "timestamp", "date", "day", "created", "period"))
        val = to_float(pick(r, metric, "value", "avg", "average", "current", "count"))
        peak = to_float(pick(r, f"peak_{metric}", f"max_{metric}", "peak", "max", "maximum"))
        if ts and val is not None:
            out.append({"ts": ts, "value": val, "peak": peak if peak is not None else val})
    out.sort(key=lambda x: x["ts"])
    return out


def parse_autoupdate(rows: list[Row], text: str = "") -> dict[str, Any]:
    info: dict[str, Any] = {"current_version": None, "latest_version": None, "pending_updates": 0, "repo_reachable": None,
                            "last_run": None, "last_status": None, "history": [], "errors": []}
    for r in rows:
        status = str(pick(r, "status", "result", "state", default="")).lower()
        entry = {"ts": parse_ts(pick(r, "time", "timestamp", "date", "run_time", "created", "last_run")),
                 "type": pick(r, "type", "update_type", "name", "package"), "status": status,
                 "version": pick(r, "version", "update_version", "new_version", "package_version"),
                 "message": pick(r, "message", "error", "detail")}
        info["history"].append(entry)
        if any(w in status for w in ("fail", "error")):
            info["errors"].append(entry)
        if any(w in status for w in ("pending", "available", "downloaded", "ready")):
            info["pending_updates"] += 1
        v = pick(r, "installed_version", "current_version")
        if v:
            info["current_version"] = v
        v = pick(r, "latest_version", "available_version")
        if v:
            info["latest_version"] = v
    info["history"].sort(key=lambda x: x["ts"] or "", reverse=True)
    if info["history"]:
        info["last_run"] = info["history"][0]["ts"]
        info["last_status"] = info["history"][0]["status"]
    if text:
        low = text.lower()
        if re.search(r"(unable to|cannot|could not|failed to)\s+(connect|reach|resolve|download)|connection (refused|timed out)|"
                     r"could not resolve host|ssl (error|certificate)|proxy", low):
            info["repo_reachable"] = False
            m = re.search(r"((?:unable to|cannot|could not|failed to)[^\n]{0,160})", text, re.I)
            if m:
                info["errors"].append({"ts": None, "type": "connectivity", "status": "failed", "message": m.group(1).strip(), "version": None})
        elif re.search(r"connect(ed|ion) (ok|success)|downloaded|up to date|no updates", low):
            info["repo_reachable"] = True
        m = re.search(r"(?:current|installed)\s+(?:version|level)[^\d]{0,10}(\d+\.\d+[\w.\-]*)", text, re.I)
        if m and not info["current_version"]:
            info["current_version"] = m.group(1)
        m = re.search(r"(?:latest|available)\s+(?:version|level)[^\d]{0,10}(\d+\.\d+[\w.\-]*)", text, re.I)
        if m and not info["latest_version"]:
            info["latest_version"] = m.group(1)
    if info["repo_reachable"] is None and info["history"]:
        info["repo_reachable"] = not any("connect" in (e.get("message") or "").lower() or "resolve" in (e.get("message") or "").lower()
                                         for e in info["errors"])
    return info
