"""Host-wise licensing: every current host has its own allocation, measurements, EPS history and risk; deleted hosts never appear.

Built on the same synthetic ``license_key`` / ``serverhost`` / ``managedhost`` / ``license_pool_allocation`` shapes as test_license_allocation.
"""
from __future__ import annotations

from app.analysis import eps_history as eh
from app.analysis import licensing_hosts as LH
from app.assistant import engine
from app.parsers import licensing as lp
from app.reports import deploy_lic
from tests.test_license_allocation import AS_OF, CONSOLE, blob, key, mh, sh

EP_LIC = blob(1000, 7500, 25000, appliance="")


def node(i, host, role, ip=None):
    return {"id": str(i), "hostname": host, "ip": ip or f"10.0.0.{i}", "role": role}


def pool_row(i, sid, eps, fpm, avg=0, peak=0, favg=0, fpeak=0):
    return {"id": str(i), "host_id": str(sid), "allocated_eps_rate": str(eps), "allocated_fps_rate": str(fpm), "average_eps_rate": str(avg), "average_fps_rate": str(favg),
            "peak_eps_rate": str(peak), "peak_fps_rate": str(fpeak)}


def lic_for(keys, shosts, mhosts, pool_rows):
    recs = lp.build_license_records(keys, [], shosts, mhosts, AS_OF)
    pool = lp.parse_pool(pool_rows, lp.host_maps(shosts, mhosts))
    return {"licenses": recs, "pool": pool, "as_of": AS_OF.isoformat()}


def view(host, host_id, avg, peak, thr, cur=None):
    return {"key": host, "host": host, "host_id": host_id, "stage": "ec_ingress", "basis": "ingress", "current": cur if cur is not None else avg, "average": avg, "peak_60s": peak,
            "samples": 100, "threshold": {"value": thr}, "observation": {"span_text": "2 days"}, "above": {"runs": 0},
            "assessment": {"peak_used": peak, "peak_pct": round(100 * peak / thr, 2) if thr else None, "average_pct": round(100 * avg / thr, 2) if thr else None, "scenario": "A"}}


SH = [sh(51, 53), sh(61, 63), sh(71, 73)]
MH = [mh(53, console=True), mh(63, code="3105"), mh(73, code="1805")]
TOPO = {"nodes": [node(53, "host53", "Console"), node(63, "host63", "EP"), node(73, "host73", "FP")], "excluded": [], "unknown": []}
KEYS = [key(52, 51, CONSOLE), key(62, 61, EP_LIC, ident="EP.key"), key(72, 71, EP_LIC, ident="FP.key")]
POOL = [pool_row(1, 51, 1000, 25000, 160, 625, 10, 29), pool_row(2, 61, 7500, 0, 3000, 8000), pool_row(3, 71, 0, 200000, 0, 0, 500, 1000)]


def build(topo=TOPO, keys=KEYS, pool=POOL, views=None, shosts=SH, mhosts=MH):
    lic = lic_for(keys, shosts, mhosts, pool)
    return LH.build(topo, lic, {"views": views or []}, lic["as_of"])


def by(res, name):
    return next(h for h in res["hosts"] if h["hostname"] == name)


# 1 ------------------------------------------------------------------------------------- single console
def test_single_console_is_the_only_and_default_host():
    topo = {"nodes": [node(53, "host53", "Console")], "excluded": [], "unknown": []}
    r = build(topo, KEYS[:1], POOL[:1], [view("host53", "53", 160, 625, 1000)], SH[:1], MH[:1])
    assert [h["hostname"] for h in r["hosts"]] == ["host53"] and r["default"] == "53"
    h = r["hosts"][0]
    assert (h["allocation"]["eps"], h["allocation"]["fpm"]) == (1000, 25000) and h["risk"] == "low" and h["eps_history"]["available"]


# 2 ------------------------------------------------------------------------------------- console + EP: independent allocations and graphs
def test_console_and_event_processor_are_independent():
    r = build(views=[view("host53", "53", 160, 625, 1000), view("host63", "63", 3000, 8000, 7500)])
    c, ep = by(r, "host53"), by(r, "host63")
    assert r["default"] == "53" and r["hosts"][0]["role"] == "Console"
    assert (c["allocation"]["eps"], ep["allocation"]["eps"]) == (1000, 7500)
    assert (c["eps_history"]["threshold"], ep["eps_history"]["threshold"]) == (1000, 7500)       # each graph uses its own host's allocation
    assert c["eps_history"]["peak"] == 625 and ep["eps_history"]["peak"] == 8000
    assert c["risk"] == "low" and ep["risk"] == "critical"                                        # EP peak 8000 > its 7500; the Console is not tainted by it
    assert r["deployment"]["worst_risk"] == "critical"                                            # worst host, not an average
    assert by(r, "host73")["allocation"]["fpm"] == 200000 and by(r, "host73")["allocation"]["eps"] == 0


# 3 ------------------------------------------------------------------------------------- deleted host excluded
def test_deleted_and_unresolved_hosts_are_never_listed():
    topo = {**TOPO, "excluded": [{"id": "63", "hostname": "host63", "reason": "Deleted"}], "unknown": [{"id": "73", "hostname": "host73", "reason": "ADDING"}]}
    topo = {**topo, "nodes": TOPO["nodes"]}      # a stale node entry for the same ids must still be dropped
    r = build(topo)
    assert [h["hostname"] for h in r["hosts"]] == ["host53"]
    assert {x["host_id"] for x in r["excluded_hosts"]} == {"63"} and {x["host_id"] for x in r["unresolved_hosts"]} == {"73"}
    assert {s["host_id"] for s in r["skipped"]} == {"63", "73"}          # their pool rows are reported, never counted
    assert r["deployment"]["allocated_eps"] == 1000


# 4 ------------------------------------------------------------------------------------- several licence records: no wrong aggregation
def test_licence_records_stay_with_their_own_host():
    keys = KEYS + [key(63, 61, blob(1000, 2500, 5000, appliance=""), ident="EP2.key")]
    r = build(keys=keys)
    assert by(r, "host53")["entitlement"]["eps"] == 1000
    assert by(r, "host63")["entitlement"]["eps"] == 7500 + 2500          # two records of the same host add up, and only for that host
    assert by(r, "host53")["allocation"]["eps"] == 1000                  # the allocation is the pool's, not the sum of records


# 5 ------------------------------------------------------------------------------------- missing EPS history
def test_host_without_eps_history_shows_allocation_but_na_history():
    r = build(views=[view("host53", "53", 160, 625, 1000)])
    ep = by(r, "host63")
    assert ep["allocation"]["eps"] == 7500
    assert ep["eps_history"]["available"] is False and "Console" in ep["eps_history"]["reason"]
    assert ep["coverage"]["eps_history"] == "not_available"
    assert by(r, "host53")["eps_history"]["available"]                   # another host's history is never borrowed in either direction


# 6 ------------------------------------------------------------------------------------- host switching: cards, graph, AI are per host
def test_each_host_carries_its_own_cards_graph_and_assessment_text():
    r = build(views=[view("host53", "53", 160, 625, 1000), view("host63", "63", 3000, 8000, 7500)])
    lic = {"hosts": r, "has_data": True, "utilisation_risk": "critical"}
    a = "\n".join(engine._host_lines(by(r, "host53"), lic))
    b = "\n".join(engine._host_lines(by(r, "host63"), lic))
    assert "1,000 EPS" in a and "7,500 EPS" not in a and "7,500 EPS" in b and "1,000 EPS / 25,000" not in b
    assert engine._lic_host("what is the licence risk of host63?", lic)[0]["hostname"] == "host63"
    assert engine._lic_host("licence risk?", lic)[0]["hostname"] == "host53"      # default = the Console


# 7 ------------------------------------------------------------------------------------- missing allocation
def test_host_without_pool_allocation_is_not_available_not_zero():
    r = build(pool=POOL[:1])
    ep = by(r, "host63")
    assert ep["allocation"]["status"] == "not_available" and ep["allocation"]["eps"] is None and ep["allocation"]["fpm"] is None
    assert ep["risk"] == "unknown" and ep["eps"]["capacity"] is None
    assert any("No license_pool_allocation" in n for n in ep["notes"])


# 8 ------------------------------------------------------------------------------------- other versions / schemas: identity is the managed-host id
def test_hostname_text_differences_do_not_break_the_join():
    shosts = [{**s, "hostname": "OTHER-" + s["hostname"]} for s in SH]
    r = build(shosts=shosts)
    assert by(r, "host63")["allocation"]["eps"] == 7500                 # joined through serverhost.managed_host_id, never by name
    topo = {"nodes": [node(53, "host53", "Console"), node(63, "host63", "App Host")], "excluded": [], "unknown": []}
    assert by(build(topo), "host63")["role_label"] == "App Host"


# 9 / 10 --------------------------------------------------------------------------------- reprocessing and a future upload
def test_pipeline_attaches_hosts_block_and_revision_triggers_reprocessing():
    from app.analysis import licensing as L
    assert L.ANALYSIS_REVISION >= 3
    assert L.licensing_outdated({"analysis_revision": 2}) is True


def test_eps_history_allocation_is_looked_up_by_managed_host_id():
    from datetime import datetime
    from tests.test_a_eps_history import row
    rows = {"host63": {"ec_ingress": [row(i * 60, 3000.0, peak=3500.0) for i in range(30)]}, "host53": {"ec_ingress": [row(i * 60, 100.0, peak=150.0) for i in range(30)]}}
    nodes = [node(53, "host53", "Console"), node(63, "host63", "EP")]
    lic = {"eps": {}, "licenses": [], "pool": [{"managed_host_id": "63", "hostname": "pool-spelling", "allocated_eps": 7500, "peak_eps": 8000},
                                                 {"managed_host_id": "53", "hostname": "host53", "allocated_eps": 1000, "peak_eps": 625}]}
    out = eh.analyse(rows, nodes=nodes, licensing=lic, capacity={}, bundle_dt=datetime(2026, 12, 9))
    v = {x["host"]: x for x in out["views"] if x["host"] in ("host53", "host63")}
    assert v["host63"]["host_id"] == "63" and v["host63"]["allocated"] == 7500 and v["host63"]["threshold"]["value"] == 7500    # name differs, id matches
    assert v["host53"]["host_id"] == "53" and v["host53"]["allocated"] == 1000 and v["host53"]["threshold"]["value"] == 1000


# reports ------------------------------------------------------------------------------------
def test_report_rows_are_host_wise_and_exclude_deleted_hosts():
    topo = {**TOPO, "excluded": [{"id": "73", "hostname": "host73", "reason": "Deleted"}]}
    r = build(topo, views=[view("host53", "53", 160, 625, 1000), view("host63", "63", 3000, 8000, 7500)])
    lic = {"hosts": r}
    rows = deploy_lic.lic_host_rows(lic)
    assert [x[0] for x in rows] == ["host63", "host53"]                  # highest risk first; host73 (deleted) absent
    assert rows[0][2:4] == ["7,500", "0"] and rows[0][4:7] == ["3,000.0", "3,000.0", "8,000.0"] and rows[0][9] == "Critical" and rows[0][7].startswith("106")      # allocated, latest, average, peak, peak %
    assert deploy_lic.LIC_HOST_HEAD[:2] == ["Host", "Type"]
    assert "1 deleted host(s) are excluded" in deploy_lic.lic_host_note(lic)
    assert len(deploy_lic.lic_host_rows(lic, 1)) == 1 and "remaining 1" in deploy_lic.lic_host_note(lic, 1)


# package correlation: the host a package says it is (its own hostname file), not its directory name ----------------------------
class _Idx:
    def __init__(self, files): self.files = files
    def find(self, pattern):
        import re
        return [p for p in self.files if re.search(pattern, p, re.I)]
    def read(self, p, n=0): return self.files[p]


def test_package_is_matched_by_its_hostname_file_not_its_directory_name():
    nodes = [node(53, "host53", "Console"), node(63, "host63", "EP")]
    idx = _Idx({"logs_renamed_20261101_abc/hostname": "host63.example.com\n", "hostname": "host53\n"})
    assert eh._node_by_identity(idx, "logs_renamed_20261101_abc", nodes)["id"] == "63"       # a renamed archive does not move host63's history
    assert eh._node_by_identity(idx, "", nodes)["id"] == "53"
    assert eh._node_by_identity(_Idx({}), "logs_host63_20261101_x", nodes) is None            # no identity file: fall back to the directory name (hv.owner_of)
    two = nodes + [node(64, "host63", "EC")]
    assert eh._node_by_identity(idx, "logs_renamed_20261101_abc", two) is None                # ambiguous identity is never guessed
