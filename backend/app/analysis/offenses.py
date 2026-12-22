"""QRadar offense overview and comparison with IBM's documented default process limits.

Offense *counts* are never estimated.  In order of precedence they come from:

* the PostgreSQL ``offense`` table export of the get_logs bundle (``DB_Text/offenses_by_active_count``, see ``offense_inventory``) - the
  current inventory by status;
* counts supplied by the consultant (read from the QRadar console / API), stored with who supplied them and when;
* the Magistrate log (``qradar.log``) samples - historical observations of the active / dormant offenses, never an inventory.

The QRadar "maximum number of (active) offenses has been reached" notifications (38750050 / 38750051) are a reliable signal that a limit
was hit, even without counts.

IBM documentation: "Maximum active offenses reached" / "Maximum total offenses reached" - by default the process limit is 2500 active
offenses and 100,000 overall offenses.  They are default *process* limits, not configurable capacity or guaranteed performance limits.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ACTIVE_LIMIT = 2500
TOTAL_LIMIT = 100_000
WARN_PCT = 70.0
HIGH_PCT = 90.0

# QRadar notification ids raised when the magistrate cannot create / process offenses any more
LIMIT_NOTIFICATIONS = {"38750050": "active", "38750051": "total"}
_LIMIT_TEXT = {"active": "maximum number of active offenses has been reached", "total": "maximum number of offenses has been reached"}

STATUS_LABEL = {"ok": "Within Limits", "warning": "Warning", "high": "High", "critical": "Critical", "unknown": "Data Not Available"}

LIFECYCLE = [
    "Active offenses receive event updates.",
    "An active offense becomes dormant when it does not receive an update within 30 minutes.",
    "A dormant offense becomes active again when it receives an event update.",
    "Dormant offenses without event updates for five days become inactive.",
]

NOT_IN_BUNDLE = ("Offense counts are not included in a get_logs bundle (the offense table export DB_Text/offenses_by_active_count is missing), so they cannot be derived from it. "
                 "Read them from the QRadar console or REST API (GET /api/siem/offenses - use the Range header and read the total from the Content-Range "
                 "response header) and enter them here.")

SOURCE_LABEL = {"database": "Source: PostgreSQL offense table", "magistrate_log": "Source: Magistrate log observations",
                "consultant": "Source: Consultant-entered counts", None: "Offense Inventory: Not Available"}


# ------------------------------------------------------------------------------------------------ Magistrate log (var/log/qradar.log)
MAGISTRATE_LOG_PATH = r"(^|/)var/log/qradar\.log(\.\d+)?$"
_TS = r"(?P<ts>[A-Z][a-z]{2}\s+\d+\s+\d\d:\d\d:\d\d)"
_SCHED = re.compile(_TS + r"\s.*?EventScheduler:.*?Scheduling (?P<n>\d+) of (?P<of>\d+) offenses\..*?\bactive: (?P<active>\d+), dormant: (?P<dormant>\d+)")
_PURGE = re.compile(_TS + r"\s.*?OffensePurgeCommand:.*?Found (?P<n>\d+) offenses? to purge.*?retention period is (?P<secs>\d+) seconds")
_TO_DORMANT = re.compile(_TS + r"\s.*?OffenseManagerDelegate:.*?(?P<n>\d+) ACTIVE offenses made DORMANT")
_TO_INACTIVE = re.compile(_TS + r"\s.*?OffenseManagerDelegate:.*?(?P<n>\d+) DORMANT offenses set to INACTIVE")
_OFFENSE_ID = re.compile(r"(?:[Oo]ffense #|MPCEventQueryProcessor.*?Offense: )(\d+)")


def _when(ts: str, ref: datetime | None) -> datetime | None:
    """Syslog timestamps carry no year: the bundle date is the reference (a stamp that would lie in the future belongs to the previous year)."""
    ref = (ref or datetime.utcnow()).replace(tzinfo=None)
    try:
        dt = datetime.strptime(f"{ref.year} {' '.join(ts.split())}", "%Y %b %d %H:%M:%S")
    except ValueError:
        return None
    return dt.replace(year=dt.year - 1) if dt > ref + timedelta(days=1) else dt


def scan_magistrate_log(paths: list[Path], ref: datetime | None = None) -> dict[str, Any]:
    """Offense activity logged by the Magistrate (Console ``qradar.log``).  The files are streamed and nothing is estimated.

    * ``EventScheduler`` (about every 30 s): ``Scheduling X of Y offenses ... active: A, dormant: D`` - offenses the Magistrate currently tracks;
    * ``OffensePurgeCommand``: offenses purged and the retention period the purge job applied;
    * ``OffenseManagerDelegate``: active -> dormant and dormant -> inactive transitions.
    """
    samples: list[tuple[datetime, int, int]] = []
    purge: list[tuple[datetime, int, int]] = []
    to_dormant = to_inactive = max_id = 0
    files: list[str] = []
    for path in paths:
        hit = False
        try:
            fh = open(path, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if "ffense" not in line:
                    continue
                if (mid := _OFFENSE_ID.search(line)):
                    max_id = max(max_id, int(mid[1]))
                if "EventScheduler" in line:
                    m = _SCHED.match(line)
                    if m and (dt := _when(m["ts"], ref)):
                        samples.append((dt, int(m["active"]), int(m["dormant"])))
                        hit = True
                elif "OffensePurgeCommand" in line:
                    m = _PURGE.match(line)
                    if m and (dt := _when(m["ts"], ref)):
                        purge.append((dt, int(m["n"]), int(m["secs"])))
                        hit = True
                elif "OffenseManagerDelegate" in line:
                    if (m := _TO_DORMANT.match(line)):
                        to_dormant += int(m["n"])
                        hit = True
                    elif (m := _TO_INACTIVE.match(line)):
                        to_inactive += int(m["n"])
                        hit = True
        if hit:
            files.append("/".join(path.parts[-4:]))
    out: dict[str, Any] = {"available": bool(samples), "files": files, "samples": len(samples)}
    if samples:
        samples.sort(key=lambda x: x[0])
        last = samples[-1]
        out.update(first_seen=samples[0][0].isoformat(), last_seen=last[0].isoformat(), active=last[1], dormant=last[2],
                   peak_active=max(x[1] for x in samples), peak_dormant=max(x[2] for x in samples))
    if purge:
        purge.sort(key=lambda x: x[0])
        out["purge"] = {"runs": len(purge), "purged": sum(x[1] for x in purge), "retention_seconds": purge[-1][2], "last_run": purge[-1][0].isoformat()}
    out["max_offense_id"] = max_id or None
    out["transitions"] = {"made_dormant": to_dormant, "set_inactive": to_inactive}
    return out


def scan_bundle(idx: Any, ref: datetime | None = None) -> dict[str, Any]:
    """Scan every ``var/log/qradar.log`` of the bundle (only the Console runs the Magistrate, so only its log has offense lines)."""
    return scan_magistrate_log([idx.root / p for p in idx.find(MAGISTRATE_LOG_PATH)], ref)


NOT_IN_CONSOLE = ("The total, inactive and closed offense counts are not in get_logs. Read them from the QRadar console or REST API "
                  "(GET /api/siem/offenses - use the Range header and read the total from the Content-Range response header) and enter them here.")


def level(count: int | None, limit: int) -> str:
    """Health level of a count against its limit.  Reaching or exceeding the limit always wins."""
    if count is None:
        return "unknown"
    if count >= limit:
        return "critical"
    pct = count / limit * 100.0
    return "high" if pct >= HIGH_PCT else "warning" if pct >= WARN_PCT else "ok"


def _int(v: Any) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if n >= 0 else None


def limit_notifications(notifs: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Occurrences of the limit-reached notifications found in the collected logs, per metric."""
    out: dict[str, dict[str, Any]] = {}
    for n in notifs or []:
        ids = {str(n.get(k)) for k in ("id", "qradar_code", "type") if n.get(k) is not None}
        msg = str(n.get("message") or n.get("raw") or "").lower()
        metric = next((m for i, m in LIMIT_NOTIFICATIONS.items() if i in ids), None) or next((m for m, t in _LIMIT_TEXT.items() if t in msg), None)
        if not metric:
            continue
        cur = out.setdefault(metric, {"metric": metric, "occurrences": 0, "last_seen": None})
        cur["occurrences"] += int(_int(n.get("occurrences")) or 1)
        ts = n.get("last_seen") or n.get("timestamp")
        if ts and (cur["last_seen"] is None or str(ts) > str(cur["last_seen"])):
            cur["last_seen"] = str(ts)
    return out


def _panel(key: str, title: str, count: int | None, limit: int, notif: dict[str, Any] | None) -> dict[str, Any]:
    lvl = level(count, limit)
    notes: list[str] = []
    if notif:
        when = f" (last seen {notif['last_seen'][:10]})" if notif.get("last_seen") else ""
        if count is None or count >= limit:
            lvl = "critical"
            notes.append(f"QRadar raised the \"maximum number of {'active ' if key == 'active' else ''}offenses has been reached\" notification{when}.")
        else:
            notes.append(f"QRadar raised the \"maximum number of {'active ' if key == 'active' else ''}offenses has been reached\" notification{when}; "
                         "verify that the current count is still below the limit.")
    pct = round(count / limit * 100.0, 1 if count == 0 or count / limit >= 0.01 else 3) if count is not None else None
    return {"key": key, "title": title, "count": count, "limit": limit, "utilization_pct": pct,
            "remaining": max(0, limit - count) if count is not None else None, "status": lvl, "status_label": STATUS_LABEL[lvl], "notes": notes}


def _pct(count: int, limit: int) -> str:
    """Utilization text: one decimal from 1 %, three below it (101 of 100,000 is 0.101 %, not 0.1 %)."""
    p = count / limit * 100.0
    return f"{p:.1f}%" if p == 0 or p >= 1 else f"{p:.3f}%"


def analyse_offenses(notifs: list[dict[str, Any]] | None, supplied: dict[str, Any] | None, log: dict[str, Any] | None = None,
                     inventory: dict[str, Any] | None = None) -> dict[str, Any]:
    """Statistics, IBM threshold comparison and recommendations.  Everything that is not known stays ``None``.

    Counts come from (1) the PostgreSQL offense table snapshot of the bundle (``inventory``) - the current inventory, which always wins;
    else (2) the consultant, when supplied - a complete set read from the console; else (3) the Magistrate log of the bundle, which
    reports the active and dormant offenses it tracks (historical observations) but not the total / inactive / closed offenses.
    The Magistrate log is never mixed into a database inventory: it is returned separately as ``historical``.
    """
    sup = supplied or {}
    total, active, inactive, dormant = (_int(sup.get(k)) for k in ("total", "active", "inactive", "dormant"))
    entered = (total, active, inactive, dormant)
    from_db = bool(inventory and inventory.get("available"))
    consultant = any(v is not None for v in entered) and not from_db
    from_log = bool(log and log.get("available")) and not consultant and not from_db
    if from_db:
        total, active, inactive, dormant = (inventory.get(k) for k in ("total", "active", "inactive", "dormant"))
    elif from_log:
        active, dormant = _int(log.get("active")), _int(log.get("dormant"))
    have_counts = consultant or from_log or from_db
    notif = limit_notifications(notifs)

    # mutually exclusive categories must add up to the total
    parts = [v for v in (active, inactive, dormant) if v is not None]
    complete = total is not None and active is not None and inactive is not None
    recon: dict[str, Any] = {"checked": complete, "ok": None, "difference": None}
    warnings: list[str] = []
    if from_db:
        unknown = inventory.get("unknown_codes") or []
        recon.update(checked=True, ok=not unknown, difference=inventory.get("unknown_total") or 0)
        if unknown:
            warnings.append("The offense table holds status codes other than 1 (Active), 2 (Dormant) and 3 (Inactive): "
                            + ", ".join(f"code {u['code']}: {u['count']:,}" for u in unknown)
                            + f". These {inventory['unknown_total']:,} offenses are included in the total but in none of the three statuses; review them in QRadar.")
        if any(v is not None for v in entered) and entered != (inventory.get("total"), inventory.get("active"), inventory.get("inactive"), inventory.get("dormant")):
            warnings.append("The counts entered by the consultant differ from the database snapshot of the bundle; the database snapshot is used.")
        if inventory.get("conflicts"):
            warnings.append(f"{len(inventory['conflicts'])} other offense table export(s) in the bundle hold different counts; the Console / latest snapshot "
                            f"({inventory.get('file')}) is used and the copies are not added up.")
    elif complete:
        s = (active or 0) + (inactive or 0) + (dormant or 0)
        recon.update(ok=s == total, difference=total - s)
        if s != total:
            warnings.append(f"The offense categories do not add up to the total: active + {'dormant + ' if dormant is not None else ''}inactive = {s:,} but total = {total:,} "
                            f"(difference {total - s:,}). Check that the counts were taken at the same time and that each offense is counted once.")
    elif have_counts and total is not None and parts and sum(parts) > total:
        warnings.append(f"The supplied categories ({sum(parts):,}) exceed the total offenses ({total:,}).")
        recon.update(checked=True, ok=False, difference=total - sum(parts))

    ap = _panel("active", "Active Offenses", active, ACTIVE_LIMIT, notif.get("active"))
    tp = _panel("total", "Total Offenses", total, TOTAL_LIMIT, notif.get("total"))
    if dormant is not None and active is not None:
        both = active + dormant
        ap["notes"].append(f"IBM describes the active limit in terms of offenses updated within the last five days, which also includes dormant offenses: "
                           f"active + dormant = {both:,} ({_pct(both, ACTIVE_LIMIT)} of {ACTIVE_LIMIT:,}).")
    if from_db:
        tp["notes"].append("The total includes active, dormant and inactive offenses (and any unknown status codes). Inactive is a lifecycle state, "
                           "not 'closed': inactive offenses stay in the table until the retention policy purges them.")

    # the Magistrate tracks active + dormant offenses, so their sum is a hard lower bound of the total (inactive and closed are not logged)
    lower = (active + (dormant or 0)) if from_log and total is None and active is not None and (active + (dormant or 0)) > 0 else None
    if lower is not None:
        tp.update(lower_bound=lower, lower_bound_pct=round(lower / TOTAL_LIMIT * 100.0, 1), upper_remaining=max(0, TOTAL_LIMIT - lower))
        tp["notes"].append(f"At least {lower:,} offenses exist (active {active:,} + dormant {dormant or 0:,}, as tracked by the Magistrate). "
                           "Inactive and closed offenses are not logged, so the exact total is unknown.")
        if (log or {}).get("max_offense_id"):
            tp["notes"].append(f"The highest offense ID seen in the logs is #{log['max_offense_id']:,}; offense IDs are assigned sequentially, "
                               "so at least that many offenses have been created since QRadar was installed (purged offenses are no longer counted).")
        if lower >= TOTAL_LIMIT:
            tp.update(status="critical", status_label=STATUS_LABEL["critical"])
    recs: list[dict[str, str]] = []
    a_l, t_l = ap["status"], tp["status"]
    if a_l == "critical":
        recs.append({"level": "critical", "title": "Active offense limit",
                     "text": "Critical: The active offense limit has been reached or exceeded. QRadar might be unable to create new offenses or reactivate dormant offenses. Immediate investigation is recommended."})
    elif a_l in ("warning", "high"):
        recs.append({"level": a_l, "title": "Active offense limit",
                     "text": f"Active offenses are approaching IBM's default limit of {ACTIVE_LIMIT:,}. Review low-priority offenses and consider closing unnecessary active offenses. "
                             "Also investigate rules generating excessive offenses."})
    if t_l == "critical":
        recs.append({"level": "critical", "title": "Total offense limit",
                     "text": "Critical: The total offense limit has been reached or exceeded. Review offense generation and adjust the offense retention policy to allow eligible inactive offenses to be removed."})
    elif t_l in ("warning", "high"):
        recs.append({"level": t_l, "title": "Total offense limit",
                     "text": f"Total offenses are approaching IBM's default limit of {TOTAL_LIMIT:,}. Review the offense retention policy and identify inactive offenses that can be removed "
                             "according to your retention requirements."})
    if from_db:
        snap = f" ({inventory['snapshot_date']})" if inventory.get("snapshot_date") else ""
        if not recs:
            recs.append({"level": "ok", "title": "Offense inventory below IBM default limits",
                         "text": (f"Current inventory{snap}: {active:,} active ({_pct(active, ACTIVE_LIMIT)} of IBM's default active limit of {ACTIVE_LIMIT:,}), "
                                  f"{dormant:,} dormant and {inactive:,} inactive offenses; {total:,} in total ({_pct(total, TOTAL_LIMIT)} of the default limit of {TOTAL_LIMIT:,}). "
                                  "This is threshold utilization only and does not by itself show that offense handling is healthy: review offense volume, rule tuning "
                                  "and the retention policy.")})
        if inventory.get("unknown_codes"):
            recs.append({"level": "warning", "title": "Offenses with unknown status codes",
                         "text": f"{inventory['unknown_total']:,} offenses carry a status code other than 1, 2 or 3. They are counted in the total but not in the "
                                 "active, dormant or inactive counts; review them in QRadar."})
        if notif and a_l not in ("critical",) and t_l not in ("critical",):
            recs.append({"level": "warning", "title": "Offense limit notifications in the collected logs",
                         "text": "QRadar raised 'maximum number of offenses reached' notifications in the collected logs although the current inventory is below the "
                                 "limits. They are historical processing events, separate from the current inventory; check when they occurred and whether offenses "
                                 "were closed or purged since."})
    elif not have_counts and not notif:
        recs.append({"level": "unknown", "title": "Offense counts not available", "text": NOT_IN_BUNDLE})
    elif from_log and total is None:
        if not recs and active is not None:
            recs.append({"level": "ok", "title": "Active offenses within IBM default limit",
                         "text": f"The Magistrate log reports {active:,} active and {dormant or 0:,} dormant offenses, below 70% of IBM's default active limit of {ACTIVE_LIMIT:,}."})
        recs.append({"level": "unknown", "title": "Total offense count not available",
                     "text": (f"The Magistrate log does not report inactive or closed offenses, so the exact total cannot be compared with IBM's default limit of {TOTAL_LIMIT:,}. "
                              f"At least {lower:,} offenses exist ({lower / TOTAL_LIMIT * 100:.1f}% of the limit). " if lower is not None else "") + NOT_IN_CONSOLE})
    elif a_l == "ok" and t_l == "ok" and not warnings and have_counts:
        recs.append({"level": "ok", "title": "Within IBM default limits", "text": "Offense counts are below 70% of IBM's default limits. This is threshold utilization only; "
                                                                                 "it does not by itself show that offense handling is healthy."})
    elif have_counts and (active is None or total is None) and not recs:
        recs.append({"level": "unknown", "title": "Incomplete offense counts",
                     "text": "Provide both the total and the active offense counts to compare them with IBM's default limits."})

    src = None
    if from_db:
        src = {"type": "database", "table": "offense", "file": inventory.get("file"), "snapshot_date": inventory.get("snapshot_date"),
               "nested_only": bool(inventory.get("nested_only")), "unknown_codes": inventory.get("unknown_codes") or [], "label": SOURCE_LABEL["database"]}
    elif consultant:
        src = {"type": "consultant", "entered_by": sup.get("entered_by"), "entered_at": sup.get("entered_at"), "note": sup.get("note")}
    elif from_log:
        src = {"type": "magistrate_log", "file": (log.get("files") or [None])[0], "sampled_at": log.get("last_seen"), "first_seen": log.get("first_seen"),
               "samples": log.get("samples"), "max_offense_id": log.get("max_offense_id"), "peak_active": log.get("peak_active"), "peak_dormant": log.get("peak_dormant")}
    hist = None
    if log and log.get("available"):
        hist = {k: log.get(k) for k in ("first_seen", "last_seen", "samples", "active", "dormant", "peak_active", "peak_dormant", "max_offense_id")}
        hist["files"] = log.get("files") or []
        hist["note"] = ("Historical Magistrate samples (trend only); they are not the current offense inventory"
                        + (f" - the database snapshot reports {active:,} active and {dormant:,} dormant offenses." if from_db else "."))
    return {
        "available": have_counts, "counts_source": src, "source_label": SOURCE_LABEL[src["type"] if src else None], "historical": hist,
        "reconciliation": recon, "warnings": warnings,
        "stats": {"total": total, "active": active, "inactive": inactive, "dormant": dormant},
        "thresholds": {"active": ap, "total": tp},
        "limit_notifications": list(notif.values()),
        "recommendations": recs, "lifecycle": LIFECYCLE,
        "activity": (log or {}).get("transitions") if (log or {}).get("available") else None, "purge": (log or {}).get("purge"),
        "limits_note": "IBM-documented default process limits; they are not configurable appliance capacity or guaranteed performance limits.",
        "missing": [] if consultant or from_db else [NOT_IN_CONSOLE] if from_log else [NOT_IN_BUNDLE],
    }
