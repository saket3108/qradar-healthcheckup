"""PostgreSQL autovacuum assessment: GUI, PDF, Word and PowerPoint agree, and assessments analysed by an earlier release are corrected in place."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.analysis import dbstats as D
from app.analysis import dbstats_refresh
from app.reports import dbstats_report, docx_report, pdf, pptx_report
from tests.test_a_dbstats import FRESH, _a, _b, _model


def _bloat():
    return [_b("review_a", 50_000, 40_000, av="2026-11-01 00:00:00+00"), _b("review_b", 10_000, 2_500, av=""),
            _b("quiet_old", 20_000, 100, av="2026-10-01 00:00:00+00"),            # old timestamp, dead tuples far below the trigger: not a problem
            _b("recent", 5_000, 3_000, av="2026-11-30 00:00:00+00"), _b("ref", 1_000, 0, av=FRESH)]


def _old_shape(a: dict) -> dict:
    """What an earlier release stored: the timestamp-only count and wording, no per-table evidence."""
    old = {**a, "summary": {k: v for k, v in a["summary"].items() if k not in ("no_recent_autovacuum", "vacuum_review", "autovacuum_unknown", "autovacuum_model")} | {"autovacuum_stale": 3},
           "findings": [f for f in a["findings"] if not f["code"].startswith("PSQL_AUTOVACUUM")]
                       + [{"code": "PSQL_AUTOVACUUM_DELAYED", "severity": "medium", "title": "Delayed autovacuum (3)", "observation": "3 table(s) with dead tuples have had no autovacuum for more than 7 days before collection.",
                           "recommendation": ["Investigate autovacuum configuration.", "Run VACUUM ANALYZE."], "evidence": []}],
           "executive_summary": a["executive_summary"][:-1] + ["Autovacuum shows delayed maintenance on 3 tables with dead tuples."],
           "thresholds": {"min_rows": 1000, "min_mb": 1.0, "stale_days": 7}}
    old["bloat"] = [{k: v for k, v in r.items() if k not in ("av_status", "av_label", "av_reason", "vacuum_trigger", "no_recent_autovacuum", "vacuum_review", "stats_missing")} | {"autovacuum_stale": True}
                    for r in a["bloat"]]
    return old


def _text(ds: dict, fmt: str) -> str:
    m = _model(ds)
    if fmt == "pdf":
        fitz = pytest.importorskip("pymupdf")
        return re.sub(r"\s+", " ", " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(m), filetype="pdf")))
    if fmt == "docx":
        z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(m)))
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode()))
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(m)))
    return re.sub(r"\s+", " ", " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)))


@pytest.fixture(scope="module")
def ds() -> dict:
    return _a(bloat=_bloat())


def test_only_tables_that_exceed_the_trigger_need_review(ds):
    by = {r["table"]: r for r in ds["bloat"]}
    assert by["review_a"]["av_status"] == "review" and by["review_b"]["av_status"] == "review" and by["review_b"]["never_autovacuumed"]
    assert by["quiet_old"]["av_status"] == "below_trigger" and by["recent"]["av_status"] == "recent"
    assert (ds["summary"]["no_recent_autovacuum"], ds["summary"]["vacuum_review"]) == (3, 2)
    assert [r[0] for r in dbstats_report.autovacuum_rows(ds)] == ["review_a", "review_b", "quiet_old"]               # review tables first
    assert all(r[5] == "Vacuum review" for r in dbstats_report.autovacuum_rows(ds)[:2]) and dbstats_report.autovacuum_rows(ds)[2][5].startswith("No recent autovacuum")


@pytest.mark.parametrize("fmt", ["pdf", "docx"])
def test_pdf_and_word_use_the_corrected_terms_and_the_same_numbers(ds, fmt):
    t = _text(ds, fmt)
    for needle in ("Tables without recent autovacuum (last 7 days)", "Tables requiring vacuum review", "Autovacuum review", "Est. Trigger", "not confirmed maintenance failures",
                   "review_a", "quiet_old", "estimated autovacuum trigger"):
        assert needle in t, needle
    rows = dict(dbstats_report.overview_rows(ds))
    assert rows["Tables without recent autovacuum (last 7 days)"] == str(ds["summary"]["no_recent_autovacuum"]) == "3" and rows["Tables requiring vacuum review"] == "2"
    assert re.search(r"Tables without recent autovacuum \(last 7 days\) 3", t) and re.search(r"Tables requiring vacuum review 2", t)
    assert "elayed autovacuum" not in t and "delayed maintenance" not in t and "VACUUM FULL" not in t.split("Autovacuum review")[1].split("Suggested actions")[0]


def test_powerpoint_has_no_delayed_wording(ds):
    t = _text(ds, "pptx")
    assert "elayed" not in t and "PSQL Database Health" in t


def test_reports_without_any_autovacuum_candidates_have_no_empty_review_table():
    a = _a(bloat=[_b("ok", 5_000, 10, av="2026-11-30 00:00:00+00"), _b("ref", 1_000, 0, av=FRESH)])
    assert dbstats_report.autovacuum_rows(a) == [] and "Autovacuum review" not in _text(a, "docx")


# ---- assessments analysed by an earlier release -----------------------------------------------------------------

@pytest.fixture()
def old_assessment(client, admin_headers):
    from app.db.base import session_scope
    from app.db.models import Assessment, AssessmentData, Finding
    from app.analysis import findings as fnd
    new = _a(bloat=_bloat())
    old = _old_shape(new)
    keep = [f for f in fnd.build_findings({"dbstats": new}) if not f["code"].startswith("PSQL_AUTOVACUUM")]
    stored = keep + [dict(fnd.make_finding("PSQL_AUTOVACUUM_DELAYED", source="dbstats", source_ref="PSQL_AUTOVACUUM_DELAYED", severity="medium", category="performance",
                                           title="Delayed autovacuum (3)", observation=old["findings"][-1]["observation"]))]
    with session_scope() as db:
        a = Assessment(name="old autovacuum", status="completed", source_path="", summary={"overall": {"score": 50}, "findings": len(stored)}, overall_score=50.0)
        db.add(a)
        db.flush()
        aid = a.id
        for k, v in {"a_dbstats": old, "_findings": stored, "a_environment": {}, "a_topology": {}, "a_logsources": {}, "a_wincollect": {}, "a_applications": {}, "a_licensing": {},
                     "a_sizing": {}, "a_hosts": {}}.items():
            db.add(AssessmentData(assessment_id=aid, key=k, data=v))
        from app.pipeline.runner import finding_row
        for f in stored:
            db.add(finding_row(aid, f))
    yield aid
    with session_scope() as db:
        db.delete(db.get(Assessment, aid))


def test_stored_result_of_an_earlier_release_is_corrected_in_place(client, admin_headers, old_assessment):
    from app.db.base import session_scope
    from app.db.models import Assessment, AssessmentData, Finding
    aid = old_assessment
    with session_scope() as db:
        assert dbstats_refresh.is_stale(db.query(AssessmentData).filter_by(assessment_id=aid, key="a_dbstats").one().data)
        kept_ids = {f.code: f.id for f in db.query(Finding).filter_by(assessment_id=aid) if not f.code.startswith("PSQL_AUTOVACUUM")}
        before = db.get(Assessment, aid).overall_score
        assert dbstats_refresh.refresh(db, aid) is True
    gui = client.get(f"/api/assessments/{aid}/dbstats", headers=admin_headers).json()
    assert gui["summary"]["no_recent_autovacuum"] == 3 and gui["summary"]["vacuum_review"] == 2 and "autovacuum_stale" not in gui["summary"]
    assert {f["code"] for f in gui["findings"] if f["code"].startswith("PSQL_AUTOVACUUM")} == {"PSQL_AUTOVACUUM_REVIEW", "PSQL_AUTOVACUUM_NO_RECENT"}
    assert "elayed" not in " ".join(gui["executive_summary"]) and all("av_status" in r for r in gui["bloat"])
    with session_scope() as db:
        rows = db.query(Finding).filter_by(assessment_id=aid).all()
        codes = {f.code for f in rows}
        assert "PSQL_AUTOVACUUM_DELAYED" not in codes and "PSQL_AUTOVACUUM_REVIEW" in codes
        assert {f.code: f.id for f in rows if not f.code.startswith("PSQL_AUTOVACUUM")} == kept_ids                    # other findings keep their identity (and comments)
        rev = [f for f in rows if f.code == "PSQL_AUTOVACUUM_REVIEW"][0]
        assert (rev.severity, rev.priority, rev.title) == ("low", "P4", "Tables requiring vacuum review (2)") and "elayed" not in rev.observation
        assert db.get(Assessment, aid).overall_score is not None and before == 50.0
        assert dbstats_refresh.refresh(db, aid) is False                                                               # idempotent
    # the GUI value and the report value are the same stored number
    rows_ = dict(dbstats_report.overview_rows(gui))
    assert rows_["Tables requiring vacuum review"] == str(gui["summary"]["vacuum_review"]) and rows_["Tables without recent autovacuum (last 7 days)"] == "3"


def test_top_bloated_copies_of_a_stored_result_are_brought_in_line_with_the_table_rows():
    import json
    stored = json.loads(json.dumps(_old_shape(_a(bloat=_bloat()))))                 # a stored result: the top-bloated list holds separate copies of the rows
    fixed = D.reassess(stored)
    assert fixed["top_bloated"] and all("av_status" in r and "autovacuum_stale" not in r for r in fixed["top_bloated"])
    assert all(r == next(b for b in fixed["bloat"] if b["table"] == r["table"]) for r in fixed["top_bloated"])


def test_new_results_need_no_refresh_and_unavailable_results_are_ignored():
    assert not dbstats_refresh.is_stale(_a(bloat=_bloat()))
    assert not dbstats_refresh.is_stale({"available": False}) and not dbstats_refresh.is_stale(None)
    assert dbstats_refresh.is_stale({"available": True, "bloat": [{}], "summary": {"autovacuum_stale": 5}})
