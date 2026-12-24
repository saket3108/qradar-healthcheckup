"""Installation type / platform / hypervisor extracted from ``log_qradar_info`` (SYSTEM INFO, MYVER, Host Capabilities): per host, evidence-backed."""
from __future__ import annotations

import io
import tarfile

import pytest

from app.analysis import hwinfo
from app.analysis import hypervisor as hv
from app.analysis import validation as val
from app.pipeline.collect import collect_env_evidence
from app.reports import deploy_lic
from tests.test_a_hwinfo import sec
from tests.test_a_hypervisor import APP, CONSOLE, DMI_DELL, DMI_VMWARE, EP, _docx_text, _model_with, _pdf_text, _pptx_text, host
from tests.test_a_overview_validation import _index, _mh, _scenario


def qinfo(install: str | None = "appliance", *, console: bool = True, appliance: str = "3148", ip: str = "10.0.0.1", name: str = "Console01", release: str = "7.6.0 FP1",
          build: str = "20260513000000", ha: str = "primary", caps: bool = True, uname_host: str | None = None, extra: str = "") -> str:
    """A sanitized log_qradar_info in the real get_logs layout."""
    myver = [f"Product is 'QRadar'", f"Appliance is '{appliance}'"]
    if install is not None:
        myver.append(f"Install type is '{install}'")
    myver += ["Core version is '2026.4.0.20260513000000'", "External version is '7.6.0.0'", f"Release name is '{release}'",
              f"Console: '{str(console).lower()}'", f"Console IP: '{ip if console else '10.0.0.1'}'", f"IP address: '{ip}'", f"HA identity: '{ha}'"]
    sysinfo = (f"Linux {uname_host or name + '-primary.corp.local'} 4.18.0-553.el8_10.x86_64 #1 SMP x86_64 GNU/Linux\n\nRunning get_logs.sh version  v6.4\n"
               f"Install and Patch info: This server was upgraded to QRadar 7.6.0.0 CR (Build {build}) on Wed Nov 11 16:50:03 IST 2026.\n\n"
               f"Appliance Type: {appliance}\nOS: Red Hat Enterprise Linux release 8.10 (Ootpa)")
    capsx = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<HostCapabilities\n    xmlns="http://www.q1labs.com/products/qradar"\n    isConsole="{str(console).lower()}"\n'
             f'    IP="{ip}"\n    applianceType="{appliance}"\n    hostName="{name}"\n    hardwareSerial="ABC1234"\n    managementInterface="bond0"\n/>') if caps else ""
    lscpu = "Architecture: x86_64\nCPU(s): 104\nThread(s) per core: 2\nCore(s) per socket: 26\nSocket(s): 2\nVirtualization: VT-x\nFlags: fpu vme vmx"
    return (sec("SYSTEM INFO", sysinfo) + sec("MYVER", "\n".join(myver)) + sec("LSCPU", lscpu) + sec("HARDWARE CLASS", "xx48") +
            (sec("Host Capabilities", capsx) if caps else "") + extra)


def ev(tmp_path, files):
    return collect_env_evidence(_index(tmp_path, files))


def _ov(evidence, dfiles=None):
    """Overview validation for a Console whose deployment.xml / licence say nothing about the install type, so only the collected files speak."""
    dep, managed, topo = _scenario("7", managed=[_mh(53, "7", "10.0.0.1", console=True, code=None)])
    for h in dep["hosts"]:
        h["appliance_code"] = None
    ver = {"value": "7.6.0.0", "source": "managedhost / serverhost", "candidates": [{"version": "7.6.0.0", "source": "managedhost / serverhost", "host": "7"}], "consistent": True}
    return val.build_overview_validation(topo=topo, dep=dep, mh_rows=managed, ver=ver, evidence=evidence, dfiles=dfiles or {}, lic={})


def disc(tmp_path, files, nodes=None, dfiles=None):
    e = ev(tmp_path, files)
    return hwinfo.attach(hv.discover({"nodes": nodes or [CONSOLE]}, e, dfiles or {}, "1"), e)


# ------------------------------------------------------------------------------------------------ discovery and file-name variations
@pytest.mark.parametrize("path", ["log_qradar_info.20261217.txt", "log_qradar_info.txt", "log_qradar_info.20261217.log", "get_logs/nested/log_qradar_info.1.txt",
                                  "logs_Console01_20261217_aad7b80c/log_qradar_info.20261217.txt"])
def test_log_qradar_info_is_found_in_every_location_and_name_variant(tmp_path, path):
    d = disc(tmp_path, {path: qinfo("appliance")})
    h = host(d, "Console01")
    assert h["identity"]["install_type"]["value"] == "appliance"
    assert h["identity"]["install_type"]["source"] == path and h["identity"]["install_type"]["section"] == "MYVER"
    assert h["identity"]["install_type"]["record"] == "Install type is 'appliance'"


def test_unrelated_files_and_malformed_values_are_ignored(tmp_path):
    bad = qinfo("appliance").replace("Install type is 'appliance'", "Install type is '<script>alert(1)</script>'")
    h = host(disc(tmp_path, {"log_qradar_info.1.txt": bad}), "Console01")
    assert "install_type" not in h["identity"]
    assert host(disc(tmp_path / "n", {"other.txt": qinfo("appliance")}), "Console01")["identity"] == {}


@pytest.mark.parametrize("release,fix", [("7.6.0 FP1", "FP1"), ("7.5.0 UP9", None), ("7.5.0 GA", None)])
def test_version_fields_come_from_the_files_own_myver_section(tmp_path, release, fix):
    p = hwinfo.parse_qradar_info_version(qinfo("software", release=release, build="20250101000000"))
    assert p["release_name"] == release and p["build"] and p["version"]
    if fix:
        assert p["fix_pack"] == fix
    e = ev(tmp_path, {"log_qradar_info.1.txt": qinfo("software", release=release)})
    assert e["myver"] and e["myver"][0]["path"] == "log_qradar_info.1.txt"


# ------------------------------------------------------------------------------------------------ installation type
def test_myver_install_type_appliance_is_validated_without_claiming_physical_or_virtual(tmp_path):
    e = ev(tmp_path, {"log_qradar_info.20261217.txt": qinfo("appliance")})
    v = _ov(e)
    f = v["fields"]["install_type"]
    assert f["status"] == "validated" and f["display"] == "Appliance" and f["state"] == "Validated"
    assert f["source"] == "log_qradar_info.20261217.txt" and f["record"] == "Install type is 'appliance'" and f["detail"]["section"] == "MYVER"
    assert "Hardware" not in f["display"] and "Virtual" not in f["display"]


def test_myver_install_type_software(tmp_path):
    f = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo("software", appliance="software")}))["fields"]["install_type"]
    assert f["display"] == "Software Install" and f["status"] == "validated"


def test_install_type_without_any_evidence_is_not_determined_with_a_reason(tmp_path):
    f = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo(None)}))["fields"]["install_type"]
    assert f["status"] != "validated" and f["display"] == "Not Available" and f["state"] == "Insufficient Evidence" and "Install type" in f["reason"]


def test_installation_type_deployment_type_and_platform_are_separate_concepts(tmp_path):
    v = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo("appliance")}))
    F = v["fields"]
    assert F["install_type"]["display"] == "Appliance"
    assert F["deployment_type"]["display"] != F["install_type"]["display"]
    assert F["platform"]["value"] is None                                          # an appliance install is not a platform, and managed hosts do not make it virtual
    assert F["os"]["display"] != F["install_type"]["display"]


# ------------------------------------------------------------------------------------------------ platform / hypervisor are never inferred
def test_vtx_hardware_class_and_appliance_code_do_not_name_a_platform_or_hypervisor(tmp_path):
    v = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo("appliance")}))
    F = v["fields"]
    assert F["virtualization_technology"]["display"].startswith("VT-x") and F["hardware_class"]["display"].startswith("xx48")
    assert F["platform"]["value"] is None and F["platform"]["display"] == "Not Available" and F["platform"]["state"] == "Insufficient Evidence"
    assert "physical, virtual or cloud" in F["platform"]["reason"]
    assert F["hypervisor"]["value"] is None and F["hypervisor"]["display"] == "Not Available" and "No explicit hypervisor identification" in F["hypervisor"]["reason"]


def test_appliance_install_with_dell_smbios_is_a_hardware_appliance(tmp_path):
    v = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo("appliance"), "system_info/dmidecode.txt": DMI_DELL}))["fields"]
    assert v["install_type"]["display"] == "Hardware Appliance" and v["platform"]["value"] == "Physical Appliance" and v["hypervisor"]["value"] == "Not Applicable"


def test_appliance_install_on_vmware_is_a_virtual_appliance_and_names_the_hypervisor(tmp_path):
    v = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo("appliance"), "system_info/dmidecode.txt": DMI_VMWARE}))["fields"]
    assert v["install_type"]["display"] == "Virtual Appliance" and v["platform"]["value"] == "Virtual Machine" and v["hypervisor"]["value"] == "VMware"


def test_lscpu_hypervisor_vendor_names_kvm(tmp_path):
    t = qinfo("appliance").replace("Virtualization: VT-x", "Hypervisor vendor: KVM\nVirtualization type: full\nVirtualization: VT-x").replace("fpu vme vmx", "fpu vme vmx hypervisor")
    v = _ov(ev(tmp_path, {"log_qradar_info.1.txt": t}))["fields"]
    assert v["hypervisor"]["value"] == "KVM" and v["platform"]["value"] == "Virtual Machine"


# ------------------------------------------------------------------------------------------------ conflicts and missing values
def test_myver_appliance_versus_hostcapabilities_software_is_reported_as_conflicting_evidence(tmp_path):
    caps = {"file": "opt/qradar/conf/capabilities/hostcapabilities.xml", "prefix": "", "ip": "10.0.0.1", "console": True, "appliance_type": "software", "serial": "X"}
    f = _ov(ev(tmp_path, {"log_qradar_info.1.txt": qinfo("appliance")}), {"capabilities": [caps]})["fields"]["install_type"]
    assert f["status"] != "validated" and f["state"] == "Conflicting Evidence" and f["display"] == "Conflicting Evidence" and f["value"] is None
    assert {e["kind"] for e in f["detail"]["evidence"]} == {"appliance", "software"}


def test_two_console_files_that_disagree_keep_both_values_with_their_dates(tmp_path):
    files = {"log_qradar_info.20261201.txt": qinfo("software"), "log_qradar_info.20261217.txt": qinfo("appliance")}
    h = host(disc(tmp_path, files), "Console01")
    assert h["identity"]["install_type"]["value"] == "appliance" and h["identity"]["install_type"]["collected"] == "2026-12-17"      # latest is the selected record
    clash = h["identity_conflicts"]["install_type"]
    assert [(c["value"], c["collected"]) for c in clash] == [("appliance", "2026-12-17"), ("software", "2026-12-01")]
    f = _ov(ev(tmp_path / "o", files))["fields"]["install_type"]
    assert f["state"] == "Conflicting Evidence" and f["value"] is None
    assert "log_qradar_info.20261201.txt" in f["reason"] and "log_qradar_info.20261217.txt" in f["reason"] and "2026-12-01" in f["reason"]


def test_missing_log_qradar_info_does_not_invent_anything(tmp_path):
    v = _ov(ev(tmp_path, {"x.log": "-"}))["fields"]
    for k in ("install_type", "platform", "hypervisor"):
        assert v[k]["value"] is None and v[k]["status"] != "validated" and v[k]["reason"]


# ------------------------------------------------------------------------------------------------ multiple hosts / consolidated packages
def _consolidated(tmp_path):
    files = {"log_qradar_info.20261217.txt": qinfo("appliance"),
             "logs_EP01-primary_20261217_aa11/log_qradar_info.20261217.txt": qinfo("software", console=False, appliance="software", ip="10.0.0.2", name="EP01", ha="primary"),
             "logs_AppHost01_20261217_bb22/nested/log_qradar_info.20261217.txt": qinfo("appliance", console=False, appliance="4000", ip="10.0.0.99", name="AppHost01", caps=False)}
    return disc(tmp_path, files, [CONSOLE, EP, APP])


def test_each_host_gets_its_own_identity_and_the_console_is_never_overwritten(tmp_path):
    d = _consolidated(tmp_path)
    c, e, a = host(d, "Console01"), host(d, "EP01"), host(d, "AppHost01")
    assert c["identity"]["install_type"]["value"] == "appliance" and c["identity"]["appliance_type"]["value"] == "3148" and c["identity"]["is_console"]["value"] == "true"
    assert e["identity"]["install_type"]["value"] == "software" and e["identity"]["install_type"]["source"].startswith("logs_EP01-primary_")
    assert a["identity"]["appliance_type"]["value"] == "4000" and a["identity"]["is_console"]["value"] == "false"
    assert not c["identity_conflicts"] and not e["identity_conflicts"]
    assert len({h["identity"]["install_type"]["source"] for h in d["hosts"]}) == 3                       # three files, three hosts, no sharing


def test_ha_suffix_in_the_get_logs_folder_name_still_identifies_the_host():
    nodes = [CONSOLE, EP]
    assert hv.owner_of("logs_EP01-primary_20261217_aa11", nodes, CONSOLE)["hostname"] == "EP01"
    assert hv.owner_of("logs_EP01-secondary_20261217_aa11", nodes, CONSOLE)["hostname"] == "EP01"
    assert hv.owner_of("logs_EP01_20261217_aa11", nodes, CONSOLE)["hostname"] == "EP01"


def test_file_identity_beats_the_archive_name_when_attributing_a_file(tmp_path):
    # EP01's own package, uploaded as a flat archive: the file says Console: 'false', so it is never given to the Console
    files = {"log_qradar_info.20261217.txt": qinfo("software", console=False, appliance="software", ip="10.0.0.2", name="EP01")}
    d = disc(tmp_path, files, [CONSOLE, EP])
    assert host(d, "EP01")["identity"]["install_type"]["value"] == "software"
    assert host(d, "Console01")["identity"] == {}
    only = disc(tmp_path / "o", {"log_qradar_info.1.txt": qinfo("software", console=False, appliance="software", ip="10.9.9.9", name="Unknown")}, [CONSOLE, EP])
    assert host(only, "Console01")["identity"] == {} and host(only, "EP01")["identity"] == {}


def test_overview_install_type_uses_only_the_consoles_own_file(tmp_path):
    files = {"log_qradar_info.20261217.txt": qinfo("appliance"), "logs_EP01-primary_20261217_aa11/log_qradar_info.20261217.txt": qinfo("software", console=False, ip="10.0.0.2", name="EP01")}
    f = _ov(ev(tmp_path, files))["fields"]["install_type"]
    assert f["display"] == "Appliance" and f["source"] == "log_qradar_info.20261217.txt"


# ------------------------------------------------------------------------------------------------ report consistency
@pytest.fixture(scope="module")
def report_model(tmp_path_factory):
    e = ev(tmp_path_factory.mktemp("rep"), {"log_qradar_info.20261217.txt": qinfo("appliance")})
    v = _ov(e)
    m = _model_with(hv.discover({"nodes": [CONSOLE]}, e, {}, "1"), [CONSOLE])
    m["environment"] = {**val.environment_view(v["fields"]), "validation": v}
    return m, v


def test_env_rows_match_the_overview_api_fields(report_model):
    m, v = report_model
    rows = dict(deploy_lic.env_rows(m))
    assert rows["Installation type"] == v["fields"]["install_type"]["display"] == "Appliance"
    assert rows["Platform"] == v["fields"]["platform"]["display"] == "Not Available"             # plain value: no reason text in the report row
    assert rows["Hypervisor"] == v["fields"]["hypervisor"]["display"] == "Not Available"
    assert "Unable To Validate" not in (rows["Installation type"], rows["Platform"], rows["Hypervisor"])


def test_pdf_word_and_pptx_show_the_same_values(report_model):
    m, _ = report_model
    for text in (_pdf_text(m), _docx_text(m), _pptx_text(m)):
        assert "Appliance" in text and "Not Available" in text
        assert "Not Available" in text


# ------------------------------------------------------------------------------------------------ API and reprocessing of an existing assessment
def _bundle_with(src, name: str, content: str) -> io.BytesIO:
    out = io.BytesIO()
    with tarfile.open(src, "r:gz") as r, tarfile.open(fileobj=out, mode="w:gz") as w:
        for m in r.getmembers():
            w.addfile(m, r.extractfile(m) if m.isfile() else None)
        raw = content.encode()
        ti = tarfile.TarInfo(name)
        ti.size = len(raw)
        w.addfile(ti, io.BytesIO(raw))
    out.seek(0)
    return out


def test_reprocessing_an_existing_assessment_refreshes_the_environment_without_a_new_upload(client, admin_headers, sample_bundle):
    from app.pipeline import dispatch, runner

    up = client.post("/api/uploads/direct", files={"file": ("with_info.tar.gz", _bundle_with(sample_bundle, "log_qradar_info.20261217.txt", qinfo("appliance", caps=False)), "application/gzip")},
                     headers=admin_headers)
    aid = client.post("/api/assessments", json={"upload_id": up.json()["upload_id"], "customer_name": "Reprocess"}, headers=admin_headers).json()["id"]
    dispatch.wait_idle(180)
    ov = lambda: client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()["environment"]
    fresh = ov()["validation"]["fields"]["install_type"]
    assert fresh["display"].endswith("Appliance") or fresh["display"] == "Appliance"        # the sample bundle's PCI list shows a VM, which refines the label
    assert fresh["record"] == "Install type is 'appliance'" and "log_qradar_info.20261217.txt" in fresh["source"] and fresh["state"] == "Validated"
    # make the stored assessment look like one analysed before this fix: its evidence carries no identity
    stale = runner._load(aid, "env_evidence")
    stale["qradar_info"] = [{**e, "parsed": {k: v for k, v in e["parsed"].items() if k != "identity"}} for e in stale["qradar_info"]]
    runner._save(aid, "env_evidence", stale)
    assert client.post(f"/api/assessments/{aid}/resume?from_stage=findings", headers=admin_headers).status_code in (200, 202)
    dispatch.wait_idle(180)
    assert ov()["validation"]["fields"]["install_type"]["record"] != "Install type is 'appliance'"           # the explicit MYVER line is not in the stale evidence
    # reprocess from the stored extracted package: no new upload
    assert client.post(f"/api/assessments/{aid}/resume?from_stage=deployment", headers=admin_headers).status_code in (200, 202)
    dispatch.wait_idle(180)
    f = ov()["validation"]["fields"]["install_type"]
    assert f["record"] == "Install type is 'appliance'" and f["state"] == "Validated"
    assert client.get(f"/api/assessments/{aid}", headers=admin_headers).json()["status"] in ("completed", "partial")


# ------------------------------------------------------------------------------------------------ MYVER / LSCPU reference input, CPU architecture, appliance model
REFERENCE = ("-" * 86 + "\nMYVER\n" + "-" * 86 + "\nProduct is 'QRadar'\nAppliance is '3129'\nInstall type is 'appliance'\n\n"
             + "-" * 86 + "\nLSCPU\n" + "-" * 86 + "\nArchitecture: x86_64\nVirtualization: VT-x\n")


def test_reference_myver_and_lscpu_input(tmp_path):
    """The mandatory reference: only these two sections are available."""
    F = _ov(ev(tmp_path, {"log_qradar_info.20260101.txt": REFERENCE}))["fields"]
    assert F["install_type"]["display"] == "Appliance" and F["install_type"]["status"] == "validated"
    assert F["appliance_model"]["display"] == "3129" and F["cpu_architecture"]["display"] == "x86_64" and F["virtualization_technology"]["display"] == "VT-x"
    assert F["platform"]["value"] is None and F["platform"]["display"] == "Not Available"          # architecture, VT-x and 'appliance' do not say physical or virtual
    assert F["hypervisor"]["value"] is None and F["hypervisor"]["display"] == "Not Available"
    for k, section, record in (("install_type", "MYVER", "Install type is 'appliance'"), ("appliance_model", "MYVER", "Appliance is '3129'"),
                               ("cpu_architecture", "LSCPU", "Architecture: x86_64"), ("virtualization_technology", "LSCPU", "Virtualization: VT-x")):
        assert F[k]["source"] == "log_qradar_info.20260101.txt" and F[k]["detail"]["section"] == section and F[k]["record"] == record and F[k]["state"] == "Validated", k
    assert F["cpu_architecture"]["detail"]["per_host"][0]["value"] == "x86_64" and F["cpu_architecture"]["detail"]["per_host"][0]["hostname"]


@pytest.mark.parametrize("myver_line,lscpu_arch", [("Install type is 'appliance'", "Architecture: x86_64"), ("install TYPE   is   'Appliance'", "ARCHITECTURE :   x86_64  "),
                                                   ('Install type is "appliance"', "Architecture:x86_64"), ("Install type is appliance", "  Architecture:\tx86_64")])
def test_whitespace_case_quotes_and_line_endings_are_tolerated(myver_line, lscpu_arch):
    for eol in ("\n", "\r\n"):
        text = ("-" * 20 + "\nMYVER\n" + "-" * 20 + f"\nProduct is 'QRadar'\n{myver_line}\n\n" + "-" * 120 + "\n  lscpu\n" + "-" * 120 + f"\n{lscpu_arch}\nVirtualization: VT-x\n").replace("\n", eol)
        p = hwinfo.parse_qradar_info(text)
        assert p["identity"]["install_type"]["value"].lower() == "appliance" and p["cpu_architecture"] == "x86_64" and p["virtualization_technology"] == "VT-x"


def test_missing_myver_or_lscpu_leaves_only_that_part_empty(tmp_path):
    no_myver = REFERENCE.split("-" * 86 + "\nLSCPU")[0]
    only_lscpu = "-" * 86 + "\nLSCPU" + REFERENCE.split("\nLSCPU", 1)[1].replace("\n" + "-" * 86, "\n" + "-" * 86, 1)
    F = _ov(ev(tmp_path, {"log_qradar_info.1.txt": only_lscpu}))["fields"]
    assert F["cpu_architecture"]["display"] == "x86_64" and F["install_type"]["display"] == "Not Available" and F["appliance_model"]["display"] == "Not Available"
    F = _ov(ev(tmp_path / "m", {"log_qradar_info.1.txt": no_myver}))["fields"]
    assert F["install_type"]["display"] == "Appliance" and F["cpu_architecture"]["display"] == "Not Available" and F["cpu_architecture"]["status"] != "validated"


def test_cpu_architecture_and_appliance_model_are_per_host_with_coverage(tmp_path):
    files = {"log_qradar_info.20261217.txt": qinfo("appliance"),
             "logs_EP01-primary_20261217_aa11/log_qradar_info.20261217.txt": qinfo("software", console=False, appliance="3128", ip="10.0.0.2", name="EP01").replace("x86_64", "x86_64"),
             "logs_AppHost01_20261217_bb22/log_qradar_info.20261217.txt": "-" * 86 + "\nMYVER\n" + "-" * 86 + "\nAppliance is '4000'\nConsole: 'false'\nIP address: '10.0.0.4'\n"}
    d = disc(tmp_path, files, [CONSOLE, EP, APP])
    assert {h["hostname"]: h["appliance_model"] for h in d["hosts"]} == {"Console01": "3148", "EP01": "3128", "AppHost01": "4000"}
    assert host(d, "AppHost01")["cpu_architecture"] is None                                 # nothing is copied from another host
    one = disc(tmp_path / "one", {"log_qradar_info.1.txt": REFERENCE}, [CONSOLE, EP, APP])
    f = val.host_identity_fields(one)
    assert f[0]["display"] == "x86_64 (1 of 3 hosts)" and f[1]["display"] == "3129 (1 of 3 hosts)"
    mixed = val.host_identity_fields(disc(tmp_path / "mx", {"log_qradar_info.1.txt": REFERENCE, "logs_EP01_20261217_aa/log_qradar_info.1.txt": REFERENCE.replace("x86_64", "aarch64").replace("Console: 'true'", "")}, [CONSOLE, EP]))
    assert mixed[0]["display"] == "Mixed (aarch64, x86_64)"


def test_reports_show_cpu_architecture_and_appliance_model(tmp_path):
    e = ev(tmp_path, {"log_qradar_info.20260101.txt": REFERENCE})
    v = _ov(e)
    m = _model_with(hv.discover({"nodes": [CONSOLE]}, e, {}, "1"), [CONSOLE])
    m["environment"] = {**val.environment_view(v["fields"]), "validation": v}
    rows = dict(deploy_lic.env_rows(m))
    assert rows["CPU architecture"] == "x86_64" and rows["Appliance model"] == "3129" and rows["Virtualization technology"] == "VT-x" and rows["Installation type"] == "Appliance"
    for text in (_pdf_text(m), _docx_text(m), _pptx_text(m)):
        assert "CPU architecture" in text and "x86_64" in text and "Appliance model" in text and "3129" in text


# ------------------------------------------------------------------------------------------------ clean Overview values and start-up refresh of stored assessments
def test_overview_block_is_stamped_with_the_extraction_revision(tmp_path):
    assert _ov(ev(tmp_path, {"log_qradar_info.20260101.txt": REFERENCE}))["rev"] == val.ENV_REV


def test_report_rows_are_plain_values_without_reasons_or_parser_text(report_model):
    m, _ = report_model
    for k, v in deploy_lic.env_rows(m):
        assert "(" not in v or k == "QRadar version", (k, v)
        assert not any(w in v.lower() for w in ("reason", "no smbios", "collected", "evidence", "parser")), (k, v)
    for text in (_pdf_text(m), _docx_text(m), _pptx_text(m)):
        assert "No SMBIOS" not in text and "View Source Evidence" not in text


def test_startup_refresh_selects_assessments_stored_by_an_older_extraction(client, admin_headers, sample_bundle):
    from app.pipeline import dispatch, runner

    up = client.post("/api/uploads/direct", files={"file": ("with_info.tar.gz", _bundle_with(sample_bundle, "log_qradar_info.20261217.txt", REFERENCE), "application/gzip")}, headers=admin_headers)
    aid = client.post("/api/assessments", json={"upload_id": up.json()["upload_id"], "customer_name": "Startup refresh"}, headers=admin_headers).json()["id"]
    dispatch.wait_idle(180)
    ov = lambda: client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()["environment"]["validation"]
    assert ov()["rev"] == val.ENV_REV and aid not in runner.outdated_environment_jobs()              # current extraction: left alone
    old = runner._load(aid, "a_environment")
    old["validation"].pop("rev")                                                                      # what an assessment stored by an older release looks like
    old["validation"]["fields"]["install_type"].update(display="Unable To Validate", value=None, status="unvalidated")
    runner._save(aid, "a_environment", old)
    assert ov()["fields"]["install_type"]["display"] == "Unable To Validate"
    ids = runner.outdated_environment_jobs()
    assert aid in ids
    assert client.get(f"/api/assessments/{aid}", headers=admin_headers).json()["status"] == "queued"
    for i in ids:
        dispatch.enqueue(i, "deployment")
    dispatch.wait_idle(180)
    v = ov()
    assert v["rev"] == val.ENV_REV and v["fields"]["install_type"]["display"].endswith("Appliance") and v["fields"]["appliance_model"]["display"].startswith("3129")
    assert client.get(f"/api/assessments/{aid}", headers=admin_headers).json()["status"] == "completed"
    assert aid not in runner.outdated_environment_jobs()
