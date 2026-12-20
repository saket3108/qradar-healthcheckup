"""Host-role resolution, topology, version, HA evidence and licensing discovery / presentation.

Roles must come from capabilities and assignments in the bundle - never from hostnames.
"""
from __future__ import annotations

from datetime import datetime, timezone
import pytest
from pathlib import Path

from app.analysis import deployment as dep_an
from app.analysis import licensing as lic_an
from app.analysis import roles
from app.ingestion.classify import classify
from app.parsers import licensing as lp
from app.parsers.deployment import parse_deployment_xml
from app.pipeline import lic_discovery
from app.pipeline.collect import FileIndex
from app.reports import deploy_lic

AS_OF = datetime(2026, 11, 1, 23, 59, tzinfo=timezone.utc)

DEP_XML = """<deployment><managedHosts>
<managedHost applianceType="software" ha="false" privateIP="10.0.0.1" hostName="{console}" console="true" id="53">
  </managedHost>
<managedHost applianceType="4000" ha="false" privateIP="10.0.0.2" hostName="{apphost}" console="false" id="59"/>
{extra}
<component hostId="53" id="1" instanceName="magistrate0" type="magistrate"/>
</managedHosts></deployment>"""


def _dep(console="deep", apphost="v1-8392554", extra=""):
    return parse_deployment_xml(DEP_XML.format(console=console, apphost=apphost, extra=extra))


def _mh(i, name, ip, status="Active", console=False, code=None):
    return {"id": str(i), "hostname": name, "ip": ip, "status": status, "isconsole": console, "appliance_code": code}


MANAGED = [_mh(53, "deep", "10.0.0.1", console=True, code="software"), _mh(59, "v1-8392554", "10.0.0.2", code="4000")]


def _resolve(dep, managed=MANAGED, tables=None, files=None):
    return roles.resolve_roles(dep, managed, tables or {}, files or {})


def _by_name(res):
    return {h["hostname"]: h for h in res["hosts"]}


# --------------------------------------------------------------------------- roles
def test_console_and_app_host_only():
    res = _resolve(_dep())
    topo = dep_an.build_topology(_dep(), res, {})
    counts = topo["role_counts"]
    assert counts == {"Console": 1, "App Host": 1}
    assert counts.get("DN", 0) == 0 and not topo["unknown"]
    assert [(e["source"], e["target"]) for e in topo["edges"]] == [("53", "59")] or topo["edges"] == []


def test_datanode_hostname_without_capability_is_not_a_data_node():
    extra = '<managedHost applianceType="software" ha="false" privateIP="10.0.0.9" hostName="deepdatanode" console="false" id="70"/>'
    dep = _dep(extra=extra)
    managed = MANAGED + [_mh(70, "deepdatanode", "10.0.0.9", code="software")]
    res = _resolve(dep, managed)
    h = _by_name(res)["deepdatanode"]
    assert h["role"] == "Unknown"                       # the name says nothing; no capability, no assignment
    assert h["role"] != "DN"
    assert res["unknown"][0]["hostname"] == "deepdatanode"
    assert res["unknown"][0]["reason"] and res["unknown"][0]["searched"] and res["unknown"][0]["missing"]


def test_datanode_component_assignment_is_a_data_node():
    extra = '<managedHost applianceType="software" ha="false" privateIP="10.0.0.9" hostName="plainname" console="false" id="70"/><component hostId="70" id="9" instanceName="dataNode0" type="dataNode"/>'
    dep = _dep(extra=extra)
    managed = MANAGED + [_mh(70, "plainname", "10.0.0.9", code="software")]
    h = _by_name(_resolve(dep, managed))["plainname"]
    assert h["role"] == "DN" and h["role_confidence"] >= 0.8 and "deployment.xml" in h["role_sources"]


def test_console_with_datanode_capability_xref_stays_console():
    tables = {"component": [{"id": "5", "type": "dataNode"}], "managedhostcapabilityxref": [{"managedhostid": "53", "componentid": "5"}]}
    res = _resolve(_dep(), tables=tables)
    assert _by_name(res)["deep"]["role"] == "Console"


def test_deleted_host_is_excluded_not_unknown():
    managed = MANAGED + [_mh(55, "deepdatanode", "10.0.0.9", status="Deleted"), _mh(54, "", "", status="Deleted")]
    res = _resolve(_dep(), managed)
    assert {h["hostname"] for h in res["hosts"]} == {"deep", "v1-8392554"}
    assert {e["id"] for e in res["excluded"]} == {"55", "54"} and res["unknown"] == []
    dup = _resolve(_dep(), managed + managed)                  # same rows delivered twice (SQL + TXT dump)
    assert len(dup["excluded"]) == 2 and len(dup["hosts"]) == 2


def test_app_host_by_appliance_code_docker_and_licence_identity():
    dep = _dep(apphost="anything")
    base = _by_name(_resolve(dep, [MANAGED[0], _mh(59, "anything", "10.0.0.2", code="4000")]))["anything"]
    assert base["role"] == "App Host" and "deployment.xml" in base["role_sources"]
    # docker evidence alone (software appliance type, no code)
    extra = '<managedHost applianceType="software" ha="false" privateIP="10.0.0.7" hostName="h7" console="false" id="77"/>'
    dep2 = _dep(extra=extra)
    managed = MANAGED + [_mh(77, "h7", "10.0.0.7", code="software")]
    assert _by_name(_resolve(dep2, managed))["h7"]["role"] == "Unknown"
    files = {"docker": [{"ip": "10.0.0.7", "containers": ["qapp-1", "qapp-2"], "volumes": []}]}
    h = _by_name(_resolve(dep2, managed, files=files))["h7"]
    assert h["role"] == "App Host" and "docker" in h["role_sources"]


def test_role_confidence_combines_multiple_sources():
    res = _resolve(_dep(), files={"capabilities": [{"ip": "10.0.0.2", "appliance_type": "4000", "console": False}]})
    h = _by_name(res)["v1-8392554"]
    assert h["role"] == "App Host" and {"deployment.xml", "hostcapabilities", "managedhost"} <= set(h["role_sources"]) and h["role_confidence"] >= 0.95
    row = next(v for v in res["validation"] if v["hostname"] == "v1-8392554")
    assert row["detection_source"] and row["confidence"] == h["role_confidence"]


def test_unassigned_components_are_not_attributed():
    xml = _dep()
    assert "unassigned_components" in xml
    dep = parse_deployment_xml(DEP_XML.format(console="deep", apphost="a", extra='<component hostId="0" id="104" instanceName="dataNode104" type="dataNode"/>'))
    assert dep["unassigned_components"] and _by_name(_resolve(dep))["deep"]["role"] == "Console"
    assert all(h["role"] != "DN" for h in _resolve(dep)["hosts"])


# --------------------------------------------------------------------------- version / HA
def test_version_resolution_prefers_console_structured_source():
    res = _resolve(_dep())
    res["hosts"][0]["version"] = "7.6.0.0"
    res["hosts"][1]["version"] = "7.6.0.0"
    v = roles.resolve_version(res, None, {"capabilities": []}, "9.9.9")
    assert v["value"] == "7.6.0.0" and v["source"] == "managedhost / serverhost" and v["consistent"] is True


def test_version_falls_back_and_reports_none():
    res = _resolve(_dep())
    assert roles.resolve_version(res, None, {}, "7.5.0")["value"] == "7.5.0"
    assert roles.resolve_version(res, None, {}, None)["value"] is None


def test_ha_stub_drbd_and_log_are_not_ha():
    dep, res = _dep(), _resolve(_dep())
    files = {"ha_logs": [{"file": "var/log/qradar-ha.log", "activity": 0, "not_configured": 12}],
             "ha_files": [{"file": "etc/drbd.conf", "configured": False, "resources": []}]}
    ev = roles.ha_evidence(dep, res, MANAGED, {}, files)
    assert ev["conclusion"] == "not_configured" and not ev["pairs"]
    assert {i["source"] for i in ev["evidence"]} >= {"deployment.xml", "managedhost", "HA tables", "qradar-ha.log", "DRBD / HA files"}


def test_ha_detected_from_secondary_host_and_drbd_resource():
    dep, res = _dep(), _resolve(_dep())
    managed = [{**MANAGED[0], "secondary_host": "2"}, MANAGED[1]]
    ev = roles.ha_evidence(dep, res, managed, {"serverhost": [{"id": "2", "managed_host_id": "59"}]}, {"ha_files": [{"file": "etc/drbd.conf", "configured": True, "resources": ["r0"]}]})
    assert ev["conclusion"] == "configured" and ev["pairs"][0]["primary"] == "53" and ev["pairs"][0]["secondary"] == "59"


def test_ha_unknown_when_nothing_to_check():
    assert roles.ha_evidence({}, {"hosts": []}, [], {}, {})["conclusion"] == "unknown"


# --------------------------------------------------------------------------- licence parsing
BLOB_CONSOLE = "identity=Console\\nconsoleEventLimit=1000\\nflowLimit=25000\\nlicenseExpiration=9999010100:00:00\\nlicenseType=Software"
BLOB_APP = "identity=QRadar App Host\\nconsoleEventLimit=5000\\nflowLimit=200000\\nlicenseExpiration=9999010100:00:00"


def test_parse_license_blob_literal_and_real_newlines():
    a = lp.parse_license_blob(BLOB_CONSOLE)
    b = lp.parse_license_blob(BLOB_CONSOLE.replace("\\n", "\n"))
    assert a == b and a["consoleEventLimit"] == "1000" and a["flowLimit"] == "25000"
    assert lp.parse_license_blob(None) == {} and lp.parse_license_blob("no pairs here") == {}


def test_parse_license_date_perpetual_real_and_malformed():
    assert lp.parse_license_date("9999010100:00:00") == (None, True, None)
    iso, perp, note = lp.parse_license_date("2027010100:00:00")
    assert iso.startswith("2027-01-01") and perp is False and note is None
    iso, perp, note = lp.parse_license_date("2026092216:14:57:09:06")        # real malformed value seen in license_history
    assert iso.startswith("2026-09-22") and note and "malformed" in note
    assert lp.parse_license_date("2027133300:00:00")[2] and lp.parse_license_date("")[0] is None


def _serverhosts():
    return [{"id": "51", "managed_host_id": "53", "hostname": "deep", "ip": "10.0.0.1"}, {"id": "52", "managed_host_id": "59", "hostname": "v1-8392554", "ip": "10.0.0.2"},
            {"id": "53", "managed_host_id": "55", "hostname": "deepdatanode", "ip": "10.0.0.9"}]


def _managed_with_deleted():
    return MANAGED + [_mh(55, "deepdatanode", "10.0.0.9", status="Deleted")]


def _keys():
    return [{"license_id": "52", "host_id": "51", "deployed": "t", "license_deployed": BLOB_CONSOLE, "license_identity": "Console"},
            {"license_id": "202", "host_id": "52", "deployed": "t", "license_deployed": BLOB_APP},
            {"license_id": "102", "host_id": "53", "deployed": "t", "license_deployed": BLOB_APP}]


def test_license_records_status_and_host_mapping():
    recs = {r["id"]: r for r in lp.build_license_records(_keys(), [], _serverhosts(), _managed_with_deleted(), AS_OF)}
    assert recs["52"]["status"] == "Deployed" and recs["52"]["perpetual"] and recs["52"]["console_event_limit"] == 1000
    assert recs["202"]["hostname"] == "v1-8392554" and recs["202"]["flow_limit"] == 200000
    assert recs["102"]["status"] == "Disabled"                       # belongs to a Deleted host
    pend = lp.build_license_records([{**_keys()[0], "license_id": "9", "deployed": "f"}], [], _serverhosts(), MANAGED, AS_OF)[0]
    assert pend["status"] == "Pending"
    exp = lp.build_license_records([{**_keys()[0], "license_id": "8", "license_deployed": BLOB_CONSOLE.replace("9999010100", "2026010100")}], [], _serverhosts(), MANAGED, AS_OF)[0]
    assert exp["status"] == "Expired" and exp["perpetual"] is False


def test_history_not_counted_as_capacity_and_not_duplicated():
    hist = [{"license_id": "1", "host_id": "51", "deployed": "t", "license_deployed": BLOB_CONSOLE},                 # same as current -> dropped
            {"license_id": "2", "host_id": "51", "deployed": "t", "license_deployed": "identity=QRM\\nQRM_STANDARD=10\\nlicenseExpiration=2026010100:00:00"}]
    recs = lp.build_license_records(_keys()[:1], hist, _serverhosts(), MANAGED, AS_OF)
    assert [r["id"] for r in recs] == ["52", "h2"] and recs[1]["current"] is False and recs[1]["status"] == "Expired"


# --------------------------------------------------------------------------- discovery + analysis
def _index(tmp: Path, files: dict[str, str]) -> FileIndex:
    entries = []
    for rel, body in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
        entries.append({"path": rel, "category": classify(rel), "size": p.stat().st_size, "extracted": True})
    return FileIndex(tmp, entries)


POOL = [{"host_id": "51", "allocated_eps_rate": "1000", "allocated_fps_rate": "25000", "average_eps_rate": "160", "average_fps_rate": "10",
         "peak_eps_rate": "639", "peak_fps_rate": "29"}]


def test_discovery_from_table_reports_files_methods_and_values(tmp_path):
    idx = _index(tmp_path, {"opt/qradar/conf/other.txt": "nothing relevant", "var/log/qradar.log": "License check: flowLimit exceeded warning"})
    d = lic_discovery.discover(idx, _keys(), [], [], _serverhosts(), _managed_with_deleted())
    rep = d["discovery"]
    assert rep["files_scanned"] == 2 and rep["files_with_references"] == 1 and rep["selected_method"] == "license_key table"
    assert rep["parser_confidence"] >= 0.9 and rep["methods"] and rep["values_found"]
    assert {v["value"] for v in rep["values_found"]} >= {1000, 25000, 5000, 200000}


def test_discovery_falls_back_to_licensekey_file(tmp_path):
    idx = _index(tmp_path, {"opt/qradar/conf/licensekey/licensekey.202": BLOB_APP.replace("\\n", "\n")})
    d = lic_discovery.discover(idx, [], [], [], [], [])
    assert d["discovery"]["selected_method"] == "licensekey files" and d["records"][0]["flow_limit"] == 200000


def test_discovery_falls_back_to_free_text(tmp_path):
    idx = _index(tmp_path, {"var/log/qradar.error": "Your license: Event Limit: 5,000 and Flow Limit: 100000 reached"})
    d = lic_discovery.discover(idx, [], [], [], [], [])
    assert d["discovery"]["selected_method"] == "free-text patterns"
    assert {v["value"] for v in d["discovery"]["values_found"]} >= {5000, 100000}


def test_discovery_with_nothing_reports_every_method_failed(tmp_path):
    d = lic_discovery.discover(_index(tmp_path, {"a.txt": "hello"}), [], [], [], [], [])
    rep = d["discovery"]
    assert rep["selected_method"] is None and rep["parser_confidence"] == 0 and rep["files_scanned"] == 1 and len(rep["methods"]) >= 4
    out = lic_an.analyse_licensing({}, [], [], None, None, now=AS_OF, discovery=d)
    assert out["has_data"] is False and out["discovery"]["files_scanned"] == 1


def _analysis(tmp_path):
    idx = _index(tmp_path, {"x.txt": "licenseExpiration"})
    pool = lp.parse_pool(POOL, lp.host_maps(_serverhosts(), _managed_with_deleted()))
    d = lic_discovery.discover(idx, _keys(), [], POOL, _serverhosts(), _managed_with_deleted())
    return lic_an.analyse_licensing({}, [], [], None, None, now=AS_OF, discovery=d), pool, d


def test_licensing_output_has_eps_fpm_status_and_expiration(tmp_path):
    out, _, _ = _analysis(tmp_path)
    assert out["has_data"] is True
    # The App Host licence (5000 EPS / 200000 FPM) has no pool allocation, so it adds nothing to the entitlement or the allocation
    assert out["eps"]["licensed"] == 1000 and out["fpm"]["licensed"] == 25000 and out["eps"]["allocated"] == 1000 and out["fpm"]["allocated"] == 25000
    assert out["eps"]["unallocated"] == 0 and out["fpm"]["unallocated"] == 0
    assert out["eps"]["deployed_capacity"] == 6000 and out["fpm"]["deployed_capacity"] == 225000     # raw deployed records, kept apart
    assert out["eps"]["current"] == 160 and out["eps"]["peak"] == 639 and out["fpm"]["peak"] == 29
    assert out["eps"]["consumption_pct"] == 16.0 and out["eps"]["peak_pct"] == 63.9 and out["eps"]["capacity_basis"].startswith("Allocated")
    assert out["license_status"] == "Deployed" and out["perpetual"] is True and out["expiration_label"] == "Perpetual"
    assert {r["status"] for r in out["licenses"]} == {"Deployed", "Disabled"}


def test_licensing_does_not_invent_values_that_are_absent(tmp_path):
    out, _, _ = _analysis(tmp_path)
    assert out["eps"]["licensed"] != 100000 and out["fpm"]["licensed"] != 3600000


def test_app_framework_capacity():
    recs = [{"current": True, "managed_host_id": "59", "status": "Deployed", "identity": "QRadar App Host"}]
    af = lic_an.app_framework([{"id": "59", "hostname": "v1-8392554", "cpu_cores": 16, "memory_bytes": 64 * 1024 ** 3}], recs, [{"status": "running"}, {"status": "stopped"}], 14000, 200)
    assert af["licensed"] == 1 and af["hosts"][0]["licensed"] is True and af["installed_apps"] == 2
    assert af["available_memory_mb"] is not None and af["available_memory_mb"] > 0


def test_pool_figures():
    pool = [{"allocated_eps": 5000, "peak_eps": 600, "average_eps": 100, "allocated_fpm": None, "average_fpm": None, "peak_fpm": None, "calculated_at": None},
            {"allocated_eps": 1000, "peak_eps": 39, "average_eps": 60, "allocated_fpm": None, "average_fpm": None, "peak_fpm": None, "calculated_at": "x"}]
    f = lic_an.pool_figures(pool)
    assert f["allocated_eps"] == 6000 and f["peak_eps"] == 639 and f["average_eps"] == 160 and f["peak_fpm"] is None and f["calculated_at"] == "x"


# --------------------------------------------------------------------------- report rows (PDF / DOCX / PPTX share these)
def test_report_rows_use_corrected_data(tmp_path):
    out, _, _ = _analysis(tmp_path)
    topo = dep_an.build_topology(_dep(), _resolve(_dep(), _managed_with_deleted()), {})
    topo["excluded"] = [{"id": "55", "hostname": "deepdatanode"}]
    names = [r[0] for r in deploy_lic.role_rows(topo)]
    assert names == ["deep", "v1-8392554"]
    assert "deepdatanode" in deploy_lic.excluded_text(topo) and "not counted" in deploy_lic.excluded_text(topo)
    assert all(r[1] != "DN" for r in deploy_lic.role_rows(topo))
    summary = dict(deploy_lic.lic_summary_rows(out))
    assert summary["License status"] == "Deployed" and summary["Expiration"] == "Perpetual"
    usage = {r[0]: r for r in deploy_lic.lic_usage_rows(out)}
    assert usage["EPS"][1] == "1,000" and usage["FPM"][1] == "25,000"         # Allocated column
    assert usage["EPS"][2] == "1,000" and usage["EPS"][5] == "16.0%"           # entitlement, utilisation of the allocation
    assert any(r[5] == "Disabled" for r in deploy_lic.lic_record_rows(out))
    assert "scanned" in deploy_lic.lic_discovery_text(out)
    assert deploy_lic.ha_text({"ha": {"pairs": [], "evidence": [{"source": "managedhost"}], "conclusion": "not_configured"}}).startswith("High availability: not configured")
    validated = {"environment": {"version": "7.6.0.0", "version_source": "managedhost / serverhost",
                                 "validation": {"fields": {"version": {"status": "validated", "display": "7.6.0.0"}}}}}
    assert deploy_lic.version_text(validated) == "7.6.0.0 (managedhost / serverhost)"
    assert deploy_lic.version_text({"environment": {"version": "7.6.0.0", "version_source": "x"}}) == "Unable To Validate"   # unvalidated data is never exported


# --------------------------------------------------------------------------- API + exports end to end (synthetic get_logs)
def test_api_deployment_has_only_evidence_based_hosts(client, admin_headers, completed_assessment):
    body = client.get(f"/api/assessments/{completed_assessment}/deployment", headers=admin_headers).json()
    topo = body["topology"]
    assert topo["role_counts"] == {"Console": 1, "EP": 1, "EC": 1, "FP": 1, "App Host": 1, "DN": 1}
    assert topo["unknown"] == [] and len(topo["role_validation"]) == 6
    assert all(r["detection_source"] and r["confidence"] > 0.5 for r in topo["role_validation"])
    assert topo["ha"]["evidence"] and topo["ha"]["conclusion"] in ("configured", "not_configured", "unknown")
    assert body["environment"]["version"] and body["environment"]["version_source"]
    assert any(c["name"] == "Host Role Classification" for c in body["checks"])


def test_api_licensing_has_status_expiry_and_discovery(client, admin_headers, completed_assessment):
    lic = client.get(f"/api/assessments/{completed_assessment}/licensing", headers=admin_headers).json()["licensing"]
    assert lic["has_data"] and lic["eps"]["licensed"] and lic["fpm"]["licensed"]
    assert lic["expiration_label"] and lic["discovery"]["files_scanned"] > 0 and lic["discovery"]["methods"]
    assert "app_framework" in lic and lic["licenses"]


@pytest.mark.parametrize("fmt,part", [("docx", "word/document.xml"), ("pptx", "ppt/slides/")])
def test_exports_carry_corrected_deployment_and_licensing(client, admin_headers, completed_assessment, fmt, part):
    import io
    import re
    import zipfile
    r = client.post(f"/api/assessments/{completed_assessment}/exports/{fmt}", headers=admin_headers)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(client.get(r.json()["download"], headers=admin_headers).content))
    text = " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))
    assert "High Availability" in text
    assert "qr-dn01" in text and "Detection source" not in text
    assert "Deployed" in text or "Pending" in text
    assert "Expiration" in text or "Perpetual" in text or "2026" in text


def test_console_running_local_apps_is_not_an_app_host_conflict():
    files = {"docker": [{"ip": "10.0.0.1", "containers": ["qapp-1", "qapp-2"], "volumes": []}]}
    h = _by_name(_resolve(_dep(), files=files))["deep"]
    assert h["role"] == "Console" and h["conflicts"] == [] and h["role_confidence"] >= 0.9
    assert h["notes"] and "locally on the Console" in h["notes"][0]
