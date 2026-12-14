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
from app.parsers import system as sysp

NOT_AVAILABLE = "Not Available in Bundle"

_DASH = re.compile(r"^\s*-{5,}\s*$")
_LSCPU = re.compile(r"^\s*lscpu\b", re.I)
_HWCLASS = re.compile(r"^\s*hardware\s+class\b", re.I)
_VT_VALUE = re.compile(r"^[A-Za-z][A-Za-z0-9 ._/+()-]{0,39}$")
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


def parse_qradar_info(text: str) -> dict[str, Any]:
    """Fields of one ``log_qradar_info`` file; ``{}`` when neither section exists."""
    out: dict[str, Any] = {}
    secs = sections(text)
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
    return {k: v for k, v in out.items() if v not in (None, "", {})} if ("virtualization_technology" in out or "hardware_class" in out or "cpu" in out or "vendor" in out) else {}


def host_record(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """One host's values from its ``log_qradar_info`` evidence (latest file first); every field keeps its source file and section."""
    rec: dict[str, Any] = {"virtualization_technology": None, "hardware_class": None, "cpu_topology": None, "hw_sources": {}}
    for e in sorted(entries, key=lambda x: x["path"], reverse=True):
        p = e.get("parsed") or {}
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
        node = hv.owner_of(e.get("prefix") or "", nodes, console)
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
    def lead(key: str) -> dict[str, Any]:
        h = next((h for h in hosts if (h.get("hw_sources") or {}).get(key)), None)
        return (h or {}).get("hw_sources", {}).get(key) or {}
    return {"virtualization_technology": vt, "hardware_class": hc, "vt_state": vt_state, "hc_state": hc_state,
            "vt_source": lead("virtualization_technology"), "hc_source": lead("hardware_class"), "hosts_total": len(hosts)}
