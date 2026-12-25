"""Hypervisor discovery, evaluated for every host separately.

``HypervisorDiscoveryService.discover`` answers four questions per host from the files that belong to that host's own tree in the
bundle: is it a virtual machine or a physical appliance, which hypervisor hosts it, which file said so, and how well is that backed.

Rules that matter
* A host never inherits another host's result (the Console's hypervisor is not copied to managed hosts).
* A generic virtual-machine indicator (CPU ``hypervisor`` flag, a ``VM-`` hardware serial, virtio / QEMU-compatible hardware) proves
  "virtual" but does not name the hypervisor; the hypervisor then reads "Unable to Determine".
* ``systemd-detect-virt = none`` or a missing CPU ``hypervisor`` flag is not proof of physical hardware on its own.
* Contradicting evidence is recorded as a conflict and no hypervisor is selected.
* Nothing is invented: a host with no evidence is "Unable to Determine".
"""
from __future__ import annotations

import re
from typing import Any

UNKNOWN = "Unable to Determine"
NOT_APPLICABLE = "Not Applicable"
MIXED = "Mixed Environment"
VM = "Virtual Machine"
PHYSICAL = "Physical Appliance"
MIXED_PLATFORM = "Mixed (Virtual and Physical)"

CONFIRMED = "Confirmed"
INFERRED = "Inferred"
INSUFFICIENT = "Insufficient Evidence"
CONFLICT = "Conflicting Evidence"

#: a general name is dropped when a more specific one is also present (Nutanix AHV and KVM guests both present QEMU hardware).
GENERALISES: dict[str, set[str]] = {"QEMU": {"KVM", "Nutanix AHV", "Red Hat Virtualization"}, "KVM": {"Nutanix AHV", "Red Hat Virtualization"}, "VMware": {"VMware ESXi"}}

_DETECT_VIRT = {"vmware": "VMware", "kvm": "KVM", "qemu": "QEMU", "microsoft": "Microsoft Hyper-V", "xen": "Xen", "oracle": "Oracle VirtualBox",
                "parallels": "Parallels", "bhyve": "bhyve", "amazon": "Amazon EC2", "google": "Google Compute Engine", "zvm": "IBM z/VM", "powervm": "IBM PowerVM"}
_DETECT_GENERIC = {"vm-other", "bochs", "uml", "acrn", "sre", "apple", "qnx"}
_DETECT_NONE = "none"
_CONTAINERS = {"docker", "lxc", "lxc-libvirt", "systemd-nspawn", "podman", "openvz", "wsl", "rkt", "proot", "pouch", "container-other"}
_VIRT_WHAT = {"vmware": "VMware", "kvm": "KVM", "qemu": "QEMU", "hyperv": "Microsoft Hyper-V", "xen": "Xen", "xen-hvm": "Xen", "xen-domu": "Xen",
              "virtualbox": "Oracle VirtualBox", "parallels": "Parallels", "bhyve": "bhyve", "aws": "Amazon EC2", "google_cloud": "Google Compute Engine"}
_PHYSICAL_VENDOR = re.compile(r"\b(dell|hp|hpe|hewlett|ibm|lenovo|supermicro|super micro|cisco|fujitsu|huawei|inspur|asus|gigabyte|acer|intel corporation)\b", re.I)


# ------------------------------------------------------------------------------------------------ parsers (one per evidence file)
def classify_dmi(manufacturer: str | None, product: str | None) -> tuple[bool | None, str | None]:
    """(virtual, hypervisor) from SMBIOS system manufacturer / product name; (None, None) when the strings identify nothing."""
    man, prod = (manufacturer or "").strip(), (product or "").strip()
    text = f"{man} {prod}".lower()
    if not text.strip():
        return None, None
    if "vmware" in text:
        return True, "VMware ESXi" if "esxi" in text else "VMware"
    if "microsoft" in text and "virtual machine" in text:
        return True, "Microsoft Hyper-V"
    if "nutanix" in text:
        return True, "Nutanix AHV"
    if re.search(r"\bxen\b", text) or "hvm domu" in text:
        return True, "Xen"
    if "virtualbox" in text or "innotek" in text:
        return True, "Oracle VirtualBox"
    if "oracle vm" in text:
        return True, "Oracle VM"
    if "rhev" in text or "red hat virtualization" in text:
        return True, "Red Hat Virtualization"
    if "kvm" in text and "qemu" not in text:
        return True, "KVM"
    if "qemu" in text or "standard pc (" in text:
        return True, "QEMU"
    if "amazon ec2" in text:
        return True, "Amazon EC2"
    if "google compute engine" in text:
        return True, "Google Compute Engine"
    if "parallels" in text:
        return True, "Parallels"
    if "bhyve" in text:
        return True, "bhyve"
    if "virtual" in text or "openstack" in text:
        return True, None                                    # says virtual, names no platform
    if _PHYSICAL_VENDOR.search(man):
        return False, None
    return None, None


def parse_dmi_text(text: str) -> dict[str, Any]:
    """Manufacturer / product of the *system* record from ``dmidecode`` (or the equivalent ``-s`` outputs)."""
    sect = re.search(r"System Information\s*\n(.*?)(?:\n\s*\n|\Z)", text, re.S | re.I)
    body = sect.group(1) if sect else text
    man = re.search(r"(?:^|\n)\s*(?:Manufacturer|system-manufacturer)\s*[:=]\s*(.+)", body, re.I)
    prod = re.search(r"(?:^|\n)\s*(?:Product Name|system-product-name)\s*[:=]\s*(.+)", body, re.I)
    out = {k: v.group(1).strip()[:100] for k, v in (("manufacturer", man), ("product", prod)) if v}
    return out


def parse_sys_value(key: str):
    return lambda text: ({key: text.strip().splitlines()[0].strip()[:100]} if text.strip() else {})


def parse_detect_virt(text: str) -> dict[str, Any]:
    words = [w.strip().lower() for w in text.splitlines() if w.strip()]
    known = set(_DETECT_VIRT) | _DETECT_GENERIC | _CONTAINERS | {_DETECT_NONE}
    hit = [w for w in words if w in known]
    return {"value": hit[-1]} if hit else {}


def parse_virt_what(text: str) -> dict[str, Any]:
    hit = [w.strip().lower() for w in text.splitlines() if w.strip().lower() in _VIRT_WHAT]
    return {"values": hit} if hit else {}


def _vendor_name(v: str) -> str | None:
    v = v.lower()
    for key, name in (("vmware", "VMware"), ("kvm", "KVM"), ("microsoft", "Microsoft Hyper-V"), ("xen", "Xen"), ("bhyve", "bhyve"), ("parallels", "Parallels"),
                      ("oracle", "Oracle VirtualBox"), ("qemu", "QEMU")):
        if key in v:
            return name
    return None


def parse_lscpu_virt(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    m = re.search(r"^\s*Hypervisor vendor\s*:\s*(.+)$", text, re.M | re.I)
    if m:
        out["vendor"] = m.group(1).strip()[:60]
    m = re.search(r"^\s*Virtualization type\s*:\s*(.+)$", text, re.M | re.I)
    if m:
        out["virt_type"] = m.group(1).strip()[:30]
    fl = re.search(r"^\s*Flags\s*:\s*(.+)$", text, re.M | re.I)
    if fl:
        out["flags_present"] = True
        out["hypervisor_flag"] = bool(re.search(r"\bhypervisor\b", fl.group(1)))
    return out


def parse_cpuinfo_virt(text: str) -> dict[str, Any]:
    fl = re.search(r"^\s*flags\s*:\s*(.+)$", text, re.M | re.I)
    return {"flags_present": True, "hypervisor_flag": bool(re.search(r"\bhypervisor\b", fl.group(1)))} if fl else {}


def parse_hostnamectl(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, rx in (("virtualization", r"Virtualization"), ("chassis", r"Chassis"), ("vendor", r"Hardware Vendor"), ("model", r"Hardware Model")):
        m = re.search(rf"^\s*{rx}\s*:\s*(.+)$", text, re.M | re.I)
        if m:
            out[key] = m.group(1).strip()[:100]
    return out


def parse_dmesg_virt(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    m = re.search(r"Hypervisor detected:\s*(.+)", text, re.I)
    if m:
        out["detected"] = m.group(1).strip()[:60]
    m = re.search(r"\bDMI:\s*(.+)", text)
    if m:
        out["dmi"] = m.group(1).strip()[:140]
    return out


#: (kind, path regex, parser) - consumed by ``pipeline.collect.collect_env_evidence`` so each file keeps its host-tree prefix
EVIDENCE_FILES: tuple[tuple[str, str, Any], ...] = (
    ("hv_dmidecode", r"(^|/)[^/]*dmidecode[^/]*$", parse_dmi_text),
    ("hv_sysvendor", r"(^|/)sys/class/dmi/id/sys_vendor$", parse_sys_value("manufacturer")),
    ("hv_sysproduct", r"(^|/)sys/class/dmi/id/product_name$", parse_sys_value("product")),
    ("hv_detect", r"(^|/)[^/]*detect[-_]virt[^/]*$", parse_detect_virt),
    ("hv_whatvirt", r"(^|/)[^/]*virt[-_]what[^/]*$", parse_virt_what),
    ("hv_lscpu", r"(^|/)[^/]*lscpu[^/]*$", parse_lscpu_virt),
    ("hv_cpuinfo", r"(^|/)proc/cpuinfo$|(^|/)system_info/cpuinfo[^/]*$", parse_cpuinfo_virt),
    ("hv_hostnamectl", r"(^|/)[^/]*hostnamectl[^/]*$", parse_hostnamectl),
    ("hv_dmesg", r"(^|/)(var/log/)?dmesg(\.\d+)?$", parse_dmesg_virt),
)
KINDS = tuple(k for k, _, _ in EVIDENCE_FILES)


# ------------------------------------------------------------------------------------------------ signals
def _sig(method: str, source: str | None, record: str, virtual: bool | None, hypervisor: str | None = None, strength: str = "authoritative") -> dict[str, Any]:
    return {"method": method, "source": source, "record": record, "virtual": virtual, "hypervisor": hypervisor, "strength": strength}


def _dmi_signal(method: str, source: str | None, man: str | None, prod: str | None) -> dict[str, Any] | None:
    virt, name = classify_dmi(man, prod)
    if virt is None:
        return None
    rec = " / ".join(x for x in (man, prod) if x)
    return _sig(method, source, rec, virt, name, "authoritative" if (name or virt is False) else "generic")


def _signals_for(kind: str, p: dict[str, Any], path: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if kind == "hv_dmidecode":
        s = _dmi_signal("dmidecode", path, p.get("manufacturer"), p.get("product"))
        out += [s] if s else []
    elif kind == "hv_detect":
        v = p.get("value")
        if v in _DETECT_VIRT:
            out.append(_sig("systemd-detect-virt", path, f"systemd-detect-virt = {v}", True, _DETECT_VIRT[v]))
        elif v in _DETECT_GENERIC:
            out.append(_sig("systemd-detect-virt", path, f"systemd-detect-virt = {v}", True, None, "generic"))
        elif v == _DETECT_NONE:
            out.append(_sig("systemd-detect-virt", path, "systemd-detect-virt = none", False, None, "weak"))
    elif kind == "hv_whatvirt":
        for v in p.get("values") or []:
            out.append(_sig("virt-what", path, f"virt-what reports {v}", True, _VIRT_WHAT[v]))
    elif kind in ("hv_lscpu", "qradar_info"):                         # qradar_info = the LSCPU section of log_qradar_info*.txt
        name = _vendor_name(p["vendor"]) if p.get("vendor") else None
        if p.get("vendor"):
            out.append(_sig("lscpu", path, f"Hypervisor vendor: {p['vendor']}" + (f"; Virtualization type: {p['virt_type']}" if p.get("virt_type") else ""), True, name,
                            "authoritative" if name else "generic"))
        elif p.get("hypervisor_flag"):
            out.append(_sig("lscpu", path, "CPU flags include 'hypervisor'", True, None, "generic"))
        elif p.get("flags_present"):
            out.append(_sig("lscpu", path, "CPU flags carry no 'hypervisor' flag", False, None, "weak"))
    elif kind == "hv_cpuinfo":
        if p.get("hypervisor_flag"):
            out.append(_sig("/proc/cpuinfo", path, "CPU flags include 'hypervisor'", True, None, "generic"))
        elif p.get("flags_present"):
            out.append(_sig("/proc/cpuinfo", path, "CPU flags carry no 'hypervisor' flag", False, None, "weak"))
    elif kind == "hv_hostnamectl":
        v = (p.get("virtualization") or "").strip().lower()
        if v in _DETECT_VIRT:
            out.append(_sig("hostnamectl", path, f"Virtualization: {v}", True, _DETECT_VIRT[v]))
        elif (p.get("chassis") or "").lower() == "vm":
            out.append(_sig("hostnamectl", path, "Chassis: vm", True, None, "generic"))
        s = _dmi_signal("hostnamectl", path, p.get("vendor"), p.get("model"))
        out += [s] if s else []
    elif kind == "hv_dmesg":
        det = p.get("detected")
        if det:
            name = _vendor_name(det)
            out.append(_sig("dmesg", path, f"Hypervisor detected: {det}", True, name, "authoritative" if name else "generic"))
        if p.get("dmi"):
            s = _dmi_signal("dmesg", path, p["dmi"], None)
            out += [s] if s else []
    elif kind == "pci":                                               # setup-time PCI device list (check-hardware.log)
        if p.get("virtio"):
            out.append(_sig("PCI device list", path, "virtio devices (vendor 1af4): QEMU-compatible virtual hardware", True, None, "generic"))
        elif p.get("hypervisor") == "VMware":
            out.append(_sig("PCI device list", path, "PCI device list shows VMware devices", True, "VMware", "secondary"))
    return out


# ------------------------------------------------------------------------------------------------ ownership (which host does a file describe)
_LOGS_DIR = re.compile(r"^(?:logs|get_logs|diag|qradar_logs)_(?P<host>.+?)_\d{6,14}(?:_\w+)?$", re.I)
_HA_SUFFIX = re.compile(r"[-_](primary|secondary|standby)$", re.I)
_NONHOST = re.compile(r"^(PERFDATA_LOGS|perfdata.*|extracted|tmp|var|log|opt|qradar|support|store|tmp|pipelinePerformanceCsvFiles)$", re.I)


def _norm(v: Any) -> str:
    return str(v or "").strip().lower()


def _mentions(text: str, token: str) -> bool:
    return bool(token) and re.search(rf"(?<![A-Za-z0-9.-]){re.escape(token)}(?![A-Za-z0-9.-])", text, re.I) is not None


def _node_tokens(n: dict[str, Any]) -> list[str]:
    host, ip = _norm(n.get("hostname")), _norm(n.get("ip"))
    toks = [host, host.split(".")[0] if host else "", ip, ip.replace(".", "_"), ip.replace(".", "-")]
    return [t for t in dict.fromkeys(toks) if t]


def _find_node(text: str, nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
    hits = [(max(len(t) for t in _node_tokens(n) if _mentions(text, t)), n) for n in nodes if any(_mentions(text, t) for t in _node_tokens(n))]
    return max(hits, key=lambda h: h[0])[1] if hits else None


def owner_of(prefix: str, nodes: list[dict[str, Any]], console: dict[str, Any] | None) -> dict[str, Any] | None:
    """The node whose own file tree ``prefix`` is: the bundle root is the Console's; ``logs_<host>_<date>_<id>`` belongs to ``<host>``."""
    comps = [c for c in (prefix or "").replace("\\", "/").split("/") if c]
    for c in comps:
        m = _LOGS_DIR.match(c)
        if m:                                       # get_logs names an HA host's folder logs_<host>-primary_<date>_<id>
            host = m.group("host")
            hit = _find_node(host, nodes) or _find_node(_HA_SUFFIX.sub("", host), nodes)
            if hit:
                return hit
    for c in comps:
        hit = _find_node(c, nodes)
        if hit and not _NONHOST.match(c):
            return hit
    keep = [c for c in comps if not _NONHOST.match(c)]
    if not keep:
        return console
    return _find_node("/".join(keep), nodes)


def _short(name: str) -> str:
    """Host name without its domain and HA suffix: ``qr-ep01-primary.corp.local`` -> ``qr-ep01``."""
    return _HA_SUFFIX.sub("", name.split(".")[0])


def owner_of_info(entry: dict[str, Any], nodes: list[dict[str, Any]], console: dict[str, Any] | None) -> dict[str, Any] | None:
    """The node a ``log_qradar_info`` file describes.  The file's own identity (Host Capabilities IP / hostName, the Console IP of a Console file)
    is matched first; the folder it sits in is only the fallback.  A file that declares ``Console: 'false'`` is never given to the Console."""
    ident = (entry.get("parsed") or {}).get("identity") or {}

    def val(k: str) -> str:
        return _norm((ident.get(k) or {}).get("value"))

    ips = [val("caps_ip"), val("ip")] + ([val("console_ip")] if val("is_console") == "true" else [])
    for n in nodes:
        if any(i and i == _norm(n.get("ip")) for i in ips):
            return n
    for name in (val("caps_hostname"), val("system_hostname")):         # Host Capabilities hostName, then the uname host name of SYSTEM INFO (may carry a domain and an HA suffix)
        for n in nodes:
            host = _norm(n.get("hostname"))
            if name and host and (name == host or _short(name) == _short(host)):
                return n
    node = owner_of(entry.get("prefix") or "", nodes, console)
    return None if node is not None and node is console and val("is_console") == "false" else node


# ------------------------------------------------------------------------------------------------ resolution
def resolve(signals: list[dict[str, Any]]) -> dict[str, Any]:
    """One host's verdict from its signals."""
    virt = [s for s in signals if s["virtual"] is True]
    auth_phys = [s for s in signals if s["virtual"] is False and s["strength"] == "authoritative"]
    weak_phys = [s for s in signals if s["virtual"] is False and s["strength"] == "weak"]
    phys_confirmed = bool(auth_phys) or len({s["method"] for s in weak_phys}) >= 2
    names = {s["hypervisor"] for s in virt if s["hypervisor"]}
    names = {n for n in names if not (GENERALISES.get(n, set()) & names)}
    conflicts: list[str] = []
    res: dict[str, Any] = {"platform": UNKNOWN, "hypervisor": UNKNOWN, "validation": INSUFFICIENT, "reason": None, "note": None, "conflicts": conflicts}
    strong_virt = [s for s in virt if s["strength"] != "secondary"]     # a serial prefix or PCI list never overrides SMBIOS / tool output
    if strong_virt and phys_confirmed:
        conflicts.append("Virtual-machine indicators (" + "; ".join(sorted({s["record"] for s in strong_virt}))[:140] + ") contradict physical-hardware evidence ("
                         + "; ".join(sorted({s["record"] for s in auth_phys + weak_phys}))[:140] + ").")
        res.update(validation=CONFLICT, reason="Conflicting evidence: no platform or hypervisor was selected.")
        return res
    if phys_confirmed:
        res.update(platform=PHYSICAL, hypervisor=NOT_APPLICABLE, validation=CONFIRMED)
        if virt:
            res["note"] = "A weaker virtual-machine indicator (" + "; ".join(sorted({s["record"] for s in virt}))[:120] + ") was outweighed by the SMBIOS / tool evidence of physical hardware."
        return res
    if len(names) > 1:
        conflicts.append("Different hypervisors were reported: " + ", ".join(sorted(names)) + ".")
        res.update(platform=VM, validation=CONFLICT, reason="Conflicting evidence: no hypervisor was selected.")
        return res
    if names:
        name = next(iter(names))
        strong = [s for s in virt if s["hypervisor"] and (s["hypervisor"] == name or name in GENERALISES.get(s["hypervisor"], set())) and s["strength"] == "authoritative"]
        res.update(platform=VM, hypervisor=name, validation=CONFIRMED if strong else INFERRED)
        if name == "QEMU":
            res["note"] = ("QEMU-compatible virtual hardware was reported; this does not show whether the platform is KVM, Nutanix AHV or another QEMU-based "
                           "hypervisor.")
        if weak_phys and virt:
            res["note"] = ((res["note"] + " ") if res["note"] else "") + "A 'none' / no-hypervisor-flag result from another tool was outweighed by the named hypervisor evidence."
        return res
    if virt:
        res.update(platform=VM, validation=INSUFFICIENT,
                   reason="The evidence shows a virtual machine (" + "; ".join(sorted({s["record"] for s in virt}))[:160] + ") but does not name the hypervisor.")
        return res
    if phys_confirmed:
        res.update(platform=PHYSICAL, hypervisor=NOT_APPLICABLE, validation=CONFIRMED)
        return res
    if weak_phys:
        res["reason"] = ("; ".join(sorted({s["record"] for s in weak_phys})) + " does not by itself confirm physical hardware.")[:200]
    else:
        res["reason"] = "No SMBIOS, systemd-detect-virt, virt-what, lscpu, hostnamectl, dmesg or hardware-serial evidence for this host was found in the bundle."
    return res


def discover(topo: dict[str, Any] | None, evidence: dict[str, Any] | None, dfiles: dict[str, Any] | None, console_id: str | None = None) -> dict[str, Any]:
    """Per-host virtualization records plus an environment summary (the ``HypervisorDiscoveryService``)."""
    nodes = [n for n in (topo or {}).get("nodes") or [] if n.get("hostname") or n.get("ip")]
    console = next((n for n in nodes if console_id and n.get("id") == console_id), None) or next((n for n in nodes if n.get("role") == "Console"), None)
    sig: dict[str, list[dict[str, Any]]] = {str(n.get("id") or n.get("hostname")): [] for n in nodes}
    unassigned: list[str] = []

    def key(n: dict[str, Any]) -> str:
        return str(n.get("id") or n.get("hostname"))

    sysdmi: dict[str, dict[str, Any]] = {}                          # /sys/class/dmi/id keeps vendor and product in separate files
    for kind in (*KINDS, "qradar_info", "pci"):
        for e in (evidence or {}).get(kind) or []:
            node = owner_of_info(e, nodes, console) if kind == "qradar_info" else owner_of(e.get("prefix") or "", nodes, console)
            if kind in ("hv_sysvendor", "hv_sysproduct"):
                if node is not None:
                    d = sysdmi.setdefault(key(node), {"path": e["path"]})
                    d.update(e.get("parsed") or {})
                else:
                    unassigned.append(f"{e['path']} (dmidecode)")
                continue
            for s in _signals_for(kind, e.get("parsed") or {}, e["path"]):
                if node is None:
                    unassigned.append(f"{e['path']} ({s['method']})")
                else:
                    sig[key(node)].append(s)
    for k, d in sysdmi.items():
        s = _dmi_signal("dmidecode", d["path"], d.get("manufacturer"), d.get("product"))
        if s:
            sig[k].append(s)
    for cf in (dfiles or {}).get("capabilities") or []:
        if not str(cf.get("serial") or "").upper().startswith("VM-"):
            continue
        node = next((n for n in nodes if (cf.get("ip") and _norm(cf["ip"]) == _norm(n.get("ip"))) or (cf.get("hostname") and _norm(cf["hostname"]) == _norm(n.get("hostname")))), None)
        if node is None and cf.get("console") and not cf.get("prefix"):
            node = console
        if node is not None:
            sig[key(node)].append(_sig("hostcapabilities.xml", cf.get("file"), "hardwareSerial has the 'VM-' prefix used for virtual machines", True, None, "secondary"))

    hosts: list[dict[str, Any]] = []
    for n in nodes:
        ss = sig[key(n)]
        r = resolve(ss)
        chosen = [s for s in ss if (r["hypervisor"] not in (UNKNOWN, NOT_APPLICABLE) and s["virtual"] and s["hypervisor"] and (s["hypervisor"] == r["hypervisor"] or r["hypervisor"] in GENERALISES.get(s["hypervisor"], set())))
                  or (r["platform"] == PHYSICAL and s["virtual"] is False)]
        lead = (chosen or [s for s in ss if s["virtual"] is True] or ss or [None])[0]
        hosts.append({"hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role"), "host_id": n.get("id"), **{k: r[k] for k in ("platform", "hypervisor", "validation", "reason", "note", "conflicts")},
                      "source": lead["source"] if lead else None, "method": lead["method"] if lead else None, "record": lead["record"] if lead else None,
                      "evidence": [{"method": s["method"], "source": s["source"], "record": s["record"], "indicates": ("virtual machine" if s["virtual"] else "physical" if s["virtual"] is False else "unknown")
                                    + (f" / {s['hypervisor']}" if s["hypervisor"] else "")} for s in ss][:12]})
    return {"hosts": hosts, "summary": summarise(hosts), "unassigned": unassigned[:20]}


def summarise(hosts: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(hosts)
    named = [h for h in hosts if h["hypervisor"] != UNKNOWN]
    plats = {h["platform"] for h in hosts if h["platform"] != UNKNOWN}
    hyps = {h["hypervisor"] for h in named}
    partial = f" ({len(named)} of {n} hosts)" if 0 < len(named) < n else ""
    if not hyps:
        hyp = UNKNOWN
    elif len(hyps) > 1:
        hyp = MIXED
    else:
        hyp = next(iter(hyps)) + partial
    pl_known = [h for h in hosts if h["platform"] != UNKNOWN]
    ppartial = f" ({len(pl_known)} of {n} hosts)" if 0 < len(pl_known) < n else ""
    if not plats:
        plat = UNKNOWN
    elif len(plats) > 1:
        plat = MIXED_PLATFORM
    else:
        plat = next(iter(plats)) + ppartial
    states = [h["validation"] for h in named] or [h["validation"] for h in hosts]
    if any(h["conflicts"] for h in hosts) and not named:
        status = CONFLICT
    elif named and all(s == CONFIRMED for s in states):
        status = CONFIRMED
    elif named and any(s == INFERRED for s in states):
        status = INFERRED
    elif named:
        status = CONFIRMED
    else:
        status = INSUFFICIENT
    lead = next((h for h in named if h.get("source")), None) or next((h for h in hosts if h.get("source")), None)
    reasons = [f"{h['hostname']}: {h['reason']}" for h in hosts if h.get("reason")]
    return {"platform": plat, "hypervisor": hyp, "validation": status, "hosts_total": n, "hosts_determined": len(named), "mixed": len(hyps) > 1 or len(plats) > 1,
            "distinct": sorted(hyps), "source": lead["source"] if lead else None, "record": lead["record"] if lead else None,
            "reason": "; ".join(reasons)[:300] or None, "conflicts": [c for h in hosts for c in h["conflicts"]][:6]}


def node_view(h: dict[str, Any]) -> dict[str, Any]:
    """Compact per-host record attached to topology nodes and used by the host, sizing and report tables."""
    return {k: h.get(k) for k in ("platform", "hypervisor", "validation", "source", "method", "record", "reason", "note", "conflicts",
                                  "virtualization_technology", "hardware_class", "cpu_topology", "hw_sources")}


def label(h: dict[str, Any] | None) -> tuple[str, str]:
    """(platform, hypervisor) cells for a host table; blanks when the host was never assessed."""
    if not h:
        return "-", "-"
    return h.get("platform") or UNKNOWN, h.get("hypervisor") or UNKNOWN
