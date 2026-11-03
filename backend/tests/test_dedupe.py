"""Notification deduplication: decisions are made on the impacted object, never on the title alone."""
from __future__ import annotations

from app.analysis import dedupe
from app.analysis import notifications as na
from app.parsers import domain

HOSTS = [{"id": "53", "hostname": "console01.corp", "ip": "10.0.0.1"}, {"id": "54", "hostname": "ep02.corp", "ip": "10.0.0.2"}]
PERF = {
    "console01": {"identity": {"hostname": "console01.corp", "ip": "10.0.0.1"},
                  "df": [{"filesystem": "/dev/mapper/rootrhel-store", "mount": "/store"}, {"filesystem": "/dev/mapper/rootrhel-var_log", "mount": "/var/log"},
                         {"filesystem": "/dev/mapper/rootrhel-root", "mount": "/"}]},
    "ep02": {"identity": {"hostname": "ep02.corp", "ip": "10.0.0.2"},
             "df": [{"filesystem": "/dev/mapper/rootrhel-store", "mount": "/store"}, {"filesystem": "/dev/mapper/rootrhel-root", "mount": "/"}]},
}
APPS = [{"name": "UBA", "app_id": "1201", "host": "10.0.0.1"}, {"name": "Pulse", "app_id": "1202", "host": "10.0.0.1"}]


def ctx(**kw):
    return dedupe.DedupeContext.build(managed_hosts=HOSTS, host_perf=PERF, applications=APPS, **kw)


def notif(i, msg, host=None, ts="2026-01-01T00:00:00", sev="high", status="open", **kw):
    return {"id": str(i), "severity": sev, "severity_source": "payload level", "timestamp": ts, "first_seen": ts, "last_seen": ts, "status": status,
            "message": msg, "raw": msg, "qradar_code": kw.pop("qradar_code", None), "host": host, "host_ip": kw.pop("host_ip", None), "hosts": kw.pop("hosts", []),
            "component": None, "type": None, "low_level_category": None, "count": 1, "occurrences": 1, **kw}


def run(items, c=None):
    res = na.analyse_notifications(items, c or ctx())
    return res


def test_same_host_same_disk_is_deduplicated():
    r = run([notif(1, "Disk capacity threshold exceeded on /store: usage 91% host console01.corp", ts="2026-01-01T00:00:00"),
             notif(2, "Disk capacity threshold exceeded on /store: usage 93% host console01.corp", ts="2026-01-03T00:00:00"),
             notif(3, "Disk capacity threshold exceeded on /store: usage 95% host console01.corp", ts="2026-01-05T00:00:00")])
    assert r["total"] == 1 and r["raw_total"] == 3 and r["hidden_duplicates"] == 2
    g = r["items"][0]
    assert g["occurrence_count"] == 3 and g["is_grouped"] is True
    assert g["first_seen"] == "2026-01-01T00:00:00" and g["last_seen"] == "2026-01-05T00:00:00"
    assert g["id"] == "3"                                    # the latest occurrence represents the group
    assert g["affected"]["filesystem"] == "/store" and g["affected"]["host"] == "console01.corp"
    assert g["dedupe_key"] and g["parent_notification_id"] is None and g["validation"]["validated_against_bundle"] is True


def test_same_notification_different_disk_is_kept_apart():
    r = run([notif(1, "Disk capacity threshold exceeded on /store host console01.corp"),
             notif(2, "Disk capacity threshold exceeded on /var/log host console01.corp")])
    assert r["total"] == 2 and r["hidden_duplicates"] == 0
    assert {g["affected"]["filesystem"] for g in r["items"]} == {"/store", "/var/log"}


def test_same_notification_different_host_is_kept_apart():
    r = run([notif(1, "Disk capacity threshold exceeded on /store host console01.corp"),
             notif(2, "Disk capacity threshold exceeded on /store host ep02.corp")])
    assert r["total"] == 2
    assert {g["affected"]["host"] for g in r["items"]} == {"console01.corp", "ep02.corp"}


def test_host_taken_from_notification_field_and_ip_alias_resolve_to_same_host():
    r = run([notif(1, "Disk capacity threshold exceeded on /store", host="console01.corp"),
             notif(2, "Disk capacity threshold exceeded on /store", host_ip="10.0.0.1"),
             notif(3, "Disk capacity threshold exceeded on /store", host="ep02.corp")])
    assert r["total"] == 2 and sorted(g["occurrence_count"] for g in r["items"]) == [1, 2]


def test_same_component_multiple_dates_is_deduplicated():
    r = run([notif(i, "Auto update failed: unable to install update package QRadar_autoupdate-9.0.rpm version 9.0.1", host="console01.corp",
                   ts=f"2026-02-0{i}T03:00:00", severity="high") for i in range(1, 5)])
    assert r["total"] == 1 and r["items"][0]["occurrence_count"] == 4
    assert r["items"][0]["first_seen"].startswith("2026-02-01") and r["items"][0]["last_seen"].startswith("2026-02-04")
    assert r["items"][0]["dedupe_kind"] == "autoupdate"


def test_auto_update_different_version_or_package_or_host_is_not_merged():
    base = "Auto update failed: unable to install update package {pkg} version {ver}"
    r = run([notif(1, base.format(pkg="QRadar_autoupdate-9.0.rpm", ver="9.0.1"), host="console01.corp"),
             notif(2, base.format(pkg="QRadar_autoupdate-9.0.rpm", ver="9.0.2"), host="console01.corp"),
             notif(3, base.format(pkg="QRadar_dsmupdate-5.0.rpm", ver="9.0.1"), host="console01.corp"),
             notif(4, base.format(pkg="QRadar_autoupdate-9.0.rpm", ver="9.0.1"), host="ep02.corp")])
    assert r["total"] == 4


def test_same_notification_different_application_is_kept_apart():
    r = run([notif(1, "Application UBA (app id 1201) container has restarted", host="console01.corp"),
             notif(2, "Application Pulse (app id 1202) container has restarted", host="console01.corp"),
             notif(3, "Application UBA (app id 1201) container has restarted", host="console01.corp", ts="2026-01-02T00:00:00")])
    assert r["total"] == 2
    by_app = {g["affected"]["application"]: g for g in r["items"]}
    assert by_app["UBA"]["occurrence_count"] == 2 and by_app["Pulse"]["occurrence_count"] == 1


def test_sar_same_host_metric_merges_but_different_metric_does_not():
    r = run([notif(1, "SAR performance warning: iowait on sda exceeded the configured threshold", host="console01.corp"),
             notif(2, "SAR performance warning: iowait on sda exceeded the configured threshold", host="console01.corp", ts="2026-01-02T00:00:00"),
             notif(3, "SAR performance warning: swap usage exceeded the configured threshold", host="console01.corp")])
    assert r["total"] == 2


def test_ambiguous_host_in_logs_is_never_merged():
    c = ctx(log_evidence={})
    msg = "Disk capacity threshold exceeded on /store"
    n1, n2 = notif(1, msg, qradar_code="0000003001"), notif(2, msg, qradar_code="0000003001", ts="2026-01-02T00:00:00")
    c.log_evidence[f"0000003001|{msg}"] = {"hosts": ["10.0.0.1", "10.0.0.2"], "count": 2}
    assert run([n1, n2], c)["total"] == 2


def test_unresolved_entities_fall_back_to_message_signature():
    r = run([notif(1, "Something odd happened at 10:00:01 with 91%"), notif(2, "Something odd happened at 11:30:09 with 95%"),
             notif(3, "A completely different message")])
    assert r["total"] == 2 and max(g["occurrence_count"] for g in r["items"]) == 2


def test_counts_are_unique_and_sorted_by_severity_then_newest():
    r = run([notif(1, "Disk capacity threshold exceeded on /store host console01.corp", sev="critical"),
             notif(2, "Disk capacity threshold exceeded on /store host console01.corp", sev="critical", ts="2026-01-09T00:00:00"),
             notif(3, "Application UBA (app id 1201) container has restarted", host="console01.corp", ts="2026-01-04T00:00:00"),
             notif(4, "Application Pulse (app id 1202) container has restarted", host="console01.corp", ts="2026-01-08T00:00:00")])
    assert r["total"] == 3 and r["raw_total"] == 4 and r["hidden_duplicates"] == 1 and r["occurrence_total"] == 4
    assert sum(r["by_severity"].values()) == r["total"]
    sev = [g["effective_severity"] for g in r["items"]]
    assert sev == sorted(sev, key=dedupe.SEV_ORDER.index)
    same = [g for g in r["items"] if g["effective_severity"] == "high"]
    assert [g["last_seen"] for g in same] == sorted((g["last_seen"] for g in same), reverse=True)


def test_group_status_stays_open_when_any_occurrence_is_open():
    r = run([notif(1, "Disk capacity threshold exceeded on /store host console01.corp", status="open"),
             notif(2, "Disk capacity threshold exceeded on /store host console01.corp", status="closed", ts="2026-01-02T00:00:00")])
    assert r["items"][0]["status"] == "open" and r["open"] == 1


def test_views():
    r = run([notif(1, "Disk capacity threshold exceeded on /store host console01.corp"),
             notif(2, "Disk capacity threshold exceeded on /store host console01.corp", ts="2026-01-02T00:00:00"),
             notif(3, "Application UBA (app id 1201) container has restarted", host="console01.corp")])
    items = r["items"]
    assert len(dedupe.select_view(items, "grouped")) == 2
    assert [g["occurrence_count"] for g in dedupe.select_view(items, "repeated")] == [2]
    assert [g["occurrence_count"] for g in dedupe.select_view(items, "unique")] == [1]
    raw = dedupe.select_view(items, "all")
    assert len(raw) == 3 and {x["id"] for x in raw} == {"1", "2", "3"}
    assert any(x["parent_notification_id"] for x in raw)


def test_log_fallback_keeps_host_and_builds_evidence():
    log = ("Jan  1 10:00:00 console01 [Thread] [NOT:0000003001][10.0.0.1/- -] [-/- -]Disk capacity threshold exceeded on /store\n"
           "Jan  2 10:00:00 console01 [Thread] [NOT:0000003001][10.0.0.2/- -] [-/- -]Disk capacity threshold exceeded on /store\n"
           "Jan  3 10:00:00 console01 [Thread] [NOT:0000003001][10.0.0.2/- -] [-/- -]Disk capacity threshold exceeded on /store\n")
    rows = domain.notification_rows_from_log(log)
    assert len(rows) == 2 and {r["hostip"] for r in rows} == {"10.0.0.1", "10.0.0.2"}
    ev = domain.notification_log_evidence(log)
    (k, v), = ev.items()
    assert sorted(v["hosts"]) == ["10.0.0.1", "10.0.0.2"] and v["count"] == 3 and k.startswith("0000003001|")
    r = run(domain.parse_notifications(rows), ctx(log_evidence=ev))
    assert r["total"] == 2
