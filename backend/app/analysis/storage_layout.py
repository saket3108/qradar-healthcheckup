"""Disk, LVM and /store layout read from the get_logs ``log_qradar_info*.txt`` dump.

Sections used (a heading is a dashed line, the title, a dashed line - see :func:`app.analysis.hwinfo.sections`):

* DISK USAGE      -> ``df -hT``  (filesystem, type, size, used, avail, use %, mount)
* LVS / VGS / PVS -> logical volumes, volume groups (free extents) and physical volumes
* LSBLK           -> disk -> partition -> LVM tree (shows whether the disk has unpartitioned space)
* BACKUPS         -> backup archives held in /store/backup
* SPILLOVER USAGE -> persistent queue / spillover directories under /store

All sizes printed by these tools are binary (1024-based: ``179G`` is 179 GiB).  They are kept as bytes so no unit is ever guessed later.
Nothing is executed - the dump is only read.
"""
from __future__ import annotations

import re
from typing import Any

from app.analysis import hwinfo

_UNITS = {"b": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4, "p": 1024 ** 5}
_SIZE = re.compile(r"^<?\s*(?P<n>\d+(?:\.\d+)?)\s*(?P<u>[BKMGTPbkmgtp])?(?:i?[Bb])?$")
_TREE = re.compile(r"^[\s│├└─|`\\-]+")


def to_bytes(text: str | None) -> int | None:
    """``179G`` / ``<178.89g`` / ``192.00m`` / ``0`` -> bytes (binary units).  None when it is not a size."""
    m = _SIZE.match(str(text or "").strip())
    if not m:
        return None
    return int(round(float(m.group("n")) * _UNITS[(m.group("u") or "b").lower()]))


def _body(secs: list[tuple[str, list[str]]], title: str) -> list[str] | None:
    for t, b in secs:
        if t.strip().upper() == title:
            return b
    return None


def _table(body: list[str]) -> list[list[str]]:
    rows = [ln.split() for ln in body if ln.strip()]
    return rows[1:] if rows else []                      # first row is the header


def parse_df(body: list[str]) -> list[dict[str, Any]]:
    out = []
    for r in _table(body):
        if len(r) < 7:
            continue
        size, used, avail = to_bytes(r[2]), to_bytes(r[3]), to_bytes(r[4])
        pct = re.match(r"(\d+)%", r[5])
        out.append({"device": r[0], "fstype": r[1], "size_bytes": size, "used_bytes": used, "avail_bytes": avail,
                    "use_pct": float(pct.group(1)) if pct else None, "mount": r[6]})
    return out


def parse_lvs(body: list[str]) -> list[dict[str, Any]]:
    return [{"lv": r[0], "vg": r[1], "attr": r[2], "size_bytes": to_bytes(r[3])} for r in _table(body) if len(r) >= 4]


def parse_vgs(body: list[str]) -> list[dict[str, Any]]:
    out = []
    for r in _table(body):
        if len(r) < 7:
            continue
        out.append({"vg": r[0], "pv_count": int(r[1]) if r[1].isdigit() else None, "lv_count": int(r[2]) if r[2].isdigit() else None,
                    "size_bytes": to_bytes(r[5]), "free_bytes": to_bytes(r[6])})
    return out


def parse_pvs(body: list[str]) -> list[dict[str, Any]]:
    return [{"pv": r[0], "vg": r[1], "size_bytes": to_bytes(r[4]), "free_bytes": to_bytes(r[5])} for r in _table(body) if len(r) >= 6]


def parse_lsblk(body: list[str]) -> list[dict[str, Any]]:
    """Disks with their partitions and the LVM volumes that live on each partition."""
    disks: list[dict[str, Any]] = []
    disk = part = None
    for raw in body[1:] if body else []:
        if not raw.strip():
            continue
        depth = 0 if not _TREE.match(raw) else len(_TREE.match(raw).group(0))
        f = _TREE.sub("", raw).split()
        if len(f) < 6:
            continue
        name, size, typ = f[0], to_bytes(f[3]), f[5]
        mount = f[6] if len(f) > 6 else None
        node = {"name": name, "size_bytes": size, "type": typ, "mount": mount, "children": []}
        if typ == "disk":
            disk = node
            part = None
            disks.append(node)
        elif typ == "part" and disk is not None:
            disk["children"].append(node)
            part = node
        elif typ in ("lvm", "crypt", "raid1", "md") and part is not None:
            part["children"].append(node)
        _ = depth
    for d in disks:
        parts = [c["size_bytes"] or 0 for c in d["children"]]
        d["partitioned_bytes"] = sum(parts)
        d["unpartitioned_bytes"] = max(0, (d["size_bytes"] or 0) - sum(parts))
    return disks


def parse_backups(body: list[str]) -> dict[str, Any]:
    files = []
    for ln in body:
        m = re.match(r"^\S+\s+\d+\s+\S+\s+\S+\s+(?P<size>\S+)\s+(?P<mon>\w{3})\s+(?P<day>\d+)\s+(?P<time>\S+)\s+(?P<path>/\S+)$", ln.strip())
        if m and m.group("path").endswith((".tgz", ".gz", ".zip", ".tar")):
            files.append({"path": m.group("path"), "size_bytes": to_bytes(m.group("size")), "stamp": f"{m.group('mon')} {m.group('day')} {m.group('time')}"})
    sizes = [f["size_bytes"] for f in files if f["size_bytes"]]
    return {"count": len(files), "total_bytes": sum(sizes), "largest_bytes": max(sizes) if sizes else None, "files": files[-3:]}


def parse_spillover(body: list[str]) -> list[dict[str, Any]]:
    out = []
    for ln in body:
        m = re.match(r"^(?P<size>\S+)\s+(?P<path>/store/\S+?)/?$", ln.strip())
        if m and to_bytes(m.group("size")) is not None:
            out.append({"path": m.group("path"), "size_bytes": to_bytes(m.group("size"))})
    return out


def parse(text: str) -> dict[str, Any]:
    """Storage layout of one host from its ``log_qradar_info`` text; ``{}`` when none of the storage sections exist."""
    secs = hwinfo.sections(text)
    out: dict[str, Any] = {}
    for key, title, fn in (("filesystems", "DISK USAGE", parse_df), ("lvs", "LVS", parse_lvs), ("vgs", "VGS", parse_vgs), ("pvs", "PVS", parse_pvs),
                           ("disks", "LSBLK", parse_lsblk), ("backups", "BACKUPS", parse_backups), ("queues", "SPILLOVER USAGE", parse_spillover)):
        body = _body(secs, title)
        if body is not None:
            val = fn(body)
            if val:
                out[key] = val
    if out:
        out["sections_found"] = [t for t, _ in secs if t.strip().upper() in ("DISK USAGE", "LVS", "VGS", "PVS", "LSBLK", "BACKUPS", "SPILLOVER USAGE")]
    return out


def host_layout(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Newest ``qradar_storage`` evidence entry of one host (file name carries the date), with its source file."""
    for e in sorted(entries, key=lambda x: x["path"], reverse=True):
        p = e.get("parsed") or {}
        if p:
            return {**p, "source": e["path"]}
    return {}


def by_host(topo_nodes: list[dict[str, Any]], evidence: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """hostname -> that host's own storage layout (never copied between hosts); a host without a ``log_qradar_info`` file simply has no entry."""
    from app.analysis import hypervisor as hv           # local import: hypervisor imports hwinfo, which this module also imports
    nodes = [{"id": n.get("id"), "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role")} for n in topo_nodes]
    console = next((n for n in nodes if n["role"] == "Console"), None)
    owned: dict[Any, list[dict[str, Any]]] = {}
    for e in (evidence or {}).get("qradar_storage") or []:
        node = hv.owner_of(e.get("prefix") or "", nodes, console)
        if node is not None:
            owned.setdefault(node["id"], []).append(e)
    out = {}
    for n in nodes:
        lay = host_layout(owned.get(n["id"], []))
        if lay:
            out[n["hostname"] or str(n["id"])] = lay
    return out
