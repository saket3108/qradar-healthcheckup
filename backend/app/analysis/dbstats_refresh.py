"""Refresh of stored ``a_dbstats`` results so existing assessments pick up the evidence-based autovacuum assessment.

Releases before ``dbstats.AV_MODEL`` 2 counted every table whose last autovacuum was older than seven days as "delayed autovacuum".  The GUI, the
reports and the assistant read the *stored* result, so changing the analyser alone never alters an assessment that was analysed earlier.  A stale result
is re-assessed from its own stored table rows (the bundle is not needed and nothing else in ``a_dbstats`` changes); the autovacuum findings, the
scores and the summary that depend on it are updated in place.  Findings of other sources keep their identity, status and comments.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analysis import dbstats as D
from app.analysis import findings as fnd
from app.db.models import Assessment, AssessmentData, Finding

log = logging.getLogger(__name__)
KEY = "a_dbstats"


def is_stale(stored: Any) -> bool:
    return isinstance(stored, dict) and bool(stored.get("available")) and bool(stored.get("bloat")) and (stored.get("summary") or {}).get("autovacuum_model") != D.AV_MODEL


def _autovacuum(code: str) -> bool:
    return code.startswith("PSQL_AUTOVACUUM")


def _sync_findings(db: Session, a: Assessment, new: dict[str, Any]) -> None:
    from app.pipeline import runner, stages
    aid = a.id
    old = runner._load(aid, "_findings")
    if old is None:
        return
    fresh = [f for f in fnd.build_findings({"dbstats": new}) if _autovacuum(f["code"])]
    findings = [f for f in old if not (f.get("source") == "dbstats" and _autovacuum(f["code"]))] + fresh
    runner._save(aid, "_findings", findings)
    ctx = stages.Ctx(aid, runner._workdir(aid), Path(a.source_path or "."), lambda k: runner._load(aid, k), lambda k, v: runner._save(aid, k, v), lambda *_: None, lambda _m: None)
    stages.stage_recommendations(ctx)                    # scores and top recommendations from the corrected findings
    stages.stage_summary(ctx)
    scores, summary = runner._load(aid, "scores") or {}, runner._load(aid, "executive_summary") or {}
    db.execute(delete(Finding).where(Finding.assessment_id == aid, Finding.source == "dbstats", Finding.code.like("PSQL\\_AUTOVACUUM%", escape="\\")))
    for f in fresh:
        db.add(runner.finding_row(aid, f))
    a.overall_score = (scores.get("overall") or {}).get("score")
    a.summary = {**(a.summary or {}), "overall": scores.get("overall"), "categories": scores.get("categories"), "headline": summary.get("headline"), "findings": len(findings)}
    db.commit()


def refresh(db: Session, aid: str) -> bool:
    """Re-assess one stored result.  Returns True when it was replaced."""
    row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == KEY))
    a = db.get(Assessment, aid)
    if row is None or a is None or not is_stale(row.data):
        return False
    new = D.reassess(row.data)
    row.data = new
    db.commit()
    _sync_findings(db, a, new)
    log.info("PSQL autovacuum assessment refreshed for %s: %d without recent autovacuum, %d for vacuum review",
             aid, new["summary"]["no_recent_autovacuum"], new["summary"]["vacuum_review"])
    return True


def refresh_all(db: Session) -> list[str]:
    done = []
    for a in list(db.scalars(select(Assessment).where(Assessment.status.in_(["completed", "partial"])))):
        try:
            if refresh(db, a.id):
                done.append(a.id)
        except Exception:     # noqa: BLE001 - one damaged assessment must never block start-up or the others
            db.rollback()
            log.exception("PSQL autovacuum refresh failed for %s", a.id)
    return done
