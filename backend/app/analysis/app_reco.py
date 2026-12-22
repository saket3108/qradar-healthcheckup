"""QRadar application and content recommendation engine.

Runs locally on data already extracted from the bundle (App Framework inventory, Extensions Management inventory, log sources, flow sources,
licence figures); nothing is sent to an external service.  It recommends only items that are missing, relevant, compatible and verified, and it
never recommends installing something that is already installed: an installed-but-unhealthy app is an operational finding instead.

Matching of *installed* items is by App ID first, then by normalised canonical name or a known alias (exact, never substring), so "IBM QRadar Hub" == "QRadar Hub" while
"Threat Intelligence" is never mistaken for the Security Threat Monitoring content extension.  "Unknown" (inventory unavailable) is never reported as "Not Installed".

Identity of a *recommended* item (official name, type, publisher, URL, minimum QRadar release) is never written here or in the rule catalog: it comes from the
verified IBM Application Exchange record named by ``catalog_id`` (:mod:`app.analysis.verified_catalog`).  A rule without a verified record is reported as an
unverified capability suggestion: no official name, no Application Exchange link, never offered as installable.
"""
from __future__ import annotations

import re
from typing import Any

from app.analysis import app_catalog as cat
from app.analysis import verified_catalog as vcat
from app.parsers.content_ext import normalise

USER_ACT = re.compile(r"windows security|active directory|ldap|okta|azure|linux os|aix|ibm i\b|vpn|radius|cisco acs|identity|authentication|sso", re.I)
DNS_DEDICATED = re.compile(r"\bbind\b|infoblox|microsoft dns|bluecat|\bdns\b", re.I)
DNS_ADJACENT = re.compile(r"web gateway|squid|ironport|check point|blue coat|zscaler|proxy|microsoft isa", re.I)
PROXY = re.compile(r"blue coat|squid|ironport|microsoft isa|web gateway|zscaler|proxy", re.I)
DNS_STRONG_EPS = 5.0          # configurable: combined EPS of dedicated DNS log sources above which DNS telemetry counts as strong
FLOW_STRONG_FPM = 1000.0      # configurable: average flows per minute above which flow telemetry counts as strong
USER_STRONG = 3               # configurable: authentication / user-activity log sources needed for strong relevance
HEALTHY = {"running", "up", "active", "completed"}
RANK = {"Installed - Needs Attention": 0, "Recommended": 1, "Compatibility Review Required": 2, "Optional": 3, "Installation Status Unknown": 4, "Not Applicable": 5, "Already Installed": 6}


def _vt(v: Any) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:3])


def _fmt(t: tuple[int, ...]) -> str:
    return ".".join(str(x) for x in t)


def _is_dns(ls: dict) -> bool:
    return bool(DNS_DEDICATED.search(str(ls.get("type") or "")))


def telemetry(logsources: list[dict], flow_sources: list[dict], licensing: dict | None) -> dict[str, Any]:
    """Relevance evidence derived from the bundle only.  Levels: strong / weak / none."""
    on = [s for s in logsources if s.get("enabled", True) and not s.get("internal")]
    user = [s for s in on if USER_ACT.search(str(s.get("type") or ""))]
    ded = [s for s in on if _is_dns(s)]
    adj = [s for s in on if DNS_ADJACENT.search(str(s.get("type") or ""))]
    ded_eps = sum(float(s.get("eps") or 0) for s in ded)
    prox = [s for s in on if PROXY.search(str(s.get("type") or ""))]
    fl = [f for f in flow_sources if str(f.get("enabled", "t")).lower() in ("t", "true", "1", "yes") or f.get("enabled") is True]
    fpm = ((licensing or {}).get("fpm") or {})
    avg, peak = fpm.get("average"), fpm.get("peak")
    names = lambda xs: ", ".join(sorted({str(s.get("type")) for s in xs}))[:160]
    out: dict[str, Any] = {}
    out["user_activity"] = {"level": "strong" if len(user) >= USER_STRONG else "weak" if user else "none", "count": len(user),
                            "evidence": [f"{len(user)} enabled log source(s) of authentication / user-activity types ({names(user)})"] if user else ["No authentication or user-activity log sources detected"]}
    dl = "strong" if ded_eps >= DNS_STRONG_EPS else "weak" if (ded or adj) else "none"
    out["dns"] = {"level": dl, "count": len(ded),
                  "evidence": ([f"{len(ded)} dedicated DNS log source(s) ({names(ded)}) with combined {ded_eps:g} EPS"] if ded else ["No dedicated DNS log source (BIND, Infoblox, Microsoft DNS, BlueCat) detected"])
                  + ([f"{len(adj)} proxy / gateway log source(s) that the DNS Analyzer documentation lists as supported ({names(adj)})"] if adj else [])}
    avg_f = float(avg) if avg is not None else None
    fl_level = "none" if not fl and not (avg_f or 0) else "strong" if fl and (avg_f or 0) >= FLOW_STRONG_FPM else "weak"
    out["flow"] = {"level": fl_level, "count": len(fl), "average_fpm": avg, "peak_fpm": peak,
                   "evidence": [f"{len(fl)} enabled flow source(s) ({', '.join(str(f.get('name')) for f in fl[:4])})" if fl else "No flow source configured",
                                f"Average {avg:g} flows per minute (peak {peak:g})" if avg is not None and peak is not None else "No flow-rate measurement available"]}
    out["proxy"] = {"level": "strong" if len(prox) >= 2 else "weak" if prox else "none", "count": len(prox),
                    "evidence": [f"{len(prox)} proxy / web gateway log source(s) ({names(prox)})"] if prox else ["No proxy or web gateway log sources detected"]}
    return out


def _resolve(comp: dict, apps: list[dict], pk: dict, framework_known: bool, content_type: bool) -> dict[str, Any]:
    ids = {str(i) for i in comp.get("app_ids", [])}
    aliases = {normalise(a) for a in comp["aliases"]}
    fw = [a for a in apps if str(a.get("app_id")) in ids] or [a for a in apps if normalise(a.get("name")) in aliases]
    pref = tuple(normalise(x) + " " for x in comp.get("prefixes", []))
    pkgs = [p for p in pk.get("packages", []) if p["key"] in aliases or (pref and p["key"].startswith(pref))] if pk.get("available") else []
    r: dict[str, Any] = {"label": comp["label"], "state": "missing", "version": None, "source": None, "app": None, "pkg": pkgs[0] if pkgs else None, "history": []}
    if fw:
        a = sorted(fw, key=lambda x: (str(x.get("health")) == "healthy", str(x.get("name"))))[0]
        ok = str(a.get("status") or "").lower() in HEALTHY and a.get("health") != "critical"
        r.update(state="installed" if ok else "attention", version=a.get("version"), source="App Framework", app=a)
        return r
    live = [p for p in pkgs if p["installed"]]
    if live:
        p = live[0]
        r.update(state="attention" if p["status"] == "INSTALLED_WITH_ERROR" else "installed", version=p["version"], source="Extensions Management", pkg=p)
        return r
    if pkgs:
        r["history"] = [{"version": p["version"], "status": p["status"], "uninstalled_on": p.get("uninstalled_on"), "installed_on": p.get("installed_on"), "failed": p.get("failed_attempt")} for p in pkgs]
    if content_type and not pk.get("available"):
        r["state"] = "unknown"
    elif not content_type and not framework_known and not pk.get("available"):
        r["state"] = "unknown"
    return r


def _history_text(c: dict) -> str:
    h = [x for x in c["history"] if x.get("uninstalled_on") or x.get("installed_on")]
    if not h:
        return ""
    last = max(h, key=lambda x: str(x.get("uninstalled_on") or x.get("installed_on")))
    return f"Previously installed and removed (last package {last['version']}, {str(last.get('uninstalled_on') or last.get('installed_on'))[:10]})."


def _components(item: dict) -> list[dict]:
    return item.get("components") or [{"label": item["name"], "aliases": item["aliases"], "app_ids": item.get("app_ids", []), "prefixes": item.get("prefixes", [])}]


def _score(f: dict[str, float]) -> float:
    return round(20 * sum(cat.WEIGHTS[k] * max(0.0, min(5.0, f[k])) for k in cat.WEIGHTS), 1)


def _priority(score: float) -> str:
    return "High" if score >= cat.HIGH_AT else "Medium" if score >= cat.MEDIUM_AT else "Low"


ENGINE = 2          # bump when the stored result layout changes; stored results with another value are regenerated
FORBIDDEN_PHRASES = ("no action. re-assess", "re-assess if the evidence", "reassess if the evidence", "availability requires validation", "consider this as a later enhancement")
MSG_D = "Compatibility with the detected QRadar version has not been confirmed. Check the official IBM Application Exchange listing before installing."
MSG_E = "No specific recommendation is supported by the available assessment evidence."


def forbidden_in(text: str) -> list[str]:
    t = " ".join(str(text or "").lower().split())
    return [p for p in FORBIDDEN_PHRASES if p in t]


def _patch(fix_pack: Any) -> int | None:
    """Update-package / fix-pack level of the detected release; ``None`` when it cannot be read (never assumed)."""
    if fix_pack in (None, "", "GA"):
        return 0 if fix_pack == "GA" else None
    m = re.search(r"(?:UP|FP|PATCH|IF)\s*(\d+)", str(fix_pack), re.I)
    return int(m.group(1)) if m else None


def _identity(it: dict, ver: tuple[int, ...], fix_pack: Any = None) -> dict[str, Any] | None:
    """The verified listing that applies to this QRadar release: of the listings whose documented minimum (release and patch level) is met, the one with the
    highest minimum; when none is met (or the release is unknown) the listing with the lowest minimum, so the compatibility text states the gap honestly."""
    recs = [r for r in (vcat.get(c) for c in it.get("catalog_ids", [])) if r]
    if not recs:
        return None

    def key(r: dict) -> tuple:
        return (_vt(r.get("min_qradar")) or (0,), int(r.get("min_qradar_patch") or 0))

    dp = _patch(fix_pack)
    meets = [r for r in recs if ver and r.get("min_qradar") and ((ver + (0, 0, 0))[:3] > (_vt(r["min_qradar"]) + (0, 0, 0))[:3]
                                                              or ((ver + (0, 0, 0))[:3] == (_vt(r["min_qradar"]) + (0, 0, 0))[:3] and (key(r)[1] == 0 or (dp is not None and dp >= key(r)[1]))))]
    return max(meets, key=key) if meets else min(recs, key=key)


def _compat(rec: dict | None, ver: tuple[int, ...], fix_pack: Any, dep_ok: bool | None = None) -> tuple[str, str, float]:
    """(state, text, factor).  state: verified | review | unsupported.  Only the minimum QRadar release stated in the Application Exchange listing is used;
    a release that the listing does not document is never assumed to be compatible."""
    shown = f"QRadar {_fmt(ver)}" + (f" {fix_pack}" if fix_pack not in (None, "", "GA") else "") if ver else "the installed QRadar release (not detected)"
    mv = _vt(rec.get("min_qradar")) if rec else ()
    if not rec or not mv:
        return "review", MSG_D, 1.5
    mp = int(rec.get("min_qradar_patch") or 0)
    need = f"QRadar {_fmt(mv)}" + (f" with update package / fix pack {mp}" if mp else "") + " or later"
    src = f'The Application Exchange listing "{rec["display_name"]}" (version {rec["listing_version"]}) documents {need}.'
    if not ver:
        return "review", f"{src} The QRadar version could not be read from the bundle. {MSG_D}", 1.0
    v3, m3 = (ver + (0, 0, 0))[:3], (mv + (0, 0, 0))[:3]
    if rec.get("release_restricted") and v3[:2] != m3[:2]:
        return "review", f"{src} The listing is restricted to that release line, so compatibility with {shown} is not confirmed. {MSG_D}", 1.5
    if v3 < m3:
        return "unsupported", f"{src} {shown} is below the documented minimum.", 0.0
    if v3 == m3 and mp:
        dp = _patch(fix_pack)
        if dp is None:
            return "review", f"{src} The update package / fix pack level of {shown} could not be read. {MSG_D}", 1.5
        if dp < mp:
            return "unsupported", f"{src} {shown} is below the documented patch level.", 0.0
    return "verified", f"{src} {shown} meets the documented minimum.", 5.0


def analyse_app_reco(apps_data: dict | None, pk: dict | None, logsources: list[dict], flow_sources: list[dict], licensing: dict | None,
                     env: dict | None, catalog: list[dict] | None = None) -> dict[str, Any]:
    apps = list((apps_data or {}).get("items") or [])
    pk = pk or {"available": False, "packages": []}
    framework_known = bool(apps) or bool(pk.get("available"))
    ver = _vt((env or {}).get("version"))
    ver_txt = f"{(env or {}).get('version') or 'unknown'}" + (f" {env['fix_pack']}" if (env or {}).get("fix_pack") not in (None, "", "GA") else "")
    tel = telemetry(logsources, flow_sources, licensing)
    fw = (licensing or {}).get("app_framework") or {}
    free_mb = fw.get("available_memory_mb")
    items: list[dict[str, Any]] = []
    fix_pack = (env or {}).get("fix_pack")
    for it in (catalog or cat.CATALOG):
        rec = _identity(it, ver, fix_pack)
        itype = rec["type"] if rec else "Unverified capability suggestion"
        iname = rec["display_name"] if rec else it.get("capability", it["id"].replace("_", " ").title())
        noun = "content extension" if itype == "Content Extension" else "application" if itype == "Application" else "capability"
        it = {**it, "name": iname, "type": itype, "aliases": it.get("aliases", [])}
        comps = [_resolve(c, apps, pk, framework_known, itype != "Application") for c in _components(it)]
        if it.get("needs_content_inventory") and not pk.get("available"):
            for c in comps:
                if c["state"] == "missing":
                    c["state"] = "unknown"
        states = {c["state"] for c in comps}
        rel_key = it.get("relevance")
        rel = tel.get(rel_key, {"level": "strong" if rel_key == "always" else "none", "evidence": []}) if rel_key not in ("always", "need") else \
            {"level": "strong" if rel_key == "always" else "none", "evidence": ["Applies to every deployment" if rel_key == "always" else "No detection or search requirement that needs this content was identified in the bundle"]}
        deps = []
        for d in it.get("deps", []):
            dc = _resolve({"label": d.title(), "aliases": [d], "app_ids": []}, apps, pk, framework_known, False)
            deps.append({"name": d.title(), "state": "installed" if dc["state"] in ("installed", "attention") else dc["state"]})
        dep_ok = all(d["state"] == "installed" for d in deps) if deps else None
        need_mb = cat.MEM_MB.get(it["id"])
        mem_ok = (free_mb >= need_mb) if (need_mb and free_mb is not None) else None
        cstate, ctext, cfac = _compat(rec, ver, fix_pack, dep_ok)
        evidence = [] if (rel_key == "always" or [c for c in comps if c["state"] in ("installed", "attention")]) else list(rel.get("evidence", []))
        detected = [{"label": c["label"], "state": c["state"], "version": c["version"], "source": c["source"]} for c in comps]
        missing = [c for c in comps if c["state"] == "missing"]
        installed = [c for c in comps if c["state"] == "installed"]
        attention = [c for c in comps if c["state"] == "attention"]
        hist = " ".join(t for t in (_history_text(c) for c in missing) if t)
        r: dict[str, Any] = {"id": it["id"], "name": iname, "official_name": iname if rec else None, "catalog_id": rec["catalog_id"] if rec else None,
                             "verification_status": "VERIFIED" if rec else "UNVERIFIED", "catalog_revision": vcat.revision(), "listing_title": rec["official_name"] if rec else None,
                             "listing_version": rec["listing_version"] if rec else None, "available_version": rec["listing_version"] if rec else None, "publisher": rec["publisher"] if rec else None,
                             "supported_qradar": (f"QRadar {rec['min_qradar']}" + (f" update package / fix pack {rec['min_qradar_patch']}" if rec.get("min_qradar_patch") else "") + " or later") if rec and rec.get("min_qradar") else None,
                             "catalog_source": "IBM Application Exchange", "last_verified": vcat.refreshed_on() if rec else None, "technical_details": [],
                             "app_exchange_url": rec["catalog_url"] if rec else None, "type": itype, "purpose": it["benefit_technical"], "phase": it["phase"], "phase_name": cat.PHASES[it["phase"]], "qualifiers": list(it.get("qualifiers", [])),
                             "detected": detected, "compatibility": {"state": cstate, "text": ctext}, "dependencies": deps, "relevance": rel["level"],
                             "business_benefit": it["benefit_business"], "technical_benefit": it["benefit_technical"], "prerequisites": list(it["prereq"]),
                             "ibm_reference": (f"IBM Application Exchange listing \"{rec['official_name']}\" (catalog ID {rec['catalog_id']}, version {rec['listing_version']})" if rec
                                               else "No verified IBM Application Exchange listing; this is a capability suggestion, not an installable item"),
                             "installed_version": next((c["version"] for c in comps if c["version"]), None), "severity": None, "troubleshooting": [], "history": [h for c in comps for h in c["history"]]}
        # ---- status ---------------------------------------------------------------------------------------------
        if attention:
            a = attention[0]
            app = a.get("app") or {}
            err = str(app.get("last_error") or "").strip()
            fail = (a.get("pkg") or {}).get("failed_attempt")
            r.update(status="Installed - Needs Attention", category="fix_existing", severity="high" if app.get("health") == "critical" else "medium", score=100.0, priority="High" if app.get("health") == "critical" else "Medium",
                     host=app.get("host"), app_status=app.get("status_raw") or app.get("status"))
            r["observation"] = f"{a['label']} {a['version'] or ''} is installed but reports status {app.get('status_raw') or app.get('status') or 'unhealthy'}" + (f" on {app.get('host')}" if app.get("host") else "") + "."
            r["current_status"] = f"Installed - {app.get('status_raw') or 'needs attention'}"
            r["why"] = "The application is deployed but not delivering its function; installing it again would not help. This is an operational finding, not an installation recommendation."
            r["recommendation"] = list(cat.TROUBLESHOOT.get(it["id"]) or ["Review the application logs on the App Host and the Admin > Apps health status.", "Check free application-pool memory, Docker health and the application configuration, then restart or redeploy the app."])
            if err:
                evidence.append(f"Application error: {err[:300]}")
            if fail:
                evidence.append(f"Extension history: an attempted {fail['version']} installation ended {fail['status']}" + (f" ({str(fail['on'])[:10]})" if fail.get("on") else "") + f"; version {a['version']} remains installed.")
            if app.get("memory_mb"):
                evidence.append(f"Allocated application memory {app['memory_mb']:,} MB" + (f"; free application pool {free_mb:,.0f} MB" if free_mb is not None else ""))
            r["compatibility"] = {"state": "n/a", "text": "Already installed; compatibility applies to the next upgrade, not to a new installation."}
            r["factors"] = {}
        elif it["id"] == "ueba_ml" and any("Machine" in c["label"] for c in installed) and not any("User" in c["label"] for c in installed):
            r.update(status="Installed - Needs Attention", category="fix_existing", severity="medium", score=90.0, priority="High", host=None)
            r["observation"] = "Machine Learning Analytics is installed but the UEBA app was not detected."
            r["current_status"] = "Machine Learning Analytics installed; UEBA not detected"
            r["why"] = "Machine Learning Analytics depends on the UEBA app; without it the machine-learning models have no user data."
            r["recommendation"] = ["Verify the UEBA installation and its dependencies in Extensions Management and the App Framework inventory.", "Confirm the Sense DSM is installed and the UEBA dashboard contains user data."]
            r["factors"] = {}
        elif not missing and not [c for c in comps if c["state"] == "unknown"]:
            r.update(status="Already Installed", category="installed", score=0.0, priority="-", severity=None)
            r["observation"] = "; ".join(f"{c['label']} {c['version'] or ''} detected via {c['source']}".replace("  ", " ") for c in installed) + "."
            r["current_status"] = "Already Installed"
            r["why"] = f"This {noun} is already installed in the environment."
            ver_txt_i = next((c["version"] for c in installed if c["version"]), None)
            r["recommendation"] = [f"This {noun} is already installed. No additional installation is required.",
                                   f"Detected version {ver_txt_i}; this assessment does not establish whether it is the latest available release." if ver_txt_i else "The installed version could not be read from the bundle, so this assessment does not state whether it is current."]
            r["compatibility"] = {"state": "n/a", "text": "Already installed."}
            r["factors"] = {}
        elif [c for c in comps if c["state"] == "unknown"]:
            r.update(status="Installation Status Unknown", category="unknown", score=0.0, priority="-", severity=None)
            r["observation"] = f"The installation status of this {noun} could not be confirmed from the uploaded diagnostics."
            r["current_status"] = "Unable to Verify"
            r["why"] = "Recommending an installation without knowing what is already installed risks duplicating or conflicting with existing content."
            r["recommendation"] = ["Review the installed extensions in QRadar (Admin > Extensions Management) before deciding whether installation is required."]
            r["technical_details"] = ["The Extensions Management inventory (content_package, content_localization and content_status tables) is not present in the uploaded bundle, so the item is not reported as missing.",
                                      "To automate this check, collect a get_logs bundle that includes those tables and re-run the assessment."] if it.get("needs_content_inventory") or itype != "Application" else \
                                     ["The App Framework application inventory is not present in the uploaded bundle, so the item is not reported as missing."]
            r["factors"] = {}
        else:
            # missing (some or all components) -> evaluate relevance, compatibility and readiness
            lvl = rel["level"]
            r["factors"] = {"impact": it["impact"], "relevance": {"strong": 5.0, "weak": 2.5, "none": 0.0}[lvl] if rel_key not in ("always",) else 4.0, "effort": it["effort"], "compat": cfac,
                            "deps": 0.0 if (dep_ok is False or mem_ok is False) else 5.0 if (dep_ok or mem_ok) else 3.0, "value": it["value"]}
            score = _score(r["factors"])
            r["score"] = score
            names = ", ".join(c["label"] for c in missing)
            partial = f" ({', '.join(c['label'] for c in installed)} already installed)" if installed else ""
            r["observation"] = f"{names} not detected{partial}. {hist}".strip()
            r["current_status"] = "Not installed" + (" (previously installed and removed)" if hist else "")
            r["severity"] = None
            if rec is None:
                r.update(status="Optional", category="unverified", priority="Low", severity=None, current_status="Not assessed: no verified Application Exchange listing")
                r["why"] = "No IBM Application Exchange listing has been verified for this capability, so it is not offered as an installable application."
                r["recommendation"] = [MSG_E, "This is an unverified capability suggestion, not an installable item; it carries no official name or Application Exchange link."]
                r["compatibility"] = {"state": "review", "text": "Not applicable: there is no verified listing to check."}
            elif cstate == "unsupported" or lvl == "none" and rel_key in ("flow", "need", "proxy"):
                r.update(status="Not Applicable", category="not_applicable", priority="-", severity=None)
                if rel_key == "flow":
                    r["current_status"] = "Not Applicable Based on Available Evidence"
                    r["why"] = "Network Traffic Analysis needs flow telemetry; none was found in the bundle."
                elif rel_key == "proxy":
                    r["why"] = "The dashboards depend on web proxy / gateway log data, which was not found."
                elif rel_key == "need":
                    r["why"] = "Custom properties are only worth adding for a specific detection or search need; none was identified."
                else:
                    r["why"] = "The documented minimum QRadar version is not met."
                r["recommendation"] = [f"This {noun} is not required based on the findings available in this assessment.", r["why"]] if cstate != "unsupported" else \
                    [f"Not Recommended for This Environment: {ctext}"]
            else:
                if cstate == "review" or mem_ok is False or dep_ok is False:
                    status = "Compatibility Review Required"
                else:
                    status = it.get("when_relevant", "Optional")
                    if lvl == "weak":
                        status = it.get("when_weak", "Optional")
                    elif lvl == "none":
                        status = it.get("when_none", "Optional")
                    if rel_key == "always" and status == "Recommended" and score < cat.MEDIUM_AT:
                        status = "Optional"
                r.update(status=status, category="recommended_content" if "content" in it["type"].lower() and "app" not in it["type"].lower() else "recommended_apps", priority=_priority(score))
                if status == "Optional" and r["priority"] == "High":
                    r["priority"] = "Medium"
                if status == "Compatibility Review Required":
                    r["priority"] = "Medium" if score >= cat.MEDIUM_AT else "Low"
                r["why"] = it["benefit_business"]
                r["recommendation"] = _reco_text(it, status, comps, tel, mem_ok, dep_ok, need_mb, free_mb)
            if mem_ok is False:
                evidence.append(f"Free application-pool memory {free_mb:,.0f} MB is below the {need_mb:,} MB the app needs")
            elif mem_ok:
                evidence.append(f"Free application-pool memory {free_mb:,.0f} MB covers the {need_mb:,} MB the app needs")
            for d in deps:
                evidence.append(f"Dependency {d['name']}: {d['state']}")
            if r["status"] in ("Recommended", "Optional", "Compatibility Review Required"):
                r["prerequisites"] = list(it["prereq"])
        if it["id"] == "analyst_workflow" and r["status"] == "Compatibility Review Required" and hist:
            r["recommendation"].append("Analyst Workflow was previously installed and removed here; confirm with the SOC whether that was intentional before reinstalling.")
        if r["status"] in ("Recommended", "Optional", "Compatibility Review Required", "Not Applicable") and rel_key == "flow" and rel["level"] != "none":
            r["recommendation"] = ["Evaluate Relevant Network Analytics Capabilities: " + r["recommendation"][0]] + r["recommendation"][1:] if r.get("recommendation") else r.get("recommendation")
        if it["id"] == "dns_analyzer" and r["status"] in ("Optional", "Recommended", "Compatibility Review Required"):
            r["qualifiers"].append("Potential Future Enhancement" if rel["level"] != "strong" else "DNS telemetry present")
        if hist and r["status"] not in ("Already Installed", "Installed - Needs Attention"):
            evidence.append(hist)
        r["evidence"] = evidence + ([f"Detected in QRadar {ver_txt}"] if ver else [])
        items.append(r)
    items.sort(key=lambda x: (RANK[x["status"]], -x.get("score", 0), x["phase"], x["name"]))
    counts = {k: sum(1 for i in items if i["status"] == k) for k in cat.STATUSES}
    cats = {k: [i["id"] for i in items if i["category"] == k] for k in ("fix_existing", "recommended_apps", "recommended_content")}
    return {"available": True, "engine": ENGINE, "catalog_revision": vcat.revision(), "qradar_version": ver_txt, "summary": {"already_installed": counts["Already Installed"], "needs_attention": counts["Installed - Needs Attention"], "recommended": counts["Recommended"],
            "optional": counts["Optional"], "compatibility_review": counts["Compatibility Review Required"], "not_applicable": counts["Not Applicable"], "unknown": counts["Installation Status Unknown"], "total": len(items)},
            "items": items, "categories": cats, "plan": _plan(items), "telemetry": {k: {kk: vv for kk, vv in v.items() if kk != "count"} for k, v in tel.items()},
            "content_inventory": _inventory(pk), "weights": cat.WEIGHTS,
            "privacy": "Analysis ran locally on the uploaded bundle. No customer data was sent to an external service; documentation references are public product names and versions only.",
            "method": "Catalog items are matched by App ID, then by canonical name or alias (exact match). Priority = weighted score of SOC impact, telemetry relevance, effort, compatibility, dependency readiness and business value; a missing item is never Critical."}


def _reco_text(it: dict, status: str, comps: list[dict], tel: dict, mem_ok: bool | None, dep_ok: bool | None, need_mb: int | None, free_mb: Any) -> list[str]:
    """Customer-facing action lines.  Wording follows the case matrix: C (optional), D (compatibility not verified) or a concrete install action."""
    names = ", ".join(c["label"] for c in comps if c["state"] == "missing")
    noun = "content extension" if it["type"] == "Content Extension" else "application"
    out: list[str] = []
    if status == "Compatibility Review Required":
        out.append(it["action"] if it.get("action") else f"Review the supported QRadar versions and the existing coverage for {names} before installing it.")
        out.append(MSG_D)
        if mem_ok is False:
            out.append(f"Free application-pool memory ({free_mb:,.0f} MB) is below the {need_mb:,} MB required; allocate additional application memory or deploy an App Host first.")
        if dep_ok is False:
            out.append("Install the required dependencies first before configuring this extension.")
    elif status == "Recommended":
        out.append(f"Install {names} through Admin > Extensions Management or the IBM QRadar Hub app, after verifying prerequisites on the IBM Application Exchange listing.")
    else:
        out.append(f"This {noun} is optional.")
        out.append(it["action"] if it.get("action") else "Consider it if the organization requires the additional monitoring capabilities it provides.")
    if it["id"] == "sigma_yara":
        out.append("Validate community Sigma or YARA rule sets in a staging environment before deploying to production.")
    return out


def _plan(items: list[dict]) -> list[dict[str, Any]]:
    todo = [i for i in items if i["status"] in ("Installed - Needs Attention", "Recommended", "Optional", "Compatibility Review Required")]
    done = {i["name"] for i in items if i["status"] == "Already Installed"}
    plan: list[dict[str, Any]] = []
    fix = [i for i in todo if i["status"] == "Installed - Needs Attention"]
    if fix:
        plan.append({"phase": 0, "name": "Stabilise existing applications", "items": [{"name": i["name"], "action": "Troubleshoot", "status": i["status"]} for i in fix], "note": "Operational findings come first; they are fixes, not installations."})
    for ph, nm in cat.PHASES.items():
        rows = [i for i in todo if i["phase"] == ph and i["status"] != "Installed - Needs Attention"]
        here_done = sorted(i["name"] for i in items if i["phase"] == ph and i["status"] == "Already Installed")
        if not rows and not here_done:
            continue
        note = (f"Already installed: {', '.join(here_done)}." if here_done else "")
        if ph == 3 and any(i["id"] == "ueba_ml" and i["status"] != "Already Installed" for i in rows):
            note += " Install UEBA and let it build risk profiles (about a day) before enabling Machine Learning Analytics."
        plan.append({"phase": ph, "name": nm, "items": [{"name": i["name"], "action": "Evaluate" if i["status"] in ("Optional", "Compatibility Review Required") else "Install", "status": i["status"]} for i in rows],
                     "note": note.strip(), "complete": not rows and bool(here_done) and not (done - set(here_done) and False)})
    return plan


def _inventory(pk: dict) -> dict[str, Any]:
    if not pk.get("available"):
        return {"available": False, "status": "Content Extension Installation Status: Unable to Verify", "installed": [], "installed_count": 0, "removed_count": 0, "failed": []}
    pkgs = pk["packages"]
    inst = [p for p in pkgs if p["installed"]]
    return {"available": True, "status": "Inventory read from Extensions Management (content_package)", "installed_count": len(inst), "removed_count": sum(1 for p in pkgs if not p["installed"]),
            "installed": [{"name": p["name"], "version": p["version"], "status": p["status"], "installed_on": p["installed_on"], "authored_by": p["authored_by"], "min_qradar_version": p["min_qradar_version"]} for p in inst],
            "failed": [{"name": p["name"], **p["failed_attempt"]} for p in pkgs if p.get("failed_attempt")],
            "removed": [{"name": p["name"], "version": p["version"], "uninstalled_on": p["uninstalled_on"]} for p in pkgs if not p["installed"]]}
