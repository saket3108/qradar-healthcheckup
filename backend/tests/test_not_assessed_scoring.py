"""Missing data must never be reported as a perfect score: N/A (Not Assessed) vs 100/100 (analysed and healthy) vs 0/100 (analysed and zero)."""
from app.analysis import findings as fnd
from app.analysis import scoring
from app.analysis.scoring import CATEGORIES, overall, score_categories


def _f(cat, sev):
    return {"code": "X", "category": cat, "severity": sev, "status": "open"}


def _avail(**kw):
    return {c: kw.get(c, True) for c in CATEGORIES}


def test_no_wincollect_data_is_not_assessed():
    cats = score_categories([], _avail(wincollect=False))
    w = cats["wincollect"]
    assert w["score"] is None and w["assessment_status"] == "NOT_ASSESSED" and not scoring.is_assessed(w)
    assert scoring.score_text(w) == "N/A" and scoring.status_label(w) == "Not Assessed"


def test_healthy_wincollect_with_data_scores_from_model():
    w = score_categories([], _avail())["wincollect"]
    assert w["score"] == 100 and w["assessment_status"] == "ASSESSED" and scoring.score_text(w) == "100"


def test_wincollect_errors_reduce_score():
    w = score_categories([_f("wincollect", "high"), _f("wincollect", "medium")], _avail())["wincollect"]
    assert 0 < w["score"] < 100 and w["findings"]["high"] == 1


def test_overall_excludes_not_assessed_and_reports_coverage():
    fs = [_f("deployment", "high"), _f("performance", "high")]
    with_wc = overall(score_categories(fs, _avail()))["score"]
    without = overall(score_categories(fs, _avail(wincollect=False)))
    assert without["score"] <= with_wc                                  # a synthetic 100 must not lift the overall score
    assert without["coverage"] == {"assessed": 7, "total": 8, "not_assessed": ["WinCollect"], "partial": []}
    assert overall(score_categories(fs, _avail()))["coverage"]["not_assessed"] == []


def test_synthetic_100_does_not_inflate_overall():
    fs = [_f(c, "high") for c in CATEGORIES if c != "wincollect"]
    missing = overall(score_categories(fs, _avail(wincollect=False)))["score"]
    synthetic = overall({**score_categories(fs, _avail()), "wincollect": {**score_categories([], _avail())["wincollect"]}})["score"]
    assert missing < synthetic                                          # a perfect WinCollect score would have lifted the overall score


def test_executive_summary_excludes_not_assessed_from_rankings():
    fs = [_f("notifications", "critical"), _f("performance", "high"), _f("logsources", "high")]
    cats = score_categories(fs, _avail(wincollect=False))
    s = fnd.executive_summary({}, overall(cats), cats, [])
    text = " ".join(s["paragraphs"])
    assert "WinCollect (" not in text                                   # never ranked with a score
    assert "WinCollect could not be assessed" in text and "weakest assessed areas" in text


def test_normalise_stored_upgrades_legacy_scores():
    legacy = {"categories": {"wincollect": {"key": "wincollect", "label": "WinCollect", "score": 100, "grade": "A", "data_available": False,
                                            "findings": {"critical": 0, "high": 0, "medium": 0, "low": 0}, "weight": 0.07},
                             "deployment": {"key": "deployment", "label": "Deployment", "score": 80, "grade": "B", "data_available": True,
                                            "findings": {"critical": 0, "high": 0, "medium": 1, "low": 0}, "weight": 0.16}}, "overall": {"score": 90}}
    out = scoring.normalise_stored(legacy)
    assert out["categories"]["wincollect"]["score"] is None and out["categories"]["deployment"]["assessment_status"] == "ASSESSED"
    assert out["overall"]["coverage"]["not_assessed"] == ["WinCollect"]


def test_category_bars_renders_with_not_assessed():
    from app.reports import charts
    cats = score_categories([_f("deployment", "high")], _avail(wincollect=False))
    assert charts.category_bars(cats)[:4] == b"\x89PNG" and charts.radar(cats)[:4] == b"\x89PNG"


def test_executive_pdf_has_no_wincollect_page_but_keeps_coverage_note():
    from reportlab.platypus import Spacer
    from app.reports import pdf_executive as px
    from app.reports.pdf_design import styles
    st = styles()
    story = px.wincollect_note({"wincollect": {}}, st)
    assert any(getattr(f, "text", "") == "WinCollect Assessment" for f in story)
    assert any(getattr(f, "text", "") == "WinCollect Assessment" for f in px.wincollect_note({"wincollect": {"total": 5, "coverage": "assessed"}}, st))
    assert "wincollect" not in __import__("inspect").getsource(px.build_executive).split("names = ")[1].split("]")[0]


# ---------------------------------------------------------------------------------- exports: PDF (both types), DOCX, PPTX
import copy
import io
import re

import pytest


@pytest.fixture(scope="module")
def na_model(client, admin_headers, completed_assessment):
    """The synthetic bundle with its WinCollect data removed and the scores recomputed as the pipeline would."""
    from app.db.base import session_scope
    from app.db.models import Assessment
    from app.reports.model import build_report_model

    with session_scope() as db:
        m = build_report_model(db, db.get(Assessment, completed_assessment))
    m = copy.deepcopy(m)
    m["wincollect"] = {}
    m["findings"] = [f for f in m["findings"] if f["category"] != "wincollect"]
    cats = score_categories([f for f in m["findings"]], _avail(wincollect=False))
    m["scores"] = {"categories": cats, "overall": overall(cats), "available": _avail(wincollect=False)}
    return m


def _flat(txt: str) -> str:
    return re.sub(r"\s+", " ", txt)


def test_exports_show_na_in_every_format(na_model):
    fitz = pytest.importorskip("pymupdf")
    from docx import Document

    from app.reports.docx_report import build_docx
    from app.reports.pdf import build_pdf
    from app.reports.pptx_report import build_pptx

    cfg = na_model["config"]
    cfg["sections"] = list(dict.fromkeys([*cfg["sections"], "wincollect", "health_score", "executive_summary", "logsources"]))
    det = fitz.open(stream=build_pdf(na_model, "detailed"), filetype="pdf")
    exe = fitz.open(stream=build_pdf(na_model, "executive"), filetype="pdf")
    det_t, exe_t = _flat(" ".join(p.get_text() for p in det)), _flat(" ".join(p.get_text() for p in exe))
    # detailed PDF: health score table + compact WinCollect section
    assert "Not Assessed" in det_t and "WinCollect" in det_t and "WinCollect (no data)" not in det_t
    assert not re.search(r"WinCollect\s+100\b", det_t)
    # executive PDF: coverage note, no dedicated WinCollect page, WinCollect never ranked as strongest
    assert "WinCollect Assessment" in exe_t and scoring.WINCOLLECT_NA_REASON in exe_t
    assert not re.search(r"strongest[^.]*WinCollect", exe_t) and "WinCollect (100)" not in exe_t
    assert not [p for p in exe if p.get_text().strip().startswith("WinCollect Analysis")]
    # DOCX
    d = Document(io.BytesIO(build_docx(na_model)))
    cells = [" | ".join(c.text for c in r.cells) for t in d.tables for r in t.rows]
    assert any(c.startswith("WinCollect | N/A | Not Assessed") for c in cells)
    assert not any(c.startswith("WinCollect | 100") for c in cells)
    # PPTX
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(build_pptx(na_model)))
    xml = " ".join(z.read(n).decode("utf8", "ignore") for n in z.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
    assert "WinCollect: Not Assessed (score N/A)" in xml and scoring.WINCOLLECT_NA_REASON in xml      # compact note on the Log Source slide, no extra slide
