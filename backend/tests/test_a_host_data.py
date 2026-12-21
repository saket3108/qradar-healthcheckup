"""Per-host data availability of the Licensing host selector (app.analysis.host_data): get_logs uploaded / EPS history / licence data."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.analysis import eps_history as eh
from app.analysis import host_data as hd
from app.parsers import hostlogs
from app.pipeline.collect import FileIndex, _resolve_identity, host_identity

BD = datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc)


def node(i, name, role, ip=None, perf_key=None):
    return {"id": str(i), "hostname": name, "ip": ip or f"10.0.0.{i}", "role": role, "perf_key": perf_key}


def pool(i, name, eps=1000.0, fpm=0.0):
    return {"managed_host_id": str(i), "hostname": name, "allocated_eps": eps, "allocated_fpm": fpm}


def pkg(name=None, ip=None, mh=None, console=False):
    return {"identity": {"hostname": name, "ip": ip, "managed_host_id": mh, "console": console}}


def views(*names):
    return {"available": True, "views": [{"key": n, "host": n} for n in names] + [{"key": "environment", "host": "Environment"}]}


def by(res):
    return {h["hostname"]: h for h in res["hosts"]}


NODES = [node(53, "Console01", "Console", perf_key="console"), node(54, "EP01", "EP"), node(55, "EP02", "EP"), node(56, "EP03", "EP"), node(57, "EC01", "EC")]
POOL = [pool(i, n) for i, n in ((53, "Console01"), (54, "EP01"), (55, "EP02"), (56, "EP03"), (57, "EC01"))]
LIC = {"pool": POOL}


# ---------------------------------------------------------------------------- the three states
def test_console_only_upload():
    r = by(hd.build(NODES, {"console": pkg("Console01", console=True)}, {"console": pkg("Console01", console=True)}, views("Console01"), LIC))
    assert (r["Console01"]["data_status"], r["Console01"]["indicator"]) == ("COMPLETE", "green")
    for n in ("EP01", "EP02", "EP03", "EC01"):
        assert (r[n]["data_status"], r[n]["indicator"], r[n]["get_logs_uploaded"]) == ("DEPLOYMENT_ONLY", "gray", False)
        assert r[n]["reason"] == "Host-specific get_logs were not uploaded for this assessment."
        assert r[n]["eps_view_key"] is None and r[n]["eps_history_available"] is False


def test_console_and_event_processor_upload():
    logs = {"console": pkg("Console01", console=True), "logs_EP01_20261130_aa": pkg("EP01", "10.0.0.54")}
    r = by(hd.build(NODES, logs, {}, views("Console01", "EP01"), LIC))
    assert r["Console01"]["indicator"] == r["EP01"]["indicator"] == "green"
    assert r["EP02"]["indicator"] == r["EP03"]["indicator"] == r["EC01"]["indicator"] == "gray"


def test_multiple_managed_host_uploads_with_and_without_eps_history():
    logs = {"console": pkg("Console01", console=True), "logs_EP01_1": pkg("EP01"), "logs_EP02_2": pkg("EP02")}
    r = by(hd.build(NODES, logs, {}, views("Console01", "EP01"), LIC))           # EP02 uploaded but has no pipeline history
    assert [r[n]["indicator"] for n in ("Console01", "EP01", "EP02", "EP03")] == ["green", "green", "amber", "gray"]
    assert r["EP02"]["data_status"] == "PARTIAL" and r["EP02"]["get_logs_uploaded"] is True and r["EP02"]["eps_history_available"] is False
    assert "contain no usable pipeline EPS history" in r["EP02"]["reason"]
    assert r["EP01"]["eps_view_key"] == "EP01" and r["EP02"]["eps_view_key"] is None            # EP02 is never given EP01's graph


def test_uploaded_package_without_eps_history_is_amber():
    r = by(hd.build(NODES, {"console": pkg("Console01", console=True)}, {}, {"available": False, "views": []}, LIC))
    assert (r["Console01"]["data_status"], r["Console01"]["indicator"]) == ("PARTIAL", "amber")


def test_host_discovered_only_from_deployment_is_never_assumed_uploaded():
    r = hd.build(NODES, {}, {}, None, LIC)
    assert {h["indicator"] for h in r["hosts"]} == {"gray"} and r["summary"]["deployment_only"] == 5
    assert all(h["get_logs_uploaded"] is False for h in r["hosts"])


def test_licence_data_is_independent_of_package_and_eps_history():
    r = by(hd.build(NODES, {}, {}, None, {"pool": [pool(54, "EP01", 1500.0, 200.0)]}))
    assert r["EP01"]["license_data_available"] is True and (r["EP01"]["allocated_eps"], r["EP01"]["allocated_fpm"]) == (1500.0, 200.0)
    assert r["EP01"]["data_status"] == "DEPLOYMENT_ONLY"                       # allocation known, but still no host package
    assert r["EP02"]["license_data_available"] is False and r["EP02"]["allocated_eps"] is None


# ---------------------------------------------------------------------------- identity validation
def test_package_is_correlated_by_managed_host_id_not_by_name():
    r = by(hd.build(NODES, {"x": pkg("some-other-name", "192.168.9.9", mh="55")}, {}, views("EP02"), LIC))
    assert r["EP02"]["data_status"] == "COMPLETE" and r["EP02"]["package"]["validated_by"] == "managed host id"


def test_package_is_correlated_by_ip_when_name_differs():
    r = hd.build(NODES, {"x": pkg("renamed", "10.0.0.55")}, {}, None, LIC)
    assert by(r)["EP02"]["get_logs_uploaded"] is True and r["packages"][0]["validated_by"] == "ip address"


def test_performance_mapping_of_the_node_is_reused():
    r = by(hd.build(NODES, {"console": pkg()}, {}, None, LIC))                  # no identity at all, but the Performance tab mapped this root
    assert r["Console01"]["package"]["validated_by"] == "performance mapping"


def test_duplicate_hostnames_are_not_merged_nor_guessed():
    dn = [node(60, "ep", "EP", "10.1.0.1"), node(61, "EP", "EP", "10.1.0.2"), node(62, "ec", "EC", "10.1.0.3")]
    res = hd.build(dn, {"logs_ep_1": pkg("ep")}, {}, views("ep"), {"pool": []})
    r = {h["host_id"]: h for h in res["hosts"]}
    assert len(res["hosts"]) == 3 and len({h["host_id"] for h in res["hosts"]}) == 3        # one entry per stable id
    for i in ("60", "61"):                                                                   # EPS view named "ep" cannot be attributed to either
        assert r[i]["eps_history_available"] in (None, False) and r[i]["eps_view_key"] is None
        assert r[i]["data_status"] in ("UNKNOWN", "DEPLOYMENT_ONLY")
    assert r["60"]["data_status"] == "UNKNOWN" and "share this host name" in r["60"]["reason"]
    assert r["62"]["data_status"] in ("UNKNOWN", "DEPLOYMENT_ONLY")


def test_ip_disambiguates_duplicate_names():
    dn = [node(60, "ep", "EP", "10.1.0.1"), node(61, "ep", "EP", "10.1.0.2")]
    r = {h["host_id"]: h for h in hd.build(dn, {"a": pkg("ep", "10.1.0.2")}, {}, None, {})["hosts"]}
    assert r["61"]["get_logs_uploaded"] is True and r["61"]["package"]["validated_by"] == "ip address"
    assert r["60"]["get_logs_uploaded"] is False                                              # the other "ep" is certainly not it


def test_package_without_identifiers_makes_every_host_uncertain_not_absent():
    res = hd.build(NODES, {"mystery": pkg()}, {}, None, LIC)
    assert res["unassigned_packages"] == 1
    assert {h["data_status"] for h in res["hosts"]} == {"UNKNOWN"}
    assert all(h["get_logs_uploaded"] is None for h in res["hosts"])                          # never claims "not uploaded"
    assert all("could not be attributed" in h["reason"] for h in res["hosts"])


def test_package_of_a_removed_host_does_not_make_active_hosts_unknown():
    res = hd.build(NODES, {"logs_old_1": pkg("decommissioned", "172.16.0.9")}, {}, None, LIC)
    assert {h["data_status"] for h in res["hosts"]} == {"DEPLOYMENT_ONLY"}


def test_missing_host_identifiers_in_deployment_do_not_crash():
    odd = [{"id": "70", "hostname": None, "ip": None, "role": "EP"}, {"id": None, "hostname": "x", "role": "EP"}]
    res = hd.build(odd, {"a": pkg("zzz")}, {}, views("70"), {"pool": [{"managed_host_id": None, "hostname": None, "allocated_eps": 5.0}]})
    assert [h["host_id"] for h in res["hosts"]] == ["70"]                                       # a node without an id cannot be selected, so it is dropped
    assert res["hosts"][0]["hostname"] is None and res["hosts"][0]["eps_view_key"] == "70"


def test_empty_inputs():
    assert hd.build(None, None, None, None, None)["hosts"] == []
    assert hd.build([], {}, {}, {}, {})["summary"]["total"] == 0


# ---------------------------------------------------------------------------- uploads change the result (reprocessing, future packages, other assessments)
def test_adding_a_package_changes_the_indicator_and_other_assessments_are_unaffected():
    before = by(hd.build(NODES, {"console": pkg("Console01", console=True)}, {}, views("Console01"), LIC))
    after = by(hd.build(NODES, {"console": pkg("Console01", console=True), "logs_EP02_2": pkg("EP02")}, {}, views("Console01", "EP02"), LIC))
    other = by(hd.build(NODES, {"console": pkg("Console01", console=True)}, {}, views("Console01"), LIC))
    assert before["EP02"]["indicator"] == "gray" and after["EP02"]["indicator"] == "green"
    assert other == before                                                                     # pure function of THIS assessment's stored data


def test_selection_ids_are_stable_and_unique_and_ordering_is_deterministic():
    a, b = hd.build(NODES, {}, {}, None, LIC), hd.build(list(reversed(NODES)), {}, {}, None, LIC)
    assert [h["host_id"] for h in a["hosts"]] == [h["host_id"] for h in b["hosts"]]
    assert a["hosts"][0]["role"] == "Console" and len({h["host_id"] for h in a["hosts"]}) == 5


def test_outdated_detection():
    assert hd.outdated(None) and hd.outdated({"revision": 0}) and not hd.outdated({"revision": hd.REVISION})


# ---------------------------------------------------------------------------- end to end: real nested packages through the real correlation code
def _w(root: Path, rel: str, text: str) -> str:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return rel


def _csv(rate: float) -> str:
    return "Month,Day,Hour,60sRawEventRate,60sPeak,MaxSeen,LicenseThreshold\n" + "".join(f"Nov,29,12:{m:02d}:00,{rate},{rate + 5},{rate + 50},1000\n" for m in range(0, 20))


def _run(tmp_path, packages: dict[str, float | None]):
    """Console tree + one nested logs_<host>_... package per entry; value = pipeline EPS rate (None = package without pipeline files)."""
    rels = [_w(tmp_path, "var/log/qradar.log", "Nov 29 12:00:00 ::ffff:127.0.0.1 [hostcontext.hostcontext] [main] x: [INFO] [NOT:0000003000][-/- -] [-/- -]ok\n"),
            _w(tmp_path, "pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec_ingress.csv", _csv(100))]
    for host, rate in packages.items():
        d = f"logs_{host}_20261130_ab{len(rels)}"
        rels.append(_w(tmp_path, f"{d}/var/log/qradar.log", "Nov 29 12:00:00 ::ffff:127.0.0.1 [hostcontext.hostcontext] [main] x: [INFO] [NOT:0000003000][-/- -] [-/- -]ok\n"))
        if rate is not None:
            rels.append(_w(tmp_path, f"{d}/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec_ingress.csv", _csv(rate)))
    idx = FileIndex(tmp_path, [{"path": r, "extracted": True, "category": "log"} for r in rels])
    mh = [{"id": n["id"], "hostname": n["hostname"], "ip": n["ip"], "status": "Active", "isconsole": "t" if n["role"] == "Console" else "f"} for n in NODES]
    logs = hostlogs.collect_host_logs(idx, [], lambda root, files: _resolve_identity(root, host_identity(idx, root or None, files), mh, 3), BD)
    rows = eh.collect_rows(idx, NODES)
    ev = eh.analyse(rows, nodes=NODES, licensing={"eps": {"allocated": 5000}, "pool": POOL}, capacity=None, bundle_dt=BD)
    return by(hd.build(NODES, logs, {}, ev, LIC)), ev


def test_end_to_end_console_only(tmp_path):
    r, ev = _run(tmp_path, {})
    assert r["Console01"]["indicator"] == "green" and {r[n]["indicator"] for n in ("EP01", "EP02", "EP03", "EC01")} == {"gray"}
    assert [v["key"] for v in ev["views"] if v["key"] != "environment"] == ["Console01"]


def test_end_to_end_console_ep_and_uploaded_package_without_history(tmp_path):
    r, ev = _run(tmp_path, {"EP01": 300.0, "EP02": None})
    assert [r[n]["indicator"] for n in ("Console01", "EP01", "EP02", "EP03", "EC01")] == ["green", "green", "amber", "gray", "gray"]
    v = {x["key"]: x for x in ev["views"]}
    assert v["EP01"]["average"] == pytest.approx(300) and v["Console01"]["average"] == pytest.approx(100)    # each host keeps its own samples
    assert "EP02" not in v and r["EP02"]["eps_view_key"] is None


def test_end_to_end_future_upload_updates_the_indicator(tmp_path):
    first, _ = _run(tmp_path / "a", {"EP01": 300.0})
    later, _ = _run(tmp_path / "b", {"EP01": 300.0, "EC01": 80.0, "EP03": 55.0})
    assert first["EC01"]["indicator"] == "gray" and later["EC01"]["indicator"] == "green" and later["EP03"]["indicator"] == "green" and first["EP02"]["indicator"] == later["EP02"]["indicator"] == "gray"


# ---------------------------------------------------------------------------- API
def test_licensing_endpoint_returns_host_data(client, admin_headers, completed_assessment):
    r = client.get(f"/api/assessments/{completed_assessment}/licensing", headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    h = body["host_data"]
    assert h["revision"] == hd.REVISION and h["summary"]["total"] == len(h["hosts"]) > 0
    assert len({x["host_id"] for x in h["hosts"]}) == len(h["hosts"])
    assert all(x["data_status"] in ("COMPLETE", "PARTIAL", "DEPLOYMENT_ONLY", "UNKNOWN") for x in h["hosts"])
    assert "licensing" in body and "eps_history" in body
    for x in h["hosts"]:                                                                    # the model never contradicts the EPS payload it ships with
        keys = {v["key"] for v in (body["eps_history"] or {}).get("views", [])}
        assert x["eps_history_available"] == (x["eps_view_key"] in keys) if x["eps_history_available"] is not None else True
        if x["get_logs_uploaded"] is False:
            assert not x["eps_history_available"] and x["eps_view_key"] is None


def test_licensing_endpoint_requires_auth(client, completed_assessment):
    assert client.get(f"/api/assessments/{completed_assessment}/licensing").status_code in (401, 403)
