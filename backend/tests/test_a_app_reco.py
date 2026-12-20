"""Application & content recommendation engine: matching, statuses, evidence rules and the PDF / DOCX / PPTX sections."""
from __future__ import annotations

import html
import json
import pathlib

import pytest

from app.analysis import app_reco
from app.parsers.content_ext import normalise, parse_content_packages
from app.reports import app_reco_report as arr
from tests.test_a_dbstats import _model
from tests.test_a_hypervisor import _docx_text, _pdf_text, _pptx_text

LIVE = json.loads((pathlib.Path(__file__).parent / "app_reco_live.json").read_text())
ENV = {"version": "7.6.0", "fix_pack": "FP1"}
LIC = {"fpm": {"average": 10.0, "peak": 29.0}, "app_framework": {"available_memory_mb": 48000}}


def app(name, app_id, status="running", health="healthy", version="1.0.0", **kw):
    return {"id": f"{app_id}-1", "name": name, "app_id": str(app_id), "version": version, "status": status, "status_raw": status.upper(), "health": health, "host": "apphost", "memory_mb": 500, **kw}


def pkg(i, name, status, version="1.0.0", hub="x"):
    return {"id": str(i), "name": name, "content_status": status, "version": version, "install_time": "1700000000000", "uninstall_time": "0", "hub_id": hub}


STATUS = [{"id": str(i), "status": s} for i, s in enumerate(["", "UPLOADED", "UPLOADING", "INSTALLED", "INSTALLING", "INSTALL_FAILED", "UNINSTALLED"]) if s]
LOGS = [{"type": "Microsoft Windows Security Event Log", "enabled": True, "eps": 3}] * 4


BASE = [{"id": "99", "name": "Unrelated Extension", "content_status": "3", "version": "1.0", "install_time": "1700000000000", "uninstall_time": "0", "hub_id": "z"}]   # a present, non-empty inventory


def run(apps=(), pkgs=None, logs=LOGS, flows=(), lic=LIC, env=ENV):
    pk = parse_content_packages(pkgs, None, STATUS) if pkgs is not None else None
    return app_reco.analyse_app_reco({"items": list(apps)}, pk, list(logs), list(flows), lic, env)


def get(r, name_or_id):
    return next(i for i in r["items"] if i["name"] == name_or_id or i["id"] == name_or_id)


def test_healthy_installed_app_is_already_installed_and_not_recommended():
    r = run([app("IBM QRadar Hub", 1053), app("QRadar Pulse", 1052)], pkgs=BASE)
    hub = get(r, "hub")
    pulse = get(r, "pulse")
    assert hub["status"] == "Already Installed"
    assert hub["priority"] == "-"
    assert "This application is already installed" in pulse["recommendation"][0]


def test_errored_app_is_needs_attention_with_troubleshooting_never_install():
    r = run([app("Investigation Assistant", 1057, "error", "critical", last_error="Health check failed")], pkgs=BASE)
    i = get(r, "investigation_assistant")
    assert i["status"] == "Installed - Needs Attention" and i["category"] == "fix_existing" and i["severity"] == "high"
    assert "runtime dependencies" in i["recommendation"][0] and "logs" in i["recommendation"][1]
    assert all("install investigation" not in x.lower() for x in i["recommendation"])
    assert any("Health check failed" in e for e in i["evidence"])


def test_missing_compatible_app_recommended_only_when_relevant_and_verified():
    r = run(pkgs=BASE)
    ucm = get(r, "use_case_manager")
    assert ucm["name"] == "IBM QRadar Use Case Manager"
    assert ucm["publisher"] == "IBM"
    assert ucm["status"] == "Recommended" and ucm["compatibility"]["state"] == "verified" and ucm["priority"] in ("High", "Medium")
    assert ucm["priority"] != "Critical"


def test_missing_incompatible_app_is_not_applicable():
    r = run(pkgs=BASE, env={"version": "7.3.2"})
    assert get(r, "use_case_manager")["status"] == "Not Applicable"
    assert "Not Recommended" in get(r, "use_case_manager")["recommendation"][0]


def test_unknown_version_needs_compatibility_review_not_recommendation():
    r = run(pkgs=BASE, env={})
    assert get(r, "use_case_manager")["status"] == "Compatibility Review Required"


def test_mandatory_threat_monitoring_regression():
    """Mandatory Regression Test: 'Threat Monitoring' -> 'IBM QRadar Security Threat Monitoring Content Extension'."""
    r = run(pkgs=BASE)
    tm = get(r, "threat_monitoring")
    assert tm["name"] == "IBM QRadar Security Threat Monitoring Content Extension"
    assert tm["type"] == "Content Extension"
    assert tm["publisher"] == "IBM"
    assert tm["app_exchange_url"] == "https://apps.xforce.ibmcloud.com/hub/extension/IBMQRadar:IBMContentPackageInternalThreat"
    assert "Review the extension's compatibility" in tm["recommendation"][0]


def test_missing_content_inventory_is_unknown_never_not_installed():
    r = run()
    tm = get(r, "threat_monitoring")
    assert tm["status"] == "Installation Status Unknown" and tm["current_status"] == "Unable to Verify"
    assert "Unable to Verify" in r["content_inventory"]["status"]
    assert get(r, "baseline")["status"] == "Installation Status Unknown"
    assert not any(i["status"] == "Recommended" and i["type"] != "Application" for i in r["items"])


def test_nta_without_flow_data_is_not_applicable():
    r = run(pkgs=BASE, lic={"fpm": {"average": 0, "peak": 0}, "app_framework": {"available_memory_mb": 48000}})
    nta = get(r, "nta")
    assert nta["status"] == "Not Applicable" and nta["current_status"] == "Not Applicable Based on Available Evidence"


def test_nta_with_flow_data_says_evaluate_capabilities():
    flows = [{"name": "netflow", "enabled": "t"}]
    r = run(pkgs=BASE, flows=flows, lic={"fpm": {"average": 5000, "peak": 9000}, "app_framework": {"available_memory_mb": 48000}})
    nta = get(r, "nta")
    assert nta["status"] in ("Recommended", "Optional") and nta["recommendation"][0].startswith("Evaluate Relevant Network Analytics Capabilities")


def test_nta_with_low_flow_is_never_critical_or_high():
    r = run(pkgs=BASE, flows=[{"name": "netflow", "enabled": "t"}])
    assert get(r, "nta")["priority"] in ("Medium", "Low")


def test_ueba_alias_user_entity_analytics_and_ml_both_installed():
    r = run([app("User Entity Analytics", 1101), app("Machine Learning Analytics", 1102)], pkgs=BASE)
    assert get(r, "ueba_ml")["status"] == "Already Installed"


def test_ml_without_ueba_is_verification_not_install():
    r = run([app("Machine Learning Analytics", 1102)], pkgs=BASE)
    i = get(r, "ueba_ml")
    assert i["status"] == "Installed - Needs Attention" and "Verify the UEBA installation" in i["recommendation"][0]


def test_missing_ueba_with_user_telemetry_is_recommended():
    r = run(pkgs=BASE)
    assert get(r, "ueba_ml")["status"] in ("Recommended", "Compatibility Review Required")


def test_dns_analyzer_without_dns_telemetry_is_optional_future_enhancement():
    r = run(pkgs=BASE, logs=[{"type": "Linux OS", "enabled": True, "eps": 1}])
    d = get(r, "dns_analyzer")
    assert d["status"] == "Optional" and "Potential Future Enhancement" in d["qualifiers"] and d["priority"] != "High"


def test_missing_item_is_never_critical_and_hub_not_critical():
    r = run(pkgs=BASE)
    assert all(i["priority"] in ("High", "Medium", "Low", "-") for i in r["items"])
    assert all(i["severity"] in (None, "high", "medium") for i in r["items"])


def test_erroring_installed_app_outranks_new_optional():
    r = run([app("Investigation Assistant", 1057, "error", "critical")], pkgs=BASE)
    assert r["items"][0]["id"] == "investigation_assistant"


def test_sigma_yara_is_community_content_requiring_validation():
    s = get(run(pkgs=BASE), "sigma_yara")
    assert "Requires Validation" in s["qualifiers"] and s["status"] != "Recommended"


def test_analyst_workflow_unverifiable_is_compatibility_review_not_recommended():
    a = get(run(pkgs=BASE), "analyst_workflow")
    assert a["status"] == "Compatibility Review Required" and "Not Recommended for This Environment" in a["recommendation"][0]


def test_forbidden_vague_phrases_not_present():
    """Ensure vague phrases like 'Re-assess if the evidence changes' are eliminated."""
    r = run(pkgs=BASE)
    for item in r["items"]:
        for reco in item.get("recommendation", []):
            assert "re-assess if the evidence changes" not in reco.lower()
            assert "availability requires validation" not in reco.lower()
            assert "consider this as a later enhancement" not in reco.lower()


def test_matching_is_exact_not_substring_threat_intelligence_is_not_threat_monitoring():
    r = run([app("Threat Intelligence", 1401)], pkgs=[pkg(1, "Threat Intelligence \u2013 QRadar 7.5.0 UP7+", 3, "2.6.0")])
    assert get(r, "threat_monitoring")["status"] in ("Recommended", "Compatibility Review Required")


def test_names_normalise_across_aliases():
    assert normalise("IBM QRadar Hub - QRadar UP7+") == normalise("QRadar Hub") == "hub"
    assert normalise("QRadar Pulse - QRadar v7.5.0 UP7+") == normalise("Pulse")


def test_content_package_current_state_installed_beats_newer_uninstalled_and_failed_attempt_kept():
    pk = parse_content_packages([pkg(1, "Foo App", 3, "1.0.0"), pkg(2, "Foo App", 5, "2.0.0")], None, STATUS)
    p = pk["packages"][0]
    assert p["installed"] and p["version"] == "1.0.0" and p["failed_attempt"]["version"] == "2.0.0"


def test_uninstalled_content_is_recommended_with_history_not_reported_installed():
    r = run(pkgs=[pkg(1, "Baseline Maintenance Content Extension", 6, "2.2.5")])
    b = get(r, "baseline")
    assert b["status"] != "Already Installed" and "Previously installed and removed" in b["observation"]


def test_no_external_data_in_privacy_statement():
    assert "No customer data was sent" in run(pkgs=BASE)["privacy"]


def test_live_bundle_result():
    s = {i["id"]: i["status"] for i in LIVE["items"]}
    assert s["investigation_assistant"] == "Installed - Needs Attention"
    assert s["hub"] == s["pulse"] == s["ueba_ml"] == "Already Installed"
    assert s["use_case_manager"] == "Recommended" and s["nta"] != "Recommended"


def _m(reco):
    m = _model({})
    m["app_reco"] = reco
    m["applications"] = {"total": 1, "running": 0, "stopped": 0, "error": 1, "high_risk": 1, "items": [], "assessment": []}
    m["config"]["sections"] = ["cover", "applications"]
    return m


@pytest.fixture(scope="module")
def texts():
    m = _m(LIVE)
    return {"pdf": _pdf_text(m), "docx": _docx_text(m), "pptx": _pptx_text(m)}


def test_pdf_has_title_status_and_errored_app(texts):
    t = texts["pdf"]
    assert arr.PDF_TITLE in t and "Investigation Assistant" in t and "Installed - Needs Attention" in t and "Use Case Manager" in t
    assert "Prerequisites" in t and "IBM Reference" in t


def test_docx_has_all_six_subsections(texts):
    for h in arr.DOCX_SUBSECTIONS + [arr.DOCX_TITLE]:
        assert h in texts["docx"]
    assert "Investigation Assistant" in texts["docx"]


def test_pptx_has_slide_title_and_groups(texts):
    t = html.unescape(texts["pptx"])
    assert arr.PPTX_TITLE in t and "Already Installed" in t and "Needs Attention" in t and "Investigation Assistant" in t and "Use Case Manager" in t


def test_reports_do_not_dump_installed_items_into_action_table():
    rows = arr.table_rows(LIVE)
    assert not any(r[1] == "Already Installed" for r in rows)
    assert "IBM QRadar Hub" not in [r[0] for r in rows]


def test_reports_without_reco_still_build():
    m = _m({})
    assert "Application Analysis" in _pdf_text(m)
