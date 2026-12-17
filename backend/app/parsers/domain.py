"""Normalise raw PostgreSQL table rows into typed domain records.

QRadar's internal schema differs between releases, so every field is resolved through an ordered alias
list.  Anything unresolved stays ``None`` rather than being invented.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any

from app.parsers import logsources as _ls
from app.parsers.common import parse_ts, pick, size_to_bytes, to_bool, to_float, to_int
from app.parsers.tables import Row

log = logging.getLogger(__name__)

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
    # reference data collections
    "reference_data", "reference_set", "reference_table", "reference_map", "reference_map_of_sets",
    # PostgreSQL health views exported by get_logs (DB_Text/q_*.txt)
    "q_db_size", "q_table_size", "q_table_bloat",
    # content extension inventory (Extensions Management) and flow sources, for the application / content recommendation engine
    "content_package", "content_localization", "content_status", "flowsource", "flowsource_type",
    # WinCollect agent management (ale_* = agent lifecycle tables): agent registrations, status codes, destinations and log source mappings
    "ale_client", "ale_client_status", "ale_component_type", "ale_destination", "ale_sensor_device_mapping",
]

# Tables whose authoritative copy lives on the Console.  A get_logs bundle can also nest a managed host's own bundle
# (logs_<host>_<date>_<id>/DB_Dumps) holding a stale local replica; for these tables the Console's rows win.
CONSOLE_AUTHORITATIVE = {
    "license_key", "license_history", "license_pool_allocation", "license", "license_temporary_files", "managedhost", "serverhost", "component",
    "deployed_component", "managedhostcapabilityxref", "removed_deployment_components", "installed_application",
    "installed_application_instance", "guiappframework_docker_config", "reference_data", "reference_set", "reference_table",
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


_ALE_STATUS = {"1": ("disconnected", "No communication"), "2": ("connected", "Running"), "3": ("disconnected", "Stopped"), "4": ("disconnected", "Unavailable")}


def parse_ale_clients(clients: list[Row], mappings: list[Row] | None = None, destinations: list[Row] | None = None) -> dict[str, Any]:
    """WinCollect agent registrations from ``ale_client`` (agent) with the state decoded from ``ale_client.status`` (ale_client_status ids 1-4) and, for associated log sources,
    ``ale_client.logsourceid`` and ``ale_sensor_device_mapping`` (ale_client_id -> sensor_device_id).  Joins use declared foreign keys only.

    Deleted rows and QRadar's template 'default client' placeholder are not agents and are excluded (and counted, never listed)."""
    linked: dict[str, set[str]] = {}
    for m in mappings or []:
        a, d = pick(m, "ale_client_id"), pick(m, "sensor_device_id")
        if a is not None and d is not None:
            linked.setdefault(str(a), set()).add(str(d))
    agents: list[dict[str, Any]] = []
    excluded = {"deleted": 0, "placeholder": 0}
    for r in clients:
        name = str(pick(r, "name", default="")).strip()
        host = str(pick(r, "hostname", default="")).strip()
        version = str(pick(r, "version", default="")).strip()
        if to_bool(pick(r, "deleted")) is True:
            excluded["deleted"] += 1
            continue
        if name.lower() == "default client" or host in ("", "?") and version.upper() in ("", "N/A"):
            excluded["placeholder"] += 1
            continue
        sid = str(pick(r, "status", default=""))
        status, label = _ALE_STATUS.get(sid, ("unknown", "Unknown"))
        beat = parse_ts(pick(r, "last_heartbeat"))
        if sid == "1" and not beat:
            status, label = "unknown", "Unknown"          # a client that never reported has no operational state yet
        enabled = to_bool(pick(r, "enabled"))
        ls_ids = set(linked.get(str(pick(r, "id")), set()))
        if pick(r, "logsourceid") not in (None, "", "\\N"):
            ls_ids.add(str(pick(r, "logsourceid")))
        agents.append({
            "id": str(pick(r, "id")), "name": name or host, "ip": None, "hostname": host or None,
            "version": version if version and version.upper() != "N/A" else None,
            "managed": True, "mode": "managed",           # a row in ale_client is a registration with the QRadar agent management service
            "status": status, "status_label": label, "enabled": enabled, "deployed": to_bool(pick(r, "deployed")),
            "destination": None, "last_checkin": beat, "os": pick(r, "os_version") or None, "config_error": None,
            "log_sources": len(ls_ids), "log_source_ids": sorted(ls_ids), "source": "ale_client",
        })
    return {"agents": agents, "excluded": excluded, "destinations": [str(pick(d, "name", default="")) for d in (destinations or []) if pick(d, "name")]}


def _parse_app_status(raw: Any, restarts: int | None = None) -> str:
    if not raw:
        return "running"
    s = str(raw or "").strip().lower()
    if s in ("running", "up", "started", "active", "deployed", "ok"):
        return "running"
    if s in ("stopped", "exited", "down", "inactive", "disabled", "created"):
        return "stopped"
    if s in ("error", "failed", "failure", "crashed", "dead", "install_failed"):
        return "error"
    if s in ("completed", "complete"):
        return "completed"
    if s in ("installing", "deploying", "creating", "starting", "pending"):
        return "installing"
    if s in ("degraded", "unhealthy", "restarting", "warning", "paused"):
        return "degraded"
    return "running" if "run" in s else ("stopped" if "stop" in s else "unknown")


def parse_qappmanager_text(text: str) -> list[dict[str, Any]]:
    """Parse /opt/qradar/support/qappmanager CLI output or support log files."""
    if not text or not text.strip():
        return []

    text = text.strip()
    # 1. JSON parse attempt
    if text.startswith("[") or text.startswith("{"):
        try:
            j = json.loads(text)
            if isinstance(j, list):
                return [
                    {
                        "id": str(pick(r, "id", "app_id", "application_id", "app-id", default="")),
                        "name": pick(r, "name", "application_name", "app_name", "title"),
                        "version": pick(r, "version", "app_version", "application_version"),
                        "status": _parse_app_status(pick(r, "status", "state", "container_state")),
                        "host": pick(r, "mhn", "managed_host_name", "managed_host", "host"),
                        "memory": pick(r, "memory", "mem", "memory_allocation"),
                        "memory_mb": to_int(re.search(r"(\d+)", str(pick(r, "memory", "mem") or "")).group(1) if re.search(r"(\d+)", str(pick(r, "memory", "mem") or "")) else None),
                    }
                    for r in j if isinstance(r, dict)
                ]
        except Exception:
            pass

    out: list[dict[str, Any]] = []
    lines = [l.strip() for l in text.splitlines() if l.strip()]

    # 2. Key-Value block format
    if any(re.match(r"^Application\s*(?:ID|Name)\s*:", l, re.I) for l in lines):
        cur: dict[str, Any] = {}
        for line in lines:
            m = re.match(r"^([^:]+):\s*(.*)$", line)
            if m:
                k, v = m.group(1).strip().lower(), m.group(2).strip()
                if "id" in k and ("app" in k or "application" in k):
                    if cur.get("name") or cur.get("id"):
                        out.append(cur)
                        cur = {}
                    cur["id"] = v
                elif "name" in k:
                    cur["name"] = v
                elif "version" in k:
                    cur["version"] = v
                elif "status" in k or "state" in k:
                    cur["status"] = _parse_app_status(v)
                elif "host" in k or "mhn" in k:
                    cur["host"] = v
                elif "memory" in k or "mem" in k:
                    cur["memory"] = v
                    mm = re.search(r"(\d+)", v)
                    if mm:
                        cur["memory_mb"] = int(mm.group(1))
        if cur.get("name") or cur.get("id"):
            out.append(cur)
        if out:
            return out

    # 3. Table format (pipe-delimited or whitespace-delimited)
    header_idx = -1
    cols: list[str] = []
    for idx_l, line in enumerate(lines[:15]):
        if re.search(r"(?:App[-_ ]?ID|Application)\b", line, re.I) and re.search(r"(?:Status|State|Version|Memory|MHN|Host)", line, re.I):
            header_idx = idx_l
            if "|" in line:
                cols = [c.strip().lower() for c in line.split("|")]
            else:
                cols = [c.strip().lower() for c in re.split(r"\s{2,}|\t+", line)]
            break

    if header_idx >= 0 and cols:
        for line in lines[header_idx + 1:]:
            if not line or set(line) <= {"-", "=", "+", "|", " "}:
                continue
            if "|" in line:
                parts = [p.strip() for p in line.split("|")]
            else:
                parts = [p.strip() for p in re.split(r"\s{2,}|\t+", line)]
            if len(parts) < min(3, len(cols)):
                continue
            row_dict = dict(zip(cols, parts))
            app_id = pick(row_dict, "app-id", "app_id", "appid", "id", "application id", "app id")
            name = pick(row_dict, "name", "application name", "application", "app name", "app_name")
            ver = pick(row_dict, "version", "ver", "app version", "application version", "app_version")
            status_raw = pick(row_dict, "status", "state", "container status", "health")
            mem = pick(row_dict, "memory", "mem", "memory (mb)", "memory allocation")
            host = pick(row_dict, "mhn", "managed host name", "managed host", "host", "hostname", "node", "node-id")
            if name or app_id:
                mem_mb = None
                if mem:
                    mb_m = re.search(r"(\d+)", str(mem))
                    if mb_m:
                        mem_mb = int(mb_m.group(1))
                        if "mb" not in str(mem).lower() and "gb" not in str(mem).lower():
                            mem = f"{mem_mb} MB"
                out.append({
                    "id": app_id or name,
                    "name": name or f"Application {app_id}",
                    "version": ver if ver and ver != "-" else None,
                    "status": _parse_app_status(status_raw),
                    "status_raw": status_raw,
                    "host": host if host and host != "-" else None,
                    "memory": mem,
                    "memory_mb": mem_mb,
                })
        if out:
            return out

    return out


_I18N_KEY = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
_IMG_VER = re.compile(r"qapp/\d+:(\d+(?:\.\d+)*)")
_NAME_BY_BUNDLE_KEY = {"pulse": "QRadar Pulse"}


def _json_obj(v: Any) -> dict[str, Any]:
    import json
    if isinstance(v, dict):
        return v
    try:
        o = json.loads(v) if v else {}
        return o if isinstance(o, dict) else {}
    except (TypeError, ValueError):
        return {}


def _display_name(*names: Any) -> str | None:
    """App Framework stores some names as resource-bundle keys ('pulse.full_name'); fall back to a readable name for those."""
    cands = [str(n).strip() for n in names if n not in (None, "")]
    for n in cands:
        if not _I18N_KEY.match(n):
            return n
    if cands:
        k = cands[0].split(".")[0]
        return _NAME_BY_BUNDLE_KEY.get(k) or k.replace("_", " ").title()
    return None


def _mem_mb(v: Any) -> int | None:
    """QRadar App Framework memory columns hold whole megabytes ('800'); a value carrying a unit is converted from that unit."""
    if v in (None, ""):
        return None
    s = str(v).strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        n = float(s)
        return int(round(n / 1024 / 1024)) if n >= 1_000_000 else int(n)      # a bare number this large can only be bytes
    b = size_to_bytes(s)
    return int(round(b / 1024 / 1024)) if b is not None else None


def _resolve_host(raw: Any, host_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if raw in (None, ""):
        return None
    k = str(raw).strip().lower()
    for h in host_rows:
        if k in {str(h.get(x) or "").strip().lower() for x in ("id", "hostname", "ip")} - {""}:
            return h
    return None


def parse_applications(apps: list[Row], instances: list[Row], qapp_data: list[dict[str, Any]] | None = None,
                       managed_hosts: list[dict[str, Any]] | None = None, docker: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Join installed_application (definition: manifest, image tag) with installed_application_instance (runtime: status, memory) on
    instance.installed_application_id = application.id, then complete gaps from qappmanager output and docker evidence."""
    host_rows = parse_hosts(list(managed_hosts or []))        # normalises isconsole ('t'/'f') to a real boolean
    active = [h for h in host_rows if not re.search(r"deleted|removed", str(h.get("status") or ""), re.I)]
    uniq: dict[str, dict[str, Any]] = {}
    for h in active:                                           # get_logs dumps often repeat managedhost rows
        uniq.setdefault(str(h.get("id")), h)
    active = list(uniq.values())
    console = next((h for h in active if h.get("isconsole")), None)

    app_idx: dict[str, Row] = {}
    for a in apps or []:
        k = str(pick(a, "id", "application_id", "app_id", "installed_application_id", default=""))
        if k:
            app_idx[k] = a
    qidx = {str(q.get("id")): q for q in (qapp_data or []) if q.get("id")}
    qname = {str(q.get("name") or "").lower(): q for q in (qapp_data or []) if q.get("name")}
    dock_hosts: dict[str, set[str]] = {}                       # app id -> hosts whose docker listing / volumes carry it
    idle_console = False
    for d in docker or []:
        h = _resolve_host(d.get("ip"), active)
        ids = {str(c["app_id"]) for c in d.get("containers") or [] if c.get("app_id")} | {v.split("-", 1)[1] for v in d.get("volumes") or [] if "-" in v}
        for app_id in ids:
            if h:
                dock_hosts.setdefault(app_id, set()).add(h.get("hostname") or h.get("ip") or "")
        if h and console and h.get("id") == console.get("id") and not ids:
            idle_console = True                                # the Console's own app-framework listing exists and holds no containers/volumes
    app_hosts = [h for h in active if str(h.get("appliance_code") or "") == "4000"]      # QRadar appliance code 4000 = App Host
    sole_app_host = app_hosts[0] if idle_console and len(app_hosts) == 1 else None

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_inst: set[str] = set()
    for i, inst in enumerate(instances or []):
        aid = str(pick(inst, "installed_application_id", "application_id", "app_id", "installedapplicationid", default=""))
        iid = str(pick(inst, "id", default=""))
        if iid and iid in seen_inst:                           # duplicated dump rows
            continue
        seen_inst.add(iid)
        seen.add(aid)
        a = app_idx.get(aid, {})
        q = qidx.get(aid) or qidx.get(iid) or qname.get(str(pick(a, "name", default=pick(inst, "name", default=""))).lower())
        out.append(_app_record(f"{aid or iid}-{i}", a, inst, active, sole_app_host, q, sorted(dock_hosts.get(aid, ()))))
    for k, a in app_idx.items():
        if k not in seen:
            out.append(_app_record(k, a, {}, active, sole_app_host, qidx.get(k), sorted(dock_hosts.get(k, ()))))
    known = {str(o["app_id"]) for o in out}
    for q in qapp_data or []:                                  # applications that only qappmanager knows about
        if str(q.get("id")) in known:
            continue
        hr = _resolve_host(q.get("host"), active)
        out.append({
            "id": str(q.get("id") or f"qapp-{len(out) + 1}"), "app_id": str(q.get("id") or ""), "name": _display_name(q.get("name")) or f"Application {q.get('id')}",
            "version": q.get("version"), "version_source": "qappmanager" if q.get("version") else None, "latest_version": None,
            "status": q.get("status") or "unknown", "status_raw": q.get("status"), "task_status": None,
            "host": (hr.get("hostname") or hr.get("ip")) if hr else q.get("host"), "host_source": "qappmanager" if q.get("host") else None,
            "memory_mb": q.get("memory_mb"), "memory": f"{q['memory_mb']} MB" if q.get("memory_mb") is not None else None,
            "memory_source": "qappmanager" if q.get("memory_mb") is not None else None, "memory_pct": None, "last_error": None,
            "installed_on": None, "installed_by": None, "instance_id": None,
        })
    for o in out:                                              # temporary validation trace (DEBUG): name / id / version / memory / source
        log.debug("app-framework: %s | id=%s | version=%s (%s) | memory=%s MB (%s) | host=%s (%s) | status=%s", o["name"], o["app_id"], o.get("version"),
                  o.get("version_source"), o.get("memory_mb"), o.get("memory_source"), o.get("host"), o.get("host_source"), o["status"])
    return out


def _app_error_text(v: Any) -> str | None:
    """installed_application*.errors holds JSON like {"errors":[{"message":...}]}; surface the messages, de-duplicated."""
    if v in (None, ""):
        return None
    o = _json_obj(v)
    msgs = [str(e.get("message")) for e in (o.get("errors") or []) if isinstance(e, dict) and e.get("message")]
    return "; ".join(dict.fromkeys(msgs)) if msgs else str(v)[:300]


def _app_record(rid: str, a: Row, inst: Row, hosts: list[dict[str, Any]] | None = None, sole_app_host: dict[str, Any] | None = None,
                qm: dict[str, Any] | None = None, docker_hosts: list[str] | None = None) -> dict[str, Any]:
    hosts, qm = hosts or [], qm or {}
    manifest = _json_obj(pick(a, "manifest"))
    status_raw = pick(inst, "status", "state", "container_state", "health") or pick(a, "status", "state") or qm.get("status")
    status = _parse_app_status(status_raw) if status_raw else "unknown"
    if status == "completed":
        status = "running"

    # memory (MB): instance (allocated) -> application -> manifest resources -> qappmanager. Never turned into 0 when a value exists.
    mem_mb, mem_src = None, None
    for src, val in (("installed_application_instance.memory", pick(inst, "memory", "memory_mb", "memory_limit", "mem_limit", "memory_limit_bytes")),
                     ("installed_application.memory", pick(a, "memory", "memory_mb")),
                     ("installed_application.manifest.resources.memory", (manifest.get("resources") or {}).get("memory")),
                     ("qappmanager", qm.get("memory_mb"))):
        mem_mb = _mem_mb(val)
        if mem_mb is not None:
            mem_src = src
            break
    mem_used = size_to_bytes(pick(inst, "memory_usage", "mem_usage", "memory_used", "mem_used"))
    mem_pct = to_float(pick(inst, "memory_percent", "mem_percent", "mem_pct"))
    if mem_pct is None and mem_mb and mem_used:
        mem_pct = 100.0 * mem_used / (mem_mb * 1024 * 1024)

    # version: installed_application.version -> manifest -> image tag -> instance -> qappmanager
    tag = _IMG_VER.search(str(pick(a, "image_repo", "image") or ""))
    ver, ver_src = None, None
    for src, val in (("installed_application.version", pick(a, "version", "app_version", "application_version", "manifest_version")),
                     ("installed_application.manifest.version", manifest.get("version")),
                     ("installed_application.image_repo", tag.group(1) if tag else None),
                     ("installed_application_instance.version", pick(inst, "version", "app_version")),
                     ("qappmanager", qm.get("version"))):
        if val not in (None, "") and str(val).strip() not in ("-", "None"):
            ver, ver_src = str(val).strip(), src
            break

    # host: explicit MHN column -> qappmanager -> docker containers/volumes -> the only active App Host when the Console runs no apps. Never a blind default.
    raw_host = pick(inst, "mhn", "managed_host_name", "managed_host", "host", "hostname", "managedhost", "host_ip", "managed_host_id", "node_id")
    host, host_src, host_ip = None, None, None
    mh = _resolve_host(raw_host, hosts)
    if mh:
        host, host_src, host_ip = mh.get("hostname") or mh.get("ip"), "installed_application_instance.mhn", mh.get("ip")
    elif raw_host not in (None, ""):
        host, host_src = str(raw_host), "installed_application_instance"
    if not host and qm.get("host"):
        mh = _resolve_host(qm["host"], hosts)
        host, host_src = (mh.get("hostname") if mh else str(qm["host"])), "qappmanager"
        host_ip = mh.get("ip") if mh else None
    if not host and docker_hosts:
        host, host_src = ", ".join(docker_hosts), "app-framework docker listing"
    if not host and sole_app_host:
        host, host_ip = sole_app_host.get("hostname") or sole_app_host.get("ip"), sole_app_host.get("ip")
        host_src = "inferred: Console app-framework listing is empty and this is the only active App Host"

    err = _app_error_text(pick(inst, "errors", "error", "last_error", "error_message", "status_message", "message") or pick(a, "errors"))
    return {
        "id": rid,
        "name": _display_name(pick(a, "name", "application_name", "app_name", "title"), manifest.get("name"), pick(inst, "name", "application_name", "app_name")) or f"App {rid}",
        "version": ver, "version_source": ver_src,
        "latest_version": pick(a, "latest_version", "available_version", "update_version"),
        "host": host, "host_ip": host_ip, "host_source": host_src,
        "status": status, "status_raw": status_raw, "task_status": pick(inst, "task_status"),
        "memory": f"{mem_mb} MB" if mem_mb is not None else None,
        "memory_mb": mem_mb, "memory_source": mem_src, "memory_pct": mem_pct,
        "uptime": pick(inst, "uptime", "running_for"),
        "last_error": err,
        "disk_used_bytes": size_to_bytes(pick(inst, "disk_usage", "storage_used", "volume_usage")),
        "disk_limit_bytes": size_to_bytes(pick(inst, "disk_limit", "storage_limit", "volume_size")),
        "app_id": str(pick(a, "id", "application_id", "app_id") or pick(inst, "installed_application_id", "application_id") or pick(inst, "id") or ""),
        "instance_id": pick(inst, "id"),
        "installed_by": pick(inst, "installed_by") or pick(a, "installed_by"),
        "installed_on": parse_ts(pick(inst, "installed_on", "created", "create_time", "creation_date", "started_at") or pick(a, "installed_on")),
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
