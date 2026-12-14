"""CPU virtualization technology (VT-x / AMD-V) and QRadar hardware class from log_qradar_info*.txt."""
from __future__ import annotations

import pytest

from app.analysis import hwinfo
from app.analysis import hypervisor as hv
from app.analysis import validation as val
from app.ingestion.classify import classify
from app.pipeline.collect import collect_env_evidence
from app.reports import deploy_lic, sizing_report
from tests.test_a_hypervisor import APP, CONSOLE, EC, EP, N, _docx_text, _model_with, _pdf_text, _pptx_text, host
from tests.test_a_overview_validation import _index

DASH = "-" * 86


def sec(title: str, body: str) -> str:
    return f"{DASH}\n{title}\n{DASH}\n{body}\n\n"


def lscpu(virt: str | None = "VT-x", cpus=48, sockets=2, cores=12, threads=2, hypervisor: str | None = None) -> str:
    rows = ["Architecture:        x86_64", f"CPU(s):              {cpus}", f"Thread(s) per core:  {threads}", f"Core(s) per socket:  {cores}", f"Socket(s):           {sockets}",
            "Vendor ID:           GenuineIntel", "Model name:          Intel(R) Xeon(R) Gold 6248"]
    if virt is not None:
        rows.append(f"Virtualization:      {virt}")
    if hypervisor:
        rows += [f"Hypervisor vendor:   {hypervisor}", "Virtualization type: full"]
    rows.append("Flags:               fpu vme vmx" + (" hypervisor" if hypervisor else ""))
    return "\n".join(rows)


def info(virt: str | None = "VT-x", hw: str | None = "xx29", eol: str = "\n", **kw) -> str:
    t = sec("SYSTEM INFO", "Virtualization: not here") + sec("LSCPU", lscpu(virt, **kw)) + (sec("HARDWARE CLASS", hw) if hw is not None else "") + sec("LVDISPLAY - Logical Volume Information", "xx99")
    return t.replace("\n", eol)


def ev(tmp_path, files):
    return collect_env_evidence(_index(tmp_path, files))


def full(tmp_path, files, nodes=None):
    e = ev(tmp_path, files)
    return hwinfo.attach(hv.discover({"nodes": nodes or [CONSOLE]}, e, {}, "1"), e)


# ---- the 8 mandatory tests -----------------------------------------------------------------------
def test_1_vtx_is_extracted_from_the_lscpu_section(tmp_path):
    h = host(full(tmp_path, {"log_qradar_info.20261211.txt": info("VT-x")}), "Console01")
    assert h["virtualization_technology"] == "VT-x"
    assert h["hw_sources"]["virtualization_technology"] == {"source": "log_qradar_info.20261211.txt", "section": "LSCPU", "record": "Virtualization: VT-x"}
    assert host(full(tmp_path / "a", {"log_qradar_info.1.txt": info("AMD-V")}), "Console01")["virtualization_technology"] == "AMD-V"
    assert host(full(tmp_path / "s", {"log_qradar_info.1.txt": info("SVM")}), "Console01")["virtualization_technology"] == "SVM"


def test_2_hardware_class_is_kept_verbatim(tmp_path):
    h = host(full(tmp_path, {"log_qradar_info.20261211.txt": info(hw="xx29")}), "Console01")
    assert h["hardware_class"] == "xx29" and h["hw_sources"]["hardware_class"]["section"] == "HARDWARE CLASS"
    assert host(full(tmp_path / "b", {"log_qradar_info.1.txt": info(hw="xx24")}), "Console01")["hardware_class"] == "xx24"      # never mapped to a model


def test_3_missing_virtualization_reads_not_available_in_bundle(tmp_path):
    d = full(tmp_path, {"log_qradar_info.1.txt": info(virt=None, hw=None)})
    h = host(d, "Console01")
    assert h["virtualization_technology"] is None and h["hardware_class"] is None
    vt, hc = val.hardware_fields(d)
    assert vt["display"] == "Not Available in Bundle" and hc["display"] == "Not Available in Bundle"
    assert "disabled" not in vt["display"].lower() and vt["status"] != "validated"
    nothing = full(tmp_path / "n", {"x.log": "-"})
    assert val.hardware_fields(nothing)[0]["display"] == "Not Available in Bundle"


def test_4_each_host_gets_its_own_values(tmp_path):
    files = {"log_qradar_info.1.txt": info("VT-x", "xx29"),
             "logs_EP01_20261211_aa/log_qradar_info.1.txt": info("AMD-V", "xx24"),
             "logs_AppHost01_20261211_bb/nested/log_qradar_info.1.txt": info(virt=None, hw="xx15")}
    d = full(tmp_path, files, [CONSOLE, EP, APP])
    got = {h["hostname"]: (h["virtualization_technology"], h["hardware_class"]) for h in d["hosts"]}
    assert got == {"Console01": ("VT-x", "xx29"), "EP01": ("AMD-V", "xx24"), "AppHost01": (None, "xx15")}
    assert len(d["hosts"]) == 3
    vt, hc = val.hardware_fields(d)
    assert vt["display"].startswith("Mixed (AMD-V, VT-x)") and "(2 of 3 hosts)" in vt["display"] and hc["display"].startswith("Mixed (xx15, xx24, xx29)")
    one = full(tmp_path / "o", {"log_qradar_info.1.txt": info("VT-x", "xx29")}, [CONSOLE, EP])           # a host without the file never borrows the Console's values
    assert host(one, "EP01")["virtualization_technology"] is None and host(one, "EP01")["hardware_class"] is None


def test_5_physical_server_with_vtx_is_not_a_vm(tmp_path):
    dmi = "System Information\n\tManufacturer: Dell Inc.\n\tProduct Name: PowerEdge R640\n"
    h = host(full(tmp_path, {"log_qradar_info.1.txt": info("VT-x"), "system_info/dmidecode.txt": dmi}), "Console01")
    assert h["platform"] == "Physical Appliance" and h["hypervisor"] == "Not Applicable" and h["virtualization_technology"] == "VT-x"
    only = host(full(tmp_path / "o", {"log_qradar_info.1.txt": info("VT-x")}), "Console01")
    assert only["platform"] != "Virtual Machine"                                                          # VT-x alone proves nothing about being a VM


def test_6_hypervisor_stays_unknown_with_vtx_only(tmp_path):
    h = host(full(tmp_path, {"log_qradar_info.1.txt": info("VT-x")}), "Console01")
    assert h["hypervisor"] == "Unable to Determine" and h["platform"] == "Unable to Determine"
    for bad in ("VT-x", "AMD-V", "SVM"):
        assert h["hypervisor"] != bad and h["platform"] != bad


def test_6b_an_lscpu_hypervisor_line_is_real_evidence(tmp_path):
    h = host(full(tmp_path, {"log_qradar_info.1.txt": info("AMD-V", hypervisor="KVM")}), "Console01")
    assert (h["platform"], h["hypervisor"], h["validation"]) == ("Virtual Machine", "KVM", "Confirmed")
    assert h["virtualization_technology"] == "AMD-V"                                                       # still its own field


# ---- parser robustness ----------------------------------------------------------------------------
@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_crlf_and_lf(eol):
    p = hwinfo.parse_qradar_info(info("VT-x", "xx29", eol=eol))
    assert p["virtualization_technology"] == "VT-x" and p["hardware_class"] == "xx29"


def test_heading_dash_count_case_and_whitespace_vary():
    t = "-----\nlscpu  \n-----\nVirtualization :   svm  \n\n----------------------------------\n  Hardware Class\n------\n\n  xx31  \n------\nNEXT\n------\n"
    p = hwinfo.parse_qradar_info(t)
    assert p["virtualization_technology"] == "svm" and p["hardware_class"] == "xx31"


def test_only_the_lscpu_section_is_read_and_it_stops_at_the_next_heading():
    t = sec("SYSTEM INFO", "Virtualization: WRONG") + sec("LSCPU", "CPU(s): 4") + sec("OTHER", "Virtualization: ALSO WRONG\nxx00")
    p = hwinfo.parse_qradar_info(t)
    assert "virtualization_technology" not in p and p["cpu"]["cpus"] == 4 and "hardware_class" not in p


def test_first_valid_hardware_class_wins_and_malformed_values_are_ignored():
    assert hwinfo.parse_qradar_info(sec("HARDWARE CLASS", "\n\nxx29\nxx30"))["hardware_class"] == "xx29"
    assert hwinfo.parse_qradar_info(sec("HARDWARE CLASS", "!!! ???")) == {}
    bad = hwinfo.parse_qradar_info(sec("LSCPU", "Virtualization: <<<>>>\nCPU(s): 2"))
    assert "virtualization_technology" not in bad and bad["cpu"]["cpus"] == 2


def test_missing_sections_and_garbage_return_nothing():
    assert hwinfo.parse_qradar_info("") == {} and hwinfo.parse_qradar_info("random text\nVirtualization: VT-x") == {}


def test_repeated_files_use_the_latest_dated_file(tmp_path):
    files = {"log_qradar_info.20261201.txt": info("VT-x", "xx24"), "log_qradar_info.20261211.txt": info("AMD-V", "xx29")}
    h = host(full(tmp_path, files), "Console01")
    assert (h["virtualization_technology"], h["hardware_class"]) == ("AMD-V", "xx29") and len(full(tmp_path / "r", files)["hosts"]) == 1


def test_cpu_topology_keeps_logical_cpus_sockets_cores_and_threads_apart(tmp_path):
    t = host(full(tmp_path, {"log_qradar_info.1.txt": info(cpus=48, sockets=2, cores=12, threads=2)}), "Console01")["cpu_topology"]
    assert (t["cpus"], t["sockets"], t["cores_per_socket"], t["threads_per_core"]) == (48, 2, 12, 2)


def test_classifier_extracts_the_file_at_any_depth():
    for p in ("log_qradar_info.20261211.txt", "logs_x_2026_ab/log_qradar_info.20261201.txt", "a/b/c/log_qradar_info.txt"):
        assert classify(p) == "system"


def test_no_findings_come_from_these_fields(tmp_path):
    from app.analysis import findings as fnd
    d = full(tmp_path, {"log_qradar_info.1.txt": info("VT-x")})
    fields = dict(zip(("virtualization_technology", "hardware_class"), val.hardware_fields(d)))
    assert not [f for f in fnd.build_findings({"environment": {"validation": {"fields": fields}, **val.environment_view(fields)}})
                if any(w in (f.get("title") or "").lower() for w in ("virtualization", "vt-x", "hardware"))]


# ---- reports (test 8) -----------------------------------------------------------------------------
@pytest.fixture(scope="module")
def hw_model(tmp_path_factory):
    files = {"log_qradar_info.1.txt": info("VT-x", "xx29"), "logs_EP01_20261211_aa/log_qradar_info.1.txt": info("AMD-V", "xx24")}
    nodes = [CONSOLE, EP]
    d = full(tmp_path_factory.mktemp("hw"), files, nodes)
    m = _model_with(d, nodes)
    f = dict(zip(("virtualization_technology", "hardware_class"), val.hardware_fields(d)))
    m["environment"]["validation"]["fields"].update(f)
    m["environment"].update(val.environment_view(f) | {"version": "7.6.0.0"})
    m["environment"]["validation"]["fields"].update({k: v for k, v in f.items()})
    m["topology"]["nodes"] = [{**n, "virtualization": hv.node_view(h)} for n, h in zip(nodes, d["hosts"])]
    return m


def test_env_rows_show_virtualization_and_hardware_type_apart_from_hypervisor(hw_model):
    rows = dict(deploy_lic.env_rows(hw_model))
    assert rows["Virtualization technology"].startswith("Mixed (AMD-V, VT-x)") and rows["Hardware type"].startswith("Mixed (xx24, xx29)")
    assert rows["Hypervisor"] == "Unable to Determine"
    assert [r[0] for r in deploy_lic.env_rows(hw_model)].index("Virtualization technology") == [r[0] for r in deploy_lic.env_rows(hw_model)].index("Hypervisor") + 1


def test_virt_host_rows_carry_each_hosts_own_values(hw_model):
    assert deploy_lic.VIRT_HEADER[4:6] == ["Virtualization", "Hardware Type"]
    assert [(r[0], r[4], r[5]) for r in deploy_lic.virt_host_rows(hw_model)] == [("Console01", "VT-x", "xx29"), ("EP01", "AMD-V", "xx24")]


def test_pdf_docx_pptx_contain_the_new_fields(hw_model):
    for text in (_pdf_text(hw_model), _docx_text(hw_model), _pptx_text(hw_model)):
        assert "Virtualization" in text and "Hardware" in text
        assert "VT-x" in text and "AMD-V" in text and "xx29" in text and "xx24" in text


def test_sizing_rows_show_per_host_values():
    from app.analysis import sizing
    nodes = [{"hostname": "c", "ip": "10.0.0.1", "role": "Console", "version": "7.6.0.0", "cpu_cores": 24, "memory_bytes": 64 * 10**9, "disk_bytes": 300 * 10**9, "appliance_type": None,
              "eps": None, "fpm": None, "perf_key": None, "virtualization": {"platform": "Physical Appliance", "hypervisor": "Not Applicable", "virtualization_technology": "VT-x", "hardware_class": "xx29"}}]
    z = sizing.analyse_sizing({"nodes": nodes, "version": {"value": "7.6.0.0"}}, {}, {}, {})
    assert z["hosts"][0]["virtualization_technology"] == "VT-x" and z["hosts"][0]["hardware_class"] == "xx29"
    assert sizing_report.platform_rows(z)[0][4:6] == ["VT-x", "xx29"] and "c: VT-x, xx29" in sizing_report.hardware_line(z)
