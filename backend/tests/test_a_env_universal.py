"""The environment extraction is generic: nothing is keyed to a file name, customer, host name, appliance model, install type, CPU architecture or virtualization value.
Every scenario builds its own sanitized ``log_qradar_info`` files, so the values asserted here are the ones written into the fixture."""
from __future__ import annotations

import io
import tarfile

import pytest

from app.analysis import hwinfo
from app.analysis import validation as val
from tests.test_a_hwinfo import sec
from tests.test_a_env_extraction import CONSOLE, EP, APP, _ov, disc, ev, host, qinfo


def info(*, model="3148", install="appliance", arch="x86_64", virt="VT-x", **kw) -> str:
    """``qinfo`` with the LSCPU Architecture / Virtualization lines replaced by the given values."""
    text = qinfo(install, appliance=model, **kw).replace("Architecture: x86_64", f"Architecture: {arch}")
    return text.replace("Virtualization: VT-x\n", f"Virtualization: {virt}\n") if virt else text.replace("Virtualization: VT-x\n", "")


# ------------------------------------------------------------------------------------------------ Console-only get_logs: the actual values, whatever they are
@pytest.mark.parametrize("model,install,arch,virt,label", [
    ("3148", "appliance", "x86_64", "VT-x", "Appliance"),
    ("1699", "appliance", "aarch64", "AMD-V", "Appliance"),
    ("3199", "software", "ppc64le", "SVM", "Software Install"),
    ("4000", "appliance", "s390x", "VT-x / EPT", "Appliance"),
    ("9999", "cloud", "riscv64", "full", "Cloud"),
])
def test_console_only_shows_the_values_the_file_states(tmp_path, model, install, arch, virt, label):
    F = _ov(ev(tmp_path, {"log_qradar_info.20261217.txt": info(model=model, install=install, arch=arch, virt=virt)}))["fields"]
    assert F["install_type"]["display"] == label and F["install_type"]["detail"]["raw_value"] == install
    assert F["appliance_model"]["display"] == model and F["cpu_architecture"]["display"] == arch and F["virtualization_technology"]["display"] == virt
    for k in ("platform", "hypervisor"):                       # CPU architecture / VT / appliance install never name a platform or a hypervisor
        assert F[k]["value"] is None and F[k]["display"] == "Not Available", (k, F[k]["display"])


# ------------------------------------------------------------------------------------------------ Managed Host and consolidated get_logs
def test_managed_host_get_logs_belongs_to_that_host_only(tmp_path):
    files = {"logs_EP01-primary_20261217_ab12cd34/log_qradar_info.20261217.txt": info(model="3128", install="software", arch="aarch64", virt="AMD-V", console=False, ip="10.0.0.2", name="EP01")}
    d = disc(tmp_path, files, [CONSOLE, EP])
    h = host(d, "EP01")
    assert (h["appliance_model"], h["cpu_architecture"], h["virtualization_technology"], h["identity"]["install_type"]["value"]) == ("3128", "aarch64", "AMD-V", "software")
    c = host(d, "Console01")
    assert c["appliance_model"] is None and c["cpu_architecture"] is None and c["virtualization_technology"] is None and c["identity"] == {}
    F = _ov(ev(tmp_path, files))["fields"]                       # the Console's own install type is never taken from a managed host
    assert F["install_type"]["value"] is None and F["install_type"]["display"] == "Not Available"


def test_consolidated_get_logs_extracts_each_host_independently(tmp_path):
    files = {"log_qradar_info.20261217.txt": info(model="3148", arch="x86_64", virt="VT-x"),
             "logs_EP01-primary_20261217_aa11/log_qradar_info.20261217.txt": info(model="1699", install="software", arch="aarch64", virt="AMD-V", console=False, ip="10.0.0.2", name="EP01"),
             "logs_AppHost01_20261217_bb22/support/log_qradar_info.20261217.txt": info(model="4000", arch="ppc64le", virt=None, console=False, ip="10.0.0.4", name="AppHost01", caps=False)}
    d = disc(tmp_path, files, [CONSOLE, EP, APP])
    got = {h["hostname"]: (h["appliance_model"], h["cpu_architecture"], h["virtualization_technology"]) for h in d["hosts"]}
    assert got == {"Console01": ("3148", "x86_64", "VT-x"), "EP01": ("1699", "aarch64", "AMD-V"), "AppHost01": ("4000", "ppc64le", None)}
    assert {h["hostname"]: (h["identity"].get("install_type") or {}).get("value") for h in d["hosts"]} == {"Console01": "appliance", "EP01": "software", "AppHost01": "appliance"}
    s = d["hardware"]
    assert s["appliance_model"] == "Mixed (1699, 3148, 4000)" and s["cpu_architecture"] == "Mixed (aarch64, ppc64le, x86_64)" and s["virtualization_technology"] == "Mixed (AMD-V, VT-x) (2 of 3 hosts)"


def test_a_managed_host_package_is_matched_by_its_own_long_host_name_when_its_ip_differs(tmp_path):
    """Regression: a package whose only identity is the SYSTEM INFO uname line (fully qualified, longer than a MYVER token, HA suffix, an IP other than the
    deployment's) and that sits at the bundle root must still reach its own host - and never the Console."""
    long_name = "EP01-primary.a.very.long.corporate.domain.name.example.internal"
    assert len(long_name) > 40
    files = {"log_qradar_info.20200514.txt": info(model="1628", install=None, arch="x86_64", virt="VT-x", console=False, ip="10.99.99.99", name="EP01", uname_host=long_name, caps=False)}
    d = disc(tmp_path, files, [CONSOLE, EP])
    h = host(d, "EP01")
    assert (h["appliance_model"], h["cpu_architecture"], h["virtualization_technology"]) == ("1628", "x86_64", "VT-x")
    assert host(d, "Console01")["appliance_model"] is None and host(d, "Console01")["cpu_architecture"] is None
    assert "install_type" not in h["identity"]                     # no 'Install type' line in an older package: not invented
    assert hwinfo.parse_qradar_info(files["log_qradar_info.20200514.txt"])["identity"]["system_hostname"]["value"] == long_name


def test_a_missing_value_in_another_file_never_overwrites_a_valid_one(tmp_path):
    newer_without_sections = sec("SYSTEM INFO", "Linux Console01-primary.corp.local 4.18.0-553.el8_10.x86_64 #1 SMP x86_64 GNU/Linux")      # collected later, carries none of the values
    files = {"log_qradar_info.20261201.txt": info(model="3199", arch="aarch64", virt="AMD-V"), "log_qradar_info.20261217.txt": newer_without_sections}
    h = host(disc(tmp_path, files), "Console01")
    assert (h["appliance_model"], h["cpu_architecture"], h["virtualization_technology"]) == ("3199", "aarch64", "AMD-V")
    assert h["hw_sources"]["cpu_architecture"]["source"] == "log_qradar_info.20261201.txt"
    older_without = {"log_qradar_info.20261101.txt": newer_without_sections, "log_qradar_info.20261217.txt": info(model="3199", arch="aarch64", virt="AMD-V")}
    assert host(disc(tmp_path / "b", older_without), "Console01")["cpu_architecture"] == "aarch64"


def test_two_files_of_one_host_use_the_latest_collection_for_each_field(tmp_path):
    files = {"log_qradar_info.20261101.txt": info(model="3148", arch="x86_64", virt="VT-x"), "log_qradar_info.20261217.txt": info(model="3199", arch="aarch64", virt="AMD-V")}
    h = host(disc(tmp_path, files), "Console01")
    assert (h["appliance_model"], h["cpu_architecture"], h["virtualization_technology"]) == ("3199", "aarch64", "AMD-V")
    assert [c["value"] for c in h["identity_conflicts"].get("appliance_type", [])] == ["3199", "3148"]         # the disagreement is kept, not dropped


# ------------------------------------------------------------------------------------------------ missing sections
def test_missing_sections_give_an_unavailable_status_for_exactly_those_values(tmp_path):
    no_lscpu = qinfo("appliance").replace("Architecture: x86_64", "Note: none").replace("Virtualization: VT-x", "Note: none")
    F = _ov(ev(tmp_path, {"log_qradar_info.1.txt": no_lscpu}))["fields"]
    assert F["install_type"]["display"] == "Appliance" and F["appliance_model"]["display"] == "3148"
    assert F["cpu_architecture"]["display"] == "Not Available" and F["cpu_architecture"]["status"] != "validated"
    assert F["virtualization_technology"]["display"] == "Not Available"
    no_myver = qinfo("appliance").replace("Install type is 'appliance'", "x").replace("Appliance is '3148'", "x").replace("Appliance Type: 3148", "x")
    F = _ov(ev(tmp_path / "m", {"log_qradar_info.1.txt": no_myver}))["fields"]
    assert F["install_type"]["display"] == "Not Available" and F["appliance_model"]["display"] == "Not Available"
    assert F["cpu_architecture"]["display"] == "x86_64" and F["virtualization_technology"]["display"] == "VT-x"
    F = _ov(ev(tmp_path / "n", {"log_qradar_info.1.txt": "no sections here\n"}))["fields"]
    assert all(F[k]["display"] == "Not Available" for k in ("install_type", "appliance_model", "cpu_architecture", "virtualization_technology", "platform", "hypervisor"))


def test_every_value_is_read_from_the_file_not_from_the_code():
    """The parser has no table of known models, architectures or virtualization names: anything well-formed is returned as written."""
    for arch, virt in (("armv7l", "none"), ("loongarch64", "VT-x"), ("x86_64", "AMD-V")):
        p = hwinfo.parse_qradar_info(info(arch=arch, virt=virt))
        assert p["cpu_architecture"] == arch and p["virtualization_technology"] == virt


# ------------------------------------------------------------------------------------------------ a future upload (nested archive) and reprocessing, end to end
def _consolidated(src, members: dict[str, bytes], nested: dict[str, dict[str, bytes]]) -> io.BytesIO:
    out = io.BytesIO()
    with tarfile.open(src, "r:gz") as r, tarfile.open(fileobj=out, mode="w:gz") as w:
        for m in r.getmembers():
            w.addfile(m, r.extractfile(m) if m.isfile() else None)
        for name, raw in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(raw)
            w.addfile(ti, io.BytesIO(raw))
        for name, inner in nested.items():
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                for n, raw in inner.items():
                    ti = tarfile.TarInfo(n)
                    ti.size = len(raw)
                    t.addfile(ti, io.BytesIO(raw))
            ti = tarfile.TarInfo(name)
            ti.size = buf.getbuffer().nbytes
            buf.seek(0)
            w.addfile(ti, buf)
    out.seek(0)
    return out


def test_a_future_upload_with_nested_archives_is_extracted_without_manual_changes(client, admin_headers, sample_bundle):
    from app.pipeline import dispatch

    nested = {"support/get_logs_console.tgz": {"logs_qr-console01-primary_20261217_cc33/log_qradar_info.20261217.txt":
                                               info(model="1699", install="software", arch="aarch64", virt="AMD-V", ip="10.10.1.10", name="qr-console01").encode()},
              "support/get_logs_ep.tgz": {"logs_qr-ep01_20261217_dd44/log_qradar_info.20261217.txt":
                                          info(model="3128", install="appliance", arch="ppc64le", virt="VT-x", console=False, ip="10.10.1.21", name="qr-ep01").encode()}}
    up = client.post("/api/uploads/direct", files={"file": ("future.tar.gz", _consolidated(sample_bundle, {}, nested), "application/gzip")}, headers=admin_headers)
    aid = client.post("/api/assessments", json={"upload_id": up.json()["upload_id"], "customer_name": "Future upload"}, headers=admin_headers).json()["id"]
    dispatch.wait_idle(180)
    env = client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()["environment"]
    F = env["validation"]["fields"]
    assert F["install_type"]["display"] == "Software Install" and F["install_type"]["record"] == "Install type is 'software'"      # the Console's own file, not the managed host's
    assert F["appliance_model"]["display"].startswith("Mixed (1699, 3128)") and F["cpu_architecture"]["display"].startswith("Mixed (aarch64, ppc64le)")
    assert F["virtualization_technology"]["display"].startswith("Mixed (AMD-V, VT-x)")
    per = {h["hostname"]: (h["appliance_model"], h["cpu_architecture"], h["virtualization_technology"]) for h in env["validation"]["virtualization"]["hosts"]}
    assert per["qr-console01"] == ("1699", "aarch64", "AMD-V") and per["qr-ep01"] == ("3128", "ppc64le", "VT-x")
    assert F["platform"]["status"] != "validated" or "aarch64" not in str(F["platform"]["display"]) and "VT-x" not in str(F["platform"]["display"])
    assert env["validation"]["rev"] == val.ENV_REV
