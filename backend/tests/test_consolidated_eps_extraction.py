"""Automated regression tests for host-specific EPS extraction from consolidated get_logs.

Covers:
- Consolidated archive extraction with nested Console, Event Processor, Event Collector packages.
- Pipeline performance file discovery and host identity correlation (hostname, FQDN, IP, directory prefix).
- Host-specific EPS metrics (Allocated, Current, Average, Peak, Samples, Observation Period).
- License pool allocation vs measured EPS separation (even when pool average/peak rate is NULL).
- Licensing host dropdown behavior (Console, EP01, EC01, FP01).
- Consistency across EPS Cards, Usage Table, EPS Graph, and AI Licensing Assessment.
- Robust correlation when initial path mapping is ambiguous or hostnames differ in case / domain suffix.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from app.analysis import eps_history as eh
from app.analysis import eps_pipeline as ep_pipe
from app.analysis import licensing as lic_an
from app.analysis import licensing_hosts as lic_hosts
from app.assistant import engine
from app.parsers import licensing as lp
from app.reports import deploy_lic, eps_report

AS_OF = datetime(2026, 12, 21, 12, 0, 0)


class MockFileIndex:
    def __init__(self, file_map: dict[str, str], host_roots: list[str] | None = None) -> None:
        self.file_map = file_map
        self.host_roots = host_roots or []

    def find(self, pattern: str, cat: str | None = None) -> list[str]:
        import re
        rx = re.compile(pattern, re.I)
        return [p for p in self.file_map if rx.search(p)]

    def read(self, rel: str, max_bytes: int = 64 * 1024 * 1024) -> str:
        if rel not in self.file_map:
            raise OSError(f"File not found: {rel}")
        return self.file_map[rel]

    def host_of(self, path: str) -> str | None:
        for r in self.host_roots:
            if path == r or path.startswith(r + "/"):
                return r
        return None


def _make_csv(stage: str, rows_data: list[tuple[str, float, float | None]]) -> str:
    """Generate pipeline performance CSV text.
    rows_data: [(time_str, rate, peak)] e.g. [("Dec 21 09:00:00", 2.0, 11.2)]
    """
    if stage == "ecs_ec_ingress":
        header = "Date,60sRawEventRate,60sPeak,TotalEcThrottles,60sEcThrottles,LicenseThreshold,MaxSeen\n"
        lines = [header]
        for dt_str, rate, peak in rows_data:
            pk = peak if peak is not None else rate
            lines.append(f"{dt_str},{rate:.2f},{pk:.2f},0,0,1500.0,{pk:.2f}\n")
        return "".join(lines)
    elif stage == "ecs_ep":
        header = "Date,60sEventRate,MaxSeen\n"
        lines = [header]
        for dt_str, rate, peak in rows_data:
            pk = peak if peak is not None else rate
            lines.append(f"{dt_str},{rate:.2f},{pk:.2f}\n")
        return "".join(lines)
    elif stage == "ecs_ec":
        header = "Date,60sRawEventRate,60sPeak,LicenseThreshold\n"
        lines = [header]
        for dt_str, rate, peak in rows_data:
            pk = peak if peak is not None else rate
            lines.append(f"{dt_str},{rate:.2f},{pk:.2f},1500.0\n")
        return "".join(lines)
    return ""


@pytest.fixture
def consolidated_bundle():
    """Consolidated bundle containing Console, EP01, and EC01 packages with pipeline performance files."""
    console_csv = _make_csv("ecs_ec_ingress", [
        ("Dec 21 08:00:00", 1.5, 8.0),
        ("Dec 21 08:01:00", 2.0, 11.2),
        ("Dec 21 08:02:00", 2.5, 10.0),
        ("Dec 21 08:03:00", 2.0, 9.5),
    ])
    ep01_csv = _make_csv("ecs_ep", [
        ("Dec 21 08:00:00", 120.0, 350.0),
        ("Dec 21 08:01:00", 150.0, 420.0),
        ("Dec 21 08:02:00", 130.0, 380.0),
        ("Dec 21 08:03:00", 140.0, 400.0),
    ])
    ec01_csv = _make_csv("ecs_ec_ingress", [
        ("Dec 21 08:00:00", 50.0, 110.0),
        ("Dec 21 08:01:00", 55.0, 125.0),
        ("Dec 21 08:02:00", 60.0, 130.0),
        ("Dec 21 08:03:00", 52.0, 115.0),
    ])

    file_map = {
        # Console package at root
        "hostname": "qradar-console.corp.local\n",
        "pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec_ingress.csv": console_csv,

        # EP01 nested in logs_EP01_20261221_12345
        "logs_EP01_20261221_12345/etc/hostname": "ep01.corp.local\n",
        "logs_EP01_20261221_12345/opt/qradar/support/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv": ep01_csv,

        # EC01 nested in logs_ec01_collector (short name in directory, FQDN in hostname file)
        "logs_ec01_collector/hostname": "ec01.corp.local\n",
        "logs_ec01_collector/store/tmp/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec_ingress.csv": ec01_csv,

        # FP01 without pipeline performance files (flow processor only)
        "logs_FP01_20261221_99999/hostname": "fp01.corp.local\n",
    }
    return MockFileIndex(file_map, host_roots=["", "logs_EP01_20261221_12345", "logs_ec01_collector", "logs_FP01_20261221_99999"])


@pytest.fixture
def deployment_nodes():
    return [
        {"id": "53", "hostname": "qradar-console.corp.local", "ip": "10.0.0.53", "role": "Console"},
        {"id": "63", "hostname": "ep01.corp.local", "ip": "10.0.0.63", "role": "EP"},
        {"id": "73", "hostname": "ec01.corp.local", "ip": "10.0.0.73", "role": "EC"},
        {"id": "83", "hostname": "fp01.corp.local", "ip": "10.0.0.83", "role": "FP"},
    ]


@pytest.fixture
def mock_licensing_data():
    """Licensing data with pool allocations (average/peak rate NULL in pool table as often happens in practice)."""
    pool_rows = [
        {"id": "1", "managed_host_id": "53", "hostname": "qradar-console.corp.local", "allocated_eps": 1500, "allocated_fpm": 25000, "average_eps": None, "peak_eps": None},
        {"id": "2", "managed_host_id": "63", "hostname": "ep01.corp.local", "allocated_eps": 7500, "allocated_fpm": 0, "average_eps": None, "peak_eps": None},
        {"id": "3", "managed_host_id": "73", "hostname": "ec01.corp.local", "allocated_eps": 0, "allocated_fpm": 0, "average_eps": None, "peak_eps": None},
        {"id": "4", "managed_host_id": "83", "hostname": "fp01.corp.local", "allocated_eps": 0, "allocated_fpm": 100000, "average_eps": None, "peak_eps": None},
    ]
    licenses = [
        {"id": "101", "managed_host_id": "53", "status": "Deployed", "event_limit": 1500, "flow_limit": 25000, "kind": "Console", "current": True},
        {"id": "102", "managed_host_id": "63", "status": "Deployed", "event_limit": 7500, "flow_limit": 0, "kind": "Appliance", "current": True},
        {"id": "103", "managed_host_id": "83", "status": "Deployed", "event_limit": 0, "flow_limit": 100000, "kind": "Appliance", "current": True},
    ]
    return {"pool": pool_rows, "licenses": licenses, "as_of": AS_OF.isoformat(), "has_data": True}


def test_consolidated_eps_extraction_and_host_correlation(consolidated_bundle, deployment_nodes, mock_licensing_data):
    """Test full extraction from consolidated get_logs and correlation to correct hosts."""
    rows_by = eh.collect_rows(consolidated_bundle, deployment_nodes)
    assert len(rows_by) == 3  # Console, EP01, EC01

    eps_analysis = eh.analyse(rows_by, nodes=deployment_nodes, licensing=mock_licensing_data, capacity=None, bundle_dt=AS_OF)
    assert eps_analysis["available"] is True
    views = eps_analysis["views"]
    assert len(views) == 3

    views_by_id = {v.get("host_id"): v for v in views}
    assert "53" in views_by_id
    assert "63" in views_by_id
    assert "73" in views_by_id

    # Verify Console EPS measurements
    c_view = views_by_id["53"]
    assert c_view["host"] == "qradar-console.corp.local"
    assert c_view["role"] == "Console"
    assert c_view["stage"] == "ec_ingress"
    assert c_view["average"] == pytest.approx(2.0, rel=1e-1)
    assert c_view["peak_60s"] == 11.2
    assert c_view["current"] == 2.0
    assert c_view["allocated"] == 1500

    # Verify EP01 EPS measurements (independent from Console)
    ep_view = views_by_id["63"]
    assert ep_view["host"] == "ep01.corp.local"
    assert ep_view["role"] == "EP"
    assert ep_view["stage"] == "ep"
    assert ep_view["average"] == pytest.approx(135.0, rel=1e-1)
    assert ep_view["peak_sampled_average"] == 150.0
    assert ep_view["allocated"] == 7500

    # Verify EC01 EPS measurements
    ec_view = views_by_id["73"]
    assert ec_view["host"] == "ec01.corp.local"
    assert ec_view["role"] == "EC"
    assert ec_view["stage"] == "ec_ingress"
    assert ec_view["average"] == pytest.approx(54.25, rel=1e-1)


def test_licensing_hosts_build_host_specific_metrics(consolidated_bundle, deployment_nodes, mock_licensing_data):
    """Test that lic_hosts.build accurately populates host metrics, series, and usage from EPS history."""
    rows_by = eh.collect_rows(consolidated_bundle, deployment_nodes)
    eps_analysis = eh.analyse(rows_by, nodes=deployment_nodes, licensing=mock_licensing_data, capacity=None, bundle_dt=AS_OF)

    topo = {"nodes": deployment_nodes, "excluded": [], "unknown": []}
    lic_hosts_data = lic_hosts.build(topo, mock_licensing_data, eps_analysis, AS_OF.isoformat())

    hosts = {h["host_id"]: h for h in lic_hosts_data["hosts"]}

    # 1. Console
    c = hosts["53"]
    assert c["hostname"] == "qradar-console.corp.local"
    assert c["role"] == "Console"
    assert c["allocation"]["eps"] == 1500
    assert c["eps_history"]["available"] is True
    assert c["eps_history"]["average"] == pytest.approx(2.0, rel=1e-1)
    assert c["eps_history"]["peak"] == 2.5  # highest validated 60s-window rate
    assert c["eps_history"]["peak_burst"] == 11.2  # burst is kept separate
    assert c["eps_history"]["current"] == 2.0
    # EPS metric card/table must carry measured rates, not N/A
    assert c["eps"]["current"] == 2.0
    assert c["eps"]["average"] == pytest.approx(2.0, rel=1e-1)
    assert c["eps"]["peak"] == 2.5
    assert c["eps"]["allocated"] == 1500
    assert c["eps"]["consumption_pct"] is not None
    assert c["eps"]["usage"]["meter"] is True
    assert c["eps"]["usage"]["status"] == "validated"
    assert len(c["eps"]["series"]) > 0

    # 2. Event Processor EP01
    ep = hosts["63"]
    assert ep["hostname"] == "ep01.corp.local"
    assert ep["role"] == "EP"
    assert ep["allocation"]["eps"] == 7500
    assert ep["eps_history"]["available"] is True
    assert ep["eps_history"]["average"] == pytest.approx(135.0, rel=1e-1)
    assert ep["eps"]["allocated"] == 7500
    assert ep["eps"]["current"] == 140.0
    assert ep["eps"]["usage"]["status"] == "validated"

    # 3. Flow Processor FP01 (no pipeline performance files)
    fp = hosts["83"]
    assert fp["hostname"] == "fp01.corp.local"
    assert fp["allocation"]["fpm"] == 100000
    assert fp["eps_history"]["available"] is False
    assert "No pipeline performance files" in fp["eps_history"]["reason"]
    assert fp["coverage"]["eps_history"] == "not_available"


def test_ai_licensing_assistant_consistency(consolidated_bundle, deployment_nodes, mock_licensing_data):
    """Test that AI Assistant returns consistent host-specific EPS numbers matching the selected host."""
    rows_by = eh.collect_rows(consolidated_bundle, deployment_nodes)
    eps_analysis = eh.analyse(rows_by, nodes=deployment_nodes, licensing=mock_licensing_data, capacity=None, bundle_dt=AS_OF)

    topo = {"nodes": deployment_nodes, "excluded": [], "unknown": []}
    lic_hosts_data = lic_hosts.build(topo, mock_licensing_data, eps_analysis, AS_OF.isoformat())
    lic_full = {**mock_licensing_data, "hosts": lic_hosts_data}

    # Ask about Console (host53 or console)
    ans_console = "\n".join(engine._host_lines(lic_hosts_data["hosts"][0], lic_full))
    assert "qradar-console.corp.local" in ans_console
    assert "1,500 EPS" in ans_console
    assert "average 2.0" in ans_console
    assert "peak 2.5" in ans_console
    assert "burst inside one 60-second window 11.2 EPS" in ans_console
    assert "7,500 EPS" not in ans_console

    # Ask about EP01 (host63)
    ans_ep = "\n".join(engine._host_lines(lic_hosts_data["hosts"][1], lic_full))
    assert "ep01.corp.local" in ans_ep
    assert "7,500 EPS" in ans_ep
    assert "average 135.0" in ans_ep
    assert "1,500 EPS" not in ans_ep


def test_correlation_by_ip_and_short_name():
    """Verify that packages without standard hostname files are correctly correlated via IP or short name."""
    file_map = {
        "logs_unnamed_host_01/ifconfig.txt": "eth0: flags=4163<UP,BROADCAST,RUNNING,MULTICAST>  mtu 1500\n inet 10.0.0.63  netmask 255.255.255.0  broadcast 10.0.0.255\n",
        "logs_unnamed_host_01/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv": _make_csv("ecs_ep", [
            ("Dec 21 08:00:00", 50.0, 100.0),
            ("Dec 21 08:01:00", 60.0, 120.0),
        ]),
    }
    idx = MockFileIndex(file_map, host_roots=["logs_unnamed_host_01"])
    nodes = [
        {"id": "53", "hostname": "console.corp.local", "ip": "10.0.0.53", "role": "Console"},
        {"id": "63", "hostname": "ep01.corp.local", "ip": "10.0.0.63", "role": "EP"},
    ]
    rows = eh.collect_rows(idx, nodes)
    assert "63" in rows or "ep01.corp.local" in rows

    analysis = eh.analyse(rows, nodes=nodes, licensing={"pool": [{"managed_host_id": "63", "allocated_eps": 5000}]}, capacity=None, bundle_dt=AS_OF)
    assert analysis["available"] is True
    assert len(analysis["views"]) == 1
    assert analysis["views"][0]["host_id"] == "63"
    assert analysis["views"][0]["host"] == "ep01.corp.local"
    assert analysis["views"][0]["average"] == pytest.approx(55.0, rel=1e-1)


def test_14_digit_timestamp_directory_and_deep_nesting():
    """Verify that 14-digit timestamp directories and deep nesting under opt/qradar/support are recognized."""
    file_map = {
        "opt/qradar/support/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec_ingress.csv": _make_csv("ecs_ec_ingress", [
            ("Dec 21 08:00:00", 5.0, 15.0),
        ]),
        "store/qradar/logs/logs_qradar-ep02_20261221143000/etc/sysconfig/network": "NETWORKING=yes\nHOSTNAME=qradar-ep02.corp.local\n",
        "store/qradar/logs/logs_qradar-ep02_20261221143000/opt/qradar/support/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv": _make_csv("ecs_ep", [
            ("Dec 21 08:00:00", 200.0, 500.0),
            ("Dec 21 08:01:00", 220.0, 550.0),
        ]),
    }
    idx = MockFileIndex(file_map)
    nodes = [
        {"id": "51", "hostname": "qradar-console.corp.local", "ip": "10.0.0.51", "role": "Console"},
        {"id": "52", "hostname": "qradar-ep02.corp.local", "ip": "10.0.0.52", "role": "EP"},
    ]
    rows = eh.collect_rows(idx, nodes)
    assert len(rows) == 2
    assert "51" in rows or "qradar-console.corp.local" in rows
    assert "52" in rows or "qradar-ep02.corp.local" in rows

    analysis = eh.analyse(rows, nodes=nodes, licensing={"pool": [
        {"managed_host_id": "51", "allocated_eps": 1000},
        {"managed_host_id": "52", "allocated_eps": 10000},
    ]}, capacity=None, bundle_dt=AS_OF)
    assert analysis["available"] is True
    assert len(analysis["views"]) == 2

    views_by_id = {v.get("host_id"): v for v in analysis["views"]}
    ep_view = views_by_id["52"]
    assert ep_view["host"] == "qradar-ep02.corp.local"
    assert ep_view["average"] == pytest.approx(210.0, rel=1e-1)
    assert ep_view["allocated"] == 10000


def test_reports_integration_host_specific_eps(consolidated_bundle, deployment_nodes, mock_licensing_data):
    """Verify that reports (eps_report) render accurate host-specific EPS tables and summaries."""
    rows_by = eh.collect_rows(consolidated_bundle, deployment_nodes)
    eps_analysis = eh.analyse(rows_by, nodes=deployment_nodes, licensing=mock_licensing_data, capacity=None, bundle_dt=AS_OF)

    model = {"eps_history": eps_analysis, "licensing": mock_licensing_data}
    assert eps_report.has_data(eps_analysis) is True

    # Test host rows
    h_rows = eps_report.host_rows(eps_analysis)
    assert len(h_rows) == 4  # header + 3 hosts
    headers = h_rows[0]
    assert headers == ["Host", "Basis", "Allocated", "Latest", "Average", "Peak", "Peak util.", "Period", "Coverage"]

    host_names = [r[0] for r in h_rows[1:]]
    assert "qradar-console.corp.local" in host_names
    assert "ep01.corp.local" in host_names
    assert "ec01.corp.local" in host_names
