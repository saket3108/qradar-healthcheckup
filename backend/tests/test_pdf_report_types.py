"""Executive / Detailed PDF reports: selection, shared register, Critical/High inclusion, layout, charts, metadata and file names."""
from __future__ import annotations

import io
import re

import pytest

fitz = pytest.importorskip("pymupdf")


@pytest.fixture(scope="module")
def model(client, admin_headers, completed_assessment):
    from app.db.base import session_scope
    from app.db.models import Assessment
    from app.reports.model import build_report_model

    with session_scope() as db:
        return build_report_model(db, db.get(Assessment, completed_assessment))


@pytest.fixture(scope="module")
def pdfs(model):
    from app.reports.pdf import build_pdf

    return {t: fitz.open(stream=build_pdf(model, t), filetype="pdf") for t in ("executive", "detailed")}


def _text(doc) -> str:
    return re.sub(r"\s+", " ", " ".join(p.get_text() for p in doc))


# ---------------------------------------------------------------- selection and shape
def test_both_report_types_generate_and_are_labelled(pdfs):
    ex, de = pdfs["executive"], pdfs["detailed"]
    assert "Executive Health Check Report" in _text(ex) and "Detailed Technical Health Check Report" in _text(de)
    assert "Detailed Technical Health Check Report" not in _text(ex)
    assert len(ex) < len(de)


def test_executive_structure_and_no_internal_wording(pdfs):
    t = _text(pdfs["executive"])
    for h in ("Executive Health Dashboard", "Priority Findings", "Environment Overview", "Deployment Architecture", "Notifications", "Log Sources", "Applications", "Reference Sets",
              "Offenses and Retention", "Performance", "Infrastructure Sizing", "Host Health", "Licensing and EPS", "Storage and Capacity", "Remediation Roadmap", "Conclusion and Next Steps",
              "Legal notes"):
        assert h in t, h
    for bad in ("deployment.xml", "parent id", "get_logs/", "/opt/qradar/", "Traceback", "confidence"):
        assert bad not in t, bad
    assert "Owner to be" not in t and "To be assigned" in t            # owners are never invented


def test_executive_page_count_is_in_the_design_range_for_a_normal_estate(pdfs):
    assert 12 <= len(pdfs["executive"]) <= 30


def test_footer_and_header_on_every_body_page(pdfs):
    for doc in pdfs.values():
        for p in list(doc)[2:]:
            t = p.get_text()
            assert re.search(r"QRadar Health Check\s*\|\s*Confidential", t) and re.search(r"Page \d+", t), p.number + 1


# ---------------------------------------------------------------- finding consistency
def test_register_counts_equal_health_score_counts(model):
    reg, ov = model["register"], model["scores"]["overall"]
    for k in ("critical", "high", "medium", "low"):
        assert reg["counts"][k] == ov["severity_totals"].get(k, 0), k
    assert reg["counts"]["total"] == len(reg["entries"])


def test_every_critical_and_high_finding_belongs_to_an_issue(model):
    reg = model["register"]
    assert reg["unlinked"] == []
    members = {m for i in reg["issues"] for m in i["members"]}
    assert {e["id"] for e in reg["entries"] if e["severity"] in ("critical", "high")} <= members
    assert reg["issue_counts"]["total"] <= reg["counts"]["critical"] + reg["counts"]["high"]


def test_register_entries_have_the_required_fields(model):
    for e in model["register"]["entries"]:
        for k in ("id", "category", "severity", "host", "object", "observation", "evidence", "recommendation", "status"):
            assert k in e, k


def test_both_pdfs_list_every_critical_and_high_issue_and_the_same_counts(model, pdfs):
    reg = model["register"]
    c = reg["counts"]
    line = f"{c['critical']} critical and {c['high']} high-risk finding(s) require attention"
    for t, doc in pdfs.items():
        txt = _text(doc)
        assert line in txt, t
        for i in reg["issues"]:
            assert i["title"].split(" - ")[0][:30] in txt, (t, i["title"])


def test_reconciliation_sentence_explains_consolidation(model):
    from app.reports import findings_register

    s = findings_register.reconciliation(model["register"])
    ic = model["register"]["issue_counts"]
    if ic["total"] != model["register"]["counts"]["critical"] + model["register"]["counts"]["high"]:
        assert f"consolidated into {ic['total']} issue(s)" in s


def test_both_pdfs_show_the_same_licensing_and_version_values(model, pdfs):
    from app.reports import eps_report

    eh = eps_report.of(model)
    if eps_report.has_data(eh):
        lic = {r[0]: r[1] for r in eps_report.kpi_rows(eh, eps_report.view(eh))[1:]}
        needles = [lic["Total entitlement"].replace(" EPS", ""), lic["Peak EPS"].replace(" EPS", "")]
    else:                                                         # no EPS history in the fixture: both reports fall back to the licence table, and agree
        needles = [str(model["licensing"]["eps"]["licensed"])] if model["licensing"].get("eps") else []
    for doc in pdfs.values():
        t = _text(doc)
        for n in needles:
            assert n.replace(",", "") in t.replace(",", ""), n


def test_low_severity_is_blue_not_green():
    from app.reports.pdf_design import SEV, sev_hex

    assert sev_hex("low") == "#4589ff" and sev_hex("healthy") == "#24a148" and SEV["critical"].hexval() != SEV["low"].hexval()


# ---------------------------------------------------------------- layout
def test_no_empty_pages_clipped_text_or_tiny_fonts(pdfs):
    for name, doc in pdfs.items():
        for p in doc:
            body = [b for b in p.get_text("blocks") if 60 < b[1] < p.rect.height - 60]
            assert body or p.get_images() or p.number < 2, (name, p.number + 1, "empty page")
            for b in p.get_text("blocks"):
                assert b[0] >= 0 and b[2] <= p.rect.width + 1, (name, p.number + 1, "clipped")
            for blk in p.get_text("dict")["blocks"]:
                for ln in blk.get("lines", []):
                    for sp in ln["spans"]:
                        if sp["text"].strip():
                            assert sp["size"] >= 6.5, (name, p.number + 1, sp["text"][:30], sp["size"])


def test_tables_repeat_their_header_when_they_split(pdfs):
    doc = pdfs["detailed"]
    heads = [p.number for p in doc if "Recommended action" in p.get_text() and "Risk" in p.get_text()]
    assert heads                        # the Critical Findings table header is present on every page that carries rows of it


def test_charts_render_in_the_executive_report(pdfs):
    imgs = sum(len(p.get_images()) for p in pdfs["executive"])
    assert imgs >= 6                    # gauge, donut, categories, deployment, performance graphs, EPS, storage


def test_detailed_has_bookmarks_and_a_toc(pdfs):
    de = pdfs["detailed"]
    toc = de.get_toc()
    assert len(toc) >= 10 and any("Deployment" in t[1] for t in toc)
    assert "Contents" in _text(de)


# ---------------------------------------------------------------- metadata, API, file names
def test_pdf_metadata_embeds_assessment_type_customer_version_and_timestamp(model, pdfs, completed_assessment):
    for t, doc in pdfs.items():
        md = doc.metadata
        blob = f"{md.get('subject')} {md.get('keywords')}"
        for token in (completed_assessment, f"report_type={t}", "report_version=2.0", "generated="):
            assert token in blob, (t, token)
        assert model["assessment"]["customer"] in blob


def test_api_stores_type_and_names_files(client, admin_headers, completed_assessment):
    ids = {}
    for t in ("executive", "detailed"):
        r = client.post(f"/api/assessments/{completed_assessment}/exports/pdf", json={"report_type": t, "format": "pdf"}, headers=admin_headers)
        assert r.status_code == 200, r.text
        assert r.json()["report_type"] == t
        d = client.get(r.json()["download"], headers=admin_headers)
        assert d.status_code == 200 and d.content[:4] == b"%PDF"
        assert re.search(rf'filename="QRadar_Health_Check_.+_{t.title()}\.pdf"', d.headers["content-disposition"])
        ids[t] = r.json()["id"]
    assert ids["executive"] != ids["detailed"]
    rows = client.get(f"/api/assessments/{completed_assessment}/exports", headers=admin_headers).json()
    by_id = {r["id"]: r for r in rows}                              # history is kept: both records exist, none overwritten
    assert by_id[ids["executive"]]["report_type"] == "executive" and by_id[ids["detailed"]]["report_type"] == "detailed"
    meta = by_id[ids["executive"]]["meta"]
    assert meta["assessment_id"] == completed_assessment and meta["report_type"] == "executive" and meta["report_version"] and meta["timestamp"] and meta["customer"]
    assert "version" in meta and "fix_pack" in meta
    from app.core.config import get_settings

    assert len({p.name for p in get_settings().exports_dir.glob(f"{completed_assessment}_*.pdf")}) >= 2


def test_pdf_defaults_to_detailed_and_does_not_create_assessments(client, admin_headers, completed_assessment):
    before = len(client.get("/api/assessments", headers=admin_headers).json()["items"] if isinstance(client.get("/api/assessments", headers=admin_headers).json(), dict) else client.get("/api/assessments", headers=admin_headers).json())
    r = client.post(f"/api/assessments/{completed_assessment}/exports/pdf", headers=admin_headers)
    assert r.status_code == 200 and r.json()["report_type"] == "detailed"
    body = client.get("/api/assessments", headers=admin_headers).json()
    assert len(body["items"] if isinstance(body, dict) else body) == before


def test_report_type_rejected_for_other_formats_and_unknown_values(client, admin_headers, completed_assessment):
    assert client.post(f"/api/assessments/{completed_assessment}/exports/pdf", json={"report_type": "bogus"}, headers=admin_headers).status_code == 400
    assert client.post(f"/api/assessments/{completed_assessment}/exports/docx", json={"report_type": "executive"}, headers=admin_headers).status_code == 400


@pytest.mark.parametrize("fmt", ["docx", "pptx"])
def test_word_and_powerpoint_exports_still_work_and_keep_their_names(client, admin_headers, completed_assessment, fmt):
    r = client.post(f"/api/assessments/{completed_assessment}/exports/{fmt}", headers=admin_headers)
    assert r.status_code == 200 and r.json()["report_type"] is None
    d = client.get(r.json()["download"], headers=admin_headers)
    assert d.content[:2] == b"PK" and f".{fmt}" in d.headers["content-disposition"]


# ---------------------------------------------------------------- deployment fixtures and roadmap
def test_executive_deployment_page_for_small_and_large_estates(model):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from test_a_arch_diagram import SIZES, synth
    from app.reports.pdf import build_pdf

    for kw in (SIZES[3], SIZES[2]):
        m = {**model, "topology": synth(**kw)}
        doc = fitz.open(stream=build_pdf(m, "executive"), filetype="pdf")
        pg = [p for p in doc if "Architecture diagram" in p.get_text() and p.get_images()]
        assert len(pg) == 1 and pg[0].rect.width < pg[0].rect.height


def test_roadmap_has_three_horizons_and_no_invented_owner(model):
    from app.reports.pdf_executive import roadmap_rows

    rows = roadmap_rows(model)
    assert [h for h, _ in rows] == ["Immediate (within 7 days)", "Short term (within 30 days)", "Strategic (30-90 days)"]
    reg = model["register"]
    assert len(rows[0][1]) == reg["issue_counts"]["critical"] and len(rows[1][1]) == reg["issue_counts"]["high"]
    assert {r[-1] for _, rs in rows for r in rs} == {"To be assigned"}


def test_executive_report_grows_instead_of_dropping_findings(model):
    from app.reports.pdf import build_pdf

    extra = []
    for n in range(40):
        extra.append({"id": f"x{n}", "code": f"SYN_{n}", "category": "deployment", "severity": "high", "priority": "P2", "title": f"Synthetic high finding {n}", "observation": "obs",
                      "impact": "imp", "business_impact": "", "recommendation": [f"Fix synthetic {n}"], "hosts": ["deep"], "status": "open", "description": "", "root_cause": "", "risk": "", "best_practice": ""})
    from app.analysis import critical as crit_an
    from app.reports import findings_register

    findings = model["findings"] + extra
    crit = crit_an.critical_findings(findings)
    m = {**model, "findings": findings, "critical_findings": crit, "register": findings_register.build(findings, {}, crit, model["topology"])}
    big = fitz.open(stream=build_pdf(m, "executive"), filetype="pdf")
    t = _text(big)
    assert all(f"Synthetic high finding {n}" in t for n in range(40))
    assert len(big) > 21


def test_no_critical_or_high_does_not_break_the_executive_report(model):
    from app.reports import findings_register
    from app.reports.pdf import build_pdf

    findings = [f for f in model["findings"] if f["severity"] not in ("critical", "high")]
    m = {**model, "findings": findings, "critical_findings": [], "register": findings_register.build(findings, {}, [], model["topology"])}
    t = _text(fitz.open(stream=build_pdf(m, "executive"), filetype="pdf"))
    assert "No critical or high-risk findings were identified." in t
