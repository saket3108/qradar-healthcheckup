"""Data retention overview: event, flow, backup and offense retention.

Every value comes from a file or table of the get_logs bundle and is labelled with its source.  *Configured* retention (what the
system is set to keep) is always kept apart from *observed* retention (what is actually on disk).  Observed event / flow / offense
retention is not exported by get_logs, so it is reported as "Data Not Available" together with the missing source - never estimated.

Sources
* ``opt/qradar/conf/nva.conf``                - ARIEL_RETENTION_PERIOD (default event/flow retention period), ARIEL_*_STORAGE, ARIEL_COMPRESS_DATA,
                                                ARIEL_COMPRESSION_TYPE, ARIEL_KEEP_UNCOMPRESSED_DAYS, OFFENSE_RETENTION_PERIOD.  Retention values are in seconds.
                                                ARIEL_SMART_RETENTION is deliberately not read: it is not a documented QRadar retention setting, so it is never shown.
* ``opt/qradar/conf/backup-recovery-config.xml`` - backup-retention-period-days, backup-directory-path, schedules.
* ``backup`` table (DB_Dumps)                  - the backup history, the only evidence of what backups really exist.
* ``host_perf`` df                             - /store usage, used only as storage context.

Custom retention buckets (Admin > Data Retention) are not exported by get_logs; only the default bucket can be reported.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from defusedxml import ElementTree as ET

from app.analysis import storage_reco

DAY = 86400
STATUS_LABEL = {"ok": "Healthy", "warning": "Needs Attention", "critical": "Issue Identified", "unknown": "Data Not Available"}
NA = "Data Not Available"

# IBM documentation: offense retention default 30 days, suggested 3 days, minimum 1 day, maximum 2 years
OFFENSE_DEFAULT_DAYS = 30
OFFENSE_SUGGESTED_DAYS = 3

NVA_PATH = r"(^|/)opt/qradar/conf/nva\.conf$"
BACKUP_XML_PATH = r"(^|/)opt/qradar/conf/backup-recovery-config\.xml$"

_NVA_KEYS = ("ARIEL_RETENTION_PERIOD", "ARIEL_EVENT_STORAGE", "ARIEL_FLOW_STORAGE", "ARIEL_KEEP_UNCOMPRESSED_DAYS", "ARIEL_FLOW_KEEP_UNCOMPRESSED_DAYS",
             "ARIEL_COMPRESS_DATA", "ARIEL_COMPRESSION_TYPE", "OFFENSE_RETENTION_PERIOD")


# ---------------------------------------------------------------------------------------------------------------- parsing
def parse_nva(text: str) -> dict[str, str]:
    """KEY=VALUE lines of nva.conf; only the retention related keys are kept."""
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k in _NVA_KEYS:
            out[k] = v.strip().strip('"').strip("'")
    return out


def parse_backup_config(text: str) -> dict[str, Any]:
    """backup-recovery-config.xml: retention days, directory and the config/data schedules."""
    try:
        root = ET.fromstring((text or "").strip().encode("utf-8", "ignore"))
    except Exception:
        return {}
    a = root.attrib
    sched = {}
    for el in root.iter():
        if el.tag.split("}")[-1] == "schedule" and el.attrib.get("backup-type"):
            sched[el.attrib["backup-type"].lower()] = str(el.attrib.get("enabled", "")).strip().lower() == "true"
    return {"retention_days": _num(a.get("backup-retention-period-days")), "directory": a.get("backup-directory-path"),
            "initiation_time": a.get("backup-initiation-time"), "verification": str(a.get("backup-verification-enabled", "")).lower() == "true"
            if a.get("backup-verification-enabled") is not None else None, "schedules": sched}


def _num(v: Any) -> float | None:
    try:
        n = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _days(seconds: str | None) -> float | None:
    n = _num(seconds)
    if n is None:
        return None
    d = n / DAY
    return int(d) if d == int(d) else round(d, 2)


def _fmt_days(d: float | int | None) -> str:
    if d is None:
        return NA
    return f"{d:g} day{'s' if d != 1 else ''}"


def _pick(configs: list[tuple[str, dict[str, Any]]], key: str) -> tuple[Any, str | None, list[tuple[str, Any]]]:
    """Value of ``key`` from the shallowest (Console-most) file that has it, plus every other differing value."""
    have = [(p, c[key]) for p, c in sorted(configs, key=lambda x: (x[0].count("/"), x[0])) if c.get(key) not in (None, "")]
    if not have:
        return None, None, []
    p0, v0 = have[0]
    return v0, p0, [(p, v) for p, v in have[1:] if v != v0]


def _store_context(store: dict[str, Any] | None) -> tuple[list[dict[str, str]], list[str], str]:
    """(detail rows, findings, worst status) from /store usage."""
    if not store:
        return [], [], "ok"
    rows: list[dict[str, str]] = []
    if store.get("size_gb") is not None:
        rows.append({"label": "Store Size (/store)", "value": f"{store['size_gb']:,.0f} GB"})
    pct = store.get("use_pct")
    if pct is not None:
        rows.append({"label": "Store Utilization", "value": f"{pct:g}%"})
    if store.get("free_gb") is not None:
        rows.append({"label": "Store Free Space", "value": f"{store['free_gb']:,.0f} GB"})
    if pct is None:
        return rows, [], "ok"
    if pct >= storage_reco.MAX_PCT:
        return rows, [f"/store is {pct:g}% used (IBM disk sentry shuts down collection and search processes at {storage_reco.MAX_PCT:g}%); "
                      "data is at risk of being pruned before the configured retention is reached."], "critical"
    if pct >= storage_reco.WARN_PCT:
        return rows, [f"/store is {pct:g}% used (IBM disk sentry warning threshold is {storage_reco.WARN_PCT:g}%); "
                      "QRadar may remove data before the configured retention is reached if usage keeps growing."], "warning"
    return rows, [], "ok"


def _worse(a: str, b: str) -> str:
    order = {"unknown": -1, "ok": 0, "warning": 1, "critical": 2}
    return a if order[a] >= order[b] else b


def _card(key: str, title: str) -> dict[str, Any]:
    return {"key": key, "title": title, "configured_days": None, "configured_text": NA, "configured_source": None,
            "observed": {"available": False, "text": NA, "days": None, "details": [], "missing": None},
            "storage": [], "policy": [], "summary": None, "status": "unknown", "status_label": STATUS_LABEL["unknown"], "findings": [], "warnings": [], "missing": []}


def _finish(c: dict[str, Any], status: str) -> dict[str, Any]:
    c["status"] = status
    c["status_label"] = STATUS_LABEL[status]
    return c


# ---------------------------------------------------------------------------------------------------------------- cards
def _ariel_card(key: str, title: str, nva: list[tuple[str, dict[str, Any]]], storage_key: str, keep_key: str, store: dict[str, Any] | None) -> dict[str, Any]:
    c = _card(key, title)
    kind = "event" if key == "event" else "flow"
    val, src, diff = _pick(nva, "ARIEL_RETENTION_PERIOD")
    days = _days(val)
    rows, store_find, store_status = _store_context(store)
    c["storage"] = rows
    path, _, _ = _pick(nva, storage_key)
    if path:
        c["storage"].insert(0, {"label": f"{kind.capitalize()} Storage Path", "value": str(path)})
    if days is None:
        c["missing"].append("ARIEL_RETENTION_PERIOD was not found in opt/qradar/conf/nva.conf, so the configured default retention could not be read.")
    else:
        c["configured_days"], c["configured_text"], c["configured_source"] = days, _fmt_days(days), f"{src} (ARIEL_RETENTION_PERIOD)"
        c["policy"].append({"label": "Default Retention Period", "value": _fmt_days(days)})
    keep, _, _ = _pick(nva, keep_key)
    if keep:
        c["policy"].append({"label": "Kept uncompressed", "value": f"{keep} days"})
    comp, _, _ = _pick(nva, "ARIEL_COMPRESS_DATA")
    comp_on = None if not comp else comp.lower() in ("yes", "true", "1")
    if comp:
        ctype, _, _ = _pick(nva, "ARIEL_COMPRESSION_TYPE")
        c["policy"].append({"label": "Compression", "value": ("Enabled" + (f" ({ctype})" if ctype else "")) if comp_on else "Disabled"})
    if diff:
        c["warnings"].append("nva.conf differs between collected hosts: " + "; ".join(f"{p.split('/opt/')[0] or p}: {_days(v) if _days(v) else v}"
                                                                                      for p, v in diff[:4]) + ". The Console value is shown.")
    c["findings"] += store_find
    c["summary"] = _ariel_summary(kind, days, comp_on, store, not store_find)
    c["observed"]["missing"] = (f"The age of the oldest and newest {kind} data on disk is not part of get_logs. Provide the output of "
                                f"'ls {path or '/store/ariel/' + kind + 's'}' (oldest and newest date directories) or an Ariel query for the earliest {kind} time.")
    c["missing"].append(f"Actual observed {kind} retention: {c['observed']['missing']}")
    c["missing"].append("Custom retention buckets (Admin > Data Retention) are not exported by get_logs; only the default bucket is shown.")
    if days is None:
        return _finish(c, "unknown")
    return _finish(c, _worse("ok", store_status))


def _ariel_summary(kind: str, days: float | int | None, compression: bool | None, store: dict[str, Any] | None, healthy: bool) -> str | None:
    """One consultant sentence built only from values that were actually read; nothing is stated for a value that is missing."""
    if days is None:
        return None
    parts = [f"Configured {kind} retention is {_fmt_days(days)}."]
    if compression is not None:
        parts.append(f"Compression is {'enabled' if compression else 'disabled'}.")
    pct = (store or {}).get("use_pct")
    if pct is not None:
        parts.append(f"Current storage utilization is {pct:g}%.")
        if healthy:
            parts.append("No retention-related concerns identified.")
    return " ".join(parts)


def _offense_card(nva: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    c = _card("offense", "Offense Retention")
    val, src, diff = _pick(nva, "OFFENSE_RETENTION_PERIOD")
    days = _days(val)
    c["policy"].append({"label": "Applies to", "value": "Inactive and closed offenses only (not active or dormant offenses)"})
    c["policy"].append({"label": "IBM default / suggested", "value": f"{OFFENSE_DEFAULT_DAYS} days / {OFFENSE_SUGGESTED_DAYS} days"})
    if days is None:
        c["missing"].append("OFFENSE_RETENTION_PERIOD was not found in opt/qradar/conf/nva.conf, so the configured offense retention could not be read.")
        status = "unknown"
    else:
        c["configured_days"], c["configured_text"], c["configured_source"] = days, _fmt_days(days), f"{src} (OFFENSE_RETENTION_PERIOD)"
        status = "ok"
        if days > OFFENSE_DEFAULT_DAYS:
            status = "warning"
            c["findings"].append(f"Offense retention is {_fmt_days(days)}, above the IBM default of {OFFENSE_DEFAULT_DAYS} days. IBM notes that keeping inactive offenses "
                                 f"longer increases the offense volume the console must manage and can affect performance; {OFFENSE_SUGGESTED_DAYS} days is the suggested value.")
        elif days == OFFENSE_DEFAULT_DAYS:
            c["findings"].append(f"Offense retention is at the IBM default of {OFFENSE_DEFAULT_DAYS} days (IBM suggests {OFFENSE_SUGGESTED_DAYS} days where policy allows).")
        else:
            c["findings"].append(f"Offense retention is {_fmt_days(days)}, below the IBM default of {OFFENSE_DEFAULT_DAYS} days.")
    if diff:
        status = _worse(status, "warning") if status != "unknown" else status
        c["warnings"].append("nva.conf differs between collected hosts: " + "; ".join(f"{p.split('/opt/')[0] or p}: {_days(v) or v} days" for p, v in diff[:4]) + ". The Console value is shown.")
    c["observed"]["missing"] = ("The age of the oldest retained offense is not part of get_logs. Read it from the Offenses tab (oldest offense start time) "
                                "or from the REST API (GET /api/siem/offenses sorted by start_time).")
    c["missing"].append(f"Actual observed offense retention: {c['observed']['missing']}")
    return _finish(c, status)


def _to_date(row: dict[str, Any]) -> date | None:
    ms = _num(row.get("time_completed")) or _num(row.get("time_initiated"))
    if ms:
        try:
            return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            pass
    t = str(row.get("target_date") or "").strip()
    for fmt in ("%d_%m_%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def _is_scheduled(r: dict[str, Any]) -> bool:
    return str(r.get("initiated_by_user") or "").lower() == "scheduled_initiator" or str(r.get("name") or "").lower() == "nightly" or "nightly" in str(r.get("description") or "").lower()


def backup_history(rows: list[dict[str, Any]] | None, as_of: date | None, retention_days: float | None) -> dict[str, Any]:
    """Facts derived from the backup table.  Duplicate copies of the table (one per collected host) are collapsed."""
    seen: set[tuple[str, str]] = set()
    recs = []
    for r in rows or []:
        k = (str(r.get("id")), str(r.get("filename") or r.get("name")))
        if k in seen:
            continue
        seen.add(k)
        d = _to_date(r)
        recs.append({"date": d, "status": str(r.get("status") or "").upper(), "scheduled": _is_scheduled(r), "type": str(r.get("type") or "").lower(),
                     "size": _num(r.get("size_on_disk")) or 0})
    out: dict[str, Any] = {"available": bool(recs), "total": len(recs)}
    if not recs:
        return out
    ok = [r for r in recs if r["status"] == "SUCCESS" and r["date"]]
    sched_ok = [r for r in ok if r["scheduled"]]
    basis = sched_ok or ok
    out.update(success=len(ok), scheduled_success=len(sched_ok), on_demand=len([r for r in recs if not r["scheduled"]]),
               missing=len([r for r in recs if r["status"] == "MISSING"]),
               failed=len([r for r in recs if r["status"] not in ("SUCCESS", "MISSING")]),
               size_bytes=sum(r["size"] for r in ok))
    if basis:
        o, n = min(r["date"] for r in basis), max(r["date"] for r in basis)
        out.update(oldest=o.isoformat(), newest=n.isoformat(), span_days=(n - o).days + 1, basis="scheduled" if sched_ok else "all")
    if as_of is not None and retention_days:
        n = int(retention_days)
        nights = [as_of - timedelta(days=i) for i in range(1, n + 1)]          # the nightly backups expected before the bundle was taken
        have = {r["date"] for r in basis}
        edge = as_of - timedelta(days=n)
        out["window_days_expected"] = n
        out["window_days_present"] = len([d for d in nights if d in have])
        out["gap_dates"] = [d.isoformat() for d in sorted(nights) if d not in have]
        out["newest_age_days"] = (as_of - max(r["date"] for r in basis)).days if basis else None
        out["missing_in_window"] = len([r for r in recs if r["status"] == "MISSING" and r["date"] and r["date"] > edge])
        out["missing_expired"] = len([r for r in recs if r["status"] == "MISSING" and r["date"] and r["date"] <= edge])
        out["failed_in_window"] = len([r for r in recs if r["status"] not in ("SUCCESS", "MISSING") and r["date"] and r["date"] > edge])
    return out


def _backup_card(cfgs: list[tuple[str, dict[str, Any]]], rows: list[dict[str, Any]] | None, as_of: date | None, store: dict[str, Any] | None) -> dict[str, Any]:
    c = _card("backup", "Backup Retention")
    ordered = sorted(cfgs, key=lambda x: (x[0].count("/"), x[0]))
    cfg = ordered[0][1] if ordered else {}
    days = cfg.get("retention_days")
    if days is not None:
        days = int(days) if float(days).is_integer() else days
        c["configured_days"], c["configured_text"], c["configured_source"] = days, _fmt_days(days), f"{ordered[0][0]} (backup-retention-period-days)"
        c["policy"].append({"label": "Retention period", "value": _fmt_days(days)})
    else:
        c["missing"].append("backup-retention-period-days was not found in opt/qradar/conf/backup-recovery-config.xml.")
    diffs = [(p, x.get("retention_days")) for p, x in ordered[1:] if x.get("retention_days") != cfg.get("retention_days")]
    if diffs:
        c["warnings"].append("backup-recovery-config.xml differs between collected hosts: " + "; ".join(f"{p.split('/opt/')[0] or p}: {v:g} days" for p, v in diffs if v) + ". The Console value is shown.")
    scheds = cfg.get("schedules") or {}
    if cfg.get("directory"):
        c["storage"].append({"label": "Backup directory", "value": cfg["directory"]})
    if cfg.get("initiation_time"):
        c["policy"].append({"label": "Nightly start time", "value": cfg["initiation_time"]})
    for t, label in (("config", "Configuration backup"), ("data", "Data backup")):
        if t in scheds:
            c["policy"].append({"label": f"{label} schedule", "value": "Enabled" if scheds[t] else "Disabled"})
    if cfg.get("verification") is not None:
        c["policy"].append({"label": "Backup verification", "value": "Enabled" if cfg["verification"] else "Disabled"})
    srows, sfind, sstatus = _store_context(store)
    c["storage"] += srows
    c["findings"] += sfind

    h = backup_history(rows, as_of, days)
    status = "unknown" if days is None and not h["available"] else "ok"
    if days is not None:
        c["findings"].append("The retention shown is read from the shipped backup-recovery-config.xml; changes made in Admin > Backup and Recovery are stored in the "
                             "console database and may not be reflected here. Scheduled backups older than the retention are overwritten; on-demand backups are kept until deleted.")
    if scheds.get("config") is False:
        status = "critical"
        c["findings"].append("The nightly configuration backup schedule is disabled in backup-recovery-config.xml; no scheduled configuration backups will be taken.")
    if not h["available"]:
        c["missing"].append("The backup table (DB_Dumps/backup.*.sql) was not found in the bundle, so the backups that actually exist could not be verified.")
        c["observed"]["missing"] = "backup history (DB_Dumps/backup table) is not in the bundle."
    else:
        c["observed"]["available"] = True
        o = c["observed"]
        if h.get("span_days") is not None:
            o["days"] = h["span_days"]
            o["text"] = f"{h['span_days']} day{'s' if h['span_days'] != 1 else ''} of {h['basis']} backups on disk ({h['oldest']} to {h['newest']})"
        else:
            o["text"] = "No successful backups recorded"
        o["details"] = [{"label": "Successful backups", "value": f"{h['success']} ({h['scheduled_success']} scheduled, {h['success'] - h['scheduled_success']} on-demand)"},
                        {"label": "Missing backup files", "value": str(h["missing"])}, {"label": "Failed / other", "value": str(h["failed"])},
                        {"label": "Space used by successful backups", "value": storage_gb(h["size_bytes"])}]
        if not h["success"]:
            status = "critical" if scheds.get("config", True) else status
            c["findings"].append("The backup history contains no successful backup.")
        if as_of is None:
            c["warnings"].append("The bundle collection date could not be determined, so backup age checks were skipped.")
            if status == "ok" and (h["missing"] or h["failed"]):
                status = "warning"
        elif days:
            present, expected = h["window_days_present"], h["window_days_expected"]
            age = h.get("newest_age_days")
            if h["success"] and present == 0:
                status = _worse(status, "critical")
                c["findings"].append(f"No successful backup exists within the {expected}-day retention window before the bundle date; the newest is {age} days old.")
            elif age is not None and age > 1:
                status = _worse(status, "warning")
                c["findings"].append(f"The newest successful backup is {age} days older than the bundle date; a nightly backup was expected.")
            if present and present < expected:
                status = _worse(status, "warning")
                gaps = h["gap_dates"]
                c["findings"].append(f"Only {present} of the {expected} nightly backups before the bundle date are present; no successful backup on "
                                     f"{', '.join(gaps[:5])}{' and more' if len(gaps) > 5 else ''}.")
            if h["missing_in_window"]:
                status = _worse(status, "warning")
                c["findings"].append(f"{h['missing_in_window']} backup record(s) inside the retention window have status MISSING - the backup file is no longer on disk (IBM). "
                                     "Check that /store/backup was not cleaned manually and has enough free space.")
            if h["failed_in_window"]:
                status = _worse(status, "warning")
                c["findings"].append(f"{h['failed_in_window']} backup attempt(s) in the retention window did not succeed.")
            if h["missing_expired"]:
                c["findings"].append(f"{h['missing_expired']} older backup record(s) are marked MISSING because they are past the {expected}-day retention - expected behaviour, not an error.")
    if status != "unknown":
        status = _worse(status, sstatus)
    return _finish(c, status)


def storage_gb(b: float) -> str:
    return f"{b / 1024 ** 3:,.1f} GB" if b >= 1024 ** 3 else f"{b / 1024 ** 2:,.1f} MB"


# ---------------------------------------------------------------------------------------------------------------- public
def analyse_retention(*, nva: list[tuple[str, str]], backup_xml: list[tuple[str, str]], backup_rows: list[dict[str, Any]] | None,
                      store: dict[str, Any] | None, as_of: date | None) -> dict[str, Any]:
    """``nva`` / ``backup_xml`` are (relative path, file text) pairs; everything missing is reported instead of guessed."""
    nva_cfg = [(p, parse_nva(t)) for p, t in nva]
    nva_cfg = [(p, c) for p, c in nva_cfg if c]
    bk_cfg = [(p, parse_backup_config(t)) for p, t in backup_xml]
    bk_cfg = [(p, c) for p, c in bk_cfg if c]
    cards = [
        _ariel_card("event", "Event Retention", nva_cfg, "ARIEL_EVENT_STORAGE", "ARIEL_KEEP_UNCOMPRESSED_DAYS", store),
        _ariel_card("flow", "Flow Retention", nva_cfg, "ARIEL_FLOW_STORAGE", "ARIEL_FLOW_KEEP_UNCOMPRESSED_DAYS", store),
        _backup_card(bk_cfg, backup_rows, as_of, store),
        _offense_card(nva_cfg),
    ]
    for c in cards:
        if not nva_cfg and c["key"] != "backup":
            c["missing"].insert(0, "opt/qradar/conf/nva.conf was not found in the bundle.")
    return {"cards": cards, "available": any(c["status"] != "unknown" for c in cards),
            "note": "Configured retention is what QRadar is set to keep; observed retention is what is actually on disk. "
                    "get_logs does not export the age of event, flow or offense data, so observed retention is shown only for backups."}
