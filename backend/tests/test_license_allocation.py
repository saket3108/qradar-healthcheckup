"""Allocated EPS/FPM is the utilisation basis; entitlement, deployed capacity, allocation, current and peak stay separate.

Shapes mirror a real ``license_key`` / ``serverhost`` / ``managedhost`` / ``license_pool_allocation`` export (the 'deep' bundle: a console
licence of 1,000 EPS / 25,000 FPM plus an App Host licence that carries 5,000 EPS / 200,000 FPM but receives nothing from the pool).
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.analysis import licensing as L
from app.assistant import engine
from app.parsers import licensing as lp
from app.reports import deploy_lic

AS_OF = datetime(2026, 12, 1, tzinfo=timezone.utc)
FOREVER = "9999010100:00:00"


def blob(ev, non, flow, *, ltype="appliance", appliance="allConsoles", exp=FOREVER):
    lines = [f"consoleEventLimit={ev}", f"nonConsoleEventLimit={non}", f"flowLimit={flow}", f"licenseType={ltype}", f"licenseExpiration={exp}", "type=PERPETUAL", "category=APPLIANCE"]
    return "\n".join(lines + ([f"applianceType={appliance}"] if appliance else []))


CONSOLE = blob(1000, 200, 25000)
APP_HOST = blob(5000, 5000, 200000, ltype="timebomb", appliance="")


def key(i, sid, text, *, deployed="t", ident="Console.key"):
    return {"id": str(i), "host_id": str(sid), "deployed": deployed, "license_deployed": text, "license_identity": ident, "activation_key": "A", "serial": "S"}


def sh(i, mid, removed=False):
    return {"id": str(i), "hostname": f"h{i}", "ip": "Deleted-x" if removed else f"10.0.0.{i}", "status": "14" if removed else "0", "managed_host_id": str(mid)}


def mh(i, *, console=False, code="software", status="Active"):
    return {"id": str(i), "hostname": f"host{i}", "ip": f"10.0.0.{i}", "status": status, "isconsole": console, "appliance_code": code}


POOL = [{"id": "1", "host_id": "51", "allocated_eps_rate": "1000", "allocated_fps_rate": "25000", "average_eps_rate": "160", "average_fps_rate": "10",
         "peak_eps_rate": "625", "peak_fps_rate": "29"}]
SH = [sh(51, 53), sh(57, 59)]
MH = [mh(53, console=True), mh(59, code="4000")]


def records(keys=None, shosts=None, mhosts=None):
    return lp.build_license_records(keys or [key(52, 51, CONSOLE), key(202, 57, APP_HOST, ident="QRadar SIEM App Host 4000")], [], shosts or SH, mhosts or MH, AS_OF)


def analyse(recs=None, pool_rows=POOL, shosts=None, mhosts=None, cur=None):
    recs = recs if recs is not None else records()
    pool = lp.parse_pool(pool_rows, lp.host_maps(shosts or SH, mhosts or MH))
    disc = {"records": recs, "pool": pool, "as_of": AS_OF.isoformat(), "discovery": {}, "source_files": {"license_key": "DB_Dumps/license_key.sql"}}
    return L.analyse_licensing(L.summarise_records(disc, AS_OF), [], [], cur, cur, AS_OF, disc)


# 1 ------------------------------------------------------------------------------------- correct allocation extracted
def test_allocation_is_extracted_from_the_pool_not_from_licence_records():
    out = analyse()
    assert (out["eps"]["allocated"], out["fpm"]["allocated"]) == (1000, 25000)
    assert out["eps"]["capacity"] == 1000 and out["eps"]["capacity_basis"].startswith("Allocated")


# 2 ------------------------------------------------------------------------------------- App Host does not inflate EPS/FPM
def test_app_host_licence_does_not_inflate_entitlement_or_allocation():
    out = analyse()
    assert (out["eps"]["licensed"], out["fpm"]["licensed"]) == (1000, 25000)
    assert out["eps"]["unallocated"] == 0 and out["fpm"]["unallocated"] == 0
    assert (out["eps"]["deployed_capacity"], out["fpm"]["deployed_capacity"]) == (6000, 225000)       # kept apart, never the total
    app = next(r for r in out["licenses"] if r["id"] == "202")
    assert app["is_app_host"] and app["pool_contribution"]["counted"] is False and "App Host" in app["pool_contribution"]["reason"]
    assert out["calculation"]["app_host_records"]["ids"] == ["202"]


def test_app_host_that_the_pool_does_allocate_to_is_counted():
    pool = POOL + [{"id": "2", "host_id": "57", "allocated_eps_rate": "500", "allocated_fps_rate": "1000", "average_eps_rate": "1", "average_fps_rate": "1", "peak_eps_rate": "2", "peak_fps_rate": "2"}]
    out = analyse(pool_rows=pool)
    assert out["eps"]["licensed"] == 6000 and out["eps"]["allocated"] == 1500        # evidence decides, not the host type


# 3 ------------------------------------------------------------------------------------- duplicates not double-counted
def test_same_licence_listed_twice_for_one_host_is_counted_once():
    r = records([key(52, 51, CONSOLE), key(52, 51, CONSOLE), key(202, 57, APP_HOST)])
    out = analyse(recs=r)
    assert out["eps"]["licensed"] == 1000


def test_licence_history_rows_do_not_add_to_the_entitlement():
    hist = [{"id": "h1", "host_id": "51", "deployed": "f", "license_deployed": blob(5000, 5000, 200000), "license_identity": "old.key", "license_staging": "", "activation_key": "A", "serial": "S"}]
    r = lp.build_license_records([key(52, 51, CONSOLE)], hist, SH, MH, AS_OF)
    assert analyse(recs=r)["eps"]["licensed"] == 1000


# 4 ------------------------------------------------------------------------------------- historical / inactive licences excluded
def test_expired_undeployed_and_removed_host_licences_are_excluded():
    ks = [key(52, 51, CONSOLE), key(3, 51, blob(9000, 9000, 9000, exp="2016040416:40:02")), key(4, 51, blob(9000, 9000, 9000), deployed="f"), key(5, 70, blob(9000, 9000, 9000))]
    out = analyse(recs=records(ks, SH + [sh(70, 80)], MH + [mh(80, status="Deleted")]))
    assert out["eps"]["licensed"] == 1000 and out["calculation"]["records_counted"] == 1


# 5 ------------------------------------------------------------------------------------- utilisation against the right allocation
def test_utilisation_uses_allocation_current_and_peak_are_not_mixed():
    m = analyse()["eps"]
    assert (m["current"], m["average"], m["peak"]) == (160, 160, 625)
    assert m["consumption_pct"] == 16.0 and m["peak_pct"] == 62.5
    f = analyse()["fpm"]
    assert f["consumption_pct"] == 0.04 and round(f["peak_pct"], 2) == 0.12
    assert m["risk"] == "low"


def test_old_wrong_denominator_is_gone():
    assert analyse()["eps"]["consumption_pct"] != round(100 * 160 / 6000, 4)


# 6 ------------------------------------------------------------------------------------- multiple hosts mapped correctly
def test_multiple_hosts_each_map_to_their_own_licence_and_pool_row():
    shs, mhs = SH + [sh(60, 61)], MH + [mh(61)]
    pool = POOL + [{"id": "2", "host_id": "60", "allocated_eps_rate": "2000", "allocated_fps_rate": "5000", "average_eps_rate": "40", "average_fps_rate": "2", "peak_eps_rate": "100", "peak_fps_rate": "3"}]
    ks = [key(52, 51, CONSOLE), key(60, 60, blob(2000, 3000, 5000, appliance="eventProcessor"), ident="EP.key"), key(202, 57, APP_HOST)]
    out = analyse(recs=records(ks, shs, mhs), pool_rows=pool, shosts=shs, mhosts=mhs)
    assert out["eps"]["allocated"] == 3000 and out["eps"]["licensed"] == 1000 + 3000
    assert out["eps"]["unallocated"] == 1000                                          # entitlement the pool has not handed out


# 7 ------------------------------------------------------------------------------------- missing information shows N/A
def test_without_a_pool_allocation_is_not_available_and_never_copied_from_the_entitlement():
    out = analyse(pool_rows=[])
    assert out["eps"]["allocated"] is None and out["eps"]["capacity"] is None and out["eps"]["capacity_basis"] is None
    assert out["eps"]["licensed"] == 1000                                   # the entitlement stays a separate, labelled figure
    assert out["eps"]["consumption_pct"] is None and out["eps"]["peak_pct"] is None   # utilisation is N/A without an allocation
    assert out["allocation"]["allocation_status"] == "not_available" and out["allocation"]["allocated_eps"] is None


def test_without_licences_or_pool_nothing_is_invented():
    out = analyse(recs=[], pool_rows=[])
    assert out["eps"]["capacity"] is None and out["eps"]["consumption_pct"] is None and out["has_data"] is False
    rows = deploy_lic.lic_usage_rows({"eps": out["eps"], "fpm": out["fpm"]})
    assert rows[0][1] == "Not Available" and rows[0][5] == deploy_lic.USAGE_NA


# 8 / 9 ---------------------------------------------------------------------------- evidence layer, GUI/report consistency
def test_every_value_has_evidence_with_source_table_record_and_status():
    ev = analyse()["evidence"]
    pick = lambda m, c: [e for e in ev if e["metric"] == m and e["component"] == c]
    ent = pick("EPS", "entitlement")[0]
    assert (ent["source_table"], ent["record_id"], ent["normalised"], ent["status"]) == ("license_key", "52", 1000, "validated")
    assert ent["source_file"] == "DB_Dumps/license_key.sql" and ent["extracted"].startswith("consoleEventLimit=1000")
    assert pick("EPS", "allocated")[0]["source_table"] == "license_pool_allocation" and pick("FPM", "peak")[0]["normalised"] == 29
    assert "excluded" in pick("EPS", "excluded")[0]["status"] and "App Host" in pick("EPS", "excluded")[0]["status"]
    assert pick("EPS", "utilisation")[0]["normalised"] == 16.0 and pick("EPS", "unallocated")[0]["normalised"] == 0
    assert all({"metric", "component", "source_file", "source_table", "record_id", "host", "extracted", "normalised", "method", "status"} <= set(e) for e in ev)


def test_reports_and_assistant_show_the_same_allocation_based_values():
    out = analyse()
    out = {**out}
    usage = deploy_lic.lic_usage_rows(out)
    assert usage[0][:3] == ["EPS", "1,000", "1,000"] and usage[0][5] == "16.0%" and usage[0][4].endswith("(62.5%)")
    assert usage[1][:3] == ["FPM", "25,000", "25,000"] and usage[1][5] == "0.04%" and usage[1][4].endswith("(0.12%)")
    assert deploy_lic.meter_text(out["eps"], "EPS") == "16.0% (160.00 / 1,000 EPS allocated)"
    calc = dict(deploy_lic.lic_calc_rows(out))
    assert calc["Allocated (pool) - utilisation basis"] == "1,000 EPS / 25,000 FPM" and calc["Deployed licence records (all, incl. non-pool)"] == "6,000 EPS / 225,000 FPM"
    assert "App Host licence (not counted)" in calc
    assert deploy_lic.lic_evidence_rows(out)
    sentence = engine._usage_sentence(out["eps"])
    assert "16.00%" in sentence and "allocated" in sentence and "No additional EPS entitlement is currently indicated" in sentence
    assert "6,000" not in sentence and "purchase" not in sentence.lower()


def test_high_recurring_usage_recommends_review_not_a_purchase():
    pool = [{**POOL[0], "average_eps_rate": "950", "peak_eps_rate": "1200"}]
    s = engine._usage_sentence(analyse(pool_rows=pool, cur=950.0)["eps"])
    assert "allocation" in s.lower() and "Review the pool capacity" in s and "before any purchase" in s


# ============================================================================ Task 5: one validated allocation, never the entitlement
def test_allocation_block_is_the_single_source_of_truth_and_regression_1000_25000():
    out = analyse()
    a = out["allocation"]
    assert (a["allocated_eps"], a["allocated_fpm"]) == (1000, 25000)          # regression: the matching source records yield 1,000 / 25,000, not 6,000 / 225,000
    assert (a["total_entitlement_eps"], a["total_entitlement_fpm"]) == (1000, 25000)
    assert a["allocation_source"] == "license_pool_allocation" and a["allocation_status"] == "validated"
    assert out["analysis_revision"] == L.ANALYSIS_REVISION
    assert (out["eps"]["allocated"], out["eps"]["capacity"], out["pool_totals"]["allocated_eps"]) == (a["allocated_eps"],) * 3   # cards, table, gauge, graph threshold agree


def test_no_pool_means_allocation_is_not_available_and_nothing_is_estimated():
    out = analyse(pool_rows=[])
    a = out["allocation"]
    assert a["allocated_eps"] is None and a["allocated_fpm"] is None and a["allocation_status"] == "not_available" and a["allocation_source"] is None
    assert out["eps"]["capacity"] is None and out["fpm"]["capacity"] is None
    assert out["eps"]["consumption_pct"] is None and out["eps"]["peak_pct"] is None        # utilisation N/A, never measured against the entitlement
    rows = deploy_lic.lic_usage_rows(out)
    assert rows[0][1] == "Not Available" and rows[0][2] == "1,000"                         # the entitlement stays in its own column
    assert "1,000" not in deploy_lic.meter_text(out["eps"], "EPS")


def test_entitlement_is_never_the_allocated_value_even_when_they_differ():
    pool = [{**POOL[0], "allocated_eps_rate": "400", "allocated_fps_rate": "9000"}]
    a = analyse(pool_rows=pool)["allocation"]
    assert (a["allocated_eps"], a["allocated_fpm"]) == (400, 9000) and (a["total_entitlement_eps"], a["total_entitlement_fpm"]) == (1000, 25000)


def test_conflicting_entitlement_is_not_shown_but_allocation_is():
    pool = [{**POOL[0], "allocated_eps_rate": "5000", "allocated_fps_rate": "200000"}]
    a = analyse(pool_rows=pool)["allocation"]
    assert a["allocated_eps"] == 5000 and a["total_entitlement_eps"] is None and a["allocation_status"] == "validated"


def test_utilisation_percentages_for_current_peak_and_average():
    pool = [{**POOL[0], "average_eps_rate": "123.4", "peak_eps_rate": "791.6"}]
    m = analyse(pool_rows=pool)["eps"]
    assert (m["consumption_pct"], m["peak_pct"]) == (12.34, 79.16) and m["capacity"] == 1000
    assert round(100 * 125 / m["capacity"], 2) == 12.5                    # the average of the history, against the same allocation


def test_distributed_deployment_sums_each_processors_allocation():
    shs, mhs = SH + [sh(60, 61), sh(62, 63)], MH + [mh(61, code="1699"), mh(63, code="1699")]
    ks = [key(52, 51, CONSOLE), key(60, 60, blob(2000, 2000, 50000)), key(62, 62, blob(3000, 3000, 70000)), key(202, 57, APP_HOST, ident="QRadar SIEM App Host 4000")]
    pool = POOL + [{"id": "2", "host_id": "60", "allocated_eps_rate": "2000", "allocated_fps_rate": "50000", "average_eps_rate": "10", "average_fps_rate": "1", "peak_eps_rate": "20", "peak_fps_rate": "2"},
                   {"id": "3", "host_id": "62", "allocated_eps_rate": "3000", "allocated_fps_rate": "70000", "average_eps_rate": "10", "average_fps_rate": "1", "peak_eps_rate": "20", "peak_fps_rate": "2"}]
    a = analyse(recs=records(ks, shs, mhs), pool_rows=pool, shosts=shs, mhosts=mhs)["allocation"]
    assert (a["allocated_eps"], a["allocated_fpm"]) == (6000, 145000) and len(a["per_host"]) == 3     # the App Host's 5,000 EPS is not added


def test_results_stored_by_an_older_release_are_detected_for_recomputation():
    stale = {"eps": {"licensed": 6000, "allocated": None}, "fpm": {}}                  # what the user's assessment held: no revision, no allocation block
    assert L.licensing_outdated(stale) is True
    assert L.licensing_outdated({**stale, "analysis_revision": L.ANALYSIS_REVISION - 1}) is True
    assert L.licensing_outdated(analyse()) is False and L.licensing_outdated(None) is False


def test_report_and_chart_code_never_falls_back_from_allocation_to_the_entitlement():
    import inspect
    from app.reports import charts, eps_report
    for mod in (deploy_lic, eps_report, charts):
        src = inspect.getsource(mod)
        assert "(licensed)" not in src and 'if m.get("capacity") is not None else m.get("licensed")' not in src
