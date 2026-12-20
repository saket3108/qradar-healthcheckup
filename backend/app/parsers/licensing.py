"""QRadar licence decoding.

``license_key`` / ``license_history`` rows (and the ``licensekey.<id>`` files under ``/opt/qradar/conf``) carry the real
entitlement as a ``key=value`` text blob (``consoleEventLimit=1000``, ``flowLimit=25000``, ``licenseExpiration=...``).
Nothing here guesses: a value that is not present stays ``None``.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.parsers.common import parse_ts, pick, to_bool, to_float, to_int
from app.parsers.tables import Row

_LINE_SPLIT = re.compile(r"\\n|\r?\n")
_LIC_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2}):(\d{2}):(\d{2})")
_INACTIVE_HOST = re.compile(r"deleted|removed|decommission", re.I)

LIMIT_KEYS = ("consoleEventLimit", "nonConsoleEventLimit", "flowLimit", "QFG")
EXTRA_KEYS = ("QVM_ASSETS", "QRM_STANDARD", "QRM_REMOTE", "FORENSICS_RD_LIMIT", "objectLimit", "maxLogSources", "userAcounts")


def parse_license_blob(text: str | None) -> dict[str, str]:
    """Decode the ``key=value`` licence text (real or literal ``\\n`` separators)."""
    out: dict[str, str] = {}
    if not text:
        return out
    for line in _LINE_SPLIT.split(text):
        if "=" in line:
            k, _, v = line.partition("=")
            k = k.strip()
            if k and k not in out:
                out[k] = v.strip()
    return out


def parse_license_date(value: Any) -> tuple[str | None, bool, str | None]:
    """Return ``(iso_date, perpetual, note)``.  ``9999010100:00:00`` is QRadar's "never expires" marker."""
    if value is None or str(value).strip() == "":
        return None, False, None
    s = str(value).strip()
    m = _LIC_DATE.match(s)
    if m:
        y, mo, d, hh, mi, ss = (int(x) for x in m.groups())
        if y >= 9000:
            return None, True, None
        try:
            dt = datetime(y, mo, d, hh, mi, ss, tzinfo=timezone.utc)
        except ValueError:
            return None, False, f"unparseable date '{s}'"
        note = None if len(s) == 16 else f"malformed date '{s}' read as {dt.date().isoformat()}"
        return dt.isoformat(), False, note
    iso = parse_ts(s)
    if iso and iso.startswith("9999"):
        return None, True, None
    return iso, False, None if iso else f"unparseable date '{s}'"


def _kind(blob: dict[str, str]) -> str:
    lt = (blob.get("licenseType") or "").lower()
    ident = (blob.get("identity") or "").lower()
    if lt in ("qrm", "qvm"):
        return lt.upper()
    if "forensics" in ident:
        return "Forensics"
    if "app host" in ident:
        return "App Host"
    if lt == "appliance" or blob.get("category", "").upper() == "APPLIANCE":
        return "Appliance"
    return lt.title() if lt else "Unknown"


def host_maps(serverhosts: list[Row], managed: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """serverhost id -> {managed_host_id, hostname, active, status}.  ``license_key.host_id`` is a *serverhost* id."""
    mh = {str(m.get("id")): m for m in managed}
    out: dict[str, dict[str, Any]] = {}
    for s in serverhosts:
        sid = str(pick(s, "id", default=""))
        mid = str(pick(s, "managed_host_id", default="") or "")
        m = mh.get(mid, {})
        status = str(m.get("status") or "")
        out[sid] = {"managed_host_id": mid or None, "hostname": m.get("hostname") or pick(s, "hostname"),
                    "is_console": m.get("isconsole") if m else None, "appliance_code": str(m.get("appliance_code") or m.get("appliancetype") or "") or None,
                    # QRadar renames a removed serverhost's ip to 'Deleted-<date>'; its licence rows are then stale records
                    "serverhost_removed": str(pick(s, "ip", default="") or "").startswith("Deleted"),
                    "ip": m.get("ip") or pick(s, "ip"), "status": status or None,
                    "active": bool(m) and not _INACTIVE_HOST.search(status) if m else None,
                    "cpus": to_int(pick(s, "cpus")), "total_memory_kb": to_int(pick(s, "total_memory"))}
    return out


def record_from_row(row: Row, source: str, hosts: dict[str, dict[str, Any]], as_of: datetime) -> dict[str, Any] | None:
    blob_text = pick(row, "license_deployed") or pick(row, "license_staging") or pick(row, "license", "content")
    blob = parse_license_blob(blob_text)
    if not blob:
        return None
    exp_iso, perpetual, note = parse_license_date(blob.get("licenseExpiration"))
    maint_iso, maint_perp, _ = parse_license_date(blob.get("maintenanceExpiration"))
    hid = str(pick(row, "host_id", default="") or "")
    h = hosts.get(hid, {})
    deployed = to_bool(pick(row, "deployed"))
    expired = bool(exp_iso and datetime.fromisoformat(exp_iso) < as_of)
    if h and h.get("active") is False:
        status = "Disabled"
    elif expired:
        status = "Expired"
    elif deployed:
        status = "Deployed"
    elif deployed is False:
        status = "Pending"
    else:
        status = "Unknown"
    # consoleEventLimit is the EPS of a licence held by the Console, nonConsoleEventLimit that of a licence held by a managed host
    # (IBM: the temporary key allows 5,000 EPS on the Console and 10,000 EPS on each managed host).  Unknown role -> the console limit.
    is_console = h.get("is_console")
    console_lim, non_console_lim = to_int(blob.get("consoleEventLimit")), to_int(blob.get("nonConsoleEventLimit"))
    if is_console is False and non_console_lim is not None:
        event_limit, basis = non_console_lim, "non-console host: nonConsoleEventLimit"
    else:
        event_limit, basis = console_lim, ("console host: consoleEventLimit" if is_console else "host role not found: consoleEventLimit")
    # QRadar appliance code 4000 (or an "App Host" licence identity) marks an App Host: it runs apps and is not an event/flow processor
    kind = _kind(blob)
    rec = {
        "appliance_code": h.get("appliance_code"), "is_app_host": kind == "App Host" or h.get("appliance_code") == "4000",
        "event_limit": event_limit, "event_limit_basis": basis, "is_console": is_console, "serverhost_removed": bool(h.get("serverhost_removed")),
        "id": str(pick(row, "license_id", "id", default="")), "source": source, "serverhost_id": hid or None,
        "managed_host_id": h.get("managed_host_id"), "hostname": h.get("hostname"), "host_status": h.get("status"),
        "identity": pick(row, "license_identity") or blob.get("identity"), "category": blob.get("category") or pick(row, "category"),
        "license_type": blob.get("licenseType"), "kind": kind, "type": (blob.get("type") or "").lower() or None,
        "applianceType": blob.get("applianceType"),
        "console_event_limit": to_int(blob.get("consoleEventLimit")), "non_console_event_limit": to_int(blob.get("nonConsoleEventLimit")),
        "flow_limit": to_int(blob.get("flowLimit")), "qfg": to_int(blob.get("QFG")),
        "expiration": exp_iso, "perpetual": perpetual, "maintenance_expiration": maint_iso, "maintenance_perpetual": maint_perp,
        "start_date": parse_license_date(blob.get("startDate"))[0], "deployed": deployed, "status": status, "expired": expired,
        "extras": {k: to_int(blob.get(k)) for k in EXTRA_KEYS if blob.get(k) not in (None, "")},
        "notes": [n for n in (note,) if n],
    }
    return rec


def build_license_records(key_rows: list[Row], history_rows: list[Row], serverhosts: list[Row],
                          managed: list[dict[str, Any]], as_of: datetime | None = None) -> list[dict[str, Any]]:
    """Decode every licence row.  ``license_key`` rows are the current entitlement; ``license_history`` rows that are not
    already represented are kept as historical (add-on) licences and never counted toward capacity."""
    as_of = as_of or datetime.now(timezone.utc)
    hosts = host_maps(serverhosts, managed)
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for r in key_rows:
        rec = record_from_row(r, "license_key", hosts, as_of)
        if rec and rec["id"] not in seen_ids:
            seen_ids.add(rec["id"])
            rec["current"] = True
            out.append(rec)
    sig = {(r["identity"], r["expiration"], r["serverhost_id"], r["console_event_limit"], r["flow_limit"]) for r in out}
    for r in history_rows:
        rec = record_from_row(r, "license_history", hosts, as_of)
        if not rec:
            continue
        key = (rec["identity"], rec["expiration"], rec["serverhost_id"], rec["console_event_limit"], rec["flow_limit"])
        if key in sig:
            continue
        sig.add(key)
        rec["current"] = False
        rec["id"] = f"h{rec['id']}"
        out.append(rec)
    return out


def parse_pool(rows: list[Row], hosts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """``license_pool_allocation``: allocated / average / peak rates per host.  The ``*_fps_rate`` columns are read as
    flows per minute because ``allocated_fps_rate`` equals the licence ``flowLimit`` (a per-minute limit)."""
    out = []
    for r in rows:
        hid = str(pick(r, "host_id", default="") or "")
        h = hosts.get(hid, {})
        out.append({
            "id": str(pick(r, "id", default="") or "") or None, "serverhost_id": hid or None, "managed_host_id": h.get("managed_host_id"), "hostname": h.get("hostname"),
            "raw": {k: pick(r, k) for k in ("allocated_eps_rate", "allocated_fps_rate", "average_eps_rate", "average_fps_rate", "peak_eps_rate", "peak_fps_rate")},
            "allocated_eps": to_float(pick(r, "allocated_eps_rate")), "allocated_fpm": to_float(pick(r, "allocated_fps_rate")),
            "average_eps": to_float(pick(r, "average_eps_rate")), "average_fpm": to_float(pick(r, "average_fps_rate")),
            "peak_eps": to_float(pick(r, "peak_eps_rate")), "peak_fpm": to_float(pick(r, "peak_fps_rate")),
            "calculated_at": parse_ts(pick(r, "last_calculation_time")),
        })
    return out
