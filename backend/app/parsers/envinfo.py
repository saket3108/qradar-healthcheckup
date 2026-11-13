"""Environment evidence parsers: build, fix pack, OS, virtualisation and pipeline usage CSVs.

Every function reads one specific kind of file and returns only what that file states.  Nothing here guesses: a value is
returned only when the text contains it, and the caller records which file it came from.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from typing import Any

# "7.5.0 UP6 IF2", "Fix Pack 3", "Update Package 12" ...
_FIX_RE = re.compile(
    r"(?:\b(?P<ver>\d\.\d\.\d+(?:\.\d+)?)[\s_\-.]*)?\b(?:(?-i:UP|FP)[\-_]?|(?:Update\s*Package|Fix\s*Pack)[\s\-_]*)(?P<up>\d+)"
    r"(?:[\s_\-]*(?:(?-i:IF)|Interim\s*Fix)[\s_\-]*(?P<if>\d+))?\b", re.I)
_BUILD_RE = re.compile(r"\d+(?:\.\d+){2,}")


def find_fix_pack(text: str) -> dict[str, Any] | None:
    """First explicit fix-pack / update-package statement in ``text``."""
    m = _FIX_RE.search(text)
    if not m:
        return None
    label = f"UP{m.group('up')}" + (f" IF{m.group('if')}" if m.group("if") else "")
    return {"value": (f"{m.group('ver')} " if m.group("ver") else "") + label, "version": m.group("ver"), "line": m.group(0).strip()}


def parse_nva_conf(text: str) -> dict[str, Any]:
    """``nva.conf``: BUILD_VERSION=2026_4_0_<stamp> and the EXTRA_VERSION banner (build, install date, OS, kernel)."""
    kv = dict(re.findall(r"^(BUILD_VERSION|EXTRA_VERSION|VERSION)=(.*)$", text, re.M))
    out: dict[str, Any] = {}
    bv = kv.get("BUILD_VERSION", "").strip()
    if re.fullmatch(r"\d+(?:_\d+){2,}", bv):
        out["build"] = bv.replace("_", ".")
    extra = kv.get("EXTRA_VERSION", "")
    if extra:
        for key, rx in (("internal_build", r"Internal build version:\s*(\d+(?:\.\d+){2,})"), ("installed_on", r"Installed on\s+([^<]+)"),
                        ("os", r"OS is\s+([^<]+)"), ("kernel", r"Kernel is\s+([^<]+)"), ("tuning_template", r"Tuning template is\s+([^<]+)")):
            m = re.search(rx, extra)
            if m:
                out[key] = m.group(1).strip()
        fp = find_fix_pack(extra.split("<br>ContentPackage", 1)[0])
        if fp:
            out["fix_pack"] = fp
    return out


def parse_version_file(text: str) -> dict[str, Any]:
    """VERSION / qradar-release style files: an explicit fix-pack statement and an explicit "Build <n>"."""
    out: dict[str, Any] = {}
    fp = find_fix_pack(text)
    if fp:
        out["fix_pack"] = fp
    m = re.search(r"\bBuild\s*[:#]?\s*(\d{8,14}|\d+(?:\.\d+){2,})", text, re.I)
    if m:
        out["build"] = m.group(1)
    return out


def parse_install_log(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    m = re.search(r"using ISO\s+(\d+(?:\.\d+){2,})\s+for OS\s+(\S+)", text)
    if m:
        out["iso"], out["os_code"] = m.group(1), m.group(2)
    m = re.findall(r"Installed QRadar version\s+(\d+(?:\.\d+){2,})", text)
    if m:
        out["installed_version"] = m[-1]
    fps = [fp for fp in (find_fix_pack(l) for l in text.splitlines() if not re.search(r"\brpm\b", l, re.I)) if fp]
    if fps:
        out["fix_pack"] = fps[-1]
    return out


def parse_hotfix_log(text: str) -> dict[str, Any]:
    """``hotfix_patcher.log``: either an explicit "No hotfix history available." or a list of applied patches."""
    none = bool(re.search(r"no hotfix history", text, re.I))
    entries = [l.strip() for l in text.splitlines() if l.strip() and not re.search(r"no hotfix history", l, re.I)]
    fps = [fp for fp in (find_fix_pack(l) for l in entries) if fp]
    return {"none": none and not entries, "entries": entries[:20], "fix_pack": fps[-1] if fps else None}


_HYPERVISORS = (("VMware", r"vmware"), ("KVM", r"\bkvm\b|\bqemu\b"), ("Hyper-V", r"hyper-?v|microsoft corporation[^\n]*virtual"),
                ("Xen", r"\bxen\b"), ("VirtualBox", r"virtualbox"), ("Cloud", r"amazon ec2|google compute|microsoft azure|\bazure\b"))
_PHYSICAL = re.compile(r"Manufacturer:\s*(Dell|HP|Hewlett|IBM|Lenovo|Supermicro|Cisco|Fujitsu|Huawei|Inspur)[^\n]*", re.I)


def parse_hardware_text(text: str, kind: str) -> dict[str, Any]:
    """``kind`` is ``dmidecode`` (SMBIOS / lshw output, precise) or ``pci`` (check-hardware.log device list)."""
    out: dict[str, Any] = {"hypervisor": None, "virtual": False, "physical_vendor": None, "evidence": []}
    if kind == "dmidecode":
        for name, rx in _HYPERVISORS:
            m = re.search(rx, text, re.I)
            if m:
                out.update(hypervisor="Cloud" if name == "Cloud" else name, virtual=True)
                out["evidence"].append(f"SMBIOS/hardware text mentions {m.group(0).strip()[:40]}")
                break
        if not out["virtual"]:
            pm = _PHYSICAL.search(text)
            if pm:
                out["physical_vendor"] = pm.group(1)
                out["evidence"].append(f"SMBIOS manufacturer {pm.group(0).strip()[:60]}")
    else:
        v = re.findall(r"[^\n]*(?:1af4:|Red Hat, Inc\.?\s+Virtio)[^\n]*", text, re.I)
        if v:
            out.update(hypervisor="KVM", virtual=True, virtio=True)
            out["evidence"].append(f"{len(v)} virtio PCI device(s) (Red Hat 1af4), e.g. {v[0].strip()[:70]}")
        vm = re.search(r"VMware[^\n]*", text, re.I)
        if vm:
            out.update(hypervisor="VMware", virtual=True, virtio=False)
            out["evidence"].append(f"PCI device list shows {vm.group(0).strip()[:60]}")
    return out


# ------------------------------------------------------------------ pipeline performance CSVs
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _num(v: Any) -> float | None:
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _stamp(row: dict[str, str]) -> datetime | None:
    mon = _MONTHS.get(str(row.get("Month", "")).strip()[:3].lower())
    clock = str(row.get("Hour") or row.get("Time") or "").strip()
    try:
        h, mi, *s = (int(x) for x in clock.split(":"))
        return datetime(2000, mon, int(row.get("Day", "")), h, mi, s[0] if s else 0) if mon else None
    except (ValueError, TypeError):
        return None


def read_pipeline_csv(text: str) -> list[dict[str, Any]]:
    rows = []
    for r in csv.DictReader(io.StringIO(text.replace("\r", ""))):
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        rows.append({"ts": _stamp(r), "raw": r})
    return rows


def summarise_series(rows: list[dict[str, Any]], current_col: str, peak_cols: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """Last, mean and max of one rate column, plus the sampled window.  Negative noise ("-0.00") is clamped to zero."""
    vals = [(r["ts"], max(0.0, v)) for r in rows if (v := _num(r["raw"].get(current_col))) is not None]
    if not vals:
        return None
    nums = [v for _, v in vals]
    peaks = [max(0.0, p) for c in peak_cols for r in rows if (p := _num(r["raw"].get(c))) is not None]
    stamps = [t for t, _ in vals if t]
    start, end = (min(stamps), max(stamps)) if stamps else (None, None)
    hours = None
    if start and end:
        span = (end - start).total_seconds()
        hours = round((span if span >= 0 else span + 366 * 86400) / 3600.0, 1)     # the CSV carries no year: tolerate a year wrap
    return {"current": nums[-1], "average": sum(nums) / len(nums), "peak": max([max(nums)] + peaks), "samples": len(nums), "column": current_col,
            "window_start": start.strftime("%b %d %H:%M") if start else None, "window_end": end.strftime("%b %d %H:%M") if end else None, "window_hours": hours}
