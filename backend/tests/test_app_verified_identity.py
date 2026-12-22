"""Permanent regression tests for the recurring defect: generic application names ("Threat monitoring") and the vague sentence
"No action. Re-assess if the evidence changes." reaching the Applications tab and the reports.

Covers: verified catalog integrity, the forbidden-wording gate for every recommendation case (A-E), stale stored assessments being repaired through the real
API without a new get_logs upload, API / report consistency and the unverified-entry rule.
"""
from __future__ import annotations

import html
import json
import re

import pytest

from app.analysis import app_catalog, app_reco, verified_catalog as vcat
from tests.test_a_app_reco import BASE, ENV, LIC, LOGS, STATUS, TM_NAME, TM_URL, app, get, pkg, run

OLD_SENTENCE = "No action. Re-assess if the evidence changes."


def _all_text(reco: dict) -> str:
    return json.dumps(reco, ensure_ascii=False)


# ---- verified catalog ------------------------------------------------------------------------------------------------------------------------------------

def test_verified_catalog_file_is_complete_and_names_are_unique_per_listing():
    ents = vcat.entries()
    assert ents and vcat.refreshed_on()
    for cid, e in ents.items():
        assert e["catalog_id"] == cid and e["verification_status"] == "VERIFIED"
        assert e["official_name"] and e["display_name"] and e["publisher"] and e["listing_version"]
        assert e["type"] in ("Application", "Content Extension")
        assert e["catalog_url"] == f"https://apps.xforce.ibmcloud.com/hub/extension/{cid}"
    assert vcat.get("not-a-real-id") is None and vcat.get(None) is None


def test_threat_monitoring_is_a_content_extension_not_an_application():
    e = vcat.get("IBMQRadar:IBMContentPackageInternalThreat")
    assert e["official_name"] == TM_NAME and e["type"] == "Content Extension"


def test_no_generic_name_survives_anywhere_in_a_generated_result():
    text = _all_text(run(pkgs=BASE))
    assert not re.search(r'"(name|official_name)": "Threat [Mm]onitoring"', text)
    assert "Network Traffic Analysis (Flow-based Capability)" not in text
    assert text.count(TM_NAME) >= 2


def test_substring_match_never_renames_unrelated_installed_products():
    """'Threat Monitoring' inside another product's name must not be treated as (or renamed to) the verified extension."""
    other = pkg(7, "Acme Threat Monitoring Toolkit", "3")
    r = run(pkgs=BASE + [other])
    tm = get(r, "threat_monitoring")
    assert tm["status"] != "Already Installed" and tm["name"] == TM_NAME
    assert not any(d["label"] == "Acme Threat Monitoring Toolkit" for d in tm["detected"])


def test_installed_extension_is_recognised_by_its_verified_identity_and_original_name_is_kept():
    r = run(pkgs=BASE + [pkg(8, TM_NAME, "3", version="3.2.0")])
    tm = get(r, "threat_monitoring")
    assert tm["status"] == "Already Installed" and tm["installed_version"] == "3.2.0" and tm["name"] == TM_NAME


# ---- recommendation wording (cases A-E) ------------------------------------------------------------------------------------------------------------------

def test_obsolete_sentence_is_never_generated_in_any_scenario():
    scenarios = [run(pkgs=BASE), run(), run(pkgs=BASE, env={}), run(pkgs=BASE, env={"version": "7.3.2"}), run(pkgs=BASE, env={"version": "7.6.0", "fix_pack": "FP1"}),
                 run(apps=[app("IBM QRadar Hub", 1053), app("QRadar Pulse", 1052)], pkgs=BASE + [pkg(8, TM_NAME, "3")]),
                 run(apps=[app("IBM QRadar Investigation Assistant", 1057, "error", "critical")], pkgs=BASE)]
    for r in scenarios:
        assert not app_reco.forbidden_in(_all_text(r)), app_reco.forbidden_in(_all_text(r))
        assert OLD_SENTENCE not in _all_text(r) and "Re-assess" not in _all_text(r)


def test_forbidden_phrase_detector_catches_all_variants():
    for v in (OLD_SENTENCE, "no action.  re-assess if the evidence changes", "Reassess if the evidence changes", "Re-assess if the evidence changes"):
        assert app_reco.forbidden_in(v), v
    assert not app_reco.forbidden_in("This application is already installed. No additional installation is required.")


def test_case_a_already_installed_wording_and_no_up_to_date_claim():
    r = run(apps=[app("IBM QRadar Hub", 1053, version="3.9.3")], pkgs=BASE)
    h = get(r, "hub")
    t = " ".join(h["recommendation"])
    assert "already installed" in t and "No additional installation is required" in t
    assert not re.search(r"up[- ]to[- ]date|healthy|latest", t.replace("does not establish whether it is the latest", ""))


def test_case_a_without_version_does_not_claim_current():
    h = get(run(apps=[app("IBM QRadar Hub", 1053, version="")], pkgs=BASE), "hub")
    assert "could not be read" in " ".join(h["recommendation"]) and "current" in " ".join(h["recommendation"])


def test_case_b_not_applicable_wording():
    r = run(pkgs=BASE)
    na = get(r, "custom_properties")
    assert na["status"] == "Not Applicable"
    assert "not required based on the findings available in this assessment" in na["recommendation"][0]


def test_case_c_optional_wording():
    d = get(run(pkgs=BASE), "dns_analyzer")
    assert d["status"] == "Optional"
    assert d["recommendation"][0] == "This application is optional."
    assert "Consider it if the organization requires the additional monitoring capabilities it provides." in d["recommendation"]


def test_case_d_compatibility_not_confirmed_wording():
    tm = get(run(pkgs=BASE), "threat_monitoring")           # the listing documents no minimum QRadar release
    assert tm["status"] == "Compatibility Review Required" and tm["compatibility"]["state"] == "review"
    assert "Compatibility with the detected QRadar version has not been confirmed." in " ".join(tm["recommendation"])
    assert "official IBM Application Exchange listing" in " ".join(tm["recommendation"])


def test_case_e_no_supported_recommendation_for_unverified_entry():
    cap = {"id": "x", "catalog_ids": [], "capability": "Some Capability", "phase": 2, "relevance": "always", "when_relevant": "Recommended", "aliases": [], "app_ids": [],
           "impact": 2, "effort": 2, "value": 2, "benefit_business": "b", "benefit_technical": "t", "prereq": []}
    from app.parsers.content_ext import parse_content_packages
    r = app_reco.analyse_app_reco({"items": []}, parse_content_packages(BASE, None, STATUS), list(LOGS), [], LIC, ENV, catalog=[cap])
    i = r["items"][0]
    assert "No specific recommendation is supported by the available assessment evidence." in i["recommendation"]
    assert i["verification_status"] == "UNVERIFIED" and i["app_exchange_url"] is None and i["official_name"] is None


def test_every_recommendation_answers_what_why_evidence_action_and_compatibility():
    for i in run(pkgs=BASE)["items"]:
        assert i["name"] and i["purpose"] and i["why"] and i["recommendation"] and i["compatibility"]["text"] and i["evidence"] is not None
        assert i["technical_benefit"] and i["business_benefit"]


def test_compatibility_claims_come_only_from_the_listing():
    r = run(pkgs=BASE, env={"version": "7.6.0", "fix_pack": "FP1"})
    ucm = get(r, "use_case_manager")
    assert ucm["compatibility"]["state"] == "verified" and "documents QRadar 7.5.0" in ucm["compatibility"]["text"]
    assert get(run(pkgs=BASE, env={"version": "7.3.2"}), "use_case_manager")["compatibility"]["state"] == "unsupported"
    assert get(run(pkgs=BASE, env={}), "use_case_manager")["compatibility"]["state"] == "review"


# ---- stored assessments / API / reports ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def own_assessment(client, admin_headers, sample_bundle):
    """Module-owned assessment: other modules delete the shared session-scoped one, so these tests must not depend on test order."""
    from app.pipeline import dispatch
    with open(sample_bundle, "rb") as fh:
        up = client.post("/api/uploads/direct", files={"file": ("troubled.tar.gz", fh, "application/gzip")}, headers=admin_headers)
    assert up.status_code == 201, up.text
    r = client.post("/api/assessments", json={"upload_id": up.json()["upload_id"], "customer_name": "ACME Corp", "consultant_name": "Jane Doe"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    dispatch.wait_idle(180)
    assert client.get(f"/api/assessments/{aid}", headers=admin_headers).json()["status"] in ("completed", "partial")
    yield aid
    client.delete(f"/api/assessments/{aid}", headers=admin_headers)


@pytest.fixture()
def stale_assessment(client, admin_headers, own_assessment):
    """The real completed assessment, with its stored recommendations overwritten by what the previous release produced."""
    from sqlalchemy import select
    from app.db.base import session_scope
    from app.db.models import AssessmentData
    aid = own_assessment
    old = {"available": True, "qradar_version": "7.6.0", "summary": {}, "plan": [], "method": "", "privacy": "", "content_inventory": {},
           "items": [{"id": "threat_monitoring", "name": "Threat Monitoring", "type": "Content extension", "status": "Recommended", "priority": "Medium", "category": "recommended_content",
                      "recommendation": [OLD_SENTENCE], "why": "x", "observation": "x", "evidence": [], "compatibility": {"state": "review", "text": "x"}, "qualifiers": [],
                      "dependencies": [], "detected": [], "ibm_reference": "x", "business_benefit": "x", "technical_benefit": "x", "installed_version": None, "current_status": "x",
                      "phase": 2, "phase_name": "Detection content"}]}
    with session_scope() as db:
        row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == "a_app_reco"))
        saved = row.data
        row.data = old
    yield aid
    with session_scope() as db:
        for k in ("a_app_reco_audit",):
            r = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == k))
            if r is not None:
                db.delete(r)


def test_existing_assessment_is_repaired_through_the_api_without_a_new_upload(client, admin_headers, stale_assessment):
    r = client.get(f"/api/assessments/{stale_assessment}/applications", headers=admin_headers)
    assert r.status_code == 200
    reco = r.json()["reco"]
    tm = next(i for i in reco["items"] if i["id"] == "threat_monitoring")
    assert tm["name"] == tm["official_name"] == TM_NAME and tm["type"] == "Content Extension" and tm["app_exchange_url"] == TM_URL
    assert OLD_SENTENCE not in json.dumps(reco) and "Threat monitoring" not in json.dumps(reco)
    assert reco["catalog_revision"] == vcat.revision() and reco["engine"] == app_reco.ENGINE


def test_api_response_is_consistent_with_the_stored_result_and_inventory_is_untouched(client, admin_headers, own_assessment):
    before = client.get(f"/api/assessments/{own_assessment}/applications", headers=admin_headers).json()
    again = client.get(f"/api/assessments/{own_assessment}/applications", headers=admin_headers).json()
    assert before["reco"] == again["reco"] and before["items"] == again["items"]
    names = {i["name"] for i in before["reco"]["items"]}
    assert names <= {e["display_name"] for e in vcat.entries().values()}
    assert before["items"] and all(i["name"] for i in before["items"])          # installed inventory still present


def test_new_assessment_carries_verified_identity(client, admin_headers, own_assessment):
    reco = client.get(f"/api/assessments/{own_assessment}/applications", headers=admin_headers).json()["reco"]
    for i in reco["items"]:
        assert i["verification_status"] == "VERIFIED" and i["catalog_id"] and i["app_exchange_url"].endswith(i["catalog_id"])
    assert not app_reco.forbidden_in(json.dumps(reco))


def test_all_report_formats_use_the_same_verified_names_and_no_obsolete_text():
    from tests.test_a_app_reco import _m, _pdf_text, _docx_text, _pptx_text
    r = run(pkgs=BASE)
    m = _m(r)
    out = {"pdf": _pdf_text(m), "docx": _docx_text(m), "pptx": html.unescape(_pptx_text(m))}
    for fmt, text in out.items():
        flat = " ".join(text.split())
        assert TM_NAME in flat, fmt
        assert "Re-assess" not in flat and OLD_SENTENCE not in flat, fmt
        assert not re.search(r"(?<!Security )Threat Monitoring(?! Content)", flat, re.I), fmt
        for i in r["items"]:
            assert i["name"] in flat or i["name"][:40] in flat, (fmt, i["name"])


def test_assistant_cannot_rename_a_verified_product():
    from app.assistant import engine
    ctx = type("C", (), {"get": lambda self, k: {"items": [{"name": TM_NAME, "verification_status": "VERIFIED"}]} if k == "a_app_reco" else None})()
    grounded = f"Consider {TM_NAME} for broader detection."
    assert engine._keep_official_names("Consider the Threat Monitoring pack.", grounded, ctx) == grounded
    assert engine._keep_official_names(f"You could look at {TM_NAME} to widen coverage.", grounded, ctx).startswith("You could look at")


def test_refresh_tool_references_only_catalog_ids_present_in_the_rule_catalog():
    ids = {c for it in app_catalog.CATALOG for c in it["catalog_ids"]}
    assert ids == set(vcat.entries())
