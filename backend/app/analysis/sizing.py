"""IBM infrastructure sizing & hardware compliance.

Every managed host is compared with the IBM QRadar sizing guidance *for the version that was detected in the bundle*:

* virtual deployments - "System requirements for virtual appliances" (7.4 / 7.5 / 7.6)
* physical deployments - "Prerequisites for installing QRadar on your own hardware" (memory / CPU must meet or exceed the
  matching appliance specification; 256 GB minimum storage)

Status model (per metric and per host)::

    compliant            actual >= IBM suggested value            (green)
    below_recommendation actual >= IBM minimum, < suggested       (yellow)
    below_minimum        actual <  IBM minimum                    (red)
    unknown              actual value not present in the bundle   (never guessed, excluded from percentages)

The IBM tier (EPS / FPM band) is selected from measured peak rates; when a host has no rate of its own the deployment-wide peak
is used and the basis is stated.  No value is ever invented: a missing CPU / RAM / disk figure yields ``unknown``.
"""
from __future__ import annotations

from typing import Any

from app.analysis import hypervisor as hv
from app.analysis import storage_reco

STATUS_LABEL = {"compliant": "Compliant", "below_recommendation": "Below Recommendation", "below_minimum": "Below IBM Minimum", "unknown": "Not Determined"}
STATUS_ICON = {"compliant": "\u2705", "below_recommendation": "\u26a0", "below_minimum": "\u274c", "unknown": "\u2014"}
_RANK = {"compliant": 0, "unknown": 0, "below_recommendation": 1, "below_minimum": 2}
_SCORE = {"compliant": 100, "below_recommendation": 65, "below_minimum": 20}
GB = 1_000_000_000          # decimal GB: a "256 GB"/"32 GB" virtual disk or RAM allocation always reports at or above this

STORAGE_MIN_GB = 256
STORE_WARN_USED_PCT = 85.0
STORE_CRIT_USED_PCT = 95.0
STORE_WARN_DAYS = 180

# ---------------------------------------------------------------------------------------------- IBM requirement tables
# tier = (max_eps, max_fpm, cpu_min, cpu_rec, ram_min_gb, ram_rec_gb, ambiguous)   None = not a limiting dimension
# "ambiguous": the published IBM row is garbled/unclear; a shortfall is then capped at "below recommendation".
_T = tuple
_ROLES: dict[str, dict[str, Any]] = {
    "Console": {"name": "Console (All-in-One)", "model": "QRadar SIEM All-in-One Virtual 3199", "drivers": ("eps", "fpm"), "tiers": [
        (500, 25_000, 4, 24, 32, 64, False), (1_000, 50_000, 8, 24, 32, 64, False), (1_000, 100_000, 12, 24, 32, 64, False),
        (5_000, 200_000, 16, 32, 32, 64, False), (15_000, 300_000, 40, 48, 128, 128, False), (30_000, 1_200_000, 56, 80, 128, 128, False)]},
    "EP": {"name": "Event Processor", "model": "QRadar SIEM Event Processor Virtual 1699", "drivers": ("eps",), "tiers": [
        (5_000, None, 8, 24, 16, 64, False), (20_000, None, 16, 32, 16, 64, False), (40_000, None, 40, 48, 128, 128, False),
        (80_000, None, 56, 80, 128, 128, False)]},
    "EC": {"name": "Event Collector", "model": "QRadar Event Collector Virtual 1599", "drivers": ("eps",), "tiers": [
        (5_000, None, 8, 16, 12, 16, False), (20_000, None, 16, 16, 12, 16, True), (40_000, None, 40, 40, 64, 64, True),
        (80_000, None, 80, 80, 128, 128, True)]},
    "FP": {"name": "Flow Processor", "model": "QRadar SIEM Flow Processor Virtual 1799", "drivers": ("fpm",), "tiers": [
        (None, 150_000, 4, 24, 16, 64, False), (None, 300_000, 8, 24, 16, 64, False), (None, 1_200_000, 16, 32, 16, 64, False),
        (None, 2_400_000, 40, 48, 128, 128, False), (None, 3_600_000, 56, 80, 128, 128, False)]},
    "DN": {"name": "Data Node", "model": "QRadar Data Node Virtual 1400", "drivers": (), "tiers": [(None, None, 4, 16, 24, 64, False)]},
    "App Host": {"name": "App Host", "model": "QRadar App Host (medium)", "drivers": (), "tiers": [(None, None, 4, 12, 12, 64, False)]},
}
SUPPORTED_VERSIONS = ("7.4", "7.5", "7.6")
# IBM publishes identical tables for 7.4, 7.5 and 7.6; the structure is per-version so they can diverge without code change.
REQUIREMENTS: dict[str, dict[str, Any]] = {
    v: {"roles": _ROLES, "storage_min_gb": STORAGE_MIN_GB,
        "virtual_source": f"IBM QRadar {v} - System requirements for virtual appliances",
        "physical_source": f"IBM QRadar {v} - Prerequisites for installing QRadar on your own hardware"}
    for v in SUPPORTED_VERSIONS}


def table_version(version: str | None) -> tuple[str | None, str | None]:
    """('7.6', note) - the IBM table that applies to the detected version and why."""
    if not version:
        return None, "QRadar version could not be determined, so no IBM version-specific table can be selected."
    parts = str(version).split(".")
    try:
        key = f"{int(parts[0])}.{int(parts[1])}"
    except (ValueError, IndexError):
        return None, f"QRadar version '{version}' is not in major.minor form."
    if key in REQUIREMENTS:
        return key, None
    if tuple(int(x) for x in key.split(".")) > (7, 6):
        return "7.6", f"No IBM table for {key} was available; the latest published table (7.6) was used."
    return "7.4", f"No IBM table for {key} was available; the earliest published table (7.4) was used."


def _fmt(n: float | None) -> str:
    return "n/a" if n is None else (f"{n:.0f}" if abs(n - round(n)) < 0.05 else f"{n:.1f}")


def _tier(role: dict[str, Any], eps: float | None, fpm: float | None) -> tuple[tuple, str]:
    tiers = role["tiers"]
    for t in tiers:
        ok_e = t[0] is None or eps is None or eps <= t[0]
        ok_f = t[1] is None or fpm is None or fpm <= t[1]
        if ok_e and ok_f:
            return t, _tier_label(t)
    return tiers[-1], _tier_label(tiers[-1]) + " (largest published tier)"


def _tier_label(t: tuple) -> str:
    parts = []
    if t[0] is not None:
        parts.append(f"{t[0]:,} EPS or less")
    if t[1] is not None:
        parts.append(f"{t[1]:,} FPM or less")
    return " / ".join(parts) or "single published size"


def _classify(actual: float | None, minimum: float, rec: float, ambiguous: bool = False) -> str:
    if actual is None:
        return "unknown"
    if actual >= rec:
        return "compliant"
    if actual >= minimum:
        return "below_recommendation"
    return "below_recommendation" if ambiguous else "below_minimum"


def _node_perf(node: dict[str, Any], perf_hosts: dict[str, Any]) -> dict[str, Any]:
    for k in (node.get("hostname"), node.get("ip"), node.get("perf_key")):
        if k and k in perf_hosts:
            return perf_hosts[k]
    return {}


def _utilisation(perf: dict[str, Any]) -> dict[str, Any]:
    s = perf.get("sar_summary") or {}
    cpu, mem, swap = s.get("cpu") or {}, s.get("memory") or {}, s.get("swap") or {}
    u = {"cpu_avg": cpu.get("avg"), "cpu_p95": cpu.get("p95"), "cpu_max": cpu.get("max"), "mem_avg": mem.get("avg"), "mem_max": mem.get("max"),
         "swap_avg": swap.get("avg"), "swap_out_max": swap.get("so_max")}
    u["cpu_measured"] = u["cpu_avg"] is not None
    u["mem_measured"] = u["mem_avg"] is not None
    return u


def _store(perf: dict[str, Any]) -> dict[str, Any] | None:
    df = next((d for d in perf.get("df") or [] if d.get("mount") == "/store"), None)
    if not df or not df.get("size_bytes"):
        return None
    out = {"size_gb": round(df["size_bytes"] / GB, 1), "use_pct": df.get("use_pct"),
           "free_gb": round(df["avail_bytes"] / GB, 1) if df.get("avail_bytes") is not None else None}
    out["trend"] = storage_reco.trend((perf.get("fs_series") or {}).get("/store"))
    return out


# ---------------------------------------------------------------------------------------------- per-host text
def _impact(metric: str, status: str, util: dict[str, Any]) -> str:
    if metric == "cpu":
        base = ("Insufficient processing capacity delays event parsing and correlation, slows searches and reports and leaves no headroom for event bursts"
                if status == "below_minimum" else
                "Reduced processing headroom: event parsing, correlation and search latency rise first during EPS bursts, heavy searches or app activity")
    elif metric == "ram":
        base = ("Memory below the IBM minimum causes paging, search and ingestion slowdowns and risks out-of-memory process restarts"
                if status == "below_minimum" else
                "Limited memory headroom for Ariel searches, PostgreSQL and Java caches; the system adapts by caching less, which slows searches and reporting")
    else:
        base = ("Capacity below the IBM minimum cannot hold the required event/flow retention and risks data loss when the data disk fills"
                if status == "below_minimum" else
                "Limited storage headroom: retention shortens, searches slow as data is pruned early and the host is exposed to a full /store")
    return base + "."


def _recommend(metric: str, host: dict[str, Any], row: dict[str, Any], ver: str, util: dict[str, Any], virt: bool | None) -> list[str]:
    unit = "vCPU" if virt is not False else "CPU cores"
    name, role = host["hostname"], host["role_name"]
    steps: list[str] = []
    if metric == "cpu":
        steps.append(f"Increase {name} from {_fmt(row['actual'])} to at least {_fmt(row['rec'])} {unit} (IBM QRadar {ver} suggested for a {role}"
                     f" at {host['tier']['label']}; minimum {_fmt(row['min'])}).")
        steps.append("Review virtualisation CPU reservations/shares and host over-commitment so the allocation is guaranteed rather than best-effort." if virt is not False
                     else "Confirm the hardware meets or exceeds the matching IBM appliance specification before adding workload.")
    elif metric == "ram":
        steps.append(f"Increase {name} memory from {_fmt(row['actual'])} GB to at least {_fmt(row['rec'])} GB (IBM QRadar {ver} suggested for a {role}"
                     f" at {host['tier']['label']}; minimum {_fmt(row['min'])} GB).")
        steps.append("Reserve the full memory allocation in the hypervisor (no ballooning or over-commit) and restart the host in a change window - QRadar adapts to the new memory after a restart." if virt is not False
                     else "Install additional DIMMs and restart; QRadar adapts automatically provided the IBM minimum is maintained.")
    else:
        st = host.get("store") or {}
        if row["status"] == "below_minimum" and row.get("min") and row.get("actual") is not None and row["actual"] < row["min"]:
            steps.append(f"Extend {name} storage from {_fmt(row['actual'])} GB to at least {_fmt(row['min'])} GB (IBM QRadar {ver} minimum for every appliance); "
                         "size /store from event size x EPS x retention period.")
        if st.get("use_pct") is not None and st["use_pct"] >= STORE_WARN_USED_PCT:
            steps.append(f"/store is {st['use_pct']:.0f}% used ({_fmt(st.get('free_gb'))} GB free of {_fmt(st['size_gb'])} GB): extend the data volume or reduce retention before it fills.")
        tr = st.get("trend") or {}
        if tr.get("days_to_full") is not None:
            steps.append(f"At the observed growth (+{tr['per_day_pts']:.2f} points/day) /store fills in about {tr['days_to_full']:.0f} days: plan the extension now.")
        steps.append("Use hardware-backed storage meeting the IBM IOPS/throughput class for the appliance (software RAID is not supported).")
    if metric in ("cpu", "ram") and not util.get("cpu_measured" if metric == "cpu" else "mem_measured"):
        steps.append("No utilisation data exists for this host in the bundle - collect sar/dstat data to confirm the effect before and after the change.")
    steps.append(f"Re-run the health check after the change to confirm the host is compliant with IBM QRadar {ver} guidance.")
    return steps


def _correlate(host: dict[str, Any]) -> list[dict[str, Any]]:
    """Link measured utilisation to a sizing deficit - only when both are present."""
    u, out = host["utilisation"], []
    cpu_row, ram_row = host["cpu"], host["ram"]
    if u["cpu_measured"] and u["cpu_avg"] >= 85 and _RANK[cpu_row["status"]] >= 1:
        out.append({"metric": "cpu", "text": "High CPU utilization is likely related to compute resource constraints.",
                    "evidence": f"CPU averages {u['cpu_avg']:.0f}% (p95 {_fmt(u['cpu_p95'])}%) with {_fmt(cpu_row['actual'])} CPU against IBM suggested {_fmt(cpu_row['rec'])}."})
    mem_hot = u["mem_measured"] and u["mem_avg"] >= 85
    swapping = (u.get("swap_out_max") or 0) > 0        # active paging; a full-but-idle swap area with free RAM is not memory pressure
    if (mem_hot or swapping) and _RANK[ram_row["status"]] >= 1:
        why = f"memory averages {u['mem_avg']:.0f}%" if mem_hot else f"swap-out activity ({_fmt(u.get('swap_out_max'))} pages/s peak)"
        out.append({"metric": "ram", "text": "Likely memory pressure caused by undersized allocation.",
                    "evidence": f"{why.capitalize()} with {_fmt(ram_row['actual'])} GB against IBM suggested {_fmt(ram_row['rec'])} GB."})
    return out


def _severity(metric: str, row: dict[str, Any], util: dict[str, Any], corr: bool) -> str:
    if row["status"] == "below_minimum":
        return "critical" if corr else "high"
    if corr:
        return "high"
    measured = util.get("cpu_measured" if metric == "cpu" else "mem_measured") if metric in ("cpu", "ram") else False
    healthy = (util.get("cpu_avg") or 0) < 70 if metric == "cpu" else (util.get("mem_avg") or 0) < 75
    return "low" if measured and healthy else "medium"


# ---------------------------------------------------------------------------------------------- entry point
def analyse_sizing(topo: dict[str, Any] | None, env: dict[str, Any] | None, perf_hosts: dict[str, Any] | None, lic: dict[str, Any] | None) -> dict[str, Any]:
    topo, env, perf_hosts, lic = topo or {}, env or {}, perf_hosts or {}, lic or {}
    nodes = topo.get("nodes") or []
    ver_info = topo.get("version") or {}
    detected = ver_info.get("value") or env.get("version")
    tkey, vnote = table_version(detected)
    plat = (((env.get("validation") or {}).get("fields") or {}).get("platform") or {}).get("value")
    vz = [n.get("virtualization") or {} for n in nodes]
    kinds = {v.get("platform") for v in vz if v.get("platform") in (hv.VM, hv.PHYSICAL)}
    virt = None if not kinds else (hv.PHYSICAL not in kinds) if len(kinds) == 1 else None
    notes: list[str] = []
    if vnote:
        notes.append(vnote)
    if kinds:
        hyps = sorted({v["hypervisor"] for v in vz if v.get("hypervisor") not in (None, hv.UNKNOWN, hv.NOT_APPLICABLE)})
        notes.append(f"Platform was determined for each host from its own collected files ({', '.join(sorted(kinds))}"
                     + (f"; hypervisor: {', '.join(hyps)}" if hyps else "; the hypervisor is not named in the collected evidence") + ").")
    else:
        notes.append("Physical / virtual platform could not be determined; the virtual-appliance table is used because IBM requires physical hardware to meet or exceed the same appliance specification.")
    peak_eps = ((lic.get("eps") or {}).get("peak"))
    peak_fpm = ((lic.get("fpm") or {}).get("peak"))
    out: dict[str, Any] = {"available": False, "version": {"detected": detected, "ibm_table": tkey, "note": vnote}, "platform": plat,
                           "virtual": virt, "hosts": [], "correlations": [], "notes": notes, "summary": {}, "assumptions": []}
    if not tkey or not nodes:
        out["summary"] = _summary([])
        return out
    reqs = REQUIREMENTS[tkey]
    out["source"] = reqs["virtual_source"] if virt is not False else reqs["physical_source"]
    out["sources"] = [reqs["virtual_source"], reqs["physical_source"]]

    hosts: list[dict[str, Any]] = []
    for n in nodes:
        role = reqs["roles"].get(n.get("role") or "")
        if not role:
            continue
        perf = _node_perf(n, perf_hosts)
        hz = n.get("virtualization") or {}
        hvirt = True if hz.get("platform") == hv.VM else False if hz.get("platform") == hv.PHYSICAL else None
        hw = perf.get("hardware") or {}
        cpus = n.get("cpu_cores") or hw.get("cpus")
        ram_b = n.get("memory_bytes") or hw.get("memory_bytes")
        disk_b = n.get("disk_bytes") or hw.get("disk_bytes")
        own_eps, own_fpm = n.get("eps") or None, n.get("fpm") or None
        eps = own_eps if own_eps else (peak_eps if "eps" in role["drivers"] else None)
        fpm = own_fpm if own_fpm else (peak_fpm if "fpm" in role["drivers"] else None)
        basis = ("measured on this host" if (own_eps or own_fpm) else
                 "deployment-wide peak from licensing usage (no per-host rate in the bundle)" if (eps is not None or fpm is not None) else
                 "no EPS/FPM measurement available; smallest published tier used" if role["drivers"] else "IBM publishes a single size for this appliance")
        tier, label = _tier(role, eps, fpm)
        _, _, cmin, crec, rmin, rrec, amb = tier
        util = _utilisation(perf)
        store = _store(perf)
        cpu_status = _classify(float(cpus) if cpus else None, cmin, crec, amb)
        ram_gb = round(ram_b / GB, 1) if ram_b else None
        ram_status = _classify(ram_gb, rmin, rrec, amb)
        disk_gb = round(disk_b / GB, 1) if disk_b else None
        smin = reqs["storage_min_gb"]
        stor_status, stor_why = "unknown", "Disk size is not present in the bundle for this host."
        if disk_gb is not None or store:
            total = disk_gb if disk_gb is not None else (store or {}).get("size_gb")
            stor_status, stor_why = "compliant", f"{_fmt(total)} GB meets the IBM minimum of {smin} GB."
            if disk_gb is not None and disk_gb < smin:
                stor_status, stor_why = "below_minimum", f"{_fmt(disk_gb)} GB is below the IBM minimum of {smin} GB."
            elif store and store.get("use_pct") is not None and store["use_pct"] >= STORE_CRIT_USED_PCT:
                stor_status, stor_why = "below_minimum", f"/store is {store['use_pct']:.0f}% used with {_fmt(store.get('free_gb'))} GB free - insufficient capacity."
            elif store and store.get("use_pct") is not None and store["use_pct"] >= STORE_WARN_USED_PCT:
                stor_status, stor_why = "below_recommendation", f"/store is {store['use_pct']:.0f}% used ({_fmt(store.get('free_gb'))} GB free) - limited headroom."
            elif store and (store.get("trend") or {}).get("days_to_full") is not None and store["trend"]["days_to_full"] <= STORE_WARN_DAYS:
                stor_status, stor_why = "below_recommendation", f"/store is growing and is projected to fill in about {store['trend']['days_to_full']:.0f} days."
        h: dict[str, Any] = {
            "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role"), "role_name": role["name"], "model": role["model"],
            "model_source": "derived from the host role (no appliance type in the bundle)" if not n.get("appliance_type") else "bundle",
            "appliance_type": n.get("appliance_type"), "platform": hz.get("platform"), "hypervisor": hz.get("hypervisor") or hv.UNKNOWN, "virtual": hvirt,
            "virtualization_technology": hz.get("virtualization_technology"), "hardware_class": hz.get("hardware_class"), "cpu_topology": hz.get("cpu_topology"),
            "platform_label": "Physical" if hvirt is False else "Virtual" if hvirt else "Unknown", "version": n.get("version") or detected,
            "tier": {"label": label, "basis": basis, "eps": eps, "fpm": fpm, "ambiguous": amb},
            "actual": {"cpu": cpus, "ram_gb": ram_gb, "disk_gb": disk_gb}, "store": store, "utilisation": util,
            "cpu": {"status": cpu_status, "actual": cpus, "min": cmin, "rec": crec},
            "ram": {"status": ram_status, "actual": ram_gb, "min": rmin, "rec": rrec},
            "storage": {"status": stor_status, "actual": disk_gb, "min": smin, "rec": smin, "detail": stor_why}}
        for m in ("cpu", "ram", "storage"):
            h[m]["label"] = STATUS_LABEL[h[m]["status"]]
            h[m]["icon"] = STATUS_ICON[h[m]["status"]]
        known = [h[m]["status"] for m in ("cpu", "ram", "storage") if h[m]["status"] != "unknown"]
        worst = max(known, key=lambda s: _RANK[s]) if known else "unknown"
        h["status"], h["status_label"], h["status_icon"] = worst, STATUS_LABEL[worst], STATUS_ICON[worst]
        h["score"] = round(sum(_SCORE[s] for s in known) / len(known)) if known else None
        h["correlations"] = _correlate(h)
        corr_metrics = {c["metric"] for c in h["correlations"]}
        h["findings"] = []
        for m in ("cpu", "ram", "storage"):
            row = h[m]
            if _RANK[row["status"]] < 1:
                continue
            if m == "storage":
                obs = f"{h['role_name']} '{h['hostname']}': {row['detail']}"
            else:
                what = "vCPU" if (m == "cpu" and hvirt is not False) else "CPU cores" if m == "cpu" else "GB memory"
                unit = "" if m == "cpu" else " GB"
                obs = (f"{h['role_name']} '{h['hostname']}' has {_fmt(row['actual'])}{unit} {what if m == 'cpu' else 'memory'}; IBM QRadar {tkey} suggests {_fmt(row['rec'])}{unit} "
                       f"(minimum {_fmt(row['min'])}{unit}) for the {label} tier ({basis}).")
            corr = [c for c in h["correlations"] if c["metric"] == m]
            h["findings"].append({
                "metric": m, "status": row["status"], "severity": _severity(m, row, util, m in corr_metrics), "observation": obs,
                "impact": _impact(m, row["status"], util), "recommendation": _recommend(m, h, row, tkey, util, hvirt),
                "correlation": corr[0]["text"] if corr else None, "evidence": corr[0]["evidence"] if corr else None,
                "measured": (f"CPU averages {util['cpu_avg']:.0f}% (p95 {_fmt(util['cpu_p95'])}%)" if m == "cpu" and util["cpu_measured"] else
                             f"Memory averages {util['mem_avg']:.0f}%" if m == "ram" and util["mem_measured"] else None)})
        for c in h["correlations"]:
            out["correlations"].append({"host": h["hostname"], **c})
        hosts.append(h)
    out["hosts"] = hosts
    out["available"] = bool(hosts)
    out["summary"] = _summary(hosts)
    if any(h["tier"]["ambiguous"] for h in hosts):
        out["assumptions"].append("The published IBM row for the selected Event Collector tier is ambiguous; a shortfall there is reported at most as 'Below Recommendation'.")
    if any(h["tier"]["basis"].startswith("no EPS") for h in hosts):
        out["assumptions"].append("Where no EPS/FPM measurement exists the smallest published IBM tier is used, so requirements may be understated for busy hosts.")
    if any(not (h["utilisation"]["cpu_measured"]) for h in hosts):
        out["assumptions"].append("Utilisation (CPU / memory) exists only for hosts with performance data in the bundle; other hosts are assessed on allocation alone.")
    return out


def _pct(hosts: list[dict[str, Any]], metric: str, ok: tuple[str, ...]) -> float | None:
    known = [h[metric]["status"] for h in hosts if h[metric]["status"] != "unknown"]
    return round(100.0 * sum(1 for s in known if s in ok) / len(known), 1) if known else None


def _summary(hosts: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [h for h in hosts if h["score"] is not None]
    health = round(sum(h["score"] for h in scored) / len(scored)) if scored else None
    n_corr = sum(len(h["correlations"]) for h in hosts)
    if health is not None:
        health = max(0, health - 10 * min(n_corr, 3))
    grade = None if health is None else "A" if health >= 90 else "B" if health >= 80 else "C" if health >= 70 else "D" if health >= 55 else "F"
    below_rec = [h["hostname"] for h in hosts if h["status"] == "below_recommendation"]
    below_min = [h["hostname"] for h in hosts if h["status"] == "below_minimum"]
    return {"hosts_total": len(hosts), "hosts_assessed": len(scored), "compliant": sum(1 for h in hosts if h["status"] == "compliant"),
            "below_recommendation": len(below_rec), "below_minimum": len(below_min), "non_compliant_hosts": below_min + below_rec,
            "cpu_pct": _pct(hosts, "cpu", ("compliant",)), "ram_pct": _pct(hosts, "ram", ("compliant",)),
            "storage_pct": _pct(hosts, "storage", ("compliant",)),
            "cpu_min_pct": _pct(hosts, "cpu", ("compliant", "below_recommendation")), "ram_min_pct": _pct(hosts, "ram", ("compliant", "below_recommendation")),
            "storage_min_pct": _pct(hosts, "storage", ("compliant", "below_recommendation")),
            "correlations": n_corr, "health_score": health, "grade": grade}
