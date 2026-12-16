"""One-off: re-derive stored category scores and the executive summary for assessments processed before the Not Assessed rule.

Uses the same scoring/summary functions as the pipeline; findings and analysis data are untouched.  Run from backend/:  python ../tools/refresh_not_assessed.py
"""
from sqlalchemy import select

from app.analysis import findings as fnd
from app.analysis import kb
from app.analysis import scoring
from app.db.base import session_scope
from app.db.models import Assessment, AssessmentData
from app.reports.model import get_data

KEYS = ("environment", "topology", "logsources", "wincollect", "applications", "licensing", "sizing", "hosts", "dbstats")

with session_scope() as db:
    for a in db.scalars(select(Assessment).where(Assessment.status.in_(("completed", "partial")))):
        sc = get_data(db, a.id, "scores")
        if not sc:
            continue
        cats = scoring.normalise_stored(sc)["categories"]
        ov = sc.get("overall") or {}
        rows = {r.key: r for r in db.scalars(select(AssessmentData).where(AssessmentData.assessment_id == a.id, AssessmentData.key.in_(("scores", "executive_summary"))))}
        findings = [f for f in (get_data(db, a.id, "_findings") or []) if f["code"] in kb.BY_CODE or f["code"] == "DISK_CAPACITY"]   # legacy codes unknown to the KB are skipped for the summary only
        summary = fnd.executive_summary({k: get_data(db, a.id, f"a_{k}") or {} for k in KEYS}, ov, cats, findings)
        rows["scores"].data = {**sc, "categories": cats, "overall": ov}
        if "executive_summary" in rows:
            rows["executive_summary"].data = summary
        a.summary = {**(a.summary or {}), "overall": ov, "categories": cats, "headline": summary["headline"]}
        print(a.id, a.name, "->", [c["label"] for c in cats.values() if not scoring.is_assessed(c)])
