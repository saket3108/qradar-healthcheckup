"""Per-host qradar.log / qradar.error parsing on synthetic multi-host get_logs packages (EP, EC and Console in one upload)."""
from datetime import datetime, timezone
from pathlib import Path

from app.parsers import hostlogs
from app.pipeline.collect import FileIndex

REF = datetime(2026, 11, 5, 23, 59, tzinfo=timezone.utc)
PFX = "::ffff:127.0.0.1"


def _line(day, hms, comp, level, msg, thread="main"):
    return f"Nov {day:02d} {hms} {PFX} [{comp}] [{thread}] com.q1labs.core.X: [{level}] [NOT:0000003000][10.0.0.1/- -] [-/- -]{msg}\n"


def _write(root: Path, rel: str, text: str) -> str:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return rel


def _index(root: Path, rels: list[str]) -> FileIndex:
    return FileIndex(root, [{"path": r, "extracted": True, "category": "log"} for r in rels])


def _identity(root, files):
    name = root.split("/")[0].split("_")[1] if root else "console"
    return {"hostname": name, "ip": None, "managed_host_id": None, "console": name == "console"}


def _bundle(tmp_path):
    ep, ec, con = "logs_ep1_20261105_aaaa", "logs_ec1_20261105_bbbb", "logs_console_20261105_cccc"
    rels = []
    # Event Processor: token + hostcontext + backlog errors, EPS, a tomcat-less host
    ep_log = "".join(_line(4, f"10:0{i}:00", "hostcontext.hostcontext", "ERROR", f"Authentication token is invalid for managed host {i}") for i in range(5))
    ep_log += "".join(_line(5, f"11:0{i}:00", "hostcontext.hostcontext", "ERROR", f"Failed to contact deployment service attempt {i}") for i in range(4))
    ep_log += "".join(_line(5, f"12:0{i}:00", "ecs-ep.ecs-ep", "WARN", f"Events dropped because the queue is full ({i})", "Pipe") for i in range(3))
    ep_log += _line(5, "13:00:00", "ecs-ep.ecs-ep", "INFO", "Incoming Event Rate (60s: 4500.50 eps), (300s: 4000.00 eps), (900s: 3900.00 eps).  Max Seen 9000.25 eps.", "EPMonitor-0").replace(
        "com.q1labs.core.X", "com.q1labs.core.EPMonitor")
    rels.append(_write(tmp_path, f"{ep}/var/log/qradar.log", ep_log))
    rels.append(_write(tmp_path, f"{ep}/var/log/qradar.error", ep_log.split("\n")[0] + "\n"))   # same first line: must not double count
    # Event Collector: only a replication error
    rels.append(_write(tmp_path, f"{ec}/var/log/qradar.log", _line(4, "09:00:00", "hostcontext.hostcontext", "ERROR", "Replication of the configuration failed") * 1))
    # Console: postgresql + synchronization + tomcat errors
    con_log = _line(3, "08:00:00", "postgres.postgres", "ERROR", "PSQLException: could not connect to server") \
        + _line(3, "08:01:00", "hostcontext.hostcontext", "ERROR", "Synchronization of managed host failed") \
        + _line(3, "08:02:00", "tomcat.tomcat", "ERROR", "Exception while handling request")
    rels.append(_write(tmp_path, f"{con}/var/log/qradar.log", con_log))
    # tunnel journal on the EP only
    j = "-- Logs begin at Wed 2026-11-04 05:00:00 UTC, end at Thu 2026-11-05 23:00:00 UTC. --\n"
    j += "".join(f"Nov 04 05:{i:02d}:13 host systemd[1]: managed-tunnel@7.service: Failed with result 'resources'.\n" for i in range(6))
    rels.append(_write(tmp_path, f"{ep}/journalctlDump/managed-tunnel@7.service.log", j))
    rels.append(_write(tmp_path, f"{ep}/journalctlDump/tunnel_manager.service.log", "-- Logs begin --\nNov 04 05:00:13 host systemd[1]: Started Tunnel Manager.\n"))
    # EC pipeline CSV
    rels.append(_write(tmp_path, f"{ec}/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec.csv",
                       "Month,Day,Hour,60sRawEventRate,60sPeak,MaxSeen,TotalEcThrottles,60sEcThrottles\nNov,4,10:00:00,100,150,200,0,0\nNov,4,10:01:00,300,320,400,5,2\n"))
    return _index(tmp_path, rels), ep, ec, con


def _collect(tmp_path):
    idx, ep, ec, con = _bundle(tmp_path)
    res = hostlogs.collect_host_logs(idx, [], _identity, REF)
    return res, ep, ec, con


def test_each_host_is_parsed_separately(tmp_path):
    res, ep, ec, con = _collect(tmp_path)
    assert set(res) == {ep, ec, con}
    assert res[ep]["identity"]["hostname"] == "ep1" and res[ec]["identity"]["hostname"] == "ec1"
    assert "token" in res[ep]["categories"] and "token" not in res[ec]["categories"] and "token" not in res[con]["categories"]
    assert "replication" in res[ec]["categories"] and "replication" not in res[ep]["categories"]
    assert {"postgresql", "synchronization", "tomcat"} <= set(res[con]["categories"])


def test_error_categories_and_counts(tmp_path):
    res, ep, *_ = _collect(tmp_path)
    cats = res[ep]["categories"]
    assert cats["token"]["count"] == 5 and cats["token"]["label"] == "Token Errors"
    assert cats["deployment"]["count"] == 4 and cats["deployment"]["errors"] == 4
    assert cats["backlog"]["count"] == 3 and cats["backlog"]["warnings"] == 3
    assert cats["token"]["samples"][0]["message"].startswith("Authentication token is invalid")
    assert res[ep]["levels"]["ERROR"] == 9 and res[ep]["levels"]["WARN"] == 3          # qradar.error duplicate line not counted twice


def test_timestamps_use_bundle_year(tmp_path):
    res, ep, *_ = _collect(tmp_path)
    tok = res[ep]["categories"]["token"]
    assert tok["first"].startswith("2026-11-04T10:00") and tok["last"].startswith("2026-11-04T10:04")
    assert tok["peak_day"] == {"date": "2026-11-04", "count": 5}


def test_eps_from_log_is_per_host(tmp_path):
    res, ep, ec, con = _collect(tmp_path)
    e = res[ep]["eps_log"]
    assert e and e["current"] == 4500.5 and e["peak"] == 9000.25
    assert res[ec]["eps_log"] is None and res[con]["eps_log"] is None


def test_tunnel_failures_from_journal(tmp_path):
    res, ep, ec, _ = _collect(tmp_path)
    t = res[ep]["tunnels"]
    assert t["units"] == 2 and t["failing_units"] == 1 and t["failures"] == 6
    assert "resources" in t["reasons"][0]["reason"]
    assert res[ec]["tunnels"] is None


def test_pipeline_csv_for_event_collector(tmp_path):
    res, _, ec, _ = _collect(tmp_path)
    p = res[ec]["pipeline"]["ecs_ec"]
    assert p["current"] == 300 and p["peak"] >= 400 and p["throttles_total"] == 5


def test_service_and_year_roll_back(tmp_path):
    clock = hostlogs.Clock(datetime(2027, 1, 2, tzinfo=timezone.utc))
    assert clock.at("Dec", "30", "10:00:00").year == 2026 and clock.at("Jan", "1", "10:00:00").year == 2027
    assert hostlogs.service_of("ecs-ec-ingress") == "ecs-ec" and hostlogs.service_of("postgresql-qrd") == "postgres" and hostlogs.service_of("nope") is None


def test_unrelated_files_yield_nothing(tmp_path):
    rels = [_write(tmp_path, "logs_x_20261105_dd/notes.txt", "hello")]
    assert hostlogs.collect_host_logs(_index(tmp_path, rels), [], _identity, REF) == {}
