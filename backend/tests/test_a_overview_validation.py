"""Overview data validation: console/host counts, environment fields, usage meters, exports and the health score.

A value is shown only if its source was found, parsed and validated; otherwise the Overview says so instead of guessing.
"""
from __future__ import annotations

import gzip
import re
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from app.analysis import deployment as dep_an
from app.analysis import hypervisor as hv
from app.analysis import licensing as lic_an
from app.analysis import roles
from app.analysis import scoring
from app.analysis import validation as val
from app.ingestion.classify import classify
from app.parsers import envinfo
from app.parsers.deployment import parse_deployment_xml
from app.pipeline import usage as usage_mod
from app.pipeline.collect import FileIndex, collect_env_evidence
from app.reports import deploy_lic

DEP_XML = """<deployment><managedHosts>
<managedHost applianceType="software" ha="false" privateIP="10.0.0.1" hostName="{console}" console="true" id="53"/>
{extra}
<component hostId="53" id="1" instanceName="magistrate0" type="magistrate"/>
</managedHosts></deployment>"""
APP = '<managedHost applianceType="4000" ha="false" privateIP="10.0.0.2" hostName="appy" console="false" id="59"/>'
EC = '<managedHost applianceType="software" ha="false" privateIP="10.0.0.3" hostName="ec1" console="false" id="60"/><component hostId="60" id="2" instanceName="ec0" type="eventcollector"/>'


def _mh(i, name, ip, status="Active", console=False, code=None):
    return {"id": str(i), "hostname": name, "ip": ip, "status": status, "isconsole": console, "appliance_code": code}


def _scenario(console="7", extra="", managed=None):
    dep = parse_deployment_xml(DEP_XML.format(console=console, extra=extra))
    managed = managed or [_mh(53, console, "10.0.0.1", console=True, code="software")]
    res = roles.resolve_roles(dep, managed, {}, {})
    topo = dep_an.build_topology(dep, res, {})
    return dep, managed, topo


def _validate_hosts(console="7", extra="", managed=None):
    dep, managed, topo = _scenario(console, extra, managed)
    return val.validate_hosts(topo, dep, managed, {})


# --------------------------------------------------------------------------- required case 1/2: host counts
def test_single_console_deployment_is_console_1_not_the_hostname():
    h = _validate_hosts(console="7")                     # the Console's hostname is literally "7"
    assert h["console"] == 1 and h["detected"] == 1 and h["managed"] == 0 and h["result"] == "PASS"
    assert h["console_hostname"] == "7"                   # the hostname is a label, never the count
    assert h["confidence"] >= 0.85


def test_console_plus_app_host_counts():
    managed = [_mh(53, "7", "10.0.0.1", console=True, code="software"), _mh(59, "appy", "10.0.0.2", code="4000")]
    h = _validate_hosts(extra=APP, managed=managed)
    assert (h["detected"], h["console"], h["app_hosts"], h["managed"], h["result"]) == (2, 1, 1, 1, "PASS")


def test_three_host_distributed_deployment_matches_the_real_bundle_shape():
    managed = [_mh(53, "7", "10.0.0.1", console=True, code="software"), _mh(59, "appy", "10.0.0.2", code="4000"), _mh(60, "ec1", "10.0.0.3", code="software")]
    h = _validate_hosts(extra=APP + EC, managed=managed)
    assert (h["detected"], h["console"], h["app_hosts"], h["managed"]) == (3, 1, 1, 2)


def test_deleted_host_is_not_counted():
    managed = [_mh(53, "7", "10.0.0.1", console=True, code="software"), _mh(61, "gone", "10.0.0.9", status="Deleted")]
    h = _validate_hosts(managed=managed)
    assert h["detected"] == 1 and h["console"] == 1 and "gone" in h["excluded"]


def test_duplicate_host_entries_are_merged_and_reported():
    dep, managed, topo = _scenario(extra=APP, managed=[_mh(53, "7", "10.0.0.1", console=True, code="software"), _mh(59, "appy", "10.0.0.2", code="4000")])
    topo["nodes"] = topo["nodes"] + [dict(topo["nodes"][-1], id="590")]          # the same host (same IP/hostname) delivered twice under another id
    h = val.validate_hosts(topo, dep, managed, {})
    assert h["detected"] == 2 and h["console"] == 1
    assert h["corrections"] and "counted once" in h["corrections"][0]


def test_two_consoles_fail_validation_and_no_count_is_asserted():
    dep, managed, topo = _scenario(extra=APP, managed=[_mh(53, "7", "10.0.0.1", console=True, code="software"), _mh(59, "appy", "10.0.0.2", code="4000")])
    topo["nodes"][1]["role"] = "Console"
    h = val.validate_hosts(topo, dep, managed, {})
    assert h["result"] == "FAIL" and h["console"] == 2
    v = val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver={}, evidence={}, dfiles={}, lic={})
    assert v["fields"]["console_count"]["status"] == "unvalidated" and v["fields"]["console_count"]["display"] == "Unable To Validate"
    assert v["fields"]["managed_hosts"]["value"] is None


def test_no_console_fails_validation():
    dep, managed, topo = _scenario()
    topo["nodes"][0]["role"] = "Unknown"
    assert val.validate_hosts(topo, dep, managed, {})["result"] == "FAIL"


# --------------------------------------------------------------------------- required case 3/4: meters
def test_missing_eps_usage_is_usage_data_not_available_with_no_fake_values():
    out = lic_an.analyse_licensing({"eps_licensed": 10000, "fpm_licensed": 400000}, [], [], None, None)
    for k in ("eps", "fpm"):
        m = out[k]
        assert m["current"] is None and m["peak"] is None and m["consumption_pct"] is None and m["peak_pct"] is None
        assert m["usage"]["meter"] is False and m["usage"]["text"] == "Usage Data Not Available"
        assert m["usage"]["current_text"] == m["usage"]["peak_text"] == "Not Available In Bundle"
        assert m["risk"] == "unknown"
    assert out["licensed_validated"] is True and out["usage_validated"] is False
    assert deploy_lic.meter_text(out["eps"], "EPS") == "Usage Data Not Available"
    assert deploy_lic.lic_usage_rows(out)[0][3:6] == ["Not Available In Bundle", "Not Available In Bundle", "Usage Data Not Available"]


POOL_10K = {"pool": [{"hostname": "ep1", "allocated_eps": 10000.0, "allocated_fpm": None}], "records": []}   # a validated licence-pool allocation


def test_valid_eps_usage_populates_the_meter_75_percent():
    usage = {"eps": {"current": 7500.0, "average": 7000.0, "peak": 8000.0, "source": "pipeline_performance_ecs_ep.csv", "basis": "60sEventRate", "scope": "console"}}
    out = lic_an.analyse_licensing({"eps_licensed": 10000}, [], [], None, None, usage=usage, discovery=POOL_10K)
    m = out["eps"]
    assert m["usage"]["status"] == "validated" and m["usage"]["meter"] is True
    assert m["consumption_pct"] == 75.0 and m["peak_pct"] == 80.0
    assert deploy_lic.meter_text(m, "EPS") == "75.0% (7,500.00 / 10,000 EPS allocated)"
    assert out["usage_validated"] is True


@pytest.mark.parametrize("licensed,current,state", [(10000, 12000, "exceeds_licence"), (None, 5, "not_available"), (0, 5, "not_available"), (100, None, "not_available"), (100, -1, "invalid"), (100, 100, "validated")])
def test_meter_gate(licensed, current, state):
    assert lic_an.meter_state(licensed, current)[0] == state


def test_measured_usage_above_licence_is_not_turned_into_a_ratio_or_a_finding():
    usage = {"eps": {"current": 12000.0, "average": 11000.0, "peak": 15000.0, "source": "csv", "basis": "x", "scope": "y"}}
    m = lic_an.analyse_licensing({"eps_licensed": 10000}, [], [], None, None, usage=usage, discovery=POOL_10K)["eps"]
    assert m["usage"]["status"] == "exceeds_licence" and m["usage"]["meter"] is False
    assert m["consumption_pct"] is None and m["risk"] == "unknown"       # a derived rate that fails validation never drives a risk


def test_a_peak_is_never_copied_from_the_current_value():
    m = lic_an.analyse_licensing({"eps_licensed": 1000}, [], [], 200.0, None)["eps"]
    assert m["current"] == 200.0 and m["peak"] is None and m["usage"]["peak_text"] == "Not Available In Bundle"


# --------------------------------------------------------------------------- pipeline CSV parsing
EP_CSV = "Month,Day,Hour,60sEventRate,300sEventRate,900sEventRate,MaxSeen\nNov,4,04:15:55,0.20,0.19,0.19,0.47\nNov,4,04:16:55,0.42,0.19,0.19,0.47\nNov,5,04:17:55,-0.00,0.19,0.19,0.47\n"
FLOW_CSV = "Month,Day,Time,60s_raw,60s,peak_in_last_60s_raw,peak_in_last_60s,max_seen_raw,max_seen,license_threshold\nNov,4,04:15:40,0.00,10.00,0.00,12.00,0.00,13.00,3332.00\n"


def _index(tmp_path: Path, files: dict[str, str | bytes]) -> FileIndex:
    entries = []
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(body.encode() if isinstance(body, str) else body) if rel.endswith(".gz") else (body.encode() if isinstance(body, str) else body))
        entries.append({"path": rel, "category": classify(rel), "size": p.stat().st_size, "extracted": True})
    return FileIndex(tmp_path, entries)


def test_pipeline_ep_csv_gives_measured_eps_with_clamped_noise(tmp_path):
    idx = _index(tmp_path, {"pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv": EP_CSV})
    u = usage_mod.collect_usage(idx)
    e = u["eps"]
    assert e["current"] == 0.0 and e["peak"] == 0.47 and e["samples"] == 3        # "-0.00" is clamped, the last sample is the current value
    assert e["unit"] == "events/s" and "pipeline_performance_ecs_ep.csv" in e["source"] and e["window_start"] == "Nov 04 04:15"
    assert u["fpm"] is None and u["searched"][0]["parsed"] == 1


def test_flow_rate_is_converted_to_per_minute_and_flagged_unverified_without_a_matching_limit(tmp_path):
    idx = _index(tmp_path, {"pipelinePerformanceCsvFiles/pipeline_performance_incoming_flows.csv": FLOW_CSV})
    f = usage_mod.collect_usage(idx)["fpm"]
    assert f["current"] == 600.0 and f["peak"] == 780.0 and f["unit"] == "flows/min"
    assert f["unit_verified"] is False and "ASSUMED" in f["basis"]
    ok = usage_mod.collect_usage(idx, [199920.0])["fpm"]                           # threshold 3332 x 60 equals the licence flow limit
    assert ok["unit_verified"] is True and "confirmed" in ok["basis"]


def test_ec_file_is_only_a_fallback_for_eps(tmp_path):
    ec = "Month,Day,Hour,60sRawEventRate,60sPeak,MaxSeen\nNov,4,04:15:40,0.10,1.20,3.20\n"
    only_ec = usage_mod.collect_usage(_index(tmp_path / "a", {"pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec.csv": ec}))["eps"]
    assert only_ec["current"] == 0.1 and only_ec["peak"] == 3.2 and "event collector" in only_ec["basis"]
    both = usage_mod.collect_usage(_index(tmp_path / "b", {"pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec.csv": ec, "pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv": EP_CSV}))["eps"]
    assert "event processor" in both["basis"]                                      # EP wins: the same events are not added twice


def test_unparseable_or_missing_csv_gives_no_usage(tmp_path):
    u = usage_mod.collect_usage(_index(tmp_path, {"pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv": "garbage\n", "x.txt": "y"}))
    assert u["eps"] is None and u["fpm"] is None


# --------------------------------------------------------------------------- required case 5: fix pack
@pytest.mark.parametrize("text,expected", [("QRadar 7.5.0 UP8 Build 1", "7.5.0 UP8"), ("Installed 7.5.0 UP6 IF2", "7.5.0 UP6 IF2"), ("Fix Pack 3", "UP3"), ("7.4.3 FP4", "7.4.3 UP4"),
                                           ("up 5 days, load average", None), ("setup 2 completed", None)])
def test_fix_pack_regex_only_matches_real_statements(text, expected):
    fp = envinfo.find_fix_pack(text)
    assert (fp["value"] if fp else None) == expected


NVA = ("BUILD_VERSION=2026_4_0_20260710212409\nEXTRA_VERSION=Tuning template is Enterprise<br>Internal build version: 2026.4.0.20260710212409.<br>"
       "Installed on Fri Sep 25 12:14:23 2026<br>OS is Red Hat Enterprise Linux release 8.10 (Ootpa)<br>Kernel is Linux h 4.18.0<br>"
       "ContentPackage-CustomProperties-HealthMetrics-7.4-20230327131943.0.el8.x86_64<br>\nVERSION=2026.4.0\n")
INSTALL = ('Fri Sep 25 11:29:36 UTC 2026: Running "/media/cdrom/setup " in /media/cdrom using ISO 2026.4.0.20260710212409 for OS Rhe864\n'
           "Fri Sep 25 12:38:04 IST 2026: Installed QRadar version 2026.4.0.20260710212409.\nTue Oct  6 07:54:30 IST 2026: Installed rpm PROTOCOL-Common-7.6-20260911122551\n")
PCI = "0100: 1af4:1001 SCSI storage controller: Red Hat, Inc Virtio block device\n0200: 1af4:1000 Ethernet controller: Red Hat, Inc Virtio network device\n"
CAPS = {"file": "opt/qradar/conf/capabilities/hostcapabilities.xml", "prefix": "", "ip": "10.0.0.1", "console": True, "appliance_type": "software", "serial": "VM-d19b40c6-48fa"}


def _evidence(tmp_path, extra=None):
    files = {"opt/qradar/conf/nva.conf": NVA, "var/log/install.log": INSTALL, "var/log/hotfix_patcher.log": "No hotfix history available.\n",
             "var/log/setup-2026.4.0.1/check-hardware.log": PCI}
    files.update(extra or {})
    return collect_env_evidence(_index(tmp_path, files))


def _overview(evidence, lic=None, console="7", dfiles=None, **kw):
    dep, managed, topo = _scenario(console)
    ver = {"value": "7.6.0.0", "source": "managedhost / serverhost", "candidates": [{"version": "7.6.0.0", "source": "managedhost / serverhost", "host": "7"}], "consistent": True}
    return val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver=ver, evidence=evidence, dfiles=dfiles or {"capabilities": [CAPS]}, lic=lic or {}, **kw)


def test_fix_pack_multi_stage_detection_correlates_ga_and_build(tmp_path):
    f = _overview(_evidence(tmp_path))["fields"]["fix_pack"]
    assert f["status"] == "validated" and f["value"] in ("GA", "7.6.0 GA") and f["confidence"] >= 0.8


def test_fix_pack_without_any_metadata_is_unable_to_validate(tmp_path):
    ev = collect_env_evidence(_index(tmp_path, {}))
    dep, managed, topo = _scenario()
    f = val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver={}, evidence=ev, dfiles={}, lic={})["fields"]["fix_pack"]
    assert f["status"] == "unvalidated" and f["display"] == "Unable To Validate" and f["value"] is None


def test_fix_pack_extracted_from_hotfix_history_is_the_actual_fix_pack(tmp_path):
    ev = _evidence(tmp_path, {"var/log/hotfix_patcher.log": "2026-09-01 applied patch 7.5.0 UP6 IF2 successfully\n"})
    f = _overview(ev)["fields"]["fix_pack"]
    assert f["status"] == "validated" and f["value"] in ("UP6 IF2", "7.5.0 UP6 IF2") and f["confidence"] >= 0.9


def test_fix_pack_from_a_version_file(tmp_path):
    ev = collect_env_evidence(_index(tmp_path, {"VERSION": "QRadar 7.5.0 UP8 Build 20240101123456\n"}))
    f = _overview(ev)["fields"]
    assert f["fix_pack"]["value"] in ("UP8", "7.5.0 UP8") and f["build"]["value"] == "20240101123456"


def test_fix_pack_from_rpm_metadata(tmp_path):
    ev = _evidence(tmp_path, {"system_info/rpms.txt": "qradar-release-7.6.0.2-20260710.el8.noarch.rpm\nqradar-core-7.6.0.2-20260710.el8.x86_64.rpm\n"})
    f = _overview(ev)["fields"]["fix_pack"]
    assert f["status"] == "validated" and f["value"] == "FP2" and f["confidence"] >= 0.9


def test_fix_pack_from_update_history_log(tmp_path):
    ev = _evidence(tmp_path, {"var/log/qradar_patches.log": "Installed patch 7.6.0 FP1 successfully on host qr-console01\n"})
    f = _overview(ev)["fields"]["fix_pack"]
    assert f["status"] == "validated" and f["value"] == "FP1" and f["confidence"] >= 0.90


def test_fix_pack_from_myver_v_release_name_fp1(tmp_path):
    ev = _evidence(tmp_path, {"opt/qradar/bin/myver": "7.6.0.0\nRelease name is '7.6.0 FP1'\nBuild is 20260710212409\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "FP1"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.6.0" and f["version"]["confidence"] == 1.0
    assert f["build"]["value"] == "20260710212409"
    assert f["fix_pack"]["detail"]["diagnostics"]["confidence"] == "100%"
    assert f["fix_pack"]["detail"]["diagnostics"]["fix_pack_value"] == "FP1"


def test_fix_pack_from_myver_vonlt_command_output(tmp_path):
    txt = """
# /opt/qradar/bin/myver -vonlt
7.6.0.0
Release name: 7.6.0 FP1
Build: 20260710212409
"""
    ev = _evidence(tmp_path, {"system_info/myver.txt": txt})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "FP1"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.6.0"
    assert f["build"]["value"] == "20260710212409"


def test_fix_pack_from_myver_colon_syntax(tmp_path):
    ev = _evidence(tmp_path, {"system_info/system.txt": "Release name: 7.6.0 FP1\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "FP1"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.6.0"


def test_fix_pack_from_myver_v_release_name_fp2(tmp_path):
    ev = _evidence(tmp_path, {"system_info/myver.txt": "Release name is '7.6.0 FP2'\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "FP2"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.6.0"


def test_fix_pack_from_myver_v_release_name_ga(tmp_path):
    ev = _evidence(tmp_path, {"system_info/myver.txt": "Release name is '7.6.0'\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "GA"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.6.0"


def test_fix_pack_from_myver_v_release_name_up8(tmp_path):
    ev = _evidence(tmp_path, {"system_info/myver.txt": "Release name is '7.5.0 UP8'\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "UP8"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.5.0"


def test_fix_pack_priority_2_with_patch_applied(tmp_path):
    ev = _evidence(tmp_path, {"var/log/install.log": "Installed component with patch 7.6.0 FP1 applied\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "FP1"
    assert f["fix_pack"]["confidence"] == 0.98


def test_fix_pack_priority_3_patch_metadata(tmp_path):
    ev = _evidence(tmp_path, {"var/log/qradar_patches.log": "Applying Patch '2026.4.0.20260710212409'\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated"
    assert f["build"]["value"] == "20260710212409"


def test_fix_pack_priority_4_upgraded_cr(tmp_path):
    ev = _evidence(tmp_path, {"var/log/install.log": "This server was upgraded to QRadar 7.6.0.0 CR with patch 7.6.0 FP1 applied\n"})
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["status"] == "validated" and f["fix_pack"]["value"] == "FP1"
    assert f["version"]["value"] == "7.6.0"


def test_no_ga_assumption_for_7_6_0_0_external_version(tmp_path):
    # When only external version 7.6.0.0 exists and NO release name or fix pack evidence exists,
    # it must NEVER be inferred as "7.6.0 GA".
    dep, managed, topo = _scenario()
    v = val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver={"value": "7.6.0.0", "source": "managedhost", "candidates": []},
                                      evidence={}, dfiles={}, lic={})
    f = v["fields"]
    assert f["version"]["value"] == "7.6.0"
    assert f["fix_pack"]["value"] is None
    assert f["fix_pack"]["display"] == "Unable To Validate"


def test_myver_beats_build_correlation_and_installer_metadata(tmp_path):
    ev = _evidence(tmp_path, {
        "opt/qradar/bin/myver": "Release name is '7.6.0 FP1'\n",
        "var/log/hotfix_patcher.log": "2026-09-01 applied patch 7.5.0 UP6 IF2 successfully\n",
        "system_info/rpms.txt": "qradar-release-7.6.0.2-20260710.el8.noarch.rpm\n",
    })
    v = _overview(ev)
    f = v["fields"]
    assert f["fix_pack"]["value"] == "FP1" and f["fix_pack"]["confidence"] == 1.0
    assert f["version"]["value"] == "7.6.0"


def test_authoritative_full_environment_input(tmp_path):
    authoritative_txt = """
External version is '7.6.0.0'
Release name is '7.6.0 FP1'
Patch '2026.4.0.20260710212409'
This server was upgraded to QRadar 7.6.0.0 CR
with patch 7.6.0 FP1 applied
"""
    ev = _evidence(tmp_path, {"opt/qradar/bin/myver": authoritative_txt})
    v = _overview(ev)
    f = v["fields"]
    assert f["version"]["value"] == "7.6.0"
    assert f["fix_pack"]["value"] == "FP1"
    assert f["fix_pack"]["status"] == "validated"
    assert f["fix_pack"]["confidence"] == 1.0
    assert f["build"]["value"] == "20260710212409"


def test_environment_fields_from_the_real_file_layout(tmp_path):
    v = _overview(_evidence(tmp_path), lic={"licenses": [{"id": "52", "current": True, "identity": "QRadar SIEM Software Install", "managed_host_id": "53"}]})
    F = v["fields"]
    assert F["build"]["value"] == "2026.4.0.20260710212409" and F["build"]["confidence"] >= 0.9 and "nva.conf" in F["build"]["source"]
    assert F["os"]["value"].startswith("Red Hat Enterprise Linux release 8.10")
    assert F["install_type"]["value"] == "Software Install" and "deployment.xml" in F["install_type"]["source"] and "license_key" in F["install_type"]["source"]
    assert F["platform"]["value"] == "Virtual Machine" and "virtio" in F["platform"]["record"]
    assert F["hypervisor"]["value"] is None and F["hypervisor"]["display"] == "Not Determined"       # QEMU-compatible hardware alone does not name KVM
    assert F["version"]["value"] == "7.6.0"


def test_install_type_and_platform_are_not_guessed_without_evidence(tmp_path):
    dep, managed, topo = _scenario()
    dep["hosts"][0]["appliance_code"] = None
    v = val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver={}, evidence={}, dfiles={}, lic={})
    for k in ("build", "os", "fix_pack", "version"):
        assert v["fields"][k]["display"] == "Unable To Validate" and v["fields"][k]["value"] is None, k
    # install type / platform say why nothing is shown instead of a generic "Unable To Validate"
    assert v["fields"]["install_type"]["display"] == "Not Determined" and v["fields"]["install_type"]["state"] == "Insufficient Evidence"
    assert v["fields"]["platform"]["display"] == "Not Available" and v["fields"]["platform"]["reason"]
    assert all(v["fields"][k]["value"] is None for k in ("install_type", "platform"))


def test_dmidecode_wins_and_identifies_vmware_and_bare_metal(tmp_path):
    vm = _overview(_evidence(tmp_path, {"system_info/dmidecode.txt": "System Information\n\tManufacturer: VMware, Inc.\n\tProduct Name: VMware Virtual Platform\n"}))["fields"]["platform"]
    assert vm["value"] == "Virtual Machine" and vm["confidence"] >= 0.9
    assert _overview(_evidence(tmp_path / "v2", {"system_info/dmidecode.txt": "System Information\n\tManufacturer: VMware, Inc.\n\tProduct Name: VMware Virtual Platform\n"}))["fields"]["hypervisor"]["value"] == "VMware"
    hw = _overview(collect_env_evidence(_index(tmp_path / "hw", {"system_info/dmidecode.txt": "System Information\n\tManufacturer: Dell Inc.\n\tProduct Name: PowerEdge R640\n"})))
    assert hw["fields"]["platform"]["value"] == "Physical Appliance" and hw["fields"]["hypervisor"]["value"] == "Not Applicable"


def test_vm_serial_alone_is_a_virtual_machine_with_no_named_hypervisor():
    dep, managed, topo = _scenario()
    d = hv.discover(topo, {}, {"capabilities": [CAPS]}, "7")
    plat, hyp = val.virtualization_fields(d)
    assert plat["value"] == "Virtual Machine" and plat["confidence"] == 0.8
    assert hyp["value"] is None and hyp["display"] == "Not Determined" and "does not name the hypervisor" in hyp["reason"]


def test_conflicting_install_evidence_is_not_shown(tmp_path):
    ev = _evidence(tmp_path, {"system_info/dmidecode.txt": "Manufacturer: Dell Inc.\n"})
    f = _overview(ev)["fields"]["install_type"]
    assert f["status"] == "unvalidated" and "disagree" in f["reason"]


def test_evidence_from_another_hosts_tree_is_never_used_for_the_console(tmp_path):
    ev = collect_env_evidence(_index(tmp_path, {"logs_other_20261101_abc/opt/qradar/conf/nva.conf": NVA}))
    assert _overview(ev)["fields"]["build"]["status"] == "unvalidated"


def test_conflicting_versions_are_unable_to_validate(tmp_path):
    dep, managed, topo = _scenario()
    v = val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver={"value": "7.6.0.0", "source": "x", "candidates": [], "consistent": False}, evidence={}, dfiles={}, lic={})
    assert v["fields"]["version"]["status"] == "unvalidated" and "different versions" in v["fields"]["version"]["reason"]


# --------------------------------------------------------------------------- audit panel + licence fields
def test_audit_panel_lists_the_seven_required_fields_with_pass_fail(tmp_path):
    lic = lic_an.analyse_licensing({"eps_licensed": 10000, "fpm_licensed": 400000, "counted_ids": ["52"], "basis_note": "deployed licences on active hosts that have not expired"}, [], [], None, None)
    lic["capacity_basis"] = "deployed licences on active hosts that have not expired"
    lic["counted_ids"] = ["52"]
    v = _overview(_evidence(tmp_path), lic=lic)
    assert [a["label"] for a in v["audit"]] == ["QRadar Version", "Console Count", "Managed Hosts", "EPS License", "FPM License", "Installation Type", "Platform"]
    assert all(a["ok"] for a in v["audit"]) and v["all_validated"] is True
    assert v["fields"]["eps_usage"]["display"] == "Usage Data Not Available" and v["fields"]["eps_usage"]["status"] == "unavailable"
    assert v["fields"]["eps_license"]["display"] == "10,000 EPS" and v["fields"]["fpm_license"]["display"] == "400,000 FPM"


def test_licensed_value_without_a_deployed_record_is_low_confidence_and_not_shown():
    lic = lic_an.analyse_licensing({"eps_licensed": 5000}, [], [], None, None)
    f = _overview({}, lic=lic)["fields"]["eps_license"]
    assert f["status"] == "unvalidated" and f["display"] == "Unable To Validate"


def test_environment_view_only_carries_validated_values(tmp_path):
    F = _overview(_evidence(tmp_path))["fields"]
    env = val.environment_view(F)
    assert env["fix_pack"] in ("GA", "7.6.0 GA") and env["console_count"] == 1 and env["managed_hosts"] == 0 and env["build"] == "2026.4.0.20260710212409"


# --------------------------------------------------------------------------- reports + score use only validated data
def _model(tmp_path, with_console_failure=False):
    v = _overview(_evidence(tmp_path))
    if with_console_failure:
        v["fields"]["console_count"] = val.field("console_count", "Console Count", None, reason="2 Console hosts identified")
    return {"environment": {**val.environment_view(v["fields"]), "version_source": "managedhost / serverhost", "validation": v}}


def test_report_rows_print_unable_to_validate_instead_of_unvalidated_values(tmp_path):
    rows = dict(deploy_lic.env_rows(_model(tmp_path)))
    assert rows["Fix pack"] in ("GA", "7.6.0 GA") and rows["Console count"] == "1" and rows["Build"] == "2026.4.0.20260710212409"
    bad = dict(deploy_lic.env_rows(_model(tmp_path / "bad", with_console_failure=True)))
    assert bad["Console count"] == "Unable To Validate"                                  # never exports "Console = 7"
    assert "7" not in [v for k, v in bad.items() if k.startswith("Console")]
    assert dict(deploy_lic.env_rows({"environment": {"version": "7.6.0.0"}}))["QRadar version"] == "Unable To Validate"   # legacy data with no validation block
    assert deploy_lic.audit_rows(_model(tmp_path / "x"))[0][1] == "Validated"


def test_health_score_ignores_licensing_without_a_validated_licensed_value():
    findings = [{"category": "licensing", "severity": "high", "code": "LIC_NEAR_LIMIT", "priority": "P2"}]
    unavailable = scoring.score_categories(findings, {"licensing": False})
    assert unavailable["licensing"]["data_available"] is False
    with_data = scoring.overall(scoring.score_categories([], {"deployment": True, "licensing": False}))
    assert with_data["score"] == scoring.overall(scoring.score_categories([], {"deployment": True}))["score"]


def test_usage_finding_requires_a_measured_current_value():
    from app.analysis import findings as fnd
    m = lic_an.analyse_licensing({"eps_licensed": 1000}, [], [], None, None)
    out = fnd.build_findings({"licensing": m, "environment": {}})
    assert not [f for f in out if f["code"] in ("LIC_NEAR_LIMIT", "LIC_EPS_EXCEEDED", "LIC_FPM_EXCEEDED")]


# --------------------------------------------------------------------------- API + exports end to end (synthetic get_logs)
def test_a_api_overview_exposes_validation(client, admin_headers, completed_assessment):
    body = client.get(f"/api/assessments/{completed_assessment}/overview", headers=admin_headers).json()
    env = body["environment"]
    v = env["validation"]
    assert env["console_count"] == 1 and v["hosts"]["console"] == 1 and v["hosts"]["result"] == "PASS"
    assert env["console"] == "qr-console01"                                           # hostname kept as a label only
    assert isinstance(env["hosts"], int) and env["managed_hosts"] == env["hosts"] - 1
    assert env["build"] == "2024.1.0.20240101123456" and env["os"].startswith("Red Hat Enterprise Linux release 8.10")
    assert env["fix_pack"] in ("UP8", "7.5.0 UP8") and v["fields"]["fix_pack"]["source"].endswith("VERSION")
    assert env["platform"].startswith("Virtual Machine") and len(v["audit"]) == 7 and "hypervisor" in v["fields"]
    eps = body["licensing"]["eps"]
    assert eps["usage"]["status"] in ("validated", "exceeds_licence", "not_available")
    assert eps["usage"]["status"] != "validated" or eps["consumption_pct"] is not None


def _export_text(client, headers, aid, fmt):
    r = client.post(f"/api/assessments/{aid}/exports/{fmt}", headers=headers)
    assert r.status_code == 200, (fmt, r.text)
    raw = client.get(r.json()["download"], headers=headers).content
    if fmt == "pdf":
        import pymupdf as fitz
        return " ".join(page.get_text() for page in fitz.open(stream=raw, filetype="pdf"))
    z = zipfile.ZipFile(BytesIO(raw))
    part = {"docx": "word/document.xml", "pptx": "ppt/slides/"}[fmt]
    return " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))


@pytest.mark.parametrize("fmt", ["docx", "pptx", "pdf"])
def test_a_exports_use_validated_environment_data(client, admin_headers, completed_assessment, fmt):
    text = _export_text(client, admin_headers, completed_assessment, fmt)
    assert "2024.1.0.20240101123456" in text                       # validated build
    assert "7.5.0" in text
    if fmt != "pptx":
        assert "Installation type" in text and "Console count" in text
        assert "Data validation" not in text
    assert "Console = 7" not in text
