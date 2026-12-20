"""Host-wise licensing: one record per eligible managed host, never a deployment total posing as a host's allocation.

Inventory.  The deployment topology (deployment.xml + managedhost + deployed components) is the authoritative list of current hosts.  Hosts the
topology excluded (managedhost status Deleted / Removed) and hosts whose status could not be resolved (``unknown``) are never offered; a licence or
pool row that points at such a host is reported under ``excluded`` / ``unresolved`` with the reason, so nothing is silently dropped or added.

Identity.  The managed-host id is the stable key.  ``license_key.host_id`` and ``license_pool_allocation.host_id`` are serverhost ids, and
``serverhost.managed_host_id`` maps them to the managed host (see :func:`app.parsers.licensing.host_maps`).  The topology node carries the same id.
Hostnames are display text only: two tables can spell the same host differently.

Figures.  For one host:
  * allocated EPS / FPM  = that host's ``license_pool_allocation`` row(s) only (never the deployment sum),
  * current / peak       = the pool's average / peak at its last calculation for that host,
  * EPS history          = the pipeline files of that host's own package, with the same host's allocation as the threshold,
  * entitlement          = that host's own current, deployed, unexpired licence records (never the deployment total).
Anything the bundle does not contain for that host is ``None`` with a reason; another host's value is never borrowed.
"""
from __future__ import annotations

from typing import Any

from app.analysis import licensing as lic_an

RANK = {"unknown": -1, "low": 0, "medium": 1, "high": 2, "critical": 3}
ROLE_ORDER = ["Console", "EP", "EC", "FP", "DN", "App Host", "Extension"]
ROLE_LABEL = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "FC": "Flow Collector", "DN": "Data Node",
              "App Host": "App Host", "Extension": "Extension Host"}


def _num(v: Any) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def role_label(role: str | None) -> str:
    return ROLE_LABEL.get(role or "", role or "Managed host")


def eligible_nodes(topo: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Current hosts of the deployment, Console first.  Deleted / removed hosts are in ``topo['excluded']`` and are never part of this list."""
    unresolved = {str(x.get("id")) for x in (topo or {}).get("unknown", [])}      # ADDING / ADD_FAILED with no deployed component: not a current host
    excluded = {str(x.get("id")) for x in (topo or {}).get("excluded", [])}
    nodes = [n for n in (topo or {}).get("nodes", []) if n.get("id") and str(n["id"]) not in unresolved | excluded]
    return sorted(nodes, key=lambda n: (ROLE_ORDER.index(n.get("role")) if n.get("role") in ROLE_ORDER else len(ROLE_ORDER), str(n.get("hostname") or n.get("id"))))


def _utilisation(value: float | None, capacity: float | None) -> float | None:
    return round(100.0 * value / capacity, 4) if value is not None and capacity else None


def _risk_from(avg_pct: float | None, peak_pct: float | None) -> str:
    """The same documented thresholds the deployment-wide metric uses (see ``_metric``): peak (else current) against the host's own allocation."""
    pct = peak_pct if peak_pct is not None else avg_pct
    if pct is None:
        return "unknown"
    return "critical" if pct >= 100 else "high" if pct >= 90 else "medium" if pct >= 75 else "low"


def _host_records(records: list[dict[str, Any]], mid: str) -> list[dict[str, Any]]:
    return [r for r in records if str(r.get("managed_host_id")) == mid and r.get("current")]


def _entitlement(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """This host's own deployed, unexpired licence records.  Reported next to, never as, the allocation."""
    deployed = [r for r in recs if r.get("status") == "Deployed" and (r.get("event_limit") or r.get("flow_limit"))]
    expiries = [r["expiration"] for r in deployed if r.get("expiration")]
    return {"eps": sum(r.get("event_limit") or 0 for r in deployed) if deployed else None, "fpm": sum(r.get("flow_limit") or 0 for r in deployed) if deployed else None,
            "records": [r.get("id") for r in deployed], "expiry": min(expiries) if expiries else None,
            "perpetual": bool(deployed) and not expiries and all(r.get("perpetual") for r in deployed),
            "types": sorted({r["kind"] for r in deployed if r.get("kind")}),
            "status": ("Expired" if any(r.get("status") == "Expired" for r in recs) and not deployed else "Deployed" if deployed else
                       (recs[0].get("status") if recs else None))}


def build_host(node: dict[str, Any], pool: list[dict[str, Any]], records: list[dict[str, Any]], view: dict[str, Any] | None, as_of: str | None) -> dict[str, Any]:
    """Licensing figures of one host.  ``view`` is that host's own EPS-history view (or None when no package of this host carried pipeline files)."""
    mid = str(node["id"])
    rows = [p for p in pool if str(p.get("managed_host_id")) == mid]
    recs = _host_records(records, mid)
    ent = _entitlement(recs)

    def tot(key: str) -> float | None:
        v = [_num(p.get(key)) for p in rows]
        v = [x for x in v if x is not None]
        return sum(v) if v else None
    a_eps, a_fpm = tot("allocated_eps"), tot("allocated_fpm")
    cur_eps, cur_fpm = tot("average_eps"), tot("average_fpm")                 # pool "current" = its average at the last calculation
    pk_eps, pk_fpm = tot("peak_eps"), tot("peak_fpm")
    has_alloc = bool(rows) and (a_eps is not None or a_fpm is not None)
    eps_pct, eps_peak_pct = _utilisation(cur_eps, a_eps), _utilisation(pk_eps, a_eps)
    fpm_pct, fpm_peak_pct = _utilisation(cur_fpm, a_fpm), _utilisation(pk_fpm, a_fpm)
    if view:                                          # this host's own measured history: average / peak / current against this host's own threshold
        thr = (view.get("threshold") or {}).get("value")
        asm = view.get("assessment") or {}
        hist = {"available": True, "stage": view.get("stage"), "basis": view.get("basis"), "current": view.get("current"), "average": view.get("average"),
                "peak": asm.get("peak_used") if asm.get("peak_used") is not None else view.get("peak_60s"), "samples": view.get("samples"),
                "span_text": (view.get("observation") or {}).get("span_text"), "threshold": thr, "average_pct": asm.get("average_pct"), "peak_pct": asm.get("peak_pct"),
                "current_pct": _utilisation(view.get("current"), thr), "scenario": asm.get("scenario"), "above_runs": (view.get("above") or {}).get("runs"),
                "source": view.get("source")}
    else:
        hist = {"available": False, "reason": ("No pipeline performance files of this host were present in the uploaded package(s), so no host-specific EPS history can be shown. "
                                               "The Console's measurements are never used as a substitute.")}
    src = "license_pool_allocation (this host's rate at the pool's last calculation)"
    scope = f"{node.get('hostname')} only"
    metrics = {}
    for name, key, unit, alloc, cur, pk in (("EPS", "eps", "events/s", a_eps, cur_eps, pk_eps), ("FPM", "fpm", "flows/min", a_fpm, cur_fpm, pk_fpm)):
        m = lic_an._metric(name, alloc, [], cur, unit, pk, cur, src, "pool average / peak of this host", scope)
        m.update({"allocated": alloc, "capacity": alloc, "capacity_basis": "Allocated to this host in the licence pool" if alloc else None, "unallocated": None,
                  "licensed": ent[key], "deployed_capacity": None, "entitlement_status": "host_records", "reconciliation": None})
        metrics[key] = m
    risks = [metrics["eps"]["risk"], metrics["fpm"]["risk"]]
    if hist["available"]:                                             # the host's own measured history against the host's own threshold
        risks.append(_risk_from(hist.get("average_pct"), hist.get("peak_pct")))
    risk = max(risks, key=lambda r: RANK[r])
    if ent["status"] == "Expired":
        risk = "critical"
    cov = {"licence_data": "available" if (rows or recs) else "not_available", "allocation": "validated" if has_alloc else "not_available",
           "eps_history": "available" if hist["available"] else "not_available"}
    notes: list[str] = []
    if not has_alloc:
        notes.append("No license_pool_allocation row exists for this host, so its allocated EPS / FPM and utilisation are Not Available.")
    if not hist["available"]:
        notes.append("EPS history: Not Available - host-specific performance data was not in the collected bundle(s).")
    if node.get("role") == "App Host" and has_alloc is False:
        notes.append("An App Host runs applications; it is not an event or flow processor and holds no pool allocation.")
    return {
        "host_id": mid, "hostname": node.get("hostname"), "ip": node.get("ip"), "role": node.get("role"), "role_label": role_label(node.get("role")),
        "serverhost_ids": sorted({str(p["serverhost_id"]) for p in rows if p.get("serverhost_id")} | {str(r["serverhost_id"]) for r in recs if r.get("serverhost_id")}),
        "allocation": {"eps": a_eps, "fpm": a_fpm, "status": "validated" if has_alloc else "not_available", "source": "license_pool_allocation" if has_alloc else None,
                       "pool_record_ids": [p.get("id") for p in rows], "calculated_at": next((p.get("calculated_at") for p in rows if p.get("calculated_at")), None) or as_of},
        "entitlement": ent,
        "usage": {"eps": {"current": cur_eps, "peak": pk_eps, "current_pct": eps_pct, "peak_pct": eps_peak_pct},
                  "fpm": {"current": cur_fpm, "peak": pk_fpm, "current_pct": fpm_pct, "peak_pct": fpm_peak_pct},
                  "basis": "license_pool_allocation: this host's average / peak rate at the pool's last calculation"},
        "eps": metrics["eps"], "fpm": metrics["fpm"], "eps_history": hist, "risk": risk, "coverage": cov, "notes": notes,
        "license_status": ent["status"], "license_type": ", ".join(ent["types"]) or None,
        "expiry": ent["expiry"], "perpetual": ent["perpetual"],
    }


def build(topo: dict[str, Any] | None, lic: dict[str, Any], eps_hist: dict[str, Any] | None, as_of: str | None) -> dict[str, Any]:
    """The host selector's data: every eligible host, why others are not offered, and a labelled (never default) deployment summary."""
    nodes = eligible_nodes(topo)
    pool, records = lic.get("pool") or [], lic.get("licenses") or []
    views = {str(v.get("host_id")): v for v in (eps_hist or {}).get("views", []) if v.get("host_id")}
    hosts = [build_host(n, pool, records, views.get(str(n["id"])), as_of) for n in nodes]
    ids = {h["host_id"] for h in hosts}
    excluded_ids = {str(x.get("id")): x for x in (topo or {}).get("excluded", [])}
    unknown_ids = {str(x.get("id")): x for x in (topo or {}).get("unknown", [])}
    skipped = []
    for p in pool:
        mid = str(p.get("managed_host_id") or "")
        if mid and mid not in ids and (p.get("allocated_eps") or p.get("allocated_fpm")):
            why = ("host was deleted / removed from the deployment" if mid in excluded_ids else
                   "host status could not be resolved from the deployment evidence" if mid in unknown_ids else "host is not part of the current deployment inventory")
            skipped.append({"host_id": mid, "hostname": p.get("hostname"), "allocated_eps": p.get("allocated_eps"), "allocated_fpm": p.get("allocated_fpm"), "reason": why})
    with_alloc = [h for h in hosts if h["allocation"]["status"] == "validated"]
    default = next((h["host_id"] for h in hosts if h["role"] == "Console"), None) or (with_alloc[0]["host_id"] if with_alloc else (hosts[0]["host_id"] if hosts else None))
    ranked = [h for h in hosts if h["risk"] != "unknown"]
    return {"hosts": hosts, "default": default, "skipped": skipped,
            "excluded_hosts": [{"host_id": str(x.get("id")), "hostname": x.get("hostname"), "reason": x.get("reason")} for x in (topo or {}).get("excluded", [])],
            "unresolved_hosts": [{"host_id": str(x.get("id")), "hostname": x.get("hostname"), "reason": x.get("reason")} for x in (topo or {}).get("unknown", [])],
            "deployment": {"hosts": len(hosts), "hosts_with_allocation": len(with_alloc),
                           "allocated_eps": sum(h["allocation"]["eps"] or 0 for h in with_alloc) if with_alloc else None,
                           "allocated_fpm": sum(h["allocation"]["fpm"] or 0 for h in with_alloc) if with_alloc else None,
                           "worst_risk": max((h["risk"] for h in ranked), key=lambda r: RANK[r]) if ranked else "unknown",
                           "label": "Sum of the validated allocations of the listed hosts - a deployment total, never the allocation of one host."},
            "policy": "Risk is calculated per host from its own allocation and measurements. The deployment figure reports the highest host risk; it is not an average."}

