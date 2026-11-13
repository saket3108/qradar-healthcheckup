"""Customer-friendly High Availability assessment: no parser internals in the UI payload, findings or exports."""
import io
import re
import zipfile

import pytest

from app.analysis import deployment as dep_an
from app.analysis.ha_summary import assess_ha, clean_ha_finding, ha_check, refresh_ha_check
from app.reports import deploy_lic

LEAK = re.compile(r"deployment\.xml|managedhost|haoptions|secondary_host|qradar-ha\.log|drbd|ha=false|logged \d+ time|\d+ row\(s\)|managedHost element", re.I)

RAW_EVIDENCE = [
    {"source": "deployment.xml", "checked": "ha attribute on 3 managedHost element(s)", "result": "ha=false on every host", "configured": False},
    {"source": "managedhost", "checked": "secondary_host and haoptions on 24 row(s)", "result": "no secondary_host and no haoptions", "configured": False},
    {"source": "qradar-ha.log", "checked": "var/log/qradar-ha.log", "result": "'HA is not configured' logged 27 time(s); no HA activity", "configured": False},
    {"source": "DRBD / HA files", "checked": "etc/drbd.conf", "result": "present but defines no resource (default stub)", "configured": False},
]


def _nodes():
    return [{"id": "1", "hostname": "Console", "role": "Console"}, {"id": "2", "hostname": "EP01", "role": "EP"}, {"id": "3", "hostname": "EP02", "role": "EP"},
            {"id": "4", "hostname": "EC01", "role": "EC"}]


def _topo(pairs=None, conclusion="not_configured", nodes=None, protected=None):
    return {"nodes": nodes or _nodes(), "edges": [], "role_counts": {"Console": 1, "EP": 2, "EC": 1},
            "ha": {"pairs": pairs or [], "protected_hosts": protected or [], "evidence": RAW_EVIDENCE, "conclusion": conclusion, "unprotected": []}}


def _pair(a, b, readiness="ready"):
    return {"primary": a, "secondary": b, "synchronised": readiness == "ready", "failover_readiness": readiness}


def test_not_configured_is_high_risk_and_executive_worded():
    a = assess_ha(_topo())
    assert a["status"] == "not_configured" and a["status_label"] == "Not Configured"
    assert a["pairs"] == 0 and a["protected_hosts"] == [] and a["protected_text"] == "No protected hosts detected."
    assert a["risk"] == "High" and a["risk_label"] == "No HA configured for critical infrastructure"
    assert a["headline"] == "No High Availability configuration detected."
    assert "No HA pairs were detected in the deployment." in a["summary"]
    assert "All managed hosts are operating in standalone mode." in a["summary"]
    assert any("Failure of any host could result in service interruption" in t for t in a["summary"])
    assert a["recommendation"].startswith("Consider implementing High Availability for critical QRadar components (Console and Event Processors")
    assert not LEAK.search(repr(a))


def test_fully_protected_is_low_risk_and_lists_hosts():
    topo = _topo([_pair("1", "2"), _pair("3", "4")], "configured", nodes=_nodes()[:3] + [{"id": "9", "hostname": "EP-B", "role": "EP"}])
    topo["ha"]["pairs"] = [_pair("1", "2"), _pair("3", "9")]
    a = assess_ha(topo)
    assert a["status"] == "configured" and a["pairs"] == 2 and a["risk"] == "Low" and a["risk_label"] == "HA configured and healthy"
    assert [h["hostname"] for h in a["protected_hosts"]] == ["Console", "EP01", "EP02", "EP-B"]
    assert a["recommendation"] == "HA configuration detected and appears healthy."
    assert a["check_status"] == "PASS"


def test_partial_protection_is_medium_risk():
    a = assess_ha(_topo([_pair("1", "2")], "configured"))
    assert a["status"] == "partial" and a["status_label"] == "Partially Configured"
    assert a["risk"] == "Medium" and a["risk_label"] == "HA configured but not all critical hosts protected"
    assert [u["hostname"] for u in a["unprotected_hosts"]] == ["EP02"]
    assert "EP02" in a["recommendation"] and a["check_status"] == "WARNING"


def test_unsynchronised_pair_is_high_risk_and_critical():
    a = assess_ha(_topo([_pair("1", "2", "not_ready")], "configured"))
    assert a["risk"] == "High" and a["check_status"] == "CRITICAL"


def test_unknown_state_is_not_presented_as_a_fact():
    a = assess_ha(_topo(conclusion="unknown"))
    assert a["status"] == "unknown" and a["risk"] == "Not Determined"
    assert "could not be determined" in a["headline"]
    assert assess_ha(None)["status"] == "unknown"


def test_standalone_console_wording_and_no_critical_hosts():
    a = assess_ha(_topo(nodes=[{"id": "1", "hostname": "all-in-one", "role": "Console"}]))
    assert "The host is operating in standalone mode." in a["summary"]
    ec_only = assess_ha(_topo(nodes=[{"id": "4", "hostname": "EC01", "role": "EC"}]))
    assert ec_only["risk"] == "Low"


def test_validation_check_has_no_parser_internals():
    topo = _topo()
    topo["unknown"], topo["hierarchy"] = [], {}
    checks = dep_an.validate_deployment({"hosts": []}, topo, [], {})
    ha = next(c for c in checks if c["id"] == "ha")
    assert ha["detail"] == "No High Availability configuration detected."
    assert not LEAK.search(ha["detail"] + ha["recommendation"])
    for state in ("unknown", "configured"):
        c = ha_check(_topo(conclusion=state))
        assert not LEAK.search(c["detail"] + c["recommendation"])


def test_stored_parser_wording_is_replaced_when_served():
    stale = [{"id": "ha", "name": "HA Validation", "status": "WARNING", "detail": "No High Availability is configured. Checked - deployment.xml: ha=false on every host",
              "recommendation": "x"}, {"id": "xml", "name": "x", "status": "PASS", "detail": "ok", "recommendation": ""}]
    out = refresh_ha_check(stale, _topo())
    assert out[0]["detail"] == "No High Availability configuration detected." and out[1] == stale[1]
    f = {"observation": "HA Validation: No High Availability is configured. Checked - qradar-ha.log: logged 27 time(s)", "root_cause": "old"}
    cleaned = clean_ha_finding(f, _topo(), "deployment", "ha")
    assert not LEAK.search(cleaned["observation"]) and cleaned["root_cause"].startswith("Consider implementing")
    assert clean_ha_finding(f, _topo(), "deployment", "xml") == f


def test_report_rows_are_status_protected_risk_recommendation_only():
    rows = dict(deploy_lic.ha_assessment_rows(_topo()))
    assert rows["Status"] == "Not Configured" and rows["HA Pairs"] == "0"
    assert rows["Protected Hosts"] == "0 - No protected hosts detected."
    assert rows["Risk"].startswith("High") and rows["Recommendation"].startswith("Consider implementing")
    assert not LEAK.search(repr(rows))
    assert not LEAK.search(deploy_lic.ha_text(_topo()))
    obs = " ".join(deploy_lic.deployment_observations(_topo(), []))
    assert "No High Availability configuration detected." in obs and not LEAK.search(obs)
    partial = _topo([_pair("1", "2")], "configured")
    partial["ha"]["unprotected"] = [{"id": "3", "hostname": "EP02", "role": "EP"}]
    chk = [ha_check(partial)]
    recs = " ".join(deploy_lic.deployment_recommendations(partial, chk))
    assert "EP02" in recs and not LEAK.search(recs)


def test_deployment_api_exposes_ha_assessment_but_keeps_evidence_for_technical_view(client, admin_headers, completed_assessment):
    r = client.get(f"/api/assessments/{completed_assessment}/deployment", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    ha = body["ha_assessment"]
    assert ha["status_label"] in ("Configured", "Partially Configured", "Not Configured", "Not Determined")
    assert not LEAK.search(repr(ha))
    chk = next(c for c in body["checks"] if c["id"] == "ha")
    assert not LEAK.search(chk["detail"] + chk["recommendation"])
    assert "evidence" in body["topology"]["ha"]                       # raw evidence is still served, for "View Technical Evidence"


def _flat(client, headers, aid, fmt):
    r = client.post(f"/api/assessments/{aid}/exports/{fmt}", headers=headers)
    assert r.status_code == 200, r.text
    raw = client.get(r.json()["download"], headers=headers).content
    if fmt == "pdf":
        import pymupdf as fitz
        return re.sub(r"\s+", " ", " ".join(p.get_text() for p in fitz.open(stream=raw, filetype="pdf")))
    z = zipfile.ZipFile(io.BytesIO(raw))
    part = {"docx": "word/document.xml", "pptx": "ppt/slides/"}[fmt]
    return re.sub(r"\s+", " ", " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml")))


@pytest.mark.parametrize("fmt", ["pdf", "docx", "pptx"])
def test_exports_carry_the_ha_assessment_and_no_parser_output(client, admin_headers, completed_assessment, fmt):
    flat = _flat(client, admin_headers, completed_assessment, fmt)
    assert "High Availability Assessment" in flat
    assert "Protected Hosts" in flat and "Risk" in flat and "Recommendation" in flat
    for bad in ("ha=false", "qradar-ha.log", "drbd.conf", "haoptions", "secondary_host", "managedHost element", "row(s)"):
        assert bad not in flat, (fmt, bad)
