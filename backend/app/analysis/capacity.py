"""EPS and infrastructure capacity planning.

Separates the problem types that need different fixes - licence shortage, wrong allocation, temporary burst, processing bottleneck,
collection bottleneck, load imbalance, storage shortage and retention mismatch - and never recommends spending without evidence.

Rules this module follows:

* only measured values are used; licensed capacity (entitlement) is kept apart from allocated capacity (licence pool) and from measured throughput
* utilisation = observed / allocated x 100; average and peak utilisation are reported separately
* EPS is never summed across pipeline stages (Event Collector -> Event Processor -> Console count the same event); each host keeps its own stages
* CPU / RAM are never combined across hosts
* a percentile or a 'recurring' verdict needs enough samples over enough time; otherwise it is stated as not available
* every recommendation is advice only; nothing is executed or moved
"""
from __future__ import annotations

import re
from typing import Any

from app.analysis import capacity_storage as cs

# decision classes
HEALTHY = "Healthy"
LICENSE_SHORTAGE = "License Shortage"
INCORRECT_ALLOCATION = "Incorrect Allocation"
TEMPORARY_BURST = "Temporary Burst"
PROCESSING_BOTTLENECK = "Processing Bottleneck"
COLLECTION_BOTTLENECK = "Collection Bottleneck"
UNKNOWN = "Unknown"

# the three technical recommendation types and the opportunity classes
OPTIMIZE, INCREASE, INVEST = "Optimize Existing Environment", "Increase Existing Capacity", "Additional Investment"
OPP_CONFIG, OPP_LICENCE, OPP_COMPUTE = "Configuration Optimization", "License Capacity Review", "Compute Capacity Review"
OPP_COLLECT, OPP_PROCESS, OPP_STORAGE = "Collection Capacity Review", "Processing Capacity Review", "Storage Expansion Review"

HIGH_UTIL = 85.0          # % of the allocation / capacity treated as "high"
HEADROOM_UTIL = 60.0      # % under which a processor or collector is considered to have room for more load
CPU_HOT_P95 = 85.0
MEM_HOT_AVG = 90.0
RECURRING_MIN_EXCURSIONS = 3
RECURRING_MIN_HOURS = 24.0
STORE_LIMIT_PCT = 85.0
INTERNAL_SOURCE = re.compile(r"health\s*metrics|sim\s*audit|system\s*notification|custom\s*rule\s*engine|anomaly\s*detection|asset\s*profiler|"
                             r"qradar\s*(classification|network\s*anomaly)|flow\s*(classification|processor)|sim\s*generic", re.I)
LICENCE_NOTICE = re.compile(r"license.*(exceed|threshold|limit)|eps.*(exceed|limit|threshold)|events? per second.*(exceed|limit)|"
                            r"temporary queue|burst (buffer|queue)|dropped events?.*licen", re.I)
EXPENSIVE_NOTICE = re.compile(r"expensive|directly to storage|parsing", re.I)
FORWARD_DEST = re.compile(r"\[(FWD\d+):([^\]]+)\]")


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def pct(observed: float | None, base: float | None) -> float | None:
    """observed / base x 100, None when either is missing or the base is not positive."""
    if observed is None or base is None or base <= 0:
        return None
    return round(observed / base * 100.0, 1)


def metric(name: str, value: float | None, unit: str, *, host: str | None, window: str | None, collected_at: str | None, source: str | None,
           validation: str, note: str | None = None) -> dict[str, Any]:
    """One value with its provenance.  ``validation``: validated | short window | derived | not available."""
    return {"name": name, "value": None if value is None else round(value, 2), "unit": unit, "host": host, "window": window,
            "collected_at": collected_at, "source": source, "validation": validation if value is not None else "not available", "note": note}


def excursions(series: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    """Contiguous runs of samples above ``threshold`` (each: start, end, peak, samples)."""
    runs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for p in series or []:
        if p["v"] > threshold:
            if cur is None:
                cur = {"start": p["t"], "start_iso": p.get("iso"), "end": p["t"], "peak": p["v"], "samples": 0}
                runs.append(cur)
            cur["end"], cur["peak"], cur["samples"] = p["t"], max(cur["peak"], p["v"]), cur["samples"] + 1
        else:
            cur = None
    return runs


def burst_profile(stage: dict[str, Any] | None, allocated: float | None) -> dict[str, Any]:
    """Classify the sampled rate against the allocation.  'recurring' needs repeated excursions over at least a day of samples."""
    if not stage:
        return {"available": False, "reason": "no pipeline samples for this host"}
    out: dict[str, Any] = {"available": True, "window_hours": stage["window_hours"], "samples": stage["samples"], "peak": stage["peak"], "average": stage["average"],
                           "peak_to_average": round(stage["peak"] / stage["average"], 1) if stage["average"] else None}
    if allocated:
        runs = excursions(stage.get("series") or [], allocated)
        out.update({"allocation": allocated, "excursions": len(runs), "excursion_list": runs[:10],
                    "peak_exceeds_allocation": stage["peak"] > allocated})
        if not runs:
            out["pattern"] = "no sampled excursion above the allocation"
        elif len(runs) >= RECURRING_MIN_EXCURSIONS and stage["window_hours"] >= RECURRING_MIN_HOURS:
            out["pattern"] = "recurring"
        elif any(r["samples"] >= 3 for r in runs) and stage["window_hours"] >= 1:
            out["pattern"] = "sustained"
        else:
            out["pattern"] = "short spike"
    out["recurring_confirmed"] = out.get("pattern") == "recurring"
    out["recurring_note"] = (None if out["recurring_confirmed"] else
                             f"recurring peaks cannot be confirmed from {stage['samples']} samples over {stage['window_hours']:g} h "
                             f"(needs {RECURRING_MIN_EXCURSIONS}+ separate excursions over {RECURRING_MIN_HOURS:g}+ h)")
    return out


def licence_decision(*, allocated: float | None, avg: float | None, peak: float | None, pool_free: float | None, other_headroom: float | None,
                     recurring: bool, licence_drops: bool, cpu_hot: bool = False, collection_drops: bool = False, throttles: float | None = None) -> dict[str, Any]:
    """The licence decision engine for ONE processor (or the whole environment).

    Scenario A - pool has unallocated EPS: redistribute before licensing.
    Scenario B - pool fully allocated: an entitlement review needs recurring peaks AND confirmed licence-related drops.
    Scenario C - another processor has unused allocation that covers the overload: redistribute before licensing.
    A single spike never leads to a licence recommendation.
    """
    if allocated is None or allocated <= 0:
        return {"class": UNKNOWN, "scenario": None, "reason": "no EPS allocation is known for this host, so utilisation cannot be judged", "recommend_licence_review": False}
    peak_pct, avg_pct = pct(peak, allocated), pct(avg, allocated)
    base = {"allocated": allocated, "average_pct": avg_pct, "peak_pct": peak_pct, "calculation": None}
    if peak is None:
        return {**base, "class": UNKNOWN, "scenario": None, "reason": "no peak EPS was measured", "recommend_licence_review": False}
    over = peak - allocated
    if over <= 0 and not licence_drops:
        if cpu_hot:
            return {**base, "class": PROCESSING_BOTTLENECK, "scenario": None, "recommend_licence_review": False,
                    "reason": f"peak {peak:g} EPS is {peak_pct:g}% of the {allocated:g} EPS allocation, so the licence is not the limit; CPU is hot"}
        if collection_drops:
            return {**base, "class": COLLECTION_BOTTLENECK, "scenario": None, "recommend_licence_review": False,
                    "reason": f"peak {peak:g} EPS is within the {allocated:g} EPS allocation yet events are dropped at the collector"}
        if throttles:
            return {**base, "class": TEMPORARY_BURST, "scenario": None, "recommend_licence_review": False,
                    "reason": f"{throttles:g} collector throttle event(s) were counted since the service started, yet the sampled peak {peak:g} EPS is {peak_pct:g}% of the "
                              f"{allocated:g} EPS allocation; recurrence is not confirmed, so this is treated as a burst, not a licence shortage"}
        return {**base, "class": HEALTHY, "scenario": None, "recommend_licence_review": False,
                "reason": f"peak {peak:g} EPS is {peak_pct:g}% and average {avg_pct if avg_pct is not None else 'n/a'}% of the {allocated:g} EPS allocation"}
    need = max(over, 0.0)
    base["calculation"] = f"peak {peak:g} - allocation {allocated:g} = {need:g} EPS over; pool unallocated {pool_free if pool_free is not None else 'unknown'}"
    if pool_free is not None and pool_free >= need and pool_free > 0:
        return {**base, "class": INCORRECT_ALLOCATION, "scenario": "A", "recommend_licence_review": False,
                "reason": f"the licence pool has {pool_free:g} unallocated EPS, enough to cover the {need:g} EPS above this allocation - redistribute before licensing"}
    if other_headroom is not None and other_headroom >= need > 0:
        return {**base, "class": INCORRECT_ALLOCATION, "scenario": "C", "recommend_licence_review": False,
                "reason": f"other processors hold {other_headroom:g} EPS of unused allocation - rebalance allocations before licensing"}
    if recurring and licence_drops:
        return {**base, "class": LICENSE_SHORTAGE, "scenario": "B", "recommend_licence_review": True,
                "reason": "the pool has no spare EPS, peaks recur and licence-related drops are confirmed - an additional-entitlement review is justified"}
    missing = [t for t, ok in (("recurring peaks", recurring), ("licence-related drops", licence_drops)) if not ok]
    return {**base, "class": TEMPORARY_BURST if not licence_drops else UNKNOWN, "scenario": "B", "recommend_licence_review": False,
            "reason": f"peak exceeds the allocation and the pool has no spare EPS, but {' and '.join(missing)} not confirmed - no licence purchase is indicated"}


# ------------------------------------------------------------------------------------------------ host views
def _slim(st: dict[str, Any] | None) -> dict[str, Any] | None:
    return None if not st else {k: v for k, v in st.items() if k != "series"}


def _comps(node: dict[str, Any]) -> set[str]:
    return {str(c).lower() for c in node.get("components") or []}


def host_roles(node: dict[str, Any]) -> dict[str, bool]:
    """What a host does, from its confirmed role and deployed components (a Console in an all-in-one runs the EC and EP components itself)."""
    c, role = _comps(node), node.get("role")
    return {"console": role == "Console", "ep": role == "EP" or "eventprocessor" in c, "ec": role == "EC" or "eventcollector" in c or "eventcollectoringress" in c,
            "dn": role == "DN" or "datanode" in c, "app": role == "App Host"}


def compute_view(sz: dict[str, Any] | None, net: dict[str, Any] | None = None) -> dict[str, Any]:
    """CPU / RAM allocation and utilisation of ONE host against the IBM sizing for its own version, hardware class and role (from ``sizing.py``)."""
    if not sz:
        return {"available": False}
    u, a = sz.get("utilisation") or {}, sz.get("actual") or {}
    cpu_hot = (u.get("cpu_p95") or 0) >= CPU_HOT_P95
    mem_hot = (u.get("mem_avg") or 0) >= MEM_HOT_AVG
    return {"available": True, "cpu": a.get("cpu"), "ram_gb": a.get("ram_gb"), "disk_gb": a.get("disk_gb"), "cpu_avg": u.get("cpu_avg"), "cpu_p95": u.get("cpu_p95"),
            "cpu_max": u.get("cpu_max"), "mem_avg": u.get("mem_avg"), "mem_max": u.get("mem_max"), "swap_avg": u.get("swap_avg"),
            "measured": bool(u.get("cpu_measured") and u.get("mem_measured")), "cpu_status": (sz.get("cpu") or {}).get("status"),
            "ram_status": (sz.get("ram") or {}).get("status"), "storage_status": (sz.get("storage") or {}).get("status"),
            "ibm_cpu_rec": (sz.get("cpu") or {}).get("rec"), "ibm_ram_rec": (sz.get("ram") or {}).get("rec"), "tier": (sz.get("tier") or {}).get("label"),
            "cpu_hot": cpu_hot, "mem_hot": mem_hot, "hot": cpu_hot or mem_hot, "virtual": sz.get("virtual"), "platform": sz.get("platform_label") or sz.get("platform"),
            "hardware_class": sz.get("hardware_class"), "network": ({"rx_kBps_avg": net.get("rx_kBps_avg"), "tx_kBps_avg": net.get("tx_kBps_avg"),
                                                                    "rx_kBps_max": net.get("rx_kBps_max"), "tx_kBps_max": net.get("tx_kBps_max"),
                                                                    "link_utilisation_pct": None, "note": "link speed is not in the bundle, so a % cannot be calculated"}
                                                                   if net else None)}


def host_eps(hostname: str, pool: dict[str, Any] | None, stages: dict[str, Any], as_of: str | None) -> dict[str, Any]:
    """Every EPS figure of one host with its provenance.  Stages stay separate: the same event is counted at the collector and again at the processor."""
    ep, ec, ing, gb = (stages.get(k) for k in ("ep", "ec", "ec_ingress", "giveback"))
    alloc = _num((pool or {}).get("allocated_eps"))
    pool_avg, pool_peak = _num((pool or {}).get("average_eps")), _num((pool or {}).get("peak_eps"))
    calc = (pool or {}).get("calculated_at") or as_of
    stage_peaks = [s["peak"] for s in (ep, ec, ing) if s]
    peak_candidates = [v for v in [pool_peak] + stage_peaks if v is not None]
    peak = max(peak_candidates) if peak_candidates else None
    avg = pool_avg if pool_avg is not None else next((s["average"] for s in (ep, ec, ing) if s), None)
    avg_src = "licence pool (last calculation)" if pool_avg is not None else next((f"pipeline {s['stage']}" for s in (ep, ec, ing) if s), None)
    p95_stage = next((s for s in (ep, ec, ing) if s), None)
    m = [metric("Allocated EPS", alloc, "EPS", host=hostname, window="licence pool", collected_at=calc, source="licence pool allocation", validation="validated"),
         metric("Average EPS", pool_avg, "EPS", host=hostname, window="licence pool average at its last calculation", collected_at=calc, source="licence pool", validation="validated"),
         metric("Peak EPS", pool_peak, "EPS", host=hostname, window="licence pool recorded peak", collected_at=calc, source="licence pool", validation="validated")]
    for label, s in (("Event Processor", ep), ("Event Collector", ec), ("Event Collector ingress", ing)):
        if s:
            w = f"{s['window_start']} - {s['window_end']} ({s['window_hours']:g} h, {s['samples']} samples)"
            short = "short window" if s["window_hours"] < 1 else "validated"
            m += [metric(f"{label} average EPS", s["average"], "EPS", host=hostname, window=w, collected_at=s.get("end_iso"), source=s["source"], validation=short),
                  metric(f"{label} peak EPS", s["peak"], "EPS", host=hostname, window=w, collected_at=s.get("end_iso"), source=s["source"], validation=short)]
    return {"allocated": alloc, "average": avg, "average_source": avg_src, "peak": peak, "peak_pool": pool_peak,
            "current": (ep or ec or ing or {}).get("current"), "max_observed": peak, "p95": (p95_stage or {}).get("p95"),
            "p95_reason": (p95_stage or {}).get("p95_reason") if p95_stage else "no pipeline samples for this host",
            "average_util_pct": pct(avg, alloc), "peak_util_pct": pct(peak, alloc), "stages": {k: _slim(v) for k, v in stages.items()},
            "throttles": (ec or ing or {}).get("total_throttles"), "license_threshold": (ec or ing or {}).get("license_threshold"),
            "dropped": {"samples": gb.get("dropped_samples"), "max_eps": gb.get("dropped_max_eps"), "rows": gb.get("dropped_rows")} if gb else None,
            "metrics": m, "series": {k: v.get("series") for k, v in stages.items() if v and v.get("series")}}


def environment_eps(lic: dict[str, Any] | None, host_views: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
    """Environment totals.  Licensed (entitlement) is kept distinct from allocated (licence pool) and from measured throughput."""
    lic = lic or {}
    e, tot = lic.get("eps") or {}, lic.get("pool_totals") or {}
    licensed, allocated = _num(e.get("licensed")), _num(tot.get("allocated_eps"))
    avg, peak = _num(tot.get("average_eps")), _num(tot.get("peak_eps"))
    max_obs = max([v for v in [peak] + [h["eps"]["max_observed"] for h in host_views if h["eps"]["max_observed"] is not None] if v is not None], default=None)
    free = round(licensed - allocated, 2) if licensed is not None and allocated is not None else None
    calc = tot.get("calculated_at") or lic.get("as_of")
    p95_reason = next((h["eps"]["p95_reason"] for h in host_views if h["eps"].get("p95_reason")), "no pipeline samples")
    p95 = next((h["eps"]["p95"] for h in host_views if h["eps"].get("p95") is not None), None)
    if licensed is not None and allocated is not None and allocated < licensed:
        notes.append(f"Licensed capacity ({licensed:g} EPS) differs from the EPS allocated in the licence pool ({allocated:g} EPS): utilisation is calculated against the "
                     f"allocation of each host, the pool still has {free:g} EPS to allocate.")
    return {"licensed": licensed, "allocated": allocated, "unallocated": free, "average": avg, "peak": peak, "max_observed": max_obs, "p95": p95, "p95_reason": None if p95 is not None else p95_reason,
            "current": _num(e.get("current")), "available": free, "average_util_pct": pct(avg, allocated), "peak_util_pct": pct(peak, allocated),
            "average_util_licensed_pct": pct(avg, licensed), "peak_util_licensed_pct": pct(peak, licensed), "calculated_at": calc,
            "metrics": [metric("Total entitlement (EPS)", licensed, "EPS", host="deployment", window="licences that feed the pool", collected_at=lic.get("as_of"), source="licence keys", validation="validated" if lic.get("licensed_validated") else "derived"),
                        metric("Allocated EPS", allocated, "EPS", host="deployment", window="licence pool", collected_at=calc, source="licence pool", validation="validated"),
                        metric("Unallocated EPS in pool", free, "EPS", host="deployment", window="licensed - allocated", collected_at=calc, source="derived", validation="derived"),
                        metric("Average EPS", avg, "EPS", host="deployment", window="licence pool average at its last calculation", collected_at=calc, source="licence pool", validation="validated"),
                        metric("Peak EPS", peak, "EPS", host="deployment", window="licence pool recorded peak", collected_at=calc, source="licence pool", validation="validated"),
                        metric("Highest rate seen at any pipeline stage", max_obs, "EPS", host="deployment", window="pipeline files + licence pool", collected_at=calc, source="pipeline CSVs", validation="short window",
                               note="A maximum, not a sum: collector and processor stages count the same events.")]}


# ------------------------------------------------------------------------------------------------ drops and notices
def drop_evidence(host: dict[str, Any] | None, notifications: list[dict[str, Any]], eps: dict[str, Any]) -> dict[str, Any]:
    """What the bundle proves about dropped events on one host, and what it does NOT prove.

    ``licence_related`` is only true when a notification names the EPS licence / threshold; a queue-full message of a forwarding
    destination or a collector protocol is a different problem and is reported as such."""
    cats = (host or {}).get("log_categories") or {}
    bl = cats.get("backlog") or {}
    dests: dict[str, int] = {}
    for s in bl.get("samples") or []:
        m = FORWARD_DEST.search(s.get("message") or "")
        if m:
            dests[f"{m.group(1)} {m.group(2)}"] = dests.get(f"{m.group(1)} {m.group(2)}", 0) + int(s.get("count") or 1)
    name = (host or {}).get("hostname")
    lic_notes = [n for n in notifications if LICENCE_NOTICE.search(n.get("message") or "") and n.get("kb_code") != "NOTIF_LIC_EXPIRED"
                 and (not n.get("hosts") or not name or name in n["hosts"])]
    exp_notes = [n for n in notifications if EXPENSIVE_NOTICE.search(n.get("message") or "") and n.get("kb_code") == "NOTIF_PIPELINE_DEGRADED"]
    gb = eps.get("dropped") or {}
    return {"log_drop_entries": int(bl.get("count") or 0), "first": bl.get("first"), "last": bl.get("last"), "peak_day": bl.get("peak_day"),
            "forward_destinations": dests, "forward_queue_full": bool(dests),
            "pipeline_drop_samples": gb.get("samples"), "pipeline_drop_max_eps": gb.get("max_eps"),
            "licence_notifications": [{"message": (n.get("message") or "")[:200], "last_seen": n.get("last_seen")} for n in lic_notes[:5]],
            "licence_related": bool(lic_notes), "expensive_notifications": [{"message": (n.get("message") or "")[:200], "last_seen": n.get("last_seen")} for n in exp_notes[:3]],
            "confirmed": bool(bl.get("count")) or bool(gb.get("samples")),
            "statement": ("Dropped-event entries exist, and a notification names the EPS licence."
                          if lic_notes and (bl.get("count") or gb.get("samples")) else
                          f"{int(bl.get('count') or 0)} dropped-event log entries exist, all naming forwarding destination(s) {', '.join(dests)} - this is a destination queue problem, not an EPS licence limit."
                          if dests and bl.get("count") else
                          "Dropped-event entries exist but their cause is not named as the EPS licence." if (bl.get("count") or gb.get("samples")) else
                          "No dropped events are recorded in the bundle (absence of evidence is reported as such, not as proof that none occurred).")}


# ------------------------------------------------------------------------------------------------ collectors / processors
def _target_ep(node: dict[str, Any], by_id: dict[str, dict[str, Any]], roles: dict[str, bool]) -> tuple[str | None, str]:
    """The Event Processor an Event Collector sends to - only when the topology confirms it."""
    if roles["ep"]:
        return node.get("hostname"), "the same host runs the Event Processor component"
    par = by_id.get(str(node.get("parent"))) if node.get("parent") is not None else None
    if par and host_roles(par)["ep"]:
        return par.get("hostname"), "deployment.xml connection"
    return None, "the connected Event Processor is not confirmed by the deployment data"


def _sources_of(sources: list[dict[str, Any]], host: str) -> list[dict[str, Any]]:
    return [s for s in sources if (s.get("host") or "") == host]


def _src_row(s: dict[str, Any]) -> dict[str, Any]:
    return {"id": s.get("id"), "name": s.get("name"), "type": s.get("type_name") or s.get("type"), "protocol": s.get("protocol"), "status": s.get("status"),
            "average_eps": s.get("eps"), "peak_eps": s.get("peak_eps"), "host": s.get("host"), "coalescing": s.get("coalescing_enabled"),
            "internal": bool(INTERNAL_SOURCE.search(f"{s.get('name') or ''} {s.get('type_name') or s.get('type') or ''}"))}


def collector_view(node: dict[str, Any], *, eps: dict[str, Any], compute: dict[str, Any], by_id: dict[str, dict[str, Any]], sources: list[dict[str, Any]],
                   layout: dict[str, Any] | None, host: dict[str, Any] | None, ep_alloc: float | None, drops: dict[str, Any]) -> dict[str, Any]:
    roles = host_roles(node)
    ep_name, ep_basis = _target_ep(node, by_id, roles)
    own = _sources_of(sources, node.get("hostname") or "")
    ec = (eps["stages"].get("ec") or eps["stages"].get("ec_ingress") or {})
    util_avg, util_peak = pct(ec.get("average"), ep_alloc), pct(ec.get("peak"), ep_alloc)
    queues = [q for q in (layout or {}).get("queues") or [] if "persistent_queue" in q["path"] and q["path"].rstrip("/") != "/store/persistent_queue"]
    queue_bytes = sum(q["size_bytes"] or 0 for q in queues)
    cats = (host or {}).get("log_categories") or {}
    errors = {k: int(cats[k]["count"]) for k in ("ingestion", "connectivity", "backlog") if cats.get(k)}
    hot = bool(compute.get("hot")) or (util_peak or 0) >= HIGH_UTIL or bool(eps.get("dropped", {}) and (eps["dropped"].get("samples") or 0) > 0)
    return {"hostname": node.get("hostname"), "ip": node.get("ip"), "role": node.get("role"), "also_processor": roles["ep"], "event_processor": ep_name, "topology_basis": ep_basis,
            "log_sources": len(own), "enabled_sources": sum(1 for s in own if s.get("enabled")), "top_sources": [_src_row(s) for s in sorted(own, key=lambda x: -(x.get("eps") or 0))[:5]],
            "average_eps": ec.get("average"), "peak_eps": ec.get("peak"), "p95_eps": ec.get("p95"), "window": f"{ec.get('window_start')} - {ec.get('window_end')}" if ec else None,
            "samples": ec.get("samples"), "ep_allocation": ep_alloc, "average_util_pct": util_avg, "peak_util_pct": util_peak,
            "throttles": ec.get("total_throttles"), "queue": {"persistent_queue_bytes": queue_bytes, "status": "no backlog on disk" if queue_bytes < 1024 * 1024 else "persistent queue holds data",
                                                          "paths": queues}, "cpu_avg": compute.get("cpu_avg"), "cpu_p95": compute.get("cpu_p95"), "mem_avg": compute.get("mem_avg"),
            "ram_gb": compute.get("ram_gb"), "network": compute.get("network"), "collection_errors": errors, "forwarding_destination_drops": drops.get("forward_destinations") or {},
            "overloaded": hot, "has_capacity": (not hot) and util_peak is not None and util_peak < HEADROOM_UTIL and bool(compute.get("measured")),
            "evidence_complete": bool(ec) and bool(compute.get("measured"))}


def processor_view(node: dict[str, Any], *, eps: dict[str, Any], compute: dict[str, Any], host: dict[str, Any] | None, drops: dict[str, Any], store: dict[str, Any] | None,
                   others_headroom: float | None, expensive: bool) -> dict[str, Any]:
    alloc = eps["allocated"]
    causes: list[dict[str, Any]] = []
    status = HEALTHY
    if alloc and (eps["peak_util_pct"] or 0) > 100:
        causes.append({"cause": "EPS allocation", "state": "suspected", "detail": f"peak {eps['peak']:g} EPS is above the {alloc:g} EPS allocation"})
    if compute.get("hot"):
        causes.append({"cause": "Compute (CPU/RAM)", "state": "confirmed", "detail": f"CPU p95 {compute.get('cpu_p95')}%, memory average {compute.get('mem_avg')}%"})
        status = PROCESSING_BOTTLENECK
    if expensive:
        causes.append({"cause": "Expensive rules or log sources / DSMs", "state": "suspected", "detail": "an 'expensive log source / parsing' notification is present; review it before adding capacity"})
    if others_headroom and alloc and (eps["peak_util_pct"] or 0) >= HIGH_UTIL:
        causes.append({"cause": "Uneven distribution", "state": "suspected", "detail": f"other processors hold {others_headroom:g} EPS of unused allocation"})
    if store and (store.get("use_pct") or 0) >= STORE_LIMIT_PCT:
        causes.append({"cause": "Storage", "state": "confirmed", "detail": f"/store is {store['use_pct']:g}% used"})
    if drops["confirmed"] and not drops["licence_related"]:
        causes.append({"cause": "Backlog / dropped events (not licence-related)", "state": "confirmed" if drops["log_drop_entries"] else "suspected", "detail": drops["statement"]})
    if not causes and eps["peak"] is None:
        status = UNKNOWN
    return {"hostname": node.get("hostname"), "ip": node.get("ip"), "role": node.get("role"), "cpu": compute.get("cpu"), "ram_gb": compute.get("ram_gb"), "allocated_eps": alloc,
            "average_eps": eps["average"], "peak_eps": eps["peak"], "p95_eps": eps["p95"], "average_util_pct": eps["average_util_pct"], "peak_util_pct": eps["peak_util_pct"],
            "cpu_avg": compute.get("cpu_avg"), "cpu_p95": compute.get("cpu_p95"), "mem_avg": compute.get("mem_avg"), "store_pct": (store or {}).get("use_pct"),
            "dropped_event_entries": drops["log_drop_entries"], "status": status, "causes": causes, "overloaded": bool(compute.get("hot")) or (eps["peak_util_pct"] or 0) >= HIGH_UTIL,
            "unused_allocation": round(alloc - eps["peak"], 1) if alloc is not None and eps["peak"] is not None and eps["peak"] < alloc else 0.0}


def redistribution(collectors: list[dict[str, Any]], processors: list[dict[str, Any]], sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Recommendation-only candidates for moving log sources from an overloaded collector to one with VERIFIED capacity.

    A target is suggested only when it exists, was measured, is not hot and has headroom.  Protocol support, routing and network reachability cannot be
    verified from a bundle, so each candidate states what must be validated first.  Nothing is moved."""
    over = [c for c in collectors if c["overloaded"]]
    targets = [c for c in collectors if c["has_capacity"]]
    rows: list[dict[str, Any]] = []
    if len(collectors) < 2:
        return {"candidates": [], "status": "not applicable", "reason": "Only one Event Collector exists in this deployment, so there is nowhere to move log sources to."}
    if not over:
        return {"candidates": [], "status": "not needed", "reason": "No Event Collector is overloaded on the measured evidence."}
    for c in over:
        for s in _sources_of(sources, c["hostname"]):
            if not (s.get("eps") or 0) or INTERNAL_SOURCE.search(s.get("name") or ""):
                continue
            tgt = next((t for t in targets if t["hostname"] != c["hostname"]), None)
            rows.append({"log_source": s.get("name"), "protocol": s.get("protocol"), "status": s.get("status"), "average_eps": s.get("eps"), "peak_eps": s.get("peak_eps"),
                         "current_collector": c["hostname"], "target_collector": tgt["hostname"] if tgt else None,
                         "target_headroom_pct": round(100 - (tgt["peak_util_pct"] or 0), 1) if tgt else None,
                         "validate_first": ["the protocol is supported on the target and reachable from the source network", "event routing and the target's Event Processor allocation can absorb the added EPS",
                                            "the change is planned in a maintenance window"] if tgt else [],
                         "reason": None if tgt else "no other collector has measured spare capacity"})
    rows.sort(key=lambda r: -(r["average_eps"] or 0))
    return {"candidates": rows[:25], "status": "candidates" if any(r["target_collector"] for r in rows) else "no verified target",
            "reason": "Recommendation only - nothing is moved automatically." if rows else "Overloaded collectors have no EPS-carrying log sources assigned."}


# ------------------------------------------------------------------------------------------------ storage / LVM / Data Node
def lvm_assessment(layout: dict[str, Any] | None, virtual: bool | None, ha: bool | None) -> dict[str, Any]:
    """Can /store be extended with LVM?  Reads lsblk / pvs / vgs / lvs / df; recommends only when capacity exists or can be provisioned.  Executes nothing."""
    if not layout or not layout.get("lvs"):
        return {"available": False, "reason": "LVS / VGS / PVS / LSBLK sections were not found for this host, so LVM expansion cannot be assessed."}
    fsx = next((f for f in layout.get("filesystems") or [] if f["mount"] == "/store"), None)
    lv = next((l for l in layout["lvs"] if l["lv"] == "store"), None)
    vg = next((v for v in layout.get("vgs") or [] if lv and v["vg"] == lv["vg"]), None)
    pvs = [p for p in layout.get("pvs") or [] if lv and p["vg"] == lv["vg"]]
    disk = next((d for d in layout.get("disks") or [] if any(c["name"] in (p["pv"].rsplit("/", 1)[-1] for p in pvs) for c in d["children"])), None)
    free_vg = (vg or {}).get("free_bytes")
    free_disk = (disk or {}).get("unpartitioned_bytes")
    out: dict[str, Any] = {"available": True, "lv": lv["lv"] if lv else None, "vg": lv["vg"] if lv else None, "fstype": (fsx or {}).get("fstype"),
                           "lv_bytes": (lv or {}).get("size_bytes"), "vg_free_bytes": free_vg, "pv_count": len(pvs), "pvs": [p["pv"] for p in pvs],
                           "disk": (disk or {}).get("name"), "disk_bytes": (disk or {}).get("size_bytes"), "unpartitioned_bytes": free_disk, "source": layout.get("source")}
    notes: list[str] = []
    if free_vg and free_vg > 1024 ** 3:
        out["state"], out["supported"] = "free extents in the volume group", True
        notes.append(f"The volume group has {free_vg / cs.GIB:.1f} GiB of unallocated extents; /store can be extended without adding hardware.")
    elif free_disk and free_disk > 1024 ** 3:
        out["state"], out["supported"] = "unpartitioned disk space", True
        notes.append(f"The disk has {free_disk / cs.GIB:.1f} GiB not yet partitioned; a new partition can be added to the volume group.")
    else:
        out["state"], out["supported"] = "no free space - the underlying disk must be grown or a disk added", bool(virtual)
        notes.append("The volume group has no free extents and the disk has no unpartitioned space, so LVM alone cannot extend /store." +
                     (" The hypervisor disk must be grown (or a second disk added) first; this is a provisioning change, not an LVM change." if virtual else
                      " Physical hardware: additional storage hardware would have to be installed first."))
    if (fsx or {}).get("fstype") not in (None, "xfs", "ext4"):
        out["supported"] = False
        notes.append(f"Filesystem {fsx['fstype']} is not one the LVM procedures cover.")
    if ha:
        notes.append("This host is in an HA pair: extending /store triggers a full resynchronisation and HA is unavailable during it.")
    notes.append("Back up first and follow the IBM 'LVM procedure' for your platform and version; changing LVM can cause data loss.")
    out["notes"] = notes
    return out


def storage_view(host: str, *, sz: dict[str, Any] | None, layout: dict[str, Any] | None, retention: dict[str, Any] | None, eps_avg: float | None, fpm_avg: float | None,
                 eps_hours: float | None, coalescing: dict[str, Any] | None, virtual: bool | None, ha: bool | None, data_nodes: list[str], ep_names: list[str],
                 assumptions: dict[str, Any] | None, role_is_console: bool) -> dict[str, Any]:
    """Forecast + LVM + Data Node reasoning for ONE host's /store.  Whole /store is never treated as events: backups and queues are separated."""
    fsx = next((f for f in (layout or {}).get("filesystems") or [] if f["mount"] == "/store"), None)
    store = None
    if fsx and fsx.get("size_bytes"):
        store = {k: fsx.get(k) for k in ("size_bytes", "used_bytes", "avail_bytes", "use_pct")}
    elif sz and (sz.get("store") or {}).get("size_gb"):
        s = sz["store"]
        store = {"size_bytes": s["size_gb"] * 1e9, "used_bytes": s["size_gb"] * 1e9 * (s.get("use_pct") or 0) / 100.0, "avail_bytes": (s.get("free_gb") or 0) * 1e9, "use_pct": s.get("use_pct")}
    backups = ((layout or {}).get("backups") or {})
    queues = [q for q in (layout or {}).get("queues") or [] if q["path"].rstrip("/") == "/store/persistent_queue"]
    other = (backups.get("total_bytes") or 0) + sum(q["size_bytes"] or 0 for q in queues)
    cards = {c["key"]: c for c in (retention or {}).get("cards") or []}
    ev_days, fl_days = (cards.get("event") or {}).get("configured_days"), (cards.get("flow") or {}).get("configured_days")
    trend = ((sz or {}).get("store") or {}).get("trend")
    fc = cs.forecast(eps=eps_avg, fpm=fpm_avg, event_days=ev_days, flow_days=fl_days, store=store, other_bytes=float(other), trend=trend, assumptions=assumptions, eps_window_hours=eps_hours)
    lvm = lvm_assessment(layout, virtual, ha)
    use = (store or {}).get("use_pct")
    co = coalescing or {}
    consumers = []
    if store:
        used = store.get("used_bytes") or 0
        consumers = [{"name": "Ariel data, indexes and other /store content", "bytes": max(0.0, used - other), "gib": round(max(0.0, used - other) / cs.GIB, 1), "basis": "used - known consumers (not measured separately)"},
                     {"name": "Configuration backups (/store/backup)", "bytes": backups.get("total_bytes") or 0, "gib": round((backups.get("total_bytes") or 0) / cs.GIB, 1),
                      "basis": f"{backups.get('count', 0)} archive file(s) listed in the BACKUPS section"},
                     {"name": "Persistent queues (/store/persistent_queue)", "bytes": sum(q["size_bytes"] or 0 for q in queues), "gib": round(sum(q["size_bytes"] or 0 for q in queues) / cs.GIB, 3), "basis": "SPILLOVER USAGE section"}]
    pressure = (use or 0) >= STORE_LIMIT_PCT
    shortfall = (fc.get("configured") or {}).get("shortfall_gib") or 0
    dn: dict[str, Any] = {"existing": data_nodes, "recommended": False}
    if pressure or shortfall > 0:
        why = []
        if data_nodes:
            why.append(f"{len(data_nodes)} Data Node(s) already exist ({', '.join(data_nodes)}); review whether the data is balanced before adding another")
        if lvm.get("available") and lvm.get("supported"):
            why.append("LVM expansion is possible and is the simpler first option")
        elif lvm.get("available"):
            why.append("LVM expansion is not possible as laid out")
        dn["reasons"] = why
        dn["recommended"] = bool(shortfall > 0 and (not lvm.get("supported")) and (use or 0) >= STORE_LIMIT_PCT)
        dn["note"] = ("A Data Node is only worth evaluating after retention, noisy sources, coalescing and LVM expansion have been reviewed; an exact node count "
                      "needs validated EPS, event size and retention inputs.")
    else:
        dn["note"] = "/store is below the recommended ceiling and the configured retention fits; no Data Node is indicated."
    return {"host": host, "available": fc.get("available", False) or bool(store), "store": store, "use_pct": use, "consumers": consumers, "forecast": fc, "lvm": lvm, "data_node": dn,
            "retention": {"event_days": ev_days, "flow_days": fl_days, "observed": (cards.get("event") or {}).get("observed", {}).get("text")},
            "coalescing": {"available": bool(co.get("available")), "disabled_active": co.get("disabled_active"), "eps_share_disabled_pct": co.get("disabled_eps_share_pct"),
                           "review": bool(co.get("available") and co.get("disabled_active") and (pressure or (use or 0) >= (co.get("thresholds") or {}).get("store_pressure_pct", 80))),
                           "wording": ("Review whether coalescing can reduce eligible repeated event storage; savings depend on how repetitive the events are and are not assumed."
                                       if co.get("available") and co.get("disabled_active") and pressure else None)},
            "pressure": pressure, "ep_count": len(ep_names)}


# ------------------------------------------------------------------------------------------------ findings
SEV_PRIORITY = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
IBM_DOC = {"pool": "IBM QRadar documentation: Shared license pool; Distributing event and flow capacity",
           "lvm": "IBM QRadar documentation: LVM procedures; Adding a second hard disk", "sizing": "IBM QRadar documentation: Capacity planning / appliance sizing"}


def finding(code: str, *, severity: str, host: str | None, title: str, observation: str, evidence: list[str], impact: str, state: str, root_cause: str,
            recommendation: list[str], rtype: str, opportunity: str, source: str, business: str = "", cls: str | None = None) -> dict[str, Any]:
    """One capacity finding in the agreed format: observation, evidence, impact, root-cause assessment, recommendation, priority, business opportunity, source."""
    return {"code": code, "severity": severity, "priority": SEV_PRIORITY[severity], "host": host, "title": title, "observation": observation, "evidence": evidence, "impact": impact,
            "root_cause_state": state, "root_cause": root_cause, "recommendation": recommendation, "recommendation_type": rtype, "opportunity": opportunity,
            "business_opportunity": business or opportunity, "source": source, "class": cls}


def _fmt(v: Any, nd: int = 0) -> str:
    return "n/a" if v is None else f"{v:,.{nd}f}".rstrip("0").rstrip(".") if nd else f"{v:,.0f}"


def build_findings(env: dict[str, Any], procs: list[dict[str, Any]], decisions: dict[str, dict[str, Any]], collectors: list[dict[str, Any]], storage: list[dict[str, Any]],
                   bursts: dict[str, dict[str, Any]], drops: dict[str, dict[str, Any]], redis: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in procs:
        d = decisions.get(p["hostname"]) or {}
        host, cls = p["hostname"], d.get("class")
        ev = [f"{p['hostname']}: allocation {_fmt(p['allocated_eps'])} EPS, average {_fmt(p['average_eps'], 1)} EPS ({_fmt(p['average_util_pct'], 1)}%), peak {_fmt(p['peak_eps'], 1)} EPS ({_fmt(p['peak_util_pct'], 1)}%)",
              f"Licence pool: licensed {_fmt(env['licensed'])}, allocated {_fmt(env['allocated'])}, unallocated {_fmt(env['unallocated'])} EPS (calculated {str(env['calculated_at'])[:10]})"]
        if d.get("calculation"):
            ev.append("Calculation: " + d["calculation"])
        b = bursts.get(host) or {}
        if b.get("recurring_note"):
            ev.append("Recurrence: " + b["recurring_note"])
        if cls == INCORRECT_ALLOCATION:
            out.append(finding("CAP_EPS_ALLOCATION", severity="high", host=host, cls=cls, title=f"EPS allocation of {host} is below its peak rate",
                               observation=f"{host} peaked at {_fmt(p['peak_eps'], 1)} EPS against an allocation of {_fmt(p['allocated_eps'])} EPS; {d['reason']}.", evidence=ev,
                               impact="Events above the allocation are throttled or dropped on this processor although licensed capacity exists elsewhere in the deployment.",
                               state="confirmed" if d.get("scenario") == "A" else "suspected", root_cause="EPS is allocated unevenly across processors; entitlement is not the limit.",
                               recommendation=["In Admin > System and License Management > License Pool Management, raise this host's EPS allocation (multiples of 100) from the unallocated pool, or rebalance it from processors with unused allocation.",
                                               "Review the allocation again after a full business cycle; do not purchase licences while the pool has unallocated EPS."],
                               rtype=OPTIMIZE, opportunity=OPP_CONFIG, source=f"get_logs: licence pool and pipeline CSVs. {IBM_DOC['pool']}.", business="Remove throttling at no licence cost by redistributing existing entitlement."))
        elif cls == LICENSE_SHORTAGE:
            out.append(finding("CAP_LICENSE_REVIEW", severity="high", host=host, cls=cls, title="Additional EPS entitlement review is justified",
                               observation=f"The licence pool has no spare EPS, peaks of {_fmt(p['peak_eps'], 1)} EPS exceed the {_fmt(p['allocated_eps'])} EPS allocation, peaks recur and licence-related drops are confirmed.",
                               evidence=ev + [d.get("reason", "")] + [n["message"] for n in (drops.get(host) or {}).get("licence_notifications", [])[:2]],
                               impact="Sustained events above the entitlement are throttled or dropped, causing detection and compliance gaps.", state="confirmed",
                               root_cause="Entitlement is fully allocated and measured demand repeatedly exceeds it.",
                               recommendation=["Review an additional EPS entitlement sized from the measured recurring peak plus headroom (the calculation above), after confirming no noisy or low-value sources can be reduced first.",
                                               "Quantities and pricing are not derived here; they must come from IBM sales."],
                               rtype=INVEST, opportunity=OPP_LICENCE, source=f"get_logs: licence pool, notifications, pipeline CSVs. {IBM_DOC['pool']}.", business="Evidence-backed licence expansion discussion."))
        elif cls == PROCESSING_BOTTLENECK:
            ex = any(c["cause"].startswith("Expensive") for c in p["causes"])
            rec = ["Investigate expensive custom rules, custom properties and DSMs first (Log Activity > expensive log sources; the 'expensive log source' notifications) before adding capacity.",
                   "Compare CPU and memory with the IBM sizing for this host's version, hardware class and role; review hypervisor CPU reservation if virtual."]
            extra = ""
            if (p["peak_util_pct"] or 0) >= HIGH_UTIL and not p["unused_allocation"] and not ex:
                rec.append("Only if tuning does not release capacity: evaluate an additional Event Processor and redistribute log sources to it.")
                extra = INVEST
            out.append(finding("CAP_PROCESSOR_OVERLOAD", severity="high", host=host, cls=cls, title=f"Event Processor {host} is compute-constrained",
                               observation=f"{host}: CPU p95 {_fmt(p['cpu_p95'], 1)}%, memory average {_fmt(p['mem_avg'], 1)}% while processing {_fmt(p['average_eps'], 1)} EPS average.", evidence=ev,
                               impact="Parsing, correlation and search latency rise; events can queue and be dropped.", state="confirmed" if not ex else "suspected",
                               root_cause="High CPU is not attributed to EPS alone; " + ("an expensive log source / parsing notification is present." if ex else "rules, DSMs and searches must be ruled out."),
                               recommendation=rec, rtype=OPTIMIZE if not extra else INCREASE, opportunity=OPP_PROCESS, source=f"get_logs: host performance (sar), pipeline CSVs. {IBM_DOC['sizing']}.",
                               business="Right-size or tune the processor before purchasing."))
        elif cls == TEMPORARY_BURST and (p["peak_eps"] or 0) > (p["allocated_eps"] or 0):
            out.append(finding("CAP_BURST", severity="low", host=host, cls=cls, title=f"Temporary EPS burst on {host}", observation=d["reason"], evidence=ev,
                               impact="Short bursts above the allocation are absorbed by the burst buffer; no recurring loss is evidenced.", state="suspected", root_cause="Isolated burst; recurrence not confirmed.",
                               recommendation=["Keep monitoring; do not license against a single spike.", "Collect at least a week of pipeline performance samples to confirm or rule out recurrence."],
                               rtype=OPTIMIZE, opportunity=OPP_CONFIG, source=f"get_logs: pipeline CSVs. {IBM_DOC['pool']}."))
    n_over = sum(1 for c in collectors if c["overloaded"])
    for c in collectors:
        if not c["overloaded"]:
            continue
        all_over = n_over == len(collectors) and len(collectors) > 1 and c["evidence_complete"]
        out.append(finding("CAP_COLLECTOR_OVERLOAD", severity="high" if all_over else "medium", host=c["hostname"], title=f"Event Collector {c['hostname']} shows collection pressure",
                           observation=f"{c['hostname']} collects {_fmt(c['average_eps'], 1)} EPS average / {_fmt(c['peak_eps'], 1)} EPS peak from {c['log_sources']} log source(s); CPU p95 {_fmt(c['cpu_p95'], 1)}%.",
                           evidence=[f"Connected Event Processor: {c['event_processor'] or 'not confirmed'} ({c['topology_basis']})", f"Persistent queue: {c['queue']['status']}", f"Collection errors: {c['collection_errors'] or 'none recorded'}"],
                           impact="Slow collection or parsing delays events before they reach the processor.", state="suspected", root_cause="Collection or parsing bottleneck; not an entitlement issue.",
                           recommendation=["Review parsing load (expensive log sources / DSMs) and protocol settings on this collector.",
                                           ("Evaluate moving log sources to another collector after validating protocol, routing and capacity." if redis.get("status") == "candidates" else
                                            "No other collector has verified capacity, so redistribution is not currently possible."),
                                           ("All collectors are overloaded: consider adding a collector." if all_over else "Adding a collector is not indicated while another collector has capacity.") +
                                           " A collector does not increase EPS entitlement or Event Processor capacity - that comes from the licence pool allocation of the parent processor."],
                           rtype=INCREASE if all_over else OPTIMIZE, opportunity=OPP_COLLECT, source=f"get_logs: topology, pipeline CSVs. {IBM_DOC['pool']}."))
    for s in storage:
        fc, cfg = s["forecast"], (s["forecast"].get("configured") or {})
        mg = fc.get("measured_growth") or {}
        left = mg.get("days_to_limit")
        short = cfg.get("shortfall_gib") or 0
        if not (s["pressure"] or short > 0 or (left is not None and left <= 30)):
            continue
        sev = ("critical" if (s["use_pct"] or 0) >= 95 else "high" if (s["pressure"] or short > 0) else "medium")
        lv = s["lvm"]
        rec = ["Review retention against business and compliance needs; shorten it only if policy allows.", "Review noisy or low-value log sources and event coalescing eligibility."]
        if s["coalescing"]["wording"]:
            rec.append(s["coalescing"]["wording"])
        if lv.get("available"):
            rec.append(("Extend /store with LVM: " if lv.get("supported") and lv["state"] != "no free space - the underlying disk must be grown or a disk added" else "LVM alone cannot extend /store: ") + " ".join(lv["notes"]))
        if s["data_node"]["recommended"]:
            rec.append("Evaluate a Data Node: " + "; ".join(s["data_node"].get("reasons") or []) + ". " + s["data_node"]["note"])
        out.append(finding("CAP_STORAGE_SHORTFALL", severity=sev, host=s["host"], title=f"/store capacity on {s['host']} needs a planned review",
                           observation=f"/store is {_fmt(s['use_pct'], 0)}% used" + (f" and grows about {mg['gib_per_day']} GiB/day ({mg['pts_per_day']} points/day), reaching the {fc['limit_pct']:g}% ceiling in about {left:g} days." if left is not None and mg else "."),
                           evidence=[f"/store {_fmt(s['store']['size_bytes'] / cs.GIB, 1)} GiB, {_fmt(s['store']['avail_bytes'] / cs.GIB, 1)} GiB available (df)", f"Measured growth window: {mg.get('window_days')} days" if mg else "No /store usage trend",
                                     f"Estimated need for {cfg.get('retention_days')} days: {cfg.get('required_gib')} GiB (range {cfg.get('required_low_gib')} - {cfg.get('required_high_gib')}); available for Ariel {cfg.get('available_gib')} GiB",
                                     f"LVM: {lv.get('state', 'not assessed')}"], impact="Retention shortens, searches slow as data is pruned early and the host is exposed to a full /store.",
                           state="confirmed" if s["pressure"] else "suspected", root_cause="Growth of event/flow data and other /store consumers; whole /store is not treated as events.", recommendation=rec,
                           rtype=OPTIMIZE if not (s["pressure"] or short > 0) else INCREASE, opportunity=OPP_STORAGE,
                           source=f"get_logs: df, lsblk, pvs/vgs/lvs, /store usage series, nva.conf. {IBM_DOC['lvm']}.", business="Plan storage before the ceiling is reached."))
        if short > 0:
            out.append(finding("CAP_RETENTION_MISMATCH", severity="high", host=s["host"], title=f"Configured retention exceeds /store capacity on {s['host']}",
                               observation=f"Configured retention of {cfg.get('retention_days')} days needs about {cfg.get('required_gib')} GiB but {cfg.get('available_gib')} GiB is available; shortfall {short} GiB.",
                               evidence=[fc["method"]], impact="The system will prune data before the configured retention is reached.", state="suspected",
                               root_cause="Retention was set without sizing /store for the measured EPS.",
                               recommendation=[f"Sustainable retention at the current rate is about {cfg.get('sustainable_days')} days (range {cfg.get('sustainable_days_low')} - {cfg.get('sustainable_days_high')}); reduce retention or add storage."],
                               rtype=OPTIMIZE, opportunity=OPP_STORAGE, source="get_logs: nva.conf retention and df; planning estimate (assumptions listed)."))
    return out


# ------------------------------------------------------------------------------------------------ orchestration
def decision_matrix(env, procs, decisions, collectors, storage, redis, sources) -> list[dict[str, Any]]:
    """The decision categories as a checklist: each row says whether the evidence triggers it.  These are categories, not automatic conclusions."""
    def row(key, label, triggered, why, action):
        return {"key": key, "label": label, "triggered": bool(triggered), "evidence": why, "action": action}
    cls = {d["class"] for d in decisions.values()}
    hot_p = [p["hostname"] for p in procs if p["overloaded"]]
    hot_c = [c["hostname"] for c in collectors if c["overloaded"]]
    st = storage[0] if storage else {}
    fc = (st.get("forecast") or {}) if st else {}
    cfg = fc.get("configured") or {}
    co = (st.get("coalescing") or {}) if st else {}
    top = sorted((s for s in sources if not INTERNAL_SOURCE.search(s.get("name") or "")), key=lambda s: -(s.get("eps") or 0))[:3]
    tot = sum(s.get("eps") or 0 for s in sources) or 0
    noisy = [s for s in top if tot and (s.get("eps") or 0) / tot >= 0.5]
    return [row("entitlement", "Insufficient entitlement", LICENSE_SHORTAGE in cls, "pool fully allocated, recurring peaks and licence-related drops required", "Review additional licensing"),
            row("distribution", "Wrong distribution", INCORRECT_ALLOCATION in cls, "peak above allocation while pool or other processors have spare EPS", "Redistribute allocations"),
            row("collector", "Overloaded Event Collector", bool(hot_c), ", ".join(hot_c) or "no collector above the threshold", "Review collection load and redistribution"),
            row("no_collection_capacity", "No collection capacity", bool(collectors) and len(hot_c) == len(collectors) and len(collectors) > 1, "every collector is overloaded", "Consider an additional Event Collector"),
            row("processor", "Overloaded Event Processor", bool(hot_p), ", ".join(hot_p) or "no processor above the threshold", "Investigate the bottleneck (rules, DSMs, backlog) before adding capacity"),
            row("compute", "Insufficient CPU / RAM", any(p["cpu_p95"] and p["cpu_p95"] >= CPU_HOT_P95 for p in procs), "CPU p95 or memory above the threshold", "Review compute sizing against IBM guidance"),
            row("uneven", "Uneven log-source distribution", len(collectors) > 1 and bool(hot_c) and len(hot_c) < len(collectors), "some collectors overloaded while others have capacity", "Reassign log sources"),
            row("ariel", "Insufficient Ariel storage", (cfg.get("shortfall_gib") or 0) > 0, f"shortfall {cfg.get('shortfall_gib')} GiB" if cfg else "no forecast", "Review storage expansion"),
            row("lvm", "Safe LVM expansion possible", bool(st) and st["lvm"].get("available") and st["lvm"].get("supported") and (st["lvm"].get("state") or "").startswith(("free", "unpart")), (st.get("lvm") or {}).get("state", "not assessed"), "Evaluate LVM expansion"),
            row("data_node", "Distributed storage justified", bool(st) and st["data_node"]["recommended"], "; ".join((st.get("data_node") or {}).get("reasons") or []) or "not indicated", "Evaluate a Data Node"),
            row("noisy", "Excessive volume from a few sources", bool(noisy), ", ".join(f"{s['name']} ({s.get('eps')} EPS)" for s in noisy) or "no source dominates", "Review noisy log sources"),
            row("coalescing", "Coalescing off", bool(co.get("review")), "coalescing disabled on active sources while storage is under pressure" if co.get("review") else "not under storage pressure or coalescing already enabled", "Evaluate suitability of coalescing"),
            row("retention", "Retention exceeds capacity", (cfg.get("shortfall_gib") or 0) > 0, f"configured {cfg.get('retention_days')} days, sustainable about {cfg.get('sustainable_days')} days" if cfg else "no forecast", "Review retention")]


def analyse(*, topology: dict[str, Any] | None, hosts: dict[str, Any] | None, sizing: dict[str, Any] | None, licensing: dict[str, Any] | None, logsources: dict[str, Any] | None,
            retention: dict[str, Any] | None, notifications: dict[str, Any] | None, perf_hosts: dict[str, Any] | None, pipeline: dict[str, dict[str, Any]] | None,
            layouts: dict[str, dict[str, Any]] | None, assumptions: dict[str, Any] | None = None) -> dict[str, Any]:
    topology, hosts, sizing, licensing = topology or {}, hosts or {}, sizing or {}, licensing or {}
    logsources, retention, notifications, perf_hosts = logsources or {}, retention or {}, notifications or {}, perf_hosts or {}
    pipeline, layouts = pipeline or {}, layouts or {}
    nodes = topology.get("nodes") or []
    by_id = {str(n["id"]): n for n in nodes}
    hosts_by = {h["hostname"]: h for h in hosts.get("hosts") or []}
    sz_by = {h["hostname"]: h for h in sizing.get("hosts") or []}
    pool_by = {p.get("hostname"): p for p in licensing.get("pool") or []}
    sources = (logsources.get("sources") or [])
    notes: list[str] = []
    items = [n for n in (notifications.get("items") or []) if n.get("status") not in ("closed", "resolved", "dismissed")]
    out: dict[str, Any] = {"available": False, "notes": notes, "hosts": [], "findings": [], "collectors": [], "processors": [], "storage": []}
    if not nodes:
        notes.append("No deployment topology was found, so host-level capacity cannot be analysed.")
        return out

    views, unit_alloc = [], {}
    for n in nodes:
        name = n.get("hostname")
        roles = host_roles(n)
        perf = next((v for k, v in perf_hosts.items() if k == name or k == n.get("perf_key")), None) or (perf_hosts.get(n.get("perf_key") or "") if perf_hosts else None)
        eps = host_eps(name, pool_by.get(name), pipeline.get(name, {}), licensing.get("as_of"))
        comp = compute_view(sz_by.get(name), ((perf or {}).get("sar_summary") or {}).get("network"))
        drops = drop_evidence(hosts_by.get(name), items, eps)
        unit_alloc[name] = eps["allocated"]
        views.append({"hostname": name, "ip": n.get("ip"), "role": n.get("role"), "role_name": hosts_by.get(name, {}).get("role_name") or n.get("role"), "roles": roles, "eps": eps,
                      "compute": comp, "drops": drops, "node": n, "log_sources": len(_sources_of(sources, name)), "source_eps": round(sum(s.get("eps") or 0 for s in _sources_of(sources, name)), 2)})
    env = environment_eps(licensing, views, notes)
    pool_free = env["unallocated"]
    expensive = any(EXPENSIVE_NOTICE.search(n.get("message") or "") and n.get("kb_code") == "NOTIF_PIPELINE_DEGRADED" for n in items)

    procs, decisions, bursts = [], {}, {}
    ep_views = [v for v in views if v["roles"]["ep"]]
    for v in ep_views:
        unused_other = sum(max(0.0, (w["eps"]["allocated"] or 0) - (w["eps"]["peak"] or 0)) for w in ep_views if w is not v and w["eps"]["allocated"])
        stage = v["eps"]["stages"].get("ep") or v["eps"]["stages"].get("ec")
        full = (pipeline.get(v["hostname"]) or {}).get("ep") or (pipeline.get(v["hostname"]) or {}).get("ec") or {}
        full_series = v["eps"]["series"].get("ep") or v["eps"]["series"].get("ec") or []
        bursts[v["hostname"]] = burst_profile({**(stage or {}), "series": full_series} if stage else None, v["eps"]["allocated"])
        throttle = v["eps"].get("throttles")
        d = licence_decision(allocated=v["eps"]["allocated"], avg=v["eps"]["average"], peak=v["eps"]["peak"], pool_free=pool_free, other_headroom=unused_other or None,
                             recurring=bursts[v["hostname"]].get("recurring_confirmed", False), licence_drops=v["drops"]["licence_related"] and v["drops"]["confirmed"],
                             cpu_hot=bool(v["compute"].get("cpu_hot")), collection_drops=bool(v["drops"]["confirmed"] and not v["drops"]["licence_related"] and False), throttles=throttle)
        decisions[v["hostname"]] = d
        store = (sz_by.get(v["hostname"]) or {}).get("store")
        procs.append({**processor_view(v["node"], eps=v["eps"], compute=v["compute"], host=hosts_by.get(v["hostname"]), drops=v["drops"], store=store, others_headroom=unused_other or None, expensive=expensive),
                      "decision": d, "burst": bursts[v["hostname"]], "full_series": None})
    ec_views = [v for v in views if v["roles"]["ec"]]
    collectors = [collector_view(v["node"], eps=v["eps"], compute=v["compute"], by_id=by_id, sources=sources, layout=layouts.get(v["hostname"]), host=hosts_by.get(v["hostname"]),
                                 ep_alloc=next((w["eps"]["allocated"] for w in ep_views if w["hostname"] == (_target_ep(v["node"], by_id, v["roles"])[0])), None), drops=v["drops"]) for v in ec_views]
    redis = redistribution(collectors, procs, sources)
    ls_cats = logsources.get("coalescing") or {}
    data_nodes = [v["hostname"] for v in views if v["roles"]["dn"] and not v["roles"]["console"]]
    storage = []
    for v in views:
        if not (v["roles"]["console"] or v["roles"]["ep"] or v["roles"]["dn"]):
            continue
        r = v["roles"]
        fpm = _num(((licensing.get("fpm") or {}).get("average")))
        storage.append(storage_view(v["hostname"], sz=sz_by.get(v["hostname"]), layout=layouts.get(v["hostname"]), retention=retention, eps_avg=v["eps"]["average"], fpm_avg=fpm,
                                    eps_hours=((v["eps"]["stages"].get("ep") or {}).get("window_hours")), coalescing=ls_cats, virtual=sz_by.get(v["hostname"], {}).get("virtual"),
                                    ha=bool(hosts_by.get(v["hostname"], {}).get("ha_role")), data_nodes=data_nodes, ep_names=[w["hostname"] for w in ep_views], assumptions=assumptions, role_is_console=r["console"]))
    for v in views:
        v.pop("node", None)
    findings = build_findings(env, procs, decisions, collectors, storage, bursts, {v["hostname"]: v["drops"] for v in views}, redis)
    # forwarding-destination queue-full messages are a distinct problem; surface them once, never as licence loss
    for v in views:
        d = v["drops"]
        if d["forward_queue_full"] and d["log_drop_entries"]:
            findings.append(finding("CAP_FORWARD_DROPS", severity="medium", host=v["hostname"], title=f"Events dropped at forwarding destination(s) from {v['hostname']}",
                                    observation=d["statement"], evidence=[f"{d['log_drop_entries']} entries between {str(d['first'])[:10]} and {str(d['last'])[:10]}", f"Destination(s): {', '.join(d['forward_destinations'])}"],
                                    impact="Events forwarded to the destination are lost while its queue is full; local storage is not affected.", state="confirmed",
                                    root_cause="The forwarding destination or network path cannot keep up - not an EPS licence limit.",
                                    recommendation=["Check the destination's availability and throughput, and the forwarding destination's queue / retry settings.", "Do not buy EPS licences for this symptom."],
                                    rtype=OPTIMIZE, opportunity=OPP_COLLECT, source="get_logs: qradar.log (ecs-ec)."))
    sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda f: sev_rank[f["severity"]])
    types = {t: [f for f in findings if f["recommendation_type"] == t] for t in (OPTIMIZE, INCREASE, INVEST)}
    kpi = {"licensed": env["licensed"], "allocated": env["allocated"], "average": env["average"], "peak": env["peak"], "available": env["unallocated"],
           "average_util_pct": env["average_util_pct"], "peak_util_pct": env["peak_util_pct"],
           "top_contributors": [{"name": s["name"], "eps": s["eps"], "protocol": s.get("protocol")} for s in (logsources.get("top_eps") or [])[:8]],
           "processor_util_pct": max([p["peak_util_pct"] for p in procs if p["peak_util_pct"] is not None] or [None]) if procs else None,
           "collector_util_pct": max([c["peak_util_pct"] for c in collectors if c["peak_util_pct"] is not None] or [None]) if collectors else None,
           "store_pct": storage[0]["use_pct"] if storage else None,
           "storage_required_gib": ((storage[0]["forecast"].get("configured") or {}).get("required_gib")) if storage else None}
    risks = [{"area": a, "level": lvl, "reason": r} for a, lvl, r in (
        ("EPS licence", "High" if LICENSE_SHORTAGE in {d["class"] for d in decisions.values()} else "Medium" if INCORRECT_ALLOCATION in {d["class"] for d in decisions.values()} else "Low",
         next((d["reason"] for d in decisions.values()), "no processor analysed")),
        ("Event processing", "High" if any(p["overloaded"] for p in procs) else "Low" if procs else "Unknown", "; ".join(p["hostname"] + ": " + p["status"] for p in procs) or "no Event Processor in the deployment data"),
        ("Event collection", "Medium" if any(c["overloaded"] for c in collectors) else "Low" if collectors else "Unknown", "; ".join(c["hostname"] + (" overloaded" if c["overloaded"] else " ok") for c in collectors) or "no Event Collector in the deployment data"),
        ("Storage", "High" if any(s["pressure"] for s in storage) else "Medium" if any(((s["forecast"].get("measured_growth") or {}).get("days_to_limit") or 999) <= 60 for s in storage) else "Low" if storage else "Unknown",
         "; ".join(f"{s['host']} /store {s['use_pct']}%" for s in storage) or "no /store data"))]
    out.update({"available": True, "environment": env, "hosts": views, "processors": procs, "collectors": collectors, "redistribution": redis, "storage": storage, "findings": findings,
                "recommendations": types, "decision_matrix": decision_matrix(env, procs, decisions, collectors, storage, redis, sources), "kpi": kpi, "risks": risks,
                "decisions": decisions, "bursts": bursts, "topology": {"collectors": len(collectors), "processors": len(procs), "data_nodes": data_nodes,
                "confirmed_links": [{"collector": c["hostname"], "processor": c["event_processor"], "basis": c["topology_basis"]} for c in collectors]},
                "units": "EPS = events/s, FPM = flows/min; storage in binary GiB/TiB (df and lvs report 1024-based sizes)",
                "assumptions": cs.merge_assumptions(assumptions), "growth_scenarios": list(cs.GROWTH_SCENARIOS), "retention_scenarios": list(cs.RETENTION_SCENARIOS)})
    if not collectors:
        notes.append("No separate Event Collector is part of this deployment; collection runs on the Console, so collector redistribution does not apply.")
    if not ep_views:
        notes.append("No Event Processor was identified in the deployment data.")
    return out
