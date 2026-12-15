"""EPS and infrastructure capacity planning: utilisation, licence decisions, bursts, collectors, processors, storage / retention forecast, units, reports."""
from __future__ import annotations

import pytest

from app.analysis import capacity as cap
from app.analysis import capacity_storage as cs
from app.analysis import eps_pipeline as ep
from app.analysis import storage_layout as sl

GIB = 1024 ** 3


# ------------------------------------------------------------------------------------------------ utilisation
def test_utilisation_is_observed_over_allocated():
    assert cap.pct(160, 1000) == 16.0
    assert cap.pct(625, 1000) == 62.5
    assert cap.pct(None, 1000) is None and cap.pct(5, 0) is None and cap.pct(5, None) is None


def test_percentile_needs_enough_samples_and_time():
    rows = [{"ts": __import__("datetime").datetime(2026, 12, 1, 3, 50, i), "raw": {"60sEventRate": str(i)}} for i in range(25)]
    st = ep.stage_stats(rows, "ep")
    assert st["p95"] is None and "not computed" in st["p95_reason"]            # 25 samples over 24 s is not a day of history
    assert st["samples"] == 25 and st["average"] == 12.0 and st["peak"] == 24.0
    assert ep.percentile(list(range(1, 101)), 95) == 95 and ep.percentile([], 95) is None


def test_percentile_computed_when_window_is_long_enough():
    from datetime import datetime, timedelta
    rows = [{"ts": datetime(2026, 12, 1) + timedelta(minutes=5 * i), "raw": {"60sEventRate": str(i)}} for i in range(60)]
    st = ep.stage_stats(rows, "ep")
    assert st["window_hours"] >= 1 and st["p95"] == 56.0


def test_stage_peak_uses_max_seen_column():
    from datetime import datetime
    rows = [{"ts": datetime(2026, 12, 1, 3, 50, 0), "raw": {"60sRawEventRate": "100", "60sPeak": "150", "MaxSeen": "791.58"}}]
    assert ep.stage_stats(rows, "ec")["peak"] == 791.58


# ------------------------------------------------------------------------------------------------ licence decision engine
def test_scenario_a_pool_available_redistribute_first():
    d = cap.licence_decision(allocated=20000, avg=15000, peak=22000, pool_free=10000, other_headroom=None, recurring=True, licence_drops=True)
    assert d["class"] == cap.INCORRECT_ALLOCATION and d["scenario"] == "A" and not d["recommend_licence_review"]


def test_scenario_b_needs_recurring_and_drops():
    base = dict(allocated=20000, avg=15000, peak=24000, pool_free=0, other_headroom=None)
    yes = cap.licence_decision(**base, recurring=True, licence_drops=True)
    assert yes["class"] == cap.LICENSE_SHORTAGE and yes["recommend_licence_review"] and "4000" in yes["calculation"]
    for rec, drops in ((True, False), (False, True), (False, False)):
        no = cap.licence_decision(**base, recurring=rec, licence_drops=drops)
        assert not no["recommend_licence_review"] and no["class"] != cap.LICENSE_SHORTAGE


def test_scenario_c_other_processor_has_room():
    d = cap.licence_decision(allocated=10000, avg=9000, peak=13000, pool_free=0, other_headroom=6000, recurring=True, licence_drops=True)
    assert d["class"] == cap.INCORRECT_ALLOCATION and d["scenario"] == "C" and not d["recommend_licence_review"]


def test_single_spike_never_recommends_licence():
    d = cap.licence_decision(allocated=1000, avg=100, peak=5000, pool_free=0, other_headroom=None, recurring=False, licence_drops=False)
    assert not d["recommend_licence_review"]


def test_unknown_when_allocation_missing():
    d = cap.licence_decision(allocated=None, avg=1, peak=2, pool_free=None, other_headroom=None, recurring=False, licence_drops=False)
    assert d["class"] == cap.UNKNOWN


def test_healthy_peak_within_allocation():
    d = cap.licence_decision(allocated=1000, avg=160, peak=625, pool_free=5000, other_headroom=None, recurring=False, licence_drops=False)
    assert d["class"] == cap.HEALTHY and d["peak_pct"] == 62.5 and d["average_pct"] == 16.0


def test_cpu_hot_inside_allocation_is_processing_bottleneck():
    d = cap.licence_decision(allocated=1000, avg=500, peak=700, pool_free=0, other_headroom=None, recurring=False, licence_drops=False, cpu_hot=True)
    assert d["class"] == cap.PROCESSING_BOTTLENECK and not d["recommend_licence_review"]


# ------------------------------------------------------------------------------------------------ burst analysis
def _series(vals, hours_apart=0.0):
    return [{"t": f"t{i}", "iso": None, "v": v} for i, v in enumerate(vals)]


def test_excursions_group_contiguous_samples():
    runs = cap.excursions(_series([1, 5, 6, 1, 7, 1]), 4)
    assert [(r["samples"], r["peak"]) for r in runs] == [(2, 6), (1, 7)]


def test_recurring_requires_a_day_of_samples():
    st = {"series": _series([1, 9, 1, 9, 1, 9, 1]), "window_hours": 0.1, "samples": 7, "peak": 9, "average": 4}
    b = cap.burst_profile(st, 5)
    assert b["excursions"] == 3 and not b["recurring_confirmed"] and "cannot be confirmed" in b["recurring_note"]
    b2 = cap.burst_profile({**st, "window_hours": 48}, 5)
    assert b2["recurring_confirmed"] and b2["pattern"] == "recurring"


# ------------------------------------------------------------------------------------------------ host EPS and no double counting
def _stage(avg, peak, stage="ep", hours=0.1):
    return {"stage": stage, "average": avg, "peak": peak, "current": avg, "p95": None, "p95_reason": "x", "samples": 5, "window_hours": hours,
            "window_start": "Dec 01 03:50", "window_end": "Dec 01 03:55", "end_iso": None, "source": f"{stage}.csv", "series": []}


def test_host_eps_never_sums_pipeline_stages():
    stages = {"ec": _stage(120, 244, "ec"), "ep": _stage(121, 137, "ep"), "ec_ingress": _stage(124, 792, "ec_ingress")}
    e = cap.host_eps("deep", {"allocated_eps": 1000, "average_eps": 160, "peak_eps": 625}, stages, None)
    assert e["average"] == 160                                           # the pool average, not 120+121+124
    assert e["peak"] == 792                                              # a maximum across stages, never a sum
    assert e["average_util_pct"] == 16.0 and e["peak_util_pct"] == 79.2
    assert all(m["host"] == "deep" and m["source"] for m in e["metrics"])


def test_host_without_samples_has_no_percentile_and_says_why():
    e = cap.host_eps("h", {"allocated_eps": 500, "average_eps": 10, "peak_eps": 20}, {}, None)
    assert e["p95"] is None and "no pipeline samples" in e["p95_reason"]
    assert e["peak"] == 20


def test_environment_keeps_licensed_allocated_and_measured_apart():
    notes: list[str] = []
    lic = {"eps": {"licensed": 6000, "current": 160}, "pool_totals": {"allocated_eps": 1000, "average_eps": 160, "peak_eps": 625, "calculated_at": "2026-11-21"}, "licensed_validated": True}
    env = cap.environment_eps(lic, [], notes)
    assert (env["licensed"], env["allocated"], env["unallocated"]) == (6000, 1000, 5000)
    assert env["average_util_pct"] == 16.0 and env["average_util_licensed_pct"] == 2.7 and notes


def test_metric_has_provenance_and_marks_missing():
    m = cap.metric("x", None, "EPS", host="h", window="w", collected_at=None, source="s", validation="validated")
    assert m["validation"] == "not available" and m["value"] is None


# ------------------------------------------------------------------------------------------------ collectors / processors
def _node(name, role, comps, parent=None, i="1"):
    return {"id": i, "hostname": name, "ip": "1.1.1.1", "role": role, "components": comps, "parent": parent}


def _compute(hot=False, measured=True):
    return {"available": True, "hot": hot, "cpu_hot": hot, "measured": measured, "cpu_avg": 20, "cpu_p95": 90 if hot else 30, "mem_avg": 40, "ram_gb": 32, "network": None}


def _eps(avg, peak, alloc, ec=None):
    return {"allocated": alloc, "average": avg, "peak": peak, "p95": None, "stages": {"ec": ec or _stage(avg, peak, "ec")}, "dropped": None, "peak_util_pct": cap.pct(peak, alloc),
            "average_util_pct": cap.pct(avg, alloc)}


NO_DROPS = {"forward_destinations": {}, "confirmed": False, "licence_related": False, "log_drop_entries": 0, "statement": ""}


def test_collector_topology_is_confirmed_not_invented():
    ep_node = _node("ep1", "EP", ["eventprocessor"], i="10")
    ec_node = _node("ec1", "EC", ["eventcollector"], parent="10", i="11")
    orphan = _node("ec2", "EC", ["eventcollector"], parent=None, i="12")
    by_id = {"10": ep_node, "11": ec_node, "12": orphan}
    c1 = cap.collector_view(ec_node, eps=_eps(100, 200, 1000), compute=_compute(), by_id=by_id, sources=[], layout=None, host=None, ep_alloc=1000, drops=NO_DROPS)
    c2 = cap.collector_view(orphan, eps=_eps(100, 200, 1000), compute=_compute(), by_id=by_id, sources=[], layout=None, host=None, ep_alloc=None, drops=NO_DROPS)
    assert c1["event_processor"] == "ep1" and c1["topology_basis"] == "deployment.xml connection"
    assert c2["event_processor"] is None and "not confirmed" in c2["topology_basis"]


def test_overloaded_collector_flagged_and_capacity_collector_identified():
    node = _node("ec1", "EC", ["eventcollector"], i="11")
    hot = cap.collector_view(node, eps=_eps(800, 950, 1000), compute=_compute(), by_id={}, sources=[], layout=None, host=None, ep_alloc=1000, drops=NO_DROPS)
    free = cap.collector_view(_node("ec2", "EC", ["eventcollector"], i="12"), eps=_eps(100, 200, 1000), compute=_compute(), by_id={}, sources=[], layout=None, host=None, ep_alloc=1000, drops=NO_DROPS)
    assert hot["overloaded"] and not hot["has_capacity"]
    assert free["has_capacity"] and not free["overloaded"]


def _src(name, host, eps, proto="Syslog"):
    return {"id": name, "name": name, "host": host, "eps": eps, "peak_eps": eps * 2, "protocol": proto, "status": "enabled", "enabled": True}


def test_redistribution_only_to_verified_capacity():
    over = {"hostname": "ec1", "overloaded": True, "has_capacity": False, "peak_util_pct": 95}
    free = {"hostname": "ec2", "overloaded": False, "has_capacity": True, "peak_util_pct": 20}
    srcs = [_src("fw", "ec1", 300), _src("Health Metrics-2", "ec1", 98)]
    r = cap.redistribution([over, free], [], srcs)
    assert r["status"] == "candidates" and [c["log_source"] for c in r["candidates"]] == ["fw"]       # internal sources are never candidates
    assert r["candidates"][0]["target_collector"] == "ec2" and r["candidates"][0]["validate_first"]
    r2 = cap.redistribution([over, {**over, "hostname": "ec2"}], [], srcs)
    assert r2["status"] == "no verified target" and all(c["target_collector"] is None for c in r2["candidates"])
    assert cap.redistribution([over], [], srcs)["status"] == "not applicable"
    assert cap.redistribution([free, {**free, "hostname": "ec3"}], [], srcs)["status"] == "not needed"


def test_processor_overload_reports_causes_not_eps_alone():
    node = _node("ep1", "EP", ["eventprocessor"])
    eps = {**_eps(900, 1200, 1000), "stages": {}}
    q = cap.processor_view(node, eps=eps, compute=_compute(hot=True), host=None, drops=NO_DROPS, store={"use_pct": 90}, others_headroom=500, expensive=True)
    causes = {c["cause"] for c in q["causes"]}
    assert q["status"] == cap.PROCESSING_BOTTLENECK and q["overloaded"]
    assert {"EPS allocation", "Compute (CPU/RAM)", "Uneven distribution", "Storage"} <= causes and any(c.startswith("Expensive") for c in causes)


def test_forward_queue_full_is_not_a_licence_drop():
    host = {"hostname": "deep", "log_categories": {"backlog": {"count": 100, "first": "2026-11-12", "last": "2026-12-01", "samples": [
        {"message": "2026-11-12 19:30:41.0493 [FWD1:9.30.225.209:514] input queue is full, dropping[96] event(s).", "count": 100}]}}}
    d = cap.drop_evidence(host, [], {"dropped": None})
    assert d["forward_queue_full"] and not d["licence_related"] and "not an EPS licence limit" in d["statement"]
    n = [{"message": "The EPS license threshold was exceeded", "kb_code": "LIC_EPS_EXCEEDED", "hosts": ["deep"]}]
    assert cap.drop_evidence(host, n, {"dropped": None})["licence_related"]
    assert not cap.drop_evidence({"hostname": "deep"}, [], {"dropped": None})["confirmed"]


def test_expired_licence_notice_is_not_an_eps_drop():
    n = [{"message": "License expired - threshold limit reached", "kb_code": "NOTIF_LIC_EXPIRED", "hosts": ["deep"]}]
    assert not cap.drop_evidence({"hostname": "deep"}, n, {"dropped": None})["licence_related"]


# ------------------------------------------------------------------------------------------------ storage forecast
STORE = {"size_bytes": 192 * GIB, "used_bytes": 137 * GIB, "avail_bytes": 45 * GIB, "use_pct": 77.0}


def test_daily_events_formula_matches_workbook():
    asm = cs.merge_assumptions(None)
    d = cs.daily_events(100, asm)
    assert d["events_per_day"] == 8_640_000
    assert d["raw"] == pytest.approx(8_640_000 * (200 + 850) * 0.15)
    assert d["index"] == pytest.approx(8_640_000 * 100)


def test_flows_use_per_minute_not_per_second():
    asm = cs.merge_assumptions(None)
    assert cs.daily_flows(10, asm)["flows_per_day"] == 14_400            # FPM x 1440, never x 86400


def test_required_applies_85_percent_ceiling():
    d = {"raw": 85.0, "index": 0.0, "quicksearch": 0.0}
    assert cs.required_bytes(d, 10, 0, 85)["total"] == pytest.approx(1000.0)


def test_sustainable_days_inverse_of_requirement():
    assert cs.sustainable_days(1000, 10, 85) == pytest.approx(85.0)
    assert cs.sustainable_days(1000, 0, 85) is None and cs.sustainable_days(0, 10, 85) is None


def test_forecast_units_are_binary_gib():
    f = cs.forecast(eps=160, fpm=10, event_days=30, flow_days=30, store=STORE, other_bytes=20 * GIB, trend={"per_day_pts": 0.34, "days": 7.15, "last_pct": 77})
    assert f["available"] and f["units"].startswith("binary") and f["store"]["size_gib"] == 192.0 and f["store"]["usable_for_ariel_gib"] == 172.0
    assert f["measured_growth"]["gib_per_day"] == pytest.approx(0.34 / 100 * 192, abs=0.01)
    assert f["measured_growth"]["days_to_limit"] == pytest.approx((85 - 77) / 0.34, abs=0.1)


def test_forecast_range_brackets_expected():
    f = cs.forecast(eps=160, fpm=None, event_days=30, flow_days=None, store=STORE)
    c = f["configured"]
    assert c["required_low_gib"] < c["required_gib"] < c["required_high_gib"]
    assert c["sustainable_days_low"] < c["sustainable_days"] < c["sustainable_days_high"]


def test_growth_and_retention_scenarios_cover_the_spec():
    f = cs.forecast(eps=160, fpm=10, event_days=30, flow_days=30, store=STORE)
    assert [r["growth_pct"] for r in f["matrix"]] == [0, 20, 50, 100]
    assert [c["retention_days"] for c in f["matrix"][0]["cells"]] == [30, 90, 180, 365]
    cur, plus = f["matrix"][0]["cells"][0]["required_gib"], f["matrix"][3]["cells"][0]["required_gib"]
    assert plus == pytest.approx(cur * 2, rel=0.01)                      # +100 % EPS doubles the need
    r30, r90 = f["matrix"][0]["cells"][0]["required_gib"], f["matrix"][0]["cells"][1]["required_gib"]
    assert r90 == pytest.approx(r30 * 3, rel=0.01)
    assert "not necessarily a supported configuration" in f["matrix_note"]


def test_no_eps_means_no_estimate():
    f = cs.forecast(eps=None, fpm=None, event_days=30, flow_days=30, store=STORE)
    assert not f["available"] and "never assumes a rate" in f["reason"]


def test_no_store_means_no_forecast():
    assert not cs.forecast(eps=100, fpm=None, event_days=30, flow_days=None, store=None)["available"]


def test_user_assumptions_override_and_are_labelled():
    a = cs.merge_assumptions({"avg_payload_bytes": 1700, "bogus": 5, "efficiency": "x", "record_bytes": -1})
    assert a["avg_payload_bytes"]["value"] == 1700 and a["avg_payload_bytes"]["source"] == "user override"
    assert a["efficiency"]["value"] == 0.15 and a["record_bytes"]["value"] == 200 and "bogus" not in a
    lo = cs.forecast(eps=160, fpm=None, event_days=30, flow_days=None, store=STORE)["configured"]["required_gib"]
    hi = cs.forecast(eps=160, fpm=None, event_days=30, flow_days=None, store=STORE, assumptions={"avg_payload_bytes": 1700})["configured"]["required_gib"]
    assert hi > lo


def test_confidence_rises_with_a_day_of_eps_and_trend():
    low = cs.forecast(eps=160, fpm=None, event_days=30, flow_days=None, store=STORE, eps_window_hours=0.1)
    hi = cs.forecast(eps=160, fpm=None, event_days=30, flow_days=None, store=STORE, eps_window_hours=48, trend={"per_day_pts": 0.3, "days": 7, "last_pct": 70})
    assert low["confidence"]["level"] == "Low" and hi["confidence"]["level"] == "Medium"
    assert any(not i["available"] for i in hi["confidence"]["inputs"])      # Ariel on-disk age is never claimed


# ------------------------------------------------------------------------------------------------ storage layout / LVM
INFO = """
--------------------------------------------------------------------------------------
LVS
--------------------------------------------------------------------------------------
  LV        VG        Attr       LSize
  store     storerhel -wi-ao---- <178.89g
  transient storerhel -wi-ao----  44.70g
--------------------------------------------------------------------------------------
VGS
--------------------------------------------------------------------------------------
  VG        #PV #LV #SN Attr   VSize    VFree
  storerhel   1   2   0 wz--n- <223.59g {free}
--------------------------------------------------------------------------------------
PVS
--------------------------------------------------------------------------------------
  PV         VG        Fmt  Attr PSize    PFree
  /dev/vda5  storerhel lvm2 a--  <223.59g {free}
--------------------------------------------------------------------------------------
DISK USAGE
--------------------------------------------------------------------------------------
Filesystem                 Type      Size  Used Avail Use% Mounted on
/dev/mapper/storerhel-store xfs      179G  137G   42G  77% /store
"""


def _layout(free="0"):
    return sl.parse(INFO.replace("{free}", free))


def test_units_parse_as_binary_bytes():
    assert sl.to_bytes("179G") == 179 * GIB and sl.to_bytes("<178.89g") == round(178.89 * GIB) and sl.to_bytes("192.00m") == 192 * 1024 ** 2
    assert sl.to_bytes("0") == 0 and sl.to_bytes("abc") is None


def test_layout_parses_lv_vg_pv_df():
    lay = _layout()
    assert lay["lvs"][0]["lv"] == "store" and lay["vgs"][0]["free_bytes"] == 0 and lay["pvs"][0]["pv"] == "/dev/vda5"
    f = lay["filesystems"][0]
    assert f["mount"] == "/store" and f["fstype"] == "xfs" and f["use_pct"] == 77.0 and f["size_bytes"] == 179 * GIB


def test_lvm_no_free_space_is_a_provisioning_change():
    lv = cap.lvm_assessment(_layout("0"), virtual=True, ha=False)
    assert lv["available"] and "no free space" in lv["state"] and lv["supported"]
    assert any("hypervisor disk" in n for n in lv["notes"]) and any("Back up first" in n for n in lv["notes"])


def test_lvm_with_free_extents_is_direct():
    lv = cap.lvm_assessment(_layout("50.00g"), virtual=True, ha=False)
    assert lv["state"] == "free extents in the volume group" and lv["supported"]


def test_lvm_physical_without_space_not_supported():
    assert cap.lvm_assessment(_layout("0"), virtual=False, ha=False)["supported"] is False


def test_lvm_ha_warns_full_resync():
    assert any("resynchronisation" in n for n in cap.lvm_assessment(_layout("50.00g"), virtual=True, ha=True)["notes"])


def test_lvm_missing_sections_is_not_assessed():
    assert cap.lvm_assessment({}, True, False)["available"] is False


def test_backups_are_separated_from_ariel():
    lay = {**_layout(), "backups": {"total_bytes": 20 * GIB, "count": 7}}
    sz = {"store": {"size_gb": 192, "use_pct": 77, "free_gb": 45, "trend": None}}
    v = cap.storage_view("deep", sz=sz, layout=lay, retention={"cards": [{"key": "event", "configured_days": 30, "observed": {"text": "n/a"}}]}, eps_avg=160, fpm_avg=None, eps_hours=1,
                         coalescing=None, virtual=True, ha=False, data_nodes=[], ep_names=["deep"], assumptions=None, role_is_console=True)
    names = [c["name"] for c in v["consumers"]]
    assert any("backups" in n for n in names) and v["consumers"][1]["gib"] == 20.0
    assert v["forecast"]["store"]["other_consumers_gib"] == 20.0


def test_data_node_not_recommended_just_because_store_is_high():
    lay = _layout("0")
    lay["filesystems"][0]["use_pct"] = 90.0
    v = cap.storage_view("deep", sz=None, layout=lay, retention={"cards": [{"key": "event", "configured_days": 1, "observed": {}}]}, eps_avg=1, fpm_avg=None, eps_hours=1, coalescing=None,
                         virtual=True, ha=False, data_nodes=[], ep_names=["deep"], assumptions=None, role_is_console=True)
    assert v["pressure"] and not v["data_node"]["recommended"]          # retention fits (no shortfall) so a Data Node is not indicated
    assert "No Data Node" in v["data_node"]["note"] or "only worth evaluating" in v["data_node"]["note"]


def test_coalescing_wording_is_conditional_and_has_no_fixed_savings():
    co = {"available": True, "disabled_active": 7, "disabled_eps_share_pct": 5.0, "thresholds": {"store_pressure_pct": 80.0}}
    lay = _layout("0")
    lay["filesystems"][0]["use_pct"] = 90.0
    v = cap.storage_view("deep", sz=None, layout=lay, retention={"cards": []}, eps_avg=100, fpm_avg=None, eps_hours=1, coalescing=co, virtual=True, ha=False, data_nodes=[], ep_names=[],
                         assumptions=None, role_is_console=True)
    w = v["coalescing"]["wording"]
    assert v["coalescing"]["review"] and w.startswith("Review whether coalescing can reduce eligible repeated event storage") and "%" not in w


# ------------------------------------------------------------------------------------------------ whole-analysis (synthetic topologies)
def _lic(allocs, licensed=None):
    pool = [{"hostname": h, "allocated_eps": a, "average_eps": av, "peak_eps": pk, "calculated_at": "2026-11-21"} for h, a, av, pk in allocs]
    tot = {"allocated_eps": sum(p["allocated_eps"] for p in pool), "average_eps": sum(p["average_eps"] for p in pool), "peak_eps": sum(p["peak_eps"] for p in pool), "calculated_at": "2026-11-21"}
    return {"eps": {"licensed": licensed or tot["allocated_eps"], "current": tot["average_eps"]}, "pool": pool, "pool_totals": tot, "licensed_validated": True, "as_of": "2026-12-01"}


def _topo(*nodes):
    return {"nodes": list(nodes), "edges": []}


def _run(topology, lic, pipeline=None, sizing=None, hosts=None, sources=None):
    return cap.analyse(topology=topology, hosts=hosts or {"hosts": []}, sizing=sizing or {"hosts": []}, licensing=lic, logsources={"sources": sources or [], "top_eps": []}, retention={"cards": []},
                       notifications={"items": []}, perf_hosts={}, pipeline=pipeline or {}, layouts={})


def test_scenario_c_two_processors_one_overloaded():
    t = _topo(_node("EP01", "EP", ["eventprocessor"], i="1"), _node("EP02", "EP", ["eventprocessor"], i="2"))
    lic = _lic([("EP01", 10000, 9000, 11500), ("EP02", 10000, 3000, 4000)], licensed=20000)
    r = _run(t, lic)
    d = r["decisions"]["EP01"]
    assert d["class"] == cap.INCORRECT_ALLOCATION and d["scenario"] == "C" and not d["recommend_licence_review"]
    assert any(f["code"] == "CAP_EPS_ALLOCATION" for f in r["findings"]) and not any(f["code"] == "CAP_LICENSE_REVIEW" for f in r["findings"])
    assert r["decisions"]["EP02"]["class"] == cap.HEALTHY


def test_scenario_a_pool_has_unallocated():
    t = _topo(_node("EP01", "EP", ["eventprocessor"], i="1"))
    r = _run(t, _lic([("EP01", 20000, 18000, 22000)], licensed=30000))
    assert r["decisions"]["EP01"]["scenario"] == "A" and r["environment"]["unallocated"] == 10000
    f = next(f for f in r["findings"] if f["code"] == "CAP_EPS_ALLOCATION")
    assert f["recommendation_type"] == cap.OPTIMIZE and f["opportunity"] == cap.OPP_CONFIG


def test_scenario_b_without_recurrence_gives_no_licence_finding():
    t = _topo(_node("EP01", "EP", ["eventprocessor"], i="1"))
    r = _run(t, _lic([("EP01", 20000, 18000, 24000)]))
    assert r["decisions"]["EP01"]["scenario"] == "B" and not r["decisions"]["EP01"]["recommend_licence_review"]
    assert not any(f["code"] == "CAP_LICENSE_REVIEW" for f in r["findings"])


def test_no_collectors_is_stated_not_invented():
    t = _topo(_node("deep", "Console", ["eventprocessor", "eventcollector"], i="1"))
    t["nodes"][0]["components"] = ["eventprocessor"]
    r = _run(t, _lic([("deep", 1000, 100, 200)]))
    assert r["collectors"] == [] and any("No separate Event Collector" in n for n in r["notes"])
    assert r["redistribution"]["status"] == "not applicable"


def test_all_collectors_overloaded_may_suggest_adding_one_but_never_more_eps():
    nodes = [_node("EP01", "EP", ["eventprocessor"], i="1"), _node("EC1", "EC", ["eventcollector"], parent="1", i="2"), _node("EC2", "EC", ["eventcollector"], parent="1", i="3")]
    pipe = {h: {"ec": _stage(900, 990, "ec")} for h in ("EC1", "EC2")}
    sizing = {"hosts": [{"hostname": h, "utilisation": {"cpu_p95": 92, "mem_avg": 50, "cpu_measured": True, "mem_measured": True}, "actual": {"cpu": 8, "ram_gb": 16}} for h in ("EC1", "EC2")]}
    r = _run(_topo(*nodes), _lic([("EP01", 1000, 900, 990)]), pipeline=pipe, sizing=sizing)
    fs = [f for f in r["findings"] if f["code"] == "CAP_COLLECTOR_OVERLOAD"]
    assert len(fs) == 2 and all(f["severity"] == "high" and f["recommendation_type"] == cap.INCREASE for f in fs)
    assert all("does not increase EPS entitlement" in " ".join(f["recommendation"]) for f in fs)
    assert next(m for m in r["decision_matrix"] if m["key"] == "no_collection_capacity")["triggered"]


def test_one_collector_overloaded_another_has_room_redistributes():
    nodes = [_node("EP01", "EP", ["eventprocessor"], i="1"), _node("EC1", "EC", ["eventcollector"], parent="1", i="2"), _node("EC2", "EC", ["eventcollector"], parent="1", i="3")]
    pipe = {"EC1": {"ec": _stage(900, 990, "ec")}, "EC2": {"ec": _stage(100, 200, "ec")}}
    mk = lambda h, cpu: {"hostname": h, "utilisation": {"cpu_p95": cpu, "mem_avg": 40, "cpu_measured": True, "mem_measured": True}, "actual": {"cpu": 8, "ram_gb": 16}}
    r = _run(_topo(*nodes), _lic([("EP01", 1000, 500, 990)]), pipeline=pipe, sizing={"hosts": [mk("EC1", 50), mk("EC2", 30)]},
             sources=[_src("firewall", "EC1", 300)])
    assert r["redistribution"]["status"] == "candidates" and r["redistribution"]["candidates"][0]["target_collector"] == "EC2"
    assert next(m for m in r["decision_matrix"] if m["key"] == "uneven")["triggered"]
    assert not next(m for m in r["decision_matrix"] if m["key"] == "no_collection_capacity")["triggered"]


def test_findings_use_the_agreed_format_and_type():
    t = _topo(_node("EP01", "EP", ["eventprocessor"], i="1"))
    r = _run(t, _lic([("EP01", 20000, 18000, 22000)], licensed=30000))
    need = {"observation", "evidence", "impact", "root_cause_state", "root_cause", "recommendation", "priority", "business_opportunity", "source"}
    for f in r["findings"]:
        assert need <= set(f) and f["root_cause_state"] in ("confirmed", "suspected", "unknown")
        assert f["priority"] in ("Critical", "High", "Medium", "Low")
        assert f["recommendation_type"] in (cap.OPTIMIZE, cap.INCREASE, cap.INVEST)
        assert f["opportunity"] in (cap.OPP_CONFIG, cap.OPP_LICENCE, cap.OPP_COMPUTE, cap.OPP_COLLECT, cap.OPP_PROCESS, cap.OPP_STORAGE)
    assert not any("SKU" in " ".join(f["recommendation"]) and "price" not in " ".join(f["recommendation"]).lower() for f in r["findings"])


def test_no_topology_is_reported_unavailable():
    r = cap.analyse(topology={}, hosts=None, sizing=None, licensing=None, logsources=None, retention=None, notifications=None, perf_hosts=None, pipeline=None, layouts=None)
    assert r["available"] is False and r["notes"]


def test_data_node_is_not_counted_as_event_processor():
    t = _topo(_node("EP01", "EP", ["eventprocessor"], i="1"), _node("DN1", "DN", ["datanode"], i="2"))
    r = _run(t, _lic([("EP01", 1000, 100, 200)]))
    assert [p["hostname"] for p in r["processors"]] == ["EP01"] and r["topology"]["data_nodes"] == ["DN1"]


def test_compute_is_per_host_never_combined():
    c = cap.compute_view({"utilisation": {"cpu_avg": 10, "cpu_p95": 90, "mem_avg": 50, "cpu_measured": True, "mem_measured": True}, "actual": {"cpu": 8, "ram_gb": 32},
                          "cpu": {"status": "ok", "rec": 24}, "ram": {"status": "ok", "rec": 64}, "tier": {"label": "t"}})
    assert c["cpu"] == 8 and c["cpu_hot"] and c["hot"] and c["ibm_cpu_rec"] == 24
    assert cap.compute_view(None) == {"available": False}
