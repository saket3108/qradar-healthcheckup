"""PSQL DB Stats: parsing of the DB_Text exports, thresholds, recommendations, scoring integration and PDF / DOCX / PPTX output."""
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from app.analysis import dbstats as D
from app.analysis import findings as fnd
from app.analysis import scoring
from app.ingestion.classify import classify
from app.parsers.tables import iter_tables
from app.reports import dbstats_report, docx_report, pdf, pptx_report

AS_OF = datetime(2026, 12, 1)


def _db(mb=8410.063):
    return [{"database": "qradar", "mb": str(mb)}, {"database": "template1", "mb": "7.7"}]


def _sizes():
    return [
        {"tablename": "reference_data_element", "schemaname": "public", "mb": "800"},
        {"tablename": "events_meta", "schemaname": "public", "mb": "300"},
        {"tablename": "events_meta", "schemaname": "public", "mb": "100"},      # repeated pair -> aggregated to 400
        {"tablename": "user", "schemaname": "asset", "mb": "2"},
        {"tablename": "tiny", "schemaname": "public", "mb": "0.01"},
        {"tablename": "big_bloat", "schemaname": "public", "mb": "600"},
        {"tablename": "mid_bloat", "schemaname": "public", "mb": "50"},
    ]


def _b(name, live, dead, av="2026-11-30 10:00:00+00", upd=0, pct=None):
    total = live + dead
    return {"relname": name, "n_live_tup": str(live), "n_dead_tup": str(dead), "total": str(total), "n_tup_upd": str(upd),
            "bloat_pct": str(pct if pct is not None else (dead / total * 100 if total else 0)), "last_autovacuum": av, "last_autoanalyze": av}


def _bloat():
    return [
        _b("big_bloat", 700_000, 300_000),                  # 30% bloat, 600 MB -> REINDEX + VACUUM
        _b("mid_bloat", 8_000, 2_000, upd=5),               # 20% exactly -> High is "> 20", so Moderate
        _b("events_meta", 100_000, 12_000),                 # 10.7% , 12k dead -> VACUUM (dead > 10k)
        _b("user", 111, 163, av="2026-10-01 10:00:00+00"),  # 59% but 2 MB -> rating kept to Moderate? (material by MB)
        _b("tiny", 5, 6),                                   # 54% on a handful of rows -> not material
        _b("reference_data_element", 50_000, 1_000, av="2026-11-01 00:00:00+00"),
    ]


def _a(**kw):
    kw.setdefault("as_of", AS_OF)
    return D.analyse_dbstats(kw.pop("db", _db()), kw.pop("sizes", _sizes()), kw.pop("bloat", _bloat()), **kw)


# ---- parser / classification ----------------------------------------------------------------------

PSQL_DB = " database  |    mb     \n-----------+-----------\n qradar    |  8410.063\n template1 | 7.759022\n(2 rows)\n"
PSQL_SIZE = ("      tablename       |   schemaname    |   mb    \n----------------------+-----------------+---------\n"
             " public_vulnftindex   | rep             |  912.72\n vulnftindex          | public          | 454.576\n"
             " events_meta          | public          |     300\n events_meta          | public          |     100\n(4 rows)\n")
PSQL_BLOAT = (" relname | n_live_tup | n_tup_upd | n_dead_tup | total | bloat_pct | last_autovacuum | last_autoanalyze \n"
              "---------+------------+-----------+------------+-------+-----------+-----------------+------------------\n"
              " offense_ep | 103513 | 2470459 | 8269 | 111782 | 7.3974342917464355 | 2026-11-27 08:08:20.230883+05:30 | 2026-11-30 22:23:08.808178+05:30\n"
              " pg_attribute | 32829 | 80633 | 3212 | 36041 | 8.91207236203213 |  | \n(2 rows)\n")


def _read(tmp_path: Path, fname: str, text: str):
    p = tmp_path / fname
    p.write_text(text)
    out = {}
    for name, cols, rows in iter_tables(p):
        out[name] = (cols, list(rows))
    return out


def test_parser_reads_real_psql_exports(tmp_path):
    t = _read(tmp_path, "q_db_size.20261201.txt", PSQL_DB)["q_db_size"]
    assert t[0] == ["database", "mb"] and t[1][0]["database"].strip() == "qradar"
    s = _read(tmp_path, "q_table_size.20261201.txt", PSQL_SIZE)["q_table_size"]
    assert len(s[1]) == 4 and s[1][0]["schemaname"].strip() == "rep"
    b = _read(tmp_path, "q_table_bloat.20261201.txt", PSQL_BLOAT)["q_table_bloat"]
    assert b[0][0] == "relname" and len(b[1]) == 2 and b[1][1]["last_autovacuum"] in ("", None)


def test_real_text_flows_through_analysis(tmp_path):
    db = _read(tmp_path, "q_db_size.20261201.txt", PSQL_DB)["q_db_size"][1]
    sz = _read(tmp_path, "q_table_size.20261201.txt", PSQL_SIZE)["q_table_size"][1]
    bl = _read(tmp_path, "q_table_bloat.20261201.txt", PSQL_BLOAT)["q_table_bloat"][1]
    a = D.analyse_dbstats(db, sz, bl, as_of=AS_OF)
    assert a["available"] and a["database"]["mb"] == pytest.approx(8410.063) and a["summary"]["total_tables"] == 3


def test_extractor_keeps_only_the_three_psql_exports():
    for n in ("q_db_size", "q_table_size", "q_table_bloat"):
        assert classify(f"logs/DB_Text/{n}.20261201.txt") == "db_dump"
    assert classify("logs/DB_Text/q_stat_activity.20261201.txt") != "db_dump"


# ---- database size rules --------------------------------------------------------------------------

@pytest.mark.parametrize("mb,sev,code", [(8410, "info", "PSQL_DB_SIZE_OK"), (20 * 1024 - 1, "info", "PSQL_DB_SIZE_OK"), (20 * 1024, "medium", "PSQL_DB_SIZE_WARNING"),
                                          (100 * 1024, "medium", "PSQL_DB_SIZE_WARNING"), (100 * 1024 + 1, "critical", "PSQL_DB_SIZE_CRITICAL")])
def test_database_size_bands(mb, sev, code):
    a = _a(db=_db(mb))
    assert a["database"]["severity"] == sev and code in {f["code"] for f in a["findings"]}


def test_database_size_recommendation_text():
    rec = lambda mb: " ".join(sum((f["recommendation"] for f in _a(db=_db(mb))["findings"] if f["code"].startswith("PSQL_DB_SIZE")), []))
    assert "archive old data" in rec(50 * 1024)
    c = rec(150 * 1024)
    assert "retention" in c and "archival" in c and "oversized tables" in c


def test_size_falls_back_to_table_sum_without_q_db_size():
    a = _a(db=[])
    assert a["database"]["basis"].startswith("q_table_size") and a["database"]["mb"] == pytest.approx(1852.01)


# ---- largest tables -------------------------------------------------------------------------------

def test_repeated_name_schema_pairs_are_summed_and_percent_of_db_is_correct():
    a = _a(db=_db(4000))
    by = {t["table"]: t for t in a["tables"]}
    assert by["events_meta"]["mb"] == 400 and len([t for t in a["tables"] if t["table"] == "events_meta"]) == 1
    assert by["reference_data_element"]["pct_of_db"] == 20.0 and a["tables"][0]["table"] == "reference_data_element"
    assert [t["table"] for t in a["top_tables"]][:3] == ["reference_data_element", "big_bloat", "events_meta"]
    assert by["reference_data_element"]["large"] and not by["events_meta"]["large"] and by["big_bloat"]["large"]


def test_largest_table_recommendation_mentions_reference_data_retention():
    f = [x for x in _a(db=_db(4000))["findings"] if x["code"] == "PSQL_LARGE_TABLE" and "reference_data_element" in x["title"]]
    assert f and "20.0%" in f[0]["observation"] and "review reference data retention" in f[0]["recommendation"][0].lower()


def test_tables_below_5_percent_are_not_called_out():
    titles = [f["title"] for f in _a(db=_db(100_000))["findings"] if f["code"] == "PSQL_LARGE_TABLE"]
    assert titles == []


# ---- bloat bands ----------------------------------------------------------------------------------

@pytest.mark.parametrize("pct,cls", [(0, "Healthy"), (9.99, "Healthy"), (10, "Moderate"), (20, "Moderate"), (20.01, "High"), (30, "High"), (30.01, "Critical"), (90, "Critical")])
def test_bloat_classes(pct, cls):
    assert D._bloat_class(pct) == cls


def test_findings_per_band_and_material_rule():
    a = _a()
    codes = {f["code"] for f in a["findings"]}
    by = {r["table"]: r for r in a["bloat"]}
    assert by["big_bloat"]["class"] == "High" and by["mid_bloat"]["class"] == "Moderate"
    assert by["user"]["class"] == "Critical" and by["user"]["material"]       # 2 MB table
    assert not by["tiny"]["material"] and by["tiny"]["class"] == "Critical" and by["tiny"]["rating"] == "Moderate"
    assert "tiny" not in [r["table"] for r in a["top_bloated"]]
    assert a["summary"]["ignored_small_tables"] == 1
    assert "PSQL_BLOAT_HIGH" in codes and "PSQL_BLOAT_CRITICAL" in codes     # user (2 MB) crosses 30%


def test_critical_bloat_requires_more_than_30_percent():
    only = [_b("big_bloat", 70, 30, pct=30.0), ]
    a = D.analyse_dbstats(_db(), [{"tablename": "big_bloat", "schemaname": "public", "mb": "50"}], only, as_of=AS_OF)
    codes = {f["code"] for f in a["findings"]}
    assert "PSQL_BLOAT_CRITICAL" not in codes and "PSQL_BLOAT_HIGH" in codes            # exactly 30% is still High
    only = [_b("big_bloat", 6999, 3001)]
    a = D.analyse_dbstats(_db(), [{"tablename": "big_bloat", "schemaname": "public", "mb": "50"}], only, as_of=AS_OF)
    f = [x for x in a["findings"] if x["code"] == "PSQL_BLOAT_CRITICAL"][0]
    assert "VACUUM FULL" in f["recommendation"][0] and "update/delete" in f["recommendation"][1]


def test_moderate_and_high_recommendations():
    a = _a(bloat=[_b("mid_bloat", 8_500, 1_500), _b("big_bloat", 7_900, 2_100)])
    by = {f["code"]: f for f in a["findings"]}
    assert "Monitor autovacuum" in by["PSQL_BLOAT_MODERATE"]["recommendation"][0] and by["PSQL_BLOAT_MODERATE"]["severity"] == "info"
    assert "manual VACUUM ANALYZE" in by["PSQL_BLOAT_HIGH"]["recommendation"][0] and by["PSQL_BLOAT_HIGH"]["severity"] == "high"


# ---- dead tuple / autovacuum ----------------------------------------------------------------------

def test_dead_tuple_ratio_over_15_percent_only():
    a = _a(bloat=[_b("a", 850, 150), _b("b", 849, 151), _b("c", 100_000, 100)])
    assert [r["table"] for r in a["bloat"] if r["dead_ratio_flag"]] == ["b"]
    f = [x for x in a["findings"] if x["code"] == "PSQL_DEAD_TUPLES"][0]
    assert "Autovacuum may be insufficient" in f["recommendation"][0] and "thresholds" in f["recommendation"][0]


def _av(bloat, **kw):
    a = _a(bloat=bloat, **kw)
    return a, {r["table"]: r for r in a["bloat"]}


FRESH = "2026-12-01 00:00:00+00"


def test_no_recent_autovacuum_is_measured_from_newest_stamp_and_is_not_a_failure_by_itself():
    a, by = _av([_b("ok", 1000, 10, av="2026-11-24 00:00:01+00"), _b("old", 1000, 10, av="2026-11-23 23:00:00+00"), _b("ref", 1000, 10, av=FRESH)], as_of=None)
    assert by["ok"]["av_status"] == "recent" and not by["ok"]["no_recent_autovacuum"]
    assert by["old"]["no_recent_autovacuum"] and by["old"]["autovacuum_age_days"] > 7
    assert by["old"]["av_status"] == "below_trigger" and not by["old"]["vacuum_review"]          # 10 dead tuples is far below 50 + 20% of 1,000 rows
    assert a["summary"]["no_recent_autovacuum"] == 1 and a["summary"]["vacuum_review"] == 0 and a["summary"]["as_of"].startswith("2026-12-01")
    assert not [f for f in a["findings"] if f["code"] == "PSQL_AUTOVACUUM_REVIEW"]
    f = [f for f in a["findings"] if f["code"] == "PSQL_AUTOVACUUM_NO_RECENT"][0]
    assert f["severity"] == "info" and "does not by itself indicate a problem" in f["observation"] and f["recommendation"] == []


@pytest.mark.parametrize("live,dead,flagged", [(1000, 250, False), (1000, 251, True), (100, 71, True), (100, 70, False), (0, 51, True), (0, 50, False)])
def test_vacuum_review_uses_the_postgresql_trigger_threshold_plus_scale_factor(live, dead, flagged):
    _, by = _av([_b("t", live, dead, av="2026-11-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    assert by["t"]["vacuum_trigger"] == int(50 + 0.2 * live)                  # dead tuples must EXCEED threshold + 20% of live rows
    assert by["t"]["vacuum_review"] is flagged and by["t"]["av_status"] == ("review" if flagged else "below_trigger")


def test_never_autovacuumed_table_is_judged_on_its_dead_tuples_not_its_missing_timestamp():
    _, by = _av([_b("never_big", 1000, 5000, av=""), _b("never_small", 1000, 20, av="", upd=900), _b("never_idle", 1000, 0, av="", upd=0), _b("ref", 1000, 0, av=FRESH)])
    assert by["never_big"]["av_status"] == "review" and by["never_big"]["never_autovacuumed"]
    assert by["never_small"]["av_status"] == "below_trigger" and not by["never_small"]["vacuum_review"]
    assert by["never_idle"]["av_status"] == "no_dead_tuples" and not by["never_idle"]["no_recent_autovacuum"]
    assert "none recorded" in by["never_big"]["av_reason"]


def test_recent_autovacuum_is_never_flagged_even_with_many_dead_tuples():
    _, by = _av([_b("busy", 1000, 9000, av="2026-11-30 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    assert by["busy"]["av_status"] == "recent" and not by["busy"]["no_recent_autovacuum"] and not by["busy"]["vacuum_review"]


def test_missing_statistics_are_reported_as_unknown_not_as_a_problem():
    row = _b("blank", 0, 0, av="2020-01-01 00:00:00+00")
    row["n_dead_tup"] = ""
    row["total"] = "5000"
    a, by = _av([row, _b("ref", 5000, 0, av=FRESH)])
    assert by["blank"]["av_status"] == "unknown" and by["blank"]["stats_missing"] and not by["blank"]["vacuum_review"]
    assert a["summary"]["autovacuum_unknown"] == 1 and a["summary"]["vacuum_review"] == 0
    f = [f for f in a["findings"] if f["code"] == "PSQL_AUTOVACUUM_UNKNOWN"][0]
    assert f["severity"] == "info" and "could not be assessed" in f["observation"]
    # without any collection time the age of an existing timestamp cannot be judged either
    a2 = D.analyse_dbstats(_db(), [], [_b("t", 1000, 5000, av="2020-01-01 00:00:00+00")])
    assert a2["bloat"][0]["av_status"] in ("review", "recent")                 # the table's own newest stamp becomes the reference


def test_small_tables_are_listed_but_not_counted():
    a, by = _av([_b("tiny", 5, 60, av="2020-01-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    assert not by["tiny"]["material"] and by["tiny"]["vacuum_review"] and a["summary"]["vacuum_review"] == 0


def test_review_finding_is_low_severity_evidence_based_and_never_recommends_vacuum_full():
    a, _ = _av([_b("big", 50_000, 40_000, av="2026-11-01 00:00:00+00"), _b("mid", 10_000, 2_500, av="2026-11-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    f = [f for f in a["findings"] if f["code"] == "PSQL_AUTOVACUUM_REVIEW"][0]
    assert f["severity"] == "low" and f["title"] == "Tables requiring vacuum review (2)" and a["summary"]["vacuum_review"] == 2
    text = " ".join([f["observation"]] + f["recommendation"] + f["evidence"])
    assert "not a confirmed maintenance failure" in text and "estimated autovacuum trigger" in text and "IBM Support" in text
    assert "VACUUM FULL" not in text and "elayed" not in text and "big: last autovacuum 2026-11-01" in text
    assert f["recommendation"][0].startswith("Review the listed tables")
    last = a["executive_summary"][-1]
    assert last.startswith("2 tables have dead tuples above the estimated autovacuum trigger") and "elayed" not in " ".join(a["executive_summary"])
    assert any(r["priority"] == "Low" for r in a["recommendations"])


def test_review_findings_feed_the_findings_engine_with_the_new_wording():
    a, _ = _av([_b("big", 50_000, 40_000, av="2026-11-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    fs = [f for f in fnd.build_findings({"dbstats": a}) if f["code"].startswith("PSQL_AUTOVACUUM")]
    assert [(f["code"], f["severity"], f["priority"]) for f in fs] == [("PSQL_AUTOVACUUM_REVIEW", "low", "P4")]
    assert "vacuum review" in fs[0]["title"].lower() and "elayed" not in fs[0]["title"] + fs[0]["observation"]


def test_table_specific_settings_are_not_assumed():
    a, _ = _av([_b("t", 1000, 5000, av="2026-11-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    t = a["thresholds"]
    assert t["autovacuum_window_days"] == 7 and t["autovacuum_trigger"] == {"base": 50, "scale_factor": 0.2, "basis": t["autovacuum_trigger"]["basis"]}
    assert "not in the collected data" in t["autovacuum_trigger"]["basis"]


def test_reassess_converts_a_result_stored_by_the_timestamp_only_rule():
    new = _a(bloat=[_b("big", 50_000, 40_000, av="2026-11-01 00:00:00+00"), _b("quiet", 5000, 0, av="2020-01-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)])
    old = {**new, "summary": {k: v for k, v in new["summary"].items() if k not in ("no_recent_autovacuum", "vacuum_review", "autovacuum_unknown", "autovacuum_model")} | {"autovacuum_stale": 21},
           "findings": [f for f in new["findings"] if not f["code"].startswith("PSQL_AUTOVACUUM")]
                       + [{"code": "PSQL_AUTOVACUUM_DELAYED", "severity": "medium", "title": "Delayed autovacuum (21)", "observation": "21 table(s)", "recommendation": ["Run VACUUM ANALYZE."], "evidence": []}],
           "executive_summary": new["executive_summary"][:-1] + ["Autovacuum shows delayed maintenance on 21 tables with dead tuples."], "thresholds": {"min_rows": 1000, "min_mb": 1.0, "stale_days": 7}}
    for r in old["bloat"]:
        for k in ("av_status", "av_label", "av_reason", "vacuum_trigger", "no_recent_autovacuum", "vacuum_review", "stats_missing"):
            r.pop(k, None)
        r["autovacuum_stale"] = True
    fixed = D.reassess(old)
    assert fixed["summary"]["autovacuum_model"] == D.AV_MODEL and "autovacuum_stale" not in fixed["summary"] and fixed["summary"]["vacuum_review"] == 1
    assert "PSQL_AUTOVACUUM_DELAYED" not in {f["code"] for f in fixed["findings"]} and "PSQL_AUTOVACUUM_REVIEW" in {f["code"] for f in fixed["findings"]}
    assert not [s for s in fixed["executive_summary"] if "elayed" in s] and fixed["executive_summary"][:-1] == new["executive_summary"][:-1]
    assert "stale_days" not in fixed["thresholds"] and all("autovacuum_stale" not in r for r in fixed["bloat"])
    assert [r["priority"] for r in fixed["recommendations"] if r["finding"].startswith("Tables requiring")] == ["Low", "Low"]
    assert D.reassess(fixed) == fixed                                                     # idempotent
    assert fixed["summary"]["total_tables"] == old["summary"]["total_tables"] and fixed["tables"] == old["tables"] and fixed["actions"] == old["actions"]


def test_old_autovacuum_name_is_gone_from_the_analysis_output():
    blob = repr(_a(bloat=[_b("big", 50_000, 40_000, av="2026-11-01 00:00:00+00"), _b("ref", 1000, 0, av=FRESH)]))
    assert "Delayed autovacuum" not in blob and "delayed maintenance" not in blob and "autovacuum_stale" not in blob


def test_autovacuum_age_uses_timezone_offsets():
    ts = D._parse_ts("2026-11-27 08:08:20.230883+05:30")
    assert ts == datetime(2026, 11, 27, 2, 38, 20) and D._parse_ts("") is None and D._parse_ts(None) is None


def test_no_dead_tuples_means_no_autovacuum_complaint():
    a = _a(bloat=[_b("quiet", 5000, 0, av="2020-01-01 00:00:00+00"), _b("recent", 5000, 5, av="2026-12-01 00:00:00+00")])
    assert not [f for f in a["findings"] if f["code"].startswith("PSQL_AUTOVACUUM")] and a["summary"]["no_recent_autovacuum"] == 0


# ---- recommended statements -----------------------------------------------------------------------

def test_reindex_needs_over_500mb_and_over_25_percent():
    def go(mb, dead):
        return D.analyse_dbstats(_db(), [{"tablename": "t", "schemaname": "public", "mb": str(mb)}], [_b("t", 100 - dead, dead, pct=float(dead))], as_of=AS_OF)
    assert [x["statement"] for x in go(501, 26)["actions"] if x["kind"] == "REINDEX"] == ["REINDEX TABLE public.t;"]
    assert not [x for x in go(500, 26)["actions"] if x["kind"] == "REINDEX"]
    assert not [x for x in go(501, 25)["actions"] if x["kind"] == "REINDEX"]
    assert not [x for x in go(600, 10)["actions"] if x["kind"] == "REINDEX"]


def test_vacuum_when_dead_over_10000_or_bloat_over_15_percent():
    def go(live, dead, pct):
        return D.analyse_dbstats(_db(), [{"tablename": "t", "schemaname": "public", "mb": "5"}], [_b("t", live, dead, pct=pct)], as_of=AS_OF)
    assert go(1_000_000, 10_001, 1.0)["actions"][0]["statement"] == "VACUUM ANALYZE public.t;"
    assert not go(1_000_000, 10_000, 1.0)["actions"]
    assert go(1_000, 190, 15.01)["actions"][0]["kind"] == "VACUUM ANALYZE"
    assert not go(1_000, 190, 15.0)["actions"]


def test_statements_quote_reserved_words_and_are_never_executed():
    a = _a()
    st = [x["statement"] for x in a["actions"]]
    assert 'VACUUM ANALYZE asset."user";' in st and "REINDEX TABLE public.big_bloat;" in st
    assert all(s.endswith(";") and s.split()[0] in ("VACUUM", "REINDEX") for s in st)
    import app.analysis.dbstats as mod
    src = Path(mod.__file__).read_text()
    assert not re.search(r"\b(execute|psycopg|subprocess|cursor)\b", src.split('"""', 2)[2])


# ---- summary / scoring ----------------------------------------------------------------------------

def test_executive_summary_text():
    a = _a(db=_db(4000))
    t = " ".join(a["executive_summary"])
    assert "The QRadar PostgreSQL database size is 3.9 GB." in t
    assert "large table" in t and "The largest table is reference_data_element" in t and "tables exhibit measurable bloat" in t
    assert "autovacuum" in a["executive_summary"][-1].lower() and "elayed" not in " ".join(a["executive_summary"])


def test_findings_feed_scores_and_executive_summary():
    a = _a()
    fs = fnd.build_findings({"dbstats": a})
    assert fs and {f["category"] for f in fs} == {"performance"} and all(f["code"].startswith("PSQL_") for f in fs)
    assert not any(f["code"] == "PSQL_DB_SIZE_OK" for f in fs)           # info-only findings are not scored
    avail = {c: True for c in scoring.CATEGORIES}
    assert scoring.score_categories(fs, avail)["performance"]["score"] < scoring.score_categories([], avail)["performance"]["score"]
    cats = scoring.score_categories(fs, avail)
    s = fnd.executive_summary({"dbstats": a}, scoring.overall(cats), cats, fs)
    assert any(h.startswith("PSQL Database Analysis:") for h in s["highlights"])


def test_healthy_database_creates_no_scored_findings():
    sizes = [{"tablename": "a", "schemaname": "public", "mb": "50"}, {"tablename": "b", "schemaname": "public", "mb": "40"}]
    a = D.analyse_dbstats(_db(), sizes, [_b("a", 10_000, 10), _b("b", 5_000, 5)], as_of=AS_OF)
    assert [f for f in fnd.build_findings({"dbstats": a}) if f["code"].startswith("PSQL_")] == [] and a["recommendations"][0]["priority"] == "Informational"


def test_recommendations_grouped_by_priority():
    groups = list(dbstats_report.findings_by_priority(_a()).items())
    assert [g[0] for g in groups][:2] == ["Critical", "High"] and all(g[1] for g in groups)


def test_empty_input_is_unavailable():
    a = D.analyse_dbstats(None, None, None)
    assert a["available"] is False and set(a["missing"]) == {"q_db_size", "q_table_size", "q_table_bloat"} and not dbstats_report.has_data(a)


# ---- reports --------------------------------------------------------------------------------------

def _model(a):
    return {"assessment": {"id": "x", "name": "t", "customer": "Acme", "consultant": "C", "source_filename": "b.tar.gz", "generated": "01 January 2026", "version": "7.5"},
            "config": {"title": "QRadar Health Check Assessment", "sections": ["cover", "dbstats"], "notes": "", "classification": "Confidential", "next_steps": [],
                       "logo_path": None, "full_log_source_inventory": False},
            "comments": {}, "scores": {"categories": {}, "overall": {}}, "summary": {"headline": "", "paragraphs": [], "highlights": []}, "environment": {},
            "topology": {"nodes": [], "edges": [], "ha": {"pairs": []}}, "deployment_checks": [], "notifications": {"items": []}, "offenses": {}, "logsources": {},
            "logsource_report": {}, "wincollect": {}, "applications": {"items": []}, "referencesets": {}, "dbstats": a, "performance_hosts": {}, "performance_assessments": [],
            "sizing": {}, "hosts": {}, "licensing": {}, "autoupdate": {}, "findings": [], "top_recommendations": [], "manifest": {}, "kb": {}, "plan": {}}


NEEDLES = ("PSQL Database Health", "PSQL Database Analysis", "Largest tables", "Most bloated tables", "Findings", "Recommendations", "Suggested actions",
           "reference_data_element", "VACUUM ANALYZE")


@pytest.fixture(scope="module")
def sample():
    return _a(db=_db(4000))


def test_report_helpers_limit_to_top_ten(sample):
    assert len(dbstats_report.largest_rows(sample)) <= 10 and len(dbstats_report.bloated_rows(sample)) <= 10
    assert dbstats_report.bloated_rows(sample)[0][0] == "user"


def test_pdf_section(sample):
    fitz = pytest.importorskip("pymupdf")
    text = " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(_model(sample)), filetype="pdf"))
    for n in NEEDLES + ("never executed", "Critical", "Informational"):
        assert n in text, n
    assert "tiny" not in text.split("Most bloated tables")[1].split("Findings")[0]


def test_docx_section(sample):
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(_model(sample))))
    text = re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode())
    for n in NEEDLES + ("never executed",):
        assert n in text.replace("&quot;", '"'), n
    assert len([n for n in z.namelist() if n.startswith("word/media/")]) >= 3          # three charts


def test_pptx_slide(sample):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(_model(sample))))
    slides = {n: re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)}
    hit = [n for n, t in slides.items() if "PSQL Database Health" in t]
    assert len(hit) == 1 and "Database Size" in slides[hit[0]] and "Total Tables" in slides[hit[0]]
    assert "../media/" in z.read(hit[0].replace("slides/", "slides/_rels/") + ".rels").decode()


def test_unavailable_report_says_so():
    a = D.analyse_dbstats(None, None, None)
    fitz = pytest.importorskip("pymupdf")
    text = " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(_model(a)), filetype="pdf"))
    assert "No PostgreSQL statistics" in text


def test_section_registered_after_reference_sets_and_old_configs_upgraded():
    from app.reports.model import ALL_SECTIONS, SECTION_LABELS, effective_sections
    assert SECTION_LABELS["dbstats"] == "PSQL Database Health" and ALL_SECTIONS.index("dbstats") == ALL_SECTIONS.index("referencesets") + 1
    old = [s for s in ALL_SECTIONS if s != "dbstats"]
    assert effective_sections(old).index("dbstats") == effective_sections(old).index("referencesets") + 1


# ---- API ------------------------------------------------------------------------------------------

def test_api_endpoint_and_report_sections(client, admin_headers, completed_assessment):
    r = client.get(f"/api/assessments/{completed_assessment}/dbstats", headers=admin_headers)
    d = r.json()
    assert r.status_code == 200 and "available" in d and "tables" in d and "bloat" in d and "findings" in d
    assert client.get("/api/assessments/does-not-exist/dbstats", headers=admin_headers).status_code in (404, 200)
    assert client.get(f"/api/assessments/{completed_assessment}/dbstats").status_code in (401, 403)
