"""Licensed EPS / FPM entitlement: role-aware limits, removed hosts, pool reconciliation, temporary-key defaults.

Shapes mirror a real ``license_key`` / ``serverhost`` / ``managedhost`` / ``license_pool_allocation`` export.
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.analysis import licensing as L
from app.parsers import licensing as lp
from app.reports import deploy_lic

AS_OF = datetime(2020, 5, 19, tzinfo=timezone.utc)
FOREVER = "9999010100:00:00"


def blob(console, non_console, flow, *, ltype="appliance", appliance="eventProcessor", exp=FOREVER, typ="PERPETUAL"):
    lines = [f"consoleEventLimit={console}", f"nonConsoleEventLimit={non_console}", f"flowLimit={flow}", f"licenseType={ltype}", f"licenseExpiration={exp}", f"type={typ}", "category=APPLIANCE"]
    return "\n".join(lines + ([f"applianceType={appliance}"] if appliance else []))


def key(i, sid, text, *, deployed="t", ident="keyX.key"):
    return {"id": str(i), "host_id": str(sid), "deployed": deployed, "license_deployed": text, "license_identity": ident, "activation_key": "A", "serial": "S"}


def sh(i, mid, *, removed=False, host=None):
    return {"id": str(i), "hostname": host or f"h{i}", "ip": "Deleted-Mon May 30 2016" if removed else f"10.0.0.{i}", "status": "14" if removed else "0", "managed_host_id": str(mid)}


def mh(i, *, console=False, status="Active"):
    return {"id": str(i), "hostname": f"host{i}", "ip": f"10.0.0.{i}", "status": status, "isconsole": console, "appliance_code": "software"}


def recs(keys, shosts, mhosts):
    return lp.build_license_records(keys, [], shosts, mhosts, AS_OF)


def summ(r):
    return L.summarise_records({"records": r}, AS_OF)


def test_console_uses_console_limit_and_managed_host_uses_non_console_limit():
    r = recs([key(1, 1, blob(26000, 30000, 200000, appliance="allConsoles")), key(2, 2, blob(5000, 10000, 200000, ltype="timebomb", appliance=""))],
             [sh(1, 10), sh(2, 20)], [mh(10, console=True), mh(20)])
    s = summ(r)
    assert s["eps_licensed"] == 26000 + 10000 and s["fpm_licensed"] == 400000
    assert {x["id"]: x["event_limit"] for x in r} == {"1": 26000, "2": 10000}


def test_unknown_host_role_falls_back_to_the_lower_console_limit():
    r = recs([key(1, 1, blob(5000, 10000, 0))], [sh(1, 99)], [])
    assert r[0]["is_console"] is None and r[0]["event_limit"] == 5000


def test_expired_undeployed_and_deleted_host_licences_are_excluded_with_reasons():
    r = recs([key(1, 1, blob(1000, 1000, 10)), key(2, 2, blob(1000, 1000, 10, exp="2016040416:40:02", typ="TEMPORARY")), key(3, 3, blob(1000, 1000, 10), deployed="f"),
              key(4, 4, blob(1000, 1000, 10))],
             [sh(1, 10), sh(2, 20), sh(3, 30), sh(4, 40)], [mh(10), mh(20), mh(30), mh(40, status="Deleted")])
    s = summ(r)
    assert s["eps_licensed"] == 1000 and s["counted_ids"] == ["1"]
    reasons = {x["id"]: x["reason"] for x in s["calculation"]["excluded"]}
    assert reasons == {"2": "Licence expired", "3": "Not deployed", "4": "Holding host removed from the deployment"}


def test_add_on_licences_without_eps_or_fpm_are_not_counted_but_reported():
    addon = "licenseType=qvm\napplianceType=allConsoles\ncategory=SOFTWARE\nlicenseExpiration=9999010100:00:00"
    s = summ(recs([key(1, 1, blob(500, 500, 0)), key(2, 1, addon)], [sh(1, 10)], [mh(10)]))
    assert s["eps_licensed"] == 500 and s["calculation"]["excluded_summary"]["add_on_licences_without_eps_fpm"] == 1


def test_same_activation_key_on_many_hosts_is_not_deduplicated():
    ks = [key(i, i, blob(100, 100, 10)) for i in (1, 2, 3)]
    s = summ(recs(ks, [sh(i, i * 10) for i in (1, 2, 3)], [mh(i * 10) for i in (1, 2, 3)]))
    assert s["eps_licensed"] == 300


def test_row_on_removed_serverhost_is_counted_but_reported():
    s = summ(recs([key(1, 1, blob(1000, 1000, 10)), key(2, 2, blob(500, 500, 5))], [sh(1, 10), sh(2, 10, removed=True)], [mh(10)]))
    assert s["eps_licensed"] == 1500
    assert s["calculation"]["on_removed_serverhost"] == {"records": 1, "eps": 500, "fpm": 5}


def test_temporary_key_default_values_are_reported_with_a_lower_bound():
    tmpl = blob(5000, 10000, 200000, ltype="timebomb", appliance="")
    s = summ(recs([key(1, 1, blob(15000, 15000, 10000)), key(2, 2, tmpl)], [sh(1, 10), sh(2, 20)], [mh(10), mh(20)]))
    t = s["calculation"]["template_value_records"]
    assert (t["records"], t["eps"], t["fpm"]) == (1, 10000, 200000)
    assert (t["lower_bound_eps"], t["lower_bound_fpm"]) == (15000, 10000)


# --------------------------------------------------------------------------------------------------- reconciliation
def test_allocated_above_licensed_is_a_conflict_but_utilisation_uses_the_pool_allocation():
    rc = L.reconcile(100.0, 150.0, "EPS")
    assert rc["status"] == "conflict" and rc["unallocated"] == -50
    lic = {"eps_licensed": 100.0, "fpm_licensed": 1000.0, "status": "Deployed", "perpetual": True,
           "calculation": {"template_value_records": {"lower_bound_eps": None, "lower_bound_fpm": None}}}
    pool = [{"host_id": "1", "allocated_eps": 150, "allocated_fpm": 100, "average_eps": 10, "average_fpm": 5, "peak_eps": 20, "peak_fpm": 8}]
    out = L.analyse_licensing(lic, [], [], 10.0, 5.0, AS_OF, {"pool": pool, "records": []})
    m = out["eps"]
    assert m["licensed"] is None and m["entitlement_status"] == "conflict"          # the unreliable total is not shown ...
    assert m["allocated"] == 150 and m["consumption_pct"] == round(100 * 10 / 150, 4)   # ... utilisation uses the QRadar pool allocation


def test_consistent_pool_reports_unallocated():
    rc = L.reconcile(1_144_215, 1_107_000, "EPS")
    assert rc["status"] == "consistent" and rc["unallocated"] == 37_215


def test_template_values_make_the_entitlement_unconfirmed_not_wrong():
    rc = L.reconcile(10_470_048, 1_105_048, "FPM", lower=1_470_048)
    assert rc["status"] == "unconfirmed" and "License Pool Management" in rc["note"]


def test_no_pool_means_not_validated_never_consistent():
    assert L.reconcile(100.0, None, "EPS")["status"] == "not_validated"
    assert L.reconcile(None, 100.0, "EPS")["status"] == "not_validated"


def test_unconfirmed_entitlement_does_not_change_utilisation_against_the_allocation():
    lic = {"eps_licensed": 25_000.0, "fpm_licensed": 1_000_000.0, "status": "Deployed", "perpetual": True,
           "calculation": {"template_value_records": {"lower_bound_eps": 20_000.0, "lower_bound_fpm": 1_000_000.0}}}
    pool = [{"host_id": "1", "allocated_eps": 20_000, "allocated_fpm": 100, "average_eps": 1000, "average_fpm": 5, "peak_eps": 2000, "peak_fpm": 8}]
    out = L.analyse_licensing(lic, [], [], 1000.0, 5.0, AS_OF, {"pool": pool, "records": []})
    assert out["eps"]["reconciliation"]["status"] == "unconfirmed"
    assert out["eps"]["consumption_pct"] == 5.0 and out["eps"]["peak_pct"] == 10.0       # 1,000 and 2,000 of the 20,000 allocated


# ---------------------------------------------------------------------------------------------------------- reports
def test_report_helpers_show_the_same_validated_values():
    lic = {"has_data": True, "eps": {"name": "EPS", "licensed": 1_144_215, "current": 15472.0, "peak": 27668.0, "consumption_pct": 1.35, "risk": "low", "usage": {"status": "validated"}},
           "fpm": {"name": "FPM", "licensed": 10_470_048, "current": 1464.0, "peak": 2569.0, "consumption_pct": 0.014, "risk": "low", "usage": {"status": "validated"}},
           "calculation": {"records_counted": 176, "records_read": 205, "excluded_summary": {"expired_or_undeployed_or_removed": 21, "add_on_licences_without_eps_fpm": 8, "history_rows_not_counted": 114},
                           "eps": L.reconcile(1_144_215, 1_107_000, "EPS"), "fpm": L.reconcile(10_470_048, 1_105_048, "FPM", 1_470_048),
                           "template_value_records": {"records": 45, "eps": 450000, "fpm": 9_000_000}}}
    usage = deploy_lic.lic_usage_rows(lic)
    assert usage[0][2] == "1,144,215" and usage[1][2] == "10,470,048"          # Entitlement column
    calc = dict(deploy_lic.lic_calc_rows(lic))
    assert calc["Total entitlement (licences feeding the pool)"] == "1,144,215 EPS / 10,470,048 FPM"
    assert calc["Unallocated in the pool"] == "37,215 EPS / 9,365,000 FPM"
    assert "Not confirmed" in calc["Validation"] and "Consistent" in calc["Validation"]
    assert len(deploy_lic.lic_validation_notes(lic)) == 1          # only the unconfirmed FPM note; no allocated figure on the metrics here
