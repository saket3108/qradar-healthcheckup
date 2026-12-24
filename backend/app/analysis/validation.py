"""Data Confidence Engine for the Overview tab.

Every Overview field is carried as ``{value, display, source, record, confidence, status, reason}``.  A field is *validated* only when
its source file/record was found, parsed, and its value passed the field's own checks.  Anything else is shown as
"Unable To Validate" (or "Not Available In Bundle" / "Usage Data Not Available" where the data simply is not in the bundle) - never
as a guessed value, a dash or a zero.  Exports and the health score read only the validated values from here.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.analysis import hwinfo
from app.analysis import hypervisor as hv
from app.parsers import envinfo

log = logging.getLogger(__name__)

VALIDATED, UNVALIDATED, UNAVAILABLE = "validated", "unvalidated", "unavailable"
UNABLE = "Unable To Validate"
NOT_IN_BUNDLE = "Not Available In Bundle"
USAGE_NA = "Usage Data Not Available"
MIN_CONFIDENCE = 0.7

_VER_OK = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")


def _norm(s: Any) -> str:
    return str(s or "").strip().lower()


EVIDENCE_STATES = ("Validated", "Conflicting Evidence", "Not Available", "Insufficient Evidence")
NOT_DETERMINED = "Not Available"
# Revision of the stored environment block. Raise it when the extraction changes: assessments stored under an older revision are re-processed from their stored package at start-up.
ENV_REV = 3


def field(key: str, label: str, value: Any = None, *, source: str | None = None, record: str | None = None, confidence: float = 0.0,
          status: str | None = None, reason: str | None = None, missing_text: str = UNABLE, detail: dict[str, Any] | None = None,
          state: str | None = None) -> dict[str, Any]:
    """Build one field.  ``status`` defaults to validated when a value exists with confidence >= MIN_CONFIDENCE, else unvalidated.
    ``state`` is the field-level evidence state shown to the user (Validated / Conflicting Evidence / Not Available / Insufficient Evidence)."""
    if status is None:
        status = VALIDATED if value not in (None, "") and confidence >= MIN_CONFIDENCE else UNVALIDATED
    ok = status == VALIDATED
    return {"key": key, "label": label, "value": value if ok else None, "display": str(value) if ok else missing_text,
            "source": source, "record": record, "confidence": round(confidence, 2) if ok else round(min(confidence, 0.69), 2),
            "status": status, "reason": None if ok else (reason or "no validated source"), "detail": detail or {},
            "state": "Validated" if ok else (state or ("Not Available" if status == UNAVAILABLE else "Insufficient Evidence"))}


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
    if not entries:
        return []
    keys = [k for k in (_norm((console or {}).get("hostname")), _norm((console or {}).get("ip"))) if k]
    root = [e for e in entries if not e.get("prefix")]
    named = [e for e in entries if e.get("prefix") and any(k in _norm(e["prefix"]) for k in keys)]
    return root + named


def _all_entries(evidence: dict[str, Any], key: str, console: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return console-near entries first, followed by any remaining entries without duplication."""
    entries = evidence.get(key) or []
    near = _near(entries, console)
    seen = {id(e) for e in near}
    rest = [e for e in entries if id(e) not in seen]
    return near + rest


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
                 lic_records: list[dict[str, Any]], hw: dict[str, Any], info: dict[str, Any] | None = None) -> dict[str, Any]:
    """``info`` is the Console's own ``log_qradar_info`` record (``hwinfo.host_record``): its MYVER ``Install type is '...'`` line is explicit evidence."""
    cid = _norm((console or {}).get("id"))
    ev: list[tuple[str, str, str]] = []                 # (kind, source, record)
    info = info or {}
    clash = (info.get("identity_conflicts") or {}).get("install_type")
    if clash:                                            # two files of the Console disagree: keep both, pick neither
        listed = "; ".join(f"'{c['value']}' in {c['source']} (collected {c.get('collected') or 'date unknown'})" for c in clash)
        return field("install_type", "Installation Type", None, source=clash[0]["source"], record=clash[0]["record"], state="Conflicting Evidence",
                     missing_text="Conflicting Evidence", reason=f"The Console's log_qradar_info files disagree: {listed}.",
                     detail={"section": clash[0]["section"], "conflicts": clash})
    mv = (info.get("identity") or {}).get("install_type")
    if mv:
        ev.append((mv["value"].strip().lower(), mv["source"], mv["record"]))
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
        return field("install_type", "Installation Type", None, missing_text=NOT_DETERMINED,
                     reason="No 'Install type' line in a log_qradar_info MYVER section, and no applianceType, licence identity or SMBIOS manufacturer, identifies the install type in the bundle.")
    if "software" in kinds and kinds - {"software"}:
        other = sorted(kinds - {"software"})
        return field("install_type", "Installation Type", None, source="deployment/licence vs hardware", confidence=0.5, state="Conflicting Evidence",
                     missing_text="Conflicting Evidence", reason=f"Sources disagree: software install indicators and {', '.join(other)} evidence were both found.",
                     detail={"evidence": [{"kind": k, "source": s, "record": r} for k, s, r in ev]})
    kind = "software" if "software" in kinds else "hardware" if "hardware" in kinds else sorted(kinds)[0]
    n_src = len({s for _, s, _ in ev})
    # An explicit 'appliance' install is not by itself physical or virtual: only SMBIOS / PCI evidence says which.
    label = ("Software Install" if kind == "software" else "Hardware Appliance" if kind == "hardware" else
             "Virtual Appliance" if kind == "appliance" and hw.get("virtual") else "Appliance" if kind == "appliance" else kind.title())
    return field("install_type", "Installation Type", label, source=" + ".join(sorted({s for _, s, _ in ev})), record=ev[0][2],
                 confidence=0.95 if n_src >= 2 else 0.85,
                 detail={"section": mv["section"] if mv and ev[0][1] == mv["source"] else None, "host": (console or {}).get("hostname"),
                         "raw_value": mv["value"] if mv and ev[0][1] == mv["source"] else None,
                         "evidence": [{"kind": k, "source": s, "record": r} for k, s, r in ev]})


def _hw_field(disc: dict[str, Any], key: str, label: str, state: str, src: dict[str, Any]) -> dict[str, Any]:
    s = disc["hardware"]
    have = [h for h in disc["hosts"] if h.get(key)]
    return field(key, label, s[key], source=src.get("source"), record=src.get("record"), confidence=0.95 if state != "missing" else 0.0,
                 missing_text=hwinfo.NOT_AVAILABLE, reason="not found in log_qradar_info*.txt in the bundle", state="Not Available",
                 detail={"section": src.get("section"), "validation": "Validated" if state != "missing" else "Not found", "state": state,
                         "hosts_total": s["hosts_total"], "hosts_reported": len(have),
                         "per_host": [{"hostname": h.get("hostname"), "ip": h.get("ip"), "role": h.get("role"), "value": h.get(key),
                                       **(h.get("hw_sources") or {}).get(key, {})} for h in disc["hosts"]]})


def hardware_fields(disc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Overview ``virtualization_technology`` (CPU capability, never a hypervisor) and ``hardware_class`` fields."""
    s = disc["hardware"]
    return (_hw_field(disc, "virtualization_technology", "Virtualization Technology", s["vt_state"], s["vt_source"]),
            _hw_field(disc, "hardware_class", "Hardware Type", s["hc_state"], s["hc_source"]))


def host_identity_fields(disc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``cpu_architecture`` (LSCPU ``Architecture``) and ``appliance_model`` (MYVER ``Appliance is``): neither says whether the host is physical or virtual."""
    s = disc["hardware"]
    return (_hw_field(disc, "cpu_architecture", "CPU Architecture", s["ca_state"], s["ca_source"]),
            _hw_field(disc, "appliance_model", "Appliance Model", s["am_state"], s["am_source"]))


def virtualization_fields(disc: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The Overview ``platform`` and ``hypervisor`` fields, aggregated from the per-host discovery records.
    Platform is the kind of system (Virtual Machine / Physical Appliance); the hypervisor is only named when the evidence names it."""
    s, hosts = disc["summary"], disc["hosts"]
    known = [h for h in hosts if h["platform"] != hv.UNKNOWN]
    conf = {hv.CONFIRMED: 0.95, hv.INFERRED: 0.85}
    pconf = min((conf.get(h["validation"], 0.8) if h["platform"] == hv.VM else 0.9) for h in known) if known else 0.0
    detail = {"validation": s["validation"], "mixed": s["mixed"], "hosts_total": s["hosts_total"], "hosts_determined": s["hosts_determined"]}
    clash = bool(s["conflicts"]) and not known
    state = "Conflicting Evidence" if clash else "Insufficient Evidence"
    plat = field("platform", "Platform", s["platform"] if known else None, source=s["source"], record=s["record"], confidence=pconf, state=state,
                 missing_text="Conflicting Evidence" if clash else "Not Available",
                 detail={**detail, "conflicts": s["conflicts"], "per_host_reasons": s["reason"]},
                 reason="Conflicting platform evidence was found; none was selected." if clash else
                 "No SMBIOS, systemd-detect-virt, virt-what, hostnamectl or dmesg output was collected; the appliance type, hardware class and CPU flags "
                 "do not show whether the host is physical, virtual or cloud.")
    named = [h for h in hosts if h["hypervisor"] != hv.UNKNOWN]
    hconf = min(conf.get(h["validation"], 0.9) if h["hypervisor"] != hv.NOT_APPLICABLE else 0.9 for h in named) if named else 0.0
    hclash = bool(s["conflicts"]) and not named
    hyp = field("hypervisor", "Hypervisor", s["hypervisor"] if named else None, source=s["source"], record=s["record"], confidence=hconf, missing_text=NOT_DETERMINED,
                state="Conflicting Evidence" if hclash else "Insufficient Evidence",
                reason=(s["reason"] if (s["conflicts"] or known) else None) or "No explicit hypervisor identification (SMBIOS manufacturer / product, systemd-detect-virt, virt-what, "
                "dmesg or an lscpu 'Hypervisor vendor' line) was found in the collected files. VT-x or a missing 'hypervisor' CPU flag does not name a hypervisor.",
                detail={**detail, "conflicts": s["conflicts"], "per_host_reasons": s["reason"]})
    return plat, hyp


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

    # ------------------------------------------------------------------ QRadar Version & Fix Pack (Strict Priority Order)
    # Search for Priority 1 (Authoritative): "Release name is '<version> <fixpack>'"
    all_myver = _all_entries(evidence, "myver", console)
    all_vf = _all_entries(evidence, "versionfile", console)
    all_updates = _all_entries(evidence, "updates_log", console)
    all_inst = _all_entries(evidence, "install", console)
    all_rpms = _all_entries(evidence, "rpms", console)
    all_nva = _all_entries(evidence, "nva", console)
    all_hotfix = _all_entries(evidence, "hotfix", console)

    p1_cand = None
    # 1. First look for explicit FP / UP statement in Priority 1 Release Name evidence
    for e in all_myver + all_vf + all_updates + all_inst + all_nva:
        parsed = e.get("parsed") or {}
        fp_dict = parsed.get("fix_pack") if isinstance(parsed.get("fix_pack"), dict) else {}
        fp_val = parsed.get("fix_pack") or fp_dict.get("value")
        if isinstance(fp_val, dict):
            fp_val = fp_val.get("value")
        if (
            ((parsed.get("priority") == 1 or fp_dict.get("priority") == 1) and fp_val and fp_val != "GA")
            or (parsed.get("release_name") and fp_val and fp_val != "GA")
        ):
            rel_name = parsed.get("release_name") or fp_dict.get("release_name")
            ver_val = parsed.get("version") or fp_dict.get("version")
            build_val = parsed.get("build") or fp_dict.get("build")
            line_val = parsed.get("line") or fp_dict.get("line") or f"Release name is '{rel_name}'"

            p1_cand = {
                "priority": 1,
                "method": "Release Name (Authoritative)",
                "value": fp_val,
                "version": ver_val,
                "source": "Release Name",
                "record": line_val,
                "confidence": 1.0,
                "build": build_val,
                "path": e.get("path"),
            }
            break

    # 2. If no explicit FP1/UP candidate, check for GA Priority 1 candidate
    if not p1_cand:
        for e in all_myver + all_vf + all_updates + all_inst + all_nva:
            parsed = e.get("parsed") or {}
            fp_dict = parsed.get("fix_pack") if isinstance(parsed.get("fix_pack"), dict) else {}
            fp_val = parsed.get("fix_pack") or fp_dict.get("value")
            if isinstance(fp_val, dict):
                fp_val = fp_val.get("value")
            if (parsed.get("priority") == 1 or fp_dict.get("priority") == 1 or parsed.get("release_name")) and fp_val:
                rel_name = parsed.get("release_name") or fp_dict.get("release_name")
                ver_val = parsed.get("version") or fp_dict.get("version")
                build_val = parsed.get("build") or fp_dict.get("build")
                line_val = parsed.get("line") or fp_dict.get("line") or f"Release name is '{rel_name}'"

                p1_cand = {
                    "priority": 1,
                    "method": "Release Name (Authoritative)",
                    "value": fp_val,
                    "version": ver_val,
                    "source": "Release Name",
                    "record": line_val,
                    "confidence": 1.0,
                    "build": build_val,
                    "path": e.get("path"),
                }
                break

    # Check for external version metadata across all evidence (e.g. "External version is '7.6.0.0'" -> 7.6.0)
    ext_ver = None
    ext_src = None
    ext_rec = None
    for e in all_myver + all_vf + all_inst:
        parsed = e.get("parsed") or {}
        if parsed.get("external_version"):
            ext_ver = parsed["external_version"]
            ext_src = e.get("path")
            ext_rec = f"External version is '{ext_ver}'"
            break

    # Resolve QRadar Version (normalized 3-digit: e.g. 7.6.0)
    v = ver.get("value")
    cands = ver.get("candidates") or []
    n_src = len({c["source"] for c in cands if c["version"] == v})
    if p1_cand and p1_cand.get("version"):
        norm_ver = re.sub(r"^(7\.\d+\.\d+)(?:\.0)?$", r"\1", str(p1_cand["version"]))
        F["version"] = field("version", "QRadar Version", norm_ver, source="Release Name",
                             record=p1_cand.get("record"),
                             confidence=1.0)
    elif ext_ver:
        norm_ext = re.sub(r"^(7\.\d+\.\d+)(?:\.0)?$", r"\1", str(ext_ver))
        F["version"] = field("version", "QRadar Version", norm_ext, source=ext_src or "External Version",
                             record=ext_rec,
                             confidence=0.98)
    elif v and _VER_OK.match(str(v)) and ver.get("consistent") is not False:
        norm_v = re.sub(r"^(7\.\d+\.\d+)(?:\.0)?$", r"\1", str(v))
        F["version"] = field("version", "QRadar Version", norm_v, source=ver.get("source"), record=f"{n_src} source(s) agree" if n_src else None,
                             confidence=0.95 if n_src >= 2 else 0.8)
    else:
        F["version"] = field("version", "QRadar Version", None, source=ver.get("source"), confidence=0.5,
                             reason="sources report different versions" if ver.get("consistent") is False else "no structured version source in the bundle")

    # Resolve Build
    build, bpath = None, None
    if p1_cand and p1_cand.get("build"):
        build, bpath = p1_cand["build"], p1_cand.get("path")
    if not build:
        for e in all_myver:
            if e.get("parsed", {}).get("build"):
                build, bpath = e["parsed"]["build"], e["path"]
                break
    if not build:
        build, bpath = _first(evidence.get("nva") or [], console, "build")
    iso, _ = _first(evidence.get("install") or [], console, "iso")
    internal, _ = _first(evidence.get("nva") or [], console, "internal_build")
    if build:
        agree = iso == build or internal == build
        F["build"] = field("build", "Build", build, source=bpath + (" + install.log" if iso == build else ""), record="BUILD_VERSION" if bpath and "nva" in bpath else "Build statement",
                           confidence=0.95 if agree else 0.8,
                           detail={"note": "Build/ISO number of the QRadar platform install; it is a different number from the product version"})
    else:
        build, bpath = _first(evidence.get("versionfile") or [], console, "build")
        F["build"] = (field("build", "Build", build, source=bpath, record="Build <n> statement", confidence=0.8) if build else
                      field("build", "Build", None, reason="no BUILD_VERSION (nva.conf) or 'Build <n>' statement was found in the bundle"))

    # ------------------------------------------------------------------ Fix pack (Strict Source Hierarchy)
    candidates: list[dict[str, Any]] = []

    # SOURCE PRIORITY #1: Release Name (e.g. "Release name is '7.6.0 FP1'")
    # If this exists: STOP. Do not override. Do not transform. Do not map. Use directly.
    if p1_cand and p1_cand.get("value"):
        candidates.append(p1_cand)
    else:
        # SOURCE PRIORITY #2: Patch Information ("with patch 7.6.0 FP1 applied")
        for e in all_myver + all_vf + all_updates + all_inst:
            parsed = e.get("parsed") or {}
            parsed_fp = parsed.get("fix_pack")
            val = parsed_fp.get("value") if isinstance(parsed_fp, dict) else (parsed_fp if isinstance(parsed_fp, str) else None)
            line = (parsed_fp.get("line") if isinstance(parsed_fp, dict) else parsed.get("line")) or ""
            if (parsed.get("priority") == 2 or (isinstance(parsed_fp, dict) and parsed_fp.get("priority") == 2) or ("with patch" in line.lower())) and val:
                candidates.append({
                    "priority": 2,
                    "method": "Patch Information",
                    "value": val,
                    "source": e["path"],
                    "record": line or f"with patch {val} applied",
                    "confidence": 0.98,
                })
                break

        # SOURCE PRIORITY #3: Explicit Patch Metadata ("Patch '2026.4.0.20260710212409'")
        if not candidates:
            for e in all_myver + all_vf + all_updates:
                parsed = e.get("parsed") or {}
                parsed_fp = parsed.get("fix_pack")
                val = parsed_fp.get("value") if isinstance(parsed_fp, dict) else (parsed_fp if isinstance(parsed_fp, str) else None)
                line = (parsed_fp.get("line") if isinstance(parsed_fp, dict) else parsed.get("line")) or ""
                if (parsed.get("priority") == 3 or (isinstance(parsed_fp, dict) and parsed_fp.get("priority") == 3) or ("patch '" in line.lower())) and val:
                    candidates.append({
                        "priority": 3,
                        "method": "Patch Metadata",
                        "value": val,
                        "source": e["path"],
                        "record": line or str(val),
                        "confidence": 0.95,
                    })
                    break

        # SOURCE PRIORITY #4: Upgrade History & Version Files & RPMs
        if not candidates:
            for kind, cat_entries in (
                ("hotfix", all_hotfix),
                ("versionfile", all_vf),
                ("updates_log", all_updates),
                ("nva", all_nva),
                ("install", all_inst),
            ):
                for e in cat_entries:
                    parsed = e.get("parsed") or {}
                    parsed_fp = parsed.get("fix_pack")
                    if parsed_fp and ((isinstance(parsed_fp, dict) and parsed_fp.get("value")) or isinstance(parsed_fp, str)):
                        val = parsed_fp["value"] if isinstance(parsed_fp, dict) else parsed_fp
                        line = (parsed_fp.get("line") if isinstance(parsed_fp, dict) else parsed.get("line")) or ""
                        candidates.append({
                            "priority": 4,
                            "method": "Upgrade History" if kind in ("hotfix", "updates_log") else ("Version File" if kind == "versionfile" else "Installer Metadata"),
                            "value": val,
                            "source": e["path"],
                            "record": line or str(val),
                            "confidence": 0.95 if kind != "install" else 0.90,
                        })
                        break
                if candidates:
                    break

            if not candidates:
                for e in all_rpms:
                    parsed_rpm = e.get("parsed", {}).get("fix_pack")
                    if parsed_rpm and parsed_rpm.get("value"):
                        candidates.append({
                            "priority": 4,
                            "method": "RPM Metadata",
                            "value": parsed_rpm["value"],
                            "source": e["path"],
                            "record": parsed_rpm.get("line") or parsed_rpm.get("package"),
                            "confidence": 0.90,
                        })
                        break

        # SOURCE PRIORITY #5: Build Correlation (Use ONLY if everything else fails; NEVER infer 7.6.0.0 = GA)
        if not candidates:
            corr = envinfo.correlate_build_and_version(F["version"].get("value") or v, build)
            if corr and corr.get("value"):
                candidates.append({
                    "priority": 5,
                    "method": "Build Correlation",
                    "value": corr["value"],
                    "source": bpath or ver.get("source") or "Build & Version correlation",
                    "record": corr.get("basis"),
                    "confidence": corr.get("confidence", 0.80),
                })

    candidates.sort(key=lambda c: c["priority"])

    if candidates:
        chosen = candidates[0]
        diag = {
            "version_source": F["version"].get("source") or "External Version",
            "version_value": F["version"].get("value") or v,
            "fix_pack_source": chosen.get("method") or chosen.get("source"),
            "fix_pack_value": chosen["value"],
            "confidence": f"{int(chosen['confidence'] * 100)}%",
        }
        # Normalize fix pack value to clean token (e.g. FP1, UP8, GA) for field display
        clean_fp = envinfo.extract_clean_fixpack(str(chosen["value"]), F["version"].get("value") or v) or chosen["value"]
        F["fix_pack"] = field("fix_pack", "Fix Pack", clean_fp, source=chosen["source"], record=chosen["record"],
                              confidence=chosen["confidence"], detail={"diagnostics": diag})
    else:
        hot = next(iter(all_hotfix), None)
        if hot and hot["parsed"].get("none"):
            F["fix_pack"] = field("fix_pack", "Fix Pack", None, source=hot["path"], confidence=0.6,
                                  reason="hotfix_patcher.log reports 'No hotfix history available'; no fix pack or version metadata found")
        else:
            F["fix_pack"] = field("fix_pack", "Fix Pack", None, reason="no hotfix history, RPM metadata, or fix pack statement was found in the bundle")

    os_v, os_src = _first(all_nva, console, "os")
    if not os_v:
        os_v, os_src = _first(evidence.get("os_release") or [], console, "pretty")
    F["os"] = field("os", "Operating System", os_v, source=os_src, confidence=0.9, reason="OS release text not found (nva.conf / os-release)")

    # install type / platform
    hw = pick_hardware(evidence, console)
    disc = hwinfo.attach(hv.discover(topo, evidence, dfiles, hosts["console_id"]), evidence)
    console_info = next((h for h in disc["hosts"] if h.get("host_id") == hosts["console_id"]), None) if hosts["console_id"] else None
    F["install_type"] = install_type(console, dep, dfiles, lic.get("licenses") or [], hw, console_info)
    F["platform"], F["hypervisor"] = virtualization_fields(disc)
    F["virtualization_technology"], F["hardware_class"] = hardware_fields(disc)
    F["cpu_architecture"], F["appliance_model"] = host_identity_fields(disc)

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
        val = m.get("licensed")        # the entitlement only - an allocation is never shown as the licence
        F[f"{k}_license"] = field(f"{k}_license", label, f"{val:,.0f} {unit}" if val else None, source="license_key records" if ids else "licensing data",
                                  record=f"licence id(s) {', '.join(map(str, ids))}" if ids else None, confidence=0.9 if deployed else 0.6 if val else 0.0,
                                  detail={"number": val}, reason="no deployed, unexpired licence record supports a licensed value" if val else "no licensed value found")
        u = m.get("usage") or {}
        cur = m.get("current")
        status = VALIDATED if u.get("status") == "validated" else UNAVAILABLE if cur is None or u.get("status") == "not_available" else UNVALIDATED
        pct = m.get("consumption_pct")
        cap_v = m.get("capacity") or val
        text = (f"{'<0.01' if pct < 0.01 else f'{pct:.2f}'}% ({cur:,.2f} / {cap_v:,.0f} {unit}{' allocated' if m.get('allocated') else ''})") if status == VALIDATED else None
        F[f"{k}_usage"] = field(f"{k}_usage", f"{unit} Usage", text, source=u.get("source"), record=u.get("basis"), confidence=0.85 if status == VALIDATED else 0.0,
                                status=status, missing_text=USAGE_NA, reason=u.get("reason") or "no usage data", detail={"scope": u.get("scope")})

    audit_keys = ["version", "console_count", "managed_hosts", "eps_license", "fpm_license", "install_type", "platform"]
    audit = [{"key": k, "label": F[k]["label"], "ok": F[k]["status"] == VALIDATED, "display": F[k]["display"], "confidence": F[k]["confidence"],
              "source": F[k]["source"], "reason": F[k]["reason"]} for k in audit_keys]
    return {"rev": ENV_REV, "fields": F, "hosts": hosts, "virtualization": disc, "audit": audit, "all_validated": all(a["ok"] for a in audit),
            "rule": "A value is shown only when its source was found, parsed and validated; otherwise 'Unable To Validate' (or 'Usage Data Not Available')."}


def environment_view(fields: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Flat validated values for the ``environment`` block: None unless the field passed validation."""
    def g(k: str) -> Any:
        return fields.get(k, {}).get("value")
    return {"version": g("version"), "fix_pack": g("fix_pack"), "build": g("build"), "os": g("os"), "install_type": g("install_type"),
            "platform": g("platform"), "hypervisor": g("hypervisor"), "virtualization_technology": g("virtualization_technology"),
            "hardware_class": g("hardware_class"), "cpu_architecture": g("cpu_architecture"), "appliance_model": g("appliance_model"), "deployment_type": g("deployment_type"), "console_count": g("console_count"),
            "managed_hosts": g("managed_hosts"), "app_hosts": g("app_hosts"), "detected_hosts": g("detected_hosts")}
