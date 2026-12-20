"""Shared builders for the "EPS & Infrastructure Capacity Assessment" section.

One structure (``a_capacity``) feeds PDF, DOCX and PPTX; every format calls these helpers, so the three reports show the same validated
findings, figures and assumptions.  Nothing here recalculates - it only formats what the capacity engine already validated.
"""
from __future__ import annotations

from typing import Any

from app.reports import charts

TITLE = "EPS & Infrastructure Capacity Assessment"
SECTION_CODES_PREFIX = "CAP_"
NA = "Not available"
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def of(model: dict[str, Any]) -> dict[str, Any]:
    return model.get("capacity") or {}


def has_data(cap: dict[str, Any] | None) -> bool:
    return bool(cap and cap.get("available"))


def n(v: Any, nd: int = 0, unit: str = "") -> str:
    if v is None:
        return NA
    return f"{v:,.{nd}f}{unit}"


def p(v: Any, nd: int = 1) -> str:
    return NA if v is None else f"{v:.{nd}f}%"


def findings(cap: dict[str, Any], severities: tuple[str, ...] = ("critical", "high", "medium", "low")) -> list[dict[str, Any]]:
    return sorted([f for f in cap.get("findings") or [] if f["severity"] in severities], key=lambda f: SEV_ORDER[f["severity"]])


# ------------------------------------------------------------------------------------------------ tables
def kpi_rows(cap: dict[str, Any]) -> list[list[Any]]:
    e = cap["environment"]
    return [["Metric", "Value", "Basis"],
            ["Total entitlement (EPS)", n(e["licensed"]), "licences that feed the pool"],
            ["Allocated EPS (licence pool)", n(e["allocated"]), "License Pool Management"],
            ["Unallocated EPS in the pool", n(e["unallocated"]), "licensed - allocated"],
            ["Average EPS", n(e["average"], 1), f"pool average, calculated {str(e['calculated_at'] or '')[:10] or NA}"],
            ["Peak EPS", n(e["peak"], 1), "pool recorded peak"],
            ["Highest pipeline rate seen", n(e["max_observed"], 1), "a maximum, not a sum of stages"],
            ["95th percentile", n(e["p95"], 1) if e["p95"] is not None else NA, e["p95_reason"] or "nearest rank"],
            ["Average utilisation (of allocation)", p(e["average_util_pct"]), "average / allocated"],
            ["Peak utilisation (of allocation)", p(e["peak_util_pct"]), "peak / allocated"]]


def host_eps_rows(cap: dict[str, Any]) -> list[list[Any]]:
    rows = [["Host", "Role", "Allocated", "Average", "Peak", "Avg %", "Peak %", "Window"]]
    for h in cap.get("hosts") or []:
        e = h["eps"]
        st = e["stages"].get("ep") or e["stages"].get("ec") or {}
        rows.append([h["hostname"], h["role_name"], n(e["allocated"]), n(e["average"], 1), n(e["peak"], 1), p(e["average_util_pct"]), p(e["peak_util_pct"]),
                     (f"{st['window_start']} - {st['window_end']}" if st else "licence pool")])
    return rows


def compute_rows(cap: dict[str, Any]) -> list[list[Any]]:
    rows = [["Host", "vCPU", "RAM GB", "CPU avg %", "CPU p95 %", "Mem avg %", "CPU vs IBM", "RAM vs IBM"]]
    for h in cap.get("hosts") or []:
        c = h["compute"]
        if c.get("available"):
            rows.append([h["hostname"], c["cpu"], n(c["ram_gb"]), n(c["cpu_avg"], 1), n(c["cpu_p95"], 1), n(c["mem_avg"], 1), (c["cpu_status"] or NA).replace("_", " "), (c["ram_status"] or NA).replace("_", " ")])
    return rows


def collector_rows(cap: dict[str, Any]) -> list[list[Any]]:
    rows = [["Collector", "Event Processor", "Sources", "Avg EPS", "Peak EPS", "Throttles", "CPU p95 %", "Status"]]
    for c in cap.get("collectors") or []:
        rows.append([c["hostname"], c["event_processor"] or "not confirmed", c["log_sources"], n(c["average_eps"], 1), n(c["peak_eps"], 1), n(c["throttles"]),
                     n(c["cpu_p95"], 1), "overloaded" if c["overloaded"] else "capacity available" if c["has_capacity"] else "within limits"])
    return rows


def processor_rows(cap: dict[str, Any]) -> list[list[Any]]:
    rows = [["Processor", "Allocation", "Avg EPS", "Peak EPS", "Peak %", "CPU p95 %", "/store %", "Assessment"]]
    for q in cap.get("processors") or []:
        rows.append([q["hostname"], n(q["allocated_eps"]), n(q["average_eps"], 1), n(q["peak_eps"], 1), p(q["peak_util_pct"]), n(q["cpu_p95"], 1), p(q["store_pct"], 0), q["decision"]["class"]])
    return rows


def decision_rows(cap: dict[str, Any]) -> list[list[Any]]:
    return [["Host", "Decision", "Reasoning"]] + [[h, d["class"], d["reason"]] for h, d in (cap.get("decisions") or {}).items()]


def storage_rows(cap: dict[str, Any]) -> list[list[Any]]:
    rows = [["Host", "/store GiB", "Used %", "Retention (days)", "Need GiB (range)", "Available GiB", "Shortfall GiB", "Sustainable days"]]
    for s in cap.get("storage") or []:
        c = (s["forecast"].get("configured") or {})
        rows.append([s["host"], n((s["store"] or {}).get("size_bytes", 0) / 1024 ** 3, 1) if s.get("store") else NA, p(s["use_pct"], 0), n(c.get("retention_days")),
                     f"{n(c.get('required_gib'), 1)} ({n(c.get('required_low_gib'), 0)}-{n(c.get('required_high_gib'), 0)})" if c else NA, n(c.get("available_gib"), 1),
                     n(c.get("shortfall_gib"), 1), (f"{n(c.get('sustainable_days'), 0)} ({n(c.get('sustainable_days_low'), 0)}-{n(c.get('sustainable_days_high'), 0)})" if c.get("sustainable_days") else NA)])
    return rows


def matrix_rows(cap: dict[str, Any], host: str | None = None) -> list[list[Any]]:
    st = next((s for s in cap.get("storage") or [] if host in (None, s["host"])), None)
    if not st or not st["forecast"].get("matrix"):
        return []
    rets = st["forecast"]["retention_scenarios"]
    rows = [["EPS growth"] + [f"{r} days" for r in rets]]
    for row in st["forecast"]["matrix"]:
        rows.append([f"+{row['growth_pct']}% ({n(row['eps'], 0)} EPS)" if row["growth_pct"] else f"current ({n(row['eps'], 0)} EPS)"] +
                    [f"{c['required_gib']:,.0f} GiB - {c['status']}" for c in row["cells"]])
    return rows


def consumer_rows(cap: dict[str, Any]) -> list[list[Any]]:
    st = (cap.get("storage") or [None])[0]
    return [["/store consumer", "GiB", "Basis"]] + [[c["name"], n(c["gib"], 1), c["basis"]] for c in (st or {}).get("consumers") or []]


def assumption_rows(cap: dict[str, Any]) -> list[list[Any]]:
    return [["Assumption", "Value", "Source / note"]] + [[a["label"], f"{a['value']:g} {a['unit']}", f"{a['source']}: {a['note']}"] for a in (cap.get("assumptions") or {}).values()]


def lvm_lines(cap: dict[str, Any]) -> list[str]:
    out = []
    for s in cap.get("storage") or []:
        lv = s["lvm"]
        if lv.get("available"):
            out.append(f"{s['host']}: /store is LV '{lv['lv']}' in VG '{lv['vg']}' ({lv.get('fstype') or 'filesystem unknown'}); {lv['state']}. " + " ".join(lv["notes"]))
        else:
            out.append(f"{s['host']}: {lv.get('reason')}")
    return out


def opportunity_rows(cap: dict[str, Any]) -> list[list[Any]]:
    rows = [["Type", "Opportunity", "Finding", "Priority", "Host"]]
    for t, fs in (cap.get("recommendations") or {}).items():
        for f in fs:
            rows.append([t, f["opportunity"], f["title"], f["priority"], f["host"] or "-"])
    return rows


def risk_rows(cap: dict[str, Any]) -> list[list[Any]]:
    return [["Area", "Level", "Reasoning"]] + [[r["area"], r["level"], r["reason"]] for r in cap.get("risks") or []]


def matrix_check_rows(cap: dict[str, Any]) -> list[list[Any]]:
    return [["Decision category", "Evidence triggers it", "Evidence", "If triggered"]] + [[m["label"], "Yes" if m["triggered"] else "No", m["evidence"], m["action"]] for m in cap.get("decision_matrix") or []]


def finding_blocks(cap: dict[str, Any], severities: tuple[str, ...] = ("critical", "high", "medium", "low")) -> list[dict[str, Any]]:
    return [{"title": f["title"], "severity": f["severity"], "priority": f["priority"], "host": f["host"] or "-", "observation": f["observation"], "evidence": f["evidence"],
             "impact": f["impact"], "root_cause": f"{f['root_cause_state'].capitalize()}: {f['root_cause']}", "recommendation": f["recommendation"], "type": f["recommendation_type"],
             "opportunity": f["opportunity"], "source": f["source"]} for f in findings(cap, severities)]


def notes(cap: dict[str, Any]) -> list[str]:
    out = list(cap.get("notes") or [])
    out.append("Units: " + cap.get("units", ""))
    out.append("Recommendations are advice only; nothing is executed or moved. Quantities, SKUs and prices are not derived here.")
    return out


def summary_line(cap: dict[str, Any]) -> str:
    e, fs = cap["environment"], cap.get("findings") or []
    hi = sum(1 for f in fs if f["severity"] in ("critical", "high"))
    return (f"Licensed {n(e['licensed'])} EPS, allocated {n(e['allocated'])}, average {n(e['average'], 1)}, peak {n(e['peak'], 1)} "
            f"(peak utilisation of the allocation {p(e['peak_util_pct'])}); {len(fs)} capacity finding(s), {hi} Critical or High.")


# ------------------------------------------------------------------------------------------------ charts
def host_eps_png(cap: dict[str, Any]) -> bytes:
    hs = [h for h in cap.get("hosts") or [] if h["eps"]["average"] is not None or h["eps"]["peak"] is not None]
    labels, vals, cols = [], [], []
    for h in hs:
        for lbl, v, c in (("avg", h["eps"]["average"], "#4589ff"), ("peak", h["eps"]["peak"], "#8a3ffc"), ("alloc", h["eps"]["allocated"], "#a8a8a8")):
            if v is not None:
                labels.append(f"{h['hostname']} {lbl}")
                vals.append(v)
                cols.append(c)
    return charts.hbar(labels, vals, cols, " EPS", size=(6.2, 3.0), fmt="{:,.0f}")


def storage_png(cap: dict[str, Any]) -> bytes:
    st = (cap.get("storage") or [None])[0]
    rows = (st or {}).get("forecast", {}).get("matrix") or []
    labels, vals, cols = [], [], []
    avail = ((st or {}).get("forecast", {}).get("configured") or {}).get("available_gib")
    for row in rows:
        for c in row["cells"]:
            if c["retention_days"] in (30, 90, 365) and row["growth_pct"] in (0, 50):
                labels.append(f"+{row['growth_pct']}% / {c['retention_days']}d")
                vals.append(c["required_gib"])
                cols.append({"fits": "#24a148", "tight": "#f1c21b", "short": "#da1e28"}[c["status"]])
    if avail:
        labels.append("Available for Ariel")
        vals.append(avail)
        cols.append("#4589ff")
    return charts.hbar(labels, vals, cols, " GiB", size=(6.2, 3.2), fmt="{:,.0f}")


def licence_png(cap: dict[str, Any]) -> bytes:
    return charts.usage_gauge(cap["environment"]["peak_util_pct"], "Peak EPS / allocation")


def trend_png(cap: dict[str, Any]) -> bytes | None:
    for h in cap.get("hosts") or []:
        ser = h["eps"].get("series", {}).get("ep") or h["eps"].get("series", {}).get("ec")
        if ser and len(ser) >= 3 and ser[0].get("iso"):
            pts = [{"ts": s["iso"], "v": s["v"], "alloc": h["eps"]["allocated"]} for s in ser]
            return charts.line(pts, [("v", "EPS", charts.BLUE)] + ([("alloc", "Allocation", "#a8a8a8")] if h["eps"]["allocated"] else []), f"{h['hostname']} EPS (sampled window)", "EPS", size=(6.4, 2.6))
    return None


def pptx_payload(cap: dict[str, Any]) -> dict[str, Any]:
    e = cap["environment"]
    fs = findings(cap)
    return {"has_data": True, "kpi": [["Total entitlement", n(e["licensed"])], ["Allocated EPS", n(e["allocated"])], ["Average EPS", n(e["average"], 1)], ["Peak EPS", n(e["peak"], 1)],
                                      ["Available EPS", n(e["unallocated"])], ["Peak utilisation", p(e["peak_util_pct"])]],
            "summary": summary_line(cap), "risks": cap.get("risks") or [], "decisions": decision_rows(cap)[1:], "host_rows": host_eps_rows(cap)[1:], "compute_rows": compute_rows(cap)[1:],
            "collectors": collector_rows(cap)[1:], "processors": processor_rows(cap)[1:], "storage_rows": storage_rows(cap)[1:], "matrix": matrix_rows(cap),
            "findings": [{"title": f["title"], "severity": f["severity"], "host": f["host"] or "-", "type": f["recommendation_type"], "opportunity": f["opportunity"],
                          "action": f["recommendation"][0] if f["recommendation"] else "", "observation": f["observation"]} for f in fs],
            "opportunities": opportunity_rows(cap)[1:], "notes": notes(cap)[:3], "lvm": lvm_lines(cap)[:2]}
