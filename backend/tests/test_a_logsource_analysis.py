"""Log source analysis: protocol discovery from the real sensor* relationships, search, severity, health score and report scope."""
from __future__ import annotations

import re
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest

from app.analysis import findings as fnd
from app.analysis import logsources as la
from app.parsers import logsources as lp

NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


def ms(dt: datetime) -> str:
    return str(int(dt.timestamp() * 1000))


# --- real get_logs layout (values taken from a QRadar 7.5 sensor* export) ------------------------------------------------
TABLES = {
    "sensorprotocol": [
        {"id": "0", "protocolname": "Syslog", "protocoldescription": "Syslog", "transmissionprotocol": "UDP,TCP"},
        {"id": "8", "protocolname": "JDBC", "protocoldescription": "JDBC"},
        {"id": "12", "protocolname": "Forwarded", "protocoldescription": None},
        {"id": "15", "protocolname": "LogFileProtocol", "protocoldescription": "Log File"},
        {"id": "39", "protocolname": "WinCollect", "protocoldescription": "WinCollect"},
        {"id": "50", "protocolname": "SyslogRedirect", "protocoldescription": "Syslog Redirect"},
        {"id": "70", "protocolname": "Office365RESTAPI", "protocoldescription": "Office 365 REST API"},
        {"id": "82", "protocolname": "IBMQRadarDLC", "protocoldescription": "IBM QRadar DLC"},
        {"id": "2", "protocolname": "LEA", "protocoldescription": "OPSEC/LEA"},
    ],
    "sensorprotocolconfig": [
        {"id": "0", "spid": "0", "configname": "default syslog"}, {"id": "4", "spid": "50", "configname": "test box"},
        {"id": "5", "spid": "8", "configname": "jdbc cfg"}, {"id": "6", "spid": "39", "configname": "wc cfg"},
        {"id": "9", "spid": "15", "configname": "sftp pull"}, {"id": "11", "spid": "70", "configname": "o365"},
    ],
    "sensorprotocolconfigparameters": [{"name": "serviceType", "sensorprotocolconfigid": "9", "value": "SFTP", "id": "1"}],
    "sensordevicecategory": [{"id": "2", "categoryname": "Firewall/Router"}, {"id": "4", "categoryname": "SEM/SIM"}, {"id": "3", "categoryname": "Authentication/Authorization"}],
    "sensordevicetype": [
        {"id": "11", "devicetypename": "FortiGate", "devicetypedescription": "Fortinet FortiGate Security Gateway", "devicecategoryid": "2", "default_protocol": "0"},
        {"id": "12", "devicetypename": "WindowsAuthServer", "devicetypedescription": "Microsoft Windows Security Event Log", "devicecategoryid": "3", "default_protocol": "0"},
        {"id": "13", "devicetypename": "Oracle", "devicetypedescription": "Oracle Database Listener", "devicecategoryid": "3", "default_protocol": None},
        {"id": "14", "devicetypename": "Box", "devicetypedescription": "Box", "devicecategoryid": "3", "default_protocol": "70"},
        {"id": "15", "devicetypename": "SIMAudit", "devicetypedescription": "SIM Audit", "devicecategoryid": "4", "default_protocol": None},
        {"id": "16", "devicetypename": "Mystery", "devicetypedescription": "Mystery Appliance", "devicecategoryid": "2", "default_protocol": None},
        {"id": "17", "devicetypename": "IBMi", "devicetypedescription": "IBM i", "devicecategoryid": "3", "default_protocol": None},
    ],
    "sensordeviceprotocols": [{"sensordevicetypeid": "17", "sensorprotocolid": "8", "id": "1", "documented": "t"},
                              {"sensordevicetypeid": "17", "sensorprotocolid": "12", "id": "2", "documented": "t"}],
    "managedhost": [{"id": "56", "hostname": "qr-ec01", "ip": "10.1.1.22"}],
    "deployed_component": [{"id": "7", "name": "eventcollector0", "managed_host_id": "56", "component_id": "113"}],
}


def src(i, name, ident, tid, spconfig, *, enabled="t", last=None, eps="0", autodisc="f", dlc=None):
    return {"id": str(i), "hostname": ident, "devicename": name, "deviceenabled": enabled, "autodiscovered": autodisc, "deployed": "t",
            "devicetypeid": str(tid), "spconfig": spconfig, "eccomponentid": "7", "timestamp_last_seen": last if last is not None else ms(NOW - timedelta(minutes=5)),
            "eps60s": eps, "peakeps60s": eps, "sending_ip": "10.17.0.30", "dlcid": dlc}


def parse(rows):
    return lp.parse_log_sources(rows, ref=lp.build_ref(TABLES, {"sensordevice": ["DB_Dumps/sensordevice.20261101.sql"], "sensorprotocolconfig": ["DB_Dumps/spc.sql"]}))


# --- required test cases -----------------------------------------------------------------------------------------------------
def test_syslog_source_resolves_to_syslog_via_default_configuration():
    s = parse([src(1, "Windows @ dc1", "dc1", 12, "0")])[0]
    assert s["protocol_group"] == "Syslog" and s["protocol_id"] == "0" and s["protocol_confidence"] == 100
    assert s["protocol_method"] == "protocol configuration" and s["protocol_table"] == "sensorprotocolconfig -> sensorprotocol"
    assert s["protocol_source_file"] == "DB_Dumps/spc.sql"


def test_wincollect_source_resolves_to_wincollect_and_is_flagged():
    s = parse([src(2, "WinCollect @ srv1", "srv1", 12, "6")])[0]
    assert s["protocol_group"] == "WinCollect" and s["wincollect"] is True and s["protocol_confidence"] == 100


def test_jdbc_source_resolves_to_jdbc():
    s = parse([src(3, "Oracle @ db1", "db1", 13, "5")])[0]
    assert s["protocol_group"] == "JDBC" and s["protocol"] == "JDBC" and s["collection"] == "Pull"


def test_protocol_is_found_by_relationship_not_by_display_name():
    # the log source name says "syslog" but its configuration is JDBC: the relationship wins
    s = parse([src(4, "syslog-looking-name", "x", 12, "5")])[0]
    assert s["protocol_group"] == "JDBC"


def test_log_file_protocol_reports_its_transfer_service():
    s = parse([src(5, "Test-ProtocolPull", "9.60.1.1", 12, "9")])[0]
    assert s["protocol_group"] == "SFTP" and "SFTP" in s["protocol"] and s["protocol_id"] == "15"


def test_syslog_redirect_and_rest_configs_resolve():
    a, b = parse([src(6, "test box", "box", 14, "4"), src(7, "o365", "o", 14, "11")])
    assert a["protocol_group"] == "Syslog" and a["protocol_id"] == "50"
    assert b["protocol_group"] == "Office365"


def test_missing_configuration_falls_back_to_dsm_default_then_documented_protocol():
    dflt, doc = parse([src(8, "Box", "b", 14, None), src(9, "IBM i", "i", 17, None)])
    assert dflt["protocol_group"] == "Office365" and dflt["protocol_method"] == "DSM default protocol" and dflt["protocol_confidence"] == 85
    assert doc["protocol_group"] == "JDBC" and doc["protocol_method"] == "only protocol supported by the DSM"   # 'Forwarded' carries no information


def test_internal_sim_components_are_sem_not_unknown():
    s = parse([src(10, "SIM Audit-2 :: deep", "127.0.0.1", 15, None)])[0]
    assert s["protocol_group"] == "SEM" and s["internal"] is True


def test_dlc_sources_use_the_disconnected_log_collector_protocol():
    s = parse([src(11, "dlc source", "d", 16, None, dlc="3")])[0]
    assert s["protocol"].startswith("IBM QRadar DLC") and s["protocol_method"] == "disconnected log collector"


def test_unknown_only_when_every_discovery_method_fails():
    s = parse([src(12, "Mystery thing", "m", 16, None)])[0]
    assert s["protocol"] == "Unknown" and s["protocol_confidence"] == 0 and s["protocol_method"] == "unresolved"
    assert "no protocol configuration" in s["protocol_unknown_reason"] and "default protocol" in s["protocol_unknown_reason"]
    # every other source in the same tables resolves
    rows = [src(1, "a", "a", 12, "0"), src(2, "b", "b", 13, "5"), src(3, "c", "c", 14, None), src(4, "d", "d", 17, None)]
    assert all(r["protocol"] != "Unknown" for r in parse(rows))


def test_autodiscovered_source_without_configuration_is_syslog_with_lower_confidence():
    s = parse([src(13, "Mystery @ 1.1.1.1", "1.1.1.1", 16, None, autodisc="t")])[0]
    assert s["protocol_group"] == "Syslog" and s["protocol_confidence"] == 65


def test_target_host_collector_and_never_seen_timestamp():
    s = parse([src(14, "FortiGate @ 22.22.22.22", "22.22.22.22", 11, "0", last="0")])[0]
    assert s["target_host"] == "22.22.22.22" and s["host"] == "qr-ec01" and s["collector_ip"] == "10.1.1.22"
    assert s["last_event"] is None and s["type"].startswith("Fortinet FortiGate")


def test_repeated_exports_of_the_same_table_do_not_multiply_log_sources():
    """get_logs writes sensordevice to DB_Dumps/*.sql, DB_Text/*.txt and again inside a nested host bundle: 79 sources must stay 79, not 316."""
    one = [src(i, f"ls{i}", f"h{i}", 12, "0") for i in range(79)]
    sparse = [{**r, "devicedescription": None, "sending_ip": None} for r in one]          # the DB_Text copy has fewer populated columns
    assert len(parse(one + sparse + one + sparse)) == 79
    res = la.analyse_log_sources(parse(one + sparse + one + sparse), now=NOW)
    assert res["total"] == 79 and sum(p["count"] for p in res["protocols"]) == 79
    tables = {**TABLES, "sensorprotocol": TABLES["sensorprotocol"] * 2, "sensordevicetype": TABLES["sensordevicetype"] * 4}
    ref = lp.build_ref(tables)
    assert len(ref.protocols) == len(TABLES["sensorprotocol"]) and len(ref.types) == len(TABLES["sensordevicetype"])


def test_protocol_family_covers_the_supported_protocols():
    for name, fam in [("TLSSyslog", "TLS Syslog"), ("JDBC:SiteProtector", "JDBC"), ("SNMPv3", "SNMP"), ("SmbTailProtocol", "SMB"), ("WinCollectMicrosoftDNS", "WinCollect"),
                      ("LEA", "OPSEC"), ("AmazonAWSRESTAPI", "Amazon S3"), ("AmazonWebServices", "AWS"), ("MicrosoftAzureEventHubs", "Azure"),
                      ("Office365RESTAPI", "Office365"), ("MicrosoftGraphSecurityAPI", "Microsoft Graph"), ("CiscoFirepowerEstreamer", "Cisco eStreamer"),
                      ("Cisco NSEL", "NetFlow"), ("LogFileProtocol", "Log File"), ("Event CRE", "SEM"), ("ArielRESTAPI", "REST API")]:
        assert lp.protocol_family(name) == fam, (name, lp.protocol_family(name), fam)


# --- severity, flags, counts, health score ----------------------------------------------------------------------------------
def analysed(rows):
    return la.analyse_log_sources(parse(rows), now=NOW)


def sev(rows):
    return {s["name"]: s["severity"] for s in analysed(rows)["sources"]}


def test_severity_model():
    rows = [src(1, "healthy", "h", 12, "0"),
            src(2, "silent-8d", "a", 12, "0", last=ms(NOW - timedelta(days=8))),
            src(3, "silent-30h", "b", 12, "0", last=ms(NOW - timedelta(hours=30))),
            src(4, "intermittent", "c", 12, "0", last=ms(NOW - timedelta(hours=9))),
            src(5, "disabled", "d", 12, "0", enabled="f"),
            src(6, "never", "e", 12, "0", last="0")]
    s = sev(rows)
    assert s == {"healthy": "healthy", "silent-8d": "critical", "silent-30h": "high", "intermittent": "medium", "disabled": "critical", "never": "critical"}


def test_age_is_judged_against_the_collection_time_not_today():
    """Without an explicit 'now', the newest last-seen is the export moment: a bundle captured months ago must not age every source."""
    rows = parse([src(1, "active", "a", 12, "0", last=ms(NOW - timedelta(minutes=2))), src(2, "recent", "b", 12, "0", last=ms(NOW - timedelta(minutes=30))),
                  src(3, "quiet-8d", "c", 12, "0", last=ms(NOW - timedelta(days=8)))])
    res = la.analyse_log_sources(rows)                  # real clock is long after NOW
    by = {s["name"]: s["severity"] for s in res["sources"]}
    assert by == {"active": "healthy", "recent": "healthy", "quiet-8d": "critical"}


def test_not_everything_is_medium():
    res = analysed([src(1, "ok", "a", 12, "0"), src(2, "old", "b", 12, "0", last=ms(NOW - timedelta(days=20)))])
    assert set(res["by_severity"]) == {"critical", "high", "medium", "low", "healthy"} and res["by_severity"]["critical"] == 1 and res["by_severity"]["healthy"] == 1


def test_counts_and_filters_match_search_view():
    rows = [src(1, "ok", "a", 12, "0"), src(2, "off", "b", 12, "0", enabled="f"), src(3, "quiet", "c", 12, "0", last=ms(NOW - timedelta(days=9))),
            src(4, "generic", "g", 16, "0")]
    res = analysed(rows)
    c = res["counts"]
    assert c["disabled"] == 1 and c["no_events"] == 1 and res["critical"] == 2 and res["healthy"] + res["warning"] == 2
    for key, fn in la.FILTERS.items():
        n = sum(1 for s in res["sources"] if fn(s))
        expect = {"all": res["total"], "healthy": res["healthy"], "warning": res["warning"], "critical": res["critical"], "disabled": res["disabled"],
                  "no_events": c["no_events"], "parsing_error": c["parsing_error"], "unknown_status": res["unknown"]}[key]
        assert n == expect, key


@pytest.mark.parametrize("critical,warning,total,score", [(0, 0, 100, 100), (3, 4, 100, 90), (8, 10, 100, 75), (20, 10, 100, 50), (50, 0, 100, 25)])
def test_log_source_health_score_bands(critical, warning, total, score):
    assert la.health_score(total, critical, warning, 0)["score"] == score


def test_health_score_is_100_only_when_everything_is_healthy():
    assert analysed([src(1, "a", "a", 12, "0"), src(2, "b", "b", 12, "0")])["health_score"]["score"] == 100
    assert analysed([src(1, "a", "a", 12, "0"), src(2, "b", "b", 12, "0", enabled="f")])["health_score"]["score"] < 100


# --- search ---------------------------------------------------------------------------------------------------------------------
def fleet():
    rows = [src(1, "FortiGate @ 22.22.22.22", "22.22.22.22", 11, "0"), src(2, "FortiGate @ 10.0.0.9", "10.0.0.9", 11, "0", last=ms(NOW - timedelta(days=12))),
            src(3, "Windows @ srv1", "srv1.corp.lab", 12, "6"), src(4, "Oracle @ db1", "db1", 13, "5"), src(5, "Box", "b", 14, "11"),
            src(6, "old syslog host", "oldhost", 12, "0", enabled="f")]
    return analysed(rows)["sources"]


def test_search_fortigate_returns_all_fortigate_sources():
    hits = la.search_sources(fleet(), "Fortigate")
    assert sorted(h["name"] for h in hits) == ["FortiGate @ 10.0.0.9", "FortiGate @ 22.22.22.22"]


def test_search_syslog_returns_syslog_based_sources():
    hits = la.search_sources(fleet(), "syslog")
    assert {h["protocol_group"] for h in hits} == {"Syslog"} and len(hits) == 3


def test_search_ip_hostname_status_identifier_and_protocol():
    f = fleet()
    assert [h["name"] for h in la.search_sources(f, "22.22.22.22")] == ["FortiGate @ 22.22.22.22"]
    assert [h["name"] for h in la.search_sources(f, "srv1.corp")] == ["Windows @ srv1"]
    assert [h["name"] for h in la.search_sources(f, "wincollect")] == ["Windows @ srv1"]
    assert [h["name"] for h in la.search_sources(f, "disabled")] == ["old syslog host"]
    assert [h["name"] for h in la.search_sources(f, "jdbc")] == ["Oracle @ db1"]
    assert len(la.search_sources(f, "")) == len(f)


def test_search_error_returns_problematic_sources_and_terms_combine():
    f = fleet()
    assert la.search_sources(f, "error") == []                     # no source is in a failure state in this fleet
    assert {h["name"] for h in la.search_sources(f, "problems")} == {"FortiGate @ 10.0.0.9", "old syslog host"}
    assert [h["name"] for h in la.search_sources(f, "fortigate silent")] == ["FortiGate @ 10.0.0.9"]


def test_error_status_sources_are_found_by_the_error_keyword():
    rows = parse([src(1, "bad", "b", 12, "0")])
    rows[0]["status"], rows[0]["status_raw"] = "error", "error"
    res = la.analyse_log_sources(rows, now=NOW)
    assert [h["name"] for h in la.search_sources(res["sources"], "error")] == ["bad"] and res["counts"]["status_error"] == 1


# --- grouped findings / recommendations ----------------------------------------------------------------------------------------
def test_grouped_findings_use_actual_counts_and_protocol_actions():
    rows = [src(i, f"sys{i}", f"h{i}", 12, "0", last=ms(NOW - timedelta(days=10))) for i in range(12)]
    rows += [src(100 + i, f"wc{i}", f"w{i}", 12, "6", last=ms(NOW - timedelta(days=10))) for i in range(8)]
    res = analysed(rows)
    recs = [g["recommendation"] for g in res["groups"]]
    assert "12 Syslog sources not reporting → validate network path, firewall rules and rsyslog forwarding." in recs
    assert "8 WinCollect Agents Disconnected → validate agent service, config-server communication and certificate trust." in recs


def test_findings_are_built_from_groups_and_unknown_protocol_is_low():
    rows = [src(i, f"sys{i}", f"h{i}", 12, "0", last=ms(NOW - timedelta(days=10))) for i in range(3)] + [src(50, "Mystery", "m", 16, None)]
    res = analysed(rows)
    fs = fnd.build_findings({"logsources": res})
    titles = {f["title"] for f in fs}
    assert "3 Syslog sources not reporting" in titles
    unk = [f for f in fs if f["code"] == "LOGSOURCE_PROTOCOL_UNKNOWN"]
    assert unk and unk[0]["severity"] == "low"
    assert {f["category"] for f in fs} == {"logsources"}


# --- report scope: critical only, never a full dump ------------------------------------------------------------------------------
def big_fleet(n=316):
    rows = []
    for i in range(n):
        if i % 10 == 0:
            rows.append(src(i, f"silent-{i}", f"s{i}", 12, "0", last=ms(NOW - timedelta(days=30 + i % 5))))
        elif i % 25 == 1:
            rows.append(src(i, f"off-{i}", f"o{i}", 12, "0", enabled="f"))
        else:
            rows.append(src(i, f"ok-{i:03d}", f"h{i}", 12, "0" if i % 2 else "5"))
    return analysed(rows)


def test_report_view_with_316_sources_lists_only_the_top_20_critical_sources():
    res = big_fleet()
    assert res["total"] == 316 and res["critical"] > 20
    rv = la.report_view(res)
    assert rv["full_inventory"] is False and rv["inventory"] == []
    assert len(rv["top_problematic"]) == 20 and len(rv["critical_findings"]) == 20
    assert rv["critical_total"] == res["critical"] and rv["problematic_total"] == res["critical"]
    assert all(r["severity"] == "critical" for r in rv["top_problematic"])
    for r in rv["critical_findings"]:
        assert r["issue"] and r["impact"] and r["recommendation"] and r["last_event"]
    assert rv["summary"]["total"] == 316 and rv["summary"]["healthy"] == res["healthy"]
    assert rv["recommendations"]


def test_report_view_full_inventory_only_when_requested():
    res = big_fleet()
    rv = la.report_view(res, full_inventory=True)
    assert rv["full_inventory"] is True and len(rv["inventory"]) == 316 and len(rv["top_problematic"]) == 20


# --- API + export end to end -------------------------------------------------------------------------------------------------------
def test_a_api_logsources_have_resolved_protocols_and_severity(client, admin_headers, completed_assessment):
    body = client.get(f"/api/assessments/{completed_assessment}/logsources-analysis", headers=admin_headers).json()["logsources"]
    assert body["total"] > 0 and body["unknown_protocols"]["count"] == 0
    groups = {p["name"] for p in body["protocols"]}
    assert {"Syslog", "JDBC", "WinCollect", "SEM"} <= groups and "Unknown" not in groups
    assert body["health_score"]["score"] in (25, 50, 75, 90, 100)
    assert body["by_severity"]["critical"] > 0 and body["by_severity"]["healthy"] > 0
    forti = [s for s in body["sources"] if "fortigate" in s["name"].lower()]
    assert forti and all(s["protocol_group"] == "Syslog" and s["protocol_confidence"] == 100 and s["host"] == "qr-ec01" for s in forti)
    assert body["protocol_catalog"] and all(c["source_table"] or c["family"] == "SEM" for c in body["protocol_catalog"])
    assert len(la.search_sources(body["sources"], "Fortigate")) == len(forti)


def _text(client, headers, aid, fmt):
    r = client.post(f"/api/assessments/{aid}/exports/{fmt}", headers=headers)
    assert r.status_code == 200, (fmt, r.text)
    raw = client.get(r.json()["download"], headers=headers).content
    if fmt == "pdf":
        import pymupdf as fitz
        return " ".join(p.get_text() for p in fitz.open(stream=raw, filetype="pdf"))
    z = zipfile.ZipFile(BytesIO(raw))
    part = {"docx": "word/document.xml", "pptx": "ppt/slides/"}[fmt]
    return " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))


@pytest.mark.parametrize("fmt", ["pdf", "docx", "pptx"])
def test_a_exports_have_log_source_summary_and_no_full_dump(client, admin_headers, completed_assessment, fmt):
    ls = client.get(f"/api/assessments/{completed_assessment}/logsources-analysis", headers=admin_headers).json()["logsources"]
    healthy = [s["name"] for s in ls["sources"] if s["severity"] == "healthy" and not s["internal"]][:6]
    assert healthy
    text = _text(client, admin_headers, completed_assessment, fmt)
    if fmt != "pptx":
        assert "Log Source Executive Summary" in text and "problematic log sources" in text
    assert "health score" in text.lower()
    leaked = [n for n in healthy if n in text]
    assert not leaked, f"healthy sources must not be dumped into the report: {leaked}"


def test_a_pdf_full_inventory_toggle_adds_the_inventory(client, admin_headers, completed_assessment):
    base = f"/api/assessments/{completed_assessment}"
    cfg = client.get(f"{base}/report-config", headers=admin_headers).json()["config"]
    assert cfg["full_log_source_inventory"] is False
    assert client.put(f"{base}/report-config", json={"full_log_source_inventory": True}, headers=admin_headers).status_code == 200
    try:
        assert client.get(f"{base}/report-config", headers=admin_headers).json()["config"]["full_log_source_inventory"] is True
        ls = client.get(f"{base}/logsources-analysis", headers=admin_headers).json()["logsources"]
        healthy = [s["name"] for s in ls["sources"] if s["severity"] == "healthy" and not s["internal"]]
        text = _text(client, admin_headers, completed_assessment, "docx")
        assert "Full log source inventory" in text and healthy[0] in text
    finally:
        client.put(f"{base}/report-config", json={"full_log_source_inventory": False}, headers=admin_headers)
