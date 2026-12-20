"""Licensing discovery: scan the whole bundle for licence evidence and combine every extraction method.

Order of preference (a lower-confidence method is only used when no higher one produced capacity values):
  1. ``license_key`` table  (decoded ``key=value`` blob)                                   confidence 0.95
  2. ``licensekey.<id>`` / ``license.key`` files under ``opt/qradar/conf``                 confidence 0.90
  3. ``license_history`` table (previous / add-on licences, never counted as capacity)     confidence 0.30
  4. free-text patterns ("Event Limit: n", "Flow Limit: n") found anywhere in the bundle    confidence 0.40
Everything that was scanned is reported in a Licensing Discovery Report so an empty result is explainable.
"""
from __future__ import annotations

import posixpath
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.parsers import licensing as lp
from app.parsers.common import read_text, to_int
from app.parsers.tables import Row

TERMS = ["license", "licensing", "event limit", "flow limit", "fpm", "eps", "deployment editor", "deployed license",
         "license status", "license expiration", "perpetual", "app framework", "application licensing", "allocation license"]
_TERM_RX = re.compile(r"(licen[sc]\w*|event[ _-]?limit|flow[ _-]?limit|\bfpm\b|\beps\b|deployment[ _-]?editor|deployed[ _-]?licen[sc]e|"
                      r"licen[sc]e[ _-]?(?:status|expiration)|perpetual|app(?:lication)?[ _-]?framework|application[ _-]?licensing|"
                      r"allocation[ _-]?licen[sc]e)", re.I)
_SKIP_EXT = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".jar", ".class", ".so", ".bin", ".rpm", ".zip", ".tar", ".pdf", ".pyc", ".woff", ".ttf")
_KEY_FILE = re.compile(r"(^|/)(licensekey/licensekey\.(?P<id>\d+)|license\.key)$")
_TEXT_LIMITS = [
    ("Event limit", re.compile(r"\bevent[ _-]?limit\W{0,6}(\d[\d,]{2,})", re.I)),
    ("Flow limit", re.compile(r"\bflow[ _-]?limit\W{0,6}(\d[\d,]{2,})", re.I)),
]
_STAMP = re.compile(r"[._-](20\d{2})(\d{2})(\d{2})(?:[._]|$)")
MAX_FILE = 4 * 1024 * 1024
MAX_TOTAL = 700 * 1024 * 1024


def _norm_term(m: str) -> str:
    s = re.sub(r"[ _-]+", " ", m.lower())
    flat = s.replace(" ", "")
    for t in TERMS[2:]:
        if t.replace(" ", "") in flat:
            return t
    if "licensing" in flat:
        return "licensing"
    return "license" if flat.startswith("licen") else s


def bundle_date(idx) -> datetime | None:
    """Collection date of the bundle, taken from the date stamp get_logs appends to its DB/text dumps."""
    c: Counter[str] = Counter()
    for f in idx.files:
        m = _STAMP.search(posixpath.basename(f["path"]))
        if m:
            c["".join(m.groups())] += 1
    if not c:
        return None
    s = c.most_common(1)[0][0]
    try:
        return datetime(int(s[:4]), int(s[4:6]), int(s[6:8]), 23, 59, tzinfo=timezone.utc)
    except ValueError:
        return None


def scan_bundle(idx) -> dict[str, Any]:
    """Recursively scan every readable file for licence vocabulary."""
    scanned = 0
    skipped: list[dict[str, str]] = []
    total = 0
    refs: list[dict[str, Any]] = []
    text_values: list[dict[str, Any]] = []
    term_totals: Counter[str] = Counter()
    for f in idx.files:
        p = f["path"]
        if p.lower().endswith(_SKIP_EXT):
            continue
        if total >= MAX_TOTAL:
            skipped.append({"file": p, "reason": "scan budget exhausted"})
            continue
        try:
            text = read_text(idx.root / p, MAX_FILE)
        except OSError as e:
            skipped.append({"file": p, "reason": str(e)[:80]})
            continue
        scanned += 1
        total += len(text)
        if "\x00" in text[:2048]:
            continue
        hits: Counter[str] = Counter()
        first = None
        for m in _TERM_RX.finditer(text):
            hits[_norm_term(m.group(0))] += 1
            if first is None:
                a = text.rfind("\n", 0, m.start()) + 1
                b = text.find("\n", m.end())
                first = text[a: b if b != -1 else a + 200][:200].strip()
        if not hits:
            continue
        term_totals.update(hits)
        refs.append({"file": p, "category": f.get("category"), "terms": dict(hits), "hits": sum(hits.values()), "sample": first})
        for name, rx in _TEXT_LIMITS:
            for m in list(rx.finditer(text))[:5]:
                v = to_int(m.group(1).replace(",", ""))
                if v:
                    text_values.append({"name": name, "value": v, "licence": None, "host": None, "file": p, "source": "text-pattern", "status": None})
    refs.sort(key=lambda r: -r["hits"])
    return {"files_scanned": scanned, "files_with_references": len(refs), "references": refs[:60], "term_totals": dict(term_totals),
            "skipped": skipped[:20], "text_values": text_values[:40], "bytes_scanned": total}


def _file_records(idx, hosts: dict[str, dict[str, Any]], as_of: datetime) -> list[dict[str, Any]]:
    out = []
    for p in idx.find(r"(^|/)(licensekey/licensekey\.\d+|license\.key)$"):
        m = _KEY_FILE.search(p)
        try:
            txt = read_text(idx.root / p, 256 * 1024)
        except OSError:
            continue
        rec = lp.record_from_row({"id": (m.group("id") if m and m.group("id") else p), "license_deployed": txt, "deployed": "t"},
                                 "licensekey-file", hosts, as_of)
        if rec:
            rec["file"] = p
            rec["current"] = True
            bm = re.match(r"logs_([^/]+?)_\d{8}_[0-9A-Za-z]+/", p)
            rec["bundle_host"] = bm.group(1) if bm else None
            out.append(rec)
    return out


def _capacity(r: dict[str, Any]) -> bool:
    return bool(r.get("current")) and bool(r.get("event_limit") or r.get("console_event_limit") or r.get("flow_limit"))


def discover(idx, key_rows: list[Row], hist_rows: list[Row], pool_rows: list[Row], serverhosts: list[Row],
             managed: list[dict[str, Any]], dep: dict[str, Any] | None = None, as_of: datetime | None = None) -> dict[str, Any]:
    as_of = as_of or bundle_date(idx) or datetime.now(timezone.utc)
    hosts = lp.host_maps(serverhosts, managed)
    scan = scan_bundle(idx)
    table_recs = lp.build_license_records(key_rows, hist_rows, serverhosts, managed, as_of)
    file_recs = _file_records(idx, hosts, as_of)

    current_tbl = [r for r in table_recs if r["source"] == "license_key"]
    hist = [r for r in table_recs if r["source"] == "license_history"]
    methods = [
        {"method": "license_key table", "records": len(current_tbl), "usable": sum(1 for r in current_tbl if _capacity(r)), "confidence": 0.95,
         "detail": f"{len(key_rows)} row(s) read; licence text decoded"},
        {"method": "licensekey files (opt/qradar/conf)", "records": len(file_recs), "usable": sum(1 for r in file_recs if _capacity(r)),
         "confidence": 0.90, "detail": ", ".join(r["file"] for r in file_recs[:4]) or "none found"},
        {"method": "license_history table", "records": len(hist), "usable": 0, "confidence": 0.30,
         "detail": "previous and add-on licences; shown for context, never counted as capacity"},
        {"method": "license_pool_allocation table", "records": len(pool_rows), "usable": len(pool_rows), "confidence": 0.85,
         "detail": "allocated / average / peak EPS and flow rates per host"},
        {"method": "free-text patterns", "records": len(scan["text_values"]), "usable": len(scan["text_values"]), "confidence": 0.40,
         "detail": "Event/Flow Limit values quoted in logs and configuration"},
    ]

    records = list(table_recs)
    corroborated = 0
    by_id = {r["id"]: r for r in current_tbl}
    for fr in file_recs:
        t = by_id.get(fr["id"])
        if t:
            t["file"] = fr["file"]
            t["corroborated"] = (t["console_event_limit"], t["flow_limit"], t["expiration"], t["perpetual"]) == \
                                (fr["console_event_limit"], fr["flow_limit"], fr["expiration"], fr["perpetual"])
            corroborated += int(t["corroborated"])
        else:
            records.append(fr)
    cap = [r for r in records if _capacity(r)]
    if cap:
        method = "license_key table" if any(r["source"] == "license_key" for r in cap) else "licensekey files"
        confidence = min(0.99, (0.95 if method == "license_key table" else 0.90) + (0.03 if corroborated else 0.0))
    elif scan["text_values"]:
        confidence, method = 0.40, "free-text patterns"
    elif hist:
        confidence, method = 0.30, "license_history table (no current capacity licence)"
    else:
        confidence, method = 0.0, None

    values: list[dict[str, Any]] = []
    for r in cap:
        for label, key in (("Event limit (applicable to host role)", "event_limit"), ("Flow limit", "flow_limit")):
            if r.get(key) is not None:
                values.append({"name": label, "value": r[key], "licence": r["identity"], "host": r.get("hostname") or r.get("bundle_host"),
                               "file": r.get("file"), "source": r["source"], "status": r["status"]})
    if not cap:
        values += scan["text_values"]
    src_files = {}
    for tbl in ("license_key", "license_history", "license_pool_allocation", "serverhost", "managedhost"):
        found = idx.find(rf"(^|/){tbl}\.[^/]*$")
        if found:
            src_files[tbl] = found[0]
    pending = [h.get("hostname") or h["id"] for h in (dep or {}).get("hosts", []) if str(h.get("license_changed")).lower() == "true"]
    return {
        "records": records, "pool": lp.parse_pool(pool_rows, hosts), "as_of": as_of.isoformat(), "source_files": src_files,
        "discovery": {
            "files_scanned": scan["files_scanned"], "files_with_references": scan["files_with_references"], "references": scan["references"],
            "term_totals": scan["term_totals"], "terms_searched": TERMS, "skipped": scan["skipped"], "methods": methods,
            "selected_method": method, "parser_confidence": round(confidence, 2), "values_found": values[:60],
            "pending_deployment_change": pending, "bytes_scanned": scan["bytes_scanned"],
            "tables": {"license_key": len(key_rows), "license_history": len(hist_rows), "license_pool_allocation": len(pool_rows)},
        },
    }
