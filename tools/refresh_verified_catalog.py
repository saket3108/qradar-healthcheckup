#!/usr/bin/env python3
"""Controlled refresh of ``backend/app/analysis/verified_catalog.json`` from the public IBM Application Exchange.

Only the catalog identifiers referenced by ``app_catalog.CATALOG`` are fetched, one request each, from the same unauthenticated JSON endpoint the
Application Exchange website itself uses (``/api/hub/extensions/<id>``).  Nothing is scraped, no access control is bypassed and no customer data is sent.
If an identifier is no longer published the script reports it and leaves the previous record untouched (it never invents a replacement).

    python tools/refresh_verified_catalog.py            # refresh and rewrite the JSON file
    python tools/refresh_verified_catalog.py --check    # exit 1 if any referenced identifier is missing or its name changed
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.analysis.app_catalog import CATALOG  # noqa: E402

TARGET = ROOT / "backend" / "app" / "analysis" / "verified_catalog.json"
API = "https://apps.xforce.ibmcloud.com/api/hub/extensions/"
PAGE = "https://apps.xforce.ibmcloud.com/hub/extension/"
NAME_REQ = re.compile(r"(\d+\.\d+\.\d+)\s*(?:GA|UP(\d+)|FP(\d+))?\s*\+")
RELEASE_SUFFIX = re.compile(r"(\s*[-\u2013]\s*QRadar\b.*|\s+v\d[\d.]*\s*GA\+)$")


def _ver(s: str | None) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", s or "")[:3]]


def build_record(catalog_id: str, payload: dict) -> dict | None:
    ext = (payload.get("extensions") or [None])[0]
    if not ext:
        return None
    v = ext["value"]
    ad = v["app_details"]
    en = ad["locale"]["en"]
    name = " ".join(str(en["extension_name"]).split())
    versions = v.get("app_versions") or {}
    published = [k for k, x in versions.items() if x.get("status") == "published"]
    pub = max(published, key=lambda k: [int(p) if p.isdigit() else 0 for p in re.split(r"\D+", k)]) if published else None
    comp = ((versions.get(pub) or {}).get("compatibility") or {}).get("QRadar") or {} if pub else {}
    min_q, patch, src = _ver(comp.get("min")), int(comp.get("minPatch") or 0), "listing"
    if not min_q and "/" not in name:
        m = NAME_REQ.search(name)
        if m:
            min_q, patch, src = _ver(m.group(1)), int(m.group(2) or m.group(3) or 0), "listing_name"
    if not min_q:
        src = None
    display = RELEASE_SUFFIX.sub("", name).strip() or name
    return {"catalog_id": catalog_id, "official_name": name, "display_name": display, "release_restricted": name.rstrip().lower().endswith(" only"), "type": "Application" if ad.get("qradarAppImage") else "Content Extension",
            "publisher": ad.get("authored_by") or ad.get("provider") or "", "catalog_url": PAGE + catalog_id, "verification_status": "VERIFIED",
            "listing_status": "published" if pub else "unpublished", "listing_version": pub,
            "min_qradar": ".".join(map(str, min_q)) if min_q else None, "min_qradar_patch": patch if min_q else None, "min_qradar_source": src,
            "min_app_memory_mb": ad.get("min_mb") or None, "internet_access_required": bool(ad.get("internetAccessRequired")),
            "short_description": " ".join(str(en.get("extension_short_description") or "").split())}


def wanted_ids() -> list[str]:
    return sorted({cid for it in CATALOG for cid in it.get("catalog_ids", [])})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="verify only; do not rewrite the file")
    args = ap.parse_args()
    old = json.loads(TARGET.read_text())["entries"] if TARGET.exists() else {}
    entries, problems = {}, []
    for cid in wanted_ids():
        try:
            with urllib.request.urlopen(urllib.request.Request(API + cid, headers={"Accept": "application/json"}), timeout=30) as r:
                rec = build_record(cid, json.load(r))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            rec, problems = None, problems + [f"{cid}: request failed ({e})"]
        if rec is None:
            problems.append(f"{cid}: not published in the Application Exchange; previous record kept" if cid in old else f"{cid}: not found")
            if cid in old:
                entries[cid] = old[cid]
            continue
        if cid in old and old[cid]["official_name"] != rec["official_name"]:
            problems.append(f"{cid}: official name changed '{old[cid]['official_name']}' -> '{rec['official_name']}'")
        entries[cid] = rec
        print(f"OK  {cid:44s} {rec['type']:17s} {rec['official_name']}")
    for p in problems:
        print("WARN", p)
    if args.check:
        return 1 if problems else 0
    doc = {"source": "IBM Application Exchange (https://apps.xforce.ibmcloud.com/)", "refreshed_on": dt.date.today().isoformat(), "entries": dict(sorted(entries.items()))}
    TARGET.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(entries)} verified entries to {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
