"""Evidence-based host role resolution for the deployment topology.

Rules (see the product requirements):
  * A hostname NEVER decides a role.  Names are only used to *identify* the same host across sources.
  * Roles come from: deployment.xml, host capabilities, managedhost, serverhost, deployed components, capability xref,
    application / docker evidence and licence identity.
  * Every assignment is validated across all sources that mention the host and gets a confidence score
    (``1 - prod(1 - weight)`` over the agreeing evidence, reduced when sources conflict).
  * Hosts that the Console reports as Deleted / removed are excluded from the topology and listed separately.
  * A host without role-defining evidence stays ``Unknown`` and the reason / missing capability is reported.
"""
from __future__ import annotations

import re
from typing import Any

from app.parsers.common import to_bool, to_int
from app.parsers.deployment import role_from_text

# component types that define a role by themselves (QRadar deployment component vocabulary, not hostnames)
COMPONENT_ROLE = {"magistrate": "Console", "eventprocessor": "EP", "eventcollector": "EC", "eventcollectoringress": "EC",
                  "qflow": "FP", "datanode": "DN"}
APPLIANCE_CODE_ROLE = {"4000": "App Host"}          # QRadar appliance code 4000 = "QRadar SIEM App Host 4000"
PRIORITY = ["Console", "App Host", "DN", "EP", "EC", "FP", "Extension"]
THRESHOLD = 0.5
MAX_CONF = 0.99
_INACTIVE = re.compile(r"deleted|removed|decommission", re.I)
_GENERIC_TYPES = {"software", "hardware", "virtual", "appliance", "", "none", "null"}

W = {"console_flag": 0.90, "capabilities_file": 0.85, "component": 0.88, "appliance_code": 0.80, "docker": 0.80, "docker_volume": 0.60,
     "declared_type": 0.70, "license_identity": 0.50, "capability_xref": 0.55}


def _norm(v: Any) -> str:
    return str(v or "").strip().lower()


def _combine(ws: list[float]) -> float:
    p = 1.0
    for w in ws:
        p *= 1.0 - w
    return min(MAX_CONF, 1.0 - p)


def _ev(source: str, role: str | None, weight: float, detail: str) -> dict[str, Any]:
    return {"source": source, "role": role, "weight": weight, "detail": detail}


def _truthy(v: Any) -> bool:
    return to_bool(v) is True


def _declared_role(raw: Any) -> str | None:
    """A role stated in a *type* field (never in a hostname).  Generic / numeric appliance codes carry no role."""
    s = _norm(raw)
    if s in _GENERIC_TYPES or s.isdigit():
        return None
    r = role_from_text(str(raw))
    return None if r == "Unknown" else r


def resolve_roles(dep: dict[str, Any] | None, managed: list[dict[str, Any]], tables: dict[str, list] | None = None,
                  files: dict[str, Any] | None = None) -> dict[str, Any]:
    dep, tables, files = dep or {}, tables or {}, files or {}
    comp_type = {str(r.get("id")): _norm(r.get("type")) for r in tables.get("component", [])}
    serverhosts = tables.get("serverhost", [])
    sh_by_mh: dict[str, dict] = {}
    for s in serverhosts:                                       # prefer the live row (status 0) when several exist
        k = str(s.get("managed_host_id") or "")
        if k and (k not in sh_by_mh or str(s.get("status")) == "0"):
            sh_by_mh[k] = s
    sh_by_id = {str(s.get("id")): s for s in serverhosts}
    ips_by_mh: dict[str, set[str]] = {}                         # every appliance address of a managed host (an HA pair has two)
    for s in serverhosts:
        if s.get("managed_host_id") and s.get("ip"):
            ips_by_mh.setdefault(str(s["managed_host_id"]), set()).add(str(s["ip"]))
    dep_comp_types: dict[str, list[str]] = {}
    for c in dep.get("components", []):
        if str(c.get("host")) not in ("", "0", "None"):
            dep_comp_types.setdefault(str(c["host"]), []).append(_norm(c.get("type")))
    db_comp_types: dict[str, list[str]] = {}
    for r in tables.get("deployed_component", []):
        t = comp_type.get(str(r.get("component_id")))
        if t:
            db_comp_types.setdefault(str(r.get("managed_host_id")), []).append(t)
    xref: dict[str, list[str]] = {}
    for r in tables.get("managedhostcapabilityxref", []):
        t = comp_type.get(str(r.get("componentid")))
        if t:
            xref.setdefault(str(r.get("managedhostid")), []).append(t)
    lic_identity: dict[str, str] = {}
    for r in tables.get("license_key", []):
        sh = sh_by_id.get(str(r.get("host_id")))
        if sh and sh.get("managed_host_id") and _truthy(r.get("deployed")):
            m = re.search(r"identity=([^\n\\]+)", str(r.get("license_deployed") or ""))
            if m:
                lic_identity[str(sh["managed_host_id"])] = m.group(1).strip()
    removed = tables.get("removed_deployment_components", [])

    # ---------------------------------------------------------------- host universe: deployment.xml, then managedhost
    hosts: dict[str, dict[str, Any]] = {}
    alias: dict[str, str] = {}

    def register(h: dict[str, Any], hid: str) -> None:
        for a in (hid, h.get("ip"), h.get("hostname")):
            if a:
                alias[_norm(a)] = hid

    for h in dep.get("hosts", []):
        hid = str(h["id"])
        hosts[hid] = {"xml": h, "mh": None}
        register(h, hid)
    excluded: list[dict[str, Any]] = []
    seen_excluded: set[str] = set()
    for m in managed:
        hid = str(m.get("id") or "")
        key = hid if hid in hosts else alias.get(_norm(m.get("ip"))) or alias.get(_norm(m.get("hostname")))
        if key is None:
            if _INACTIVE.search(str(m.get("status") or "")):
                if hid in seen_excluded:                        # the same row arrives from the SQL and the TXT dump
                    continue
                seen_excluded.add(hid)
                src = ["managedhost"] + (["serverhost"] if hid in sh_by_mh else []) + \
                      (["removed_deployment_components"] if any(str(x.get("old_host_id")) == hid for x in removed) else [])
                excluded.append({"id": hid, "hostname": m.get("hostname") or None, "ip": m.get("ip"), "status": m.get("status"),
                                 "reason": f"managedhost status is '{m.get('status')}': the host was removed from the deployment and is not in deployment.xml",
                                 "sources": src})
                continue
            key = hid or str(m.get("ip") or m.get("hostname"))
            hosts[key] = {"xml": None, "mh": m}
            register(m, key)
        else:
            hosts[key]["mh"] = m
            register(m, key)

    cap_files = files.get("capabilities", [])
    docker = files.get("docker", [])
    resolved: list[dict[str, Any]] = []
    for hid, rec in hosts.items():
        x, m = rec["xml"] or {}, rec["mh"] or {}
        sh = sh_by_mh.get(hid)
        ip = m.get("ip") or x.get("ip") or (sh or {}).get("ip")
        hostname = m.get("hostname") or x.get("hostname") or None
        ev: list[dict[str, Any]] = []
        searched: list[str] = []

        if x:
            searched.append("deployment.xml")
            if x.get("console") is True:
                ev.append(_ev("deployment.xml", "Console", W["console_flag"], "managedHost console=true"))
            code = _norm(x.get("appliance_code"))
            if code in APPLIANCE_CODE_ROLE:
                ev.append(_ev("deployment.xml", APPLIANCE_CODE_ROLE[code], W["appliance_code"], f"applianceType={code}"))
            dr = _declared_role(x.get("type_raw")) if not code.isdigit() else None
            if dr:
                ev.append(_ev("deployment.xml", dr, W["declared_type"], f"declared type '{x.get('type_raw')}'"))
            for t in sorted(set(dep_comp_types.get(hid, []))):
                if t in COMPONENT_ROLE:
                    ev.append(_ev("deployment.xml", COMPONENT_ROLE[t], W["component"], f"component {t} assigned to host"))
        if m:
            searched.append("managedhost")
            if m.get("isconsole"):
                ev.append(_ev("managedhost", "Console", W["console_flag"], "isconsole=true"))
            code = _norm(m.get("appliance_code"))
            if code in APPLIANCE_CODE_ROLE:
                ev.append(_ev("managedhost", APPLIANCE_CODE_ROLE[code], W["appliance_code"], f"appliancetype={code}"))
            else:
                dr = _declared_role(m.get("appliance_code"))
                if dr:
                    ev.append(_ev("managedhost", dr, W["declared_type"], f"appliance type '{m.get('appliance_code')}'"))
        if tables.get("deployed_component"):
            searched.append("deployed_component")
        for t in sorted(set(db_comp_types.get(hid, []))):
            if t in COMPONENT_ROLE:
                ev.append(_ev("deployed_component", COMPONENT_ROLE[t], W["component"], f"component {t} deployed on host"))
        for cf in cap_files:                                    # matched on IP only (identity), never on role words
            if ip and cf.get("ip") == ip:
                searched.append("hostcapabilities.xml")
                if cf.get("console"):
                    ev.append(_ev("hostcapabilities", "Console", W["capabilities_file"], "isConsole=true"))
                if _norm(cf.get("appliance_type")) in APPLIANCE_CODE_ROLE:
                    ev.append(_ev("hostcapabilities", APPLIANCE_CODE_ROLE[_norm(cf["appliance_type"])], W["capabilities_file"] - 0.1,
                                  f"applianceType={cf['appliance_type']}"))
                break
        if docker:
            searched.append("docker / app framework")
        notes: list[str] = []
        is_console_host = any(e["role"] == "Console" for e in ev)
        for d in docker:
            if ip and d.get("ip") == ip:
                n_apps = len(d.get("containers") or []) or len(d.get("volumes") or [])
                if is_console_host:
                    # The Console runs apps locally when no App Host is attached; that is not evidence of a second role.
                    if n_apps:
                        notes.append(f"{n_apps} application container(s)/volume(s) run locally on the Console (not an App Host)")
                elif d.get("containers"):
                    ev.append(_ev("docker", "App Host", W["docker"], f"{len(d['containers'])} application container(s) running on this host"))
                elif d.get("volumes"):
                    ev.append(_ev("docker", "App Host", W["docker_volume"], f"{len(d['volumes'])} application volume(s) on this host"))
                break
        ident = lic_identity.get(hid)
        if ident and re.search(r"app\s*host", ident, re.I):
            ev.append(_ev("license_key", "App Host", W["license_identity"], f"deployed licence '{ident}'"))
        caps = sorted(set(xref.get(hid, [])))
        if tables.get("managedhostcapabilityxref"):
            searched.append("managedhostcapabilityxref")
        # A capability is not an assignment: consoles carry every capability, so it only counts for non-console hosts,
        # and never on its own (weight < threshold).
        if "datanode" in caps and not any(e["role"] == "Console" for e in ev):
            ev.append(_ev("managedhostcapabilityxref", "DN", W["capability_xref"] - 0.1, "host has the dataNode capability (not an assignment)"))

        by_role: dict[str, list[dict[str, Any]]] = {}
        for e in ev:
            by_role.setdefault(e["role"], []).append(e)
        scores = {r: _combine([e["weight"] for e in es]) for r, es in by_role.items()}
        role, conf = "Unknown", 0.0
        for r in PRIORITY:
            if scores.get(r, 0) >= THRESHOLD:
                role, conf = r, scores[r]
                break
        conflicts = []
        if role != "Unknown":
            conflicts = [r for r, sc in scores.items() if r != role and sc >= THRESHOLD and r in ("Console", "App Host", "DN")
                         and role in ("Console", "App Host", "DN")]
            if conflicts:
                conf = max(0.0, conf - 0.25)
        comps = sorted(set(dep_comp_types.get(hid, [])) | set(db_comp_types.get(hid, [])))
        node = {
            "id": hid, "hostname": hostname or (sh or {}).get("hostname") or hid, "ip": ip, "role": role, "role_confidence": round(conf, 2),
            "role_sources": sorted({e["source"] for e in ev if e["role"] == role}) if role != "Unknown" else [],
            "evidence": ev, "conflicts": conflicts, "notes": notes, "components": comps, "capabilities": caps,
            "status_raw": m.get("status") or x.get("status"),
            "version": m.get("version") or (sh or {}).get("qradar_version") or x.get("version"),
            "token": bool(x.get("token")), "ha_flag": x.get("ha_flag"), "licence_changed": x.get("license_changed"),
            "appliance_ips": sorted(ips_by_mh.get(hid, set())),
            "eps": x.get("eps") or m.get("eps"), "fpm": x.get("fpm") or m.get("fpm"),
            "ha_role": m.get("ha_role") or x.get("ha_role"), "ha_peer": m.get("ha_peer") or x.get("ha_peer"),
            "ha_status": m.get("ha_status") or x.get("ha_status"),
            "cpu_cores": to_int((sh or {}).get("cpus")) or m.get("cpu_cores") or None,
            "memory_bytes": (to_int((sh or {}).get("total_memory")) or 0) * 1024 or m.get("memory_bytes") or None,
            "disk_bytes": m.get("disk_bytes"), "last_seen": m.get("last_seen"), "serverhost_id": (sh or {}).get("id"),
            "source": [s for s in ("deployment.xml" if x else None, "managedhost" if m else None, "serverhost" if sh else None) if s],
            "searched": sorted(set(searched)),
        }
        if role == "Unknown":
            node["unclassified"] = _explain_unknown(node, m, x, caps, searched)
        resolved.append(node)

    unknown = [{"id": n["id"], "hostname": n["hostname"], **n["unclassified"]} for n in resolved if n["role"] == "Unknown"]
    validation = [{"id": n["id"], "hostname": n["hostname"], "ip": n["ip"], "role": n["role"], "confidence": n["role_confidence"],
                   "detection_source": ", ".join(n["role_sources"]) or "none",
                   "evidence": [f"{e['source']}: {e['detail']}" for e in n["evidence"] if e["role"] == n["role"]] or ["no role-defining evidence"],
                   "conflicts": n["conflicts"]} for n in resolved]
    return {"hosts": resolved, "excluded": excluded, "unknown": unknown, "validation": validation,
            "sources_available": {"deployment.xml": bool(dep.get("hosts")), "managedhost": bool(managed), "serverhost": bool(serverhosts),
                                  "deployed_component": bool(tables.get("deployed_component")),
                                  "managedhostcapabilityxref": bool(tables.get("managedhostcapabilityxref")),
                                  "hostcapabilities": bool(cap_files), "docker": bool(docker)}}


def _explain_unknown(node: dict[str, Any], m: dict, x: dict, caps: list[str], searched: list[str]) -> dict[str, Any]:
    reasons = []
    if m:
        reasons.append("managedhost is not flagged as console" + (f" and its appliance type '{m.get('appliance_code')}' maps to no known role"
                                                                    if m.get("appliance_code") else ""))
    if x:
        reasons.append("deployment.xml assigns no role-defining component to the host")
    if not node["components"]:
        reasons.append("no component is deployed on the host")
    if caps:
        reasons.append("capabilities present (" + ", ".join(caps[:6]) + ") but none is assigned")
    return {"reason": "; ".join(reasons) or "no source describes this host", "searched": sorted(set(searched)) or ["none available"],
            "missing": ["Console flag / magistrate component", "App Framework (appliance code 4000, docker applications)",
                        "dataNode component assignment", "eventprocessor / eventcollector / qflow component"]}


def resolve_version(res: dict[str, Any], dep: dict[str, Any] | None, files: dict[str, Any] | None, fallback: str | None) -> dict[str, Any]:
    """QRadar version from structured sources (console first), then host capability files, then deployment.xml, then free text."""
    cands: list[dict[str, Any]] = []
    for n in sorted(res["hosts"], key=lambda n: (n["role"] != "Console", n["hostname"] or "")):
        if n.get("version"):
            cands.append({"version": str(n["version"]), "source": "managedhost / serverhost", "host": n["hostname"]})
    for cf in (files or {}).get("capabilities", []):
        if cf.get("version"):
            cands.append({"version": str(cf["version"]), "source": "hostcapabilities.xml", "host": cf.get("hostname")})
    if dep and dep.get("version"):
        cands.append({"version": str(dep["version"]), "source": "deployment.xml", "host": None})
    if fallback:
        cands.append({"version": str(fallback), "source": "version files", "host": None})
    if not cands:
        return {"value": None, "source": None, "candidates": [], "consistent": None}
    structured = {c["version"] for c in cands if c["source"] != "version files"}
    return {"value": cands[0]["version"], "source": cands[0]["source"], "candidates": cands[:12], "consistent": len(structured) <= 1}


def ha_evidence(dep: dict[str, Any] | None, res: dict[str, Any], managed: list[dict[str, Any]], tables: dict[str, list] | None,
                files: dict[str, Any] | None) -> dict[str, Any]:
    """Check every HA source before concluding anything; returns the evidence list, any pairs found and a conclusion."""
    dep, tables, files = dep or {}, tables or {}, files or {}
    items: list[dict[str, Any]] = []
    pairs: list[dict[str, Any]] = []
    nodes = res["hosts"]
    flagged = [n for n in nodes if _truthy(n.get("ha_flag"))]
    if dep.get("hosts"):
        items.append({"source": "deployment.xml", "checked": f"ha attribute on {len(dep['hosts'])} managedHost element(s)",
                      "result": ("HA enabled on " + ", ".join(n["hostname"] for n in flagged)) if flagged else "ha=false on every host",
                      "configured": bool(flagged)})
    if dep.get("ha_pairs"):
        items.append({"source": "deployment.xml", "checked": "HA / cluster elements", "result": f"{len(dep['ha_pairs'])} HA element(s)", "configured": True})
    secondaries = [m for m in managed if m.get("secondary_host")]
    opts = [m for m in managed if str(m.get("haoptions") or "").strip()]
    if managed:
        items.append({"source": "managedhost", "checked": f"secondary_host and haoptions on {len(managed)} row(s)",
                      "result": "secondary host or HA options present" if (secondaries or opts) else "no secondary_host and no haoptions",
                      "configured": bool(secondaries or opts)})
    sh_rows = {str(s.get("id")): s for s in tables.get("serverhost", [])}
    mh_of_sh = {k: str(s.get("managed_host_id")) for k, s in sh_rows.items()}
    ids = {n["id"] for n in nodes}
    unresolved_pairs: list[dict[str, Any]] = []

    def appliance(sid: Any) -> dict[str, Any] | None:           # the serverhost row behind a primary_host / secondary_host reference
        s = sh_rows.get(str(sid))
        return {"id": str(s.get("id")), "hostname": s.get("hostname"), "ip": s.get("ip"), "status": s.get("status")} if s else None

    for m in secondaries:
        peer = mh_of_sh.get(str(m["secondary_host"]))
        if peer and str(m.get("id")) in ids and peer in ids:
            pairs.append({"primary": str(m["id"]), "secondary": peer, "status": None, "sync": None, "vip": None,
                          "primary_appliance": appliance(m.get("primary_host")), "secondary_appliance": appliance(m.get("secondary_host"))})
        elif str(m.get("id")) in ids and tables.get("serverhost"):
            unresolved_pairs.append({"managed_host": str(m.get("id")), "secondary_host": str(m["secondary_host"]),
                                     "reason": "managedhost.secondary_host does not match any known appliance (serverhost) of a deployed host"})
    ha_tables = [t for t, rows in tables.items() if re.search(r"(^|_)ha(_|$)|hapair|hacluster|high_availability", t) and rows]
    if ha_tables:
        items.append({"source": "HA tables", "checked": ", ".join(ha_tables), "result": f"{sum(len(tables[t]) for t in ha_tables)} row(s)", "configured": True})
    else:
        items.append({"source": "HA tables", "checked": "ha_cluster, ha_pair, ha_node, ha_config, high_availability",
                      "result": "no populated HA table in the bundle", "configured": False})
    for hl in files.get("ha_logs", []):
        if hl.get("activity"):
            items.append({"source": "qradar-ha.log", "checked": hl["file"], "result": f"{hl['activity']} HA activity line(s)", "configured": True})
        elif hl.get("not_configured"):
            items.append({"source": "qradar-ha.log", "checked": hl["file"],
                          "result": f"'HA is not configured' logged {hl['not_configured']} time(s); no HA activity", "configured": False})
    for f in files.get("ha_files", []):
        items.append({"source": "DRBD / HA files", "checked": f["file"],
                      "result": ("DRBD resource(s): " + ", ".join(f["resources"])) if f["configured"] else "present but defines no resource (default stub)",
                      "configured": bool(f["configured"])})
    if any(i["configured"] for i in items):
        concl = "configured"
    elif any(i["source"] in ("deployment.xml", "managedhost", "qradar-ha.log", "DRBD / HA files") for i in items):
        concl = "not_configured"
    else:
        concl = "unknown"
    return {"evidence": items, "pairs": pairs, "conclusion": concl, "unresolved_pairs": unresolved_pairs}
