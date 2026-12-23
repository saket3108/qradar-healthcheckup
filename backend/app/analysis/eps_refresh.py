"""Refresh of stored historical-EPS results so existing assessments pick up the qradar.log / qradar.old history.

Rotated ``qradar.old/qradar.log.N.gz`` files used to be catalogued but never extracted, so a result stored before ``eps_history.VERSION`` 2 only knows the
pipeline CSVs (often minutes of data).  A stale result is re-built from the ORIGINAL upload - no new upload: the EPS lines of every rotation are streamed
into digest files inside the assessment's extracted tree, the EPS analysis is re-run on that tree and the host-wise licensing figures and the licensing
findings that depend on it are replaced.  Findings of other sources, other analysis results and the assessment's comments are not touched.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis import eps_history
from app.analysis import findings as fnd
from app.analysis import licensing_hosts as lic_hosts
from app.core.config import get_settings
from app.db.models import Assessment, AssessmentData, Finding

log = logging.getLogger(__name__)
KEY = "a_eps_history"
_LOCK = threading.Lock()
_ATTEMPTED: set[str] = set()


def is_stale(stored: Any) -> bool:
    return isinstance(stored, dict) and int(stored.get("version") or 1) < eps_history.VERSION


def _row(db: Session, aid: str, key: str) -> AssessmentData | None:
    return db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == key))


def _eps_finding(f: dict[str, Any]) -> bool:
    """Findings derived from the historical EPS views (LICH_*) and from a host's EPS utilisation (``<host id>:EPS``)."""
    return f.get("source") == "licensing" and (str(f.get("code", "")).startswith("LICH_") or str(f.get("source_ref") or "").endswith(":EPS"))


def _sync_findings(db: Session, aid: str, lic: dict[str, Any], eps: dict[str, Any]) -> None:
    from app.pipeline import runner
    old = runner._load(aid, "_findings")
    if old is None:
        return
    fresh = [f for f in fnd.build_findings({"licensing": lic, "eps_history": eps}) if _eps_finding(f)]
    runner._save(aid, "_findings", [f for f in old if not _eps_finding(f)] + fresh)
    for f in [f for f in db.scalars(select(Finding).where(Finding.assessment_id == aid, Finding.source == "licensing")) if _eps_finding({"source": f.source, "code": f.code, "source_ref": f.source_ref})]:
        db.delete(f)
    for f in fresh:
        db.add(runner.finding_row(aid, f))


def refresh(db: Session, aid: str, *, from_upload: bool = True) -> dict[str, Any] | None:
    """Re-analyse one assessment's EPS history.  Returns the new result, or None when the extracted tree / topology needed is not available."""
    from app.ingestion.safe_extract import SafeExtractor
    from app.pipeline import lic_discovery
    from app.pipeline.collect import FileIndex
    a = db.get(Assessment, aid)
    root = get_settings().assessments_dir / aid / "extracted"
    mrow, trow = _row(db, aid, "manifest"), _row(db, aid, "a_topology")
    if a is None or mrow is None or trow is None or not root.is_dir() or not (trow.data or {}).get("nodes"):
        return None
    entries = list((mrow.data or {}).get("entries") or [])
    if from_upload and a.source_path and Path(a.source_path).is_file():
        res = SafeExtractor(root, digest_only=True).extract(Path(a.source_path), display_name=Path(a.source_path).name)
        known = {e["path"] for e in entries}
        entries += [e for e in res.manifest if e.get("digest") == "eps" and e.get("extracted") and e["path"] not in known]
        mrow.data = {**mrow.data, "entries": entries}
    idx = FileIndex(root, entries)
    lrow, crow = _row(db, aid, "a_licensing"), _row(db, aid, "a_capacity")
    lic = lrow.data if lrow else None
    eps = eps_history.analyse_bundle(idx, nodes=trow.data["nodes"], licensing=lic, capacity=crow.data if crow else None, bundle_dt=lic_discovery.bundle_date(idx))
    erow = _row(db, aid, KEY)
    if erow is None:
        db.add(AssessmentData(assessment_id=aid, key=KEY, data=eps))
    else:
        erow.data = eps
    if lrow is not None and isinstance(lrow.data, dict):
        lic = dict(lrow.data)
        lic["hosts"] = lic_hosts.build(trow.data, lic, eps, lic.get("as_of"))
        lrow.data = lic
        _sync_findings(db, aid, lic, eps)
    db.commit()
    log.info("EPS history refreshed for %s: %d view(s)", aid, len(eps.get("views") or []))
    return eps


def ensure_current(db: Session, aid: str, stored: Any) -> Any:
    """Read path of the GUI and the reports: a stale stored result is rebuilt once per process (a failure keeps the stored result and is not retried)."""
    if not is_stale(stored) or aid in _ATTEMPTED:
        return stored
    with _LOCK:
        if aid in _ATTEMPTED:
            return stored
        _ATTEMPTED.add(aid)
        try:
            new = refresh(db, aid)
        except Exception:        # noqa: BLE001 - the Licensing tab must still load with the stored result
            db.rollback()
            log.exception("EPS history refresh failed for %s", aid)
            return stored
    return new if new is not None else stored


def refresh_all(db: Session) -> dict[str, str]:
    out: dict[str, str] = {}
    for a in list(db.scalars(select(Assessment).where(Assessment.status.in_(["completed", "partial"])))):
        try:
            r = refresh(db, a.id)
            out[a.id] = "skipped (extracted files or topology not available)" if r is None else f"{len(r.get('views') or [])} view(s)"
        except Exception as e:      # noqa: BLE001 - one damaged assessment must never block the others
            db.rollback()
            out[a.id] = f"failed: {type(e).__name__}: {e}"
    return out
