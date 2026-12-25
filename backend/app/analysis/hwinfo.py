"""CPU virtualization capability and QRadar hardware class, read from the get_logs ``log_qradar_info*.txt`` dump.

The file is one long text made of sections.  A heading is a line of dashes, the title, and another line of dashes.  Only the body of
the section that is asked for is read (up to the next heading), so a "Virtualization" word elsewhere in the file is never picked up.

* LSCPU            -> ``Virtualization:`` (CPU capability such as VT-x / AMD-V / SVM), plus CPU topology and the hypervisor lines of lscpu.
* HARDWARE CLASS   -> the QRadar hardware class code (for example ``xx29``), kept verbatim.

CPU virtualization technology is a CPU capability.  It is not a hypervisor and it is not proof that the host is a virtual machine.
"""
from __future__ import annotations

import re
from typing import Any

from app.analysis import hypervisor as hv
from app.parsers import envinfo
from app.parsers import system as sysp

NOT_AVAILABLE = "Not Available"

_DASH = re.compile(r"^\s*-{5,}\s*$")
_LSCPU = re.compile(r"^\s*lscpu\b", re.I)
_HWCLASS = re.compile(r"^\s*hardware\s+class\b", re.I)
_SYSINFO = re.compile(r"^\s*system\s+info\b", re.I)
_MYVER = re.compile(r"^\s*myver\b", re.I)
_HOSTCAPS = re.compile(r"^\s*host\s+capabilities\s*$", re.I)
_MYVER_KV = re.compile(r"^\s*(?P<k>[A-Za-z][A-Za-z ]*?)\s*(?:\bis\b|:)\s*['\"]?(?P<v>[^'\"]*?)['\"]?\s*$", re.I)
_XML_ATTR = re.compile(r'\b(?P<k>[A-Za-z]+)="(?P<v>[^"]*)"')
_UNAME = re.compile(r"^Linux\s+(?P<host>\S+)\s+\d")
_APPLIANCE_TYPE = re.compile(r"^\s*Appliance\s+Type\s*:\s*(?P<v>\S+)\s*$", re.I)
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,39}$")
_HOSTNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,254}$")             # a fully qualified host name is far longer than a MYVER token
_BOOL = re.compile(r"^(true|false)$", re.I)
_VT_VALUE = re.compile(r"^[A-Za-z][A-Za-z0-9 ._/+()-]{0,39}$")
_ARCH_VALUE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,19}$")
_CLASS_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")


def sections(text: str) -> list[tuple[str, list[str]]]:
    """(title, body lines) for every ``----/TITLE/----`` section; CRLF, LF and stray whitespace tolerated."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    heads = [i for i in range(len(lines) - 2) if _DASH.match(lines[i]) and _DASH.match(lines[i + 2]) and lines[i + 1].strip() and not _DASH.match(lines[i + 1])]
    out: list[tuple[str, list[str]]] = []
    for n, i in enumerate(heads):
        end = heads[n + 1] if n + 1 < len(heads) else len(lines)
        out.append((lines[i + 1].strip(), lines[i + 3:end]))
    return out


def _lscpu_value(body: list[str], key: str) -> str | None:
    for line in body:
        k, sep, v = line.partition(":")
        if sep and re.sub(r"\s+", " ", k.strip()).lower() == key.lower():
            return v.strip()
    return None


# MYVER key (lower case) -> identity key.  Every value keeps the exact line it was read from.
_MYVER_KEYS = {"product": "product", "install type": "install_type", "appliance": "appliance_type", "console": "is_console", "console ip": "console_ip",
               "ip address": "ip", "ha identity": "ha_identity"}


def _identity(secs: list[tuple[str, list[str]]]) -> dict[str, dict[str, str]]:
    """Who this file describes and how it was installed: the SYSTEM INFO / MYVER key-value lines and the Host Capabilities record.
    ``{key: {value, section, record}}``; a key that is absent or malformed is simply not present."""
    ident: dict[str, dict[str, str]] = {}

    def put(key: str, value: str, section: str, record: str, pattern: re.Pattern[str] = _TOKEN) -> None:
        value = value.strip()
        if value and pattern.match(value) and key not in ident:
            ident[key] = {"value": value, "section": section, "record": record.strip()[:200]}

    for title, body in sorted(secs, key=lambda s: 0 if _MYVER.match(s[0]) else 1):         # MYVER is the authoritative section; SYSTEM INFO only fills gaps
        if _MYVER.match(title):
            for line in body:
                m = _MYVER_KV.match(line)
                key = _MYVER_KEYS.get(re.sub(r"\s+", " ", m.group("k")).lower()) if m else None
                if m and key:
                    put(key, m.group("v"), title, line, _BOOL if key == "is_console" else _TOKEN)
        elif _SYSINFO.match(title):
            for line in body:
                m = _UNAME.match(line)
                if m:
                    put("system_hostname", m.group("host"), title, line, _HOSTNAME)
                m = _APPLIANCE_TYPE.match(line)
                if m:
                    put("appliance_type", m.group("v"), title, line)
        elif _HOSTCAPS.match(title):
            body_text = "\n".join(body)
            tag = re.search(r"<HostCapabilities\b(?P<attrs>[^>]*)>?", body_text)
            if tag:
                attrs = {m.group("k"): m.group("v") for m in _XML_ATTR.finditer(tag.group("attrs"))}
                for attr, key in (("hostName", "caps_hostname"), ("IP", "caps_ip"), ("applianceType", "caps_appliance_type")):
                    if attrs.get(attr):
                        put(key, attrs[attr], title, f'{attr}="{attrs[attr]}"', re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,254}$"))
    return ident


def parse_qradar_info_version(text: str) -> dict[str, Any]:
    """QRadar version / fix pack / build of the host that produced this file, read from its own SYSTEM INFO and MYVER sections only."""
    scoped = "\n".join("\n".join(body) for title, body in sections(text) if _SYSINFO.match(title) or _MYVER.match(title))
    return envinfo.parse_myver_text(scoped) if scoped else {}


def parse_qradar_info(text: str) -> dict[str, Any]:
    """Fields of one ``log_qradar_info`` file; ``{}`` when no section of interest exists."""
    out: dict[str, Any] = {}
    secs = sections(text)
    ident = _identity(secs)
    if ident:
        out["identity"] = ident
    lscpu = next((s for s in secs if _LSCPU.match(s[0])), None)
    if lscpu:
        title, body = lscpu
        out["lscpu_section"] = title
        raw = _lscpu_value(body, "Virtualization")
        if raw is not None:
            if _VT_VALUE.match(raw):
                out["virtualization_technology"] = raw
            elif raw:
                out["virtualization_invalid"] = raw[:40]
        arch = _lscpu_value(body, "Architecture")
        if arch and _ARCH_VALUE.match(arch):
            out["cpu_architecture"] = arch
        out.update(hv.parse_lscpu_virt("\n".join(body)))
        cpu = sysp.parse_lscpu("\n".join(body))
        if cpu:
            out["cpu"] = {k: cpu[k] for k in ("cpus", "model", "sockets", "cores_per_socket", "threads_per_core") if cpu.get(k) is not None}
    hw = next((s for s in secs if _HWCLASS.match(s[0])), None)
    if hw:
        title, body = hw
        for line in body:
            v = line.strip()
            if v and _CLASS_VALUE.match(v):
                out["hardware_class"] = v
                out["hardware_section"] = title
                break
    return {k: v for k, v in out.items() if v not in (None, "", {})} if ("virtualization_technology" in out or "cpu_architecture" in out or "hardware_class" in out or "cpu" in out or "vendor" in out or "identity" in out) else {}


def _collected(path: str) -> str | None:
    """Collection date taken from the get_logs file name (``log_qradar_info.20261217.txt``), used to order and compare files of one host."""
    m = re.search(r"\.(\d{4})(\d{2})(\d{2})(?:\.|$)", path.rsplit("/", 1)[-1])
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def host_record(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """One host's values from its ``log_qradar_info`` evidence (latest file first); every field keeps its source file and section.
    ``identity`` holds the install type / appliance type / HA identity values; when two files of the same host disagree the selected (latest)
    value stays and every disagreeing value is kept in ``identity_conflicts`` - nothing is silently dropped."""
    rec: dict[str, Any] = {"virtualization_technology": None, "hardware_class": None, "cpu_architecture": None, "appliance_model": None, "cpu_topology": None, "hw_sources": {},
                           "identity": {}, "identity_conflicts": {}}
    for e in sorted(entries, key=lambda x: (_collected(x["path"]) or "", x["path"]), reverse=True):
        p = e.get("parsed") or {}
        for k, v in (p.get("identity") or {}).items():
            got = {"value": v["value"], "source": e["path"], "section": v["section"], "record": v["record"], "collected": _collected(e["path"])}
            cur = rec["identity"].get(k)
            if cur is None:
                rec["identity"][k] = got
            elif cur["value"].strip().lower() != got["value"].strip().lower():
                rec["identity_conflicts"].setdefault(k, [cur]).append(got)
        am = (p.get("identity") or {}).get("appliance_type")
        if rec["appliance_model"] is None and am:
            rec["appliance_model"] = am["value"]
            rec["hw_sources"]["appliance_model"] = {"source": e["path"], "section": am["section"], "record": am["record"]}
        if rec["cpu_architecture"] is None and p.get("cpu_architecture"):
            rec["cpu_architecture"] = p["cpu_architecture"]
            rec["hw_sources"]["cpu_architecture"] = {"source": e["path"], "section": p.get("lscpu_section") or "LSCPU", "record": f"Architecture: {p['cpu_architecture']}"}
        if rec["virtualization_technology"] is None and p.get("virtualization_technology"):
            rec["virtualization_technology"] = p["virtualization_technology"]
            rec["hw_sources"]["virtualization_technology"] = {"source": e["path"], "section": p.get("lscpu_section") or "LSCPU", "record": f"Virtualization: {p['virtualization_technology']}"}
        if rec["hardware_class"] is None and p.get("hardware_class"):
            rec["hardware_class"] = p["hardware_class"]
            rec["hw_sources"]["hardware_class"] = {"source": e["path"], "section": p.get("hardware_section") or "HARDWARE CLASS", "record": p["hardware_class"]}
        if rec["cpu_topology"] is None and p.get("cpu"):
            rec["cpu_topology"] = p["cpu"]
            rec["hw_sources"]["cpu_topology"] = {"source": e["path"], "section": p.get("lscpu_section") or "LSCPU", "record": "CPU(s) / Socket(s) / Core(s) per socket / Thread(s) per core"}
    return rec


def attach(disc: dict[str, Any], evidence: dict[str, Any] | None) -> dict[str, Any]:
    """Add each host's own virtualization technology / hardware class / CPU topology to its discovery record (never copied between hosts)."""
    hosts = disc.get("hosts") or []
    nodes = [{"id": h.get("host_id"), "hostname": h.get("hostname"), "ip": h.get("ip"), "role": h.get("role")} for h in hosts]
    console = next((n for n in nodes if n["role"] == "Console"), None)
    owned: dict[Any, list[dict[str, Any]]] = {}
    for e in (evidence or {}).get("qradar_info") or []:
        node = hv.owner_of_info(e, nodes, console)
        if node is not None:
            owned.setdefault(node["id"], []).append(e)
    for h in hosts:
        h.update(host_record(owned.get(h.get("host_id"), [])))
    disc["hardware"] = summarise(hosts)
    return disc


def _agg(values: list[str | None]) -> tuple[str | None, str]:
    """(display value, validation) across hosts: one value, 'Mixed (a, b)', or a partial-coverage suffix."""
    have = [v for v in values if v]
    if not have:
        return None, "missing"
    distinct = sorted(set(have))
    text = distinct[0] if len(distinct) == 1 else "Mixed (" + ", ".join(distinct) + ")"
    if len(have) < len(values):
        text += f" ({len(have)} of {len(values)} hosts)"
    return text, "mixed" if len(distinct) > 1 else "ok"


def summarise(hosts: list[dict[str, Any]]) -> dict[str, Any]:
    vt, vt_state = _agg([h.get("virtualization_technology") for h in hosts])
    hc, hc_state = _agg([h.get("hardware_class") for h in hosts])
    ca, ca_state = _agg([h.get("cpu_architecture") for h in hosts])
    am, am_state = _agg([h.get("appliance_model") for h in hosts])
    def lead(key: str) -> dict[str, Any]:
        h = next((h for h in hosts if (h.get("hw_sources") or {}).get(key)), None)
        return (h or {}).get("hw_sources", {}).get(key) or {}
    return {"virtualization_technology": vt, "hardware_class": hc, "vt_state": vt_state, "hc_state": hc_state,
            "vt_source": lead("virtualization_technology"), "hc_source": lead("hardware_class"), "hosts_total": len(hosts),
            "cpu_architecture": ca, "ca_state": ca_state, "ca_source": lead("cpu_architecture"),
            "appliance_model": am, "am_state": am_state, "am_source": lead("appliance_model")}
