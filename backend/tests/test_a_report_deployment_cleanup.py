"""Customer-facing Deployment section: no parser internals, but counts, hosts, observations and the diagram."""
import io
import re
import zipfile

import pytest

from app.analysis.findings import executive_summary
from app.reports import charts, deploy_lic

FORBIDDEN = ("Deployment diagnostics", "Topology validation", "Deployment validation", "Host role validation", "Detection source",
             "Data validation", "Relationship validation", "Unclassified hosts")


def _topo(ha=None, status="healthy"):
    nodes = [{"id": "1", "hostname": "con", "ip": "10.0.0.1", "role": "Console", "version": "7.5.0", "status": status, "level": 1},
             {"id": "2", "hostname": "ep", "ip": "10.0.0.2", "role": "EP", "version": "7.5.0", "status": "healthy", "level": 2},
             {"id": "3", "hostname": "ec", "ip": "10.0.0.3", "role": "EC", "version": "7.5.0", "status": "healthy", "level": 3}]
    edges = [{"source": "1", "target": "2", "kind": "hierarchy"}, {"source": "2", "target": "3", "kind": "hierarchy"}]
    return {"nodes": nodes, "edges": edges, "role_counts": {"Console": 1, "EP": 1, "EC": 1}, "unknown": [], "excluded": [],
            "ha": ha or {"pairs": [], "unprotected": [], "conclusion": "not_configured", "evidence": []},
            "hierarchy": {"integrity": {"status": "PASS"}}}


def _checks(**over):
    base = {k: "PASS" for k in ("xml", "connectivity", "refs", "consistency", "tunnel", "version", "topology")}
    base.update({"token": "WARNING", "masterlist": "WARNING", "ha": "WARNING"})
    base.update(over)
    return [{"id": k, "name": k, "status": s, "detail": "Hosts in error: x" if k == "connectivity" and s != "PASS" else f"{k} detail",
             "recommendation": f"fix {k}"} for k, s in base.items()]


def test_summary_counts_and_ha():
    rows = dict(deploy_lic.deployment_summary_rows(_topo()))
    assert rows["Console"] == "1" and rows["Event Processors"] == "1" and rows["Event Collectors"] == "1"
    assert rows["Flow Processors"] == "0" and rows["Data Nodes"] == "0" and rows["App Hosts"] == "0"
    assert rows["High Availability"] == "Not Configured"


def test_host_table_has_only_customer_columns():
    hdr, rows = deploy_lic.host_table(_topo())
    assert hdr == ["Hostname", "IP Address", "Role", "Version", "HA Status", "Health Status"]      # no appliance data -> no column
    assert rows[0] == ["con", "10.0.0.1", "Console", "7.5.0", "Not Configured", "Healthy"]
    assert rows[2][2] == "Event Collector"
    t = _topo()
    t["nodes"][0]["appliance_type"] = "3199"
    assert "Appliance Type" in deploy_lic.host_table(t)[0]
    for bad in ("Parent", "Source", "Confidence", "Children"):
        assert bad not in deploy_lic.host_table(t)[0]


def test_observations_state_the_topology_and_never_a_console_to_ec_link():
    obs = " ".join(deploy_lic.deployment_observations(_topo(), _checks()))
    assert "Console > Event Processor > Event Collector topology" in obs
    assert "con > ep > ec" in obs and "con > ec" not in obs
    assert "No High Availability configuration detected." in obs
    assert "No deployment inconsistencies detected." in obs
    assert "Environment appears healthy from a deployment perspective." in obs


def test_inconsistency_statement_only_when_true():
    obs = " ".join(deploy_lic.deployment_observations(_topo(), _checks(consistency="WARNING")))
    assert "No deployment inconsistencies detected." not in obs
    obs = " ".join(deploy_lic.deployment_observations(_topo(status="error"), _checks()))
    assert "Environment appears healthy" not in obs and "con (Critical)" in obs


def test_recommendations_only_for_real_issues():
    # token / masterlist / HA warnings are "not present in the bundle" or an architecture choice, not defects
    assert deploy_lic.deployment_recommendations(_topo(), _checks()) == [deploy_lic.NO_ISSUES]
    recs = deploy_lic.deployment_recommendations(_topo(), _checks(connectivity="CRITICAL"))
    assert len(recs) == 1 and "fix connectivity" in recs[0]


def test_executive_summary_has_a_deployment_highlight():
    score = {"score": 90, "grade": "A", "risk_level": "Low", "severity_totals": {"critical": 0, "high": 0, "medium": 0, "low": 0}}
    cats = {"x": {"label": "X", "score": 90}}
    out = executive_summary({"topology": _topo()}, score, cats, [])
    assert out["highlights"][0] == "Deployment: 1 Console, 1 Event Processor, 1 Event Collector; no High Availability configured."


def test_diagram_renders_for_ha_and_single_host():
    ha = {"pairs": [{"primary": "1", "secondary": "2", "synchronised": True}], "unprotected": [], "conclusion": "configured", "evidence": []}
    t = _topo(ha)
    t["edges"].append({"source": "1", "target": "2", "kind": "ha", "ok": True})
    assert charts.deployment_diagram(t)[:4] == b"\x89PNG"
    assert deploy_lic.host_table(t)[1][0][4] == "Primary (synchronised)"
    one = {"nodes": t["nodes"][:1], "edges": [], "ha": {}, "role_counts": {"Console": 1}}
    assert charts.deployment_diagram(one)[:4] == b"\x89PNG"
    assert deploy_lic.deployment_observations(one, [])[0].startswith("Single-host")


def _text(client, headers, aid, fmt):
    r = client.post(f"/api/assessments/{aid}/exports/{fmt}", headers=headers)
    assert r.status_code == 200, r.text
    raw = client.get(r.json()["download"], headers=headers).content
    if fmt == "pdf":
        import pymupdf as fitz
        return " ".join(p.get_text() for p in fitz.open(stream=raw, filetype="pdf"))
    z = zipfile.ZipFile(io.BytesIO(raw))
    part = {"docx": "word/document.xml", "pptx": "ppt/slides/"}[fmt]
    return " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))


@pytest.mark.parametrize("fmt", ["pdf", "docx", "pptx"])
def test_exports_have_a_customer_friendly_deployment_section(client, admin_headers, completed_assessment, fmt):
    flat = re.sub(r"\s+", " ", _text(client, admin_headers, completed_assessment, fmt))
    for bad in FORBIDDEN:
        assert bad not in flat, (fmt, bad)
    assert "Environment Summary" in flat and "Event Processors" in flat and "High Availability" in flat
    assert "Health Status" in flat and "IP Address" in flat
    if fmt != "pptx":
        assert "Deployment Architecture" in flat and "Key Observations" in flat
    assert "Recommendations" in flat or fmt == "pptx"
