"""QRadar Reference Set assessment: size tiers, TTL review, per-set consultant analysis and Tomcat / App Framework correlation.

Input is the ``reference_data`` table (``select * from reference_data order by current_count desc``).

Size tiers (entries):  <10K Healthy | 10K-100K Warning | 100K-500K High | >500K Critical | >1M Critical + "Consultant Attention Required".
"""
from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger(__name__)

WARN_AT, HIGH_AT, CRIT_AT, MILLION = 10_000, 100_000, 500_000, 1_000_000
IBM_GUIDANCE_URL = "https://www.ibm.com/support/pages/qradar-reference-set-management-takes-very-long-time-load-when-opened-often-leading-tomcat-restarting"
IBM_GUIDANCE_SUMMARY = ("Large reference sets (>100,000 elements) increase administration overhead, CRE rule evaluation cost and Tomcat memory use "
                        "when the Reference Set Management interface is loaded. IBM recommends TTL policies and regular lifecycle governance.")

_UNIT_SECONDS = (("year", 31_536_000), ("yr", 31_536_000), ("y", 31_536_000), ("month", 2_592_000), ("mon", 2_592_000), ("week", 604_800), ("w", 604_800),
                 ("day", 86_400), ("d", 86_400), ("hour", 3600), ("hr", 3600), ("h", 3600), ("minute", 60), ("min", 60), ("second", 1), ("sec", 1), ("s", 1))
_TOKEN = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|yrs?|y|months?|mons?|weeks?|w|days?|d|hours?|hrs?|h|minutes?|mins?|seconds?|secs?|s)\b", re.I)
_CLOCK = re.compile(r"(?<![\d:])(\d+):([0-5]\d):([0-5]\d)(?![\d:])")


def _to_int(v: Any) -> int:
    try:
        return int(float(str(v).replace(",", "").strip())) if v not in (None, "") else 0
    except (ValueError, TypeError):
        return 0


def _unit_seconds(unit: str) -> int:
    u = unit.lower()
    return next(sec for key, sec in _UNIT_SECONDS if u.startswith(key))


def _humanise(secs: int) -> str:
    if secs >= 86_400:
        n = secs // 86_400
        return f"{n} day{'s' if n != 1 else ''}"
    if secs >= 3600:
        n = secs // 3600
        return f"{n} hour{'s' if n != 1 else ''}"
    if secs >= 60:
        n = secs // 60
        return f"{n} minute{'s' if n != 1 else ''}"
    return f"{secs} second{'s' if secs != 1 else ''}"


def parse_ttl(raw: Any) -> tuple[bool, str, int | None]:
    """(has_ttl, display, seconds).  Understands PostgreSQL intervals as exported by QRadar: '30 days', '2 mons', '168:00:00', '1 day 02:00:00'."""
    s = "" if raw is None else str(raw).strip()
    if not s or s.lower() in ("0", "none", "null", "none_configured", "n/a", "-", "never", "no ttl"):
        return False, "No TTL", None
    secs = sum(float(n) * _unit_seconds(u) for n, u in _TOKEN.findall(s))
    m = _CLOCK.search(s)
    if m:
        secs += int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
    if not secs:
        try:
            num = float(s)
        except ValueError:
            return True, s, None                      # a TTL is set but in a format that is not understood: keep the raw text
        if num <= 0:
            return False, "No TTL", None
        secs = num / 1000 if num >= 1_000_000_000 else num      # very large numbers are milliseconds
    secs = int(secs)
    return True, _humanise(secs), secs


def _count_text(n: int) -> str:
    return f"{n / MILLION:.1f} million entries" if n >= MILLION else f"{n:,} entries"


def _tier(n: int) -> tuple[str, str]:
    """(risk, status label) from the entry count."""
    if n > CRIT_AT:
        return "Critical", "Critical"
    if n > HIGH_AT:
        return "High", "High Risk"
    if n >= WARN_AT:
        return "Warning", "Warning"
    return "Low", "Healthy"


def _ai_analysis(name: str, n: int, risk: str, has_ttl: bool, ttl: str) -> dict[str, Any]:
    """Observation / Risk / TTL review / Recommendation, written the way a QRadar consultant would put it to a customer."""
    obs = f"Reference set {name} currently contains {_count_text(n)}."
    if n > CRIT_AT:
        obs += f" This significantly exceeds the {HIGH_AT:,} entry review threshold and the {CRIT_AT:,} entry critical threshold."
    elif n > HIGH_AT:
        obs += f" This exceeds the {HIGH_AT:,} entry review threshold."
    elif n >= WARN_AT:
        obs += f" This exceeds the {WARN_AT:,} entry warning threshold."
    if risk in ("Critical", "High"):
        risk_text = ("Large reference sets may increase administration overhead and impact Reference Set Management responsiveness, "
                     "and every rule that tests this set carries a larger lookup cost.")
        if n > CRIT_AT:
            risk_text += " At this size, loading the set in the Reference Set Management interface can drive heavy Tomcat memory use."
    elif risk == "Warning":
        risk_text = "The set is growing towards a size where administration overhead and rule lookup cost start to matter. No impact is expected yet."
    else:
        risk_text = "The size is within healthy operating limits."
    if has_ttl:
        ttl_review = f"TTL is configured ({ttl}). Review whether the current retention period remains appropriate."
    else:
        ttl_review = "No TTL configured. Entries may continue growing indefinitely."
    rec: list[str] = []
    if risk in ("Critical", "High", "Warning"):
        rec.append("Review the business requirement for this reference set.")
        rec.append("Validate whether all stored entries remain operationally required." if risk != "Warning" else "Track growth and agree an expected maximum size.")
        if not has_ttl:
            rec.append("Consider implementing a TTL so that stale entries expire automatically.")
        else:
            rec.append(f"Confirm that a {ttl} retention period still matches the use case.")
        if n >= MILLION:
            rec.append("Review the use case design: a reference set holding over a million entries is usually acting as a data store rather than a lookup list.")
    else:
        rec.append("No action required.")
    return {"observation": obs, "risk_text": risk_text, "ttl_review": ttl_review, "recommendation": rec}


def evaluate_reference_set(row: dict[str, Any], idx: int = 0) -> dict[str, Any]:
    name = str(row.get("name") or row.get("refset_name") or row.get("reference_name") or f"Reference_Set_{idx + 1}").strip()
    n = _to_int(row.get("current_count") if row.get("current_count") is not None else row.get("element_count") or row.get("count"))
    raw_ttl = row.get("time_to_live") if row.get("time_to_live") is not None else row.get("ttl")
    has_ttl, ttl_display, ttl_seconds = parse_ttl(raw_ttl)
    risk, status = _tier(n)
    ai = _ai_analysis(name, n, risk, has_ttl, ttl_display)
    if n >= MILLION:
        action = "Consultant Attention Required"
    elif risk in ("Critical", "High") or (risk == "Warning" and not has_ttl):
        action = "Needs Review"
    elif risk == "Warning":
        action = "Monitor"
    else:
        action = "No Action"
    return {"id": row.get("id") or idx + 1, "name": name, "current_count": n, "has_ttl": has_ttl, "ttl_display": ttl_display, "ttl_seconds": ttl_seconds,
            "time_to_live_raw": None if raw_ttl is None else str(raw_ttl), "element_type": str(row.get("element_type") or ""),
            "collection_type": str(row.get("collection_type") or ""), "risk": risk, "status": status, "action": action,
            "very_large": n >= MILLION, "expensive": n >= WARN_AT, "observation": ai["observation"], "risk_text": ai["risk_text"],
            "ttl_review": ai["ttl_review"], "recommendation_list": ai["recommendation"], "recommendation": " ".join(ai["recommendation"]),
            "creation_time": str(row.get("creation_time") or ""), "last_modified_time": str(row.get("last_modified_time") or "")}


def _tomcat_evidence(host_logs: dict | None, notifications: dict | None, applications: dict | None) -> list[str]:
    """Only real observations count: Tomcat log errors, Tomcat restarts, memory events and App Framework faults.  Merely having a Tomcat service is not evidence."""
    ev: list[str] = []
    for host, d in (host_logs or {}).items():
        cats, svc = d.get("categories") or {}, (d.get("services") or {}).get("tomcat") or {}
        tc = cats.get("tomcat") or {}
        if tc.get("count"):
            ev.append(f"{int(tc['count']):,} Tomcat error/warning log entries on {host}")
        restarts = max(len(svc.get("server_starts") or svc.get("initialised") or []) - 1, 0)
        if restarts:
            ev.append(f"{restarts} Tomcat restart(s) on {host}")
        oom = ((cats.get("oom") or {}).get("count") or 0) + (((d.get("os") or {}).get("oom") or {}).get("count") or 0)
        if oom:
            ev.append(f"memory exhaustion events recorded on {host}")
    for n in (notifications or {}).get("items", []):
        msg = str(n.get("message") or "").lower()
        if any(k in msg for k in ("outofmemory", "out of memory", "heap space", "reference set management")) or (
                "tomcat" in msg and any(k in msg for k in ("restart", "crash", "unresponsive", "not responding", "memory"))):
            ev.append("system notification: " + str(n.get("title") or n.get("message"))[:90])
            break
    bad = [a["name"] for a in (applications or {}).get("items", []) if a.get("status") in ("error", "failed", "stopped") or a.get("health") == "critical"]
    if bad:
        ev.append(f"App Framework issue(s): {', '.join(bad[:3])}")
    return ev


def _finding(code: str, severity: str, title: str, observation: str, evidence: list[str], recommendation: str, category: str = "performance", overrides: dict | None = None) -> dict:
    return {"code": code, "severity": severity, "title": title, "source_ref": "reference_data", "category": category, "observation": observation,
            "evidence": evidence, "recommendation": recommendation, "overrides": overrides}


def _names(rows: list[dict], k: int = 3) -> str:
    return ", ".join(f"{x['name']} ({x['current_count']:,})" for x in rows[:k])


def analyse_referencesets(rows: list[dict[str, Any]] | None, *, host_logs: dict | None = None, notifications: dict | None = None,
                          applications: dict | None = None) -> dict[str, Any]:
    guidance = {"title": "IBM Reference Set Performance Guidance", "reference_url": IBM_GUIDANCE_URL, "summary": IBM_GUIDANCE_SUMMARY}
    items = sorted((evaluate_reference_set(r, i) for i, r in enumerate(rows or [])), key=lambda x: (-x["current_count"], x["name"]))
    if not items:
        return {"available": False, "total_reference_sets": 0, "total_elements": 0, "items": [], "top_10_largest": [], "report_sets": [], "expensive_sets": [],
                "executive_summary": [], "key_findings": [], "recommendations": [], "narrative": [], "findings": [], "consultant_attention": [],
                "tomcat_correlation": {"detected": False, "message": None, "evidence": [], "large_sets_present": False}, "ibm_guidance": guidance,
                "risk_distribution": {"healthy": 0, "warning": 0, "high": 0, "critical": 0}, "over_100k_count": 0, "over_500k_count": 0, "over_1m_count": 0,
                "without_ttl_count": 0, "with_ttl_count": 0, "large_without_ttl_count": 0, "warning_count": 0, "ttl_coverage_pct": 0.0, "largest_set": None}

    total = len(items)
    over_100k = [x for x in items if x["current_count"] > HIGH_AT]
    over_500k = [x for x in items if x["current_count"] > CRIT_AT]
    over_1m = [x for x in items if x["very_large"]]
    warn = [x for x in items if x["risk"] == "Warning"]
    no_ttl = [x for x in items if not x["has_ttl"]]
    large_no_ttl = [x for x in over_100k if not x["has_ttl"]]
    with_ttl = total - len(no_ttl)
    top_10 = items[:10]
    # report list: Top 10 largest + every Critical and High set (never the whole inventory)
    seen, report_sets = set(), []
    for x in top_10 + [y for y in items if y["risk"] in ("Critical", "High")]:
        if x["id"] not in seen:
            seen.add(x["id"])
            report_sets.append(x)
    report_sets.sort(key=lambda x: -x["current_count"])
    expensive = [x for x in items if x["expensive"]]

    ev = _tomcat_evidence(host_logs, notifications, applications)
    detected = bool(over_100k and ev)
    msg = (("Several large reference sets were identified. Large reference sets are known" if len(over_100k) > 1 else "A large reference set was identified. Large reference sets are known")
           + " to increase Reference Set Management overhead and should be reviewed alongside the Tomcat and App Framework observations in this assessment: "
           + "; ".join(ev[:4]) + ".") if detected else None

    exec_lines = [f"{total:,} reference sets were identified.",
                  f"{len(over_100k)} reference set{'s' if len(over_100k) != 1 else ''} exceed{'' if len(over_100k) != 1 else 's'} 100,000 entries." if over_100k
                  else "No reference set exceeds the 100,000 entry review threshold."]
    if over_500k:
        exec_lines.append(f"{len(over_500k)} reference set{'s' if len(over_500k) != 1 else ''} exceed{'' if len(over_500k) != 1 else 's'} 500,000 entries and {'are' if len(over_500k) != 1 else 'is'} rated Critical.")
    if over_1m:
        exec_lines.append(f"{len(over_1m)} reference set{'s' if len(over_1m) != 1 else ''} exceed{'' if len(over_1m) != 1 else 's'} 1,000,000 entries: Consultant Attention Required.")
    if large_no_ttl:
        exec_lines.append(f"{len(large_no_ttl)} large reference set{'s' if len(large_no_ttl) != 1 else ''} {'do' if len(large_no_ttl) != 1 else 'does'} not have a TTL configured.")
    if warn:
        exec_lines.append(f"{len(warn)} reference set{'s' if len(warn) != 1 else ''} fall{'' if len(warn) != 1 else 's'} between 10,000 and 100,000 entries and should be monitored.")
    exec_lines.append(f"{len(no_ttl)} of {total} reference sets have no TTL configured" + ("." if over_100k else "; none of them is large, so the exposure is low today."))
    exec_lines.append(f"The largest set is {items[0]['name']} with {items[0]['current_count']:,} entries.")

    key = []
    if over_1m:
        key.append(f"Consultant attention required: {_names(over_1m)} hold over one million entries.")
    if over_500k:
        key.append(f"Critical size: {_names(over_500k)} exceed 500,000 entries.")
    if [x for x in over_100k if x not in over_500k]:
        key.append(f"High risk: {_names([x for x in over_100k if x not in over_500k])} exceed 100,000 entries.")
    if large_no_ttl:
        key.append(f"No TTL on large sets: {_names(large_no_ttl)}; entries may continue growing indefinitely.")
    if detected:
        key.append(msg)
    if not over_100k:
        key.append(f"No reference set exceeds 100,000 entries. The largest ({items[0]['name']}) holds {items[0]['current_count']:,} entries.")

    recs: list[str] = []
    if over_100k:
        recs += ["Review the business requirement for every set above 100,000 entries and confirm that all stored entries remain operationally required.",
                 "Consider implementing a TTL on large sets so that stale entries expire automatically." if large_no_ttl
                 else "Review whether the configured TTL on large sets remains appropriate for the use case."]
    if over_1m:
        recs.append("Review the use case design of sets above 1,000,000 entries; a consultant should validate rule dependencies before any reduction.")
    if detected:
        recs.append("Review the large reference sets together with the Tomcat and App Framework findings before changing Tomcat memory settings.")
    if not recs:
        recs.append("No reference set needs remediation. Re-check sizes at the next health check, and consider a TTL for dynamically populated sets.")

    narrative = []
    if over_100k:
        many, n1, n2 = len(over_100k) > 1, len(over_100k), len(large_no_ttl)
        text = "Multiple large reference sets were identified." if many else "A large reference set was identified."
        text += f" {n1} exceed 100,000 entries" if many else " It exceeds 100,000 entries"
        if not n2:
            text += "."
        elif not many:
            text += " and does not have a TTL configured."
        elif n2 == n1:
            text += " and none of them has a TTL configured."
        else:
            text += f" and {n2} of them {'does' if n2 == 1 else 'do'} not have a TTL configured."
        narrative.append(text)
        narrative.append("Reviewing lifecycle management and retention strategy may help reduce administrative overhead and prevent uncontrolled growth.")
    else:
        narrative.append(f"The {total:,} reference sets in this deployment are within the sizes QRadar handles comfortably. The largest, {items[0]['name']}, holds {items[0]['current_count']:,} entries, "
                         "well below the 100,000 entry review threshold.")
        narrative.append(f"{len(no_ttl)} sets have no TTL. At the current sizes this is low risk, but sets that are populated automatically (for example by rules, "
                         "threat feeds or content packs) can grow without bound, so a TTL is good practice for them.")
    if detected:
        narrative.append(msg)

    findings: list[dict] = []
    big = lambda rows: [f"{x['name']}: {x['current_count']:,} entries, {x['ttl_display']}" for x in rows[:10]]
    if large_no_ttl:
        findings.append(_finding("REFSET_NO_TTL_LARGE", "critical" if any(x["current_count"] > CRIT_AT for x in large_no_ttl) else "high",
                                 f"Large reference set(s) without TTL ({len(large_no_ttl)})",
                                 f"{len(large_no_ttl)} reference set(s) over 100,000 entries have no TTL configured, including {_names(large_no_ttl)}.", big(large_no_ttl),
                                 "Review the business requirement and consider implementing a TTL to expire stale entries automatically."))
    if over_500k:
        findings.append(_finding("REFSET_OVER_500K", "critical", f"Reference sets above 500,000 entries ({len(over_500k)})",
                                 f"{len(over_500k)} reference set(s) exceed 500,000 entries, including {_names(over_500k)}.", big(over_500k),
                                 "Review retention strategy and lifecycle management for these sets."))
    elif over_100k:
        findings.append(_finding("REFSET_OVER_100K", "high", f"Reference sets above 100,000 entries ({len(over_100k)})",
                                 f"{len(over_100k)} reference set(s) exceed 100,000 entries, including {_names(over_100k)}.", big(over_100k),
                                 "Review whether all entries remain required and whether the configured TTL is appropriate."))
    if over_1m:
        findings.append(_finding("REFSET_VERY_LARGE", "critical", f"Reference sets above 1,000,000 entries ({len(over_1m)})",
                                 f"{len(over_1m)} reference set(s) hold over 1,000,000 entries ({_names(over_1m)}). Consultant Attention Required.", big(over_1m),
                                 "Review use case design and reduce retention."))
    if detected:
        findings.append(_finding("REFSET_TOMCAT_CORRELATION", "high", "Large reference sets correlated with Tomcat / App Framework observations", msg, ev,
                                 "Review large reference sets and TTL values alongside the Tomcat and App Framework findings."))
    if over_100k:       # feeds the Application score
        findings.append(_finding("REFSET_APP_IMPACT", "high" if over_500k else "medium", "Large reference sets add load to the App Framework and Reference Set Management",
                                 f"{len(over_100k)} reference set(s) exceed 100,000 entries. QRadar apps and content packs that populate or read reference sets "
                                 "(threat intelligence, UBA, Pulse) inherit that cost.", big(over_100k), "Review the large sets together with the applications that maintain them.",
                                 category="applications"))

    return {"available": True, "total_reference_sets": total, "total_elements": sum(x["current_count"] for x in items),
            "largest_set": {"name": items[0]["name"], "count": items[0]["current_count"], "ttl": items[0]["ttl_display"], "risk": items[0]["risk"]},
            "over_100k_count": len(over_100k), "over_500k_count": len(over_500k), "over_1m_count": len(over_1m), "warning_count": len(warn),
            "without_ttl_count": len(no_ttl), "with_ttl_count": with_ttl, "large_without_ttl_count": len(large_no_ttl),
            "ttl_coverage_pct": round(with_ttl / total * 100, 1),
            "risk_distribution": {"healthy": sum(x["risk"] == "Low" for x in items), "warning": len(warn),
                                  "high": sum(x["risk"] == "High" for x in items), "critical": sum(x["risk"] == "Critical" for x in items)},
            "top_10_largest": top_10, "report_sets": report_sets, "expensive_sets": expensive, "consultant_attention": [x["name"] for x in over_1m],
            "items": items, "executive_summary": exec_lines, "key_findings": key, "recommendations": recs, "narrative": narrative, "findings": findings,
            "tomcat_correlation": {"detected": detected, "message": msg, "evidence": ev, "large_sets_present": bool(over_100k)}, "ibm_guidance": guidance}
