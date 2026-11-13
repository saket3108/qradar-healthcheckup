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
    vals = [h["value"] for h in history]
    peaks = [h.get("peak", h["value"]) for h in history]
    cur = vals[-1] if vals else current
    avg = mean(vals) if vals else average_hint
    peak = max(peaks) if peaks else peak_hint          # a peak is only ever a measured peak, never a copy of the current value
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
        pts = [((datetime.fromisoformat(h["ts"]) - t0).total_seconds() / 86400.0, h.get("peak", h["value"])) for h in history]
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
    "deployed": "deployed licences on active hosts that have not expired",
    "fallback": "no deployed, unexpired licence was found; every non-disabled licence is shown",
}


def summarise_records(disc: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """Collapse decoded licence records into the entitlement figures the page shows.  Nothing is estimated."""
    recs = (disc or {}).get("records", [])
    cap = [r for r in recs if r.get("current") and (r.get("console_event_limit") or r.get("flow_limit"))]
    counted = [r for r in cap if r["status"] == "Deployed"]
    basis = "deployed"
    if not counted:
        counted = [r for r in cap if r["status"] != "Disabled"]
        basis = "fallback"
    eps = sum(r["console_event_limit"] or 0 for r in counted) if counted else None
    fpm = sum(r["flow_limit"] or 0 for r in counted) if counted else None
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
    return {"eps_licensed": eps, "fpm_licensed": fpm, "expiry": expiry, "type": ", ".join(types) or None, "perpetual": perpetual,
            "status": status, "basis": basis, "basis_note": _CAPACITY_NOTE[basis] if counted else None,
            "counted_ids": [r["id"] for r in counted], "apps_licensed": None}


def pool_figures(pool: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum the per-host license_pool_allocation rows (allocated / average / peak rates)."""
    def tot(k: str) -> float | None:
        v = [p[k] for p in pool if p.get(k) is not None]
        return sum(v) if v else None
    return {"allocated_eps": tot("allocated_eps"), "allocated_fpm": tot("allocated_fpm"), "average_eps": tot("average_eps"),
            "average_fpm": tot("average_fpm"), "peak_eps": tot("peak_eps"), "peak_fpm": tot("peak_fpm"),
            "calculated_at": next((p["calculated_at"] for p in pool if p.get("calculated_at")), None)}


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
    def build(name: str, key: str, hist: list[dict], legacy: float | None, unit: str) -> dict[str, Any]:
        pool_avg, pool_peak = pool[f"average_{key}"], pool[f"peak_{key}"]
        u = _hint(usage, key)
        lv = lic.get(f"{key}_licensed")
        if pool_avg is not None:
            return _metric(name, lv, hist, pool_avg, unit, pool_peak, pool_avg, "license_pool_allocation (licence pool average at its last calculation)")
        if hist:
            return _metric(name, lv, hist, None, unit, pool_peak, None, "usage history table")
        if u:
            return _metric(name, lv, hist, u["current"], unit, u.get("peak"), u.get("average"), u.get("source"), u.get("basis"), u.get("scope"),
                           trusted=False)
        return _metric(name, lv, hist, legacy, unit, pool_peak, None, "managedhost / log source rates" if legacy is not None else None,
                       "sum of the per-host or per-log-source rates recorded in the QRadar database" if legacy is not None else None)

    eps = build("EPS", "eps", eps_hist, current_eps, "events/s")
    fpm = build("FPM", "fpm", fpm_hist, current_fpm, "flows/min")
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
    has_values = bool(lic.get("eps_licensed") or lic.get("fpm_licensed") or eps_hist or fpm_hist)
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
            "licensed_validated": bool(lic.get("eps_licensed") or lic.get("fpm_licensed")),
            "usage_validated": bool(eps["usage"]["meter"] or fpm["usage"]["meter"]),
            "licenses": recs, "pool": disc.get("pool", []), "pool_totals": pool, "discovery": dd, "as_of": disc.get("as_of"),
            "assumptions": ["Flow figures are flows per minute: allocated_fps_rate equals the licence flowLimit, which is a per-minute limit.",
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
