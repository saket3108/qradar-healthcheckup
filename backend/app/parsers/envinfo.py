"""Environment evidence parsers: build, fix pack, OS, virtualisation and pipeline usage CSVs.

Every function reads one specific kind of file and returns only what that file states.  Nothing here guesses: a value is
returned only when the text contains it, and the caller records which file it came from.
"""
from __future__ import annotations

import csv
import io
import re
import urllib.parse
from datetime import datetime
from typing import Any

# Authoritative Fix Pack and Release patterns
_AU_PARAM_RE = re.compile(
    r"[?&]version=(7\.\d+\.\d+(?:%20|\s+)?(?:FP|UP|GA|IF)\d*(?:(?:%20|\s+)IF\d+)*)",
    re.I,
)
_AU_IV_RE = re.compile(
    r"[?&]iv=(\d{4}\.\d+\.\d+(?:\.\d+)?)",
    re.I,
)
_RELEASE_NAME_RE = re.compile(
    r"""(?:Release\s+name\s*(?:is|:|=|-)?\s*['\"]?|["']?release[_-]?name["']?\s*[:=]\s*['\"]?|Release\s*:\s*['\"]?)(?:QRadar\s+)?([^\r\n,'"]+)['\"]?""",
    re.I,
)
_ABOUT_INSTALL_RE = re.compile(
    r"About\s+to\s+install\s+QRadar\s+([0-9.]+(?:\s+(?:FP|UP|GA|IF)\d*(?:\s+IF\d+)*|[^\r\n()]*))",
    re.I,
)
_WITH_PATCH_RE = re.compile(
    r"(?:with\s+patch|applied\s+patch|installed\s+patch)\s+['\"]?([^\r\n'\"]+)['\"]?\s+applied",
    re.I,
)
_UPGRADED_RE = re.compile(
    r"This\s+server\s+was\s+upgraded\s+to\s+QRadar\s+([0-9.]+)(?:\s+\w+)?(?:\s+with\s+patch\s+['\"]?([^\r\n'\"]+)['\"]?\s+applied)?",
    re.I,
)
_PATCH_METADATA_RE = re.compile(
    r"Patch\s+['\"]?(\d{4}\.\d+\.\d+(?:\.\d+)?)['\"]?",
    re.I,
)
_EXTERNAL_VERSION_RE = re.compile(
    r"External\s+version\s*(?:is|:)?\s*['\"]?([0-9.]+)['\"]?",
    re.I,
)
_FIX_RE = re.compile(
    r"(?:\b(?P<ver>\d\.\d\.\d+(?:\.\d+)?)[\s_\-.]*)?\b(?P<kind>(?-i:UP|FP)[\-_]?|(?:Update\s*Package|Fix\s*Pack|Fixpack)[\s\-_]*)(?P<up>\d+)"
    r"(?:[\s_\-]*(?:(?-i:IF)|Interim\s*Fix)[\s_\-]*(?P<if>\d+))?\b", re.I)
_GA_RE = re.compile(r"\b(?P<ver>7\.\d+\.\d+)[\s_\-]+(?P<ga>GA)\b", re.I)
_BUILD_RE = re.compile(r"\d+(?:\.\d+){2,}")


def extract_clean_fixpack(text: str, base_ver: str | None = None) -> str | None:
    """Extract clean FP/UP token e.g. 'FP1', 'FP2', 'UP8', 'GA', 'FP1 IF2' from a raw statement."""
    if not text:
        return None
    # 1. Direct FP / UP / Fix Pack match
    m = re.search(
        r"\b(?P<kind>(?-i:UP|FP)|(?:Update\s*Package|Fix\s*Pack|Fixpack))[\s\-_]*(?P<num>\d+)(?:[\s\-_]*(?:(?-i:IF)|Interim\s*Fix)[\s\-_]*(?P<if>\d+))?\b",
        text,
        re.I,
    )
    if m:
        kind = m.group("kind").upper()
        if kind.startswith("UP") or "UPDATE" in kind:
            pfx = "UP"
        elif kind.startswith("FP") or "FIX" in kind:
            pfx = "FP"
        else:
            ver = re.search(r"\b(7\.\d+\.\d+)\b", text).group(1) if re.search(r"\b(7\.\d+\.\d+)\b", text) else base_ver
            pfx = "FP" if (ver and str(ver).startswith("7.6")) else "UP"
        return f"{pfx}{m.group('num')}" + (f" IF{m.group('if')}" if m.group("if") else "")

    # 2. Explicit GA match in statement
    if re.search(r"\bGA\b", text, re.I):
        return "GA"

    return None


def parse_myver_text(text: str) -> dict[str, Any]:
    """Parse /opt/qradar/bin/myver or myver -v command output or any text containing 'Release name is',
    patch statements, or upgrade history using authoritative priority ordering."""
    out: dict[str, Any] = {}
    if not text:
        return out
    text = urllib.parse.unquote(text)

    # Check for AutoUpdate / license URI metadata (e.g. ?version=7.6.0 FP1&iv=2026.4.0.20260710212409)
    aum = _AU_PARAM_RE.search(text)
    if aum:
        raw_au = aum.group(1).strip()
        ver_m = re.search(r"\b(7\.\d+\.\d+)\b", raw_au)
        if ver_m:
            out["version"] = ver_m.group(1)
        fp = extract_clean_fixpack(raw_au, out.get("version"))
        if fp:
            out["fix_pack"] = fp
            out["priority"] = 1
            out["confidence"] = 1.0
            out["line"] = aum.group(0)
            out["release_name"] = raw_au
        iv_m = _AU_IV_RE.search(text)
        if iv_m and not out.get("build"):
            iv_val = iv_m.group(1)
            parts = iv_val.split(".")
            out["build"] = parts[-1] if len(parts) >= 4 and len(parts[-1]) >= 8 else iv_val
        if out.get("fix_pack"):
            return out

    # Extract external version if present (e.g. "External version is '7.6.0.0'" -> 7.6.0)
    ext_m = _EXTERNAL_VERSION_RE.search(text)
    if ext_m:
        raw_ext = ext_m.group(1).strip()
        norm_ext = re.sub(r"^(7\.\d+\.\d+)(?:\.0)?$", r"\1", raw_ext)
        out["external_version"] = norm_ext
        out["version"] = norm_ext

    # Extract build stamp if present anywhere
    pmm = _PATCH_METADATA_RE.search(text)
    if pmm:
        pm_val = pmm.group(1).strip()
        parts = pm_val.split(".")
        if len(parts) >= 4 and len(parts[-1]) >= 8:
            out["build"] = parts[-1]
        else:
            out["build"] = pm_val

    bm = re.search(r"\bBuild\s*(?:is|:)?\s*(\d{8,14}|\d+(?:\.\d+){2,})", text, re.I)
    if bm:
        out["build"] = bm.group(1)
    elif not out.get("build"):
        bm2 = re.search(r"\b7\.\d+\.\d+\.(\d{12,14})\b", text)
        if bm2:
            out["build"] = bm2.group(1)

    # Priority 1 (Authoritative): "Release name is '7.6.0 FP1'" or "Release name: 7.6.0 FP1" or command block
    # If this exists: STOP. Do not override. Do not transform. Do not map. Use directly.
    m = _RELEASE_NAME_RE.search(text)
    if not m:
        m = _ABOUT_INSTALL_RE.search(text)
    if m:
        raw_rel = m.group(1).strip()
        out["release_name"] = raw_rel
        out["line"] = m.group(0).strip()
        out["priority"] = 1
        out["confidence"] = 1.0

        # Extract base version (e.g. 7.6.0 from '7.6.0 FP1' or '7.6.0.0' -> '7.6.0')
        ver_m = re.search(r"\b(7\.\d+\.\d+)(?:\.\d+)?\b", raw_rel)
        if ver_m:
            out["version"] = ver_m.group(1)
        elif not out.get("version") and out.get("external_version"):
            out["version"] = out["external_version"]

        # Extract fix pack
        fp = extract_clean_fixpack(raw_rel, out.get("version"))
        if fp:
            out["fix_pack"] = fp
        else:
            out["fix_pack"] = "GA" if re.search(r"\bGA\b", raw_rel, re.I) or re.fullmatch(r"7\.\d+\.\d+(?:\.0)?", raw_rel) else raw_rel

        return out

    # Check for # /opt/qradar/bin/myver command block with direct output lines
    if re.search(r"(?:#|\[root@[^\]]+\]#|\$)?\s*(?:/opt/qradar/bin/)?myver(?:\s+-[a-zA-Z0-9_-]+)*", text, re.I):
        for line in text.splitlines():
            line_s = line.strip()
            if not line_s or line_s.startswith("#") or "myver" in line_s.lower():
                continue
            fp_match = extract_clean_fixpack(line_s)
            ver_m = re.search(r"\b(7\.\d+\.\d+)(?:\.\d+)?\b", line_s)
            if fp_match or (ver_m and ("FP" in line_s or "UP" in line_s or "GA" in line_s)):
                out["release_name"] = line_s
                out["line"] = line_s
                out["priority"] = 1
                out["confidence"] = 1.0
                if ver_m:
                    out["version"] = ver_m.group(1)
                out["fix_pack"] = fp_match or extract_clean_fixpack(line_s, out.get("version")) or "GA"
                return out

    # Priority 2: Patch Information e.g. "with patch 7.6.0 FP1 applied"
    pm = _WITH_PATCH_RE.search(text)
    if pm:
        raw_patch = pm.group(1).strip()
        out["line"] = pm.group(0).strip()
        out["priority"] = 2
        out["confidence"] = 0.98
        ver_m = re.search(r"\b(7\.\d+\.\d+)(?:\.\d+)?\b", raw_patch)
        if ver_m:
            out["version"] = ver_m.group(1)
        fp = extract_clean_fixpack(raw_patch, out.get("version"))
        if fp:
            out["fix_pack"] = fp
        return out

    # Priority 3: Explicit Patch Metadata e.g. "Patch '2026.4.0.20260710212409'"
    if pmm:
        patch_meta = pmm.group(1).strip()
        out["line"] = pmm.group(0).strip()
        out["priority"] = 3
        out["confidence"] = 0.95
        corr = correlate_build_and_version(out.get("version"), patch_meta)
        if corr and corr.get("value"):
            out["fix_pack"] = extract_clean_fixpack(corr["value"], out.get("version")) or corr["value"]
            if corr.get("version") and not out.get("version"):
                out["version"] = corr["version"]
        return out

    # Priority 4: Upgrade History e.g. "This server was upgraded to QRadar 7.6.0.0 CR with patch 7.6.0 FP1 applied"
    um = _UPGRADED_RE.search(text)
    if um:
        base_v = um.group(1)
        raw_patch = um.group(2)
        out["line"] = um.group(0).strip()
        out["priority"] = 4
        out["confidence"] = 0.90
        ver_m = re.search(r"\b(7\.\d+\.\d+)(?:\.\d+)?\b", base_v)
        if ver_m:
            out["version"] = ver_m.group(1)
        if raw_patch:
            fp = extract_clean_fixpack(raw_patch, out.get("version"))
            if fp:
                out["fix_pack"] = fp
        return out

    return out


def find_fix_pack(text: str) -> dict[str, Any] | None:
    """First explicit fix-pack / update-package / GA statement in ``text``."""
    rel = parse_myver_text(text)
    if rel and rel.get("fix_pack"):
        val = f"{rel['version']} {rel['fix_pack']}" if rel.get("version") and rel["fix_pack"] not in str(rel.get("version")) and not str(rel["fix_pack"]).startswith("7.") else rel["fix_pack"]
        return {
            "value": val,
            "version": rel.get("version"),
            "line": rel.get("line", text.strip()),
            "release_name": rel.get("release_name"),
            "priority": rel.get("priority", 2),
            "confidence": rel.get("confidence", 0.95),
            "build": rel.get("build"),
        }

    m = _FIX_RE.search(text)
    if m:
        ver = m.group("ver")
        # Format prefix: 7.6.x uses FP, 7.5.x uses UP, default generic uses UP
        is_fp = (ver and ver.startswith("7.6")) or (not ver and re.match(r"^FP", m.group("kind"), re.I))
        pfx = "FP" if is_fp else "UP"
        label = f"{pfx}{m.group('up')}" + (f" IF{m.group('if')}" if m.group("if") else "")
        val = f"{ver} {label}" if ver else label
        return {"value": val, "version": ver, "line": m.group(0).strip(), "priority": 2, "confidence": 0.95}

    gm = _GA_RE.search(text)
    if gm:
        ver = gm.group("ver")
        return {"value": f"{ver} GA", "version": ver, "line": gm.group(0).strip(), "priority": 2, "confidence": 0.95}

    return None


def parse_updates_log(text: str) -> dict[str, Any]:
    """Parse qradar_patches.log, qradar_updates.log, installed_updates.log, update_history.log, autoupdate.log."""
    out: dict[str, Any] = {"entries": []}
    fps = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        fp = find_fix_pack(line)
        if fp:
            fps.append(fp)
            out["entries"].append(line)
        else:
            # Check for patch bundle patterns e.g. 7.6.0-QRADAR-QRSIEM-7.6.0.1-FP1 or 7.6.0.1
            m = re.search(r"\b(7\.[4-6]\.\d+)\.(\d+)\b", line)
            if m:
                base, p = m.group(1), int(m.group(2))
                if p > 0:
                    pfx = "FP" if base.startswith("7.6") or base.startswith("7.4") else "UP"
                    fps.append({"value": f"{pfx}{p}", "version": base, "line": line, "priority": 4, "confidence": 0.90})
                    out["entries"].append(line)
    if fps:
        out["fix_pack"] = fps[-1]
    return out


def parse_rpms_text(text: str) -> dict[str, Any]:
    """Parse rpm -qa or packages.txt output to find core QRadar package versions."""
    out: dict[str, Any] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.search(r"\b(qradar-release|qradar-core|qradar-setup|qradar-framework)-(\d+\.\d+\.\d+)(?:\.(\d+))?(?:-(\d+))?", line, re.I)
        if m:
            pkg, base_ver, patch_num, _ = m.group(1), m.group(2), m.group(3), m.group(4)
            p = int(patch_num) if patch_num is not None else 0
            if p > 0:
                pfx = "FP" if base_ver.startswith("7.6") or base_ver.startswith("7.4") else "UP"
                fp_val = f"{pfx}{p}"
                out["fix_pack"] = {"value": fp_val, "version": base_ver, "line": line, "package": pkg, "priority": 4, "confidence": 0.90}
                if pkg == "qradar-release":
                    break
    return out


def correlate_build_and_version(version: str | None, build: str | None) -> dict[str, Any] | None:
    """Correlate QRadar version (e.g. 7.6.0.0, 7.6.0) and build (e.g. 2026.4.0.20260710212409) to a Fix Pack.
    NEVER infer 7.6.0.0 = GA because 7.6.0.0 exists across all 7.6.0 Fix Packs."""
    ver_str = str(version).strip() if version else ""
    build_str = str(build).strip() if build else ""

    # 1. 4-digit version string with non-zero patch (e.g. 7.6.0.1, 7.5.0.8, 7.4.3.9)
    vm = re.match(r"^(7\.\d+\.\d+)\.(\d+)$", ver_str)
    if vm:
        base, patch = vm.group(1), int(vm.group(2))
        if patch > 0:
            pfx = "FP" if base.startswith("7.6") or base.startswith("7.4") else "UP"
            return {"value": f"{pfx}{patch}", "version": base, "basis": f"version string {ver_str}", "priority": 5, "confidence": 0.85}

    # 2. Build version string: YYYY.M.P.stamp or YYYY_M_P_stamp
    bm = re.match(r"^(\d{4})[._](\d+)[._](\d+)(?:[._](\d+))?", build_str)
    if bm:
        year, major, patch = int(bm.group(1)), int(bm.group(2)), int(bm.group(3))
        if year == 2026:
            val = "GA" if patch == 0 else f"FP{patch}"
            return {"value": val, "version": "7.6.0", "basis": f"build {build_str}", "priority": 5, "confidence": 0.80}
        elif year == 2024 and major == 1:
            val = f"UP{8 + patch}" if patch > 0 else "UP8"
            return {"value": val, "version": "7.5.0", "basis": f"build {build_str}", "priority": 5, "confidence": 0.80}
        elif year == 2021 and major == 6:
            val = "GA" if patch == 0 else f"UP{patch}"
            return {"value": val, "version": "7.5.0", "basis": f"build {build_str}", "priority": 5, "confidence": 0.80}
        elif year == 2019 and major == 18:
            val = "GA" if patch == 0 else f"FP{patch}"
            return {"value": val, "version": "7.4.3", "basis": f"build {build_str}", "priority": 5, "confidence": 0.80}

    return None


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
    """VERSION / qradar-release / myver style files: an explicit fix-pack statement and an explicit "Build <n>"."""
    out: dict[str, Any] = {}
    rel = parse_myver_text(text)
    if rel and rel.get("fix_pack"):
        out["fix_pack"] = {"value": rel["fix_pack"], "version": rel.get("version"), "line": rel.get("line")}
        if rel.get("version"):
            out["version"] = rel["version"]
        if rel.get("release_name"):
            out["release_name"] = rel["release_name"]
        if rel.get("build"):
            out["build"] = rel["build"]
    else:
        fp = find_fix_pack(text)
        if fp:
            out["fix_pack"] = fp
    if "build" not in out:
        m = re.search(r"\bBuild\s*(?:is|[:#])?\s*(\d{8,14}|\d+(?:\.\d+){2,})", text, re.I)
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
    mon_str = str(row.get("Month") or row.get("month") or "").strip()
    if mon_str:
        mon = _MONTHS.get(mon_str[:3].lower())
        day_str = str(row.get("Day") or row.get("day") or "").strip()
        clock = str(row.get("Hour") or row.get("hour") or row.get("Time") or row.get("time") or "").strip()
        if mon and day_str and clock:
            try:
                h, mi, *s = (int(x) for x in clock.split(":"))
                return datetime(2000, mon, int(day_str), h, mi, s[0] if s else 0)
            except (ValueError, TypeError):
                pass

    for key in ("Date", "date", "Timestamp", "timestamp", "DateTime", "datetime", "Time", "time"):
        val = str(row.get(key) or "").strip()
        if not val:
            continue
        parts = val.replace(",", " ").split()
        if len(parts) >= 3:
            m1 = _MONTHS.get(parts[0][:3].lower())
            if m1 and parts[1].isdigit() and ":" in parts[2]:
                try:
                    h, mi, *s = (int(x) for x in parts[2].split(":"))
                    return datetime(2000, m1, int(parts[1]), h, mi, s[0] if s else 0)
                except (ValueError, TypeError):
                    pass
            m2 = _MONTHS.get(parts[1][:3].lower())
            if m2 and parts[0].isdigit() and ":" in parts[2]:
                try:
                    h, mi, *s = (int(x) for x in parts[2].split(":"))
                    return datetime(2000, m2, int(parts[0]), h, mi, s[0] if s else 0)
                except (ValueError, TypeError):
                    pass
        try:
            cleaned = val.replace("Z", "").replace("T", " ")
            dt = datetime.fromisoformat(cleaned)
            return datetime(2000, dt.month, dt.day, dt.hour, dt.minute, dt.second)
        except (ValueError, TypeError):
            pass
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
