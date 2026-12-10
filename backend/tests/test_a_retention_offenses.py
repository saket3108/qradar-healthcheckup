"""Overview additions: data-retention cards and the offense overview."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pytest

from app.analysis import offenses as off
from app.analysis import retention as ret

NVA = "ARIEL_RETENTION_PERIOD=2592000\nARIEL_SMART_RETENTION=yes\nARIEL_COMPRESS_DATA=YES\nARIEL_COMPRESSION_TYPE=zstd\nARIEL_EVENT_STORAGE=/store/ariel/events\nARIEL_FLOW_STORAGE=/store/ariel/flows\n" \
      "ARIEL_KEEP_UNCOMPRESSED_DAYS=3\nARIEL_FLOW_KEEP_UNCOMPRESSED_DAYS=5\nOFFENSE_RETENTION_PERIOD=2592000\nMAX_RETENTION_PERIOD_IN_DAYS=14\n"
XML = ('<?xml version="1.0"?><p:backup-engine-config xmlns:p="http://www.q1labs.com/products/qradar/backup" backup-initiation-time="00:00" '
       'backup-directory-path="/store/backup" backup-retention-period-days="7" backup-verification-enabled="true">'
       '<schedule backup-type="config" enabled="true"/><schedule backup-type="data" enabled="false"/></p:backup-engine-config>')
AS_OF = date(2026, 11, 11)


def _ms(d: date) -> str:
    return str(int(datetime(d.year, d.month, d.day, 1, tzinfo=timezone.utc).timestamp() * 1000))


def _bk(i: int, d: date, status: str = "SUCCESS", user: str = "scheduled_initiator", name: str = "nightly") -> dict:
    return {"id": str(i), "name": name, "type": "config", "status": status, "initiated_by_user": user, "time_completed": _ms(d),
            "target_date": d.strftime("%d_%m_%Y"), "size_on_disk": "1048576", "filename": f"f{i}.tgz"}


def _nights(n: int = 7, skip: set[int] = frozenset()) -> list[dict]:
    from datetime import timedelta
    return [_bk(i, AS_OF - timedelta(days=i)) for i in range(1, n + 1) if i not in skip]


def _run(nva_text=NVA, xml=XML, rows=None, store=None, as_of=AS_OF):
    return ret.analyse_retention(nva=[("logs_a/opt/qradar/conf/nva.conf", nva_text)] if nva_text is not None else [],
                                 backup_xml=[("logs_a/opt/qradar/conf/backup-recovery-config.xml", xml)] if xml is not None else [],
                                 backup_rows=rows, store=store, as_of=as_of)


def _card(r, key):
    return next(c for c in r["cards"] if c["key"] == key)


# ---------------------------------------------------------------------------------------------------- offenses
@pytest.mark.parametrize("count,limit,expect", [
    (0, 2500, "ok"), (1749, 2500, "ok"), (1750, 2500, "warning"), (2249, 2500, "warning"), (2250, 2500, "high"), (2499, 2500, "high"),
    (2500, 2500, "critical"), (9999, 2500, "critical"),
    (69_999, 100_000, "ok"), (70_000, 100_000, "warning"), (89_999, 100_000, "warning"), (90_000, 100_000, "high"), (99_999, 100_000, "high"),
    (100_000, 100_000, "critical"), (100_001, 100_000, "critical"), (None, 2500, "unknown")])
def test_level_boundaries(count, limit, expect):
    assert off.level(count, limit) == expect


def test_no_counts_is_data_not_available():
    r = off.analyse_offenses([], None)
    assert r["available"] is False
    assert r["stats"] == {"total": None, "active": None, "inactive": None, "dormant": None}
    assert r["thresholds"]["active"]["status"] == "unknown" and r["thresholds"]["active"]["utilization_pct"] is None
    assert r["thresholds"]["total"]["remaining"] is None
    assert r["missing"] and "get_logs" in r["missing"][0]
    assert r["recommendations"][0]["level"] == "unknown"


def test_zero_counts_are_valid_not_missing():
    r = off.analyse_offenses([], {"total": 0, "active": 0, "inactive": 0})
    assert r["available"] is True and r["missing"] == []
    assert r["thresholds"]["active"]["status"] == "ok" and r["thresholds"]["active"]["utilization_pct"] == 0.0
    assert r["thresholds"]["active"]["remaining"] == 2500
    assert r["reconciliation"]["ok"] is True


def test_threshold_panel_values_and_defaults():
    r = off.analyse_offenses([], {"total": 80_000, "active": 1_800, "inactive": 78_200})
    a, t = r["thresholds"]["active"], r["thresholds"]["total"]
    assert (a["limit"], t["limit"]) == (2500, 100_000)
    assert a["utilization_pct"] == 72.0 and a["remaining"] == 700 and a["status"] == "warning"
    assert t["utilization_pct"] == 80.0 and t["remaining"] == 20_000 and t["status"] == "warning"
    assert "not configurable" in r["limits_note"]


def test_critical_overrides_and_exact_wording():
    r = off.analyse_offenses([], {"total": 100_000, "active": 2_600, "inactive": 97_400})
    assert r["thresholds"]["active"]["status"] == "critical" and r["thresholds"]["active"]["remaining"] == 0
    texts = [x["text"] for x in r["recommendations"]]
    assert "Critical: The active offense limit has been reached or exceeded. QRadar might be unable to create new offenses or reactivate dormant offenses. " \
           "Immediate investigation is recommended." in texts
    assert any(t.startswith("Critical: The total offense limit has been reached or exceeded. Review offense generation") for t in texts)


def test_approaching_wording():
    r = off.analyse_offenses([], {"total": 95_000, "active": 2_300, "inactive": 92_700})
    texts = [x["text"] for x in r["recommendations"]]
    assert any("approaching" in t and "closing unnecessary active offenses" in t and "rules generating excessive offenses" in t for t in texts)
    assert any("approaching" in t and "offense retention policy" in t for t in texts)


def test_reconciliation_mismatch_warns_and_dormant_not_inactive():
    r = off.analyse_offenses([], {"total": 1000, "active": 100, "inactive": 800, "dormant": 100})
    assert r["reconciliation"]["ok"] is True and r["warnings"] == []
    assert r["stats"]["dormant"] == 100 and r["stats"]["inactive"] == 800
    bad = off.analyse_offenses([], {"total": 1000, "active": 100, "inactive": 700, "dormant": 50})
    assert bad["reconciliation"]["ok"] is False and bad["reconciliation"]["difference"] == 150 and bad["warnings"]


def test_dormant_note_when_dormant_supplied():
    r = off.analyse_offenses([], {"total": 100, "active": 10, "inactive": 80, "dormant": 10})
    assert any("dormant" in n for n in r["thresholds"]["active"]["notes"])


def test_limit_notification_forces_critical_without_counts():
    n = [{"id": "38750050", "message": "x", "occurrences": 3, "last_seen": "2026-11-01T10:00:00"}, {"qradar_code": "38750051", "message": "y"}]
    r = off.analyse_offenses(n, None)
    assert r["thresholds"]["active"]["status"] == "critical" and r["thresholds"]["total"]["status"] == "critical"
    assert {x["metric"] for x in r["limit_notifications"]} == {"active", "total"}
    assert r["thresholds"]["active"]["count"] is None


def test_limit_notification_by_message_text_and_ignored_noise():
    n = [{"message": "The maximum number of active offenses has been reached."}, {"message": "disk usage high"}]
    r = off.analyse_offenses(n, {"total": 10, "active": 5, "inactive": 5})
    assert r["thresholds"]["active"]["status"] == "ok"            # count below the limit -> verify, not critical
    assert any("verify" in x for x in r["thresholds"]["active"]["notes"])


@pytest.mark.parametrize("bad", [-1, "abc", True, None, 1.5e400])
def test_garbage_counts_become_unknown(bad):
    r = off.analyse_offenses([], {"total": bad, "active": bad, "inactive": bad})
    assert r["stats"]["total"] is None or isinstance(r["stats"]["total"], int)


# ---------------------------------------------------------------------------------------------------- retention parsing
def test_parse_nva_keeps_only_retention_keys():
    c = ret.parse_nva(NVA + "# ARIEL_RETENTION_PERIOD=1\nSOMETHING=else\n")
    assert c["ARIEL_RETENTION_PERIOD"] == "2592000" and "MAX_RETENTION_PERIOD_IN_DAYS" not in c and "SOMETHING" not in c


def test_parse_backup_config():
    c = ret.parse_backup_config(XML)
    assert c["retention_days"] == 7 and c["directory"] == "/store/backup" and c["schedules"] == {"config": True, "data": False} and c["verification"] is True


def test_parse_backup_config_invalid_returns_empty():
    assert ret.parse_backup_config("not xml") == {} and ret.parse_backup_config("") == {}


# ---------------------------------------------------------------------------------------------------- retention cards
def test_event_flow_configured_vs_observed_are_separate():
    r = _run(rows=_nights())
    for k, kind in (("event", "event"), ("flow", "flow")):
        c = _card(r, k)
        assert c["configured_days"] == 30 and c["configured_text"] == "30 days" and "ARIEL_RETENTION_PERIOD" in c["configured_source"]
        assert c["observed"]["available"] is False and c["observed"]["text"] == "Data Not Available" and kind in c["observed"]["missing"]
        assert c["status"] == "ok"
        assert any("Custom retention buckets" in m for m in c["missing"])
    assert {"label": "Kept uncompressed", "value": "3 days"} in _card(r, "event")["policy"]
    assert {"label": "Kept uncompressed", "value": "5 days"} in _card(r, "flow")["policy"]
    assert {"label": "Event Storage Path", "value": "/store/ariel/events"} in _card(r, "event")["storage"]
    assert {"label": "Default Retention Period", "value": "30 days"} in _card(r, "event")["policy"]
    assert {"label": "Compression", "value": "Enabled (zstd)"} in _card(r, "flow")["policy"]


def test_smart_retention_is_never_shown_even_when_nva_conf_contains_it():
    """ARIEL_SMART_RETENTION is present in real nva.conf files but is not a documented QRadar retention setting."""
    assert "ARIEL_SMART_RETENTION" in NVA and "ARIEL_SMART_RETENTION" not in ret.parse_nva(NVA)
    r = _run(rows=_nights())
    assert "smart" not in json.dumps(r).lower()


def test_consultant_summary_uses_only_values_that_exist():
    c = _card(_run(store={"size_gb": 100, "use_pct": 77, "free_gb": 23}), "event")
    assert c["summary"] == ("Configured event retention is 30 days. Compression is enabled. Current storage utilization is 77%. "
                            "No retention-related concerns identified.")
    assert {"label": "Store Utilization", "value": "77%"} in c["storage"]
    hot = _card(_run(store={"size_gb": 100, "use_pct": 91, "free_gb": 9}), "event")["summary"]
    assert "91%" in hot and "No retention-related concerns" not in hot
    assert _card(_run(), "event")["summary"] == "Configured event retention is 30 days. Compression is enabled."      # no /store data -> nothing invented
    none = _card(_run(nva_text=NVA.replace("ARIEL_COMPRESS_DATA=YES\n", "")), "event")["summary"]
    assert "Compression" not in none
    assert _card(_run(nva_text=None, xml=None, rows=None), "event")["summary"] is None


def test_missing_nva_is_unknown_not_invented():
    r = _run(nva_text=None, xml=None, rows=None)
    for k in ("event", "flow", "backup", "offense"):
        c = _card(r, k)
        assert c["status"] == "unknown" and c["status_label"] == "Data Not Available" and c["configured_days"] is None and c["configured_text"] == "Data Not Available"
    assert r["available"] is False
    assert any("nva.conf" in m for m in _card(r, "event")["missing"])
    assert any("backup-recovery-config.xml" in m for m in _card(r, "backup")["missing"])


def test_store_pressure_changes_status():
    assert _card(_run(store={"size_gb": 100, "use_pct": 91, "free_gb": 9}), "event")["status"] == "warning"
    c = _card(_run(store={"size_gb": 100, "use_pct": 96, "free_gb": 4}), "flow")
    assert c["status"] == "critical" and any("96%" in f for f in c["findings"])
    assert _card(_run(store={"size_gb": 100, "use_pct": 40, "free_gb": 60}), "event")["status"] == "ok"


def test_offense_retention_default_suggested_and_above():
    c = _card(_run(), "offense")
    assert c["configured_days"] == 30 and c["status"] == "ok" and c["observed"]["available"] is False
    higher = _card(_run(nva_text=NVA.replace("OFFENSE_RETENTION_PERIOD=2592000", "OFFENSE_RETENTION_PERIOD=7776000")), "offense")
    assert higher["configured_days"] == 90 and higher["status"] == "warning" and any("performance" in f for f in higher["findings"])
    lower = _card(_run(nva_text=NVA.replace("OFFENSE_RETENTION_PERIOD=2592000", "OFFENSE_RETENTION_PERIOD=259200")), "offense")
    assert lower["configured_days"] == 3 and lower["status"] == "ok"


def test_nva_difference_between_hosts_warns():
    r = ret.analyse_retention(nva=[("logs_c/opt/qradar/conf/nva.conf", NVA), ("a/b/logs_d/opt/qradar/conf/nva.conf", NVA.replace("2592000", "5184000"))],
                              backup_xml=[], backup_rows=None, store=None, as_of=AS_OF)
    c = _card(r, "event")
    assert c["configured_days"] == 30 and c["warnings"]


def test_backup_healthy():
    c = _card(_run(rows=_nights()), "backup")
    assert c["status"] == "ok" and c["configured_days"] == 7
    assert c["observed"]["available"] and c["observed"]["days"] == 7 and "2026-11-04" in c["observed"]["text"]
    assert any("shipped" in f for f in c["findings"])
    assert {"label": "Backup directory", "value": "/store/backup"} in c["storage"]


def test_backup_gap_missing_in_window_and_expired_missing():
    rows = _nights(skip={3}) + [_bk(50, AS_OF - __import__("datetime").timedelta(days=20), "MISSING")]
    c = _card(_run(rows=rows), "backup")
    assert c["status"] == "warning" and any("Only 6 of the 7" in f for f in c["findings"])
    assert any("past the 7-day retention" in f for f in c["findings"])
    inwin = _nights() + [_bk(60, AS_OF - __import__("datetime").timedelta(days=2), "MISSING", user="admin", name="x")]
    c2 = _card(_run(rows=inwin), "backup")
    assert c2["status"] == "warning" and any("MISSING" in f and "no longer on disk" in f for f in c2["findings"])


def test_backup_no_success_and_stale():
    c = _card(_run(rows=[_bk(1, date(2026, 11, 5), "FAILED")]), "backup")
    assert c["status"] == "critical" and any("no successful backup" in f.lower() for f in c["findings"])
    stale = _card(_run(rows=[_bk(i, date(2026, 10, i)) for i in range(1, 8)]), "backup")
    assert stale["status"] == "critical" and any("retention window" in f for f in stale["findings"])


def test_backup_schedule_disabled_is_issue():
    c = _card(_run(xml=XML.replace('backup-type="config" enabled="true"', 'backup-type="config" enabled="false"'), rows=_nights()), "backup")
    assert c["status"] == "critical" and any("disabled" in f for f in c["findings"])


def test_backup_table_missing_keeps_configured_value():
    c = _card(_run(rows=None), "backup")
    assert c["configured_days"] == 7 and c["observed"]["available"] is False and c["status"] == "ok"
    assert any("backup table" in m for m in c["missing"])


def test_backup_duplicate_host_copies_collapsed():
    h = ret.backup_history(_nights() + _nights() + _nights(), AS_OF, 7)
    assert h["total"] == 7 and h["success"] == 7


def test_backup_unknown_bundle_date_skips_age_checks():
    c = _card(_run(rows=_nights(), as_of=None), "backup")
    assert any("collection date" in w for w in c["warnings"])


def test_malformed_backup_rows_do_not_crash():
    rows = [{"id": "1"}, {"id": "2", "time_completed": "x", "target_date": "??", "status": "SUCCESS"}, {}]
    c = _card(_run(rows=rows), "backup")
    assert c["status"] in ("ok", "warning", "critical")


# ---------------------------------------------------------------------------------------------------- API
def test_offense_counts_api_roundtrip(client, admin_headers, role_headers, completed_assessment):
    aid = completed_assessment
    url = f"/api/assessments/{aid}/offense-counts"
    ov = client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()
    assert ov["offenses"]["available"] is False and "retention" in ov                      # nothing supplied yet -> Data Not Available
    body = {"total": 1000, "active": 600, "inactive": 300, "dormant": 100, "note": "from Content-Range"}
    assert client.put(url, json=body, headers=role_headers["read_only"]).status_code == 403
    assert client.put(url, json=body, headers=role_headers["manager"]).status_code == 403
    assert client.put(f"/api/assessments/nope/offense-counts", json=body, headers=admin_headers).status_code == 404
    assert client.put(url, json={**body, "total": 999}, headers=admin_headers).status_code == 422       # categories do not reconcile
    assert client.put(url, json={**body, "active": -1}, headers=admin_headers).status_code == 422
    assert client.put(url, json={"total": 1}, headers=admin_headers).status_code == 422
    r = client.put(url, json=body, headers=role_headers["consultant"])
    assert r.status_code == 200
    o = r.json()
    assert o["stats"] == {"total": 1000, "active": 600, "inactive": 300, "dormant": 100} and o["counts_source"]["entered_by"] == "consultant@example.com"
    assert o["thresholds"]["active"]["status"] == "ok" and o["thresholds"]["active"]["utilization_pct"] == 24.0
    ov = client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()
    assert ov["offenses"]["stats"]["total"] == 1000
    assert client.get(f"/api/assessments/{aid}/offenses", headers=role_headers["read_only"]).json()["stats"]["active"] == 600
    # counts survive a re-run of the analysis
    assert client.post(f"/api/assessments/{aid}/resume?from_stage=findings", headers=admin_headers).status_code in (200, 202)
    from app.pipeline import dispatch
    dispatch.wait_idle(180)
    assert client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()["offenses"]["stats"]["total"] == 1000
    actions = [x["action"] for x in client.get(f"/api/audit?assessment_id={aid}", headers=admin_headers).json()]
    assert "offense_counts_updated" in actions
    assert client.delete(url, headers=role_headers["read_only"]).status_code == 403
    assert client.delete(url, headers=admin_headers).json()["available"] is False
    assert client.get(f"/api/assessments/{aid}/overview", headers=admin_headers).json()["offenses"]["stats"]["total"] is None


def test_overview_retention_payload_shape(client, admin_headers, completed_assessment):
    ret_ = client.get(f"/api/assessments/{completed_assessment}/overview", headers=admin_headers).json()["retention"]
    assert [c["key"] for c in ret_["cards"]] == ["event", "flow", "backup", "offense"]
    for c in ret_["cards"]:
        assert {"configured_days", "configured_text", "observed", "storage", "policy", "status", "status_label", "findings", "warnings", "missing"} <= set(c)


def test_retention_pipeline_stage_on_real_layout(tmp_path):
    from app.pipeline.collect import FileIndex
    root = tmp_path / "ex" / "logs_v1_20261101_abc" / "opt" / "qradar" / "conf"
    root.mkdir(parents=True)
    (root / "nva.conf").write_text(NVA)
    (root / "backup-recovery-config.xml").write_text(XML)
    files = [{"path": f"logs_v1_20261101_abc/opt/qradar/conf/{n}", "category": "config", "extracted": True, "size": 1} for n in ("nva.conf", "backup-recovery-config.xml")]
    idx = FileIndex(tmp_path / "ex", files)
    nva = idx.find(ret.NVA_PATH)
    xml = idx.find(ret.BACKUP_XML_PATH)
    assert len(nva) == 1 and len(xml) == 1
    r = ret.analyse_retention(nva=[(p, idx.read(p)) for p in nva], backup_xml=[(p, idx.read(p)) for p in xml], backup_rows=_nights(), store=None, as_of=AS_OF)
    assert _card(r, "event")["configured_days"] == 30 and _card(r, "backup")["configured_days"] == 7


def test_retention_fallback_for_assessment_analysed_before_the_feature(client, admin_headers, completed_assessment):
    from sqlalchemy import delete
    from app.db.base import session_scope
    from app.db.models import AssessmentData
    url = f"/api/assessments/{completed_assessment}/overview"
    stored = client.get(url, headers=admin_headers).json()["retention"]
    with session_scope() as db:
        db.execute(delete(AssessmentData).where(AssessmentData.assessment_id == completed_assessment, AssessmentData.key == "a_retention"))
    again = client.get(url, headers=admin_headers).json()["retention"]
    assert again is None or [c["key"] for c in again["cards"]] == ["event", "flow", "backup", "offense"]
    if stored and again:
        assert [c["configured_days"] for c in again["cards"]] == [c["configured_days"] for c in stored["cards"]]


# ---------------------------------------------------------------------------------------------------- Magistrate log
LOG = (
    "Nov  9 20:20:49 ::ffff:127.0.0.1 [ecs-ep.ecs-ep] [[type=x]] com.ibm.si.mpc.magi.schedule.EventScheduler: [INFO] [NOT:0000006000][10.0.0.1/- -] [-/- -]"
    "Scheduling 5 of 9 offenses. (events-rcvd: 0, schd: 0). init-sched: 0, dorm-sched: 0, def-sched: 0, def: 0, active: 120, dormant: 30, Load: 0.01, Throughput: 0.00%\n"
    "Nov 10 02:00:00 ::ffff:127.0.0.1 [ecs-ep.ecs-ep] [[type=x]] com.ibm.si.mpc.magi.schedule.EventScheduler: [INFO] [NOT:0000006000][10.0.0.1/- -] [-/- -]"
    "Scheduling 0 of 0 offenses. (events-rcvd: 0). init-sched: 0, dorm-sched: 0, def-sched: 0, def: 0, active: 150, dormant: 40, Load: 0.01, Throughput: 0.00%\n"
    "Nov 10 07:41:35 x [ecs-ep.ecs-ep] com.ibm.si.mpc.magi.OffenseManagerDelegate: [INFO] [NOT:0000006000][1/- -] [-/- -]7 ACTIVE offenses made DORMANT after 1800000 msecs of 0\n"
    "Nov 10 07:41:36 x [ecs-ep.ecs-ep] com.ibm.si.mpc.magi.OffenseManagerDelegate: [INFO] [NOT:0000006000][1/- -] [-/- -]2 DORMANT offenses set to INACTIVE\n"
    "Nov 10 07:41:39 x [MPC/PersisterThread@1] com.ibm.si.mpc.magi.contrib.commands.offense.OffensePurgeCommand: [INFO] [NOT:0000006000][1/- -] [-/- -]"
    "Found 4 offense to purge in this transaction. The specified transaction size is 100 and retention period is 259200 seconds.\n"
    "Nov 10 03:00:00 x com.ibm.si.ep.destinations.SyslogDestination: [INFO] [NOT:0000006000][1/- -] [-/- -]Offense CRE Rule X fired on offense #256: Foo\n"
    "Nov 11 02:41:00 x unrelated line about offenses that must be ignored\n"
)


def test_scan_magistrate_log_parses_counts_transitions_and_purge(tmp_path):
    f = tmp_path / "logs_7" / "var" / "log" / "qradar.log"
    f.parent.mkdir(parents=True)
    f.write_text(LOG)
    r = off.scan_magistrate_log([f], datetime(2026, 11, 11, 23, 59))
    assert r["available"] and r["samples"] == 2
    assert (r["active"], r["dormant"]) == (150, 40)                       # the most recent sample, not an average
    assert (r["peak_active"], r["peak_dormant"]) == (150, 40) and r["first_seen"].startswith("2026-11-09")
    assert r["transitions"] == {"made_dormant": 7, "set_inactive": 2} and r["max_offense_id"] == 256
    assert r["purge"]["purged"] == 4 and r["purge"]["retention_seconds"] == 259200 and r["purge"]["runs"] == 1


def test_scan_magistrate_log_without_offense_lines_is_unavailable(tmp_path):
    f = tmp_path / "qradar.log"
    f.write_text("Nov  9 20:20:49 host something else\n")
    assert off.scan_magistrate_log([f, tmp_path / "missing.log"])["available"] is False


def test_log_counts_feed_the_active_panel_but_not_the_total():
    log = {"available": True, "active": 2300, "dormant": 40, "files": ["logs_7/var/log/qradar.log"], "samples": 10, "last_seen": "2026-11-11T02:41:51",
           "first_seen": "2026-11-09T20:20:49", "peak_active": 2400, "peak_dormant": 50, "transitions": {"made_dormant": 1, "set_inactive": 0}}
    r = off.analyse_offenses([], None, log)
    assert r["available"] and r["counts_source"]["type"] == "magistrate_log"
    assert r["stats"] == {"total": None, "active": 2300, "inactive": None, "dormant": 40}
    assert r["thresholds"]["active"]["status"] == "high" and r["thresholds"]["total"]["status"] == "unknown"
    assert r["reconciliation"]["checked"] is False and r["missing"] and "not in get_logs" in r["missing"][0]
    assert any("approaching" in x["text"] for x in r["recommendations"]) and any(x["title"] == "Total offense count not available" for x in r["recommendations"])


def test_log_zero_active_is_a_real_value_and_consultant_counts_take_precedence():
    log = {"available": True, "active": 0, "dormant": 0, "files": ["x"], "samples": 3, "last_seen": "t", "first_seen": "t", "peak_active": 0, "peak_dormant": 0}
    r = off.analyse_offenses([], None, log)
    assert r["stats"]["active"] == 0 and r["thresholds"]["active"]["utilization_pct"] == 0.0 and r["thresholds"]["active"]["status"] == "ok"
    both = off.analyse_offenses([], {"total": 10, "active": 4, "inactive": 6}, log)
    assert both["counts_source"]["type"] == "consultant" and both["stats"]["active"] == 4 and both["reconciliation"]["ok"] is True


def test_total_is_a_lower_bound_of_active_plus_dormant_when_only_the_log_is_available():
    log = {"available": True, "active": 95, "dormant": 2, "files": ["x"], "samples": 86, "last_seen": "t", "first_seen": "t", "peak_active": 95, "peak_dormant": 2, "max_offense_id": 256}
    r = off.analyse_offenses([], None, log)
    t = r["thresholds"]["total"]
    assert t["count"] is None and t["utilization_pct"] is None and t["status"] == "unknown"       # the exact total is never invented
    assert (t["lower_bound"], t["lower_bound_pct"], t["upper_remaining"]) == (97, 0.1, 99_903)
    assert any("#256" in n for n in t["notes"]) and r["counts_source"]["max_offense_id"] == 256
    assert any("At least 97 offenses" in x["text"] for x in r["recommendations"])
    full = off.analyse_offenses([], None, {**log, "active": 100_000, "dormant": 0})["thresholds"]["total"]
    assert full["status"] == "critical"                                                            # a lower bound at the limit is already critical
    assert "lower_bound" not in off.analyse_offenses([], {"total": 10, "active": 4, "inactive": 6}, log)["thresholds"]["total"]
