"""Data Confidence Engine for the Overview tab.

Every Overview field is carried as ``{value, display, source, record, confidence, status, reason}``.  A field is *validated* only when
its source file/record was found, parsed, and its value passed the field's own checks.  Anything else is shown as
"Unable To Validate" (or "Not Available In Bundle" / "Usage Data Not Available" where the data simply is not in the bundle) - never
as a guessed value, a dash or a zero.  Exports and the health score read only the validated values from here.
"""
from __future__ import annotations

import re
from typing import Any

VALIDATED, UNVALIDATED, UNAVAILABLE = "validated", "unvalidated", "unavailable"
UNABLE = "Unable To Validate"
NOT_IN_BUNDLE = "Not Available In Bundle"
USAGE_NA = "Usage Data Not Available"
MIN_CONFIDENCE = 0.7

_VER_OK = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")


def _norm(s: Any) -> str:
    return str(s or "").strip().lower()


def field(key: str, label: str, value: Any = None, *, source: str | None = None, record: str | None = None, confidence: float = 0.0,
          status: str | None = None, reason: str | None = None, missing_text: str = UNABLE, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build one field.  ``status`` defaults to validated when a value exists with confidence >= MIN_CONFIDENCE, else unvalidated."""
    if status is None:
        status = VALIDATED if value not in (None, "") and confidence >= MIN_CONFIDENCE else UNVALIDATED
    ok = status == VALIDATED
    return {"key": key, "label": label, "value": value if ok else None, "display": str(value) if ok else missing_text,
            "source": source, "record": record, "confidence": round(confidence, 2) if ok else round(min(confidence, 0.69), 2),
            "status": status, "reason": None if ok else (reason or "no validated source"), "detail": detail or {}}


# ------------------------------------------------------------------ hosts
def validate_hosts(topo: dict[str, Any], dep: dict[str, Any] | None, mh_rows: list[dict[str, Any]], dfiles: dict[str, Any] | None) -> dict[str, Any]:
    """Count Console / App Host / managed hosts from the resolved topology and cross-check the raw sources.
    Duplicate entries (same id, IP or hostname) are merged before counting and reported as corrections."""
    nodes = topo.get("nodes") or []
    unique: list[dict[str, Any]] = []
    corrections: list[str] = []

    def keys_of(n: dict[str, Any]) -> set[tuple[str, str]]:
        return {k for k in (("id", _norm(n.get("id"))), ("ip", _norm(n.get("ip"))), ("host", _norm(n.get("hostname")))) if k[1]}

    for n in nodes:
        twin = next((u for u in unique if keys_of(n) & keys_of(u)), None)
        if twin is None:
            unique.append(n)
            continue
        corrections.append(f"Duplicate host entry '{n.get('hostname') or n.get('id')}' merged with '{twin.get('hostname') or twin.get('id')}' "
                           "(same id/IP/hostname); counted once")
        if n.get("role") == "Console" and twin.get("role") != "Console":
            unique[unique.index(twin)] = n
    consoles = [n for n in unique if n.get("role") == "Console"]
    app_hosts = [n for n in unique if n.get("role") == "App Host"]
    detected = len(unique)

    alias = topo.get("alias") or {}

    def ids(refs: list[Any]) -> set[str]:
        return {alias.get(_norm(r), _norm(r)) for r in refs if r}

    sources: list[dict[str, Any]] = []
    dep_hosts = (dep or {}).get("hosts") or []
    if dep_hosts:
        sources.append({"source": "deployment.xml", "hosts": len(dep_hosts), "consoles": sorted(ids([h.get("id") for h in dep_hosts if h.get("console") is True]))})
    live = [r for r in mh_rows if not re.search(r"deleted|removed", str(r.get("status") or ""), re.I)]
    if live:
        sources.append({"source": "managedhost table", "hosts": len(live), "consoles": sorted(ids([r.get("id") for r in live if r.get("isconsole")]))})
    caps = (dfiles or {}).get("capabilities") or []
    if caps:
        sources.append({"source": "hostcapabilities.xml", "hosts": len({c.get("ip") or c.get("file") for c in caps}),
                        "consoles": sorted(ids([c.get("ip") for c in caps if c.get("console")])), "partial": True})

    reasons: list[str] = []
    result = "PASS"
    cid = _norm(consoles[0].get("id")) if len(consoles) == 1 else None
    if len(consoles) != 1:
        result = "FAIL"
        reasons.append(f"{len(consoles)} Console hosts identified; a QRadar deployment has exactly one Console" if consoles else
                       "No Console host could be identified from the deployment, managedhost or capability sources")
    else:
        for s in sources:
            if s["consoles"] and set(s["consoles"]) != {cid}:
                result = "WARN"
                reasons.append(f"{s['source']} flags a different Console than the resolved one ({', '.join(s['consoles'])})")
            if not s.get("partial") and s["hosts"] != detected:
                result = "WARN"
                reasons.append(f"{s['source']} lists {s['hosts']} host(s) but {detected} were resolved")
    agreeing = [s for s in sources if cid and s["consoles"] and set(s["consoles"]) == {cid}]
    conf = 0.0 if result == "FAIL" else (0.95 if len(agreeing) >= 2 else 0.85 if agreeing else 0.75)
    if result == "WARN":
        conf = min(conf, 0.75)
    c = consoles[0] if len(consoles) == 1 else None
    return {"detected": detected, "console": len(consoles), "app_hosts": len(app_hosts), "managed": (detected - 1) if c else None,
            "result": result, "reasons": reasons, "corrections": corrections, "sources": sources, "confidence": round(conf, 2),
            "console_hostname": c.get("hostname") if c else None, "console_ip": c.get("ip") if c else None, "console_id": c.get("id") if c else None,
            "excluded": [x.get("hostname") or f"id {x.get('id')}" for x in topo.get("excluded") or []]}


# ------------------------------------------------------------------ evidence selection
def _near(entries: list[dict[str, Any]], console: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Evidence files that belong to the Console's tree (the bundle root, or a folder named for the Console)."""
    keys = [k for k in (_norm((console or {}).get("hostname")), _norm((console or {}).get("ip"))) if k]
    root = [e for e in entries if not e.get("prefix")]
    named = [e for e in entries if e.get("prefix") and any(k in _norm(e["prefix"]) for k in keys)]
    return root + named


def pick_hardware(evidence: dict[str, Any], console: dict[str, Any] | None) -> dict[str, Any]:
    """Precise SMBIOS output wins over the setup-time PCI device list."""
    for e in _near(evidence.get("dmidecode") or [], console):
        if e["parsed"].get("virtual") or e["parsed"].get("physical_vendor"):
            return {**e["parsed"], "source": e["path"], "confidence": 0.95}
    for e in _near(evidence.get("pci") or [], console):
        if e["parsed"].get("virtual"):
            return {**e["parsed"], "source": e["path"], "confidence": 0.75 if e["parsed"].get("virtio") else 0.9}
    return {"virtual": False, "hypervisor": None, "physical_vendor": None, "evidence": [], "source": None}


def install_type(console: dict[str, Any] | None, dep: dict[str, Any] | None, dfiles: dict[str, Any] | None,
                 lic_records: list[dict[str, Any]], hw: dict[str, Any]) -> dict[str, Any]:
    cid = _norm((console or {}).get("id"))
    ev: list[tuple[str, str, str]] = []                 # (kind, source, record)
    for h in (dep or {}).get("hosts") or []:
        if _norm(h.get("id")) == cid and _norm(h.get("appliance_code")) == "software":
            ev.append(("software", "deployment.xml", f"managedHost id={h.get('id')} applianceType=software"))
    for cf in (dfiles or {}).get("capabilities") or []:
        if cf.get("console") and _norm(cf.get("appliance_type")) == "software":
            ev.append(("software", "hostcapabilities.xml", f"{cf.get('file')} applianceType=software"))
    for r in lic_records:
        if r.get("current") and re.search(r"software\s+install", str(r.get("identity") or ""), re.I) and (_norm(r.get("managed_host_id")) == cid or not r.get("managed_host_id")):
            ev.append(("software", "license_key", f"id {r.get('id')}: {r.get('identity')}"))
            break
    if hw.get("physical_vendor"):
        ev.append(("hardware", "hardware text", f"SMBIOS manufacturer {hw['physical_vendor']}"))
    # A software install on a virtual machine is normal: it is reported as Software Install and the VM shows as the Platform.
    kinds = {k for k, _, _ in ev}
    if not kinds:
        if hw.get("virtual"):
            return field("install_type", "Installation Type", "Virtual Appliance", source=hw["source"], record="; ".join(hw.get("evidence") or [])[:160],
                         confidence=min(hw.get("confidence", 0.75), 0.8))
        return field("install_type", "Installation Type", None, reason="no applianceType, licence identity or hardware evidence identifies the install type in the bundle")
    if "software" in kinds and "hardware" in kinds:
        return field("install_type", "Installation Type", None, source="deployment/licence vs hardware", confidence=0.5,
                     reason="sources disagree: software install indicators and a physical hardware vendor were both found")
    kind = "software" if "software" in kinds else "hardware"
    hits = [e for e in ev if e[0] == kind]
    n_src = len({s for _, s, _ in hits})
    label = "Software Install" if kind == "software" else "Hardware Appliance"
    return field("install_type", "Installation Type", label, source=" + ".join(sorted({s for _, s, _ in hits})), record=hits[0][2], confidence=0.95 if n_src >= 2 else 0.85)


def platform(dfiles: dict[str, Any] | None, hw: dict[str, Any]) -> dict[str, Any]:
    serial_vm = next((cf for cf in (dfiles or {}).get("capabilities") or [] if cf.get("console") and str(cf.get("serial") or "").upper().startswith("VM-")), None)
    if hw.get("hypervisor") and hw.get("virtual"):
        conf = min(0.98, hw.get("confidence", 0.75) + (0.05 if serial_vm else 0.0))
        return field("platform", "Platform", hw["hypervisor"], source=hw["source"] + (" + hostcapabilities.xml" if serial_vm else ""),
                     record="; ".join(hw.get("evidence") or [])[:200], confidence=conf, detail={"hypervisor": hw["hypervisor"], "inferred": bool(hw.get("virtio"))})
    if hw.get("physical_vendor"):
        return field("platform", "Platform", "Bare Metal", source=hw["source"], record="; ".join(hw.get("evidence") or [])[:200], confidence=0.9,
                     detail={"vendor": hw["physical_vendor"]})
    if serial_vm:
        return field("platform", "Platform", "Virtual machine (hypervisor not identified)", source="hostcapabilities.xml",
                     record="hardwareSerial has the 'VM-' prefix used for virtual machines", confidence=0.7)
    return field("platform", "Platform", None, reason="no SMBIOS, PCI device list or hardware serial identifies the platform in the bundle")


def _first(entries: list[dict[str, Any]], console: dict[str, Any] | None, key: str) -> tuple[Any, str | None]:
    for e in _near(entries, console):
        v = e["parsed"].get(key)
        if v:
            return v, e["path"]
    return None, None


# ------------------------------------------------------------------ the full overview audit
def build_overview_validation(*, topo: dict[str, Any], dep: dict[str, Any] | None, mh_rows: list[dict[str, Any]], ver: dict[str, Any],
                              evidence: dict[str, Any], dfiles: dict[str, Any] | None, lic: dict[str, Any]) -> dict[str, Any]:
    hosts = validate_hosts(topo, dep, mh_rows, dfiles)
    console = next((n for n in topo.get("nodes") or [] if n.get("id") == hosts["console_id"]), None) if hosts["console_id"] else None
    F: dict[str, dict[str, Any]] = {}

    # QRadar version
    v = ver.get("value")
    cands = ver.get("candidates") or []
    n_src = len({c["source"] for c in cands if c["version"] == v})
    if v and _VER_OK.match(str(v)) and ver.get("consistent") is not False:
        F["version"] = field("version", "QRadar Version", v, source=ver.get("source"), record=f"{n_src} source(s) agree" if n_src else None,
                             confidence=0.95 if n_src >= 2 else 0.8)
    else:
        F["version"] = field("version", "QRadar Version", None, source=ver.get("source"), confidence=0.5,
                             reason="sources report different versions" if ver.get("consistent") is False else "no structured version source in the bundle")

    # build / fix pack / OS
    nva = evidence.get("nva") or []
    build, bpath = _first(nva, console, "build")
    iso, _ = _first(evidence.get("install") or [], console, "iso")
    internal, _ = _first(nva, console, "internal_build")
    if build:
        agree = iso == build or internal == build
        F["build"] = field("build", "Build", build, source=bpath + (" + install.log" if iso == build else ""), record="BUILD_VERSION",
                           confidence=0.95 if agree else 0.8,
                           detail={"note": "Build/ISO number of the QRadar platform install; it is a different number from the product version"})
    else:
        build, bpath = _first(evidence.get("versionfile") or [], console, "build")
        F["build"] = (field("build", "Build", build, source=bpath, record="Build <n> statement", confidence=0.8) if build else
                      field("build", "Build", None, reason="no BUILD_VERSION (nva.conf) or 'Build <n>' statement was found in the bundle"))

    fp = fp_src = None
    for kind in ("hotfix", "nva", "install", "versionfile"):
        for e in _near(evidence.get(kind) or [], console):
            if e["parsed"].get("fix_pack"):
                fp, fp_src = e["parsed"]["fix_pack"], e["path"]
                break
        if fp:
            break
    hot = next(iter(_near(evidence.get("hotfix") or [], console)), None)
    if fp:
        F["fix_pack"] = field("fix_pack", "Fix Pack", fp["value"], source=fp_src, record=fp.get("line"), confidence=0.9)
    elif hot and hot["parsed"].get("none"):
        F["fix_pack"] = field("fix_pack", "Fix Pack", None, source=hot["path"], confidence=0.6,
                              reason="hotfix_patcher.log reports 'No hotfix history available'; no fix pack is recorded in the bundle")
    else:
        F["fix_pack"] = field("fix_pack", "Fix Pack", None, reason="no hotfix history or fix pack statement was found in the bundle")

    os_v, os_src = _first(nva, console, "os")
    if not os_v:
        os_v, os_src = _first(evidence.get("os_release") or [], console, "pretty")
    F["os"] = field("os", "Operating System", os_v, source=os_src, confidence=0.9, reason="OS release text not found (nva.conf / os-release)")

    # install type / platform
    hw = pick_hardware(evidence, console)
    F["install_type"] = install_type(console, dep, dfiles, lic.get("licenses") or [], hw)
    F["platform"] = platform(dfiles, hw)

    # hosts
    ok = hosts["result"] != "FAIL"
    conf = hosts["confidence"]
    src = " + ".join(s["source"] for s in hosts["sources"]) or "topology"
    why = "; ".join(hosts["reasons"]) or "host list not validated"
    F["console_count"] = field("console_count", "Console Count", hosts["console"] if ok else None, source=src, confidence=conf, reason=why,
                               detail={"hostname": hosts["console_hostname"], "ip": hosts["console_ip"]})
    F["detected_hosts"] = field("detected_hosts", "Detected Hosts", hosts["detected"] or None, source=src, confidence=conf if ok else 0.6, reason=why)
    F["managed_hosts"] = field("managed_hosts", "Managed Hosts", hosts["managed"] if ok else None, source=src, confidence=conf, reason=why)
    F["app_hosts"] = field("app_hosts", "App Hosts", hosts["app_hosts"] if ok else None, source=src, confidence=conf, reason=why)
    n = hosts["detected"]
    F["deployment_type"] = field("deployment_type", "Deployment Type", ("All-in-One" if n == 1 else "Distributed") if ok and n else None, source=src,
                                 confidence=conf, reason=why)

    # licence entitlement (decoded licence records only) and measured usage
    deployed = (lic.get("capacity_basis") or "").startswith("deployed licences")
    ids = lic.get("counted_ids") or []
    for k, label, unit in (("eps", "EPS License", "EPS"), ("fpm", "FPM License", "FPM")):
        m = lic.get(k) or {}
        val = m.get("licensed")
        F[f"{k}_license"] = field(f"{k}_license", label, f"{val:,.0f} {unit}" if val else None, source="license_key records" if ids else "licensing data",
                                  record=f"licence id(s) {', '.join(map(str, ids))}" if ids else None, confidence=0.9 if deployed else 0.6 if val else 0.0,
                                  detail={"number": val}, reason="no deployed, unexpired licence record supports a licensed value" if val else "no licensed value found")
        u = m.get("usage") or {}
        cur = m.get("current")
        status = VALIDATED if u.get("status") == "validated" else UNAVAILABLE if cur is None or u.get("status") == "not_available" else UNVALIDATED
        pct = m.get("consumption_pct")
        text = (f"{'<0.01' if pct < 0.01 else f'{pct:.2f}'}% ({cur:,.2f} / {val:,.0f} {unit})") if status == VALIDATED else None
        F[f"{k}_usage"] = field(f"{k}_usage", f"{unit} Usage", text, source=u.get("source"), record=u.get("basis"), confidence=0.85 if status == VALIDATED else 0.0,
                                status=status, missing_text=USAGE_NA, reason=u.get("reason") or "no usage data", detail={"scope": u.get("scope")})

    audit_keys = ["version", "console_count", "managed_hosts", "eps_license", "fpm_license", "install_type", "platform"]
    audit = [{"key": k, "label": F[k]["label"], "ok": F[k]["status"] == VALIDATED, "display": F[k]["display"], "confidence": F[k]["confidence"],
              "source": F[k]["source"], "reason": F[k]["reason"]} for k in audit_keys]
    return {"fields": F, "hosts": hosts, "audit": audit, "all_validated": all(a["ok"] for a in audit),
            "rule": "A value is shown only when its source was found, parsed and validated; otherwise 'Unable To Validate' (or 'Usage Data Not Available')."}


def environment_view(fields: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Flat validated values for the ``environment`` block: None unless the field passed validation."""
    def g(k: str) -> Any:
        return fields.get(k, {}).get("value")
    return {"version": g("version"), "fix_pack": g("fix_pack"), "build": g("build"), "os": g("os"), "install_type": g("install_type"),
            "platform": g("platform"), "deployment_type": g("deployment_type"), "console_count": g("console_count"),
            "managed_hosts": g("managed_hosts"), "app_hosts": g("app_hosts"), "detected_hosts": g("detected_hosts")}
