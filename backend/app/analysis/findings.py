"""Findings engine: turns parsed + analysed data into KB-mapped findings, scoring and an executive summary."""
from __future__ import annotations

import re
from typing import Any

from app.analysis import kb, scoring

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def make_finding(code: str, *, source: str, observation: str, severity: str | None = None, source_ref: str | None = None,
                 evidence: Any = None, hosts: list[str] | None = None, title: str | None = None, category: str | None = None,
                 root_cause: str = "", overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """``overrides`` carries object-specific impact / recommendation text (e.g. from :mod:`app.analysis.storage_reco`) that replaces the KB template."""
    e = kb.BY_CODE[code]
    sev = severity or e.severity
    prio = {"critical": "P1", "high": "P2", "medium": "P3", "low": "P4", "info": "P4"}[sev]
    if SEV_ORDER[sev] <= SEV_ORDER.get(e.severity, 2):
        prio = min(prio, e.priority) if e.priority and prio else prio
    f = {"code": code, "category": category or e.category, "source": source, "source_ref": source_ref, "severity": sev, "priority": prio,
         "title": title or e.title, "observation": observation, "description": e.description, "root_cause": root_cause or "",
         "impact": e.impact, "business_impact": e.business_impact, "risk": e.risk, "recommendation": list(e.recommendation),
         "best_practice": e.best_practice, "evidence": evidence, "hosts": hosts or [], "status": "open"}
    if overrides:
        f.update({k: v for k, v in overrides.items() if k in ("impact", "business_impact", "risk", "recommendation", "best_practice", "root_cause", "description") and v})
    return f


def _mount_of(f: dict[str, Any]) -> str | None:
    """Filesystem a DISK_CAPACITY finding is about (None when it names none)."""
    return f.get("_mount")


def build_findings(a: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    # ---- notifications -----------------------------------------------------
    notif = a.get("notifications") or {}
    grouped: dict[tuple[str, str], list[dict]] = {}
    for n in notif.get("items", []):
        if n["status"] in ("closed", "resolved", "dismissed"):
            continue
        key = (n.get("kb_code") or "GENERIC_CRITICAL", n["effective_severity"], n.get("affected_object") if n.get("reco_details") is not None else "")
        grouped.setdefault(key, []).append(n)
    for (code, sev, _obj), items in grouped.items():
        # informational / cleared notifications are analysed and reported, but are not findings - except mounted media, which is
        # reported as an explicit Informational finding so the report shows it was evaluated and why no action is needed
        if sev == "info" and not any(i.get("reco_details") is not None for i in items):
            continue
        if code == "GENERIC_CRITICAL" and sev == "low":
            continue
        first = items[0]
        hosts = sorted({i.get("host") for i in items if i.get("host")})
        entry = kb.BY_CODE[code]
        cat = {"notifications": "notifications"}.get(entry.category, entry.category)
        occ = sum(int(i.get("occurrence_count") or 1) for i in items)
        if len(items) == 1:
            obs = first["message"][:300] + (f" (raised {occ} times)" if occ > 1 else "")
        else:
            obs = f"{len(items)} distinct notifications ({occ} occurrences), e.g. \"{first['message'][:200]}\""
        evidence: Any = [{"id": i["id"], "message": i["message"][:300], "timestamp": i.get("timestamp"), "host": i.get("host")} for i in items[:10]]
        title, overrides = None, None
        if first.get("reco_details") is not None:
            # evidence-driven storage notification: this finding is about ONE affected object and carries that object's own text
            if len(items) == 1:
                obs = first.get("observation") or obs
                obs = f"{obs} QRadar notification: \"{first['message'][:160]}\"" + (f" (raised {occ} times)" if occ > 1 else "")
            title = f"{kb.BY_CODE[code].title}: {first.get('affected_object') or 'filesystem not identified'}"
            overrides = {k: first.get(k) for k in ("impact", "business_impact", "risk", "recommendation", "best_practice")}
            overrides["description"] = first.get("finding_description")
            evidence.insert(0, {"assessment": {"observed": first.get("observed"), "evidence": first.get("evidence"), "confidence": first.get("confidence"),
                                                "impact_level": first.get("impact_level"), "recommendations": first.get("reco_details"),
                                                "rejected": first.get("rejected_recommendations")}})
        f = make_finding(code, source="notification", severity=sev if sev in SEV_ORDER else None, source_ref=first["id"], observation=obs,
                         evidence=evidence, hosts=hosts, title=title, overrides=overrides,
                         category=cat if cat in ("deployment", "performance", "licensing", "logsources", "applications", "wincollect", "notifications") else "notifications",
                         root_cause=first.get("root_cause", ""))
        if first.get("reco_details") is not None:
            f["_mount"] = ",".join(sorted((first.get("affected") or {}).get("filesystem", "").split(", "))) or None
            if first.get("priority") == "P4":
                f["priority"] = "P4"
        out.append(f)

    # ---- deployment ---------------------------------------------------------
    for c in a.get("deployment_checks", []):
        if c["status"] == "PASS":
            continue
        code = {"connectivity": "DEPLOY_CONNECTIVITY", "ha": _ha_code(c), "version": "VERSION_MISMATCH"}.get(c["id"], "DEPLOY_CONFIG")
        if c["id"] == "xml" and c["status"] == "WARNING":
            code = "DEPLOY_CONFIG"
        sev = "critical" if c["status"] == "CRITICAL" else "medium"
        if code == "HA_NOT_CONFIGURED":
            sev = "medium"
        out.append(make_finding(code, source="deployment", source_ref=c["id"], severity=sev, observation=f"{c['name']}: {c['detail']}", title=f"{c['name']} - {c['status']}",
                                root_cause=c.get("recommendation", ""), category="deployment"))
    ver = a.get("environment", {}).get("version")
    if ver and re.match(r"7\.[0-4]\.", ver):
        out.append(make_finding("HOST_STALE", source="deployment", source_ref="version", severity="medium" if ver.startswith("7.4") else "high",
                                observation=f"QRadar {ver} is on an older release line; review lifecycle status and plan the upgrade.", category="deployment"))

    # ---- performance ---------------------------------------------------------
    for p in a.get("performance_assessments", []):
        evaluated_media = p["severity"] == "info" and p.get("reco_details") is not None and p.get("mount")
        if (p["severity"] in ("ok", "info") and not evaluated_media) or not (p.get("code") or evaluated_media):
            continue
        p = {**p, "code": p.get("code") or "DISK_CAPACITY"}
        ev: dict[str, Any] = {"value": p["value"], "unit": p["unit"], "threshold": p["threshold"]}
        overrides = None
        if p.get("reco_details") is not None:
            ev.update({k: v for k, v in (p.get("evidence") or {}).items() if k in ("observed", "evidence", "rejected")})
            ev.update(confidence=p.get("confidence"), impact_level=p.get("impact_level"), recommendations=p["reco_details"])
            overrides = {k: p.get(k) for k in ("impact", "business_impact", "risk", "recommendation", "best_practice", "description")}
        f = make_finding(p["code"], source="performance", source_ref=p["key"], severity=p["severity"],
                         observation=f"[{p['host']}] {p['finding']}", hosts=[p["host"]], title=f"{p['label']} on {p['host']}",
                         root_cause=p["root_cause"], category="performance", evidence=ev, overrides=overrides)
        if p.get("mount"):
            f["_mount"] = p["mount"]
        out.append(f)

    # ---- licensing -----------------------------------------------------------
    lic = a.get("licensing") or {}
    host_block = (lic.get("hosts") or {}).get("hosts") or []
    for hh in host_block:                       # host-wise: each host is judged against its own allocation and its own measurements
        u = hh["usage"]
        for name, key, unit in (("EPS", "eps", "EPS"), ("FPM", "fpm", "FPM")):
            alloc = hh["allocation"][key]
            cur = (hh["eps_history"].get("average") if key == "eps" and hh["eps_history"]["available"] else u[key]["current"])
            peak = (hh["eps_history"].get("peak") if key == "eps" and hh["eps_history"]["available"] else u[key]["peak"])
            if not alloc or cur is None:
                continue
            pct = max(x for x in ((100.0 * peak / alloc) if peak is not None else None, (100.0 * cur / alloc)) if x is not None)
            sev = "critical" if pct >= 100 else "high" if pct >= 90 else "medium" if pct >= 75 else None
            if not sev:
                continue
            code = "LIC_EPS_EXCEEDED" if key == "eps" and pct >= 100 else "LIC_FPM_EXCEEDED" if key == "fpm" and pct >= 100 else "LIC_NEAR_LIMIT"
            obs = (f"{hh['hostname']} ({hh['role_label']}) {name}: allocated {alloc:.0f}, average/current {cur:.0f}"
                   + (f", peak {peak:.0f}" if peak is not None else "") + f" ({pct:.0f}% of this host's allocation).")
            out.append(make_finding(code, source="licensing", source_ref=f"{hh['host_id']}:{name}", severity=sev, observation=obs, category="licensing", hosts=[str(hh["hostname"])],
                                    title=f"{hh['hostname']}: {name} licence utilisation {pct:.0f}% of allocation"))
    for m in (lic.get("eps"), lic.get("fpm")) if not host_block else ():
        if not m or m.get("risk") in (None, "unknown", "low"):
            continue
        pct = m.get("peak_pct") or m.get("consumption_pct") or 0
        code = "LIC_EPS_EXCEEDED" if m["name"] == "EPS" and pct >= 100 else "LIC_FPM_EXCEEDED" if m["name"] == "FPM" and pct >= 100 else "LIC_NEAR_LIMIT"
        sev = {"critical": "critical", "high": "high", "medium": "medium"}[m["risk"]]
        fc = (m.get("forecast") or [{}])[-1]
        if not m.get("capacity") or m.get("current") is None:
            continue                           # a usage finding needs a validated capacity and a measured current value
        basis = "allocated" if m.get("allocated") else "licensed"
        obs = f"{m['name']}: {basis} {m['capacity']:.0f}, current {m['current']:.0f}" + (f", peak {m['peak']:.0f}" if m.get("peak") is not None else "") + f" ({pct:.0f}% of the {basis} {m['name']})."
        if fc.get("pct"):
            obs += f" 12-month forecast {fc['pct']:.0f}%."
        out.append(make_finding(code, source="licensing", source_ref=m["name"], severity=sev, observation=obs, category="licensing",
                                title=f"{m['name']} licence utilisation {pct:.0f}% of allocation" if m.get("allocated") else f"{m['name']} licence utilisation {pct:.0f}%"))
    if not lic.get("perpetual") and lic.get("expiry_days") is not None and lic["expiry_days"] < 90:
        out.append(make_finding("LIC_EXPIRING", source="licensing", source_ref="expiry", severity="critical" if lic["expiry_days"] < 0 else "high" if lic["expiry_days"] < 30 else "medium",
                                observation=f"Licence expiry in {lic['expiry_days']} days ({lic['expiry']})." if lic["expiry_days"] >= 0 else f"Licence expired {-lic['expiry_days']} days ago.", category="licensing"))

    # ---- log sources ---------------------------------------------------------
    ls = a.get("logsources") or {}
    if ls.get("total"):
        total = ls["total"]
        kind_code = {"no_events": "LOGSOURCE_NO_EVENTS", "disabled": "LOGSOURCE_DISABLED", "error": "DSM_ERRORS", "auth": "DSM_ERRORS",
                     "parsing": "PARSING_ERRORS", "generic_dsm": "PARSING_ERRORS", "intermittent": "LOGSOURCE_NO_EVENTS", "high_eps": "LOGSOURCE_HIGH_EPS"}
        for g in ls.get("groups", []):
            code = kind_code.get(g["kind"])
            if not code:
                continue
            out.append(make_finding(code, source="logsource", source_ref=g["key"], severity=g["severity"], category="logsources", title=g["title"],
                                    observation=f"{g['title']} ({g['pct']:.1f}% of {total} log sources). Recommended action: {g['action']}.",
                                    evidence=g["sources"][:15], root_cause=""))
        co = ls.get("coalescing") or {}
        review = [r for r in co.get("records") or [] if r["severity"] in ("critical", "high", "medium")]
        if review:                                       # evidence-based: disabled alone with low volume is informational and raises no finding
            sev = next(x for x in ("critical", "high", "medium") if any(r["severity"] == x for r in review))
            n_hi = co.get("high_eps_disabled", 0)
            obs = (f"{len(review)} log source(s) with event coalescing disabled warrant review ({n_hi} above {co['high_eps_threshold']:g} EPS; "
                   f"{co['disabled_active']} of {co['assessed']} assessed sources have the setting disabled).")
            if co.get("storage_correlation"):
                obs += " " + co["storage_correlation"]
            elif co.get("retention_correlation"):
                obs += " " + co["retention_correlation"]
            obs += " " + co["repetition_data"]
            out.append(make_finding("LOGSOURCE_COALESCING_DISABLED", source="logsource", source_ref="coalescing", severity=sev, category="logsources",
                                    observation=obs, evidence=[{"name": r["log_source"], "eps": r["average_eps"], "coalescing": r["coalescing"], "risk": r["severity_label"],
                                                                "store_pct": r["storage_utilization"], "case": r["case"]} for r in review[:15]],
                                    root_cause="Coalescing Events is cleared for these log sources (sensordevice.coalesce_events = false). This is a configuration observation; "
                                               "the collected data does not show whether it contributes to storage consumption."))
        up = (ls.get("unknown_protocols") or {}).get("count", 0)
        if up:
            out.append(make_finding("LOGSOURCE_PROTOCOL_UNKNOWN", source="logsource", source_ref="protocol", severity="low", category="logsources",
                                    observation=f"{up} log source(s) have no protocol that could be resolved from the bundle metadata.",
                                    evidence=[r["reason"] for r in ls["unknown_protocols"]["reasons"]]))
        if ls.get("unknown", 0) / total > 0.2:
            out.append(make_finding("DSM_ERRORS", source="logsource", source_ref="status-unavailable", severity="low", category="logsources", title="Log source status not available",
                                    observation=f"{ls['unknown']} log sources have no status information in the export."))

    # ---- wincollect ------------------------------------------------------------
    # Evidence rules: agent findings need an agent inventory with runtime state; log-source findings use only WinCollect-related log sources;
    # versions are never called outdated here (no supported-version list in a bundle).
    wc = a.get("wincollect") or {}
    if wc.get("total"):
        bad = wc["disconnected"] + wc["error"]
        if bad:
            pct = 100.0 * bad / wc["total"]
            out.append(make_finding("WINCOLLECT_COMM", source="wincollect", severity="critical" if pct >= 50 else "high" if pct >= 10 else "medium", category="wincollect",
                                    observation=f"{bad} of {wc['total']} WinCollect agents ({pct:.1f}%) are disconnected, silent or in error.",
                                    evidence=[x["name"] for x in wc["communication_problems"][:15]]))
        if wc["outdated"]:
            pct = 100.0 * wc["outdated"] / wc["total"]
            out.append(make_finding("WINCOLLECT_OUTDATED", source="wincollect", severity="medium" if pct >= 25 else "low", category="wincollect",
                                    observation=f"{wc['outdated']} agent(s) ({pct:.0f}%) run outdated versions; latest seen {wc.get('latest_seen')}.",
                                    evidence=[f"{x['name']} {x['version']}" for x in wc["old_versions"][:15]]))
        if wc["standalone"]:
            out.append(make_finding("WINCOLLECT_STANDALONE", source="wincollect", severity="low", category="wincollect",
                                    observation=f"{wc['standalone']} agent(s) run in standalone mode (unmanaged centrally)."))
        if wc["deployment_problems"] or wc["config_issues"]:
            out.append(make_finding("WINCOLLECT_COMM", source="wincollect", severity="medium", category="wincollect", title="WinCollect configuration / deployment issues",
                                    observation=f"{len(wc['config_issues'])} configuration issue(s) and {len(wc['deployment_problems'])} deployment issue(s) detected.",
                                    evidence=[x["reason"] for x in (wc["config_issues"] + wc["deployment_problems"])[:10]]))
    # a WinCollect DSM / protocol log source that went silent (Agent Management sources are control-plane sources and are silent by design)
    silent = [x for x in wc.get("log_sources") or [] if x.get("role") != "agent_management" and x.get("status") == "enabled" and x.get("silent_hours") is not None
              and x["silent_hours"] > 24 * 7]
    if silent:
        out.append(make_finding("WINCOLLECT_SILENT", source="wincollect", severity="medium", category="wincollect",
                                observation=f"{len(silent)} WinCollect log source(s) have not received events for more than 7 days.",
                                evidence=[f"{x['name']}: last event {x['last_event'] or 'never'}" for x in silent[:15]]))
    if wc.get("coverage") == "partial":
        n = wc.get("wincollect_log_sources", 0)
        out.append(make_finding("WINCOLLECT_VISIBILITY", source="wincollect", severity="info", category="wincollect",
                                observation=f"{n} WinCollect-related log source(s) were identified, but the collected logs contain no registered WinCollect agents with runtime status; agent health was not assessed.",
                                evidence=[x["name"] for x in wc.get("log_sources", [])[:15]]))

    # ---- applications -----------------------------------------------------------
    fix_reco = {r["name"].lower(): r for r in (a.get("app_reco") or {}).get("items", []) if r.get("category") == "fix_existing"}   # app-specific troubleshooting from the recommendation engine
    for it in (a.get("applications") or {}).get("items", []):
        for iss in it["issues"]:
            rec = fix_reco.get(str(it["name"]).lower()) if iss["code"] == "APP_FRAMEWORK" else None
            out.append(make_finding(iss["code"], source="application", source_ref=it["id"], severity={"high": "high", "medium": "medium", "low": "low"}[iss["severity"]],
                                    observation=f"{it['name']} {it.get('version') or ''} on {it.get('host') or 'unknown host'}: {iss['observation']}", hosts=[str(it.get("host"))] if it.get("host") else [],
                                    category="applications", title=f"{kb.BY_CODE[iss['code']].title}: {it['name']}", evidence=(rec or {}).get("evidence") or None,
                                    overrides={"recommendation": rec["recommendation"]} if rec else None))

    # ---- reference sets ---------------------------------------------------------
    rs = a.get("referencesets") or {}
    if rs.get("total_reference_sets"):
        for f in rs.get("findings", []):
            code = f.get("code")
            if code and code in kb.BY_CODE:
                out.append(make_finding(
                    code,
                    source="reference_data",
                    source_ref=f.get("source_ref"),
                    severity=f.get("severity"),
                    category=f.get("category") or "performance",
                    title=f.get("title"),
                    observation=f.get("observation"),
                    evidence=f.get("evidence"),
                    overrides=f.get("overrides"),
                ))

    # ---- PostgreSQL database health (q_db_size / q_table_size / q_table_bloat) -----------------
    for f in (a.get("dbstats") or {}).get("findings", []):
        if f["code"] in kb.BY_CODE and f["severity"] != "info":
            out.append(make_finding(f["code"], source="dbstats", source_ref=f["code"], severity=f["severity"], category="performance", title=f["title"],
                                    observation=f["observation"], evidence=f.get("evidence"), overrides={"recommendation": f["recommendation"]} if f.get("recommendation") else None))

    # ---- auto update ---------------------------------------------------------------
    au = a.get("autoupdate") or {}
    if au.get("errors") or au.get("repo_reachable") is False:
        out.append(make_finding("AUTOUPDATE_FAILED", source="autoupdate", severity="medium", category="deployment",
                                observation=("Repository unreachable. " if au.get("repo_reachable") is False else "") + (f"Last result: {au.get('last_status')}. " if au.get("last_status") else "") + f"{len(au.get('errors', []))} error(s) recorded.",
                                evidence=[e.get("message") for e in au.get("errors", [])[:5]]))
    elif au.get("pending_updates"):
        out.append(make_finding("AUTOUPDATE_PENDING", source="autoupdate", severity="low", category="deployment",
                                observation=f"{au['pending_updates']} update(s) pending installation."))

    # ---- IBM infrastructure sizing -----------------------------------------------------
    sizing = a.get("sizing") or {}
    code_of = {"cpu": "SIZING_CPU", "ram": "SIZING_MEMORY", "storage": "SIZING_STORAGE"}
    for h in sizing.get("hosts", []):
        for sf in h.get("findings", []):
            row = h[sf["metric"]]
            actual = f"{row['actual']} (IBM minimum {row['min']}, IBM suggested {row['rec']})" if row.get("actual") is not None else "not determined"
            risk = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}[sf["severity"]]
            text = [sf["observation"]]
            if sf.get("correlation"):
                text.append(f"{sf['correlation']} {sf['evidence']}")
            out.append(make_finding(
                code_of[sf["metric"]], source="sizing", severity=sf["severity"], category="infrastructure", hosts=[str(h["hostname"])],
                source_ref=f"{h['hostname']}:{sf['metric']}", observation=" ".join(text),
                title=f"{kb.BY_CODE[code_of[sf['metric']]].title}: {h['hostname']}",
                evidence={"current": actual, "ibm_version": sizing.get("version", {}).get("ibm_table"), "tier": h["tier"]["label"],
                          "status": sf["status"], "measured": sf.get("measured")},
                root_cause=sf.get("correlation") or "",
                overrides={"impact": sf["impact"], "recommendation": sf["recommendation"], "risk": f"{risk} - {'confirmed by measured utilisation' if sf.get('correlation') else 'allocation is below IBM guidance'}.",
                           "description": f"IBM QRadar {sizing.get('version', {}).get('ibm_table')} sizing guidance for a {h['role_name']} "
                                          f"({h['tier']['label']}); see {sizing.get('source')}."}))

    # ---- historical EPS vs licence threshold (only when the history supports a finding) ----------------------------------------------------
    for v in (a.get("eps_history") or {}).get("views", []):
        z = v.get("assessment") or {}
        code = "LICH_DROPS_AT_CAPACITY" if z.get("scenario") == "D" else "LICH_PEAK_ABOVE_THRESHOLD" if z.get("scenario") == "C" and z.get("recurring") else "LICH_NEAR_CAPACITY" if z.get("scenario") == "B" else None
        if not code:
            continue
        out.append(make_finding(code, source="licensing", severity=z["severity"], source_ref=f"eps_history:{v['key']}", category="licensing", hosts=[] if v["key"] == "environment" else [v["host"]],
                                observation=z["observation"] + " " + (z.get("decision") or ""), evidence=z.get("evidence"), root_cause="Measured from the get_logs pipeline files; see the EPS history on the Licensing tab.",
                                title=f"{v['host']}: " + kb.BY_CODE[code].title))
    # ---- EPS & capacity planning (the capacity module already holds the evidence, calculation and recommendation) --------------
    for cf in (a.get("capacity") or {}).get("findings", []):
        if cf["code"] == "CAP_FORWARD_DROPS":
            continue                                # same entries as HOST_EPS_BACKLOG; shown in the capacity module and report instead
        out.append(make_finding(cf["code"], source="capacity", severity=cf["severity"], category="infrastructure", hosts=[cf["host"]] if cf.get("host") else [],
                                source_ref=f"capacity:{cf['code']}:{cf.get('host')}", observation=cf["observation"], title=cf["title"], root_cause=cf["root_cause"],
                                evidence=cf["evidence"], overrides={"impact": cf["impact"], "recommendation": cf["recommendation"], "business_impact": cf["business_opportunity"]}))

    # ---- managed-host evidence (qradar.log / qradar.error categories, tunnels, services, backlog) -----------------------
    for h in (a.get("hosts") or {}).get("hosts", []):
        name = str(h["hostname"])
        for lf in h.get("log_findings", []):
            code = "HOST_EPS_BACKLOG" if lf["category"] == "backlog" else "HOST_LOG_ERRORS"
            out.append(make_finding(code, source="host_logs", severity=lf["severity"], category=kb.BY_CODE[code].category, hosts=[name],
                                    source_ref=f"{name}:log:{lf['category']}", observation=f"[{name}] {lf['observation']}",
                                    title=f"{lf['label']} on {name}", evidence={"host": name, "category": lf["category"], "count": lf["count"], "first": lf.get("first"),
                                                                              "last": lf.get("last"), "peak_day": lf.get("peak_day"), "samples": lf.get("samples")},
                                    overrides={"recommendation": [f"Investigate the {lf['label'].lower()} on {name}; the most frequent message is: \"{lf['sample'][:160]}\"."]
                                               + list(kb.BY_CODE[code].recommendation)}))
        dep = h.get("deployment_data") or {}
        if dep.get("failing"):
            out.append(make_finding("HOST_TUNNEL_FAILURE", source="host_logs", severity="high", hosts=[name], source_ref=f"{name}:tunnels",
                                    observation=f"[{name}] {dep['failing']} of {dep['units']} managed tunnels are failing to start ({dep['failures']:,} failures"
                                                + (f" between {dep['first'][:16]} and {dep['last'][:16]}" if dep.get("first") and dep.get("last") else "") + ")."
                                                + (f" Cause reported: {dep['reasons'][0]['reason']}." if dep.get("reasons") else ""),
                                    title=f"Managed tunnels failing on {name}", evidence={"host": name, **{k: dep.get(k) for k in ("units", "failing", "failures", "first", "last", "reasons")}}))
        for s in h.get("service_rows", []):
            if s["status"] in ("critical", "warning") and s["expected"] and (s["failures"] or s["restarts"]):
                out.append(make_finding("HOST_SERVICE_FAILURE", source="host_logs", severity="high" if s["status"] == "critical" else "medium", hosts=[name],
                                        source_ref=f"{name}:service:{s['service']}", observation=f"[{name}] Service {s['service']}: {s['reason']}.",
                                        title=f"Service {s['service']} unstable on {name}", evidence={"host": name, **{k: s[k] for k in ("service", "state", "restarts", "failures", "restart_times")}}))

    out = _merge_corroborated(out)
    for f in out:
        f.pop("_mount", None)

    # drop exact duplicates (same code + source_ref + observation)
    seen, uniq = set(), []
    for f in out:
        k = (f["code"], f["source"], f.get("source_ref"), f["observation"][:120])
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    uniq.sort(key=lambda f: (SEV_ORDER[f["severity"]], f["priority"]))
    return uniq


def _merge_corroborated(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A QRadar notification that merely restates a finding discovered by direct analysis is folded into that
    finding as corroborating evidence instead of being listed (and scored) twice."""
    direct: dict[tuple[str, str | None], dict[str, Any]] = {}
    for f in findings:
        if f["source"] != "notification":
            k = (f["code"], _mount_of(f))
            cur = direct.get(k)
            if cur is None or SEV_ORDER[f["severity"]] < SEV_ORDER[cur["severity"]]:
                direct[k] = f
    kept: list[dict[str, Any]] = []
    for f in findings:
        # a storage notification only corroborates a direct finding about the SAME filesystem
        target = direct.get((f["code"], _mount_of(f))) if f["source"] == "notification" else None
        if target is None:
            kept.append(f)
            continue
        ev = target.get("evidence")
        notes = [e["message"] for e in (f.get("evidence") or []) if isinstance(e, dict) and e.get("message")][:3]
        corro = {"corroborating_notifications": notes}
        if isinstance(ev, dict):
            ev.setdefault("corroborating_notifications", notes)
        elif isinstance(ev, list):
            ev.append(corro)
        else:
            target["evidence"] = corro
        if notes:
            target["observation"] += f" QRadar also raised {len(f.get('evidence') or [1])} related notification(s), e.g. \"{notes[0][:160]}\"."
        for h in f.get("hosts") or []:
            if h not in target["hosts"]:
                target["hosts"].append(h)
        if SEV_ORDER[f["severity"]] < SEV_ORDER[target["severity"]]:
            target["severity"], target["priority"] = f["severity"], f["priority"]
    return kept


def top_recommendations(findings: list[dict[str, Any]], n: int = 10) -> list[dict[str, Any]]:
    """Group findings by KB code, rank by severity then volume, return the top *n* actionable items."""
    groups: dict[str, dict[str, Any]] = {}
    for f in findings:
        if f.get("status") in ("dismissed", "resolved") or f["severity"] == "info":
            continue            # informational findings need no action, so they never rank as a recommendation
        # filesystem findings are per object: /store and /media/cdrom must never share one recommendation list
        gkey = f"{f['code']}|{f['title']}" if f["code"] == "DISK_CAPACITY" else f["code"]
        g = groups.setdefault(gkey, {"code": f["code"], "title": f["title"] if f["code"] == "DISK_CAPACITY" else kb.BY_CODE[f["code"]].title, "category": f["category"], "severity": f["severity"],
                                          "priority": f["priority"], "count": 0, "recommendation": f["recommendation"], "best_practice": f["best_practice"],
                                          "impact": f["impact"], "business_impact": f["business_impact"], "finding_ids": [], "observations": []})
        g["count"] += 1
        g["observations"].append(f["observation"][:200])
        if SEV_ORDER[f["severity"]] < SEV_ORDER[g["severity"]]:
            g["severity"], g["priority"] = f["severity"], f["priority"]
        if "id" in f:
            g["finding_ids"].append(f["id"])
    ranked = sorted(groups.values(), key=lambda g: (SEV_ORDER[g["severity"]], g["priority"], -g["count"]))
    for i, g in enumerate(ranked[:n], 1):
        g["rank"] = i
        g["observations"] = g["observations"][:3]
    return ranked[:n]


def _ha_code(c: dict[str, Any]) -> str:
    """Knowledge-base entry for the HA deployment check (the check text itself is customer wording, see ha_summary)."""
    d = c.get("detail") or ""
    if c["status"] == "CRITICAL":
        return "HA_FAILOVER"
    if d.startswith("No High Availability") or "unprotected critical hosts" in d:
        return "HA_NOT_CONFIGURED"
    return "DEPLOY_CONFIG"


def executive_summary(a: dict[str, Any], score: dict[str, Any], cats: dict[str, Any], findings: list[dict[str, Any]]) -> dict[str, Any]:
    env = a.get("environment", {})
    tot = score["severity_totals"]
    assessed = scoring.assessed_categories(cats)          # categories with no data (score None / NOT_ASSESSED) are never ranked
    not_assessed = [c["label"] for c in cats.values() if not scoring.is_assessed(c)]
    weakest = sorted(assessed, key=lambda c: c["score"])[:3]
    strongest = sorted([c for c in assessed if c not in weakest], key=lambda c: -c["score"])[:2]
    top = top_recommendations(findings, 5)
    n_hosts = len(a.get("topology", {}).get("nodes", []))
    verdict = ("is operating in good health with minor tuning opportunities" if score["score"] >= 85 else
               "is broadly healthy but has several areas that need attention" if score["score"] >= 70 else
               "shows significant health concerns that should be addressed promptly" if score["score"] >= 55 else
               "is at material operational risk and requires immediate remediation")
    p1 = (f"The QRadar deployment{' (version ' + env['version'] + ')' if env.get('version') else ''} comprising {n_hosts} managed host(s) "
          f"{verdict}, with an overall health score of {score['score']}/100 (grade {score['grade']}) and a {score['risk_level'].lower()} risk rating.")
    p2 = (f"The assessment identified {tot['critical']} critical, {tot['high']} high, {tot['medium']} medium and {tot['low']} low severity findings. "
          + (f"The weakest assessed areas are {', '.join(f'{c['label']} ({c['score']})' for c in weakest)}"
             + (f"; the strongest assessed areas are {', '.join(f'{c['label']} ({c['score']})' for c in strongest)}." if strongest else ".") if weakest else
             "No category had sufficient data to be scored."))
    partial = [c["label"] for c in cats.values() if not scoring.is_assessed(c) and c.get("assessment_status") == scoring.PARTIAL]
    not_assessed = [x for x in not_assessed if x not in partial]
    if partial:
        p2 += (f" {', '.join(partial)} was only partially assessed: related log sources were detected, but agent-level health could not be validated from the "
               f"collected logs, so it is excluded from the rankings and the overall score.")
    if not_assessed:
        p2 += (f" {', '.join(not_assessed)} could not be assessed because sufficient information was unavailable in the collected logs; "
               f"{'it is' if len(not_assessed) == 1 else 'they are'} excluded from the rankings and the overall score is based on the {len(assessed)} assessed categories.")
    p3 = "Priority actions: " + "; ".join(f"{i + 1}) {t['title']}" for i, t in enumerate(top)) + "." if top else "No priority actions identified."
    bullets = []
    topo = a.get("topology") or {}
    rc = topo.get("role_counts") or {}
    if rc:
        names = (("Console", "Console", "Consoles"), ("EP", "Event Processor", "Event Processors"), ("EC", "Event Collector", "Event Collectors"),
                 ("FP", "Flow Processor", "Flow Processors"), ("DN", "Data Node", "Data Nodes"), ("App Host", "App Host", "App Hosts"))
        mix = ", ".join(f"{rc[k]} {one if rc[k] == 1 else many}" for k, one, many in names if rc.get(k))
        ha = topo.get("ha") or {}
        ha_txt = (f"High Availability configured ({len(ha['pairs'])} pair(s))" if ha.get("pairs") else
                  "no High Availability configured" if ha.get("conclusion") == "not_configured" else "High Availability status not determined")
        bullets.append(f"Deployment: {mix}; {ha_txt}.")
    sz = (a.get("sizing") or {}).get("summary") or {}
    if sz.get("hosts_assessed"):
        bad = sz["below_recommendation"] + sz["below_minimum"]
        if bad:
            tail = (f", {sz['below_minimum']} of them below the IBM minimum" if sz["below_minimum"] else "")
            link = " These sizing deficiencies may contribute to observed performance issues." if sz.get("correlations") or any(
                f["category"] == "performance" and f["severity"] in ("critical", "high") for f in findings) else ""
            bullets.append(f"Infrastructure Sizing Findings: {bad} host{' was' if bad == 1 else 's were'} identified as operating below IBM recommended resource allocations{tail}.{link}")
        else:
            bullets.append(f"Infrastructure Sizing Findings: all {sz['hosts_assessed']} assessed host(s) meet the IBM recommended CPU, memory and storage allocations "
                           f"for QRadar {(a.get('sizing') or {}).get('version', {}).get('ibm_table')}.")
    hs_sum = (a.get("hosts") or {}).get("summary") or {}
    if hs_sum.get("total"):
        parts = f"{hs_sum['total']} managed host(s): {hs_sum['healthy']} healthy, {hs_sum['warning']} warning, {hs_sum['critical']} critical"
        if hs_sum.get("unknown"):
            parts += f", {hs_sum['unknown']} not determined"
        top = hs_sum.get("top_problematic") or []
        tail = ""
        if top:
            t = top[0]
            tail = f" Most affected: {t['hostname']} ({t['role']}, score {t['score']}) - " + "; ".join(r.split(":")[0] for r in t["reasons"]) + "."
        bullets.append(f"Managed Host Health: {parts}.{tail}")
    ls = a.get("logsources") or {}
    if ls.get("total"):
        hs = (ls.get("health_score") or {}).get("score")
        bullets.append(f"{ls['total']} log sources analysed ({ls.get('critical', 0)} critical, {ls['silent_count']} not reporting, {ls['disabled']} disabled; "
                       f"log source health {hs if hs is not None else 'n/a'}/100) generating {ls['total_eps']:.0f} EPS in aggregate.")
    wc = a.get("wincollect") or {}
    if wc.get("total"):
        bullets.append(f"{wc['total']} WinCollect agents ({wc['connected']} connected, {wc['disconnected']} disconnected, {wc['error']} in error).")
    elif wc.get("wincollect_log_sources"):
        bullets.append(f"{wc['wincollect_log_sources']} WinCollect-related log source(s) detected; agent-level health could not be assessed from the collected logs.")
    ap = a.get("applications") or {}
    if ap.get("total"):
        bullets.append(f"{ap['total']} applications ({ap['running']} running, {ap['error'] + ap['degraded'] + ap['stopped']} not healthy).")
    db = a.get("dbstats") or {}
    if db.get("available") and db.get("executive_summary"):
        bullets.append("PSQL Database Analysis: " + " ".join(db["executive_summary"]))
    lic = a.get("licensing") or {}
    eu = (lic.get("eps") or {}).get("usage") or {}
    ecap = (lic.get("eps") or {}).get("capacity")
    ebasis = "allocated" if (lic.get("eps") or {}).get("allocated") else "licensed"
    if eu.get("status") == "validated" and ecap:
        bullets.append(f"EPS consumption at {lic['eps']['consumption_pct']:.2f}% of the {ecap:.0f} EPS {ebasis} ({eu.get('source') or 'measured rate'}).")
    elif ecap:
        bullets.append(f"EPS {ebasis}: {ecap:.0f}; usage could not be validated ({eu.get('reason') or 'Usage Data Not Available'}).")
    co = ls.get("coalescing") or {}
    if co.get("executive_summary"):
        bullets.append("Event Coalescing: " + co["executive_summary"])
    from app.analysis import critical as crit_an
    crit = crit_an.critical_findings(findings)
    return {"headline": f"Overall health {score['score']}/100 - {score['risk_level']} risk", "paragraphs": [p1, p2, p3], "highlights": bullets,
            "critical_findings": crit_an.executive_lines(crit)}
