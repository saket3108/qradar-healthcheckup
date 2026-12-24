"""Hypervisor discovery: per-host evidence, no guessing, conflict handling, and the Overview / Infrastructure / report integration."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.analysis import hypervisor as hv
from app.analysis import sizing
from app.analysis import validation as val
from app.pipeline.collect import collect_env_evidence
from app.reports import deploy_lic, docx_report, pdf, pptx_report, sizing_report
from tests.test_a_dbstats import _model
from tests.test_a_overview_validation import _index

DMI_VMWARE = "System Information\n\tManufacturer: VMware, Inc.\n\tProduct Name: VMware Virtual Platform\n\tVersion: None\n"
DMI_DELL = "System Information\n\tManufacturer: Dell Inc.\n\tProduct Name: PowerEdge R640\n"
DMI_HYPERV = "System Information\n\tManufacturer: Microsoft Corporation\n\tProduct Name: Virtual Machine\n"
DMI_QEMU = "System Information\n\tManufacturer: QEMU\n\tProduct Name: Standard PC (i440FX + PIIX, 1996)\n"
DMI_NUTANIX = "System Information\n\tManufacturer: Nutanix\n\tProduct Name: AHV\n"


def N(i, host, role, ip):
    return {"id": str(i), "hostname": host, "ip": ip, "role": role}


CONSOLE, EP, EC, APP = N(1, "Console01", "Console", "10.0.0.1"), N(2, "EP01", "EP", "10.0.0.2"), N(3, "EC01", "EC", "10.0.0.3"), N(4, "AppHost01", "App Host", "10.0.0.4")
TOPO = {"nodes": [CONSOLE, EP, EC, APP]}


def find(tmp_path, files, nodes=None):
    ev = collect_env_evidence(_index(tmp_path, files))
    return hv.discover({"nodes": nodes or [CONSOLE]}, ev, {}, "1")


def host(d, name):
    return next(h for h in d["hosts"] if h["hostname"] == name)


# ---- Tests 1-7 from the specification --------------------------------------------------------------
def test_1_vmware_from_dmidecode(tmp_path):
    h = host(find(tmp_path, {"system_info/dmidecode.txt": DMI_VMWARE}), "Console01")
    assert (h["platform"], h["hypervisor"], h["validation"]) == ("Virtual Machine", "VMware", "Confirmed")
    assert h["method"] == "dmidecode" and "VMware Virtual Platform" in h["record"] and h["source"] == "system_info/dmidecode.txt"


def test_2_kvm_from_systemd_detect_virt(tmp_path):
    h = host(find(tmp_path, {"system_info/systemd-detect-virt.txt": "kvm\n"}), "Console01")
    assert (h["platform"], h["hypervisor"], h["validation"]) == ("Virtual Machine", "KVM", "Confirmed") and h["method"] == "systemd-detect-virt"


def test_3_hyperv_from_systemd_detect_virt_microsoft(tmp_path):
    h = host(find(tmp_path, {"system_info/systemd-detect-virt.txt": "microsoft\n"}), "Console01")
    assert h["hypervisor"] == "Microsoft Hyper-V" and h["platform"] == "Virtual Machine"
    assert host(find(tmp_path / "d", {"system_info/dmidecode.txt": DMI_HYPERV}), "Console01")["hypervisor"] == "Microsoft Hyper-V"


def test_4_physical_host_is_not_applicable(tmp_path):
    h = host(find(tmp_path, {"system_info/dmidecode.txt": DMI_DELL}), "Console01")
    assert (h["platform"], h["hypervisor"], h["validation"]) == ("Physical Appliance", "Not Applicable", "Confirmed")


def test_5_missing_data_is_unable_to_determine_not_a_guess(tmp_path):
    h = host(find(tmp_path, {"var/log/other.log": "nothing here\n"}), "Console01")
    assert (h["platform"], h["hypervisor"], h["validation"]) == ("Unable to Determine", "Unable to Determine", "Insufficient Evidence")
    assert "No SMBIOS" in h["reason"] and h["evidence"] == []


def test_6_console_and_managed_hosts_keep_their_own_hypervisor(tmp_path):
    files = {"system_info/dmidecode.txt": DMI_VMWARE,                                        # the Console's own tree (bundle root)
             "logs_EP01_20260101_ab12/system_info/systemd-detect-virt.txt": "kvm\n",
             "logs_EC01_20260101_cd34/system_info/dmidecode.txt": DMI_DELL,
             "logs_AppHost01_20260101_ef56/system_info/dmidecode.txt": DMI_VMWARE}
    d = find(tmp_path, files, TOPO["nodes"])
    got = {h["hostname"]: (h["platform"], h["hypervisor"]) for h in d["hosts"]}
    assert got == {"Console01": ("Virtual Machine", "VMware"), "EP01": ("Virtual Machine", "KVM"),
                   "EC01": ("Physical Appliance", "Not Applicable"), "AppHost01": ("Virtual Machine", "VMware")}
    assert len(d["hosts"]) == 4 and d["summary"]["hypervisor"] == "Mixed Environment" and d["summary"]["mixed"] is True


def test_7_conflicting_evidence_selects_nothing(tmp_path):
    h = host(find(tmp_path, {"system_info/dmidecode.txt": DMI_VMWARE, "system_info/systemd-detect-virt.txt": "kvm\n"}), "Console01")
    assert h["hypervisor"] == "Unable to Determine" and h["validation"] == "Conflicting Evidence" and h["conflicts"]
    assert "VMware" in h["conflicts"][0] and "KVM" in h["conflicts"][0]
    p = host(find(tmp_path / "p", {"system_info/dmidecode.txt": DMI_DELL, "system_info/systemd-detect-virt.txt": "vmware\n"}), "Console01")
    assert p["validation"] == "Conflicting Evidence" and p["hypervisor"] == "Unable to Determine" and p["platform"] == "Unable to Determine"


# ---- generic indicators never become a named hypervisor ---------------------------------------------
def test_qemu_hardware_alone_does_not_name_kvm_or_nutanix(tmp_path):
    h = host(find(tmp_path, {"system_info/dmidecode.txt": DMI_QEMU}), "Console01")
    assert h["platform"] == "Virtual Machine" and h["hypervisor"] == "QEMU" and "does not show" in h["note"]
    pci = host(find(tmp_path / "p", {"var/log/setup-1/check-hardware.log": "0100: 1af4:1001 SCSI storage controller: Red Hat, Inc Virtio block device\n"}), "Console01")
    assert pci["platform"] == "Virtual Machine" and pci["hypervisor"] == "Unable to Determine" and "does not name the hypervisor" in pci["reason"]


def test_nutanix_ahv_is_named_only_with_nutanix_evidence(tmp_path):
    assert host(find(tmp_path, {"system_info/dmidecode.txt": DMI_NUTANIX}), "Console01")["hypervisor"] == "Nutanix AHV"
    both = {"system_info/dmidecode.txt": DMI_NUTANIX, "system_info/systemd-detect-virt.txt": "kvm\n"}
    assert host(find(tmp_path / "b", both), "Console01")["hypervisor"] == "Nutanix AHV"            # KVM generalises AHV; no conflict is raised


def test_detect_virt_none_and_missing_cpu_flag_do_not_prove_physical(tmp_path):
    h = host(find(tmp_path, {"system_info/systemd-detect-virt.txt": "none\n"}), "Console01")
    assert h["platform"] == "Unable to Determine" and "does not by itself confirm physical hardware" in h["reason"]
    two = {"system_info/systemd-detect-virt.txt": "none\n", "system_info/lscpu.txt": "Architecture: x86_64\nFlags: fpu vme sse\n"}
    assert host(find(tmp_path / "t", two), "Console01")["platform"] == "Physical Appliance"          # two independent tools agree


def test_cpu_hypervisor_flag_is_virtual_but_not_a_vendor(tmp_path):
    h = host(find(tmp_path, {"system_info/lscpu.txt": "Flags: fpu vme hypervisor lahf_lm\nModel name: Intel Xeon\n"}), "Console01")
    assert h["platform"] == "Virtual Machine" and h["hypervisor"] == "Unable to Determine"
    named = host(find(tmp_path / "n", {"system_info/lscpu.txt": "Hypervisor vendor: VMware\nVirtualization type: full\nFlags: hypervisor\n"}), "Console01")
    assert named["hypervisor"] == "VMware" and named["method"] == "lscpu"
    assert "Model name" not in str(named["evidence"])                                                # CPU model names are never used


def test_hostnamectl_virt_what_and_dmesg(tmp_path):
    assert host(find(tmp_path, {"system_info/hostnamectl.txt": "Virtualization: microsoft\nChassis: vm\n"}), "Console01")["hypervisor"] == "Microsoft Hyper-V"
    assert host(find(tmp_path / "w", {"system_info/virt-what.txt": "xen\nxen-hvm\n"}), "Console01")["hypervisor"] == "Xen"
    assert host(find(tmp_path / "d", {"var/log/dmesg": "[0.0] Hypervisor detected: KVM\n"}), "Console01")["hypervisor"] == "KVM"


def test_sys_class_dmi_files(tmp_path):
    h = host(find(tmp_path, {"sys/class/dmi/id/sys_vendor": "VMware, Inc.\n", "sys/class/dmi/id/product_name": "VMware7,1\n"}), "Console01")
    assert h["hypervisor"] == "VMware" and h["method"] == "dmidecode"


def test_vm_serial_marks_virtual_for_the_matching_host_only():
    caps = [{"file": "caps.xml", "prefix": "", "ip": "10.0.0.2", "hostname": "EP01", "console": False, "serial": "VM-abc"},
            {"file": "caps2.xml", "prefix": "", "ip": "10.0.0.3", "hostname": "EC01", "console": False, "serial": "HW-123"}]
    d = hv.discover({"nodes": [CONSOLE, EP, EC]}, {}, {"capabilities": caps}, "1")
    assert host(d, "EP01")["platform"] == "Virtual Machine" and host(d, "EP01")["hypervisor"] == "Unable to Determine"
    assert host(d, "Console01")["platform"] == "Unable to Determine" and host(d, "EC01")["platform"] == "Unable to Determine"


def test_a_vm_serial_never_overrides_smbios_physical_evidence(tmp_path):
    ev = collect_env_evidence(_index(tmp_path, {"system_info/dmidecode.txt": DMI_DELL}))
    d = hv.discover({"nodes": [CONSOLE]}, ev, {"capabilities": [{"file": "c.xml", "prefix": "", "ip": "10.0.0.1", "console": True, "serial": "VM-1"}]}, "1")
    h = host(d, "Console01")
    assert h["platform"] == "Physical Appliance" and "weaker" in h["note"] and not h["conflicts"]


def test_no_duplicate_hosts_and_unowned_files_are_listed_not_assigned(tmp_path):
    files = {"logs_ghost99_20260101_aa/system_info/dmidecode.txt": DMI_VMWARE, "logs_EP01_20260101_bb/system_info/dmidecode.txt": DMI_HYPERV}
    d = find(tmp_path, files, [CONSOLE, EP])
    assert [h["hostname"] for h in d["hosts"]] == ["Console01", "EP01"]
    assert host(d, "Console01")["hypervisor"] == "Unable to Determine" and host(d, "EP01")["hypervisor"] == "Microsoft Hyper-V"
    assert d["unassigned"] and "ghost99" in d["unassigned"][0]


def test_ip_named_trees_resolve_to_the_right_host(tmp_path):
    d = find(tmp_path, {"logs_10.0.0.2_20260101_aa/system_info/dmidecode.txt": DMI_VMWARE}, [CONSOLE, EP])
    assert host(d, "EP01")["hypervisor"] == "VMware" and host(d, "Console01")["hypervisor"] == "Unable to Determine"


# ---- summary / Overview fields ----------------------------------------------------------------------
def test_summary_for_single_environment_and_for_partial_evidence(tmp_path):
    d = find(tmp_path, {"system_info/dmidecode.txt": DMI_VMWARE, "logs_EP01_20260101_aa/system_info/dmidecode.txt": DMI_VMWARE}, [CONSOLE, EP])
    assert d["summary"]["hypervisor"] == "VMware" and d["summary"]["validation"] == "Confirmed"
    partial = find(tmp_path / "p", {"system_info/dmidecode.txt": DMI_VMWARE}, [CONSOLE, EP])
    assert partial["summary"]["hypervisor"] == "VMware (1 of 2 hosts)"                                 # never claims the unmeasured host
    plat, hyp = val.virtualization_fields(partial)
    assert plat["display"] == "Virtual Machine (1 of 2 hosts)" and hyp["display"] == "VMware (1 of 2 hosts)"


def test_overview_fields_for_physical_unknown_and_mixed(tmp_path):
    plat, hyp = val.virtualization_fields(find(tmp_path, {"system_info/dmidecode.txt": DMI_DELL}))
    assert (plat["display"], hyp["display"]) == ("Physical Appliance", "Not Applicable") and hyp["status"] == "validated"
    plat, hyp = val.virtualization_fields(find(tmp_path / "u", {"x.log": "-"}))
    assert plat["status"] != "validated" and hyp["display"] == "Not Available" and hyp["status"] != "validated"
    mixed = find(tmp_path / "m", {"system_info/dmidecode.txt": DMI_VMWARE, "logs_EP01_20260101_aa/system_info/dmidecode.txt": DMI_HYPERV}, [CONSOLE, EP])
    plat, hyp = val.virtualization_fields(mixed)
    assert hyp["display"] == "Mixed Environment" and plat["display"] == "Virtual Machine"


def test_inferred_validation_is_labelled_not_given_a_percentage(tmp_path):
    d = find(tmp_path, {"var/log/setup-1/check-hardware.log": "0200: 15ad:07b0 Ethernet controller: VMware VMXNET3 Ethernet Controller\n"})
    h = host(d, "Console01")
    assert h["hypervisor"] == "VMware" and h["validation"] == "Inferred"


# ---- Infrastructure sizing uses each host's own platform ---------------------------------------------
def _node(host_, role, cpu, ram, virt):
    return {"hostname": host_, "ip": "10.0.0.1", "role": role, "version": "7.6.0.0", "cpu_cores": cpu, "memory_bytes": ram * 10**9, "disk_bytes": 300 * 10**9,
            "appliance_type": None, "eps": None, "fpm": None, "perf_key": None, "virtualization": virt}


def test_sizing_applies_each_hosts_own_platform_and_never_blames_the_hypervisor():
    nodes = [_node("c", "Console", 4, 16, {"platform": "Virtual Machine", "hypervisor": "VMware"}),
             _node("ep", "EP", 4, 16, {"platform": "Physical Appliance", "hypervisor": "Not Applicable"}),
             _node("ec", "EC", 4, 16, None)]
    z = sizing.analyse_sizing({"nodes": nodes, "version": {"value": "7.6.0.0"}}, {}, {}, {})
    by = {h["hostname"]: h for h in z["hosts"]}
    assert by["c"]["platform_label"] == "Virtual" and by["c"]["hypervisor"] == "VMware"
    assert by["ep"]["platform_label"] == "Physical" and by["ep"]["hypervisor"] == "Not Applicable"
    assert by["ec"]["platform_label"] == "Unknown" and by["ec"]["hypervisor"] == "Unable to Determine"
    text = " ".join(" ".join(f["recommendation"]) + f["impact"] + f["observation"] for h in z["hosts"] for f in h["findings"]).lower()
    assert "vcpu" in text and "ready time" not in text and "ballooning" not in text.replace("no ballooning", "")
    assert "caused by the hypervisor" not in text and "contention" not in text


def test_sizing_report_rows_show_platform_next_to_installed_resources():
    nodes = [_node("c", "Console", 24, 64, {"platform": "Virtual Machine", "hypervisor": "VMware"})]
    z = sizing.analyse_sizing({"nodes": nodes, "version": {"value": "7.6.0.0"}}, {}, {}, {})
    assert sizing_report.PLATFORM_HEADER[:4] == ["Host", "Role", "Platform", "Hypervisor"]
    assert sizing_report.platform_rows(z)[0][0:1] + sizing_report.platform_rows(z)[0][2:] == ["c", "Virtual Machine", "VMware", "Not Available in Bundle", "Not Available in Bundle", "24 vCPU", "64 GB"]
    assert "Hypervisor: VMware" in sizing_report.platform_line(z)
    two = sizing.analyse_sizing({"nodes": nodes + [_node("ep", "EP", 8, 32, None)], "version": {"value": "7.6.0.0"}}, {}, {}, {})
    assert "1 of 2 hosts determined" in sizing_report.platform_line(two) and "Unable to Determine and" not in sizing_report.platform_line(two)
    assert sizing_report.MATRIX_HEADER == ["Host", "Role", "CPU", "IBM CPU", "RAM (GB)", "IBM RAM", "Storage", "Status"]     # IBM comparison unchanged


# ---- reports ----------------------------------------------------------------------------------------
def _model_with(d, nodes):
    fields = {k: v for k, v in zip(("platform", "hypervisor"), val.virtualization_fields(d))}
    m = _model({})
    m["environment"] = {**val.environment_view({**fields}), "validation": {"fields": fields, "virtualization": d, "audit": []}}
    m["topology"] = {"nodes": [{**n, "virtualization": hv.node_view(h)} for n, h in zip(nodes, d["hosts"])], "edges": [], "role_counts": {"Console": 1}}
    m["config"]["sections"] = ["cover", "environment"]
    return m


@pytest.fixture(scope="module")
def mixed_model(tmp_path_factory):
    files = {"system_info/dmidecode.txt": DMI_VMWARE, "logs_EP01_20260101_aa/system_info/systemd-detect-virt.txt": "kvm\n",
             "logs_EC01_20260101_bb/system_info/dmidecode.txt": DMI_DELL}
    nodes = [CONSOLE, EP, EC]
    ev = collect_env_evidence(_index(tmp_path_factory.mktemp("mixed"), files))
    return _model_with(hv.discover({"nodes": nodes}, ev, {}, "1"), nodes)


def test_environment_rows_have_hypervisor_right_after_platform(mixed_model):
    rows = deploy_lic.env_rows(mixed_model)
    keys = [r[0] for r in rows]
    assert keys[keys.index("Platform") + 1] == "Hypervisor" and dict(rows)["Hypervisor"] == "Mixed Environment"
    assert dict(deploy_lic.env_rows({"environment": {"version": "7.6.0.0"}}))["Hypervisor"] in ("Unable To Validate", "Unable to Determine")   # legacy data, no validation block


def test_host_level_table_lists_each_host_and_its_evidence(mixed_model):
    rows = deploy_lic.virt_host_rows(mixed_model)
    assert [(r[0], r[2], r[3]) for r in rows] == [("Console01", "Virtual Machine", "VMware"), ("EP01", "Virtual Machine", "KVM"), ("EC01", "Physical Appliance", "Not Applicable")]
    assert "dmidecode" in rows[0][6] and "systemd-detect-virt = kvm" in rows[1][6]


def test_host_table_gets_platform_and_hypervisor_columns(mixed_model):
    hdr, rows = deploy_lic.host_table(mixed_model["topology"])
    assert "Platform" in hdr and "Hypervisor" in hdr
    got = {r[0]: r[hdr.index("Hypervisor")] for r in rows}
    assert got == {"Console01": "VMware", "EP01": "KVM", "EC01": "Not Applicable"}


def test_unavailable_hypervisor_has_an_explanatory_note_and_no_finding(tmp_path):
    d = find(tmp_path, {"x.log": "-"}, [CONSOLE, EP])
    m = _model_with(d, [CONSOLE, EP])
    assert "not a configuration finding" in deploy_lic.virt_note(m) or "No SMBIOS" in deploy_lic.virt_note(m)
    from app.analysis import findings as fnd
    assert not [f for f in fnd.build_findings({"environment": m["environment"]}) if "hypervisor" in (f.get("title") or "").lower()]


def _pdf_text(m):
    fitz = pytest.importorskip("pymupdf")
    return " ".join(" ".join(p.get_text().split()) for p in fitz.open(stream=pdf.build_pdf(m), filetype="pdf"))


def _docx_text(m):
    return " ".join(re.sub(r"<[^>]+>", " ", zipfile.ZipFile(io.BytesIO(docx_report.build_docx(m))).read("word/document.xml").decode()).replace("&amp;", "&").split())


def _pptx_text(m):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(m)))
    return " ".join(" ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode()).split()) for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))


def test_pdf_docx_pptx_all_show_the_hypervisor_and_host_breakdown(mixed_model):
    for text in (_pdf_text(mixed_model), _docx_text(mixed_model), _pptx_text(mixed_model)):
        assert "Hypervisor" in text and "Mixed Environment" in text
        for h in ("Console01", "EP01", "EC01"):
            assert h in text
        assert "VMware" in text and "KVM" in text and "Not Applicable" in text


def test_reports_say_not_available_without_inventing_a_vendor(tmp_path):
    m = _model_with(find(tmp_path, {"x.log": "-"}, [CONSOLE, EP]), [CONSOLE, EP])
    for text in (_pdf_text(m), _docx_text(m), _pptx_text(m)):
        assert "Not Available" in text and "Unable to Determine" not in text
        assert not re.search(r"Hypervisor\s+(VMware|KVM|Microsoft Hyper-V|Xen)", text)


# ---- assistant wording / API ------------------------------------------------------------------------
def test_assistant_keeps_install_type_platform_and_hypervisor_separate():
    from app.assistant import engine
    e = {"version": "7.6.0", "install_type": "Software Install", "platform": "Virtual Machine", "hypervisor": None}
    ctx = type("C", (), {"get": lambda self, k: e if k == "a_environment" else {}})()
    ans = engine._environment("environment", ctx)["answer"]
    assert "install type: Software Install" in ans and "platform: Virtual Machine" in ans and "hypervisor: Unable to Determine" in ans


def test_overview_api_exposes_hypervisor_and_per_host_records(client, admin_headers, completed_assessment):
    env = client.get(f"/api/assessments/{completed_assessment}/overview", headers=admin_headers).json()["environment"]
    assert "hypervisor" in env["validation"]["fields"] and "hypervisor" in env
    vz = env["validation"]["virtualization"]
    assert vz["hosts"] and {"platform", "hypervisor", "validation", "evidence"} <= set(vz["hosts"][0])
    assert len({h["host_id"] for h in vz["hosts"]}) == len(vz["hosts"])                          # no duplicate hosts
    hosts = client.get(f"/api/assessments/{completed_assessment}/hosts", headers=admin_headers).json()
    items = (hosts.get("hosts") or {}).get("hosts") or []
    assert items and all("hypervisor" in h and "virtualization" in h for h in items)
