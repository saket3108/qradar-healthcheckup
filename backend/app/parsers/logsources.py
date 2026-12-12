"""Log source parsing with evidence-based protocol discovery.

QRadar stores a log source in ``sensordevice``.  That table has **no** protocol, type or status text column; the protocol is
reached through a relationship chain::

    sensordevice.spconfig        -> sensorprotocolconfig.id  (spid, configname)
    sensorprotocolconfig.spid    -> sensorprotocol.id        (protocolname, protocoldescription, transmissionprotocol)
    sensordevice.devicetypeid    -> sensordevicetype.id      (devicetypename, devicetypedescription, default_protocol, category)
    sensordevicetype.id          -> sensordeviceprotocols    (documented protocols of the DSM)
    sensordevice.eccomponentid   -> deployed_component.id    -> managedhost  (event collector)

The protocol is never guessed from a display name while a structural link exists.  Every source records *how* its protocol
was found (table, method, confidence) and ``Unknown`` is only assigned after every discovery method has failed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.parsers.common import normalize_coalescing, parse_ts, pick, to_bool, to_float
from app.parsers.tables import Row

# ---------------------------------------------------------------------------------------------------------------------
# Protocol catalogue: (family, regex over "<protocol name> <protocol description>").  First match wins.
# ---------------------------------------------------------------------------------------------------------------------
FAMILY_RULES: list[tuple[str, re.Pattern[str]]] = [(f, re.compile(rx, re.I)) for f, rx in [
    ("WinCollect", r"win\s*collect"),
    ("TLS Syslog", r"tls\s*syslog|syslog.*tls"),
    ("TCP Syslog", r"tcp.*syslog"),
    ("UDP Syslog", r"udp.*syslog"),
    ("Syslog", r"syslog"),
    ("JDBC", r"jdbc"),
    ("SNMP", r"snmp"),
    ("SMB", r"\bsmb"),
    ("SFTP", r"sftp|\bscp\b"),
    ("FTP", r"\bftp"),
    ("Log File", r"log\s*file"),
    ("LEEF", r"\bleef\b"),
    ("CEF", r"\bcef\b"),
    ("OPSEC", r"opsec|\blea\b|check\s*point"),
    ("Cisco eStreamer", r"estreamer|firepower"),
    ("NetFlow", r"netflow|\bnsel\b"),
    ("sFlow", r"\bsflow"),
    ("JFlow", r"\bjflow"),
    ("CloudWatch", r"cloud\s*watch"),
    ("Office365", r"office\s*365|o365|microsoft\s*365"),
    ("Microsoft Graph", r"microsoft\s*graph|ms\s*graph"),
    ("Azure", r"azure|event\s*hub"),
    ("Amazon S3", r"\bs3\b|amazon.*rest"),
    ("AWS", r"\baws\b|amazon"),
    ("Security Directory Server", r"directory\s*server|\bsds\b"),
    ("Raw TCP/UDP", r"raw\s*(tcp|udp)"),
    ("SEM", r"event\s*cre|anomaly\s*detection|\bclassify\b|\bsem\b"),
    ("Universal DSM", r"universal"),
    ("REST API", r"rest\s*api|restapi|http\s*receiver|\bapi\b|\bsoap\b"),
    ("Windows Event Log", r"windows|msrpc|\bwmi\b"),
]]

# Every family the engine can assign, in display order (charts / filters)
FAMILY_ORDER = ["Syslog", "TCP Syslog", "UDP Syslog", "TLS Syslog", "WinCollect", "Windows Event Log", "JDBC", "SNMP", "SMB", "SFTP", "FTP",
                "Log File", "LEEF", "CEF", "REST API", "AWS", "Amazon S3", "CloudWatch", "Azure", "Office365", "Microsoft Graph", "OPSEC",
                "Cisco eStreamer", "NetFlow", "sFlow", "JFlow", "Universal DSM", "Raw TCP/UDP", "Security Directory Server", "SEM"]

COLLECTION_BY_FAMILY = {
    "Syslog": "Push", "TCP Syslog": "Push", "UDP Syslog": "Push", "TLS Syslog": "Push", "WinCollect": "Push", "SNMP": "Push",
    "LEEF": "Push", "CEF": "Push", "NetFlow": "Push", "sFlow": "Push", "JFlow": "Push", "Raw TCP/UDP": "Push", "Universal DSM": "Push",
    "JDBC": "Pull", "SMB": "Pull", "SFTP": "Pull", "FTP": "Pull", "Log File": "Pull", "REST API": "Pull", "AWS": "Pull", "Amazon S3": "Pull",
    "CloudWatch": "Pull", "Azure": "Pull", "Office365": "Pull", "Microsoft Graph": "Pull", "OPSEC": "Pull", "Cisco eStreamer": "Pull",
    "Windows Event Log": "Pull", "Security Directory Server": "Pull", "SEM": "Internal",
}

UNKNOWN = "Unknown"
# protocol names that carry no information about how the device actually sends its events
_NEUTRAL_PROTOCOLS = {"forwarded", "classify"}
_INTERNAL_CATEGORY = re.compile(r"sem\s*/\s*sim", re.I)
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def protocol_family(name: str | None, description: str | None = None) -> str:
    """Family of a protocol name (and optional description).  Unmatched protocols are their own family, never 'Other'."""
    text = f"{name or ''} {description or ''}"
    for fam, rx in FAMILY_RULES:
        if rx.search(text):
            return fam
    return (description or name or UNKNOWN).strip() or UNKNOWN


def protocol_group(protocol: str | None, dsm: str | None = None) -> str:
    """Backwards-compatible helper: family of a protocol name, falling back to the DSM / type text."""
    if protocol:
        fam = protocol_family(protocol)
        if fam != protocol.strip():
            return fam
    if dsm:
        for fam, rx in FAMILY_RULES:
            if rx.search(dsm):
                return fam
    return protocol_family(protocol) if protocol else UNKNOWN


# ---------------------------------------------------------------------------------------------------------------------
@dataclass
class LogSourceRef:
    """Lookup tables used to resolve the relationships of ``sensordevice``."""
    types: dict[str, Row] = field(default_factory=dict)
    protocols: dict[str, Row] = field(default_factory=dict)
    configs: dict[str, Row] = field(default_factory=dict)
    config_params: dict[str, dict[str, str]] = field(default_factory=dict)
    type_protocols: dict[str, list[tuple[str, bool]]] = field(default_factory=dict)
    categories: dict[str, str] = field(default_factory=dict)
    collectors: dict[str, dict[str, str | None]] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)             # table -> first source file
    protocol_by_name: dict[str, str] = field(default_factory=dict)  # lower protocolname -> id

    @property
    def has_relations(self) -> bool:
        return bool(self.protocols or self.types)


_KEYED = {"sensordevicetype", "sensorprotocol", "sensorprotocolconfig", "sensorprotocolconfigparameters", "sensordeviceprotocols", "sensordevicecategory",
          "deployed_component"}


def _sid(v: Any) -> str:
    return "" if v is None else str(v).strip()


def dedupe_rows(rows: list[Row], key: str = "id") -> list[Row]:
    """get_logs exports each table several times (DB_Dumps/*.sql, DB_Text/*.txt and again inside a nested managed-host bundle), and the loader
    concatenates them.  Keep one row per primary key: the first copy seen (the Console's), unless a later copy carries more populated fields."""
    best: dict[str, Row] = {}
    order: list[Any] = []
    for r in rows:
        k = _sid(r.get(key))
        if not k:
            order.append(r)                       # rows without a key cannot be matched: keep them
            continue
        cur = best.get(k)
        if cur is None:
            best[k] = r
            order.append(k)
        elif sum(v not in (None, "") for v in r.values()) > sum(v not in (None, "") for v in cur.values()):
            best[k] = r
    return [best[o] if isinstance(o, str) else o for o in order]


def build_ref(tables: dict[str, list], table_files: dict[str, list[str]] | None = None) -> LogSourceRef:
    ref = LogSourceRef()
    tables = {t: (dedupe_rows(tables.get(t, [])) if t in _KEYED else tables.get(t, [])) for t in set(tables) | _KEYED}
    ref.types = {_sid(r.get("id")): r for r in tables.get("sensordevicetype", []) if _sid(r.get("id"))}
    ref.protocols = {_sid(r.get("id")): r for r in tables.get("sensorprotocol", []) if _sid(r.get("id"))}
    ref.configs = {_sid(r.get("id")): r for r in tables.get("sensorprotocolconfig", []) if _sid(r.get("id"))}
    for r in tables.get("sensorprotocolconfigparameters", []):
        if r.get("name") is not None and r.get("value") is not None:
            ref.config_params.setdefault(_sid(r.get("sensorprotocolconfigid")), {})[str(r["name"]).lower()] = str(r["value"])
    for r in tables.get("sensordeviceprotocols", []):
        ref.type_protocols.setdefault(_sid(r.get("sensordevicetypeid")), []).append((_sid(r.get("sensorprotocolid")), to_bool(r.get("documented")) is not False))
    ref.categories = {_sid(r.get("id")): str(r.get("categoryname") or "") for r in tables.get("sensordevicecategory", [])}
    ref.protocol_by_name = {str(r.get("protocolname") or "").lower(): i for i, r in ref.protocols.items()}
    hosts = {_sid(r.get("id")): r for r in (tables.get("managedhost") or tables.get("managed_host") or [])}
    for r in tables.get("deployed_component", []):
        h = hosts.get(_sid(r.get("managed_host_id")), {})
        ref.collectors[_sid(r.get("id"))] = {"host": pick(h, "hostname", "name"), "ip": pick(h, "ip"), "component": r.get("name")}
    for t, fs in (table_files or {}).items():
        if fs:
            ref.files[t] = fs[0]
    return ref


def _ref_from_legacy(types: dict[str, str] | None, protocols: dict[str, str] | None) -> LogSourceRef:
    ref = LogSourceRef()
    ref.types = {str(k): {"id": k, "devicetypename": v} for k, v in (types or {}).items()}
    ref.protocols = {str(k): {"id": k, "protocolname": v} for k, v in (protocols or {}).items()}
    return ref


# ---------------------------------------------------------------------------------------------------------------------
def _proto_row(ref: LogSourceRef, pid: str) -> Row | None:
    return ref.protocols.get(pid) if pid else None


def _result(row: Row | None, pid: str, *, method: str, table: str, confidence: int, ref: LogSourceRef, source_file: str | None = None,
            params: dict[str, str] | None = None, name: str | None = None, family: str | None = None) -> dict[str, Any]:
    pname = str(pick(row or {}, "protocolname", "name", default=name or "")) if (row or name) else ""
    desc = pick(row or {}, "protocoldescription", default=None)
    desc = str(desc).strip() if desc and str(desc).strip() not in ('""', "") else None
    fam = family or protocol_family(pname, desc)
    display = desc or pname or fam
    p = params or {}
    if fam in ("Log File", "SFTP", "FTP") and p.get("servicetype"):            # Log File Protocol: the transfer service is a config parameter
        svc = p["servicetype"].upper()
        fam = "SFTP" if svc in ("SFTP", "SCP") else "FTP" if svc == "FTP" else fam
        display = f"{display} ({svc})"
    elif p.get("protocol") in ("UDP", "TCP") and fam == "Syslog":
        display = f"{display} ({p['protocol']})"
    tx = pick(row or {}, "transmissionprotocol", default=None)
    return {"protocol": display or fam, "protocol_name": pname or None, "protocol_id": pid or None, "protocol_group": fam,
            "protocol_method": method, "protocol_table": table, "protocol_confidence": confidence,
            "protocol_source_file": source_file or ref.files.get(table.split(" ")[0]),
            "protocol_transport": tx if tx and str(tx) not in ('""', "") else None,
            "collection": COLLECTION_BY_FAMILY.get(fam, "Pull")}


def resolve_protocol(r: Row, ref: LogSourceRef, *, type_name: str | None, type_desc: str | None, category: str | None, internal: bool) -> dict[str, Any]:
    """Discover a log source's protocol using, in order, structural relationships, device type metadata and finally text metadata."""
    tried: list[str] = []
    tid = _sid(pick(r, "devicetypeid", "device_type_id", "typeid", "sensordevicetypeid", default=""))

    # 0. explicit columns (exports that already carry the protocol)
    explicit = pick(r, "protocol", "protocol_name", "protocolname", "sensorprotocol")
    if explicit:
        return _result(None, "", method="explicit column", table="sensordevice.protocol", confidence=100, ref=ref, name=str(explicit),
                       source_file=ref.files.get("sensordevice"))
    pid_col = _sid(pick(r, "protocolid", "protocol_id", "sensorprotocolid", default=""))
    if pid_col and _proto_row(ref, pid_col):
        return _result(_proto_row(ref, pid_col), pid_col, method="explicit protocol id", table="sensordevice.protocolid -> sensorprotocol", confidence=100, ref=ref,
                       source_file=ref.files.get("sensordevice"))

    # 1. spconfig -> sensorprotocolconfig -> sensorprotocol  (authoritative)
    cfg_id = _sid(pick(r, "spconfig", "sp_config", "protocolconfigid", default=""))
    if cfg_id:
        cfg = ref.configs.get(cfg_id)
        spid = _sid(cfg.get("spid")) if cfg else ""
        if cfg and _proto_row(ref, spid):
            return _result(_proto_row(ref, spid), spid, method="protocol configuration", table="sensorprotocolconfig -> sensorprotocol", confidence=100, ref=ref,
                           source_file=ref.files.get("sensorprotocolconfig"), params=ref.config_params.get(cfg_id))
        if cfg_id == "0" and not cfg:       # QRadar's built-in 'default syslog' configuration is always configuration 0
            return _result(_proto_row(ref, "0"), "0", method="built-in default configuration", table="sensordevice.spconfig", confidence=90, ref=ref,
                           name="Syslog", source_file=ref.files.get("sensordevice"))
        tried.append(f"spconfig {cfg_id} not resolvable")
    else:
        tried.append("no protocol configuration (spconfig)")

    # 2. disconnected log collector
    if pick(r, "dlcid") not in (None, "", "-1") and ref.protocol_by_name.get("ibmqradardlc"):
        pid = ref.protocol_by_name["ibmqradardlc"]
        return _result(_proto_row(ref, pid), pid, method="disconnected log collector", table="sensordevice.dlcid -> sensorprotocol", confidence=90, ref=ref,
                       source_file=ref.files.get("sensordevice"))

    # 3. QRadar-internal sources (SIM/SEM components) do not use a collection protocol
    if internal:
        return _result(None, "", method="internal QRadar component", table="sensordevicecategory", confidence=95, ref=ref, name="SEM (internal)", family="SEM",
                       source_file=ref.files.get("sensordevicecategory"))

    # 4. the DSM's default protocol
    t = ref.types.get(tid, {})
    dp = _sid(pick(t, "default_protocol", default=""))
    if dp and _proto_row(ref, dp):
        return _result(_proto_row(ref, dp), dp, method="DSM default protocol", table="sensordevicetype.default_protocol -> sensorprotocol", confidence=85, ref=ref,
                       source_file=ref.files.get("sensordevicetype"))
    tried.append("no default protocol on the DSM")

    # 5. protocols documented for the DSM
    cands = [(p, d) for p, d in ref.type_protocols.get(tid, []) if _proto_row(ref, p) and str(_proto_row(ref, p).get("protocolname", "")).lower() not in _NEUTRAL_PROTOCOLS]
    documented = [p for p, d in cands if d]
    uniq = list(dict.fromkeys(documented or [p for p, _ in cands]))
    if len(uniq) == 1:
        return _result(_proto_row(ref, uniq[0]), uniq[0], method="only protocol supported by the DSM", table="sensordeviceprotocols -> sensorprotocol", confidence=75,
                       ref=ref, source_file=ref.files.get("sensordeviceprotocols"))
    if uniq:
        tried.append(f"{len(uniq)} candidate protocols for the DSM")

    # 6. text metadata of the log source / DSM
    meta = " ".join(str(x) for x in (type_name, type_desc, pick(r, "devicedescription", "description"), pick(r, "devicename", "name")) if x)
    for fam, rx in FAMILY_RULES:
        if fam in ("Windows Event Log", "REST API", "Universal DSM", "OPSEC", "AWS", "SEM"):
            continue                                # too weak to infer a transport from a product name
        if rx.search(meta):
            return _result(None, "", method="log source metadata", table="sensordevice/sensordevicetype text", confidence=60, ref=ref, name=fam, family=fam,
                           source_file=ref.files.get("sensordevice"))
    tried.append("no protocol keyword in name / description / DSM")

    # 7. auto-discovered sources are learned from the incoming syslog stream
    if to_bool(pick(r, "autodiscovered")) is True and ref.protocols.get("0", {}).get("protocolname", "Syslog").lower() == "syslog":
        return _result(_proto_row(ref, "0"), "0", method="auto-discovered from the syslog stream", table="sensordevice.autodiscovered", confidence=65, ref=ref,
                       name="Syslog", source_file=ref.files.get("sensordevice"))
    tried.append("not auto-discovered")

    if type_name and re.search(r"universal", f"{type_name} {type_desc or ''}", re.I):
        return _result(None, "", method="DSM type", table="sensordevicetype", confidence=55, ref=ref, name="Universal DSM", family="Universal DSM",
                       source_file=ref.files.get("sensordevicetype"))
    return {"protocol": UNKNOWN, "protocol_name": None, "protocol_id": None, "protocol_group": UNKNOWN, "protocol_method": "unresolved",
            "protocol_table": None, "protocol_confidence": 0, "protocol_source_file": None, "protocol_transport": None, "collection": None,
            "protocol_unknown_reason": "; ".join(tried)}


# ---------------------------------------------------------------------------------------------------------------------
def _epoch(v: Any) -> str | None:
    """Epoch-ms timestamps use 0 / -1 for 'never'."""
    s = _sid(v)
    if not s:
        return None
    if re.fullmatch(r"-?\d+", s) and int(s) <= 0:
        return None
    return parse_ts(s)


def parse_log_sources(rows: list[Row], types: dict[str, str] | None = None, protocols: dict[str, str] | None = None,
                      ref: LogSourceRef | None = None) -> list[dict[str, Any]]:
    ref = ref or _ref_from_legacy(types, protocols)
    out: list[dict[str, Any]] = []
    for i, r in enumerate(dedupe_rows(rows)):
        if to_bool(pick(r, "deleted", "is_deleted")):
            continue
        tid = _sid(pick(r, "devicetypeid", "device_type_id", "typeid", "sensordevicetypeid", default=""))
        trow = ref.types.get(tid, {})
        type_name = pick(r, "type", "devicetype", "device_type", "dsm", "type_name", "devicetypename") or pick(trow, "devicetypename", "name")
        type_desc = pick(trow, "devicetypedescription")
        category = ref.categories.get(_sid(pick(trow, "devicecategoryid", default="")))
        name = pick(r, "devicename", "name", "log_source_name", "logsourcename", "sensordevice_name", default=f"LogSource-{i}")
        ident = pick(r, "hostname", "deviceid", "identifier", "log_source_identifier")
        sending_ip = pick(r, "sending_ip")
        internal = bool(category and _INTERNAL_CATEGORY.search(category)) or (" :: " in str(name) and str(ident or "") in _LOOPBACK)

        proto = resolve_protocol(r, ref, type_name=type_name, type_desc=type_desc, category=category, internal=internal)

        enabled = to_bool(pick(r, "deviceenabled", "enabled", "is_enabled", "active"))
        raw_status = str(pick(r, "status", "state", "health", default="")).lower()
        if raw_status in ("error", "failed", "failure", "err", "warn", "warning"):
            status = "error"
        elif enabled is False or raw_status in ("disabled", "inactive"):
            status = "disabled"
        elif enabled is True or raw_status in ("enabled", "active", "ok", "running", "success"):
            status = "enabled"
        else:
            status = "unknown"
        last_evt = _epoch(pick(r, "timestamp_last_seen")) or parse_ts(pick(r, "last_event", "last_event_time", "lastseen", "last_event_received", "last_seen", "lastevent", "last_event_ts"))
        eps = to_float(pick(r, "eps60s", "eps", "avg_eps", "average_eps", "current_eps", "events_per_second"), 0.0) or 0.0
        collector = ref.collectors.get(_sid(pick(r, "eccomponentid", default="")), {})
        host = collector.get("host") or pick(r, "managed_host", "managedhost", "host", "qradar_host", "eventcollector")
        fam = proto["protocol_group"]
        wc = fam == "WinCollect" or bool(re.search(r"wincollect", f"{proto['protocol']} {type_name} {type_desc} {pick(r, 'wincollect_agent', default='')}", re.I))
        out.append({
            "id": str(pick(r, "id", "sensordeviceid", "log_source_id", "logsourceid", default=i)),
            "name": name, "identifier": ident, "sending_ip": sending_ip, "target_host": ident if ident and str(ident) not in _LOOPBACK else (sending_ip or ident),
            "type": type_desc or type_name or UNKNOWN, "type_name": type_name, "type_id": tid or None, "category": category,
            **proto,
            "status": status, "status_raw": raw_status or None, "enabled": enabled, "eps": eps, "peak_eps": to_float(pick(r, "peakeps60s"), None),
            "last_event": last_evt, "coalescing_enabled": normalize_coalescing(pick(r, "coalesce_events", "coalesce")),
            "store_payload": to_bool(pick(r, "store_event_payload", "storepayload")),
            "group": pick(r, "groups", "group", "group_name"), "wincollect": wc, "internal": internal,
            "autodiscovered": to_bool(pick(r, "autodiscovered")), "deployed": to_bool(pick(r, "deployed")),
            "host": host, "collector_ip": collector.get("ip"), "collector_component": collector.get("component"),
            "creation_date": parse_ts(pick(r, "creationdate", "created", "creation_date")),
            "description": pick(r, "devicedescription", "description"),
            "collector_id": _sid(pick(r, "eccomponentid", default="")) or None,
        })
    return out


__all__ = ["FAMILY_ORDER", "UNKNOWN", "LogSourceRef", "build_ref", "dedupe_rows", "parse_log_sources", "protocol_family", "protocol_group", "resolve_protocol"]
