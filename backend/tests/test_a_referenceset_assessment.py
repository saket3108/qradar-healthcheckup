"""Reference Set Assessment: analysis, scoring integration and PDF / DOCX / PPTX output."""
import io
import re
import zipfile

import pytest

from app.analysis import findings as fnd
from app.analysis import referencesets as R
from app.analysis import scoring
from app.reports import docx_report, pdf, pptx_report, refset_report


def _rows():
    return [
        {"id": 1, "name": "Threat_IP_List", "current_count": "1200000", "time_to_live": None},
        {"id": 2, "name": "Malware_Hashes", "current_count": "650000", "time_to_live": "30 days"},
        {"id": 3, "name": "Blocked_URLs", "current_count": "180000", "time_to_live": None},
        {"id": 4, "name": "Allowed_Hosts", "current_count": "45000", "time_to_live": "2 mons"},
        *[{"id": 10 + i, "name": f"Small_{i}", "current_count": str(100 + i), "time_to_live": "168:00:00" if i % 2 else None} for i in range(30)],
    ]


def _a(**kw):
    return R.analyse_referencesets(_rows(), **kw)


def test_ttl_parser_handles_real_qradar_formats():
    assert R.parse_ttl("30 days")[:3:2] == (True, 30 * 86400)
    assert R.parse_ttl("2 mons") == (True, "60 days", 60 * 86400)
    assert R.parse_ttl("168:00:00") == (True, "7 days", 7 * 86400)
    assert R.parse_ttl("1 day 02:00:00")[2] == 93600
    assert R.parse_ttl("01:00:00") == (True, "1 hour", 3600)
    for none in (None, "", "0", "None", "null"):
        assert R.parse_ttl(none) == (False, "No TTL", None)


def test_size_tiers_and_special_finding():
    by = {x["name"]: x for x in _a()["items"]}
    assert by["Threat_IP_List"]["risk"] == "Critical" and by["Threat_IP_List"]["very_large"]
    assert by["Threat_IP_List"]["action"] == "Consultant Attention Required"
    assert by["Malware_Hashes"]["risk"] == "Critical" and by["Blocked_URLs"]["risk"] == "High" and by["Allowed_Hosts"]["risk"] == "Warning"
    assert by["Small_0"]["risk"] == "Low"
    assert R.evaluate_reference_set({"name": "x", "current_count": 10_000})["risk"] == "Warning"
    assert R.evaluate_reference_set({"name": "x", "current_count": 100_000})["risk"] == "Warning"
    assert R.evaluate_reference_set({"name": "x", "current_count": 100_001})["risk"] == "High"
    assert R.evaluate_reference_set({"name": "x", "current_count": 500_001})["risk"] == "Critical"


def test_executive_summary_counts_are_exact():
    a = _a()
    assert a["total_reference_sets"] == 34 and a["over_100k_count"] == 3 and a["over_500k_count"] == 2 and a["over_1m_count"] == 1
    assert a["large_without_ttl_count"] == 2 and a["consultant_attention"] == ["Threat_IP_List"]
    text = " ".join(a["executive_summary"])
    assert "34 reference sets were identified." in text and "3 reference sets exceed 100,000 entries." in text
    assert "2 reference sets exceed 500,000 entries" in text and "2 large reference sets do not have a TTL configured." in text
    assert "Consultant Attention Required" in text


def test_per_set_analysis_has_observation_risk_ttl_review_and_recommendation():
    by = {x["name"]: x for x in _a()["items"]}
    t = by["Threat_IP_List"]
    assert t["observation"].startswith("Reference set Threat_IP_List currently contains 1.2 million entries.")
    assert "Reference Set Management responsiveness" in t["risk_text"]
    assert t["ttl_review"] == "No TTL configured. Entries may continue growing indefinitely."
    assert any("Consider implementing a TTL" in r for r in t["recommendation_list"]) and any("operationally required" in r for r in t["recommendation_list"])
    m = by["Malware_Hashes"]
    assert m["ttl_review"] == "TTL is configured (30 days). Review whether the current retention period remains appropriate."


def test_report_sets_are_top10_plus_critical_and_high_never_the_inventory():
    a = _a()
    names = [x["name"] for x in a["report_sets"]]
    assert len(a["top_10_largest"]) == 10 and len(names) == 10 and names[:3] == ["Threat_IP_List", "Malware_Hashes", "Blocked_URLs"]
    assert len(refset_report.table_rows(a)) == 10 and len(a["items"]) == 34
    many = R.analyse_referencesets([{"name": f"S{i}", "current_count": 600_000 + i} for i in range(15)])
    assert len(many["report_sets"]) == 15      # every Critical set is reported even beyond the top ten


def test_tomcat_correlation_needs_both_large_sets_and_real_evidence():
    quiet = {"console": {"services": {"tomcat": {"server_starts": ["a"]}}, "categories": {}}}
    assert not _a(host_logs=quiet)["tomcat_correlation"]["detected"]                       # a Tomcat service alone is not evidence
    noisy = {"console": {"categories": {"tomcat": {"count": 500}}, "services": {}}}
    c = _a(host_logs=noisy)["tomcat_correlation"]
    assert c["detected"] and "Several large reference sets were identified" in c["message"] and "500 Tomcat" in c["message"]
    restarts = {"console": {"services": {"tomcat": {"server_starts": ["1", "2", "3"]}}, "categories": {}}}
    assert "2 Tomcat restart(s)" in _a(host_logs=restarts)["tomcat_correlation"]["evidence"][0]
    assert _a(applications={"items": [{"name": "Pulse", "status": "error"}]})["tomcat_correlation"]["detected"]
    small = R.analyse_referencesets([{"name": "s", "current_count": 50}], host_logs=noisy)
    assert not small["tomcat_correlation"]["detected"]


def test_findings_feed_performance_application_and_overall_scores():
    a = _a(host_logs={"console": {"categories": {"tomcat": {"count": 5}}}})
    fs = fnd.build_findings({"referencesets": a})
    cats = {f["category"] for f in fs}
    assert {"performance", "applications"} <= cats and {"REFSET_NO_TTL_LARGE", "REFSET_OVER_500K", "REFSET_VERY_LARGE", "REFSET_TOMCAT_CORRELATION", "REFSET_APP_IMPACT"} <= {f["code"] for f in fs}
    avail = {c: True for c in scoring.CATEGORIES}
    with_rs = scoring.score_categories(fs, avail)
    clean = scoring.score_categories([], avail)
    assert with_rs["performance"]["score"] < clean["performance"]["score"] and with_rs["applications"]["score"] < clean["applications"]["score"]
    assert scoring.overall(with_rs)["score"] < scoring.overall(clean)["score"]


def test_no_large_sets_means_no_findings_and_no_score_change():
    small = R.analyse_referencesets([{"name": "s", "current_count": 80}, {"name": "t", "current_count": 9000}])
    assert small["findings"] == [] and not small["tomcat_correlation"]["detected"]
    assert "No reference set exceeds 100,000 entries" in small["key_findings"][0]


def test_empty_input_is_unavailable():
    assert R.analyse_referencesets(None)["available"] is False and R.analyse_referencesets([])["items"] == []


def _model(a):
    return {"assessment": {"id": "x", "name": "t", "customer": "Acme", "consultant": "C", "source_filename": "b.tar.gz", "generated": "01 January 2026", "version": "7.5"},
            "config": {"title": "QRadar Health Check Assessment", "sections": ["cover", "referencesets"], "notes": "", "classification": "Confidential", "next_steps": [],
                       "logo_path": None, "full_log_source_inventory": False},
            "comments": {}, "scores": {"categories": {}, "overall": {}}, "summary": {"headline": "", "paragraphs": [], "highlights": []}, "environment": {},
            "topology": {"nodes": [], "edges": [], "ha": {"pairs": []}}, "deployment_checks": [], "notifications": {"items": []}, "offenses": {}, "logsources": {},
            "logsource_report": {}, "wincollect": {}, "applications": {"items": []}, "referencesets": a, "performance_hosts": {}, "performance_assessments": [],
            "sizing": {}, "hosts": {}, "licensing": {}, "autoupdate": {}, "findings": [], "top_recommendations": [], "manifest": {}, "kb": {}, "plan": {}}


@pytest.fixture(scope="module")
def large():
    return _a(host_logs={"console": {"categories": {"tomcat": {"count": 500}}}})


def test_pdf_has_reference_set_findings_and_consultant_text(large):
    fitz = pytest.importorskip("pymupdf")
    text = " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(_model(large)), filetype="pdf"))
    for needle in ("Reference Set Assessment", "34 reference sets were identified", "Top risk reference sets", "Reference Set Findings", "Threat_IP_List", "1,200,000", "No TTL",
                   "Needs Review", "Consultant Attention Required", "Observation:", "TTL review:", "Recommendation:", "Several large reference sets were identified"):
        assert needle in text, needle
    assert "Small_5" not in text           # the inventory is not dumped


def test_docx_has_consultant_narrative(large):
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(_model(large))))
    text = re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode())
    for needle in ("Reference Set Assessment", "Multiple large reference sets were identified", "Reviewing lifecycle management and retention strategy",
                   "Threat_IP_List", "1,200,000", "TTL is configured (30 days)", "Consultant Attention Required"):
        assert needle in text, needle
    assert "Small_5" not in text


def test_pptx_has_dedicated_slide_with_chart(large):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(_model(large))))
    slides = {n: re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)}
    hit = [n for n, t in slides.items() if "Reference Set Assessment" in t]
    assert len(hit) == 1
    t = slides[hit[0]]
    for needle in ("Total Reference Sets", "Sets &gt; 100K", "Large Sets Without TTL", "Top 5 largest", "Threat_IP_List", "Key findings", "Recommendations"):
        assert needle in t, needle
    rels = z.read(hit[0].replace("slides/", "slides/_rels/") + ".rels").decode()
    assert "../media/" in rels                                   # the Largest Reference Sets chart image


def test_section_registered_and_old_configs_upgraded():
    from app.reports.model import ALL_SECTIONS, SECTION_LABELS, effective_sections
    assert SECTION_LABELS["referencesets"] == "Reference Set Assessment" and ALL_SECTIONS.index("referencesets") == ALL_SECTIONS.index("applications") + 1
    old = [s for s in ALL_SECTIONS if s != "referencesets"]
    assert effective_sections(old).index("referencesets") == effective_sections(old).index("applications") + 1


def test_real_stored_assessment_endpoint(client, admin_headers, completed_assessment):
    r = client.get(f"/api/assessments/{completed_assessment}/referencesets", headers=admin_headers)
    d = r.json()
    assert r.status_code == 200 and "available" in d
    if d["available"]:       # real pipeline output for the sample bundle
        assert d["total_reference_sets"] == len(d["items"]) and len(d["top_10_largest"]) == min(10, d["total_reference_sets"])
        assert all("observation" in x and "ttl_review" in x for x in d["items"])
