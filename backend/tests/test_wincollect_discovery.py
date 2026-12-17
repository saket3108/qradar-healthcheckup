"""WinCollect discovery, coverage states, scoring and reporting (agent inventory vs WinCollect log sources)."""
from __future__ import annotations

import pytest

from app.analysis import findings as fnd
from app.analysis import scoring
from app.analysis import wincollect_discovery as wcd
from app.parsers import domain

PLACEHOLDER = {"id": "1", "name": "default client", "hostname": "?", "version": "N/A", "os_version": "?", "status": "1", "deployed": "f", "enabled": "t", "deleted": "t", "logsourceid": None}


def client(i, name, *, status="2", beat="2026-11-30 10:00:00", version="7.3.1.122", ls=None, deleted="f"):
    return {"id": str(i), "name": name, "hostname": name, "version": version, "os_version": "Windows", "last_heartbeat": beat, "status": status,
            "deployed": "t", "enabled": "t", "deleted": deleted, "logsourceid": ls}


def ls(i, name, *, protocol="Syslog", protocol_name="Syslog", group="Syslog", type_name="WindowsAuthServer", status="enabled", last="2026-11-30T10:00:00+00:00", age=1.0):
    return {"id": str(i), "name": name, "protocol": protocol, "protocol_name": protocol_name, "protocol_group": group, "type": type_name, "type_name": type_name,
            "status": status, "enabled": status == "enabled", "last_event": last, "eps": 0.0, "age_hours": age, "host": "ec1"}


AGENT_MGMT = ls(10, "Declan-WinCollect11", protocol="Agent Management", protocol_name="AgentManagement", group="Agent Management", type_name="GenericDSM", last=None, age=None)
WC_DSM = ls(11, "WinCollect @ WINCOLLECT11", type_name="WinCollect")
NAME_ONLY = ls(12, "WindowsAuthServer @ WINCOLLECT11")        # a Windows source whose host merely contains the word


def test_placeholder_default_client_is_not_an_agent():
    r = domain.parse_ale_clients([PLACEHOLDER])
    assert r["agents"] == [] and r["excluded"]["deleted"] == 1


def test_deleted_and_template_rows_excluded_real_rows_kept():
    r = domain.parse_ale_clients([PLACEHOLDER, client(5, "WIN-A"), client(6, "WIN-OLD", deleted="t")])
    assert [a["name"] for a in r["agents"]] == ["WIN-A"] and r["excluded"] == {"deleted": 2, "placeholder": 0}


def test_agent_status_mapping_and_unavailable_values():
    rows = [client(2, "up", status="2"), client(3, "stopped", status="3"), client(4, "down", status="4"), client(5, "never", status="1", beat=None, version="N/A")]
    a = {x["name"]: x for x in domain.parse_ale_clients(rows)["agents"]}
    assert a["up"]["status"] == "connected" and a["stopped"]["status"] == "disconnected" and a["down"]["status"] == "disconnected"
    assert a["never"]["status"] == "unknown" and a["never"]["version"] is None and a["never"]["last_checkin"] is None


def test_agent_linked_log_sources_use_declared_keys_only():
    a = domain.parse_ale_clients([client(2, "a", ls="11")], [{"ale_client_id": "2", "sensor_device_id": "12"}])["agents"][0]
    assert a["log_source_ids"] == ["11", "12"] and a["log_sources"] == 2


def test_log_source_classified_by_metadata_not_by_name():
    assert wcd.classify_log_source(AGENT_MGMT) == "agent_management"
    assert wcd.classify_log_source(WC_DSM) == "wincollect_dsm"
    assert wcd.classify_log_source(NAME_ONLY) is None


def test_no_evidence_is_not_assessed():
    r = wcd.build([], [NAME_ONLY])
    assert r["coverage"] == "not_assessed" and r["wincollect_log_sources"] == 0 and r["wincollect_agents"] == 0


def test_log_sources_only_is_partial_and_counts_are_separate():
    r = wcd.build([], [AGENT_MGMT, WC_DSM, NAME_ONLY])
    assert r["coverage"] == "partial" and r["wincollect_log_sources"] == 2 and r["wincollect_agents"] == 0 and r["total"] == 0
    assert r["outdated"] == 0 and r["connected"] == 0


def test_agents_with_runtime_state_are_assessed_and_one_agent_has_many_sources():
    agents = domain.parse_ale_clients([client(2, "A", ls="11"), client(3, "B", status="3")], [{"ale_client_id": "2", "sensor_device_id": "12"}])["agents"]
    r = wcd.build(agents, [WC_DSM, NAME_ONLY])
    assert r["coverage"] == "assessed" and r["wincollect_agents"] == 2 and r["wincollect_log_sources"] == 1
    assert r["connected"] == 1 and r["disconnected"] == 1 and {a["name"]: a["log_sources"] for a in r["agents"]} == {"A": 2, "B": 0}


def test_agents_of_unknown_state_stay_partial_never_healthy():
    agents = domain.parse_ale_clients([client(2, "A", status="1", beat=None)])["agents"]
    assert wcd.build(agents, [])["coverage"] == "partial"


def test_versions_are_reported_never_called_outdated():
    agents = domain.parse_ale_clients([client(2, "A", version="7.0.1"), client(3, "B", version="10.1.8")])["agents"]
    r = wcd.build(agents, [])
    assert r["outdated"] == 0 and r["old_versions"] == []


def test_not_available_values_are_not_zero():
    agents = domain.parse_ale_clients([client(2, "A", version="N/A", beat=None, status="2")])["agents"]
    v = wcd.report_view(wcd.build(agents, []))
    assert v["agent_rows"][0][1] == "Not Available" and v["agent_rows"][0][4] == "Not Available"


# ------------------------------------------------------------------------------------------------------------ scoring
def _avail(**kw):
    base = {c: True for c in scoring.CATEGORIES}
    base.update(kw)
    return base


def test_partial_is_na_excluded_and_labelled():
    cats = scoring.score_categories([], _avail(wincollect=False), {"wincollect"})
    w = cats["wincollect"]
    assert w["score"] is None and w["assessment_status"] == "PARTIAL" and scoring.status_label(w) == "Partially Assessed" and scoring.score_text(w) == "N/A"
    ov = scoring.overall(cats)
    assert ov["coverage"]["partial"] == ["WinCollect"] and ov["coverage"]["not_assessed"] == []
    assert "Partially assessed" in scoring.coverage_text(ov["coverage"])


def test_partial_does_not_inflate_overall_score():
    fs = [{"category": c, "severity": "high", "status": "open"} for c in scoring.CATEGORIES if c != "wincollect"]
    synthetic = scoring.overall({**scoring.score_categories(fs, _avail()), "wincollect": scoring.score_categories([], _avail())["wincollect"]})["score"]
    partial = scoring.overall(scoring.score_categories(fs, _avail(wincollect=False), {"wincollect"}))["score"]
    assert partial <= synthetic


def test_legacy_partial_survives_normalise():
    cats = scoring.score_categories([], _avail(wincollect=False), {"wincollect"})
    out = scoring.normalise_stored({"categories": cats, "overall": scoring.overall(cats)})
    assert out["categories"]["wincollect"]["assessment_status"] == "PARTIAL"


# ----------------------------------------------------------------------------------------------------------- findings
def _build(agents, sources):
    return fnd.build_findings({"wincollect": wcd.build(agents, sources)})


def test_partial_yields_informational_visibility_finding_not_a_health_penalty():
    fs = [f for f in _build([], [AGENT_MGMT, WC_DSM]) if f["category"] == "wincollect"]
    assert [f["code"] for f in fs] == ["WINCOLLECT_VISIBILITY"] and fs[0]["severity"] == "info"


def test_disconnected_agents_raise_evidence_based_finding():
    rows = [client(2, "A"), client(3, "B"), client(4, "C"), client(5, "D", status="3")]
    f = [x for x in _build(domain.parse_ale_clients(rows)["agents"], []) if x["code"] == "WINCOLLECT_COMM"][0]
    assert f["severity"] == "high" and "1 of 4" in f["observation"]            # 25% of the fleet: high, not blanket critical
    half = domain.parse_ale_clients([client(2, "A"), client(3, "B", status="3")])["agents"]
    assert [x for x in _build(half, []) if x["code"] == "WINCOLLECT_COMM"][0]["severity"] == "critical"


def test_silent_wincollect_source_flagged_but_agent_management_source_is_not():
    old = ls(11, "WinCollect @ OLD", type_name="WinCollect", last="2026-10-01T00:00:00+00:00", age=24 * 60)
    codes = [f["code"] for f in _build([], [AGENT_MGMT, old])]
    assert "WINCOLLECT_SILENT" in codes
    assert "WINCOLLECT_SILENT" not in [f["code"] for f in _build([], [AGENT_MGMT, WC_DSM])]


def test_executive_summary_wording_for_partial():
    cats = scoring.score_categories([], _avail(wincollect=False), {"wincollect"})
    es = fnd.executive_summary({"environment": {}, "topology": {"nodes": []}}, scoring.overall(cats), cats, [])
    txt = " ".join(es["paragraphs"])
    assert "partially assessed" in txt and "no data" not in txt.lower()
    assert "WinCollect (" not in txt


# ------------------------------------------------------------------------------------------------------------- reports
def test_report_view_partial_is_consistent():
    v = wcd.report_view(wcd.build([], [AGENT_MGMT, WC_DSM]))
    assert v["coverage_label"] == "Partial" and v["log_sources"] == 2 and v["agents"] == 0
    assert ["WinCollect agents", "Not Available"] in v["summary_rows"] and ["Health score", "N/A"] in v["summary_rows"]
    assert "excluded from the overall health score" in v["narrative"]


def test_executive_pdf_note_for_partial_has_counts_not_a_page():
    from app.reports import pdf_executive as px
    from app.reports.pdf_design import styles
    story = px.wincollect_note({"wincollect": wcd.build([], [AGENT_MGMT, WC_DSM])}, styles())
    assert any(getattr(f, "text", "") == "WinCollect Assessment" for f in story) and len(story) <= 4
