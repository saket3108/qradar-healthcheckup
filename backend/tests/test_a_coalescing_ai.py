"""Event Coalescing AI analysis (cases A-E, severity, wording) and its integration into the PDF / DOCX / PPTX reports and the Report Builder."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.analysis import coalescing as co
from app.analysis import critical as crit
from app.analysis import findings as fnd
from app.analysis import logsources as la
from app.reports import coalescing_report, docx_report, pdf, pptx_report
from app.reports.model import ALL_SECTIONS, coalescing_relevant, effective_sections, protected_sections
from tests.test_a_dbstats import _model
from tests.test_coalescing import mk, src

NO_REP = "Event repetition data not available"


# ---- cases A-E and severity -------------------------------------------------------------------------

def test_case_a_enabled_has_no_concern_and_no_optimisation_claim():
    a = co.assess(src("a", 400, True), 99.0)
    assert a["case"] == "A" and a["severity"] == "healthy"
    assert a["message"] == "No configuration concern identified solely from the coalescing setting."
    assert "optimi" not in a["message"].lower() and "saving" not in a["message"].lower()


@pytest.mark.parametrize("store", [None, 40.0, 99.0])
def test_case_b_low_volume_is_informational_whatever_the_storage(store):
    a = co.assess(src("a", 2, False), store)
    assert a["case"] == "B" and a["severity"] == "info"
    assert "individual event records are needed" in a["message"] and "limited" in a["message"]


def test_case_c_uses_conditional_wording_and_never_claims_excess_storage():
    for eps in (10, 300):
        a = co.assess(src("a", eps, False), 40.0)
        assert a["case"] == "C" and a["severity"] == "medium"
        text = " ".join([a["message"], a["observation"], a["impact"], *a["recommendation"]]).lower()
        assert "if the source generates eligible repeated events" in a["message"].lower() or "if the source generates eligible repeated events" in text
        assert "may increase" in text or "may add" in text
        for bad in ("caused", "because of", "is the cause", "excessive", "wasting"):
            assert bad not in text, bad


def test_case_d_recommendation_steps_in_order_and_no_causal_claim():
    a = co.assess(src("Firewall01", 250, False), 90.0)
    assert a["case"] == "D" and a["severity"] == "high"
    assert "Potential event storage optimization opportunity" in a["message"]
    r = a["recommendation"]
    assert len(r) == 5
    for step, key in zip(r, ("Review the event repetition", "Validate whether individual event preservation", "Review the current Ariel storage", "Evaluate enabling event coalescing", "Monitor /store growth")):
        assert key in step, key
    text = " ".join([a["message"], a["observation"], a["impact"], *r]).lower()
    assert "caused" not in text and "because" not in text and "does not show whether" in text


def test_case_e_audit_source_keeps_setting_pending_confirmation_and_is_labelled_a_heuristic():
    a = co.assess(src("Audit_Server", 90, False), 85.0)
    assert a["case"] == "E" and a["severity"] in ("info", "medium")
    assert a["severity"] != "critical" and "heuristic" in a["observation"].lower()
    r = " ".join(a["recommendation"])
    assert "Confirm the audit and compliance requirements" in r and "keep coalescing disabled" in r and "capacity planning" in r
    assert "may be required for audit or compliance" in a["impact"]
    assert "intentionally disabled" in " ".join(co.analyse_coalescing([src("Audit_Server", 90, False)], 40.0)["ai_findings"])


@pytest.mark.parametrize("name", ["PCI_Gateway", "sox-db", "HIPAA_app", "Forensic01", "Compliance_proxy"])
def test_compliance_keywords(name):
    assert co.compliance_hint(src(name, 1, False))


def test_compliance_hint_absent_for_ordinary_names():
    assert not co.compliance_hint(src("Firewall01", 1, False))


@pytest.mark.parametrize("store,days,expected", [(None, None, "medium"), (79.0, None, "medium"), (80.0, None, "high"), (94.0, None, "high"), (95.0, None, "critical")])
def test_severity_boundaries_use_the_configured_thresholds(store, days, expected):
    assert co.assess(src("a", 250, False), store)["severity"] == expected


def test_critical_needs_independent_storage_evidence():
    assert co.assess(src("a", 5000, False))["severity"] != "critical"
    assert co.assess(src("a", 5000, False), 70.0)["severity"] != "critical"
    th = {**co.THRESHOLDS, "store_severe_pct": 99.0, "store_pressure_pct": 90.0}
    assert co.assess(src("a", 250, False), 96.0, None, th)["severity"] == "high"
    assert co.assess(src("a", 250, False), 99.5, None, th)["severity"] == "critical"


def test_thresholds_are_configurable_for_volume():
    th = {**co.THRESHOLDS, "high_eps": 500.0, "low_eps": 50.0}
    assert co.assess(src("a", 200, False), None, None, th)["case"] == "C"
    assert co.assess(src("a", 30, False), None, None, th)["case"] == "B"


def test_missing_eps_is_handled_without_inventing_numbers():
    a = co.assess(src("a", None, False), 90.0)
    assert a["severity"] in ("info", "medium", "high")
    assert "None" not in " ".join([a["message"], a["observation"], a["impact"]])


# ---- shared reporting model + checklist -------------------------------------------------------------

def _analyse(rows, store=92.0):
    return la.analyse_log_sources([dict(r) for r in rows], store_pct=store)


def test_records_follow_the_shared_model_and_state_missing_data():
    ls = _analyse([src("Firewall01", 250, False), src("Audit_Server", 90, False)])
    recs = ls["coalescing"]["records"]
    assert recs
    for r in recs:
        for k in ("category", "subcategory", "severity", "log_source", "coalescing", "average_eps", "storage_utilization", "observation", "impact", "recommendation", "checklist"):
            assert k in r, k
        assert r["category"] == "Log Sources" and r["subcategory"] == "Event Coalescing" and r["coalescing"] == "Disabled"
        assert NO_REP in r["impact"] or r.get("repetition") == NO_REP + "."
        assert r["checklist"]["repeated_events_identified"] is None          # unknown, never invented
        assert r["checklist"]["coalescing_disabled"] is True


def test_executive_numbers_are_consistent_with_the_records():
    ls = _analyse([src("a", 250, False), src("b", 120, False), src("c", 10, False), src("d", 2, False), src("e", 90, True), src("f", 1, None)])
    c = ls["coalescing"]
    assert c["total"] == 6 and c["enabled"] == 1 and c["disabled"] == 4 and c["not_available"] == 1
    assert c["high_eps_disabled"] == 2
    assert c["review_count"] == len(coalescing_report.records(c))
    assert c["high_critical_count"] == len(coalescing_report.detail_records(c))
    assert c["top_risk"] and all(r["severity"] in ("high", "critical") for r in c["top_risk"])


def test_narrative_never_states_the_setting_caused_storage_growth():
    ls = _analyse([src(f"fw{i}", 120, False) for i in range(4)])
    c = ls["coalescing"]
    text = " ".join([c["storage_correlation"] or "", c["executive_summary"], *c["ai_findings"], *c["recommendations"]]).lower()
    for bad in ("caused", "because", "is the reason", "proves"):
        assert bad not in text, bad
    assert "does not show whether" in text and c["repetition_data"] == NO_REP + "."


# ---- findings and the correlated critical roll-up ---------------------------------------------------

def test_finding_only_for_medium_or_above_and_never_critical_on_its_own():
    quiet = _analyse([src("a", 3, False), src("b", 1, False)], store=99.0)
    assert not [f for f in fnd.build_findings({"logsources": quiet}) if f["code"] == "LOGSOURCE_COALESCING_DISABLED"]
    moderate = _analyse([src("a", 300, False)], store=None)
    f = [x for x in fnd.build_findings({"logsources": moderate}) if x["code"] == "LOGSOURCE_COALESCING_DISABLED"]
    assert f and f[0]["severity"] == "medium" and NO_REP in f[0]["observation"]
    stressed = _analyse([src("a", 300, False)], store=90.0)
    f = [x for x in fnd.build_findings({"logsources": stressed}) if x["code"] == "LOGSOURCE_COALESCING_DISABLED"]
    assert f and f[0]["severity"] == "high"


def test_coalescing_merges_into_the_single_storage_finding():
    ls = _analyse([src("Firewall01", 250, False)], store=96.0)
    fs = fnd.build_findings({"logsources": ls})
    for i, f in enumerate(fs):
        f["id"] = f"f{i}"
    fs.append(dict(fnd.make_finding("DISK_CAPACITY", source="perf", severity="critical", observation="[EP1] /store is 96% used", title="Disk usage /store on EP1"), id="d1"))
    c = crit.critical_findings(fs)
    store = [x for x in c if "store" in x["title"].lower()]
    assert len(store) == 1                                           # one correlated assessment, not three duplicates
    assert store[0].get("supporting")
    assert "Firewall01" in " ".join(store[0]["supporting"]) or "Firewall01" in " ".join(str(v) for v in store[0].values())


def test_executive_lines_and_actions_are_not_capped():
    c = crit.critical_findings([mk(f"C{i}", "licensing", "high", f"finding {i}") for i in range(30)])
    assert len(crit.executive_lines(c)) == 30 and len(crit.remediation_actions(c)) == 30


# ---- report sections / options ----------------------------------------------------------------------

def test_coalescing_section_defaults_depend_on_relevant_findings():
    assert "coalescing" in ALL_SECTIONS
    assert "coalescing" in effective_sections(None, True)
    assert "coalescing" not in effective_sections(None, False)
    assert "coalescing" not in effective_sections(None, coalescing_relevant(_analyse([src("a", 1, False)])))
    assert coalescing_relevant(_analyse([src("a", 300, False)]))
    custom = ["cover", "licensing"]
    assert effective_sections(custom, True) == custom


def test_protected_sections_count_open_critical_and_high_only():
    fs = [mk("LOGSOURCE_COALESCING_DISABLED", "logsources", "high", "co"), mk("DISK_CAPACITY", "performance", "critical", "d"), mk("X", "performance", "high", "p"),
          mk("Y", "licensing", "medium", "m"), mk("Z", "licensing", "critical", "dismissed")]
    fs[-1]["status"] = "dismissed"
    assert protected_sections(fs) == {"coalescing": 1, "performance": 2}


def test_option_defaults_are_all_on():
    assert coalescing_report.options(None) == {"coalescing_summary": True, "coalescing_high_risk": True, "coalescing_recommendations": True}
    assert coalescing_report.options({"coalescing_high_risk": False})["coalescing_high_risk"] is False


# ---- exports ----------------------------------------------------------------------------------------

def _rows(n_high=3):
    rows = [src(f"HighVol{i:02d}", 100 + i, False) for i in range(n_high)]
    rows += [src("Audit_Server", 90, False), src("ModSrc01", 20, False), src("Tiny01", 1, False), src("Ok01", 90, True), src("Ok02", 5, True), src("Mystery", 5, None)]
    return rows


def _model_for(rows, store=96.0, sections=None, **cfg):
    ls = _analyse(rows, store)
    fs = fnd.build_findings({"logsources": ls})
    for i, f in enumerate(fs):
        f["id"] = f"f{i}"
    fs.append(dict(fnd.make_finding("DISK_CAPACITY", source="perf", severity="critical", observation="[EP1] /store is 96% used", title="Disk usage /store on EP1"), id="d1"))
    c = crit.critical_findings(fs)
    m = _model({})
    m.update(logsources={k: v for k, v in ls.items() if k != "sources"}, logsource_report=la.report_view(ls, True), coalescing=ls["coalescing"], findings=fs, critical_findings=c,
             critical_lines=crit.executive_lines(c), remediation_actions=crit.remediation_actions(c),
             summary={"headline": "h", "paragraphs": ["p"], "highlights": ["x"], "critical_findings": crit.executive_lines(c)})
    m["config"]["sections"] = sections or ["cover", "executive_summary", "logsources", "coalescing"]
    m["config"].update(cfg)
    return m


def _pdf(m):
    fitz = pytest.importorskip("pymupdf")
    return " ".join(" ".join(p.get_text().split()) for p in fitz.open(stream=pdf.build_pdf(m), filetype="pdf"))


def _docx(m):
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(m)))
    return " ".join(re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode()).replace("&amp;", "&").split())


def _pptx_slides(m):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(m)))
    names = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    return [" ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode()).replace("&amp;", "&").split()) for n in names]


@pytest.fixture(scope="module")
def model():
    return _model_for(_rows())


def test_every_high_and_critical_coalescing_record_reaches_all_three_reports(model):
    names = [r["log_source"] for r in coalescing_report.detail_records(model["coalescing"])]
    assert len(names) >= 3
    p, d, x = _pdf(model), _docx(model), " ".join(_pptx_slides(model))
    for n in names:
        assert n in p and n in d and n in x, n


def test_all_three_reports_carry_the_same_headline_numbers(model):
    c = model["coalescing"]
    p, d, x = _pdf(model), _docx(model), " ".join(_pptx_slides(model))
    assert "Event Coalescing Assessment" in p and "Event Coalescing Health Assessment" in d and "Event Coalescing &" in x
    for text in (p, d):
        assert NO_REP in text and "Recommendation" in text
    assert "Impact:" in p and "Observation" in d and "Potential Impact" in d
    assert str(c["total"]) in p and str(c["disabled"]) in d


def test_pdf_has_no_full_inventory_dump_and_no_debug_text(model):
    p = _pdf(model)
    sect = p.split("Event Coalescing Assessment Executive Summary")[1]
    assert "Ok01" not in sect and "Ok02" not in sect                        # enabled sources are not dumped individually
    for bad in ("None", "undefined", "NaN", "[object", "Traceback"):
        assert bad not in p.replace("None of", "").replace("None identified", ""), bad


def test_pptx_slide_and_detail_slide_exist_with_kpis_and_no_debug_text(model):
    s = _pptx_slides(model)
    main = next(t for t in s if "Event Coalescing & Storage Optimization" in t)
    for n in ("Total log sources", "Coalescing enabled", "Coalescing disabled"):
        assert n in main, n
    assert any("Event Coalescing - High-Risk Sources" in t for t in s)
    assert not [t for t in s if "undefined" in t or "NaN" in t or "[object" in t]


def test_pptx_paginates_every_high_risk_source_without_omission():
    m = _model_for([src(f"Big{i:02d}", 100 + i, False) for i in range(13)])
    names = [r["log_source"] for r in coalescing_report.detail_records(m["coalescing"])]
    assert len(names) == 13
    s = _pptx_slides(m)
    pages = [t for t in s if "Event Coalescing - High-Risk Sources" in t]
    assert len(pages) == 3 and "(1 of 3)" in pages[0] and "(3 of 3)" in pages[2]
    joined = " ".join(pages)
    assert all(n in joined for n in names)
    assert all(n in _pdf(m) and n in _docx(m) for n in names)


def test_option_toggles_remove_only_what_they_control():
    m = _model_for(_rows(), coalescing_high_risk=False)
    detail_first = coalescing_report.detail_records(m["coalescing"])[0]["log_source"]
    assert "Detailed Analysis of High and Critical Findings" not in _pdf(m)
    assert "Event Coalescing Assessment" in _pdf(m)
    m2 = _model_for(_rows(), coalescing_recommendations=False)
    assert detail_first in _pdf(m2)
    m3 = _model_for(_rows(), coalescing_summary=False)
    assert "Event Coalescing Assessment" in _pdf(m3)


def test_section_is_absent_when_it_is_not_selected_but_criticals_still_appear():
    m = _model_for(_rows(), sections=["cover", "executive_summary", "logsources"])
    p, d, x = _pdf(m), _docx(m), " ".join(_pptx_slides(m))
    assert "Event Coalescing Assessment" not in p and "Event Coalescing Health Assessment" not in d and "Event Coalescing & Storage Optimization" not in x
    for t in (p, d, x):
        assert "Store (/store) utilisation" in t          # the validated Critical finding is never dropped


def test_twenty_five_critical_and_high_findings_reach_all_three_reports():
    fs = [mk(f"C{i}", ("licensing", "performance", "deployment", "applications", "notifications")[i % 5], "critical" if i % 3 == 0 else "high", f"Distinct finding {i:02d}") for i in range(25)]
    c = crit.critical_findings(fs)
    m = _model({})
    m.update(critical_findings=c, critical_lines=crit.executive_lines(c), remediation_actions=crit.remediation_actions(c))
    m["config"]["sections"] = ["cover"]
    titles = [x["title"] for x in c]
    assert len(titles) == 25
    p, d, x = _pdf(m), _docx(m), " ".join(_pptx_slides(m))
    assert all(t in p and t in d and t in x for t in titles)


def test_enabled_only_assessment_states_no_concern():
    m = _model_for([src("a", 100, True), src("b", 5, True)], store=50.0)
    p = _pdf(m)
    assert "No configuration concern identified solely from the coalescing setting" in p
    assert "Potential event storage optimization opportunity" not in p


# ---- report-config API ------------------------------------------------------------------------------

def test_report_config_api_exposes_options_and_protected_sections(client, admin_headers, completed_assessment):
    base = f"/api/assessments/{completed_assessment}"
    body = client.get(f"{base}/report-config", headers=admin_headers).json()
    assert "protected_sections" in body and isinstance(body["protected_sections"], dict)
    cfg = body["config"]
    for k in coalescing_report.OPTION_KEYS:
        assert cfg[k] is True
    assert client.put(f"{base}/report-config", json={"coalescing_high_risk": False}, headers=admin_headers).status_code == 200
    try:
        assert client.get(f"{base}/report-config", headers=admin_headers).json()["config"]["coalescing_high_risk"] is False
    finally:
        client.put(f"{base}/report-config", json={"coalescing_high_risk": True}, headers=admin_headers)
