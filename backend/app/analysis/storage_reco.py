"""Evidence-driven storage recommendations.

A notification title ("Disk capacity threshold exceeded") says *that* a filesystem crossed a threshold, never *which*
one.  The right action depends entirely on the filesystem: a full ``/store`` is an Ariel retention problem, a full
``/var/log`` is a log-growth problem and a mounted ISO at 100 % is not a problem at all.  Recommending from the title
alone therefore produces confident but wrong advice.  This module replaces title -> template matching with:

    Notification -> Evidence collection -> Affected object discovery -> Root cause -> Context validation -> Recommendation

* **Evidence** - notification text, ``df`` (size/used/use%), ``mount`` output (device, fstype), the filesystem usage
  trend over the bundle window and the host inventory.
* **Affected object** - the filesystem named by the notification; when the text names none, the filesystems on the
  reporting host that are at or above the QRadar disk-sentry warning threshold (90 %).
* **Validation layer** - every candidate recommendation is checked against the affected filesystem; Ariel retention,
  Data Node and capacity-expansion advice survives only for ``/store``.  Removed candidates are kept for audit.
* **Confidence** - every recommendation carries a confidence and the reason it was made.

Everything here is pure (dicts in, dicts out, JSON-serialisable) so it can be used by the notification analyser, the
performance analyser, the findings engine and the reports without importing any of them.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable

WARN_PCT = 90.0      # IBM disk sentry: "Disk usage exceeded warning threshold" (QRadar not affected yet)
MAX_PCT = 95.0       # IBM disk sentry: "Disk usage exceeded max threshold" (collection / search processes are shut down)
DISCOVERY_TOLERANCE = 5.0   # percentage points allowed between the % in the notification text and df when narrowing candidates

_SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
_PCT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_CONF_SUFFIX_RE = re.compile(r"\s*\(Confidence: \d+% - [^)]*\)\s*$")


def _norm(mount: str) -> str:
    return (mount.rstrip("/") or "/") if mount else "/"


def _hr(b: Any) -> str | None:
    if b is None:
        return None
    b = float(b)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or unit == "TB":
            return f"{int(b)} B" if unit == "B" else f"{b:.1f} {unit}"
        b /= 1024
    return None


# --------------------------------------------------------------------------- classification
RULE_NAMES: dict[str, str] = {
    "removable": "Mounted Media Rule", "store": "QRadar Data Filesystem Rule (/store)", "storetmp": "Staging Filesystem Rule (/storetmp)",
    "var_log": "Logging Filesystem Rule (/var/log)", "transient": "Search Data Filesystem Rule (/transient)", "root": "Root Filesystem Rule (/)",
    "audit": "Audit Filesystem Rule", "tmp": "Temporary Filesystem Rule", "opt": "Application Filesystem Rule", "home": "Home Filesystem Rule",
    "usr": "Operating System Filesystem Rule", "var": "Variable Data Filesystem Rule", "boot": "Boot Filesystem Rule", "recovery": "Recovery Filesystem Rule",
}
_REMOVABLE_FS = {"iso9660", "udf", "cdfs", "squashfs"}          # optical / ISO images and read-only snap images
_OPTICAL_DEV = re.compile(r"^/dev/(sr\d+|scd\d+|cdrom\d*|dvd\d*)$")
_LOOP_DEV = re.compile(r"^/dev/loop\d+$")
_REMOVABLE_PATH = re.compile(r"^/(media|run/media|snap)(/|$)")
_ISO_MOUNT_PATH = re.compile(r"^/(mnt|mnt/[^/]+)/(cd-?rom|dvd|iso|install(ation)?[-_ ]?media|vmware-?tools|vboxadditions)$", re.I)   # guest-tools / install ISOs
_OPTICAL_NAME = re.compile(r"cd-?rom|dvd|iso|optical|(^|/)sr\d|snap", re.I)
_PREFIX_PROFILES: tuple[tuple[str, str], ...] = (
    ("/var/log/audit", "audit"), ("/var/log", "var_log"), ("/storetmp", "storetmp"), ("/store/transient", "transient"),
    ("/transient", "transient"), ("/store", "store"), ("/var/tmp", "tmp"), ("/tmp", "tmp"), ("/opt", "opt"), ("/home", "home"),
    ("/usr", "usr"), ("/boot", "boot"), ("/recovery", "recovery"), ("/var", "var"),
)

# QRadar filesystem rules: profile -> (tier, label, what lives there, severity ceiling).  The ceiling is the most severe rating the
# filesystem may produce however full it is (None = no ceiling).  Tier 4 filesystems are informational by default.
TIERS: dict[int, str] = {1: "Tier 1 - critical QRadar filesystem", 2: "Tier 2 - important", 3: "Tier 3 - low risk, assessed independently",
                         4: "Tier 4 - ignored by default"}
FILESYSTEM_RULES: dict[str, dict[str, Any]] = {
    "store": {"tier": 1, "role": "Ariel events and flows, search data, applications and backups", "ceiling": None},
    "var_log": {"tier": 1, "role": "QRadar, Tomcat, hostcontext and service logging", "ceiling": None},
    "transient": {"tier": 1, "role": "Ariel search results and transient query data", "ceiling": None},
    "root": {"tier": 1, "role": "operating system, PostgreSQL, Tomcat, hostcontext and updates", "ceiling": None},
    "storetmp": {"tier": 1, "role": "staged update packages and temporary deployment files", "ceiling": "high"},
    "audit": {"tier": 2, "role": "auditd records", "ceiling": "high"},
    "opt": {"tier": 2, "role": "QRadar and third-party software", "ceiling": "high"},
    "home": {"tier": 2, "role": "user home directories", "ceiling": "high"},
    "usr": {"tier": 2, "role": "operating system programs and libraries", "ceiling": "high"},
    "var": {"tier": 2, "role": "variable system data", "ceiling": "high"},
    "boot": {"tier": 2, "role": "kernel and boot loader", "ceiling": "high"},
    "tmp": {"tier": 3, "role": "temporary files", "ceiling": "medium"},
    "recovery": {"tier": 3, "role": "appliance recovery partition", "ceiling": "medium"},
    "other": {"tier": 3, "role": "not a QRadar-managed partition", "ceiling": "medium"},
    "removable": {"tier": 4, "role": "mounted installation media / ISO image / loop device", "ceiling": "info"},
}


def classify_mount(mount: str, device: str | None = None, fstype: str | None = None) -> tuple[str, int, str]:
    """(profile, confidence 0-100, basis).  Removable media is recognised from the strongest evidence available:
    filesystem type (mount output) > device node (df) > mount-point name."""
    m = _norm(mount)
    fstype = (fstype or "").lower()
    if fstype in _REMOVABLE_FS:
        return "removable", 100, f"filesystem type {fstype} (read-only optical / ISO image)"
    if device and _OPTICAL_DEV.match(device):
        return "removable", 100, f"device {device} is optical media"
    if device and _LOOP_DEV.match(device):
        return "removable", 90, f"backed by loop device {device} (mounted image file)"
    if _ISO_MOUNT_PATH.match(m):
        return "removable", 90, "mount point name indicates an installation / guest-tools ISO"
    if _REMOVABLE_PATH.match(m):
        if _OPTICAL_NAME.search(m):
            return "removable", 100, "mount point name indicates optical media / ISO"
        return "removable", 80, "mounted under /media or /run/media (removable or externally attached volume)"
    if m == "/":
        return "root", 100, "root filesystem"
    for prefix, profile in _PREFIX_PROFILES:
        if m == prefix or m.startswith(prefix + "/"):
            return profile, 100, f"mount point {prefix}"
    return "other", 100, "mount point is not a QRadar-managed partition"


# --------------------------------------------------------------------------- knowledge: per-profile root cause, impact, recommendations
# recommendation tuples: (text, base confidence, minimum usage % at which it applies).  "{m}" is replaced by the mount point.
_RECO: dict[str, list[tuple[str, int, float]]] = {
    "store": [
        ("Review Ariel retention buckets (Admin > Data Retention) and reduce retention for low-value log sources and categories.", 95, 0),
        ("Review event retention and flow retention separately; find which of /store/ariel/events or /store/ariel/flows dominates (du -shx /store/ariel/* | sort -h).", 90, 0),
        ("Check /store partitions and other consumers: du -shx /store/* | sort -h (backup, tmp and application data also live here).", 90, 0),
        ("Review Data Node usage and rebalancing if Data Nodes are deployed.", 80, 0),
        ("If retention cannot be reduced, expand the /store volume (LVM) or add a Data Node.", 85, 85.0),
        ("Urgent: manually remove the oldest data under /store/ariel (those events can no longer be searched) so usage falls below 92% and QRadar restarts collection.", 90, MAX_PCT),
    ],
    "var_log": [
        ("Review large log files: du -sh /var/log/* | sort -h.", 95, 0),
        ("Check qradar.log and qradar.error growth and the rate of repeated errors.", 90, 0),
        ("Review debug logging that may have been left enabled and return it to the default level.", 85, 0),
        ("Rotate logs (logrotate) and compress or archive old logs.", 90, 0),
        ("Clear obsolete logs (old rotated or compressed logs) after archiving anything required.", 85, 0),
    ],
    "audit": [
        ("Review auditd log size and rotation settings (max_log_file, num_logs, max_log_file_action in /etc/audit/auditd.conf).", 95, 0),
        ("Identify the largest audit logs: ls -lhS /var/log/audit | head.", 90, 0),
        ("Archive and remove obsolete rotated audit logs in line with your audit log policy.", 85, 0),
    ],
    "tmp": [
        ("Review temporary files: du -sh {m}/* | sort -h.", 95, 0),
        ("Review application temporary data written by services and apps.", 85, 0),
        ("Review failed or interrupted updates that left files behind.", 80, 0),
        ("Clean temporary content that is no longer in use.", 90, 0),
    ],
    "storetmp": [
        ("Review retained updates in /storetmp.", 95, 0),
        ("Review temporary deployment files.", 90, 0),
        ("Review staged RPM content.", 90, 0),
        ("Clean old package files once no update or deployment is in progress.", 90, 0),
    ],
    "transient": [
        ("Review saved and long-running search results held in {m} (Log Activity > Search > Manage Search Results).", 90, 0),
        ("Delete obsolete saved search results and cancel stale searches.", 85, 0),
    ],
    "removable": [
        ("No action required: a mounted ISO or installation medium is read-only and reports 100% used by design; it is separate from QRadar event and flow storage.", 100, 0),
        ("Verify the mounted media on {m} is expected (mount | grep {m}).", 100, 0),
        ("Ignore {m} for storage planning.", 95, 0),
        ("If the media is no longer needed, unmount it (umount {m}) and eject or detach the virtual ISO.", 90, 0),
    ],
    "root": [
        ("Remove old debug output and patch files from the / filesystem.", 95, 0),
        ("Identify the largest consumers on the root filesystem: du -xh --max-depth=1 / | sort -h.", 90, 0),
        ("Check for core dumps and leftover installation media or update files stored on /.", 80, 0),
    ],
    "usr": [("Identify the largest consumers under /usr: du -shx /usr/* | sort -h.", 90, 0),
            ("Check for unexpected software or leftover packages installed outside the supported QRadar procedure.", 80, 0)],
    "opt": [("Identify the largest consumers under /opt: du -shx /opt/* | sort -h.", 90, 0),
            ("Remove leftover installation or upgrade files from /opt once they are confirmed unused.", 80, 0)],
    "home": [("Review user home directories for large files (archives, ISOs, get_logs bundles): du -shx /home/* | sort -h.", 90, 0),
             ("Remove or relocate files that are not needed on the appliance.", 85, 0)],
    "boot": [("Identify what occupies /boot (du -shx /boot/*).", 90, 0),
             ("Remove superseded kernel images only through the supported OS package procedure.", 80, 0)],
    "var": [("Identify the largest directories under /var: du -shx /var/* | sort -h.", 90, 0),
            ("Treat /var/log and /var/tmp separately if one of them dominates.", 80, 0)],
    "recovery": [("Identify what occupies {m}: du -shx {m}/* | sort -h.", 90, 0)],
    "other": [("Identify the largest consumers on {m}: du -shx {m}/* | sort -h.", 85, 0),
              ("Confirm the purpose and owner of {m} before deleting anything; it is not a QRadar-managed partition.", 85, 0)],
}

_ROOT_CAUSE: dict[str, str] = {
    "store": "Data under /store (Ariel events and flows, backups, application data) occupies {pct} of the filesystem; retention settings or data growth are outpacing capacity.",
    "var_log": "Log files under /var/log occupy {pct} of the filesystem. Likely causes are qradar.log / qradar.error growth, debug logging left enabled or log rotation not keeping up.",
    "audit": "Audit logs under /var/log/audit occupy {pct} of the filesystem; auditd rotation limits are probably too high or rotation is not occurring.",
    "tmp": "Temporary files under {m} occupy {pct} of the filesystem, typically application temporary data or leftovers from failed updates.",
    "storetmp": "/storetmp, which stages update packages and temporary deployment files, is {pct} full; retained updates and old package files are the usual cause.",
    "transient": "Search result data on {m} occupies {pct} of the filesystem; saved or long-running Ariel searches are the usual cause.",
    "removable": "Mounted installation media (read-only ISO / loop image) fills the filesystem by design; this is expected behaviour, not data growth.",
    "usr": "{m} is {pct} full; the largest consumer has not been identified from the bundle.",
    "root": "The root filesystem is {pct} full, usually debug output, patch files, core dumps or leftover installation files stored on /.",
    "opt": "{m} is {pct} full; the largest consumer under it has not been identified from the bundle.",
    "home": "{m} is {pct} full, usually files copied to user home directories.",
    "boot": "{m} is {pct} full.",
    "var": "{m} is {pct} full; the largest subdirectory has not been identified from the bundle.",
    "recovery": "{m} is {pct} full.",
    "other": "{m} is {pct} full. It is not a QRadar-managed partition, so no QRadar-specific cause can be derived from the bundle.",
}

_BEST_PRACTICE: dict[str, str] = {
    "store": "IBM recommends keeping /store below 80% with retention aligned to compliance; never run above 90% as the 95% hard stop halts event collection and searches.",
    "var_log": "Keep /var/log below 80%, keep debug logging temporary and make sure log rotation runs; QRadar keeps running at 100% but log data may not be written.",
    "audit": "Size auditd rotation (max_log_file x num_logs) to fit /var/log/audit with at least 20% headroom.",
    "tmp": "Keep temporary directories clean; investigate any application that leaves files behind.",
    "storetmp": "Remove staged update packages after a successful install and keep /storetmp below 80%.",
    "transient": "Delete saved search results that are no longer needed and avoid long-running unbounded searches.",
    "removable": "Detach installation media after install or upgrade and keep removable media unmounted on production hosts.",
    "root": "Keep the root filesystem below 80%; debug output and patch files do not belong on /.",
}
_DEFAULT_BEST_PRACTICE = "Keep every monitored partition below 80% and review the largest consumers before they reach the 90% warning threshold."


def _impact(profile: str, pct: float | None, mount: str) -> tuple[str, str, str, str]:
    """(level, impact text, business impact, basis).  Levels: Low / Medium / High / Critical."""
    p = pct if pct is not None else 0.0
    if profile == "removable":
        return ("Low", f"Low risk. {mount} is read-only mounted media, separate from QRadar data storage; expected behaviour for a mounted ISO.",
                "None - event collection and searches are unaffected.", "Read-only media is not a QRadar data partition.")
    if profile == "var_log":
        lvl = "High" if p >= MAX_PCT else "Medium"
        return (lvl, "QRadar keeps running when /var/log reaches 100%, but log data may not be written, which can affect QRadar startup processes and components.",
                "Loss of diagnostic logging and a risk of failed service restarts.", "IBM: Verifying disk usage levels (/var/log keeps operating at 100%).")
    if profile == "audit":
        return ("Medium", "Audit records may stop being written or the audit daemon may suspend when /var/log/audit is full.",
                "Possible audit-evidence gap on the appliance.", "auditd behaviour when its log partition is full.")
    if profile in ("store", "storetmp", "transient", "root", "opt", "home", "usr", "var"):
        if p >= MAX_PCT:
            return ("Critical", f"{mount} is at {p:.0f}%: at 95% QRadar shuts down data collection and search processes to protect the file system; collection resumes only after usage falls below 92%.",
                    "Event and flow collection outage and loss of search until space is freed.", "IBM: Disk usage exceeded max threshold.")
        if p >= WARN_PCT:
            return ("High", f"{mount} is above the 90% warning threshold; QRadar is not yet affected but data collection is shut down at 95%.",
                    "Imminent risk of an event collection outage.", "IBM: Disk usage exceeded warning threshold.")
        return ("Medium", f"{mount} is filling up; QRadar is not yet affected but the 90% warning and 95% shutdown thresholds are approaching.",
                "Capacity risk if growth continues.", "IBM: Disk usage system notifications.")
    if profile == "tmp":
        return ("Medium", f"Updates, deployments and services that need temporary space on {mount} can fail while it is full.", "Failed maintenance operations.", "Temporary-space dependency.")
    return ("Medium" if p >= WARN_PCT else "Low", f"{mount} is {p:.0f}% full; the effect on QRadar cannot be derived because it is not a QRadar-managed partition.",
            "Depends on what uses the filesystem.", "Not a QRadar-managed partition.")


# --------------------------------------------------------------------------- validation layer
_STORE_ONLY_RE = re.compile(r"\bariel\b|\bretention\b|data[ -]?nodes?\b|\bexpand\b.*\b(storage|volume|/store)\b|\badd\b.*\bstorage\b|\blvm\b", re.I)


def validate(text: str, profile: str, mount: str) -> str | None:
    """None when *text* is valid for the affected filesystem, otherwise the reason it must be removed.
    Ariel retention, Data Node and capacity-expansion advice is only valid when the affected filesystem is /store."""
    if profile != "store" and not text.startswith("No ") and _STORE_ONLY_RE.search(text):
        return f"applies only to /store, but the affected filesystem is {mount}"
    return None


def sanitize(texts: Iterable[str], mount: str, profile: str | None = None) -> tuple[list[str], list[dict[str, str]]]:
    """Safety net for any recommendation source (KB template, extra advice): (kept, removed-with-reason)."""
    prof = profile or classify_mount(mount)[0]
    kept: list[str] = []
    removed: list[dict[str, str]] = []
    for t in texts:
        why = validate(t, prof, mount)
        if why:
            removed.append({"text": t, "reason": why})
        else:
            kept.append(t)
    return kept, removed


def classification(profile: str, pconf: int, pbasis: str, mount: str, device: str | None, fstype: str | None, options: str | None) -> dict[str, Any]:
    """The consultant's checklist for one filesystem: importance, expected / temporary / read-only, whether IBM ignores it and whether it can hurt QRadar."""
    rule = FILESYSTEM_RULES.get(profile, FILESYSTEM_RULES["other"])
    opts = {o.strip() for o in (options or "").split(",")}
    removable = profile == "removable"
    read_only = removable or "ro" in opts
    return {"profile": profile, "tier": rule["tier"], "tier_label": TIERS[rule["tier"]], "role": rule["role"], "ceiling": rule["ceiling"],
            "rule": RULE_NAMES.get(profile, "Unmanaged Filesystem Rule"),
            "important_to_qradar": rule["tier"] == 1, "expected_when_full": removable, "temporary": removable or profile in ("tmp", "storetmp", "transient"),
            "read_only": read_only, "ibm_ignores": removable, "can_impact_qradar": rule["tier"] <= 2, "basis": pbasis, "confidence": pconf}


def justified_capacity_action(usage_pct: float | None, tr: dict[str, Any] | None) -> bool:
    """Data Node / capacity expansion is only justified by the capacity evidence: high utilisation or a trend that fills the volume soon."""
    return (usage_pct is not None and usage_pct >= 85.0) or bool(tr and tr.get("direction") == "rising" and tr.get("days_to_full") and tr["days_to_full"] <= 60)


def fmt_reco(r: dict[str, Any]) -> str:
    return f"{r['text']} (Confidence: {r['confidence']}% - {r['reason']})"


def plain(text: str) -> str:
    """A recommendation without its trailing confidence suffix (for tight table cells)."""
    return _CONF_SUFFIX_RE.sub("", text)


# --------------------------------------------------------------------------- trend
def trend(series: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    pts: list[tuple[float, float]] = []
    for p in series or []:
        try:
            pts.append((datetime.fromisoformat(str(p["ts"]).replace("Z", "+00:00")).timestamp(), float(p["use_pct"])))
        except (KeyError, TypeError, ValueError):
            continue
    pts.sort()
    if len(pts) < 3 or pts[-1][0] - pts[0][0] < 3600:
        return None
    days = (pts[-1][0] - pts[0][0]) / 86400.0
    delta = pts[-1][1] - pts[0][1]
    per_day = delta / days if days else 0.0
    direction = "rising" if delta >= 2 and per_day > 0 else "falling" if delta <= -2 else "stable"
    out: dict[str, Any] = {"first_pct": round(pts[0][1], 1), "last_pct": round(pts[-1][1], 1), "delta_pts": round(delta, 1), "days": round(days, 2),
                           "per_day_pts": round(per_day, 2), "direction": direction}
    if direction == "rising" and pts[-1][1] < 100:
        eta = (100 - pts[-1][1]) / per_day
        if eta <= 365:
            out["days_to_full"] = round(eta, 1)
    return out


# --------------------------------------------------------------------------- per-filesystem assessment
def assess_filesystem(*, host: str | None, mount: str, usage_pct: float | None, usage_source: str = "", row: dict[str, Any] | None = None,
                      mount_info: dict[str, Any] | None = None, series: list[dict[str, Any]] | None = None, as_of: str | None = None,
                      discovery: str | None = None, penalty: int = 0, penalty_why: Iterable[str] = ()) -> dict[str, Any]:
    """Evidence -> classification -> root cause -> impact -> validated, confidence-scored recommendations for ONE filesystem."""
    mount = _norm(mount)
    row, mi = row or {}, mount_info or {}
    device, fstype = mi.get("device") or row.get("filesystem") or None, mi.get("fstype") or None
    profile, pconf, pbasis = classify_mount(mount, device, fstype)
    tr = trend(series)
    pct_txt = f"{usage_pct:.0f}%" if usage_pct is not None else "full (usage not stated)"
    level, impact, business, ibasis = _impact(profile, usage_pct, mount)
    root = _ROOT_CAUSE[profile].format(m=mount, pct=pct_txt)
    if profile == "removable":
        root = (f"Mounted installation media detected: {mount} ({pbasis}) reports {pct_txt} used. A read-only mounted image is full by design; "
                "this is expected behaviour, not data growth.")
    if tr and tr["direction"] == "rising" and profile != "removable":
        root += f" Usage rose {tr['delta_pts']:.1f} points over {tr['days']:.1f} days ({tr['first_pct']:.0f}% to {tr['last_pct']:.0f}%)" + \
                (f"; at this rate it is full in about {tr['days_to_full']:.0f} days." if tr.get("days_to_full") else ".")

    observed: dict[str, Any] = {"host": host, "filesystem": mount, "usage_pct": usage_pct, "usage_source": usage_source or None, "device": device, "fstype": fstype,
                                "size": _hr(row.get("size_bytes")), "used": _hr(row.get("used_bytes")), "available": _hr(row.get("avail_bytes")), "as_of": as_of}
    observed = {k: v for k, v in observed.items() if v is not None}

    evidence: list[str] = []
    if usage_pct is not None:
        sz = f" ({_hr(row.get('used_bytes'))} of {_hr(row.get('size_bytes'))})" if row.get("size_bytes") else ""
        evidence.append(f"{usage_source or 'usage'}: {mount} is {usage_pct:.0f}% full{sz}" + (f" on {host}" if host else "") + (f" as of {as_of}" if as_of else "") + ".")
    if mi:
        evidence.append(f"mount: {mi.get('device', '?')} on {mount} type {mi.get('fstype', '?')} ({mi.get('options', '')}).")
    cls = classification(profile, pconf, pbasis, mount, device, fstype, mi.get("options"))
    evidence.append(f"{mount} classified as '{profile}' ({cls['tier_label']}): {pbasis}.")
    evidence.append(f"Rule triggered: {cls['rule']} -> severity ceiling {cls['ceiling'] or 'none'}; Critical is permitted only if the filesystem can impact QRadar operation "
                    f"({'yes' if cls['can_impact_qradar'] else 'no'}).")
    evidence.append(f"Context: role={cls['role']}; expected when full={'yes' if cls['expected_when_full'] else 'no'}; temporary={'yes' if cls['temporary'] else 'no'}; "
                    f"read-only={'yes' if cls['read_only'] else 'no'}; ignored by IBM disk sentry={'yes' if cls['ibm_ignores'] else 'no'}; can impact QRadar={'yes' if cls['can_impact_qradar'] else 'no'}.")
    if discovery:
        evidence.append(discovery)
    if tr:
        evidence.append(f"Trend over {tr['days']:.1f} days: {tr['first_pct']:.0f}% -> {tr['last_pct']:.0f}% ({tr['direction']}).")

    pen = penalty + (10 if usage_pct is None else 0)
    why_pen = list(penalty_why) + (["usage could not be established"] if usage_pct is None else [])
    recos: list[dict[str, Any]] = []
    removed: list[dict[str, str]] = []
    for text, base, min_pct in _RECO[profile]:
        if min_pct and (usage_pct is None or usage_pct < min_pct):
            continue
        if profile == "store" and re.search(r"data[ -]?node", text, re.I) and not justified_capacity_action(usage_pct, tr):
            continue
        text = text.replace("{m}", mount)
        bad = validate(text, profile, mount)
        if bad:
            removed.append({"text": text, "reason": bad})
            continue
        cap = pconf if profile == "removable" else 100
        conf = max(1, min(100, min(base, cap) - pen))
        reason = f"Affected filesystem={mount}" + (f"; {'; '.join(why_pen)}" if why_pen else "")
        recos.append({"text": text, "confidence": conf, "reason": reason})
    recos.sort(key=lambda r: -r["confidence"])

    return {"host": host, "mount": mount, "profile": profile, "profile_confidence": pconf, "profile_basis": pbasis, "observed": observed,
            "trend": tr, "root_cause": root, "impact_level": level, "impact": impact, "business_impact": business, "impact_basis": ibasis,
            "risk": f"{level} - {impact.split('. ')[0].rstrip('.')}." if profile != "removable" else "Low - expected behaviour for mounted ISO media; no effect on QRadar operation.",
            "best_practice": _BEST_PRACTICE.get(profile, _DEFAULT_BEST_PRACTICE), "recommendations": recos, "rejected": removed, "evidence": evidence,
            "description": (f"Mounted installation media or image ({mount}) is {pct_txt} used. A read-only ISO / loop / optical mount is always full and is not monitored as a QRadar data partition."
                            if profile == "removable" else
                            f"The {mount} filesystem ({cls['role']}) is {pct_txt} used and has crossed the QRadar disk usage threshold."),
            "classification": cls, "severity_cap": cls["ceiling"]}


def unresolved(host: str | None, reason: str) -> dict[str, Any]:
    """The notification names no filesystem and the bundle cannot establish one: say so instead of guessing."""
    return {"host": host, "mount": None, "profile": "unresolved", "profile_confidence": 0, "profile_basis": reason, "observed": {"host": host} if host else {},
            "trend": None, "root_cause": "The affected filesystem could not be determined: " + reason, "impact_level": "Undetermined",
            "impact": "Impact cannot be assessed until the affected filesystem is identified.", "business_impact": "Undetermined until the filesystem is identified.",
            "impact_basis": reason, "risk": "Undetermined.", "best_practice": _DEFAULT_BEST_PRACTICE, "rejected": [], "evidence": [reason], "severity_cap": None,
            "classification": None,
            "recommendations": [{"text": "Identify which filesystem crossed the threshold (df -h on the reporting host); no storage action is recommended until it is known.",
                                 "confidence": 70, "reason": "Affected filesystem not identified"}]}


# --------------------------------------------------------------------------- group-level assessment (notification -> objects)
def _usage_in(message: str) -> float | None:
    for m in _PCT_RE.finditer(message or ""):
        v = float(m.group(1))
        if 0 < v <= 100:
            return v
    return None


def _pseudo(row: dict[str, Any]) -> bool:
    return str(row.get("mount", "")).startswith(("/dev", "/sys", "/proc", "/run")) and not str(row.get("mount", "")).startswith("/run/media")


def assess_group(g: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """Assess one deduplicated storage notification against the bundle (``ctx`` is an :class:`app.analysis.dedupe.DedupeContext`)."""
    from app.analysis.dedupe import HostIndex            # local import: dedupe does not depend on this module

    msg = str(g.get("message") or g.get("title") or "")
    aff = g.get("affected") or {}
    names = [h for h in str(aff.get("host") or "").split(", ") if h]
    keys: list[str] = []
    for n in names:
        rec = ctx.hosts.canon(n)
        k = HostIndex.key_of(rec) if rec else None
        if k and k not in keys:
            keys.append(k)
    penalty, why = 0, []
    host_label = ", ".join(names) or None
    if not names and len(ctx.fs) == 1:
        keys, host_label = list(ctx.fs), next(iter(ctx.fs))
        penalty, why = 10, ["host inferred: the only host with df data in the bundle"]
    fs_by_host = {k: ctx.fs[k] for k in keys if k in ctx.fs}

    msg_pct = _usage_in(msg)
    named = [m for m in str(aff.get("filesystem") or "").split(", ") if m]
    discovery: dict[str, str] = {}
    if not named:
        cands: list[tuple[str, dict[str, Any]]] = []
        for k, fs in fs_by_host.items():
            cands += [(k, r) for r in fs["df"] if r.get("size_bytes") and not _pseudo(r) and (r.get("use_pct") or 0) >= WARN_PCT]
        if msg_pct is not None:
            narrowed = [c for c in cands if abs((c[1].get("use_pct") or 0) - msg_pct) <= DISCOVERY_TOLERANCE]
            cands = narrowed or cands
        # IBM's disk sentry does not watch removable media, so a threshold notification that names no filesystem is about a real partition when one qualifies
        real = [c for c in cands if classify_mount(c[1]["mount"], c[1].get("filesystem"), (fs_by_host[c[0]]["mounts"].get(c[1]["mount"]) or {}).get("fstype"))[0] != "removable"]
        if real and len(real) < len(cands):
            cands = real
        if not cands:
            where = f" on {host_label}" if host_label else ""
            return combine([unresolved(host_label, f"the notification text names no filesystem and df{where} shows none at or above the {WARN_PCT:.0f}% disk-sentry warning threshold"
                                       if fs_by_host else "the notification text names no filesystem and the bundle has no df output for the reporting host")])
        named = sorted({c[1]["mount"] for c in cands})
        why_disc = (f"Affected filesystem discovered from df: " + ("the only filesystem" if len(named) == 1 else f"one of {len(named)} filesystems")
                    + f" at or above {WARN_PCT:.0f}% on {host_label or 'the reporting host'}.")
        for m in named:
            discovery[m] = why_disc
        if len(named) > 1:
            penalty, why = penalty + 10, why + [f"{len(named)} filesystems are above {WARN_PCT:.0f}%, the notification does not say which one"]

    objs: list[dict[str, Any]] = []
    for m in named:
        row, minfo, series, as_of, hk = None, None, None, None, None
        for k, fs in fs_by_host.items():
            row = row or next((r for r in fs["df"] if _norm(r.get("mount", "")) == _norm(m)), None)
            if row and hk is None:
                hk = k
                minfo, series, as_of = fs["mounts"].get(m), fs["series"].get(m), fs.get("as_of")
        if row is not None and row.get("use_pct") is not None:
            pct, src = row["use_pct"], "df"
        else:
            row, pct, src = (row if row is not None and row.get("size_bytes") else None), msg_pct, "notification text"
        o = assess_filesystem(host=host_label, mount=m, usage_pct=pct, usage_source=src, row=row, mount_info=minfo, series=series, as_of=as_of,
                              discovery=discovery.get(m), penalty=penalty, penalty_why=why)
        if row is not None and msg_pct is not None and abs((row.get("use_pct") or 0) - msg_pct) > 2:
            o["evidence"].append(f"The notification text states {msg_pct:.0f}% while df shows {row.get('use_pct'):.0f}%; df is the newer or authoritative snapshot of the bundle.")
        objs.append(o)
    return combine(objs)


def combine(objs: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge one or more filesystem assessments into the result attached to a notification group."""
    if len(objs) == 1:
        o = objs[0]
        recos, rejected, root = o["recommendations"], o["rejected"], o["root_cause"]
    else:
        merged: dict[str, dict[str, Any]] = {}
        for o in objs:
            for r in o["recommendations"]:
                cur = merged.get(r["text"])
                if cur is None:
                    merged[r["text"]] = dict(r)
                elif cur["confidence"] < r["confidence"]:
                    cur.update(confidence=r["confidence"])
        recos = sorted(merged.values(), key=lambda r: -r["confidence"])
        rejected = [x for o in objs for x in o["rejected"]]
        root = " ".join(f"[{o['mount']}] {o['root_cause']}" for o in objs)
    order = ["Undetermined", "Low", "Medium", "High", "Critical"]
    top = max(objs, key=lambda o: order.index(o["impact_level"]) if o["impact_level"] in order else 0)
    caps = [o["severity_cap"] for o in objs]
    mounts = [o["mount"] for o in objs if o["mount"]]
    return {
        "mounts": mounts, "hosts": [h for h in {o["host"] for o in objs} if h], "objects": objs, "resolved": bool(mounts),
        "profiles": [o["profile"] for o in objs], "observed": objs[0]["observed"] if len(objs) == 1 else {"host": objs[0]["host"], "filesystems": [o["observed"] for o in objs]},
        "root_cause": root, "impact_level": top["impact_level"], "impact": top["impact"] if len(objs) == 1 else " ".join(f"[{o['mount']}] {o['impact']}" for o in objs),
        "business_impact": top["business_impact"], "risk": top["risk"], "best_practice": top["best_practice"],
        "description": top.get("description") if len(objs) == 1 else "", "recommendations": recos, "rejected": rejected, "evidence": [e for o in objs for e in o["evidence"]],
        "confidence": max((r["confidence"] for r in recos), default=0),
        "classification": [o["classification"] for o in objs if o.get("classification")],
        # the group may only be down-rated when EVERY affected filesystem is capped, and then to the most severe of the ceilings
        "severity_cap": max(caps, key=lambda c: -_SEV_RANK[c]) if caps and all(caps) else None,
    }


def finding_fields(res: dict[str, Any]) -> dict[str, Any]:
    """The fields of a finding / notification that are derived from an assessment result."""
    return {"root_cause": res["root_cause"], "impact": res["impact"], "business_impact": res["business_impact"], "risk": res["risk"],
            "best_practice": res["best_practice"], "recommendation": [fmt_reco(r) for r in res["recommendations"]],
            **({"description": res["description"]} if res.get("description") else {})}


def observation(res: dict[str, Any]) -> str:
    parts = []
    for o in res["objects"]:
        ob = o["observed"]
        if not o["mount"]:
            parts.append(o["root_cause"])
            continue
        if o["profile"] == "removable":
            parts.append("Mounted installation media detected.")
        s = f"{ob.get('filesystem')} is {ob['usage_pct']:.0f}% full" if ob.get("usage_pct") is not None else f"{ob.get('filesystem')} reported by QRadar"
        if ob.get("size"):
            s += f" ({ob.get('used')} of {ob['size']})"
        if ob.get("device"):
            s += f", device {ob['device']}"
        if ob.get("fstype"):
            s += f", type {ob['fstype']}"
        if ob.get("host"):
            s += f" on {ob['host']}"
        parts.append(s + ".")
    return " ".join(parts)


def cap_severity(sev: str, cap: str | None) -> str:
    return cap if cap and _SEV_RANK.get(sev, 5) < _SEV_RANK[cap] else sev
