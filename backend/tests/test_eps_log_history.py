"""Host-specific EPS history from the current ``qradar.log`` plus the rotated ``qradar.old`` files (``app.parsers.epslog``, ``app.analysis.eps_history``).

Synthetic fixtures only: every number below is built here, none is a customer value.
"""
from __future__ import annotations

import gzip
import io
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.analysis import eps_history as eh
from app.analysis import eps_refresh
from app.analysis import licensing_hosts as lic_hosts
from app.assistant import engine
from app.core.config import Settings
from app.ingestion.safe_extract import SafeExtractor
from app.parsers import epslog
from app.parsers.hostlogs import Clock
from app.pipeline.collect import FileIndex
from app.reports import eps_report

BUNDLE = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
CLOCK = Clock(BUNDLE)
CONSOLE = {"id": "1", "hostname": "console.corp.local", "ip": "10.0.0.1", "role": "Console"}
EP = {"id": "2", "hostname": "ep01.corp.local", "ip": "10.0.0.2", "role": "EP"}
EC = {"id": "3", "hostname": "ec01.corp.local", "ip": "10.0.0.3", "role": "EC"}
NODES = [CONSOLE, EP, EC]
LICENSING = {"has_data": True, "eps": {}, "pool": [
    {"id": "p1", "managed_host_id": "1", "hostname": CONSOLE["hostname"], "allocated_eps": 1000, "allocated_fpm": 0, "average_eps": None, "peak_eps": None},
    {"id": "p2", "managed_host_id": "2", "hostname": EP["hostname"], "allocated_eps": 3000, "allocated_fpm": 0, "average_eps": None, "peak_eps": None},
    {"id": "p3", "managed_host_id": "3", "hostname": EC["hostname"], "allocated_eps": 500, "allocated_fpm": 0, "average_eps": None, "peak_eps": None},
]}


# ----------------------------------------------------------------------------------------------------- builders
def _stamp(dt: datetime) -> str:
    return f"{dt:%b} {dt.day:2d} {dt:%H:%M:%S}"


def ep_line(dt: datetime, ip: str, r60: float, max_seen: float = 500.0) -> str:
    return (f"{_stamp(dt)} ::ffff:127.0.0.1 [ecs-ep.ecs-ep] [EPMonitor-0] com.q1labs.sem.monitors.EPMonitor: [INFO] [NOT:0000006000][{ip}/- -] [-/- -]"
            f"Incoming Event Rate (60s: {r60:.2f} eps), (300s: {r60:.2f} eps), (900s: {r60:.2f} eps).  Max Seen {max_seen:.2f} eps.")


def ec_line(dt: datetime, ip: str, r60: float, peak: float | None = None, max_seen: float = 900.0, comp: str = "ecs-ec-ingress", thr: str = "Appliance Threshold: 1004.00") -> str:
    pk = r60 if peak is None else peak
    return (f"{_stamp(dt)} ::ffff:127.0.0.1 [{comp}.{comp}] [SourceMonitor-0/{comp}.{comp}] com.q1labs.sem.monitors.SourceMonitor: [INFO] [NOT:0000006000][{ip}/- -] [-/- -]"
            f"Incoming raw event rate (5s: {r60:.2f} eps), (10s: {r60:.2f} eps), (15s: {r60:.2f} eps), (30s: {r60:.2f} eps), (60s: {r60:.2f} eps), (300s: {r60:.2f} eps), (900s: {r60:.2f} eps). "
            f"Peak in the last 60s: {pk:.2f} eps. Max Seen {max_seen:.2f} eps. EC Throttles/5s (60s: 0.00). Total EC Throttles in the last 60s: 0. Total EC Throttles: 0. {thr}")


def minutes(start: datetime, n: int, step: int = 60):
    return [start + timedelta(seconds=step * i) for i in range(n)]


def ep_log(ip: str, times: list[datetime], rate, max_seen: float = 500.0) -> str:
    return "\n".join(ep_line(t, ip, rate(i) if callable(rate) else rate, max_seen) for i, t in enumerate(times)) + "\n"


NOISE = "Dec 20 10:00:00 ::ffff:127.0.0.1 [ecs-ec.ecs-ec] com.q1labs.sem.monitors.SourceMonitor: [INFO] [-/- -]Incoming flow rate [5s: (0.00):(0.00) fps], [60s: (0.00):(0.00) fps]. Max Seen (0.00):(0.00) fps.License Threshold: 416.00\nunrelated line\n"


def gz(text: str) -> bytes:
    return gzip.compress(text.encode())


def mk_tar(path: Path, members: dict[str, bytes]) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for name, data in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return path


def tar_bytes(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def extract(tmp_path: Path, archive: Path):
    res = SafeExtractor(tmp_path / "out", Settings()).extract(archive)
    return FileIndex(tmp_path / "out", res.manifest), res


def host_package(host: dict, current: str, old: dict[str, bytes] | None = None, root: str = "logs") -> dict[str, bytes]:
    """One host's get_logs package: the identity file, the current qradar.log and the rotated qradar.old files."""
    base = f"{root}/"
    out = {f"{base}hostname": (host["hostname"] + "\n").encode(), f"{base}var/log/qradar.log": current.encode()}
    for name, data in (old or {}).items():
        out[f"{base}var/log/qradar.old/{name}"] = data
    return out


def analyse_idx(idx, nodes=None, licensing=LICENSING):
    return eh.analyse_bundle(idx, nodes=nodes or NODES, licensing=licensing, capacity=None, bundle_dt=BUNDLE)


def view_of(result: dict, host_id: str) -> dict:
    return next(v for v in result["views"] if v.get("host_id") == host_id)


@pytest.fixture
def recent_and_old(tmp_path):
    """The critical regression: a short recent qradar.log and an older qradar.old (compressed) that overlaps it by 30 minutes."""
    old_start = datetime(2026, 12, 18, 0, 0, 0)
    old_times = minutes(old_start, 3480)                                       # 2 days 10 hours, one sample a minute, ends 10:00 on Dec 20 (exclusive)
    recent_times = minutes(datetime(2026, 12, 20, 9, 30, 0), 150)              # 09:30 - 11:59: overlaps the last 30 minutes of the rotation
    old_log = ep_log("10.0.0.2", old_times, lambda i: 400.0 if i == 1000 else 100.0, max_seen=1200.0)
    recent_log = ep_log("10.0.0.2", recent_times, 100.0, max_seen=1200.0) + NOISE
    archive = mk_tar(tmp_path / "ep.tar.gz", host_package(EP, recent_log, {"qradar.log.1.gz": gz(old_log)}))
    recent_only = mk_tar(tmp_path / "ep_recent.tar.gz", host_package(EP, recent_log))
    return archive, recent_only, len(old_times), len(recent_times)


# ----------------------------------------------------------------------------------------------------- parsing
def test_epmonitor_line_is_parsed_with_its_60s_rate_and_max_seen():
    r = epslog.parse_line(ep_line(datetime(2026, 12, 1, 3, 50, 36), "10.0.0.2", 120.92, 137.06), CLOCK)
    assert r["stage"] == "ep" and r["r60"] == 120.92 and r["max_seen"] == 137.06 and r["ip"] == "10.0.0.2"
    assert r["dt"] == datetime(2026, 12, 1, 3, 50, 36) and r["peak60"] is None and r["windows"][300] == 120.92


@pytest.mark.parametrize("comp,stage", [("ecs-ec", "ec"), ("ecs-ec-ingress", "ec_ingress")])
def test_sourcemonitor_line_keeps_burst_max_seen_and_threshold_apart(comp, stage):
    r = epslog.parse_line(ec_line(datetime(2026, 12, 1, 3, 50, 21), "10.0.0.3", 123.71, peak=197.99, max_seen=791.58, comp=comp), CLOCK)
    assert r["stage"] == stage and r["r60"] == 123.71 and r["peak60"] == 197.99 and r["max_seen"] == 791.58 and r["threshold"] == 1004.0
    assert r["throttles_60s"] == 0


def test_older_release_prints_license_threshold():
    r = epslog.parse_line(ec_line(datetime(2020, 12, 1, 3, 50, 21), "10.0.0.3", 5.0, thr="License Threshold: 416.00"), CLOCK)
    assert r is not None and r["threshold"] == 416.0


def test_flow_and_unrelated_lines_are_never_eps_records():
    assert [epslog.parse_line(x, CLOCK) for x in NOISE.splitlines()] == [None, None]


def test_qradar_log_paths_cover_rotations_in_any_name_but_not_the_error_log():
    for p in ("logs/var/log/qradar.log", "x/var/log/qradar.old/qradar.log.1.gz", "x/var/log/qradar.old/anything-qradar.log-20261201.gz"):
        assert epslog.is_qradar_log_path(p), p
    for p in ("x/var/log/qradar.error", "x/var/log/qradar.old/epsdigest_qradar_log_1.txt", "x/var/log/messages"):
        assert not epslog.is_qradar_log_path(p), p


# ----------------------------------------------------------------------------------------------------- extraction
def test_current_log_is_extracted_and_read(tmp_path):
    log = ep_log("10.0.0.2", minutes(datetime(2026, 12, 20, 9, 0, 0), 60), 80.0)
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "a.tar.gz", host_package(EP, log)))
    rows, stats = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert len(rows["2"]["ep"]) == 60 and stats["2"]["records"] == 60


def test_qradar_old_compressed_rotations_are_digested_and_read(tmp_path, recent_and_old):
    archive, _, n_old, n_recent = recent_and_old
    idx, res = extract(tmp_path, archive)
    digests = [m for m in res.manifest if m.get("digest") == "eps"]
    assert len(digests) == 1 and Path(idx.root / digests[0]["path"]).name.startswith("epsdigest_")
    assert all(epslog.is_eps_line(x) for x in (idx.root / digests[0]["path"]).read_text().splitlines())      # only EPS lines are kept
    rows, stats = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert stats["2"]["records"] == n_old + n_recent and len(stats["2"]["files"]) == 2
    assert len(rows["2"]["ep"]) == n_old + n_recent - 30                                                    # the 30-minute overlap is one measurement


def test_a_corrupt_rotation_does_not_stop_the_others(tmp_path):
    good = ep_log("10.0.0.2", minutes(datetime(2026, 12, 19, 0, 0, 0), 120), 50.0)
    pkg = host_package(EP, ep_log("10.0.0.2", minutes(datetime(2026, 12, 20, 9, 0, 0), 60), 50.0), {"qradar.log.1.gz": gz(good), "qradar.log.2.gz": gz(good)[:40]})
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "a.tar.gz", pkg))
    rows, _ = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert len(rows["2"]["ep"]) >= 180


def test_consolidated_archive_of_nested_packages_gives_each_host_only_its_own_history(tmp_path):
    day = datetime(2026, 12, 19, 0, 0, 0)
    ep_pkg = tar_bytes(host_package(EP, ep_log("10.0.0.2", minutes(datetime(2026, 12, 20, 9, 0, 0), 60), 200.0), {"qradar.log.1.gz": gz(ep_log("10.0.0.2", minutes(day, 600), 200.0))}, root="logs_ep"))
    con_pkg = tar_bytes(host_package(CONSOLE, ep_log("10.0.0.1", minutes(datetime(2026, 12, 20, 9, 0, 0), 60), 7.0), {"qradar.log.1.gz": gz(ep_log("10.0.0.1", minutes(day, 600), 7.0))}, root="logs_console"))
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "all.tar.gz", {"logs_ep.tar.gz": ep_pkg, "logs_console.tar.gz": con_pkg}))
    res = analyse_idx(idx)
    assert {v["host_id"] for v in res["views"] if v["key"] != "environment"} == {"1", "2"}
    assert view_of(res, "2")["average"] == pytest.approx(200.0, abs=0.01)
    assert view_of(res, "1")["average"] == pytest.approx(7.0, abs=0.01)                    # the Console's rate is never copied to the managed host, nor the reverse


# ----------------------------------------------------------------------------------------------------- the critical regression
def test_qradar_old_extends_the_history_and_recalculates_the_average(tmp_path, recent_and_old):
    archive, recent_only, n_old, n_recent = recent_and_old
    only = view_of(analyse_idx(_extract_to(tmp_path / "a", recent_only)), "2")
    both = view_of(analyse_idx(_extract_to(tmp_path / "b", archive)), "2")
    # both sources were found and the history grew from hours to days
    assert only["coverage"]["label"] == "limited" and both["coverage"]["label"] == "high"
    assert both["observation"]["span_seconds"] > 2 * 86400 > only["observation"]["span_seconds"]
    assert both["provenance"]["source_file_count"] == 2
    # duplicates removed: the overlap is counted once
    assert both["provenance"]["log"]["duplicates_removed"] == 30
    assert both["samples"] == n_old + n_recent - 30
    # the average is recalculated over the longer window: one 400 EPS minute among 100 EPS minutes
    assert only["average"] == pytest.approx(100.0, abs=0.01)
    assert 100.0 < both["average"] < 100.2
    # the peak is the highest validated 60s-window rate, comparable with the recent window's, and the monitor's lifetime Max Seen does not replace it
    assert both["peak_observed"] == 400.0 and only["peak_observed"] == 100.0
    assert both["max_reported"]["value"] == 1200.0 and both["peak_observed"] != both["max_reported"]["value"]
    # the host gets only its own data
    assert both["host_id"] == "2" and all(v["host_id"] != "1" for v in analyse_idx(_extract_to(tmp_path / "c", archive))["views"] if v["key"] != "environment")


def _extract_to(root: Path, archive: Path) -> FileIndex:
    root.mkdir(parents=True, exist_ok=True)
    return extract(root, archive)[0]


# ----------------------------------------------------------------------------------------------------- host correlation
def test_package_without_identity_files_is_matched_by_the_ip_in_the_log_lines(tmp_path):
    pkg = {"logs_x/var/log/qradar.log": ep_log("10.0.0.2", minutes(datetime(2026, 12, 20, 9, 0, 0), 30), 60.0).encode()}
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "a.tar.gz", pkg))
    rows, stats = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert list(rows) == ["2"] and stats["2"]["identity"] == "host IP printed in the log lines"


def test_a_package_whose_identity_and_log_ip_disagree_is_not_used(tmp_path):
    pkg = host_package(EP, ep_log("10.0.0.3", minutes(datetime(2026, 12, 20, 9, 0, 0), 30), 60.0))      # says ep01, the lines carry ec01's IP
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "a.tar.gz", pkg))
    rows, _ = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert rows == {}


def test_two_packages_never_borrow_each_others_samples(tmp_path):
    t = minutes(datetime(2026, 12, 20, 9, 0, 0), 60)
    pkgs = {**host_package(EP, ep_log("10.0.0.2", t, 300.0), root="logs_ep"), **host_package(CONSOLE, ep_log("10.0.0.1", t, 5.0), root="logs_con")}
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "a.tar.gz", pkgs))
    rows, _ = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert {r["raw"]["60sEventRate"] for r in rows["2"]["ep"]} == {300.0} and {r["raw"]["60sEventRate"] for r in rows["1"]["ep"]} == {5.0}


def test_a_package_uploaded_twice_is_not_counted_twice(tmp_path):
    t = minutes(datetime(2026, 12, 20, 9, 0, 0), 60)
    log = ep_log("10.0.0.2", t, 90.0)
    pkgs = {**host_package(EP, log, root="logs_a"), **host_package(EP, log, root="logs_b")}
    idx, _ = extract(tmp_path, mk_tar(tmp_path / "a.tar.gz", pkgs))
    rows, stats = eh.collect_log_rows(idx, NODES, BUNDLE)
    assert len(rows["2"]["ep"]) == 60 and stats["2"]["duplicates_removed"] == 60


# ----------------------------------------------------------------------------------------------------- the calculation
def _rows(times: list[datetime], rates: list[float], peaks: list[float] | None = None, stage: str = "ec_ingress"):
    return [epslog.as_row({"stage": stage, "dt": t, "ip": "10.0.0.3", "r60": r, "max_seen": 900.0, "peak60": (peaks[i] if peaks else None), "threshold": 1004.0}, "x/var/log/qradar.log")
            for i, (t, r) in enumerate(zip(times, rates))]


def test_irregular_intervals_are_time_weighted_not_averaged():
    t0 = datetime(2026, 12, 20, 0, 0, 0)
    times = [t0, t0 + timedelta(seconds=60), t0 + timedelta(seconds=660)]          # 100 EPS for 60 s, 400 EPS for 600 s, then the last sample
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, [100.0, 400.0, 400.0]), 2026, 12, 1000.0, None, kind="log")
    assert v["average"] > 300.0 and v["average"] != pytest.approx(300.0, abs=1)        # the plain mean of the samples is 300


def test_a_missing_period_is_a_gap_not_zero_events():
    t0 = datetime(2026, 12, 20, 0, 0, 0)
    times = minutes(t0, 30) + minutes(t0 + timedelta(hours=6), 30)
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, [100.0] * 60), 2026, 12, 1000.0, None, kind="log")
    assert v["average"] == pytest.approx(100.0, abs=0.01)                          # zeros for the six missing hours would pull it far below 100
    assert v["missing_seconds"] > 5 * 3600 and any(p.get("gap") for p in v["series"])


def test_peak_burst_and_max_seen_are_three_separate_measurements():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 100)
    rates = [100.0] * 100
    rates[40] = 180.0
    peaks = [120.0] * 100
    peaks[70] = 700.0                                                              # a single burst inside one 60-second window
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, rates, peaks), 2026, 12, 1000.0, None, kind="log")
    assert v["peak_observed"] == 180.0 and v["peak_observed_at"] == times[40].isoformat()
    assert v["peak_burst"]["value"] == 700.0 and v["max_reported"]["value"] == 900.0
    assert eh.assess(v, licensed=None, pool_free=None, known_peak=None, drops=None)["peak_used"] == 180.0     # neither the burst nor Max Seen becomes the peak


def test_overlapping_samples_are_not_double_counted_by_the_average():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 600, step=15)                  # 15 s samples of a 60 s window overlap four-fold
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, [50.0] * 600), 2026, 12, 1000.0, None, kind="log")
    assert v["average"] == pytest.approx(50.0, abs=0.01) and v["valid_seconds"] == pytest.approx(600 * 15, abs=15)


def test_duplicate_timestamps_are_excluded_and_counted():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 20)
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times + times[:5], [10.0] * 25), 2026, 12, None, None, kind="log")
    assert v["samples"] == 20 and v["excluded"]["duplicate_timestamp"] == 5 and v["provenance"]["quality"]["duplicates_removed"] == 5


@pytest.mark.parametrize("span_s,valid_s,missing_s,samples,label", [
    (3 * 86400, 3 * 86400, 0, 5000, "high"),               # multiple days, fully sampled
    (3 * 86400, 1.2 * 86400, 1.8 * 86400, 5000, "limited"),  # multiple days, but a third of it is missing
    (5 * 3600, 5 * 3600, 0, 300, "limited"),                # a few hours
    (1800, 1800, 0, 30, "insufficient"),                    # half an hour
    (86400, 86400, 0, 5, "insufficient"),                   # a day, but too few samples for a reliable average
])
def test_coverage_thresholds(span_s, valid_s, missing_s, samples, label):
    assert eh.coverage_of(span_s, valid_s, missing_s, samples)["label"] == label


def test_limited_coverage_is_never_described_as_representative_of_a_month():
    c = eh.coverage_of(5 * 3600, 5 * 3600, 0, 300)
    assert "not representative" in c["text"]


def test_insufficient_coverage_never_recommends_a_licence_review_from_one_peak():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 20)
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, [100.0] * 19 + [2500.0]), 2026, 12, 1000.0, None, kind="log")
    a = eh.assess(v, licensed=None, pool_free=None, known_peak=None, drops=None)
    assert v["coverage"]["label"] == "insufficient" and a["recommend_licence_review"] is False


def test_utilisation_uses_only_the_hosts_own_allocation(tmp_path, recent_and_old):
    res = analyse_idx(_extract_to(tmp_path, recent_and_old[0]))
    v = view_of(res, "2")
    assert v["allocated"] == 3000.0 and v["assessment"]["peak_pct"] == pytest.approx(400.0 / 3000.0 * 100, abs=0.1)
    assert v["above"]["confirmed"] is False and v["above"]["runs"] == 0


def test_exceedances_are_measured_against_the_current_allocation_and_not_confirmed_historically():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 120)
    rates = [100.0] * 120
    for i in range(50, 60):
        rates[i] = 1500.0
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, rates), 2026, 12, 1000.0, None, kind="log")
    assert v["above"]["runs"] == 1 and v["above"]["seconds"] > 0 and v["above"]["confirmed"] is False and "does not prove" in v["above"]["note"]


# ----------------------------------------------------------------------------------------------------- sources
def test_reconcile_agrees_when_both_sources_describe_the_same_window():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 120)
    csv = [{"ts": t, "raw": {"60sEventRate": 100.0}, "source": "csv"} for t in times]
    log = _rows(times, [102.0] * 120, stage="ep")
    r = eh.reconcile(csv, log, "ep", 2026, 12)
    assert r["status"] == "consistent" and r["difference_pct"] < eh.RECON_TOLERANCE_PCT


def test_reconcile_flags_sources_that_disagree_and_those_that_do_not_overlap():
    times = minutes(datetime(2026, 12, 20, 0, 0, 0), 120)
    csv = [{"ts": t, "raw": {"60sEventRate": 100.0}, "source": "csv"} for t in times]
    assert eh.reconcile(csv, _rows(times, [200.0] * 120, stage="ep"), "ep", 2026, 12)["status"] == "differs"
    later = minutes(datetime(2026, 12, 21, 0, 0, 0), 120)
    assert eh.reconcile(csv, _rows(later, [100.0] * 120, stage="ep"), "ep", 2026, 12)["status"] == "no_overlap"


def test_the_longer_source_is_the_view_and_the_shorter_one_is_kept_as_evidence(tmp_path):
    csv_text = "Date,60sEventRate,MaxSeen\n" + "".join(f"{t:%b} {t.day:2d} {t:%H:%M:%S},100.00,500.00\n" for t in minutes(datetime(2026, 12, 20, 9, 0, 0), 60))
    log = ep_log("10.0.0.2", minutes(datetime(2026, 12, 18, 0, 0, 0), 3500), 100.0)
    pkg = host_package(EP, log)
    pkg["logs/opt/qradar/support/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep.csv"] = csv_text.encode()
    v = view_of(analyse_idx(_extract_to(tmp_path, mk_tar(tmp_path / "a.tar.gz", pkg))), "2")
    assert v["source_kind"] == "log" and {s["kind"]: s["used"] for s in v["sources"]} == {"csv": False, "log": True}
    assert v["reconciliation"]["status"] == "consistent"


# ----------------------------------------------------------------------------------------------------- GUI data, AI and reports
@pytest.fixture
def analysed(tmp_path, recent_and_old):
    res = analyse_idx(_extract_to(tmp_path, recent_and_old[0]))
    topo = {"nodes": NODES, "excluded": [], "unknown": []}
    hosts = lic_hosts.build(topo, LICENSING, res, BUNDLE.isoformat())
    return res, hosts


def test_host_data_carries_latest_average_peak_period_and_coverage(analysed):
    _, hosts = analysed
    h = next(x for x in hosts["hosts"] if x["host_id"] == "2")["eps_history"]
    assert h["available"] and h["peak"] == 400.0 and h["peak_burst"] is None and h["max_reported"] == 1200.0
    assert h["coverage"] == "high" and h["latest_at"] and h["period"]
    other = next(x for x in hosts["hosts"] if x["host_id"] == "1")["eps_history"]
    assert other["available"] is False                                              # the Console has no log of its own here and gets none of the EP's


def test_the_ai_assistant_states_the_validated_numbers_and_separates_bursts(analysed):
    res, hosts = analysed
    text = "\n".join(engine._host_lines(next(x for x in hosts["hosts"] if x["host_id"] == "2"), {**LICENSING, "hosts": hosts}))
    v = view_of(res, "2")
    assert "3,000 EPS" in text and f"peak {v['peak_observed']:,.1f}" in text and "1,200" in text
    assert "licence purchase" not in text.lower() or "no licence purchase" in text.lower() or "no additional" in text.lower()


def test_pdf_docx_and_pptx_carry_the_same_per_host_figures_as_the_gui(analysed):
    from tests.test_a_hypervisor import _docx_text, _pdf_text, _pptx_text
    from tests.test_a_eps_history import _report_model
    res, _ = analysed
    v = view_of(res, "2")
    m = _report_model(res)
    for name, text in (("pdf", _pdf_text(m)), ("docx", _docx_text(m)), ("pptx", _pptx_text(m))):
        assert "Latest Observed EPS" in text, name
        assert f"{v['peak_observed']:,.1f}" in text or f"{v['peak_observed']:,.0f}" in text, name
        assert "High" in text, name


def test_report_rows_use_the_same_peak_and_period_as_the_view(analysed):
    res, _ = analysed
    v = view_of(res, "2")
    row = next(r for r in eps_report.host_rows(res) if r[0] == v["host"])
    assert eps_report.peak_of(v) == v["peak_observed"]
    assert v["observation"]["span_text"] in " ".join(str(c) for c in row)


def test_the_chart_is_a_png_for_a_series_with_gaps():
    t0 = datetime(2026, 12, 20, 0, 0, 0)
    times = minutes(t0, 40) + minutes(t0 + timedelta(hours=8), 40)
    v = eh.build_view("h", "EC", "ec_ingress", _rows(times, [100.0] * 80), 2026, 12, 1000.0, None, kind="log")
    v = {**v, "assessment": eh.assess(v, licensed=None, pool_free=None, known_peak=None, drops=None)}
    assert any(p.get("gap") for p in v["series"]) and eps_report.chart_png(v)[:4] == b"\x89PNG"


# ----------------------------------------------------------------------------------------------------- existing assessments
def test_a_result_stored_before_the_log_history_is_stale_and_a_current_one_is_not():
    assert eps_refresh.is_stale({"version": 1, "views": []}) and eps_refresh.is_stale({"views": []})
    assert not eps_refresh.is_stale({"version": eh.VERSION, "views": []}) and not eps_refresh.is_stale(None)
