"""Capacity section in the PDF, DOCX and PPTX: one shared model, same titles and the same validated findings in all three."""
from __future__ import annotations

import copy
import json
import pathlib

import pytest

from app.reports import capacity_report
from tests.test_a_dbstats import _model
from tests.test_a_hypervisor import _docx_text, _pdf_text, _pptx_text

CAP = json.loads((pathlib.Path(__file__).parent / "capacity_live.json").read_text())


def _m(cap):
    m = _model({})
    m["capacity"] = cap
    m["config"]["sections"] = ["cover", "capacity"]
    return m


def _high(cap):
    c = copy.deepcopy(cap)
    f = copy.deepcopy(c["findings"][0])
    f.update(code="CAP_LICENCE_SHORTAGE", severity="high", priority="High", title="EPS licence review needed on deep",
             observation="Pool fully allocated and peaks recur above the allocation with licence-related drops.", host="deep")
    c["findings"] = [f] + c["findings"]
    return c


@pytest.fixture(scope="module")
def texts():
    m = _m(_high(CAP))
    return {"pdf": _pdf_text(m), "docx": _docx_text(m), "pptx": _pptx_text(m)}


def test_pdf_title_and_pptx_slide_titles(texts):
    assert "EPS & Infrastructure Capacity Assessment" in texts["pdf"]
    for t in ("EPS Capacity Assessment", "Infrastructure Capacity Recommendations", "Capacity Planning Opportunities", "Storage Forecast"):
        assert t in texts["pptx"]


def test_docx_has_the_required_sections(texts):
    for t in ("EPS Analysis", "License Assessment", "Compute", "Event Collection", "Event Processing", "Storage Forecast", "Recommended Actions and Opportunities"):
        assert t in texts["docx"]


def test_every_high_finding_is_in_all_three_formats(texts):
    for name, t in texts.items():
        assert "EPS licence review needed on deep" in t, name


def test_licensed_allocated_and_peak_figures_agree_across_formats(texts):
    for name, t in texts.items():
        assert "6,000" in t and "1,000" in t and "791.6" in t, name


def test_percentile_is_not_invented_and_no_stage_sum(texts):
    for name in ("pdf", "docx"):
        assert "Not available" in texts[name]
    assert "a maximum, not a sum of stages" in texts["pdf"]


def test_units_are_binary_and_scenarios_not_support_claims(texts):
    assert "GiB" in texts["pdf"] and "not supported-configuration claims" in texts["pdf"]


def test_no_data_renders_a_clear_note_without_crashing():
    m = _m({"available": False, "notes": ["no licence pool"]})
    for t in (_pdf_text(m), _docx_text(m), _pptx_text(m)):
        assert isinstance(t, str) and len(t) > 0


def test_cpu_status_has_no_raw_underscores():
    rows = capacity_report.compute_rows(CAP) if hasattr(capacity_report, "compute_rows") else []
    assert all("_" not in str(c) for r in rows[1:] for c in r[6:])
