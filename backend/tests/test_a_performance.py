"""Performance pipeline tests: discovery, parsers, collection, assessment, payloads and report content.

Fixtures are small excerpts in the exact formats found in a real get_logs bundle (QRadar systemStabMon output and sysstat text).
"""
from __future__ import annotations

import gzip
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.analysis import performance as perf_an
from app.ingestion.classify import classify
from app.parsers import domain, perfdata as pd
from app.parsers.sar import parse_sar_rows
from app.pipeline import perf_discovery as disc
from app.pipeline.collect import FileIndex, collect_performance
from app.reports import perf_report

T0 = datetime(2026, 11, 1, 0, 0, 0)


def _stamp(t: datetime, tz: str = "EDT") -> str:
    return f"{t:%a %b} {t.day:2d} {t:%H:%M:%S} {tz} {t:%Y}"


def _dstat_row(t: datetime, user: float = 15.0, wait: float = 0.1) -> str:
    return (f"{t.day:02d} {t:%b %Y %H:%M:%S} EDT,{user},3.0,{100 - user - 3 - wait:.3f},{wait},0.02,0,224.0,0,0,1.18,0.91,0.94,"
            "13139152,3779948,3308,52366688,0,8594124800,243639,278172,51470.2,89876.6,2,0,128.1")


def dstat_text(n: int = 30, user: float = 15.0, wait: float = 0.1, start: datetime = T0) -> str:
    return "\n".join(_dstat_row(start + timedelta(seconds=20 * i), user, wait) for i in range(n)) + "\n"


def vmstat_text(n: int = 12) -> str:
    rows = ["Date,r,b,swpd,free,buff,cache,si,so,bi,bo,in,cs,us,sy,id,wa,st"]
    rows += [f"{_stamp(T0 + timedelta(seconds=30 * i))},4,0,0,3727712,3308,54000648,0,0,0,210,17126,22962,14,3,83,0,0" for i in range(n)]
    return "\n".join(rows) + "\n"


def iostat_text(n: int = 12) -> str:
    rows = ["Date,Device,r/s,w/s,rMB/s,wMB/s,rrqm/s,wrqm/s,%rrqm,%wrqm,r_await,w_await,aqu-sz,rareq-sz,wareq-sz,svctm,%util"]
    rows += [f"{_stamp(T0 + timedelta(seconds=30 * i))},vda,1.00,27.70,0.01,0.17,0.00,1.00,0.00,3.48,0.50,1.35,0.04,0.00,6.31,0.21,0.59" for i in range(n)]
    return "\n".join(rows) + "\n"


def top_text(n_blocks: int = 3) -> str:
    out = []
    for i in range(n_blocks):
        out += ["", _stamp(T0 + timedelta(seconds=30 * i)),
                "UNIT                                   PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND",
                "hostcontext.service                2680169 root      20   0 9969596 696464  59972 S  45.0   1.1   2022:36 /bin/java -Dapplication.name=hostcontext -Dapp_id=hostcontext",
                "postgresql-qrd.service                2630 postgres  20   0 2475960  39476  37968 S   5.3   0.1  12:06.43 postgres: walwriter",
                "NA                                 3660892 root      20   0  264584   4792   3580 R  21.1   0.0   0:00.07 /usr/bin/top -b -c -n 1"]
    return "\n".join(out) + "\n"


DISK_USAGE = """
Sun Nov  1 00:00:08 EDT 2026
Filesystem                          1K-blocks  Used       Available  Use%  Inodes    IUsed   IFree     IUse%  Mounted-on
tmpfs                               32709668   1276       32708392   1%    8177417   4       8177413   1%     /dev/shm
/dev/mapper/rootrhel-root           15718400   12000000   3718400    76%   7864320   72440   7791880   1%     /
/dev/mapper/storerhel-store         524288000  100000000  424288000  19%   7864320   72440   7791880   1%     /store
"""

UPTIME_CSV = "Date,1 min,5 min,15 min\n" + "\n".join(f"{_stamp(T0 + timedelta(seconds=30 * i))},0.77,0.82,0.92" for i in range(12)) + "\n"
HTTPD = "\n".join(f"{_stamp(T0 + timedelta(seconds=30 * i), 'IST')},{10 + i}" for i in range(12)) + "\n"


def sar_text(n: int = 14) -> str:
    """sar -u -r -b -n DEV,EDEV -d -q -w -S in one report (en_US 24h clock)."""
    hdr = "Linux 4.18.0-477.el8.x86_64 (qr-host)    11/01/2026    _x86_64_    (8 CPU)\n"
    secs = {
        "cpu": ("CPU     %user     %nice   %system   %iowait    %steal     %idle", lambda i: f"all     {20 + i:.2f}      0.00      5.00      {1 + i * 0.1:.2f}      0.00     {74 - i:.2f}"),
        "memory": ("kbmemfree   kbavail kbmemused  %memused kbbuffers  kbcached  kbcommit   %commit", lambda i: "2000000   9000000  14000000     87.50    100000   6000000  20000000     60.00"),
        "swap": ("kbswpfree kbswpused  %swpused  kbswpcad   %swpcad", lambda i: "8000000         0      0.00         0      0.00"),
        "load": ("runq-sz  plist-sz   ldavg-1   ldavg-5  ldavg-15   blocked", lambda i: "     2       450      1.50      1.20      1.00         0"),
        "net": ("IFACE   rxpck/s   txpck/s    rxkB/s    txkB/s   rxcmp/s   txcmp/s  rxmcst/s   %ifutil", lambda i: "    eth0    100.00     90.00    512.00    256.00      0.00      0.00      0.00      0.50"),
        "neterr": ("IFACE   rxerr/s   txerr/s    coll/s  rxdrop/s  txdrop/s  txcarr/s  rxfram/s  rxfifo/s  txfifo/s", lambda i: "    eth0      0.00      0.00      0.00      0.10      0.00      0.00      0.00      0.00      0.00"),
        "disk": ("DEV       tps     rkB/s     wkB/s     areq-sz    aqu-sz     await     svctm     %util", lambda i: "    sda     50.00   1000.00   2000.00      60.00      0.50      4.00      1.00     35.00"),
    }
    out = [hdr]
    for _kind, (cols, row) in secs.items():
        out.append(f"00:00:01      {cols}")
        for i in range(n):
            t = T0 + timedelta(minutes=10 * (i + 1))
            prefix = f"{t:%H:%M:%S}  "
            body = row(i)
            out.append(prefix + (body if not body[0].isdigit() or _kind not in ("cpu",) else body))
        out.append("")
    return "\n".join(out)


def build(tmp: Path, files: dict[str, str | bytes]) -> FileIndex:
    entries = []
    for rel, body in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".gz"):
            p.write_bytes(gzip.compress(body if isinstance(body, bytes) else body.encode()))
        else:
            p.write_bytes(body if isinstance(body, bytes) else body.encode())
        entries.append({"path": rel, "category": classify(rel), "size": p.stat().st_size, "extracted": True})
    return FileIndex(tmp, entries)


STAB = "logs_node1_20261101_abc/PERFDATA_LOGS/var/log/systemStabMon/2026/11/01"


@pytest.fixture()
def stab_bundle(tmp_path):
    return build(tmp_path, {
        f"{STAB}/dstat.log": dstat_text(), f"{STAB}/systemStats.log": vmstat_text(), f"{STAB}/iostat_vda": iostat_text(),
        f"{STAB}/top10cpu.log": top_text(), f"{STAB}/top10mem.log": top_text(), f"{STAB}/diskUsage.log": DISK_USAGE,
        f"{STAB}/uptime.log": UPTIME_CSV, f"{STAB}/httpd_count": HTTPD,
        "logs_node1_20261101_abc/PERFDATA_LOGS/var/log/systemStabMon/2026/10/31/dstat.log.gz": dstat_text(20, start=T0 - timedelta(days=1)),
    })


# ---------------------------------------------------------------------------------------------------------------- classify / discovery
def test_classify_perfdata_including_gz_rotation():
    assert classify("x/PERFDATA_LOGS/var/log/systemStabMon/2026/11/01/dstat.log.gz") == "perfdata"
    assert classify("host/var/log/sa/sa01") == "perfdata"
    assert classify("host/sysstat/sar01") == "perfdata"


def test_discovery_identifies_every_source_kind(stab_bundle):
    kinds = {}
    for s in disc.discover(stab_bundle.root, [f["path"] for f in stab_bundle.files]):
        kinds.setdefault(s.kind, []).append(s)
    assert {"dstat", "vmstat_csv", "iostat_csv", "top_blocks", "disk_usage", "uptime_csv", "httpd_count"} <= set(kinds)
    assert len(kinds["dstat"]) == 2                                      # plain + .gz rotation
    assert {s.host_root for ss in kinds.values() for s in ss} == {"logs_node1_20261101_abc"}


def test_discovery_reports_candidate_locations_and_binary_sar(tmp_path):
    idx = build(tmp_path, {"h/var/log/sa/sa01": b"\x00\x01\x02binary", "h/etc/readme.txt": "nothing"})
    srcs = disc.discover(idx.root, [f["path"] for f in idx.files])
    assert [(s.kind, s.binary) for s in srcs] == [("sar", True)]
    locs = {x["location"]: x["present"] for x in disc.candidate_locations([f["path"] for f in idx.files])}
    assert locs["/var/log/sa"] is True and locs["/performance"] is False


# ---------------------------------------------------------------------------------------------------------------- parsers
def test_parse_dstat_cpu_memory_network():
    rows, st = pd.parse_dstat(dstat_text(5) + "01 Nov 2026 00:10:00 EDT,15.0,3.0\n")
    assert st == {"found": 6, "parsed": 5, "rejected": 1}
    assert rows[0]["user"] == 15.0 and rows[0]["iowait"] == 0.1 and rows[0]["tz"] == "EDT" and rows[0]["ts"].startswith("2026-11-01T00:00:00")
    assert rows[0]["net_rx_Bps"] > 0 and rows[0]["mem_free_kb"] == 3779948


def test_parse_vmstat_iostat_uptime_httpd_csv():
    v, vs = pd.parse_vmstat(vmstat_text(4))
    assert vs["parsed"] == 4 and v[0]["user"] == 14 and v[0]["idle"] == 83
    io, ios = pd.parse_iostat_csv(iostat_text(4) + "Sun Nov  1 00:09:99 EDT 2026,vda,1.0\n")
    assert ios["parsed"] == 4 and io[0]["device"] == "vda" and io[0]["r_await"] == 0.5 and io[0]["util"] == 0.59
    assert io[0]["await"] == pytest.approx((0.5 * 1.0 + 1.35 * 27.7) / 28.7)          # derived from r_/w_await
    up, ups = pd.parse_uptime_csv(UPTIME_CSV + "Sun Nov  1 00:1")                       # truncated line is not a record
    assert ups["parsed"] == 12 and up[0]["l5"] == 0.82
    h, hs = pd.parse_httpd_count(HTTPD)
    assert hs["parsed"] == 12 and h[0]["tz"] == "IST" and h[3]["count"] == 13


def test_parse_top_blocks_ignores_sampler_and_names_processes():
    agg = pd.aggregate_top(top_text(3))
    top = agg.ranking("cpu")
    assert top[0]["name"] == "hostcontext" and top[0]["pid"] == 2680169 and top[0]["cpu"] == pytest.approx(45.0)
    assert "top" not in {p["name"] for p in top}                                       # the collector's own `top -b`
    assert agg.blocks == 3


def test_parse_disk_usage_skips_pseudo_fs():
    d, st = pd.parse_disk_usage(DISK_USAGE)
    assert st["parsed"] == 3
    assert d["latest_ts"] and {r["mount"] for r in d["latest"]} >= {"/", "/store"}
    assert "/dev/shm" not in d["series"] and d["series"]["/"][0]["use_pct"] == 76


def test_parse_sar_sections_and_counts():
    series, cpus, st = parse_sar_rows(sar_text(14))
    assert cpus == 8 and st["rejected"] == 0
    assert len(series["cpu"]) == 14 and len(series["memory"]) == 14 and len(series["net"]) == 14 and len(series["disk"]) == 14
    assert series["cpu"][0]["%user"] == 20 and series["disk"][0]["DEV"] == "sda" and series["net"][0]["IFACE"] == "eth0"
    assert series["load"][0]["ldavg-1"] == 1.5 and series["neterr"][0]["rxdrop/s"] == 0.1


# ---------------------------------------------------------------------------------------------------------------- collection
def test_collect_performance_systemstabmon(stab_bundle):
    res = collect_performance(stab_bundle, [{"hostname": "node1", "ip": "10.0.0.5", "isconsole": False, "id": "7"}])
    assert list(res["hosts"]) == ["logs_node1_20261101_abc"]
    perf = res["hosts"]["logs_node1_20261101_abc"]
    n = perf["metrics"]["samples"]
    assert n["cpu"] == 50 and n["memory"] == 50 and n["network"] == 50 and n["disk"] >= 12 and n["httpd"] == 12
    assert perf["top_cpu"][0]["name"] == "hostcontext" and perf["top_mem"]
    inv = res["inventory"]
    assert inv["performance_files_found"] == 9 and inv["sar_files_found"] == 0
    assert inv["cpu_records"] == 50 and inv["records_parsed"] > 0 and inv["records_rejected"] == 0
    assert {r["kind"] for r in inv["inventory"]} >= {"dstat", "iostat_csv", "top_blocks", "disk_usage"}
    assert all({"files", "found", "parsed", "rejected"} <= set(r) for r in inv["inventory"])      # Source Found / Records Found / Parsed / Rejected
    assert res["fleet"]["hosts"] == ["node1"]


def test_sar_data_present_is_parsed_and_summarised(tmp_path):
    idx = build(tmp_path, {"qr-host/var/log/sa/sar01": sar_text(14), "qr-host/hostname": "qr-host\n"})
    res = collect_performance(idx)
    inv = res["inventory"]
    assert inv["sar_files_found"] == 1 and inv["sar_files_parsed"] == 1 and inv["sar_binary_unparsed"] == 0
    perf = next(iter(res["hosts"].values()))
    s = perf["metrics"]["summary"]
    assert s["cpu"]["source"] == "sar" and s["cpu"]["count"] == 14
    assert s["cpu"]["avg"] == pytest.approx(25 + 6.5 * 0 + 6.5, abs=7)               # used = 100 - idle, 26..39
    assert s["cpu"]["p95"] >= s["cpu"]["avg"] and s["cpu"]["max"] == pytest.approx(100 - 61)
    assert perf["metrics"]["cpus"] == 8 or perf["hardware"].get("cpus") == 8
    assert perf["metrics"]["interfaces"]["eth0"]["rx_kBps_avg"] == pytest.approx(512)
    assert perf["metrics"]["disks"]["sda"]["await_avg"] == pytest.approx(4.0)
    assert s["memory"]["avg"] > 0 and s["load"]["avg5"] == pytest.approx(1.2)


def test_cpu_memory_network_disk_samples_present(stab_bundle):
    perf = collect_performance(stab_bundle)["hosts"]["logs_node1_20261101_abc"]
    m = perf["metrics"]
    for key in ("cpu", "memory", "network", "disk"):
        assert m["series"][key], key
    first = m["series"]["cpu"][0]
    assert {"user", "system", "iowait", "idle"} <= set(first)
    assert m["summary"]["cpu"]["avg"] == pytest.approx(15 + 3 - 0 + 0.0, abs=10)
    assert m["summary"]["memory"]["avg"] > 0 and m["series"]["memory"][0]["used_pct"] > 0
    assert m["series"]["network"][0]["rx_kBps"] > 0
    assert "vda" in m["disks"] and m["disks"]["vda"]["await_avg"] is not None


def test_process_data_present(stab_bundle):
    perf = collect_performance(stab_bundle)["hosts"]["logs_node1_20261101_abc"]
    top = perf_an.top_processes(perf, "cpu")
    assert top and top[0]["name"] == "hostcontext" and top[0]["pid"] and top[0]["cpu"] > top[-1]["cpu"] - 1
    assert len(top) <= 10 and {"name", "pid", "cpu", "mem"} <= set(top[0])
    assert perf["metrics"]["samples"]["process"] > 0


def test_filesystems_and_top_disks(stab_bundle):
    perf = collect_performance(stab_bundle)["hosts"]["logs_node1_20261101_abc"]
    disks = perf_an.top_disks(perf)
    assert disks[0]["mount"] == "/" and disks[0]["level"] == "Warning"               # 76 % is in the 75-85 Warning band


# ---------------------------------------------------------------------------------------------------------------- assessment
@pytest.mark.parametrize("metric,value,lvl", [
    ("cpu", 69.9, 0), ("cpu", 70, 1), ("cpu", 85, 2), ("cpu", 95, 3),
    ("memory", 74, 0), ("memory", 75, 1), ("memory", 90, 2), ("memory", 99, 3),
    ("disk", 74.9, 0), ("disk", 80, 1), ("disk", 85, 2), ("disk", 95, 3),
    ("iowait", 4.9, 0), ("iowait", 5, 1), ("iowait", 10, 2), ("iowait", 20, 3)])
def test_thresholds(metric, value, lvl):
    assert perf_an.level(metric, value) == lvl


def test_assess_host_flags_high_iowait_as_storage_latency(tmp_path):
    idx = build(tmp_path, {f"{STAB}/dstat.log": dstat_text(40, user=30, wait=12.0), f"{STAB}/systemStats.log": vmstat_text()})
    perf = next(iter(collect_performance(idx)["hosts"].values()))
    items = perf_an.assess_host("node1", perf)
    iow = next(i for i in items if i["metric"] == "cpu_iowait")
    assert iow["severity"] == "high" and iow["impact"] == "Storage latency suspected"
    text = " ".join(iow["recommendation"]).lower()
    assert all(k in text for k in ("storage", "ariel", "retention", "data node"))


def test_missing_sar_data_is_unavailable_not_healthy(tmp_path):
    idx = build(tmp_path, {"h/etc/os-release": "NAME=RHEL\n", "h/hostname": "h\n"})
    res = collect_performance(idx)
    assert res["hosts"] == {} and res["fleet"] is None
    assert res["inventory"]["performance_files_found"] == 0 and res["inventory"]["cpu_records"] == 0
    p = perf_an.host_payload("h", {})
    assert p["verdict"]["state"] == "unavailable" and p["verdict"]["message"] == perf_an.UNAVAILABLE_MESSAGE
    assert p["verdict"]["state"] != "healthy" and p["series"] == {}
    assert all(i["status"] == "unavailable" for i in p["assessment"])


def test_partial_data_never_reports_healthy(tmp_path):
    idx = build(tmp_path, {f"{STAB}/httpd_count": HTTPD})
    perf = next(iter(collect_performance(idx)["hosts"].values()))
    v = perf_an.host_payload("n", perf)["verdict"]
    assert v["state"] in ("partial", "unavailable") and v["state"] != "healthy"


def test_healthy_requires_measured_cpu_and_memory(stab_bundle):
    perf = collect_performance(stab_bundle)["hosts"]["logs_node1_20261101_abc"]
    p = perf_an.host_payload("node1", perf, "Console")
    assert p["verdict"]["state"] in ("warning", "healthy")          # `/` is 76 % -> warning from the filesystem finding
    assert p["coverage"]["cpu"]["available"] and p["coverage"]["memory"]["available"]
    assert p["coverage"]["network"]["error_counters"] is False       # dstat has no error/drop counters: reported, not invented


def test_fleet_payload_merges_hosts(stab_bundle):
    res = collect_performance(stab_bundle)
    hp = {"node1": perf_an.host_payload("node1", next(iter(res["hosts"].values())), "Console")}
    f = perf_an.fleet_payload(res["fleet"], hp)
    assert f["role"] == "All hosts" and f["series"]["cpu"] and f["top_cpu"][0]["host"] == "node1"
    assert perf_an.fleet_payload(None, hp) is None


# ---------------------------------------------------------------------------------------------------------------- host role labelling
def test_parse_hosts_console_and_app_host_roles():
    rows = [{"id": 1, "hostname": "deep", "ip": "10.0.0.1", "isconsole": "t", "appliancetype": "3199"},
            {"id": 2, "hostname": "app1", "ip": "10.0.0.2", "isconsole": "f", "appliancetype": "4000"}]
    h = domain.parse_hosts(rows)
    assert h[0]["isconsole"] is True and h[0]["role_raw"] == "Console"
    assert h[1]["isconsole"] is False and h[1]["role_raw"] == "App Host"


# ---------------------------------------------------------------------------------------------------------------- report content
def _model(stab_bundle):
    res = collect_performance(stab_bundle)
    hosts = {"node1": perf_an.host_payload("node1", next(iter(res["hosts"].values())), "Console")}
    items = [i for h in hosts.values() for i in h["assessment"]]
    return {"performance_hosts": hosts, "performance_assessments": items}


def test_report_charts_rendered_from_real_samples(stab_bundle):
    m = _model(stab_bundle)
    name, h = perf_report.pick_host(m)
    charts = perf_report.host_charts(h)
    assert name == "node1" and {"cpu", "memory", "disk_io", "network"} <= set(charts)
    assert all(c[:8] == b"\x89PNG\r\n\x1a\n" and len(c) > 2000 for c in charts.values())
    assert "errors" not in charts and any("error/drop" in n for n in perf_report.missing_notes(h, charts))     # omitted, not faked
    assert perf_report.proc_rows(h["top_cpu"])[0][1] == "hostcontext" and perf_report.summary_rows(h)


def test_report_without_data_states_unavailable():
    m = {"performance_hosts": {}, "performance_assessments": []}
    assert perf_report.pick_host(m) is None
    assert perf_report.no_findings_text(m) == perf_an.UNAVAILABLE_MESSAGE
    unavailable = {"x": perf_an.host_payload("x", {})}
    assert perf_report.no_findings_text({"performance_hosts": unavailable}) == perf_an.UNAVAILABLE_MESSAGE
    assert perf_report.host_charts(unavailable["x"]) == {}


def test_report_never_claims_healthy_when_partial(tmp_path):
    idx = build(tmp_path, {f"{STAB}/httpd_count": HTTPD})
    perf = next(iter(collect_performance(idx)["hosts"].values()))
    m = {"performance_hosts": {"n": perf_an.host_payload("n", perf)}}
    assert "within thresholds" not in perf_report.no_findings_text(m)


# ---------------------------------------------------------------------------------------------------------------- API + exports (sample bundle)
def test_performance_api_hosts_fleet_and_diagnostics(client, admin_headers, completed_assessment):
    body = client.get(f"/api/assessments/{completed_assessment}/performance", headers=admin_headers).json()
    assert {"hosts", "assessments", "fleet", "diagnostics"} <= set(body)
    hosts = body["hosts"]
    assert len(hosts) > 1                                                    # host selector: one payload per host
    for name, h in hosts.items():
        assert h["series"]["cpu"] and h["series"]["memory"] and h["top_cpu"] and h["verdict"]["state"] != "unavailable"
        assert {a["host"] for a in h["assessment"]} == {name}               # selecting a host shows only that host's metrics
    assert body["fleet"]["role"] == "All hosts" and sorted(body["fleet"]["hosts"]) == sorted(hosts)
    d = body["diagnostics"]
    assert d["performance_files_found"] > 0 and d["sar_files_parsed"] == d["sar_files_found"] > 0
    assert d["cpu_records"] > 0 and d["memory_records"] > 0 and d["disk_records"] > 0 and d["network_records"] > 0 and d["process_records"] > 0
    assert d["records_found"] == d["records_parsed"] + d["records_rejected"]
    assert {"host", "kind", "files", "found", "parsed", "rejected"} <= set(d["inventory"][0])


def test_performance_assessments_come_from_parsed_samples(client, admin_headers, completed_assessment):
    r = client.get(f"/api/assessments/{completed_assessment}/performance", headers=admin_headers).json()
    assert r["assessments"] and all(a["status"] != "unavailable" or a["value"] is None for a in r["assessments"])
    assert any(a["metric"] == "cpu_utilisation" and a["value"] is not None for a in r["assessments"])


@pytest.mark.parametrize("fmt,part", [("docx", "word/media/"), ("pptx", "ppt/media/")])
def test_exports_embed_performance_graphs(client, admin_headers, completed_assessment, fmt, part):
    import io
    import zipfile

    r = client.post(f"/api/assessments/{completed_assessment}/exports/{fmt}", headers=admin_headers)
    assert r.status_code in (200, 201), r.text
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/exports/{r.json()['id']}/download", headers=admin_headers).content))
    xml = "".join(z.read(n).decode("utf8", "ignore") for n in z.namelist() if n.endswith(".xml") and ("slides/slide" in n or n == "word/document.xml"))
    assert len([n for n in z.namelist() if n.startswith(part)]) >= 4
    assert "Top 10 CPU processes" in xml and "No performance risks identified" not in xml


def test_pdf_export_embeds_performance_section(client, admin_headers, completed_assessment):
    fitz = pytest.importorskip("pymupdf")

    r = client.post(f"/api/assessments/{completed_assessment}/exports/pdf", headers=admin_headers)
    doc = fitz.open(stream=client.get(f"/api/exports/{r.json()['id']}/download", headers=admin_headers).content, filetype="pdf")
    pages = [p for p in doc if "Performance Analysis" in p.get_text() and "CPU" in p.get_text()]
    assert pages and sum(len(p.get_images()) for p in doc) >= 4
    assert any("Top 10 CPU processes" in p.get_text() for p in doc)
