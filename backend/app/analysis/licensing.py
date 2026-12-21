"""Licensing analysis: utilisation, growth trend, forecast and risk."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.parsers.common import mean


def _linear(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    n = len(points)
    if n < 3:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    den = sum((x - mx) ** 2 for x, _ in points)
    if den == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / den
    return slope, my - slope * mx


def meter_state(licensed: float | None, current: float | None) -> tuple[str, str | None]:
    """The only gate for drawing a usage meter: the current value and the licensed value both exist and current <= licensed."""
    if current is None:
        return "not_available", "No current usage value was found in the bundle"
    if not licensed or licensed <= 0:
        return "not_available", "No validated licensed value to compare the usage against"
    if current < 0:
        return "invalid", "Current usage is negative"
    if current > licensed:
        return "exceeds_licence", "Measured usage is higher than the licensed value; verify the units and licence scope before relying on it"
    return "validated", None


def _metric(name: str, licensed: float | None, history: list[dict], current: float | None, unit: str,
            peak_hint: float | None = None, average_hint: float | None = None, usage_source: str | None = None,
            usage_basis: str | None = None, usage_scope: str | None = None, trusted: bool = True) -> dict[str, Any]:
    vals = [h["value"] for h in history if h.get("value") is not None]
    valid_peaks = [h["peak"] for h in history if h.get("peak") is not None]
    cur = vals[-1] if vals else current
    avg = mean(vals) if vals else average_hint
    peak = max(valid_peaks) if valid_peaks else (peak_hint if peak_hint is not None else (max(vals) if vals else None))
    m: dict[str, Any] = {"name": name, "unit": unit, "licensed": licensed, "current": cur, "average": avg, "peak": peak,
                         "consumption_pct": None, "peak_pct": None, "trend": None, "forecast": [], "risk": "unknown",
                         "series": [{"ts": h["ts"], "value": h["value"], "peak": h.get("peak")} for h in history[-400:]]}
    if licensed and licensed > 0:
        if cur is not None:
            m["consumption_pct"] = round(100.0 * cur / licensed, 4)
        if peak is not None:
            m["peak_pct"] = round(100.0 * peak / licensed, 4)
    if len(history) >= 3:
        t0 = datetime.fromisoformat(history[0]["ts"])
        pts = [((datetime.fromisoformat(h["ts"]) - t0).total_seconds() / 86400.0, (h.get("peak") if h.get("peak") is not None else h["value"])) for h in history if h.get("value") is not None]
        lr = _linear(pts)
        if lr:
            slope, icpt = lr
            span = max(pts[-1][0], 1)
            m["trend"] = {"slope_per_day": round(slope, 4), "growth_pct_per_month": round(100.0 * slope * 30 / max(mean(p for _, p in pts) or 1, 1e-9), 1),
                          "direction": "growing" if slope > 0.002 * (mean(p for _, p in pts) or 1) else "declining" if slope < -0.002 * (mean(p for _, p in pts) or 1) else "stable"}
            f = []
            for months in (3, 6, 12):
                d = pts[-1][0] + 30 * months
                v = max(0.0, slope * d + icpt)
                f.append({"months": months, "value": round(v, 1), "pct": round(100.0 * v / licensed, 1) if licensed else None})
            m["forecast"] = f
            if licensed and slope > 0:
                days = (licensed - (slope * pts[-1][0] + icpt)) / slope
                m["days_to_limit"] = int(days) if days > 0 else 0
            _ = span
    pct = m["peak_pct"] if m["peak_pct"] is not None else m["consumption_pct"]
    if pct is not None:
        fc12 = (m.get("forecast") or [{}] * 3)[-1].get("pct") if m.get("forecast") else None
        m["risk"] = ("critical" if pct >= 100 else "high" if pct >= 90 else "medium" if pct >= 75 or (fc12 or 0) >= 100 else "low")
    state, reason = meter_state(licensed, cur)
    has_usage = cur is not None
    m["usage"] = {"status": state, "reason": reason, "meter": state == "validated", "source": usage_source if has_usage else None,
                  "basis": usage_basis if has_usage else None, "scope": usage_scope if has_usage else None,
                  "text": ("Usage Data Not Available" if state in ("not_available", "invalid") else
                           "Usage exceeds the licensed value - verify" if state == "exceeds_licence" else None),
                  "peak_text": None if peak is not None else "Not Available In Bundle",
                  "current_text": None if has_usage else "Not Available In Bundle"}
    if state != "validated" and not trusted:       # a derived rate that fails validation never becomes a ratio, a risk or a finding
        m["consumption_pct"] = m["peak_pct"] = None
        m["risk"] = "unknown"
        m["forecast"] = []
    return m


_CAPACITY_NOTE = {
    "deployed": "deployed licences on active hosts that have not expired and feed the licence pool; utilisation is measured against the EPS/FPM allocated in the pool",
    "fallback": "no deployed, unexpired licence was found; every non-disabled licence is shown",
}


def _fmt(n: float | int | None) -> str:
    return f"{int(n):,}" if n is not None else "Not Available"


APP_HOST_REASON = ("App Host licence: no EPS/FPM is allocated to this host in license_pool_allocation, so it adds no event or flow capacity to the licence pool "
                   "(an App Host runs applications; it is not an event or flow processor)")


def summarise_records(disc: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Collapse decoded licence records into the entitlement figures the page shows.  Nothing is estimated.

    A record is entitlement when it is a *current* ``license_key`` row, deployed, not expired, on a host that is not deleted and carries
    EPS or FPM, and it contributes to the licence pool.  An App Host licence contributes only when the pool actually allocates EPS/FPM to
    its host.  EPS uses the limit that matches the holding host's role (console / non-console).  Every other row is listed with the reason
    it was left out, so the total can be audited.  ``*_deployed`` is the raw sum of every deployed, active licence including non-pool ones."""
    recs = (disc or {}).get("records", [])
    pool_hosts = {str(p.get("serverhost_id")) for p in (disc or {}).get("pool", []) if (p.get("allocated_eps") or p.get("allocated_fpm")) and p.get("serverhost_id")}
    cur = [r for r in recs if r.get("current")]
    cap = [r for r in cur if r.get("event_limit") or r.get("console_event_limit") or r.get("flow_limit")]

    def not_pool(r: dict[str, Any]) -> bool:
        return bool(r.get("is_app_host")) and str(r.get("serverhost_id")) not in pool_hosts
    deployed_all = [r for r in cap if r["status"] == "Deployed"]
    counted = [r for r in deployed_all if not not_pool(r)]
    basis = "deployed"
    if not counted:
        counted = [r for r in cap if r["status"] != "Disabled" and not not_pool(r)]
        basis = "fallback"
    for r in cap:                                        # record the decision on the record itself, so the GUI and the reports can show it
        r["pool_contribution"] = {"counted": r in counted, "reason": None if r in counted else (APP_HOST_REASON if not_pool(r) and r["status"] == "Deployed" else None)}

    def ev(r: dict[str, Any]) -> int:
        return (r["event_limit"] if r.get("event_limit") is not None else r.get("console_event_limit")) or 0
    eps = sum(ev(r) for r in counted) if counted else None
    fpm = sum(r["flow_limit"] or 0 for r in counted) if counted else None
    eps_deployed = sum(ev(r) for r in deployed_all) if deployed_all else None
    fpm_deployed = sum(r["flow_limit"] or 0 for r in deployed_all) if deployed_all else None
    dated = [r for r in counted if r.get("expiration")]
    expiry = min((r["expiration"] for r in dated), default=None)
    perpetual = bool(counted) and not dated and all(r.get("perpetual") for r in counted)
    statuses = [r["status"] for r in counted]
    if not counted:
        status = "Unknown"
    elif "Expired" in statuses:
        status = "Expired"
    elif all(x == "Deployed" for x in statuses):
        status = "Deployed"
    elif "Pending" in statuses:
        status = "Pending"
    else:
        status = statuses[0]
    types = sorted({r["kind"] for r in counted if r.get("kind")})
    counted_ids = {r["id"] for r in counted}
    reasons = {"Expired": "Licence expired", "Pending": "Not deployed", "Disabled": "Holding host removed from the deployment"}
    excluded: list[dict[str, Any]] = []
    for r in cap:
        if r["id"] not in counted_ids:
            why = APP_HOST_REASON if not_pool(r) and r["status"] == "Deployed" else reasons.get(r["status"], r["status"])
            excluded.append({"id": r["id"], "identity": r.get("identity"), "host": r.get("hostname"), "reason": why, "eps": ev(r), "fpm": r.get("flow_limit") or 0})
    n_addon = sum(1 for r in cur if r not in cap)
    n_hist = sum(1 for r in recs if not r.get("current"))
    by_mh: dict[str, int] = {}
    for r in counted:
        if r.get("managed_host_id"):
            by_mh[r["managed_host_id"]] = by_mh.get(r["managed_host_id"], 0) + 1
    stale = [r for r in counted if r.get("serverhost_removed")]
    unknown_role = [r for r in counted if r.get("is_console") is None]
    tmpl = [r for r in counted if is_template(r)]
    app_hosts = [r for r in deployed_all if not_pool(r)]
    lower_eps = (eps or 0) - sum(ev(r) for r in tmpl) if eps is not None else None
    lower_fpm = (fpm or 0) - sum(r["flow_limit"] or 0 for r in tmpl) if fpm is not None else None
    calc = {
        "template_value_records": {"records": len(tmpl), "eps": sum(ev(r) for r in tmpl), "fpm": sum(r["flow_limit"] or 0 for r in tmpl), "lower_bound_eps": lower_eps, "lower_bound_fpm": lower_fpm},
        "app_host_records": {"records": len(app_hosts), "eps": sum(ev(r) for r in app_hosts), "fpm": sum(r["flow_limit"] or 0 for r in app_hosts), "ids": [r["id"] for r in app_hosts]},
        "deployed_capacity": {"eps": eps_deployed, "fpm": fpm_deployed, "records": len(deployed_all)},
        "records_read": len(cur), "records_counted": len(counted), "records_excluded": len(excluded) + n_addon + n_hist,
        "excluded": excluded[:60], "excluded_summary": {"expired_or_undeployed_or_removed": len(excluded) - len(app_hosts), "app_host_licences_not_in_pool": len(app_hosts),
                                                         "add_on_licences_without_eps_fpm": n_addon, "history_rows_not_counted": n_hist},
        "console_licences": sum(1 for r in counted if r.get("is_console")), "non_console_licences": sum(1 for r in counted if r.get("is_console") is False),
        "role_unknown_licences": len(unknown_role),
        "managed_hosts_with_multiple_licences": sum(1 for v in by_mh.values() if v > 1),
        "on_removed_serverhost": {"records": len(stale), "eps": sum(ev(r) for r in stale), "fpm": sum(r["flow_limit"] or 0 for r in stale)},
        "temporary_counted": sum(1 for r in counted if r.get("type") == "temporary"),
        "rule": "Deployed, unexpired current licence_key rows whose managed host is not deleted and that contribute to the licence pool. EPS uses consoleEventLimit for the Console and nonConsoleEventLimit for managed hosts (the lower consoleEventLimit when the host role is unknown); FPM uses flowLimit. Licence history, expired, undeployed, App Host and add-on (QVM/QRM/Forensics) rows are not counted. Rows are never de-duplicated by activation key: one key legitimately covers many hosts.",
        "removed_serverhost_note": ("Licence rows that point at a removed serverhost are still counted: leaving them out would make the licensed total smaller than the EPS the pool has allocated, which a working pool cannot do."
                                    if stale else None),
    }
    return {"eps_licensed": eps, "fpm_licensed": fpm, "eps_deployed": eps_deployed, "fpm_deployed": fpm_deployed, "expiry": expiry, "type": ", ".join(types) or None,
            "perpetual": perpetual, "status": status, "basis": basis, "basis_note": _CAPACITY_NOTE[basis] if counted else None,
            "counted_ids": [r["id"] for r in counted], "apps_licensed": None, "calculation": calc}


def is_template(r: dict[str, Any]) -> bool:
    """A 'timebomb' key carrying exactly QRadar's temporary-key defaults (5,000 console / 10,000 managed-host EPS, 200,000 FPM).  Such rows are
    counted, but they are the values QRadar gives a host before a purchased key is applied, so they are reported separately."""
    return (r.get("license_type") == "timebomb" and r.get("console_event_limit") == 5000 and r.get("non_console_event_limit") == 10000
            and r.get("flow_limit") == 200000)


def reconcile(licensed: float | None, allocated: float | None, unit: str, lower: float | None = None) -> dict[str, Any]:
    """Compare the entitlement (licence records that feed the pool) with the shared pool's allocation.  QRadar never allows the pool to be
    over-allocated while it is working, so allocated > entitlement means the licence records and the pool disagree.  ``unallocated`` is the
    entitlement the pool has not handed out (what License Pool Management shows as Unallocated)."""
    r: dict[str, Any] = {"licensed": licensed, "allocated": allocated, "unallocated": None, "status": "not_validated", "note": None, "lower_bound": lower}
    if licensed is None:
        r["note"] = f"No licensed {unit} could be determined from the licence records."
    elif allocated is None:
        r["note"] = f"No licence pool allocation was found, so the licensed {unit} could not be cross-checked."
    else:
        r["unallocated"] = licensed - allocated
        if allocated > licensed:
            r["status"] = "conflict"
            r["note"] = (f"The pool allocates {_fmt(allocated)} {unit} but the licence records only add up to {_fmt(licensed)}: a working QRadar pool cannot be "
                         f"over-allocated, so the licence records and the pool disagree. Utilisation is calculated against the pool allocation; the total entitlement is not shown as validated.")
        elif lower is not None and lower < licensed and lower >= allocated:
            r["status"] = "unconfirmed"
            r["note"] = (f"Licensed {unit} is {_fmt(licensed)}, of which {_fmt(licensed - lower)} comes from records that carry QRadar's temporary-key default values. "
                         f"Without them the entitlement would be {_fmt(lower)}. The pool allocation ({_fmt(allocated)}) is covered either way, so the bundle cannot decide between the two: "
                         f"confirm the {unit} total in License Pool Management. Usage is low against both values.")
        else:
            r["status"] = "consistent"
            r["note"] = (f"The licences that feed the pool add up to {_fmt(licensed)} {unit}; {_fmt(allocated)} is allocated, leaving {_fmt(licensed - allocated)} {unit} unallocated "
                         f"(derived from the licence records and the pool allocation).")
    return r


def pool_figures(pool: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum the per-host license_pool_allocation rows (allocated / average / peak rates)."""
    def tot(k: str) -> float | None:
        v = [p[k] for p in pool if p.get(k) is not None]
        return sum(v) if v else None
    return {"allocated_eps": tot("allocated_eps"), "allocated_fpm": tot("allocated_fpm"), "average_eps": tot("average_eps"),
            "average_fpm": tot("average_fpm"), "peak_eps": tot("peak_eps"), "peak_fpm": tot("peak_fpm"),
            "calculated_at": next((p["calculated_at"] for p in pool if p.get("calculated_at")), None)}


def evidence(disc: dict[str, Any], lic: dict[str, Any], pool: dict[str, Any], eps: dict[str, Any], fpm: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per licensing value: where it came from, what was read, what it became and how it was calculated."""
    files = disc.get("source_files") or {}
    out: list[dict[str, Any]] = []
    counted = set(lic.get("counted_ids") or [])

    def add(metric: str, component: str, value: Any, *, table: str, record: Any, host: Any, extracted: str, method: str, status: str, file: str | None = None) -> None:
        out.append({"metric": metric, "component": component, "source_file": file or files.get(table), "source_table": table, "record_id": record, "host": host,
                    "extracted": extracted, "normalised": value, "method": method, "status": status})
    for r in disc.get("records", []):
        if not r.get("current"):
            continue
        tbl = r.get("source") or "license_key"
        base = dict(table=tbl, record=r.get("id"), host=r.get("hostname"), file=r.get("file"))
        in_pool = r.get("id") in counted
        why = (r.get("pool_contribution") or {}).get("reason") or (f"{r['status']}: not counted" if r["status"] != "Deployed" else None)
        if r.get("event_limit") is not None:
            lim = "nonConsoleEventLimit" if r.get("is_console") is False and r.get("non_console_event_limit") is not None else "consoleEventLimit"
            add("EPS", "entitlement" if in_pool else "excluded", r["event_limit"], extracted=f"{lim}={r['event_limit']} ({r.get('identity')})",
                method=r.get("event_limit_basis") or lim, status="validated" if in_pool else f"excluded - {why}", **base)
        if r.get("flow_limit") is not None:
            add("FPM", "entitlement" if in_pool else "excluded", r["flow_limit"], extracted=f"flowLimit={r['flow_limit']} ({r.get('identity')})",
                method="licence flowLimit (flows per minute)", status="validated" if in_pool else f"excluded - {why}", **base)
    for p in disc.get("pool", []):
        base = dict(table="license_pool_allocation", record=p.get("id"), host=p.get("hostname"))
        raw = p.get("raw") or {}
        for metric, key, unit_keys in (("EPS", "eps", ("allocated_eps_rate", "average_eps_rate", "peak_eps_rate")), ("FPM", "fpm", ("allocated_fps_rate", "average_fps_rate", "peak_fps_rate"))):
            for comp, col, field in zip(("allocated", "current", "peak"), unit_keys, (f"allocated_{key}", f"average_{key}", f"peak_{key}")):
                if p.get(field) is not None:
                    add(metric, comp, p[field], extracted=f"{col}={raw.get(col)}", method={"allocated": "pool allocation of this host", "current": "pool average rate at its last calculation",
                                                                                          "peak": "pool recorded peak rate"}[comp], status="validated", **base)
    for name, m in (("EPS", eps), ("FPM", fpm)):
        add_row = dict(table="derived", record=None, host="deployment")
        if m.get("unallocated") is not None:
            add(name, "unallocated", m["unallocated"], extracted=f"entitlement {m['reconciliation']['licensed']} - allocated {m['allocated']}", method="entitlement minus allocated",
                status="derived", **add_row)
        if m.get("capacity") is not None and m.get("consumption_pct") is not None:
            add(name, "utilisation", m["consumption_pct"], extracted=f"current {m['current']} / {m.get('capacity_basis')} {m['capacity']}", method="current / allocated x 100", status="derived", **add_row)
        if m.get("capacity") is not None and m.get("peak_pct") is not None:
            add(name, "peak_utilisation", m["peak_pct"], extracted=f"peak {m['peak']} / {m.get('capacity_basis')} {m['capacity']}", method="peak / allocated x 100", status="derived", **add_row)
    return out


ANALYSIS_REVISION = 3  # bump when the stored a_licensing shape changes; older stored results are recomputed on read


def licensing_outdated(stored: Any) -> bool:
    """True when a stored a_licensing was produced by an older release (no or older ``analysis_revision``) and must be recomputed."""
    return isinstance(stored, dict) and stored.get("analysis_revision") != ANALYSIS_REVISION


def allocation_block(pool_rows: list[dict[str, Any]], pool: dict[str, Any], rec_eps: dict[str, Any], rec_fpm: dict[str, Any]) -> dict[str, Any]:
    """The single normalised licensing figures every consumer (cards, table, gauges, graph, risk, health score, AI, reports) reads.
    Allocated values come ONLY from license_pool_allocation rows; they are never copied from, or estimated out of, the entitlement."""
    has = bool(pool_rows) and (pool["allocated_eps"] is not None or pool["allocated_fpm"] is not None)
    return {"allocated_eps": pool["allocated_eps"], "allocated_fpm": pool["allocated_fpm"],
            "total_entitlement_eps": None if rec_eps["status"] == "conflict" else rec_eps["licensed"],
            "total_entitlement_fpm": None if rec_fpm["status"] == "conflict" else rec_fpm["licensed"],
            "allocation_source": "license_pool_allocation" if has else None,
            "allocation_status": "validated" if has else "not_available",
            "per_host": [{"hostname": p.get("hostname"), "allocated_eps": p.get("allocated_eps"), "allocated_fpm": p.get("allocated_fpm")} for p in pool_rows]}


def _hint(usage: dict[str, Any] | None, key: str) -> dict[str, Any]:
    u = (usage or {}).get(key) or {}
    return u if u.get("current") is not None else {}


def analyse_licensing(lic: dict[str, Any], eps_hist: list[dict], fpm_hist: list[dict], current_eps: float | None,
                      current_fpm: float | None, now: datetime | None = None, discovery: dict[str, Any] | None = None,
                      usage: dict[str, Any] | None = None) -> dict[str, Any]:
    """``usage`` carries measured rates ({"eps": {current, average, peak, source, basis, scope}, "fpm": ...}).  Precedence for the
    current value: licence pool average > usage-history tables > ``usage`` > the legacy ``current_*`` arguments."""
    now = now or datetime.now(timezone.utc)
    disc = discovery or {}
    pool = pool_figures(disc.get("pool", []))
    if disc.get("records"):
        lic = {**lic, **{k: v for k, v in summarise_records(disc, now).items() if v is not None or k in ("status", "perpetual")}}
    def build(name: str, key: str, hist: list[dict], legacy: float | None, unit: str, cap_value: float | None) -> dict[str, Any]:
        pool_avg, pool_peak = pool[f"average_{key}"], pool[f"peak_{key}"]
        u = _hint(usage, key)
        lv = cap_value
        if pool_avg is not None:
            return _metric(name, lv, hist, pool_avg, unit, pool_peak, pool_avg, "license_pool_allocation (licence pool average at its last calculation)")
        if hist:
            return _metric(name, lv, hist, None, unit, pool_peak, None, "usage history table")
        if u:
            return _metric(name, lv, hist, u["current"], unit, u.get("peak"), u.get("average"), u.get("source"), u.get("basis"), u.get("scope"),
                           trusted=False)
        return _metric(name, lv, hist, legacy, unit, pool_peak, None, "managedhost / log source rates" if legacy is not None else None,
                       "sum of the per-host or per-log-source rates recorded in the QRadar database" if legacy is not None else None)

    tv = (lic.get("calculation") or {}).get("template_value_records") or {}
    rec_eps = reconcile(lic.get("eps_licensed"), pool["allocated_eps"], "EPS", tv.get("lower_bound_eps"))
    rec_fpm = reconcile(lic.get("fpm_licensed"), pool["allocated_fpm"], "FPM", tv.get("lower_bound_fpm"))

    def denominator(rc: dict[str, Any]) -> tuple[float | None, str | None]:
        """The capacity every utilisation figure is measured against: the validated pool allocation only.  The entitlement is never
        substituted for it - without an allocation utilisation is Not Available."""
        if rc["allocated"]:
            return rc["allocated"], "allocated"
        return None, None
    d_eps, d_eps_basis = denominator(rec_eps)
    d_fpm, d_fpm_basis = denominator(rec_fpm)
    eps = build("EPS", "eps", eps_hist, current_eps, "events/s", d_eps)
    fpm = build("FPM", "fpm", fpm_hist, current_fpm, "flows/min", d_fpm)
    for m, rc, dv, db, key in ((eps, rec_eps, d_eps, d_eps_basis, "eps"), (fpm, rec_fpm, d_fpm, d_fpm_basis, "fpm")):
        m["reconciliation"] = rc
        m["allocated"], m["unallocated"] = rc["allocated"], rc["unallocated"]
        m["capacity"], m["capacity_basis"] = dv, ("Allocated from the licence pool" if db == "allocated" else None)
        m["deployed_capacity"] = lic.get(f"{key}_deployed")
        # total entitlement is only shown when the licence records and the pool agree; a conflict means the records cannot be trusted as a total
        m["licensed"] = None if rc["status"] == "conflict" else rc["licensed"]
        m["entitlement_status"] = rc["status"]
    expiry_days = None
    if lic.get("expiry"):
        try:
            exp = datetime.fromisoformat(str(lic["expiry"]))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            expiry_days = (exp - now).days
        except ValueError:
            pass
    ranks = {"unknown": -1, "low": 0, "medium": 1, "high": 2, "critical": 3}
    worst = max((eps["risk"], fpm["risk"]), key=lambda r: ranks[r])
    if expiry_days is not None and expiry_days < 0:
        worst = "critical"
    elif expiry_days is not None and expiry_days < 60 and ranks[worst] < 2:
        worst = "high"
    recs = disc.get("records", [])
    status = lic.get("status") or ("Expired" if expiry_days is not None and expiry_days < 0 else None)
    has_values = bool(lic.get("eps_licensed") or lic.get("fpm_licensed") or pool["allocated_eps"] or pool["allocated_fpm"] or eps_hist or fpm_hist)
    dd = disc.get("discovery") or {}
    has_data = bool(has_values or recs or disc.get("pool") or dd.get("values_found"))
    if lic.get("perpetual"):
        label = "Perpetual"
    elif lic.get("expiry"):
        label = str(lic["expiry"])[:10]
    else:
        label = None
    return {"eps": eps, "fpm": fpm, "app_framework": {"licensed": lic.get("apps_licensed")},
            "expiry": lic.get("expiry"), "expiry_days": expiry_days, "expiration_label": label, "perpetual": bool(lic.get("perpetual")),
            "license_status": status, "license_type": lic.get("type"), "capacity_basis": lic.get("basis_note"),
            "utilisation_risk": worst, "has_data": has_data, "counted_ids": lic.get("counted_ids") or [],
            "licensed_validated": bool(d_eps or d_fpm or rec_eps["licensed"] or rec_fpm["licensed"]),
            "analysis_revision": ANALYSIS_REVISION,
            "allocation": allocation_block(disc.get("pool", []), pool, rec_eps, rec_fpm),
            "entitlement_confirmed": rec_eps["status"] == "consistent" and rec_fpm["status"] == "consistent",
            "evidence": evidence(disc, lic, pool, eps, fpm),
            "usage_validated": bool(eps["usage"]["meter"] or fpm["usage"]["meter"]),
            "calculation": {**(lic.get("calculation") or {}), "eps": rec_eps, "fpm": rec_fpm},
            "licenses": recs, "pool": disc.get("pool", []), "pool_totals": pool, "discovery": dd, "as_of": disc.get("as_of"),
            "assumptions": ["Utilisation is measured against the EPS/FPM allocated in the licence pool; the total entitlement, the deployed licence records, the allocation, the current rate and the peak are separate figures.",
                            "Flow figures are flows per minute: allocated_fps_rate equals the licence flowLimit, which is a per-minute limit.",
                            "Current EPS/FPM are the licence pool's average rate at its last calculation; peak is the pool's recorded peak."]
            if disc.get("pool") else []}


def app_framework(app_hosts: list[dict[str, Any]], records: list[dict[str, Any]], apps: list[dict[str, Any]],
                  allocated_mb: int | None, default_app_mb: int | None) -> dict[str, Any]:
    """Licensed app hosts, installed applications and the memory left on the app hosts.  Uses only recorded numbers."""
    lic_by_mh: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        if r.get("current") and r.get("managed_host_id"):
            lic_by_mh.setdefault(str(r["managed_host_id"]), []).append(r)
    hosts = []
    for h in app_hosts:
        ls = [r for r in lic_by_mh.get(str(h["id"]), []) if r["status"] == "Deployed"]
        hosts.append({"id": h["id"], "hostname": h["hostname"], "licensed": bool(ls), "licence": ls[0]["identity"] if ls else None,
                      "status": ls[0]["status"] if ls else "No deployed licence", "cpu_cores": h.get("cpu_cores"),
                      "memory_mb": round(h["memory_bytes"] / 1024 / 1024) if h.get("memory_bytes") else None})
    total = sum(h["memory_mb"] or 0 for h in hosts) or None
    return {"licensed": sum(1 for h in hosts if h["licensed"]), "app_hosts": len(app_hosts), "hosts": hosts,
            "installed_apps": len(apps), "running_apps": sum(1 for a in apps if a.get("status") == "running"),
            "allocated_memory_mb": allocated_mb, "total_memory_mb": total,
            "available_memory_mb": (total - allocated_mb) if total is not None and allocated_mb is not None else None,
            "default_app_memory_mb": default_app_mb}
