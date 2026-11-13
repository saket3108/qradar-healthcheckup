"""Performance analysis: per-host metric assessment (finding / risk / root cause / recommendation / priority).

Thresholds (CPU, memory, disk use and I/O wait share one four-level scale):

    level      CPU %    Memory %   Disk use %   I/O wait %
    Healthy    < 70     < 75       < 75         < 5
    Warning    70-85    75-85      75-85        5-10
    High       85-95    85-95      85-95        10-20
    Critical   >= 95    >= 95      >= 95        >= 20

The engine never reports a resource as healthy when the data that would prove it is missing: a metric without
enough samples yields an explicit ``unavailable`` entry, and a host without any usable source data yields the single
message ``UNAVAILABLE_MESSAGE``.
"""
from __future__ import annotations

from typing import Any

from app.analysis import kb, storage_reco

SEV_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "ok": 0, "info": 0}
UNAVAILABLE_MESSAGE = "Performance assessment unavailable. Required source data not found."
MIN_SAMPLES = 10          # fewer samples than this cannot characterise a resource

# (warning, high, critical) lower bounds
THRESHOLDS: dict[str, tuple[float, float, float]] = {
    "cpu": (70.0, 85.0, 95.0), "memory": (75.0, 85.0, 95.0), "disk": (75.0, 85.0, 95.0), "iowait": (5.0, 10.0, 20.0),
}
LEVELS = ("Healthy", "Warning", "High", "Critical")
_SEV_OF_LEVEL = {0: "ok", 1: "medium", 2: "high", 3: "critical"}
_LEVEL_OF_SEV = {"ok": 0, "info": 0, "low": 0, "medium": 1, "high": 2, "critical": 3}


def level(metric: str, value: float | None) -> int:
    if value is None:
        return 0
    w, h, c = THRESHOLDS[metric]
    return 3 if value >= c else 2 if value >= h else 1 if value >= w else 0


def _thr_text(metric: str) -> str:
    w, h, c = THRESHOLDS[metric]
    return f"Healthy <{w:g}%, Warning {w:g}-{h:g}%, High {h:g}-{c:g}%, Critical >={c:g}%"


def _a(host: str, metric: str, label: str, value: Any, unit: str, sev: str, code: str | None, finding: str,
       root_cause: str, extra_reco: list[str] | None = None, threshold: str = "", impact: str | None = None,
       status: str | None = None, evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    entry = kb.BY_CODE.get(code) if code else None
    prio = {"critical": "P1", "high": "P2", "medium": "P3", "low": "P4", "ok": "-", "info": "-"}[sev]
    if entry and sev != "ok":
        prio = entry.priority if SEV_RANK[sev] >= SEV_RANK.get(entry.severity, 2) else prio
    issue = sev not in ("ok", "info")
    reco = list(entry.recommendation) if entry and issue else []
    if extra_reco and issue:
        reco = extra_reco + [r for r in reco if r not in extra_reco]
    lvl = LEVELS[_LEVEL_OF_SEV.get(sev, 0)] if status != "unavailable" else "Unavailable"
    return {
        "key": f"{host}:{metric}", "host": host, "metric": metric, "label": label, "value": value, "unit": unit,
        "severity": sev, "status": status or ("ok" if sev in ("ok", "info") else sev), "level": lvl,
        "code": code if issue else None,
        "finding": finding, "risk": (entry.risk if entry and issue else "No material risk" if status != "unavailable" else "Cannot be assessed"),
        "impact": (impact or (entry.impact if entry else "")) if issue else ("No impact identified" if status != "unavailable" else "Not assessed - source data missing"),
        "root_cause": root_cause if issue or status == "unavailable" else "Within expected operating range",
        "recommendation": reco, "priority": prio, "threshold": threshold,
        "best_practice": entry.best_practice if entry else "", "evidence": evidence or {},
    }


def _unavailable(host: str, metric: str, label: str, why: str) -> dict[str, Any]:
    return _a(host, metric, label, None, "", "info", None, f"{label} could not be assessed: {why}",
              "The bundle does not contain the source data required for this metric.", status="unavailable")


def coverage(perf: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What data exists for a host - drives both the assessment and the 'not in bundle' markers in the UI."""
    m = (perf.get("metrics") or {})
    s, n = m.get("summary") or {}, m.get("samples") or {}
    snap_cpu = bool((perf.get("top") or {}).get("cpu"))
    snap_mem = bool((perf.get("memory") or {}).get("total")) and not (perf.get("memory") or {}).get("derived")
    ifs = m.get("interfaces") or {}
    cov = {
        "cpu": {"available": n.get("cpu", 0) >= MIN_SAMPLES, "samples": n.get("cpu", 0), "source": (s.get("cpu") or {}).get("source")},
        "memory": {"available": bool(s.get("memory")) and n.get("memory", 0) >= MIN_SAMPLES, "samples": n.get("memory", 0), "source": (s.get("memory") or {}).get("source")},
        "swap": {"available": bool(s.get("swap")), "samples": n.get("swap", 0), "source": (s.get("swap") or {}).get("source")},
        "load": {"available": bool(s.get("load")), "samples": n.get("load", 0), "source": (s.get("load") or {}).get("source")},
        "disk_io": {"available": bool(m.get("disks")), "samples": n.get("disk", 0), "source": (s.get("disk") or {}).get("source"),
                    "latency": bool((s.get("disk") or {}).get("has_latency"))},
        "filesystem": {"available": bool(perf.get("df")), "samples": len(perf.get("df") or []), "source": perf.get("df_as_of") or "df"},
        "network": {"available": bool(ifs), "samples": n.get("network", 0), "source": (s.get("network") or {}).get("source"),
                    "error_counters": bool((s.get("network") or {}).get("error_counters"))},
        "processes": {"available": bool(perf.get("top_cpu") or perf.get("top_mem")), "samples": n.get("process", 0), "source": "top"},
        "httpd": {"available": bool(s.get("httpd")), "samples": n.get("httpd", 0), "source": "httpd_count"},
    }
    cov["cpu"]["snapshot_only"] = not cov["cpu"]["available"] and snap_cpu
    cov["memory"]["snapshot_only"] = not cov["memory"]["available"] and snap_mem
    return cov


def verdict(items: list[dict[str, Any]], cov: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Overall state of one host: never 'healthy' unless CPU *and* memory were actually measured."""
    core = [cov["cpu"]["available"] or cov["cpu"].get("snapshot_only"), cov["memory"]["available"] or cov["memory"].get("snapshot_only")]
    has_any = any(c.get("available") for c in cov.values()) or any(c.get("snapshot_only") for c in cov.values())
    if not has_any:
        return {"state": "unavailable", "label": "Unavailable", "message": UNAVAILABLE_MESSAGE, "issues": 0, "missing": [k for k in cov]}
    worst = max((_LEVEL_OF_SEV.get(i["severity"], 0) for i in items if i["status"] != "unavailable"), default=0)
    issues = sum(1 for i in items if i["severity"] not in ("ok", "info"))
    missing = [k for k in ("cpu", "memory", "disk_io", "filesystem", "network") if not cov[k].get("available")]
    if worst > 0:
        return {"state": LEVELS[worst].lower(), "label": LEVELS[worst], "message": f"{issues} issue(s) found", "issues": issues, "missing": missing}
    if not all(core):
        gaps = ", ".join(k.replace("_", " ") for k in missing)
        return {"state": "partial", "label": "Insufficient data", "issues": 0, "missing": missing,
                "message": f"No issues found in the data that exists, but CPU or memory could not be measured (missing: {gaps}). Health cannot be confirmed."}
    msg = "All measured metrics are within thresholds"
    if missing:
        msg += f"; not available in this bundle: {', '.join(k.replace('_', ' ') for k in missing)}"
    return {"state": "healthy", "label": "Healthy", "message": msg, "issues": 0, "missing": missing}


def assess_host(host: str, perf: dict[str, Any], cpus: int | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    m = perf.get("metrics") or {}
    summ = m.get("summary") or {}
    cov = coverage(perf)
    cpus = cpus or (perf.get("hardware") or {}).get("cpus") or m.get("cpus")

    # ---- CPU ---------------------------------------------------------------------------------------------------
    cpu = summ.get("cpu")
    if cpu and cov["cpu"]["available"]:
        avg, p95, mx, sat = cpu["avg"], cpu.get("p95") or 0.0, cpu["max"], cpu.get("saturation_pct") or 0.0
        sev = _SEV_OF_LEVEL[level("cpu", avg)]
        if sev == "ok" and (level("cpu", p95) >= 2 or sat >= 10):        # healthy average hiding sustained peaks
            sev = "medium"
        out.append(_a(host, "cpu_utilisation", "CPU utilisation", round(avg, 1), "%", sev, "CPU_HIGH",
                      f"Average CPU {avg:.1f}% (p95 {p95:.1f}%, peak {mx:.1f}%) over {cpu['count']} samples; >=90% busy in {sat:.1f}% of samples.",
                      "Event processing (ecs-ep / ecs-ec-ingress), Ariel searches, CRE rule evaluation or application containers are consuming available CPU capacity.",
                      threshold=_thr_text("cpu"), evidence={"avg": avg, "p95": p95, "max": mx, "samples": cpu["count"], "source": cpu.get("source")}))
        iw, iwm = cpu.get("iowait_avg") or 0.0, cpu.get("iowait_max") or 0.0
        sev = _SEV_OF_LEVEL[level("iowait", iw)]
        io_reco = ["Review the storage subsystem (latency, queue depth, RAID/SAN health and noisy neighbours).",
                   "Review Ariel searches: reduce concurrent heavy searches and long time ranges.",
                   "Review retention configuration and Ariel cleanup/compaction jobs.",
                   "Review Data Node performance and balancing if Data Nodes are deployed."]
        out.append(_a(host, "cpu_iowait", "CPU I/O wait", round(iw, 2), "%", sev, "CPU_IOWAIT",
                      f"Average I/O wait {iw:.2f}% (peak {iwm:.1f}%).",
                      "CPU threads are blocked waiting for storage; usually slow disks, heavy Ariel searches or retention/cleanup jobs.",
                      io_reco, _thr_text("iowait"), impact="Storage latency suspected"))
        steal = cpu.get("steal_avg") or 0.0
        if steal >= 3:
            out.append(_a(host, "cpu_steal", "CPU steal (virtualisation)", round(steal, 1), "%", "high" if steal >= 10 else "medium", "CPU_HIGH",
                          f"Hypervisor steal time averages {steal:.1f}%.", "The VM is not receiving its entitled CPU from the hypervisor (over-subscribed host).",
                          ["Reserve CPU for the QRadar VM and avoid host over-commit."], "warn >=3%"))
    elif (perf.get("top") or {}).get("cpu"):
        c = perf["top"]["cpu"]
        used = 100 - c["idle"]
        out.append(_a(host, "cpu_utilisation", "CPU utilisation (single top snapshot)", round(used, 1), "%", _SEV_OF_LEVEL[level("cpu", used)], "CPU_HIGH",
                      f"Snapshot CPU usage {used:.1f}% (iowait {c['iowait']:.1f}%). A single snapshot is not a trend.",
                      "Busy processes consuming CPU at capture time.", threshold=_thr_text("cpu")))
    else:
        out.append(_unavailable(host, "cpu_utilisation", "CPU utilisation", "no sar/dstat/vmstat/mpstat/top samples were found" if not cpu else f"only {cov['cpu']['samples']} sample(s) found (need {MIN_SAMPLES})"))

    # ---- memory ------------------------------------------------------------------------------------------------
    mem = summ.get("memory")
    snap = perf.get("memory") or {}
    if mem and cov["memory"]["available"]:
        avg, mx = mem["avg"], mem["max"]
        sev = _SEV_OF_LEVEL[max(level("memory", avg), min(level("memory", mx), 1) if level("memory", avg) == 0 else 0)]
        note = "" if not mem.get("total_derived") else f" (RAM size {mem['total_kb'] / 1048576:.1f} GiB was {mem['total_source']})"
        out.append(_a(host, "memory_utilisation", "Memory utilisation", round(avg, 1), "%", sev, "MEMORY_PRESSURE",
                      f"Memory in use (excluding page cache) averages {avg:.1f}%, peaking at {mx:.1f}% over {mem['count']} samples; page cache averages {mem.get('cache_pct_avg') or 0:.0f}%{note}.",
                      "Large resident sets from Java (tomcat/ecs), PostgreSQL shared buffers or application containers; insufficient RAM for the assigned roles.",
                      threshold=_thr_text("memory"), evidence={"avg": avg, "max": mx, "total_kb": mem.get("total_kb"), "source": mem.get("source")}))
    elif snap.get("total") and not snap.get("derived"):
        avail_pct = 100.0 * snap.get("available", snap["free"]) / snap["total"]
        used = 100 - avail_pct
        out.append(_a(host, "memory_utilisation", "Memory utilisation (single free snapshot)", round(used, 1), "%", _SEV_OF_LEVEL[level("memory", used)], "MEMORY_PRESSURE",
                      f"Available memory is {avail_pct:.1f}% of total at capture time.", "Resident memory of services exceeds comfortable headroom.", threshold=_thr_text("memory")))
    else:
        out.append(_unavailable(host, "memory_utilisation", "Memory utilisation", "no sar/dstat/vmstat/free samples were found" if not mem else "total RAM could not be determined"))

    swap = summ.get("swap")
    if swap and swap.get("avg") is not None:
        so = swap.get("so_max") or 0.0
        swap_pct = swap["avg"]
        sev = "high" if swap_pct >= 30 or so >= 100 else "medium" if swap_pct >= 5 or so > 0 else "ok"
        out.append(_a(host, "swap_usage", "Swap usage", round(swap_pct, 2), "%", sev, "SWAP_USAGE",
                      f"Swap utilisation averages {swap_pct:.2f}% (max {swap.get('max') or 0:.2f}%)" + (f"; swap-out peak {so:.0f} pages/s." if so else "."),
                      "Memory demand exceeded physical RAM, forcing the kernel to page out.", threshold="Warning >=5% used or any swap-out activity"))
    elif snap.get("swap_total"):
        pct = 100.0 * snap.get("swap_used", 0) / snap["swap_total"]
        out.append(_a(host, "swap_usage", "Swap usage", round(pct, 2), "%", "high" if pct >= 30 else "medium" if pct >= 5 else "ok", "SWAP_USAGE",
                      f"Swap utilisation {pct:.2f}%.", "Memory demand exceeded physical RAM.", threshold="Warning >=5%"))

    # ---- load --------------------------------------------------------------------------------------------------
    load = summ.get("load")
    ld = (load or {}).get("avg5")
    if ld is None and (perf.get("uptime") or {}).get("load"):
        ld = perf["uptime"]["load"][1]
    if ld is not None and cpus:
        ratio = ld / cpus
        peak = (load or {}).get("max5")
        sev = "high" if ratio >= 2 else "medium" if ratio >= 1 else "ok"
        out.append(_a(host, "load_average", "Load average (5 min)", round(ld, 2), "", sev, "LOAD_HIGH",
                      f"5-minute load average {ld:.2f} on {cpus} CPUs (ratio {ratio:.2f})" + (f"; peak {peak:.1f}." if peak else "."),
                      "More runnable/blocked tasks than CPU cores; CPU or I/O contention.", threshold="Warning load/core >=1, High >=2"))
    elif ld is not None:
        out.append(_a(host, "load_average", "Load average (5 min)", round(ld, 2), "", "info", None,
                      f"5-minute load average {ld:.2f}; the CPU core count is not present in this bundle, so load per core cannot be rated.",
                      "CPU core count unavailable.", status="unavailable"))

    # ---- httpd -------------------------------------------------------------------------------------------------
    hd = summ.get("httpd")
    if hd:
        sev = "high" if hd["p95"] >= 80 else "medium" if hd["p95"] >= 40 else "ok"
        out.append(_a(host, "httpd_count", "httpd worker count", round(hd["avg"], 1), "procs", sev, "HTTPD_COUNT",
                      f"httpd processes: average {hd['avg']:.0f}, p95 {hd['p95']:.0f}, peak {hd['max']:.0f}, latest {hd['latest']:.0f}.",
                      "Heavy concurrent UI/API/app-proxy requests or slow backend responses holding workers open.", threshold="Warning p95 >=40, High p95 >=80"))
    elif perf.get("httpd_count") is not None:
        n = perf["httpd_count"]
        out.append(_a(host, "httpd_count", "httpd worker count", n, "procs", "high" if n >= 80 else "medium" if n >= 40 else "ok", "HTTPD_COUNT",
                      f"{n} httpd processes running.", "Heavy concurrent UI/API/app-proxy requests.", threshold="Warning >=40"))

    # ---- filesystems -------------------------------------------------------------------------------------------
    for fs in perf.get("df") or []:
        mount = fs["mount"]
        if mount.startswith(("/dev", "/sys", "/proc", "/run")) or fs.get("size_bytes") in (0, None):
            continue
        pct = fs["use_pct"]
        sev = _SEV_OF_LEVEL[level("disk", pct)]
        res = None
        if sev != "ok":
            # the advice depends on WHICH filesystem is full: assess the object from df / mount / trend evidence
            res = storage_reco.assess_filesystem(host=host, mount=mount, usage_pct=pct, usage_source="df", row=fs,
                                                 mount_info=(perf.get("mounts") or {}).get(mount), series=(m.get("fs_series") or {}).get(mount),
                                                 as_of=perf.get("df_as_of"))
            sev = storage_reco.cap_severity(sev, res["severity_cap"])
        what = f"{mount} is {pct:.0f}% full ({_gb(fs.get('used_bytes'))} of {_gb(fs.get('size_bytes'))})."
        if res and res["profile"] == "removable":
            what = f"Mounted installation media detected. {what} Expected behaviour; no QRadar operational impact."
        item = _a(host, f"disk_usage:{mount}", f"Disk usage {mount}", pct, "%", sev, "DISK_CAPACITY", what,
                  res["root_cause"] if res else "", threshold=_thr_text("disk"), impact=res["impact"] if res else None)
        if res:
            item.update(root_cause=res["root_cause"], impact=res["impact"], classification=res["classification"], description=res["description"], business_impact=res["business_impact"],
                        recommendation=[storage_reco.fmt_reco(r) for r in res["recommendations"]], risk=res["risk"], best_practice=res["best_practice"],
                        confidence=max((r["confidence"] for r in res["recommendations"]), default=0), impact_level=res["impact_level"],
                        reco_details=res["recommendations"], mount=mount, profile=res["profile"],
                        evidence={"value": pct, "unit": "%", "observed": res["observed"], "evidence": res["evidence"], "rejected": res["rejected"]})
            if res["severity_cap"]:
                item["level"] = "Informational"
        out.append(item)

    # ---- block devices -----------------------------------------------------------------------------------------
    for dev, d in (m.get("disks") or {}).items():
        if d.get("await_avg") is None:
            continue
        aw, awm = d.get("await_avg") or 0.0, d.get("await_max") or 0.0
        sev = "critical" if aw >= 50 else "high" if aw >= 20 else "medium" if aw >= 10 or (d.get("await_p95") or 0) >= 30 else "ok"
        out.append(_a(host, f"disk_await:{dev}", f"Disk await {dev}", round(aw, 2), "ms", sev, "DISK_LATENCY",
                      f"Storage latency on {dev}: await avg {aw:.2f} ms (peak {awm:.0f} ms); r_await {d.get('r_await_avg') or 0:.2f} ms, w_await {d.get('w_await_avg') or 0:.2f} ms; avgqu-sz {d.get('avgqu_sz') or 0:.2f}.",
                      "Storage subsystem cannot service request queue fast enough (shared SAN latency, RAID rebuild, saturated spindles, noisy neighbours or heavy Ariel searches).",
                      threshold="Warning >=10 ms, High >=20 ms, Critical >=50 ms (average await)", impact="Storage latency suspected"))
        util = d.get("util_max") or 0.0
        if util >= 90:
            out.append(_a(host, f"disk_util:{dev}", f"Disk utilisation {dev}", round(util, 1), "%", "high" if (d.get("util_avg") or 0) >= 60 else "medium", "DISK_LATENCY",
                          f"{dev} reached {util:.0f}% utilisation (avg {d.get('util_avg') or 0:.0f}%).", "Device is saturated by sequential Ariel writes or concurrent searches.", threshold="Warning peak >=90%"))

    # ---- network -----------------------------------------------------------------------------------------------
    for iface, n in (m.get("interfaces") or {}).items():
        if not n.get("error_counters"):
            continue
        errs = max(n.get("rx_err_max", 0), n.get("tx_err_max", 0))
        drops = max(n.get("rx_drop_max", 0), n.get("tx_drop_max", 0))
        sev = "high" if errs >= 5 or drops >= 50 else "medium" if errs > 0 or drops > 0 else "ok"
        out.append(_a(host, f"network:{iface}", f"Network {iface}", round(max(errs, drops), 2), "pkts/s", sev, "NETWORK_ERRORS",
                      f"{iface}: errors peak {errs:.2f}/s, drops peak {drops:.2f}/s, avg rx {n.get('rx_kBps_avg') or 0:.0f} kB/s, tx {n.get('tx_kBps_avg') or 0:.0f} kB/s.",
                      "NIC/driver issues, duplex mismatch, receive buffer overruns or congested uplinks.", threshold="Warning on any errors/drops"))
    for iface, c in (perf.get("net_counters") or {}).items():
        e, dr = (c.get("rx_errors") or 0) + (c.get("tx_errors") or 0), (c.get("rx_dropped") or 0) + (c.get("tx_dropped") or 0)
        if e or dr:
            out.append(_a(host, f"network_counters:{iface}", f"Network counters {iface}", e + dr, "pkts", "medium", "NETWORK_ERRORS",
                          f"{iface}: {e} error(s) and {dr} drop(s) since the interface came up.", "NIC/driver issues, receive buffer overruns or congested uplinks.", threshold="Warning on any errors/drops"))
    return out


def top_disks(perf: dict[str, Any], n: int = 10) -> list[dict[str, Any]]:
    fs = [f for f in perf.get("df") or [] if f.get("size_bytes") and not f["mount"].startswith(("/dev", "/sys", "/proc", "/run"))]
    rows = sorted(fs, key=lambda f: f["use_pct"], reverse=True)[:n]
    return [{**f, "level": LEVELS[level("disk", f["use_pct"])]} for f in rows]


def top_processes(perf: dict[str, Any], key: str, n: int = 10) -> list[dict[str, Any]]:
    """Top-N processes by CPU or memory.  Prefers the aggregated top10cpu/top10mem rankings; falls back to a single top/ps snapshot."""
    ranked = perf.get("top_cpu" if key == "cpu" else "top_mem")
    if ranked:
        return ranked[:n]
    procs = (perf.get("top") or {}).get("processes") or (perf.get("ps") or {}).get("processes") or []
    field = "cpu" if key == "cpu" else "mem"
    agg: dict[str, dict[str, Any]] = {}
    for p in procs:
        cmd = (p.get("command") or "").split()[0].split("/")[-1][:60] if p.get("command") else "?"
        a = agg.setdefault(cmd, {"name": cmd, "command": cmd, "pid": p.get("pid"), "cpu": 0.0, "mem": 0.0, "count": 0, "rss_kb": 0})
        a["cpu"] += p.get("cpu") or 0
        a["mem"] += p.get("mem") or 0
        a["count"] += 1
        a["rss_kb"] += p.get("rss_kb") or p.get("res_kb") or 0
    return sorted(agg.values(), key=lambda x: x[field], reverse=True)[:n]


def _gb(b: int | None) -> str:
    return f"{b / 1024**3:.1f} GB" if b else "n/a"


# ---------------------------------------------------------------------------------------------------------------------
# API / report payloads
GLOBAL_NAME = "Global"


def host_payload(name: str, perf: dict[str, Any], role: str | None = None, assessment: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Everything the Performance page / reports need for one host (keeps the legacy keys the UI and exporters read)."""
    m = perf.get("metrics") or {}
    summ = m.get("summary") or {}
    items = assessment if assessment is not None else assess_host(name, perf)
    cov = coverage(perf)
    return {
        "key": perf.get("key"), "identity": perf.get("identity", {}), "role": role, "hardware": perf.get("hardware", {}),
        "df": perf.get("df", []), "memory": perf.get("memory", {}),
        "sar_summary": summ, "series": m.get("series", {}), "disks": m.get("disks", {}), "interfaces": m.get("interfaces", {}),
        "fs_series": m.get("fs_series", {}), "samples": m.get("samples", {}), "span": m.get("span"), "tz": m.get("tz"),
        "top_cpu": top_processes(perf, "cpu"), "top_mem": top_processes(perf, "mem"), "top_disks": top_disks(perf),
        "load": summ.get("load"), "httpd_count": perf.get("httpd_count"), "services": summ.get("services"),
        "net_counters": perf.get("net_counters", {}), "process_snapshots": perf.get("process_snapshots", {}),
        "sources": m.get("sources", {}), "files": perf.get("files", {}),
        "coverage": cov, "verdict": verdict(items, cov), "assessment": items,
    }


def fleet_payload(fleet: dict[str, Any] | None, host_payloads: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The 'Global' view: fleet-wide time series + every host's findings, process and filesystem tables merged."""
    if not fleet:
        return None
    perf = {"metrics": fleet["metrics"], "key": fleet["key"], "identity": fleet["identity"], "hardware": {}, "df": []}
    items = [i for p in host_payloads.values() for i in p["assessment"]]
    cov = coverage(perf)
    for k in ("filesystem", "processes"):
        cov[k] = {"available": any(p["coverage"][k]["available"] for p in host_payloads.values()),
                  "samples": sum(p["coverage"][k]["samples"] for p in host_payloads.values()), "source": "all hosts"}
    summ = fleet["metrics"].get("summary") or {}

    def merged(key: str, field: str) -> list[dict[str, Any]]:
        rows = [{**r, "host": n} for n, p in host_payloads.items() for r in p[key]]
        return sorted(rows, key=lambda r: r.get(field) or 0, reverse=True)[:10]

    return {
        "key": fleet["key"], "identity": fleet["identity"], "role": "All hosts", "hosts": fleet["hosts"], "hardware": {}, "df": [], "memory": {},
        "sar_summary": summ, "series": fleet["metrics"].get("series", {}), "disks": fleet["metrics"].get("disks", {}),
        "interfaces": fleet["metrics"].get("interfaces", {}), "fs_series": {}, "samples": fleet["metrics"].get("samples", {}),
        "span": fleet["metrics"].get("span"), "tz": fleet["metrics"].get("tz"),
        "top_cpu": merged("top_cpu", "cpu"), "top_mem": merged("top_mem", "mem"), "top_disks": merged("top_disks", "use_pct"),
        "load": summ.get("load"), "httpd_count": None, "services": summ.get("services"), "net_counters": {}, "process_snapshots": {},
        "sources": fleet["metrics"].get("sources", {}), "files": {},
        "coverage": cov, "verdict": {**verdict(items, cov), "message": _fleet_msg(items, host_payloads)}, "assessment": items,
    }


def _fleet_msg(items: list[dict[str, Any]], hosts: dict[str, dict[str, Any]]) -> str:
    bad = [n for n, p in hosts.items() if p["verdict"]["state"] in ("warning", "high", "critical")]
    n_issues = sum(1 for i in items if i["severity"] not in ("ok", "info"))
    if bad:
        return f"{n_issues} issue(s) across {len(bad)} of {len(hosts)} host(s): {', '.join(bad)}"
    partial = [n for n, p in hosts.items() if p["verdict"]["state"] in ("partial", "unavailable")]
    if partial:
        return f"No issues in measured data; insufficient data to confirm health on: {', '.join(partial)}"
    return f"All measured metrics are within thresholds on {len(hosts)} host(s)"
