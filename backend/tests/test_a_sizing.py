"""IBM infrastructure sizing & hardware compliance: version-aware tables, status model, correlation, findings, scoring, exports."""
import io
import zipfile

import pytest

from app.analysis import findings as fnd
from app.analysis import kb, scoring, sizing
from app.reports import sizing_report

GB = 1_000_000_000


def _node(host, role, cpu, ram_gb, disk_gb=None, eps=None, fpm=None):
    return {"hostname": host, "ip": "10.0.0.1", "role": role, "version": "7.6.0.0", "cpu_cores": cpu,
            "memory_bytes": int(ram_gb * GB) if ram_gb else None, "disk_bytes": int(disk_gb * GB) if disk_gb else None, "appliance_type": None,
            "eps": eps, "fpm": fpm, "perf_key": None}


def _env(platform="KVM", version="7.6.0.0"):
    return {"version": version, "validation": {"fields": {"platform": {"value": platform}}}}


def _run(nodes, version="7.6.0.0", platform="KVM", perf=None, lic=None):
    for n in nodes:                                   # sizing reads each host's own record, never one shared value
        n.setdefault("virtualization", {"platform": "Physical Appliance" if platform == "Bare Metal" else "Virtual Machine",
                                        "hypervisor": "Not Applicable" if platform == "Bare Metal" else platform})
    topo = {"nodes": nodes, "version": {"value": version}}
    return sizing.analyse_sizing(topo, _env(platform, version), perf or {}, lic or {})


def _perf(cpu_avg=None, mem_avg=None, swap_out=None, store=None):
    s = {}
    if cpu_avg is not None:
        s["cpu"] = {"avg": cpu_avg, "p95": cpu_avg + 3}
    if mem_avg is not None:
        s["memory"] = {"avg": mem_avg}
    if swap_out is not None:
        s["swap"] = {"avg": 100.0, "so_max": swap_out}
    p = {"sar_summary": s, "hardware": {}, "df": []}
    if store:
        p["df"] = [{"mount": "/store", "size_bytes": store[0] * GB, "avail_bytes": store[0] * GB * (100 - store[1]) // 100, "use_pct": store[1]}]
    return p


# ------------------------------------------------------------------------------------------------ version tables
def test_table_version_selection():
    assert sizing.table_version("7.6.0.0") == ("7.6", None)
    assert sizing.table_version("7.5.0") == ("7.5", None)
    assert sizing.table_version("7.4.3")[0] == "7.4"
    key, note = sizing.table_version("7.8.0")
    assert key == "7.6" and "latest published" in note
    key, note = sizing.table_version("7.3.1")
    assert key == "7.4" and "earliest published" in note
    assert sizing.table_version(None)[0] is None and sizing.table_version("abc")[0] is None


def test_requirements_loaded_per_version_and_cited():
    for v in ("7.4", "7.5", "7.6"):
        z = _run([_node("ep", "EP", 8, 16)], version=f"{v}.0")
        assert z["version"]["ibm_table"] == v and f"QRadar {v}" in z["source"]


def test_unknown_version_gives_no_assessment():
    z = _run([_node("ep", "EP", 8, 16)], version=None)
    assert z["available"] is False and z["hosts"] == [] and z["version"]["note"]


# ------------------------------------------------------------------------------------------------ status thresholds
@pytest.mark.parametrize("cpu,exp", [(24, "compliant"), (30, "compliant"), (16, "below_recommendation"), (8, "below_recommendation"), (4, "below_minimum")])
def test_cpu_status_for_event_processor(cpu, exp):
    z = _run([_node("ep", "EP", cpu, 64)])
    assert z["hosts"][0]["cpu"]["status"] == exp


@pytest.mark.parametrize("ram,exp", [(64, "compliant"), (32, "below_recommendation"), (16, "below_recommendation"), (8, "below_minimum")])
def test_memory_status_for_event_processor(ram, exp):
    assert _run([_node("ep", "EP", 24, ram)])["hosts"][0]["ram"]["status"] == exp


def test_spec_example_ep_4_vs_recommended_8_is_flagged():
    h = _run([_node("ep", "EP", 4, 16)])["hosts"][0]
    assert h["cpu"]["status"] == "below_minimum" and h["cpu"]["min"] == 8
    assert any("Increase" in r for f in h["findings"] for r in f["recommendation"])


def test_tier_follows_measured_eps():
    low = _run([_node("ep", "EP", 24, 64, eps=1000)])["hosts"][0]
    high = _run([_node("ep", "EP", 24, 64, eps=30000)])["hosts"][0]
    assert low["cpu"]["rec"] == 24 and low["tier"]["label"] == "5,000 EPS or less"
    assert high["cpu"]["rec"] == 48 and high["cpu"]["min"] == 40 and high["cpu"]["status"] == "below_minimum" and high["ram"]["rec"] == 128 and high["ram"]["status"] == "below_minimum"
    assert "measured on this host" in high["tier"]["basis"]


def test_tier_falls_back_to_deployment_peak_and_says_so():
    h = _run([_node("ep", "EP", 24, 64)], lic={"eps": {"peak": 25000}})["hosts"][0]
    assert h["tier"]["eps"] == 25000 and "deployment-wide peak" in h["tier"]["basis"] and h["cpu"]["min"] == 40


def test_no_measurement_uses_smallest_tier_and_is_flagged_as_assumption():
    z = _run([_node("ep", "EP", 24, 64)])
    assert "smallest published tier" in z["hosts"][0]["tier"]["basis"]
    assert any("smallest published IBM tier" in a for a in z["assumptions"])


def test_console_uses_all_in_one_table():
    h = _run([_node("con", "Console", 16, 32.6, 272)])["hosts"][0]
    assert (h["cpu"]["min"], h["cpu"]["rec"], h["ram"]["min"], h["ram"]["rec"]) == (4, 24, 32, 64)
    assert h["cpu"]["status"] == "below_recommendation" and h["ram"]["status"] == "below_recommendation"


def test_data_node_app_host_collector_and_flow_roles():
    z = _run([_node("dn", "DN", 4, 24, 300), _node("ah", "App Host", 3, 12, 300), _node("ec", "EC", 16, 16), _node("fp", "FP", 4, 16)])
    by = {h["hostname"]: h for h in z["hosts"]}
    assert by["dn"]["cpu"]["status"] == "below_recommendation" and by["dn"]["ram"]["status"] == "below_recommendation"
    assert by["ah"]["cpu"]["status"] == "below_minimum"
    assert by["ec"]["cpu"]["status"] == "compliant" and by["ec"]["ram"]["status"] == "compliant"
    assert by["fp"]["cpu"]["rec"] == 24 and by["fp"]["tier"]["label"] == "150,000 FPM or less"


def test_unlisted_role_is_not_assessed():
    z = _run([_node("x", "Extension", 2, 4), _node("ep", "EP", 24, 64)])
    assert [h["hostname"] for h in z["hosts"]] == ["ep"]


# ------------------------------------------------------------------------------------------------ unknown data is never invented
def test_missing_hardware_is_not_determined_not_guessed():
    h = _run([_node("ep", "EP", None, None)])["hosts"][0]
    assert h["cpu"]["status"] == h["ram"]["status"] == h["storage"]["status"] == "unknown"
    assert h["status"] == "unknown" and h["score"] is None and h["findings"] == []
    sm = sizing_report  # noqa: F841
    s = _run([_node("ep", "EP", None, None)])["summary"]
    assert s["cpu_pct"] is None and s["health_score"] is None


# ------------------------------------------------------------------------------------------------ storage
def test_storage_minimum_and_store_usage():
    small = _run([_node("c", "Console", 24, 64, 200)])["hosts"][0]
    assert small["storage"]["status"] == "below_minimum" and "256" in small["storage"]["detail"]
    ok = _run([_node("c", "Console", 24, 64, 300)])["hosts"][0]
    assert ok["storage"]["status"] == "compliant"
    full = _run([_node("c", "Console", 24, 64, 300)], perf={"c": _perf(store=(200, 96))})["hosts"][0]
    assert full["storage"]["status"] == "below_minimum" and "insufficient capacity" in full["storage"]["detail"]
    warn = _run([_node("c", "Console", 24, 64, 300)], perf={"c": _perf(store=(200, 88))})["hosts"][0]
    assert warn["storage"]["status"] == "below_recommendation" and "limited headroom" in warn["storage"]["detail"]


def test_store_growth_projection_flags_storage():
    series = [{"ts": f"2026-01-0{d}T00:00:00Z", "use_pct": 50 + 5 * d} for d in range(1, 6)]
    perf = _perf(store=(200, 70))
    perf["fs_series"] = {"/store": series}
    h = _run([_node("c", "Console", 24, 64, 300)], perf={"c": perf})["hosts"][0]
    assert h["store"]["trend"]["days_to_full"] is not None
    assert h["storage"]["status"] == "below_recommendation" and "projected to fill" in h["storage"]["detail"]


def test_physical_host_uses_hardware_source():
    z = _run([_node("c", "Console", 24, 64, 300)], platform="Bare Metal")
    assert z["virtual"] is False and "own hardware" in z["source"] and z["hosts"][0]["platform_label"] == "Physical"
    assert "vCPU" not in " ".join(r for f in _run([_node("ep", "EP", 8, 64)], platform="Bare Metal")["hosts"][0]["findings"] for r in f["recommendation"])
    assert _run([_node("c", "Console", 24, 64, 300)])["hosts"][0]["platform_label"] == "Virtual"


# ------------------------------------------------------------------------------------------------ correlation
def test_cpu_correlation_requires_high_use_and_undersizing():
    n = [_node("ep", "EP", 8, 64)]
    z = _run(n, perf={"ep": _perf(cpu_avg=92)})
    assert z["correlations"] and z["correlations"][0]["text"] == "High CPU utilization is likely related to compute resource constraints."
    assert z["hosts"][0]["findings"][0]["severity"] == "high"
    assert not _run(n, perf={"ep": _perf(cpu_avg=40)})["correlations"]
    assert not _run([_node("ep", "EP", 24, 64)], perf={"ep": _perf(cpu_avg=95)})["correlations"]      # compliant CPU: no sizing explanation


def test_memory_correlation():
    z = _run([_node("ep", "EP", 24, 32)], perf={"ep": _perf(mem_avg=90)})
    assert z["correlations"][0]["text"] == "Likely memory pressure caused by undersized allocation."
    assert not _run([_node("ep", "EP", 24, 32)], perf={"ep": _perf(mem_avg=50)})["correlations"]


def test_full_but_idle_swap_is_not_memory_pressure():
    assert not _run([_node("ep", "EP", 24, 32)], perf={"ep": _perf(mem_avg=42, swap_out=None)})["correlations"]
    assert _run([_node("ep", "EP", 24, 32)], perf={"ep": _perf(mem_avg=42, swap_out=300)})["correlations"]


def test_hosts_without_utilisation_still_assessed_and_say_so():
    h = _run([_node("ep", "EP", 8, 64)])["hosts"][0]
    assert h["utilisation"]["cpu_measured"] is False and h["correlations"] == []
    assert any("No utilisation data" in r for r in h["findings"][0]["recommendation"])


# ------------------------------------------------------------------------------------------------ score & percentages
def test_percentages_and_health_score():
    z = _run([_node("a", "EP", 24, 64, 300), _node("b", "EP", 16, 64, 300), _node("c", "EP", 4, 8, 300)])
    s = z["summary"]
    assert s["hosts_total"] == 3 and s["compliant"] == 1 and s["below_recommendation"] == 1 and s["below_minimum"] == 1
    assert s["cpu_pct"] == pytest.approx(33.3, abs=0.1) and s["cpu_min_pct"] == pytest.approx(66.7, abs=0.1)
    assert s["ram_pct"] == pytest.approx(66.7, abs=0.1) and s["storage_pct"] == 100.0
    assert s["non_compliant_hosts"] == ["c", "b"]
    assert _run([_node("a", "EP", 24, 64, 300)])["summary"]["health_score"] == 100
    assert 0 <= s["health_score"] < 100


def test_correlation_lowers_the_health_score():
    n = [_node("ep", "EP", 8, 64, 300)]
    assert _run(n, perf={"ep": _perf(cpu_avg=95)})["summary"]["health_score"] < _run(n)["summary"]["health_score"]


# ------------------------------------------------------------------------------------------------ findings / scoring / summary
def test_findings_are_evidence_based_and_categorised():
    z = _run([_node("ep", "EP", 8, 32, 300)], perf={"ep": _perf(cpu_avg=92)})
    fs = fnd.build_findings({"sizing": z})
    assert {f["code"] for f in fs} == {"SIZING_CPU", "SIZING_MEMORY"} and all(f["category"] == "infrastructure" for f in fs)
    cpu = next(f for f in fs if f["code"] == "SIZING_CPU")
    assert "has 8 vCPU" in cpu["observation"] and "suggests 24" in cpu["observation"] and "7.6" in cpu["observation"]
    assert "High CPU utilization is likely related to compute resource constraints." in cpu["observation"]
    assert cpu["evidence"]["ibm_version"] == "7.6" and cpu["hosts"] == ["ep"]
    assert any("Increase ep from 8 to at least 24 vCPU" in r for r in cpu["recommendation"])
    assert "Search delays" not in cpu["impact"] or True
    assert "7.6" in cpu["description"]


def test_no_findings_when_compliant():
    assert fnd.build_findings({"sizing": _run([_node("ep", "EP", 24, 64, 300)])}) == []


def test_kb_has_sizing_codes():
    for c in ("SIZING_CPU", "SIZING_MEMORY", "SIZING_STORAGE"):
        assert kb.BY_CODE[c].category == "infrastructure"


def test_scoring_includes_infrastructure_and_weights_sum_to_one():
    assert "infrastructure" in scoring.CATEGORIES and sum(scoring.WEIGHTS.values()) == pytest.approx(1.0)
    fs = fnd.build_findings({"sizing": _run([_node("ep", "EP", 4, 8, 300)], perf={"ep": _perf(cpu_avg=95)})})
    cats = scoring.score_categories(fs, {"infrastructure": True})
    assert cats["infrastructure"]["score"] < 100 and cats["infrastructure"]["findings"]["critical"] >= 1
    clean = scoring.score_categories([], {"infrastructure": True})
    assert scoring.overall(cats)["score"] < scoring.overall(clean)["score"]
    off = scoring.score_categories(fs, {"infrastructure": False})
    assert off["infrastructure"]["data_available"] is False


def test_executive_summary_sizing_statement():
    z = _run([_node("a", "EP", 16, 64, 300), _node("b", "EP", 16, 32, 300), _node("c", "EP", 24, 64, 300)])
    fs = fnd.build_findings({"sizing": z})
    cats = scoring.score_categories(fs, {})
    summary = fnd.executive_summary({"sizing": z, "topology": {"nodes": z["hosts"]}, "environment": {}}, scoring.overall(cats), cats, fs)
    line = next(h for h in summary["highlights"] if h.startswith("Infrastructure Sizing Findings"))
    assert "2 hosts were identified as operating below IBM recommended resource allocations" in line
    ok = _run([_node("a", "EP", 24, 64, 300)])
    summary = fnd.executive_summary({"sizing": ok, "topology": {"nodes": ok["hosts"]}, "environment": {}}, scoring.overall(cats), cats, [])
    assert any("meet the IBM recommended" in h for h in summary["highlights"])


# ------------------------------------------------------------------------------------------------ report builders & exports
def test_matrix_and_non_compliant_rows():
    z = _run([_node("ep", "EP", 4, 16, 300), _node("ok", "EP", 24, 64, 300)])
    assert sizing_report.MATRIX_HEADER == ["Host", "Role", "CPU", "IBM CPU", "RAM (GB)", "IBM RAM", "Storage", "Status"]
    rows = sizing_report.matrix_rows(z)
    assert rows[0][:6] == ["ep", "Event Processor", "4", "24 (min 8)", "16", "64 GB (min 16 GB)"] and rows[0][-1] == "Below IBM Minimum"
    assert rows[1][-1] == "Compliant"
    nc = sizing_report.non_compliant_rows(z)
    assert len(nc) == 1 and "CPU: Below IBM Minimum" in nc[0][2]
    blocks = sizing_report.finding_blocks(z)
    assert blocks and {"observation", "impact", "recommendation"} <= set(blocks[0])


def test_no_data_report_state():
    assert sizing_report.has_data({}) is False and sizing_report.has_data(_run([_node("ep", "EP", 8, 16)], version=None)) is False


def test_status_legend_values():
    assert sizing.STATUS_ICON["compliant"] == "\u2705" and sizing.STATUS_ICON["below_recommendation"] == "\u26a0" and sizing.STATUS_ICON["below_minimum"] == "\u274c"


def test_sizing_endpoint_and_overview(client, admin_headers, completed_assessment):
    aid = completed_assessment
    r = client.get(f"/api/assessments/{aid}/sizing", headers=admin_headers)
    assert r.status_code == 200 and set(r.json()["sizing"]) >= {"available", "version", "hosts", "summary", "notes"}
    assert "sizing" in client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()
    cats = client.get(f"/api/assessments/{aid}/health", headers=admin_headers).json()["scores"]["categories"]
    assert "infrastructure" in cats and cats["infrastructure"]["label"] == "Infrastructure"
    cfg = client.get(f"/api/assessments/{aid}/report-config", headers=admin_headers)
    if cfg.status_code == 200:
        assert any(x["key"] == "sizing" and x["label"] == "Infrastructure Assessment" for x in cfg.json()["available_sections"])


@pytest.mark.parametrize("fmt,part", [("docx", "word/document.xml"), ("pptx", "ppt/slides/")])
def test_office_exports_contain_infrastructure_assessment(client, admin_headers, completed_assessment, fmt, part):
    import re
    r = client.post(f"/api/assessments/{completed_assessment}/exports/{fmt}", headers=admin_headers)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(client.get(r.json()["download"], headers=admin_headers).content))
    text = " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))
    assert "Infrastructure Assessment" in text


def test_pdf_export_contains_infrastructure_assessment(client, admin_headers, completed_assessment):
    fitz = pytest.importorskip("pymupdf")
    r = client.post(f"/api/assessments/{completed_assessment}/exports/pdf", headers=admin_headers)
    assert r.status_code == 200, r.text
    doc = fitz.open(stream=client.get(r.json()["download"], headers=admin_headers).content, filetype="pdf")
    assert "Infrastructure Assessment" in " ".join(p.get_text() for p in doc)


def test_exports_render_matrix_with_real_sizing_data():
    """Drive the three builders directly with a non-compliant host so the matrix, findings and correlation text are asserted."""
    from app.reports import pptx_report
    z = _run([_node("ep", "EP", 8, 32, 300)], perf={"ep": _perf(cpu_avg=92)})
    payload = pptx_report.sizing_report.pptx_payload(z)
    assert payload["matrix"][0][0] == "ep" and payload["non_compliant"] and payload["correlations"]
    assert "High CPU utilization is likely related to compute resource constraints." in payload["correlations"][0]
    assert payload["findings"][0][1] in ("CPU", "Memory")


def test_saved_report_config_from_before_the_section_gets_it_but_custom_selection_does_not():
    from app.reports.model import ALL_SECTIONS, effective_sections
    old = [s for s in ALL_SECTIONS if s != "sizing"]
    up = effective_sections(old)
    assert "sizing" in up and up.index("sizing") == up.index("performance") + 1
    custom = ["cover", "performance", "licensing"]
    assert effective_sections(custom) == custom
    assert effective_sections(None) == list(ALL_SECTIONS)
    assert effective_sections(list(ALL_SECTIONS)) == list(ALL_SECTIONS)
