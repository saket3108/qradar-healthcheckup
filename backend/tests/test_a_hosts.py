"""Managed-host-aware health assessment: discovery, per-host scoring, host-level correlation, recommendations, timeline, findings, reports, API."""
import io
import re
import zipfile

import pytest

from app.analysis import findings as fnd
from app.analysis import hosts as H
from app.reports import hosts_report

GB = 1_000_000_000


def _node(host, role, ip, mid, cpu=16, ram=64, disk=None, **kw):
    n = {"hostname": host, "ip": ip, "role": role, "id": mid, "serverhost_id": mid + 100, "version": "7.5.0", "cpu_cores": cpu, "memory_bytes": ram * GB,
         "disk_bytes": disk, "components": [], "status_raw": "Active", "ha_role": None, "ha_status": None, "ha_peer": None, "eps": None, "perf_key": host}
    n.update(kw)
    return n


def _perf(cpu_avg=None, cpu_p95=None, cpu_max=None, mem_avg=None, store_pct=None, sat=0.0):
    s = {}
    if cpu_avg is not None:
        s["cpu"] = {"avg": cpu_avg, "p95": cpu_p95, "max": cpu_max if cpu_max is not None else cpu_avg, "saturation_pct": sat, "count": 500, "source": "sar"}
    if mem_avg is not None:
        s["memory"] = {"avg": mem_avg, "max": mem_avg + 3, "count": 500, "total_kb": 64 * 1024 * 1024, "source": "sar"}
    p = {"sar_summary": s, "df": [], "fs_series": {}, "identity": {}, "coverage": {"cpu": {"available": True}}}
    if store_pct is not None:
        p["df"] = [{"mount": "/store", "size_bytes": 1000 * GB, "used_bytes": store_pct * 10 * GB, "avail_bytes": (100 - store_pct) * 10 * GB, "use_pct": store_pct},
                   {"mount": "/", "size_bytes": 50 * GB, "used_bytes": 10 * GB, "avail_bytes": 40 * GB, "use_pct": 20}]
    return p


def _logs(ident, cats=None, tunnels=None, eps=None, services=None, lines=1000):
    c = {}
    for k, (n, first) in (cats or {}).items():
        c[k] = {"label": hostlogs_label(k), "count": n, "errors": n, "warnings": 0, "first": first, "last": "2026-10-27T10:00:00+00:00",
                "peak_day": {"date": first[:10], "count": n}, "samples": [{"message": f"sample {k} message", "count": n}]}
    return {"identity": ident, "categories": c, "tunnels": tunnels, "eps_log": eps, "services": services or {}, "journal": {}, "components": {}, "lines": lines,
            "levels": {"ERROR": sum(v[0] for v in (cats or {}).values())}, "window": {"start": "2026-10-24T00:00:00+00:00", "end": "2026-10-28T00:00:00+00:00"},
            "os": {}, "pipeline": {}, "files": {"logs": ["qradar.log"]}, "ha_log": None}


def hostlogs_label(k):
    from app.parsers.hostlogs import CATEGORY_LABEL
    return CATEGORY_LABEL[k]


def _env():
    nodes = [_node("console", "Console", "10.0.0.1", 1), _node("EP1", "EP", "10.0.0.2", 2, cpu=8, ram=16), _node("EC1", "EC", "10.0.0.3", 3),
             _node("APPHOST1", "App Host", "10.0.0.4", 4)]
    perf = {"console": _perf(10, 20, 30, 40, 30), "EP1": _perf(95, 97, 100, 90, 93, sat=40.0)}
    ep_logs = _logs({"hostname": "EP1", "ip": "10.0.0.2", "managed_host_id": 2}, cats={"token": (40, "2026-10-26T08:00:00+00:00"), "hostcontext": (30, "2026-10-25T09:00:00+00:00"),
                                                                                       "backlog": (12, "2026-10-26T12:00:00+00:00")},
                    tunnels={"units": 4, "failing_units": 2, "failures": 900, "first_failure": "2026-10-27T01:00:00+00:00", "last_failure": "2026-10-27T05:00:00+00:00",
                             "restart_counter_max": 10, "reasons": [{"reason": "Failed with result 'resources'", "count": 900}]},
                    eps={"average": 30000.0, "peak": 45000.0, "current": 41000.0, "samples": 100, "source": "qradar.log EPMonitor (60s rate)"},
                    services={"hostcontext": {"lines": 50, "last_seen": "2026-10-27T10:00:00+00:00", "pids": 3, "initialised": ["2026-10-25T09:00:00+00:00", "2026-10-25T10:00:00+00:00"], "server_starts": []},
                              "ecs-ep": {"lines": 900, "last_seen": "2026-10-27T10:00:00+00:00", "pids": 1, "initialised": [], "server_starts": []}})
    con_logs = _logs({"hostname": "console", "ip": "10.0.0.1", "managed_host_id": 1},
                     services={s: {"lines": 80, "last_seen": "2026-10-27T10:00:00+00:00", "pids": 1, "initialised": [], "server_starts": []}
                               for s in ("hostcontext", "tomcat", "ecs-ep", "ecs-ec", "postgres", "hostservices", "accumulator", "ariel_proxy_server")})
    sizing = {"available": True, "version": {"ibm_table": "7.5"}, "hosts": [
        {"hostname": "EP1", "platform_label": "KVM", "cpu": {"status": "below_recommendation", "actual": 8, "min": 8, "rec": 24, "detail": "x"},
         "ram": {"status": "below_minimum", "actual": 16, "min": 24, "rec": 128, "detail": "x"}, "storage": {"status": "unknown"}, "status": "below_minimum", "tier": {"label": "x"}}]}
    notifs = {"items": [{"id": 1, "host": "EP1", "host_ip": "10.0.0.2", "hosts": ["10.0.0.2"], "severity": "high", "status": "open", "message": "Disk usage", "count": 2}]}
    return dict(topo={"nodes": nodes}, perf_hosts=perf, host_logs={"EP1": ep_logs, "console": con_logs}, notifications=notifs, applications_raw=[],
                licensing={"licenses": []}, sizing=sizing, checks=[], mh_rows=[])


@pytest.fixture(scope="module")
def result():
    return H.analyse_hosts(**_env())


def _h(result, name):
    return next(h for h in result["hosts"] if h["hostname"] == name)


# ---------------------------------------------------------------------------------------------- discovery
def test_host_discovery_identity(result):
    ep = _h(result, "EP1")
    assert (ep["ip"], ep["role"], ep["role_name"], ep["managed_host_id"], ep["host_id"], ep["version"]) == ("10.0.0.2", "EP", "Event Processor", 2, 102, "7.5.0")
    assert result["summary"]["total"] == 4 and {h["hostname"] for h in result["hosts"]} == {"console", "EP1", "EC1", "APPHOST1"}
    assert ep["bundle"] == "collected" and _h(result, "EC1")["bundle"] == "not_collected"


def test_nine_dimensions_present(result):
    assert set(_h(result, "EP1")["dimensions"]) == {"cpu", "memory", "storage", "deployment", "notifications", "applications", "ha", "license", "services"}
    assert abs(sum(H.WEIGHTS.values()) - 1.0) < 1e-9


# ---------------------------------------------------------------------------------------------- per-host evidence
def test_cpu_memory_storage_are_per_host(result):
    ep, con = _h(result, "EP1"), _h(result, "console")
    assert ep["cpu_data"]["avg"] == 95 and ep["cpu_data"]["p95"] == 97 and ep["cpu_data"]["peak"] == 100 and ep["dimensions"]["cpu"]["status"] == "critical"
    assert con["cpu_data"]["avg"] == 10 and con["dimensions"]["cpu"]["status"] == "healthy"
    assert ep["memory_data"]["avg"] == 90 and ep["memory_data"]["available_gb"] is not None
    assert [r["mount"] for r in ep["storage_rows"]][0] == "/store"
    st = next(r for r in ep["storage_rows"] if r["mount"] == "/store")
    assert st["use_pct"] == 93 and st["status"] == "warning" or st["status"] == "critical"
    assert next(r for r in con["storage_rows"] if r["mount"] == "/store")["status"] == "healthy"


def test_unmeasured_dimensions_are_excluded_not_assumed_healthy(result):
    ec = _h(result, "EC1")
    assert ec["dimensions"]["cpu"]["score"] is None and ec["dimensions"]["cpu"]["status"] == "unknown"
    assert ec["cpu_data"]["measured"] is False
    assert ec["status"] != "healthy"                       # a host with no logs / performance data is never certified healthy
    assert any("EC1" in n for n in result["notes"])


def test_logs_are_attributed_to_the_right_host(result):
    ep, con = _h(result, "EP1"), _h(result, "console")
    assert {"token", "hostcontext", "backlog"} <= set(ep["log_categories"]) and not con["log_categories"]
    assert ep["deployment_data"]["failing"] == 2 and con["deployment_data"]["failing"] == 0
    assert ep["eps"]["peak"] == 45000 and con["eps"] is None


def test_notifications_attributed_by_host_name_or_ip(result):
    assert len(_h(result, "EP1")["notifications"]) == 1 and _h(result, "console")["notifications"] == []
    assert _h(result, "EP1")["dimensions"]["notifications"]["score"] < 100


def test_app_host_without_attribution_is_not_assumed_healthy(result):
    a = _h(result, "APPHOST1")["dimensions"]["applications"]
    assert a["status"] == "unknown" and "does not attribute" in a["summary"]


def test_app_host_with_failing_app():
    env = _env()
    env["applications_raw"] = [{"name": "Pulse", "host": "APPHOST1", "status": "error", "issues": [{"severity": "high"}]}]
    r = H.analyse_hosts(**env)
    ah = _h(r, "APPHOST1")
    assert ah["dimensions"]["applications"]["score"] < 80 and ah["applications"][0]["name"] == "Pulse"


# ---------------------------------------------------------------------------------------------- scoring and status
def test_ep_is_critical_and_console_healthy(result):
    ep, con = _h(result, "EP1"), _h(result, "console")
    assert ep["status"] == "critical" and ep["score"] < 60
    assert con["status"] == "healthy" and con["score"] >= 80
    assert ep["weakest"] in H.DIMENSIONS


def test_score_cannot_hide_a_failing_dimension():
    env = _env()
    env["perf_hosts"] = {"console": _perf(5, 8, 10, 20, 99)}                    # everything fine except /store at 99%
    con = _h(H.analyse_hosts(**env), "console")
    assert con["dimensions"]["storage"]["status"] == "critical"
    assert con["score"] <= con["dimensions"]["storage"]["score"] + 40 and con["status"] == "critical"


def test_critical_findings_name_the_host_and_object(result):
    ep = _h(result, "EP1")
    titles = " | ".join(c["title"] for c in ep["critical_findings"])
    assert "Token Errors" in titles
    assert any("/store" in c["detail"] and "93%" in c["detail"] for c in ep["critical_findings"] + ep["warnings"])
    assert ep["reasons"]


# ---------------------------------------------------------------------------------------------- AI correlation, recommendations, timeline
def test_undersized_event_processor_correlation(result):
    c = [x for x in _h(result, "EP1")["correlations"] if "Likely undersized Event Processor" in x["conclusion"]]
    assert c and "peak EPS 45,000" in c[0]["evidence"] and "IBM sizing below recommendation" in c[0]["evidence"] and "CPU 8 vs IBM 24" in c[0]["evidence"]
    assert any(x["host"] == "EP1" for x in result["correlations"])


def test_no_correlation_when_host_is_not_stressed(result):
    assert _h(result, "console")["correlations"] == []


def test_token_and_hostcontext_correlation(result):
    assert any("Token authentication failures" in x["conclusion"] for x in _h(result, "EP1")["correlations"])


def test_host_specific_recommendations_have_reason(result):
    recs = _h(result, "EP1")["recommendations"]
    cpu = next(r for r in recs if r["issue"] == "High CPU utilisation")
    assert cpu["host"] == "EP1" and cpu["recommendation"].startswith("Increase CPU allocation from 8 to at least 24 cores")
    assert "95th percentile CPU = 97%" in cpu["reason"]
    assert any(r["issue"] == "Disk usage high on /store" for r in recs)
    assert any(r["issue"] == "Managed tunnels failing" for r in recs)
    assert _h(result, "console")["recommendations"] == []
    assert all({"host", "recommendation", "reason", "severity"} <= set(r) for r in recs)


def test_recommendation_not_generic_when_allocation_is_adequate():
    env = _env()
    env["sizing"] = {"available": True, "version": {"ibm_table": "7.5"}, "hosts": []}
    ep = _h(H.analyse_hosts(**env), "EP1")
    cpu = next(r for r in ep["recommendations"] if r["issue"] == "High CPU utilisation")
    assert "Increase CPU allocation" not in cpu["recommendation"] and "meets IBM guidance" in cpu["reason"]
    assert not any("undersized" in c["conclusion"] for c in ep["correlations"])


def test_host_timeline_is_chronological(result):
    tl = _h(result, "EP1")["timeline"]
    assert [t["ts"] for t in tl] == sorted(t["ts"] for t in tl)
    text = " ".join(t["event"] for t in tl)
    assert "hostcontext restarted" in text and "Managed tunnels began failing" in text
    assert _h(result, "console")["timeline"] == []


def test_service_rows_cover_expected_services(result):
    rows = {r["service"]: r for r in _h(result, "EP1")["service_rows"]}
    assert {"hostcontext", "ecs-ep", "ecs-ec", "postgres", "hostservices", "accumulator", "ariel_proxy_server", "tomcat"} == set(rows)
    assert rows["hostcontext"]["restarts"] == 2 and rows["hostcontext"]["status"] == "warning"
    assert rows["tomcat"]["expected"] is False


# ---------------------------------------------------------------------------------------------- summary
def test_summary_and_top_problematic_hosts(result):
    s = result["summary"]
    assert s["total"] == 4 and s["critical"] >= 1 and s["healthy"] >= 1 and s["collected"] == 2
    assert s["top_problematic"][0]["hostname"] == "EP1" and s["top_problematic"][0]["critical_findings"] >= 2
    assert s["top_problematic"][0]["score"] == _h(result, "EP1")["score"]


def test_console_listed_first_then_worst_hosts(result):
    assert result["hosts"][0]["hostname"] == "console"
    rest = [h["score"] for h in result["hosts"][1:] if h["status"] == "critical"]
    assert rest == sorted(rest)


def test_empty_topology_is_unavailable():
    r = H.analyse_hosts(topo={}, perf_hosts={}, host_logs={}, notifications=None, applications_raw=None, licensing=None, sizing=None, checks=None)
    assert r["available"] is False and r["hosts"] == [] and r["summary"]["total"] == 0


# ---------------------------------------------------------------------------------------------- findings and report builders
def test_host_findings_are_tied_to_the_host(result):
    fs = fnd.build_findings({"hosts": result})
    host_fs = [f for f in fs if f.get("source") == "host_logs"]
    assert host_fs and all(f["hosts"] == ["EP1"] for f in host_fs)
    codes = {f["code"] for f in host_fs}
    assert {"HOST_LOG_ERRORS", "HOST_TUNNEL_FAILURE"} <= codes


def test_executive_summary_mentions_host_health(result):
    from app.analysis import scoring
    cats = scoring.score_categories([], {})
    summary = fnd.executive_summary({"hosts": result, "topology": {"nodes": []}, "environment": {}}, scoring.overall(cats), cats, [])
    assert any("Managed Host Health" in h for h in summary["highlights"]) and any("EP1" in h for h in summary["highlights"])


def test_report_builders(result):
    assert hosts_report.has_data(result) and not hosts_report.has_data({})
    rows = hosts_report.overview_rows(result)
    ep = next(r for r in rows if r[0] == "EP1")
    assert ep[1] == "Event Processor" and ep[3] == "Critical" and ep[4].startswith("avg 95%") and ep[5] == "/store 93%" and ep[6] == "2"
    assert next(r for r in rows if r[0] == "EC1")[4] == "not measured"
    crit = hosts_report.critical_host_rows(result)
    assert crit and crit[0][0] == "EP1" and "Token Errors" in crit[0][3]
    assert hosts_report.summary_rows(result)[0] == ["Total managed hosts", "4"]
    blocks = hosts_report.host_blocks(result)
    assert blocks[0]["host"] == "console" and any(b["host"] == "EP1" and b["correlations"] and b["timeline"] for b in blocks)
    p = hosts_report.pptx_payload(result)
    tiles = {t["host"]: t["symbol"] for t in p["tiles"]}
    assert tiles["console"] == "\u2714" and tiles["EP1"] == "\u2716" and tiles["EC1"] == "?"
    assert p["counts"]["total"] == 4 and p["recommendations"] and p["critical"][0][0] == "EP1"


def test_report_sections_registered_and_old_configs_upgraded():
    from app.reports.model import ALL_SECTIONS, SECTION_LABELS, effective_sections
    assert SECTION_LABELS["hosts"] == "Managed Host Health Assessment" and ALL_SECTIONS.index("hosts") == ALL_SECTIONS.index("capacity") + 1
    old = [s for s in ALL_SECTIONS if s not in ("sizing", "capacity", "hosts")]
    up = effective_sections(old)
    assert up.index("sizing") == up.index("performance") + 1 and up.index("capacity") == up.index("sizing") + 1 and up.index("hosts") == up.index("capacity") + 1
    assert effective_sections([s for s in ALL_SECTIONS if s != "hosts"]).index("hosts") == ALL_SECTIONS.index("hosts")
    assert effective_sections(["cover", "hosts"]) == ["cover", "hosts"]


def test_assistant_answers_at_host_level(result):
    from app.assistant import engine
    ctx = engine.AssessmentContext(lambda k: {"a_hosts": result}.get(k), [], {"id": "a", "name": "n"})
    r = engine.answer("Which managed host is causing the problems?", ctx)
    assert r["intent"] == "hosts" and "EP1" in r["answer"] and "critical" in r["answer"]
    r = engine.answer("How is EP1 doing?", ctx)
    assert r["intent"] == "hosts" and "Likely undersized Event Processor" in r["answer"] and "Increase CPU allocation" in r["answer"]
    assert engine.answer("host health", engine.AssessmentContext(lambda k: None, [], {}))["answer"].startswith("No managed host")


# ---------------------------------------------------------------------------------------------- API and exports
def test_hosts_endpoint_and_overview(client, admin_headers, completed_assessment):
    aid = completed_assessment
    r = client.get(f"/api/assessments/{aid}/hosts", headers=admin_headers)
    assert r.status_code == 200, r.text
    h = r.json()["hosts"]
    assert set(h) >= {"available", "hosts", "summary", "correlations", "dimensions", "notes"}
    assert "hosts" in client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()
    cfg = client.get(f"/api/assessments/{aid}/report-config", headers=admin_headers)
    if cfg.status_code == 200:
        assert any(x["key"] == "hosts" and x["label"] == "Managed Host Health Assessment" for x in cfg.json()["available_sections"])


@pytest.mark.parametrize("fmt,part", [("docx", "word/document.xml"), ("pptx", "ppt/slides/")])
def test_office_exports_contain_managed_host_section(client, admin_headers, completed_assessment, fmt, part):
    r = client.post(f"/api/assessments/{completed_assessment}/exports/{fmt}", headers=admin_headers)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(client.get(r.json()["download"], headers=admin_headers).content))
    text = " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "ignore")) for n in z.namelist() if n.startswith(part) and n.endswith(".xml"))
    assert ("Managed Host Health Assessment" in text) if fmt == "docx" else ("Host Health Overview" in text)


def test_pdf_export_contains_managed_host_section(client, admin_headers, completed_assessment):
    fitz = pytest.importorskip("pymupdf")
    r = client.post(f"/api/assessments/{completed_assessment}/exports/pdf", headers=admin_headers)
    assert r.status_code == 200, r.text
    doc = fitz.open(stream=client.get(r.json()["download"], headers=admin_headers).content, filetype="pdf")
    text = " ".join(p.get_text() for p in doc)
    assert "Managed Host Health Assessment" in text and "Host Health Overview" in text


def test_exports_render_synthetic_multi_host_content(result):
    from app.reports import docx_report, pdf, pptx_report
    from app.reports.model import ALL_SECTIONS
    fitz = pytest.importorskip("pymupdf")
    from tests.test_a_sizing import _run  # noqa: F401  (ensures sizing helpers import cleanly)
    model = _minimal_model(result)
    text = " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(model), filetype="pdf"))
    assert "EP1 - Event Processor" in text and "Likely undersized Event Processor" in text and "Critical host summary" in text
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(model)))
    dx = re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode())
    assert "Findings by Host" in dx and "Increase CPU allocation from 8 to at least 24" in dx
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(model)))
    px = " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in z.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
    assert "Host Health Overview" in px and "Critical Hosts and Host Recommendations" in px and "EP1" in px
    assert ALL_SECTIONS


def _minimal_model(result):
    """The report model of the shared completed assessment with the synthetic multi-host result swapped in."""
    from app.db.base import session_scope
    from app.db.models import Assessment
    from app.reports.model import build_report_model
    with session_scope() as db:
        a = db.query(Assessment).filter(Assessment.status == "completed").first()
        model = build_report_model(db, a)
    model["hosts"] = result
    model["config"]["sections"] = ["cover", "executive_summary", "hosts"]
    return model


def test_dimension_summary_explains_a_score_lowered_by_log_errors(result):
    s = _h(result, "EP1")["dimensions"]["services"]
    assert s["score"] <= 45 and "Lowered by log errors" in s["summary"] and "Token Errors (40)" in s["summary"]
    assert "no failures" not in s["summary"]
