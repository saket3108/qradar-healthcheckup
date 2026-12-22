"""Offense inventory by status, read from the QRadar PostgreSQL ``offense`` table export of a get_logs bundle.

get_logs runs ``select count(*), active_code from offense group by active_code;`` and stores the psql output as
``DB_Text/offenses_by_active_count.<YYYYMMDD>.txt``.  ``active_code`` is the offense lifecycle state: 1 = Active, 2 = Dormant,
3 = Inactive.  The snapshot is the *current inventory*; the Magistrate ``qradar.log`` only gives historical samples and never replaces it.

Rules: counts are never estimated or hard-coded; a status missing from a *complete* snapshot is 0; unknown codes are kept, flagged and
counted in the total; several copies of the export (nested managed-host bundles, repeated packages) are never added up.
"""
from __future__ import annotations

import gzip
import io
import posixpath
import re
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Iterator

from ..parsers.domain import is_nested_bundle

FILE_RX = r"(^|/)DB_Text/offenses_by_active_count\.[^/]*$"
STATUS = {1: "Active", 2: "Dormant", 3: "Inactive"}
_DATE = re.compile(r"\.(\d{8})(?:\.|$)")
_ROWS = re.compile(r"^\(\s*(\d+)\s+rows?\s*\)\s*$", re.I)
_MAX_MEMBER = 1024 * 1024
_MAX_NESTED = 512 * 1024 * 1024
_MAX_DEPTH = 3

NOT_AVAILABLE = ("Offense Inventory: Not Available - the get_logs bundle does not contain the offense table export "
                 "(DB_Text/offenses_by_active_count).")


# ------------------------------------------------------------------------------------------------------------ parsing
def _split(line: str, sep: str | None) -> list[str]:
    return [c.strip() for c in (line.split(sep) if sep else line.split())]


def parse_status_counts(text: str) -> dict[str, Any]:
    """Parse the psql output (aligned, unaligned ``|``, CSV or TSV) of the offense count per ``active_code``.

    Returns ``state`` ∈ ``ok`` | ``empty`` (the table has no rows - a confirmed zero) | ``table_missing`` | ``unparseable`` | ``incomplete``
    and ``counts`` (``{code: count}`` with code as ``str``).
    """
    out: dict[str, Any] = {"state": "unparseable", "counts": {}, "malformed": 0}
    if re.search(r"\b(ERROR|FATAL)\b.*|does not exist", text) and not re.search(r"^\s*\d+\s*[|,\t]", text, re.M):
        out["state"] = "table_missing" if re.search(r"does not exist", text, re.I) else "unparseable"
        return out
    sep: str | None = None
    cols: tuple[int, int] | None = None
    footer: int | None = None
    rows = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.lower().startswith(("select ", "\\", "set ")) or re.fullmatch(r"[-+=\s|]+", line):
            continue
        if (m := _ROWS.match(line)):
            footer = int(m[1])
            continue
        if cols is None:
            if "count" in line.lower() and "active_code" in line.lower():
                sep = "|" if "|" in line else "\t" if "\t" in line else "," if "," in line else None
                names = [c.lower().strip('"') for c in _split(line, sep)]
                if "count" in names and "active_code" in names:
                    cols = (names.index("count"), names.index("active_code"))
            continue
        cells = _split(line, sep)
        if len(cells) <= max(cols):
            out["malformed"] += 1
            continue
        n, code = cells[cols[0]], cells[cols[1]].strip('"')
        if not re.fullmatch(r"\d+", n):
            out["malformed"] += 1
            continue
        key = str(int(code)) if re.fullmatch(r"-?\d+", code) else (code or "NULL")
        out["counts"][key] = out["counts"].get(key, 0) + int(n)
        rows += 1
    if cols is None:
        return out
    if out["malformed"] or (footer is not None and footer != rows) or (rows == 0 and footer != 0):
        out["state"] = "incomplete"
    else:
        out["state"] = "ok" if rows else "empty"
    return out


# ------------------------------------------------------------------------------------------------------- snapshot selection
def _snapshot_date(path: str) -> str | None:
    m = _DATE.search(posixpath.basename(path))
    d = m[1] if m else None
    return f"{d[:4]}-{d[4:6]}-{d[6:]}" if d else None


def _rank(path: str, total: int) -> tuple:
    """Console copy first, then the latest snapshot date, then the larger table, then the shortest path."""
    return (is_nested_bundle(path), -int((_snapshot_date(path) or "0").replace("-", "")), -total, len(path), path)


def build_inventory(files: dict[str, str]) -> dict[str, Any]:
    """Offense inventory from ``{relative path: file text}`` - every copy of ``offenses_by_active_count`` found for ONE deployment.

    Only the Console owns the offense table.  Copies inside nested managed-host bundles (``logs_<host>_<date>_<id>/``) are used only when
    they hold rows; an empty table of a managed host does not confirm that the deployment has no offenses.
    """
    base: dict[str, Any] = {"available": False, "source": "database", "table": "offense", "file": None, "snapshot_date": None, "state": "missing",
                            "status_counts": {}, "active": None, "dormant": None, "inactive": None, "unknown_codes": [], "unknown_total": 0,
                            "total": None, "files": sorted(files), "ignored_duplicates": [], "conflicts": [], "nested_only": False,
                            "reason": NOT_AVAILABLE}
    if not files:
        return base
    parsed = {p: parse_status_counts(t) for p, t in files.items()}
    tot = {p: sum(r["counts"].values()) for p, r in parsed.items()}
    usable = sorted((p for p, r in parsed.items() if r["state"] in ("ok", "empty") and not (r["state"] == "empty" and is_nested_bundle(p))),
                    key=lambda p: _rank(p, tot[p]))
    if not usable:
        first = sorted(parsed, key=lambda p: _rank(p, tot[p]))[0]
        st = parsed[first]["state"]
        base.update(state=st, file=first, snapshot_date=_snapshot_date(first),
                    reason={"table_missing": "The offense table does not exist in the exported database, so no offense inventory is available.",
                            "incomplete": "The offense table export is incomplete or malformed, so no offense inventory is available.",
                            "empty": "Only empty offense tables of managed-host packages were found; the Console's offense table is not in the bundle, "
                                     "so no offense inventory is available."}
                    .get(st, "The offense table export could not be read, so no offense inventory is available."))
        return base
    best = usable[0]
    counts = parsed[best]["counts"]
    for p in usable[1:]:
        (base["ignored_duplicates"] if parsed[p]["counts"] == counts else base["conflicts"]).append(
            {"file": p, "snapshot_date": _snapshot_date(p), "counts": parsed[p]["counts"]})
    unknown = [{"code": k, "count": v} for k, v in sorted(counts.items()) if not (k.isdigit() and int(k) in STATUS)]
    named = {s.lower(): counts.get(str(c), 0) for c, s in STATUS.items()}      # a status absent from a complete snapshot is a confirmed 0
    base.update(available=True, state=parsed[best]["state"], file=best, snapshot_date=_snapshot_date(best), status_counts=dict(counts),
                unknown_codes=unknown, unknown_total=sum(u["count"] for u in unknown), total=tot[best], reason=None,
                nested_only=is_nested_bundle(best), **named)
    return base


# ------------------------------------------------------------------------------------------------------------ entry points
def scan_bundle(idx: Any) -> dict[str, Any]:
    """Inventory from the extracted bundle (``FileIndex``)."""
    files: dict[str, str] = {}
    for rel in idx.find(FILE_RX):
        try:
            files[rel] = idx.read(rel, _MAX_MEMBER)
        except OSError:
            continue
    return build_inventory(files)


def scan_extracted(root: Path) -> dict[str, Any]:
    """Inventory from an already extracted directory tree."""
    rx = re.compile(FILE_RX, re.I)
    files: dict[str, str] = {}
    for p in root.rglob("offenses_by_active_count.*"):
        rel = p.relative_to(root).as_posix()
        if p.is_file() and rx.search(rel):
            files[rel] = p.read_text(encoding="utf-8", errors="replace")[:_MAX_MEMBER]
    return build_inventory(files)


def _walk(fh: Any, prefix: str, depth: int) -> Iterator[tuple[str, str]]:
    """Stream the (nested) archive ``fh`` and yield ``(path, text)`` of every offense export; paths mirror the ones used at extraction."""
    rx = re.compile(FILE_RX, re.I)
    data = fh.read() if depth else None
    if data is not None:
        fh = io.BytesIO(data)
    head = fh.read(4)
    fh.seek(0)
    if head[:2] == b"PK":
        with zipfile.ZipFile(fh) as zf:
            for zi in zf.infolist():
                if zi.is_dir():
                    continue
                yield from _member(zi.filename, zi.file_size, lambda zi=zi: zf.open(zi), prefix, depth, rx)
        return
    with tarfile.open(fileobj=fh, mode="r|*") as tf:
        for ti in tf:
            if ti.isreg():
                yield from _member(ti.name, ti.size, lambda ti=ti: tf.extractfile(ti), prefix, depth, rx)


def _member(name: str, size: int, opener: Any, prefix: str, depth: int, rx: re.Pattern) -> Iterator[tuple[str, str]]:
    name = name.replace("\\", "/").lstrip("/")
    full = prefix + name
    low = name.lower()
    if rx.search(name):
        with opener() as src:
            raw = src.read(_MAX_MEMBER)
        if low.endswith(".gz"):
            raw = gzip.decompress(raw)
        yield full, raw.decode("utf-8", errors="replace")
    elif low.endswith((".tar", ".tar.gz", ".tgz", ".zip")) and depth < _MAX_DEPTH and size <= _MAX_NESTED:
        sub = posixpath.join(prefix, posixpath.splitext(posixpath.basename(name))[0].replace(".tar", "")) + "/"
        try:
            with opener() as src:
                yield from _walk(src, sub, depth + 1)
        except (tarfile.TarError, zipfile.BadZipFile, gzip.BadGzipFile, EOFError, OSError):
            return


def scan_archive(source_path: str | Path) -> dict[str, Any]:
    """Inventory straight from the original upload (used for assessments analysed before the export was extracted)."""
    files: dict[str, str] = {}
    try:
        with open(source_path, "rb") as fh:
            for path, text in _walk(fh, "", 0):
                files[path] = text
    except (tarfile.TarError, zipfile.BadZipFile, gzip.BadGzipFile, EOFError, OSError):
        pass
    return build_inventory(files)
