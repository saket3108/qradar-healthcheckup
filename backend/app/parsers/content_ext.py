"""Content-extension inventory (Admin > Extensions Management) from content_package / content_localization / content_status.

The same extension appears once per version that was ever uploaded (old versions are UNINSTALLED), so the *current* state of a product is
the INSTALLED row when there is one, else the most recent row.  Applications and content extensions share this table; the App Framework
inventory (installed_application) is handled separately by :mod:`app.parsers.domain`.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.parsers.common import to_int

_DEFAULT_STATUS = {"1": "UPLOADED", "2": "UPLOADING", "3": "INSTALLED", "4": "INSTALLING", "5": "INSTALL_FAILED", "6": "UNINSTALLED", "7": "UNINSTALLING",
                   "8": "UNINSTALL_FAILED", "9": "NOT_INSTALLED", "10": "PREVIEWING", "11": "NONE", "12": "INSTALLED_WITH_ERROR", "13": "UNINSTALL_PREVIEWING"}
INSTALLED_STATES = {"INSTALLED", "INSTALLED_WITH_ERROR"}
FAILED_STATES = {"INSTALL_FAILED", "UNINSTALL_FAILED", "INSTALLED_WITH_ERROR"}
_NOISE = {"ibm", "security", "qradar", "app", "application", "content", "extension", "the", "for", "ga"}


def _iso(ms: Any) -> str | None:
    n = to_int(ms)
    if not n or n <= 0:
        return None
    try:
        return datetime.fromtimestamp(n / 1000, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def normalise(name: Any) -> str:
    """Canonical comparison key: vendor / marketing words and version suffixes removed, so 'IBM QRadar Hub - QRadar UP7+' == 'QRadar Hub' == 'hub'."""
    s = str(name or "").lower().replace("\u2013", "-").replace("\u2014", "-")
    s = re.split(r"\s-\s", s)[0]
    toks = [t for t in re.sub(r"[^a-z0-9.]+", " ", s).split() if t]
    keep = [t for t in toks if t not in _NOISE and not re.fullmatch(r"v?\d[\d.]*|up\d+|fp\d+", t)]
    return " ".join(keep)


def _ver(v: Any) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:4]) or (0,)


def parse_content_packages(pkgs: list[dict], loc: list[dict] | None = None, status: list[dict] | None = None) -> dict[str, Any]:
    """Return ``{"available", "packages": [one per extension product with its current state], "total_rows"}``; ``available`` is False when the table is absent."""
    if not pkgs:
        return {"available": False, "packages": [], "total_rows": 0}
    st = {str(r.get("id")): str(r.get("status") or "").upper() for r in (status or [])} or _DEFAULT_STATUS
    names = {str(r.get("content_package")): r.get("localization_value") for r in (loc or [])
             if r.get("localization_key") == "extension.name" and str(r.get("locale") or "en_US").startswith("en")}
    rows = []
    for r in pkgs:
        raw_name = names.get(str(r.get("id"))) or r.get("name")
        rows.append({"id": to_int(r.get("id")) or 0, "name": str(raw_name or "").strip(), "key": normalise(raw_name) or str(raw_name or "").lower(),
                     "version": r.get("version"), "status": st.get(str(r.get("content_status")), "UNKNOWN"), "hub_id": r.get("hub_id"),
                     "min_qradar_version": r.get("min_qradar_version"), "authored_by": r.get("authored_by"), "installed_by": r.get("installed_by"),
                     "installed_on": _iso(r.get("install_time")), "uninstalled_on": _iso(r.get("uninstall_time")), "signed": r.get("signed"), "beta": r.get("beta") in ("t", "true", True)})
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        by_key.setdefault(r["key"], []).append(r)
    products = []
    for key, hist in by_key.items():
        hist.sort(key=lambda r: r["id"])
        live = [r for r in hist if r["status"] in INSTALLED_STATES]
        cur = max(live, key=lambda r: (_ver(r["version"]), r["id"])) if live else hist[-1]
        attempt = hist[-1]
        failed = attempt if attempt["status"] in FAILED_STATES and attempt is not cur else None
        products.append({**cur, "installed": bool(live), "versions_seen": len(hist), "history": [{"version": h["version"], "status": h["status"], "installed_on": h["installed_on"],
                         "uninstalled_on": h["uninstalled_on"]} for h in hist][-6:],
                         "failed_attempt": {"version": failed["version"], "status": failed["status"], "on": failed["installed_on"] or failed["uninstalled_on"]} if failed else None})
    products.sort(key=lambda p: (not p["installed"], p["name"].lower()))
    return {"available": True, "packages": products, "total_rows": len(rows)}
