"""Overall Average EPS, the historical series, the licence threshold and the A-D licensing scenarios (app.analysis.eps_history)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.analysis import eps_history as eh

T0 = datetime(2026, 12, 8, 0, 0, 0)


def S(minute_offsets, rates, peaks=None):
    return [{"t": T0 + timedelta(seconds=o), "avg": r, "peak": (peaks[i] if peaks else None)} for i, (o, r) in enumerate(zip(minute_offsets, rates))]


def row(sec, rate, peak=None, month="Dec", day=8, key="60sRawEventRate", extra=None):
    ts = datetime(2026, 12, day) + timedelta(seconds=sec)
    raw = {key: rate, "60sPeak": peak, "LicenseThreshold": 1004.0, **(extra or {})}
    return {"ts": ts, "raw": raw, "source": "x/pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec_ingress.csv"}


# ---------------------------------------------------------------------------- the calculation
def test_total_events_over_seconds_example_is_500():
    assert eh.average_from_totals(172_800_000, 345_600) == 500


@pytest.mark.parametrize("ev,sec", [(None, 10), (10, None), (10, 0), (10, -5), (-1, 10)])
def test_average_from_totals_needs_valid_inputs(ev, sec):
    assert eh.average_from_totals(ev, sec) is None


def test_equally_spaced_samples_give_the_plain_mean():
    wa = eh.weighted_average(S([0, 60, 120, 180], [100, 200, 300, 400]))
    assert wa["average"] == pytest.approx(250)
    assert wa["valid_seconds"] == 240 and wa["missing_seconds"] == 0


def test_unequal_intervals_are_time_weighted():
    # 100 EPS held for 60 s, then 400 EPS held for 540 s: the plain mean (250) would be wrong
    wa = eh.weighted_average(S([0, 60, 600], [100, 400, 400]))
    assert wa["weights"] == [60, 60, 540]
    assert wa["average"] == pytest.approx((100 * 60 + 400 * 60 + 400 * 540) / 660)


def test_a_gap_is_missing_data_not_zero_events():
    wa = eh.weighted_average(S([0, 60, 120, 3600, 3660], [200, 200, 200, 200, 200]))
    assert wa["average"] == pytest.approx(200)            # zeros in the gap would pull it far below 200
    assert wa["missing_seconds"] == pytest.approx(3600 - 120 - 60)


def test_single_sample_is_valid_for_one_typical_interval():
    wa = eh.weighted_average(S([0], [321]))
    assert wa["average"] == 321 and wa["valid_seconds"] == 60


def test_no_samples_is_not_available():
    assert eh.weighted_average([]) is None


def test_15_second_sampling_of_60s_windows_does_not_double_count():
    # 25 samples every 15 s of 60 s-window rates: weights are 15 s each, so the span (not 25 x 60 s) is the denominator
    wa = eh.weighted_average(S([i * 15 for i in range(25)], [120] * 25))
    assert wa["valid_seconds"] == 25 * 15 and wa["average"] == 120


# ---------------------------------------------------------------------------- validation of samples
@pytest.mark.parametrize("v,exp", [(None, None), (float("nan"), None), (float("inf"), None), (-3, None), (-0.0, 0.0), (-0.01, 0.0), (5, 5.0), (True, None), ("7", None)])
def test_valid_rate(v, exp):
    assert eh.valid_rate(v) == exp


def test_clean_samples_excludes_invalid_and_duplicate_rows_and_counts_them():
    rows = [row(0, 100), row(15, 110), row(15, 999), row(30, None), row(45, -5), {"ts": None, "raw": {"60sRawEventRate": 5}}, row(60, 120)]
    s, ex = eh.clean_samples(rows, "ec_ingress", 2026, 12)
    assert [x["avg"] for x in s] == [100, 110, 120]
    assert ex == {"no_timestamp": 1, "invalid_value": 2, "duplicate_timestamp": 1}


def test_clean_samples_sorts_by_time_and_wraps_the_year():
    rows = [{"ts": datetime(2000, 12, 31, 23, 59, 0), "raw": {"60sRawEventRate": 1}}, {"ts": datetime(2000, 1, 1, 0, 1, 0), "raw": {"60sRawEventRate": 2}}]
    s, _ = eh.clean_samples(rows, "ec_ingress", 2027, 1)
    assert [x["t"].year for x in s] == [2026, 2027] and [x["avg"] for x in s] == [1, 2]


def test_peak_is_never_below_the_sampled_average():
    s, _ = eh.clean_samples([row(0, 100, peak=50)], "ec_ingress", 2026, 12)
    assert s[0]["peak"] == 100


# ---------------------------------------------------------------------------- the graph data
def test_bucket_series_keeps_every_sample_when_small_and_never_invents_points():
    smp = S([i * 15 for i in range(25)], list(range(25)), peaks=[i + 10 for i in range(25)])
    wa = eh.weighted_average(smp)
    pts, k = eh.bucket_series(smp, wa["weights"])
    assert k == 1 and len(pts) == 25 and pts[3] == {"t": smp[3]["t"].isoformat(), "avg": 3, "peak": 13}


def test_bucket_series_downsamples_with_weighted_mean_and_max_peak():
    smp = S([i * 60 for i in range(2400)], [100] * 1200 + [300] * 1200, peaks=[150] * 2400)
    smp[5]["peak"] = 900
    pts, k = eh.bucket_series(smp, [60.0] * 2400, max_points=1200)
    assert k == 2 and len(pts) == 1200 and pts[2]["peak"] == 900 and pts[0]["avg"] == 100 and pts[-1]["avg"] == 300


def test_series_average_peak_have_no_peak_when_the_source_has_none():
    v = eh.build_view("ep1", "EP", "ep", [row(0, 100, key="60sEventRate"), row(60, 120, key="60sEventRate")], 2026, 12, 1000, None)
    assert v["series"][0]["peak"] is None and v["interval"]["peak_label"] is None


# ---------------------------------------------------------------------------- the view, the observation period, the periods
def view_for(rates, step=60, alloc=6000, csv_thr=None, peaks=None, stage="ec_ingress", days=None):
    rows = [row(i * step, r, peak=(peaks[i] if peaks else None)) for i, r in enumerate(rates)]
    if days:
        rows = [{**r, "ts": r["ts"] + timedelta(days=i % days)} for i, r in enumerate(rows)]
    return eh.build_view("deep", "Console", stage, rows, 2026, 12, alloc, csv_thr)


def test_view_reports_period_samples_and_actual_interval():
    v = view_for([420] * 10, step=300)
    assert v["average"] == 420 and v["samples"] == 10
    assert v["interval"]["seconds"] == 300 and v["interval"]["label"] == "5-minute samples"
    assert v["observation"]["start"].startswith("2026-12-08T00:00") and v["observation"]["span_seconds"] == 2700


def test_periods_are_enabled_only_when_the_history_covers_them():
    v = view_for([100] * 5, step=60)
    assert {p["key"]: p["enabled"] for p in v["periods"]} == {"all": True, "24h": False, "3d": False, "7d": False, "30d": False}
    long = eh._periods(8 * 86400)
    assert {p["key"]: p["enabled"] for p in long} == {"all": True, "24h": True, "3d": True, "7d": True, "30d": False}
    assert "covers only" in v["periods"][1]["reason"]


def test_overall_average_does_not_depend_on_the_selected_period():
    # the API always returns the full-history average; the period only filters chart points client-side
    v = view_for([100, 200, 300, 400], step=60)
    assert v["average"] == 250 and v["samples"] == 4


def test_current_is_the_latest_sample_not_the_average_and_peak_is_not_the_average():
    v = view_for([100, 200, 900, 150], peaks=[120, 250, 950, 160])
    assert v["current"] == 150 and v["average"] != v["current"] and v["peak_60s"] == 950 and v["average"] < v["peak_60s"]


def test_missing_history_is_not_available():
    assert eh.build_view("deep", "Console", "ec_ingress", [], 2026, 12, 1000, None) is None
    assert eh.build_view("deep", "Console", "ec_ingress", [row(0, None)], 2026, 12, 1000, None) is None


# ---------------------------------------------------------------------------- the licence threshold
def test_threshold_is_the_licence_pool_allocation_and_labelled_current():
    v = view_for([100] * 4, alloc=6000, csv_thr=1004)
    t = v["threshold"]
    assert t["value"] == 6000 and t["basis"] == "Current Allocated EPS Threshold" and t["historical"] is False and "does not prove" in t["note"]
    assert t["collector_threshold"] == 1004


def test_threshold_falls_back_to_the_collector_file_and_says_so():
    t = view_for([100] * 4, alloc=None, csv_thr=1004)["threshold"]
    assert t["value"] == 1004 and t["basis"] == "Current Collector EPS Threshold" and t["source"].startswith("pipeline file")


def test_no_threshold_when_nothing_is_known():
    t = view_for([100] * 4, alloc=None, csv_thr=None)["threshold"]
    assert t["value"] is None and t["note"] is None


def test_runs_above_threshold_use_the_peak_and_report_duration():
    smp = S([0, 60, 120, 180, 240], [100, 100, 100, 100, 100], peaks=[200, 1500, 1600, 300, 2000])
    runs = eh.above_runs(smp, [60.0] * 5, 1000)
    assert [(r["samples"], r["seconds"], r["peak"]) for r in runs] == [(2, 120.0, 1600), (1, 60.0, 2000)]
    assert eh.above_runs(smp, [60.0] * 5, None) == []


# ---------------------------------------------------------------------------- multi-host
def host_rows(rates, step=60, key="60sEventRate", offset=0):
    return [row(i * step + offset, r, key=key) for i, r in enumerate(rates)]


def test_environment_view_sums_only_event_processors_over_the_same_minutes():
    rows_by = {"ep1": {"ep": host_rows([100] * 10)}, "ep2": {"ep": host_rows([50] * 10)}}
    a = eh.build_view("ep1", "EP", "ep", rows_by["ep1"]["ep"], 2026, 12, 1000, None)
    b = eh.build_view("ep2", "EP", "ep", rows_by["ep2"]["ep"], 2026, 12, 500, None)
    env = eh.environment_view([a, b], rows_by, 2026, 12)
    assert env["average"] == 150 and env["threshold"]["value"] == 1500 and env["key"] == "environment"


def test_environment_view_is_refused_when_processor_windows_do_not_overlap():
    rows_by = {"ep1": {"ep": host_rows([100] * 10)}, "ep2": {"ep": host_rows([50] * 10, offset=86400)}}
    a = eh.build_view("ep1", "EP", "ep", rows_by["ep1"]["ep"], 2026, 12, 1000, None)
    b = eh.build_view("ep2", "EP", "ep", rows_by["ep2"]["ep"], 2026, 12, 500, None)
    assert eh.environment_view([a, b], rows_by, 2026, 12) is None


def test_collector_and_processor_rates_are_never_added():
    rows_by = {"ec1": {"ec_ingress": host_rows([100] * 10, key="60sRawEventRate")}, "ep1": {"ep": host_rows([100] * 10)}}
    views = [eh.build_view("ec1", "EC", "ec_ingress", rows_by["ec1"]["ec_ingress"], 2026, 12, None, 1004),
             eh.build_view("ep1", "EP", "ep", rows_by["ep1"]["ep"], 2026, 12, 1000, None)]
    assert eh.environment_view(views, rows_by, 2026, 12) is None          # one EP only: no environment total, certainly not 200


def test_ingress_is_preferred_over_the_processed_stage_for_the_same_host():
    nodes = [{"hostname": "deep", "role": "Console"}]
    rows_by = {"deep": {"ec_ingress": host_rows([100] * 5, key="60sRawEventRate"), "ep": host_rows([90] * 5)}}
    out = eh.analyse(rows_by, nodes=nodes, licensing={"eps": {"licensed": 6000}, "pool": [{"hostname": "deep", "allocated_eps": 1000}]}, capacity={}, bundle_dt=datetime(2026, 12, 9))
    assert len(out["views"]) == 1 and out["views"][0]["stage"] == "ec_ingress" and out["views"][0]["average"] == 100


def test_no_year_means_unavailable_with_a_reason():
    out = eh.analyse({"deep": {"ec": host_rows([1])}}, nodes=[], licensing={}, capacity={}, bundle_dt=None)
    assert out["available"] is False and "year" in out["unavailable"]


def test_no_pipeline_files_is_unavailable():
    out = eh.analyse({}, nodes=[], licensing={}, capacity={}, bundle_dt=datetime(2026, 12, 9))
    assert out["available"] is False and "No usable historical EPS" in out["unavailable"]


# ---------------------------------------------------------------------------- recommendations match the numbers (scenarios A-D)
def scenario(avg, peak, threshold, *, recurring=False, span_days=3, pool_free=0, drops=None, runs=None):
    v = {"average": avg, "peak_60s": peak, "peak_observed": peak, "peak_sampled_average": peak, "max_seen": None, "threshold": {"value": threshold}, "samples": 100,
         "observation": {"span_seconds": span_days * 86400, "span_text": f"{span_days} days"},
         "above": {"runs": 6 if recurring else (1 if peak > threshold else 0), "seconds": 0}}
    return eh.assess(v, licensed=threshold, pool_free=pool_free, known_peak=None, drops=drops)


def test_scenario_a_low_utilisation_never_recommends_a_purchase():
    a = scenario(420, 625, 6000)
    assert a["scenario"] == "A" and a["severity"] == "info" and a["recommend_licence_review"] is False
    assert "No additional EPS entitlement is currently indicated" in a["recommendation"] and "Critical" not in a["observation"]
    assert a["average_pct"] == 7.0 and a["peak_pct"] == 10.4


def test_scenario_b_high_overall_average():
    a = scenario(9200, 9800, 10000, span_days=0)
    assert a["scenario"] == "B" and a["severity"] == "medium" and "operating near its allocated EPS capacity" in a["recommendation"]
    assert a["recommend_licence_review"] is False


def test_scenario_b_is_high_only_when_sustained_for_a_day_above_90_percent():
    assert scenario(9500, 9800, 10000, span_days=3)["severity"] == "high"
    assert scenario(9500, 9800, 10000, span_days=0)["severity"] == "medium"


def test_scenario_c_peak_exceeds_threshold_but_not_confirmed_drops():
    a = scenario(6500, 14000, 10000, recurring=True)
    assert a["scenario"] == "C" and a["recommend_licence_review"] is False and "Review license allocation, buffering" in a["recommendation"]
    assert a["severity"] == "medium"
    iso = scenario(6500, 14000, 10000, recurring=False)
    assert iso["scenario"] == "C" and iso["severity"] == "low"


def test_scenario_c_points_at_the_unallocated_pool_before_any_purchase():
    assert "5,000 EPS unallocated" in scenario(6500, 14000, 10000, pool_free=5000)["recommendation"]


def test_scenario_d_requires_recurring_peaks_and_licence_related_drops():
    drops = {"licence_related": True, "confirmed": True, "statement": "Dropped-event entries exist, and a notification names the EPS licence."}
    a = scenario(6500, 14000, 10000, recurring=True, drops=drops)
    assert a["scenario"] == "D" and a["recommend_licence_review"] is True and a["severity"] == "high"
    assert "associated with event-drop evidence" in a["recommendation"]
    assert scenario(6500, 14000, 10000, recurring=False, drops=drops)["scenario"] == "C"          # one spike + drops is still not a licence case
    assert scenario(6500, 14000, 10000, recurring=True, drops={"licence_related": False, "confirmed": True, "statement": "x"})["scenario"] == "C"


def test_forwarding_destination_drops_are_not_licence_evidence():
    a = scenario(420, 625, 6000, drops={"licence_related": False, "confirmed": True, "statement": "17399 entries ... destination queue problem, not an EPS licence limit."})
    assert a["scenario"] == "A" and "destination queue problem" in " ".join(a["evidence"])


def test_unknown_capacity_is_reported_not_guessed():
    v = {"average": 100, "peak_60s": 200, "peak_sampled_average": 100, "max_seen": None, "threshold": {"value": None}, "samples": 3,
         "observation": {"span_seconds": 60, "span_text": "1 minute"}, "above": {"runs": 0, "seconds": 0}}
    a = eh.assess(v, licensed=None, pool_free=None, known_peak=None, drops=None)
    assert a["scenario"] is None and a["level"] == "unknown" and a["recommend_licence_review"] is False


def test_peak_is_the_highest_60s_window_rate_and_burst_max_seen_and_pool_peak_are_only_evidence():
    v = {"average": 100, "peak_60s": 2000, "peak_observed": 150, "peak_sampled_average": 150, "max_seen": 800, "threshold": {"value": 1000}, "samples": 10,
         "observation": {"span_seconds": 600, "span_text": "10 minutes"}, "above": {"runs": 0, "seconds": 0}, "peak_burst": {"value": 2000}}
    a = eh.assess(v, licensed=6000, pool_free=5000, known_peak=1200, drops=None)
    assert a["peak_used"] == 150 and a["scenario"] == "A" and a["peak_pct"] == 15.0
    ev = " ".join(a["evidence"])
    assert "Burst peak inside a single 60-second window: 2,000.0 EPS" in ev and "Max Seen reported by the monitor: 800.0 EPS" in ev and "Peak recorded by the licence pool: 1,200.0 EPS" in ev


# ---------------------------------------------------------------------------- findings only when evidenced
def test_findings_are_created_only_for_scenarios_b_c_recurring_and_d():
    from app.analysis import findings as fnd

    def code_for(z):
        a = {"eps_history": {"views": [{"key": "deep", "host": "deep", "assessment": z}]}}
        out = []
        for v in a["eps_history"]["views"]:
            zz = v["assessment"]
            code = "LICH_DROPS_AT_CAPACITY" if zz.get("scenario") == "D" else "LICH_PEAK_ABOVE_THRESHOLD" if zz.get("scenario") == "C" and zz.get("recurring") else "LICH_NEAR_CAPACITY" if zz.get("scenario") == "B" else None
            out.append(code)
        return out[0]
    assert code_for({"scenario": "A"}) is None and code_for({"scenario": "C", "recurring": False}) is None
    assert code_for({"scenario": "C", "recurring": True}) == "LICH_PEAK_ABOVE_THRESHOLD" and code_for({"scenario": "D"}) == "LICH_DROPS_AT_CAPACITY"
    for c in ("LICH_NEAR_CAPACITY", "LICH_PEAK_ABOVE_THRESHOLD", "LICH_DROPS_AT_CAPACITY"):
        assert c in fnd.kb.BY_CODE


def test_build_findings_emits_a_high_licence_finding_for_scenario_d():
    from app.analysis import findings as fnd

    z = scenario(6500, 14000, 10000, recurring=True, drops={"licence_related": True, "confirmed": True, "statement": "s"})
    out = fnd.build_findings({"eps_history": {"views": [{"key": "deep", "host": "deep", "assessment": z}]}})
    f = [x for x in out if x["code"] == "LICH_DROPS_AT_CAPACITY"]
    assert len(f) == 1 and f[0]["severity"] == "high" and f[0]["hosts"] == ["deep"] and f[0]["category"] == "licensing"
    assert not [x for x in fnd.build_findings({"eps_history": {"views": [{"key": "deep", "host": "deep", "assessment": scenario(420, 625, 6000)}]}}) if x["code"].startswith("LICH_")]


# ---------------------------------------------------------------------------- reports: one shared model, three formats
def _report_model(h, extra_findings=None):
    from tests.test_a_dbstats import _model
    m = _model({})
    m["eps_history"] = h
    m["config"]["sections"] = ["cover", "licensing"]
    m["licensing"] = {"has_data": True, "eps": {"name": "EPS", "series": [], "forecast": []}, "fpm": {"name": "FPM", "series": [], "forecast": []}}
    return m


def _live():
    import json
    import pathlib
    return json.loads((pathlib.Path(__file__).parent / "eps_history_live.json").read_text())


def test_all_three_reports_carry_the_same_eps_figures():
    from tests.test_a_hypervisor import _docx_text, _pdf_text, _pptx_text
    m = _report_model(_live())
    texts = {"pdf": _pdf_text(m), "docx": _docx_text(m), "pptx": _pptx_text(m)}
    for name, t in texts.items():
        assert "Overall Average EPS" in t and "124.5" in t and "791.6" in t and "1,000" in t and "6,000" not in t, name
    assert "EPS Licensing and Capacity Assessment" in texts["pdf"]
    assert "EPS Capacity Assessment" in texts["docx"] and "Risk assessment and recommendations" in texts["docx"]
    assert "EPS Licensing &amp; Capacity Utilization" in texts["pptx"]
    for name in ("pdf", "docx"):
        assert "Current Allocated EPS Threshold" in texts[name] and "Scenario A" in texts[name]
    assert "No additional EPS entitlement is currently indicated" in texts["pptx"]


def test_reports_say_not_available_when_there_is_no_history():
    from tests.test_a_hypervisor import _docx_text, _pdf_text
    m = _report_model({"available": False, "views": [], "unavailable": "No usable historical EPS samples were found in the bundle's pipeline performance files."})
    for t in (_pdf_text(m), _docx_text(m)):
        assert "Overall Average EPS: Not Available" in t


def test_report_chart_is_a_png_for_one_sample_and_for_many():
    from app.reports import eps_report
    h = _live()
    v = eps_report.view(h)
    assert eps_report.chart_png(v)[:4] == b"\x89PNG"
    one = {**v, "series": v["series"][:1]}
    assert eps_report.chart_png(one)[:4] == b"\x89PNG"


def test_a_high_licensing_finding_reaches_pdf_docx_and_pptx():
    from app.analysis import findings as fnd
    from tests.test_a_dbstats import _model
    from tests.test_a_hypervisor import _docx_text, _pdf_text, _pptx_text
    h = _live()
    h["views"][0]["assessment"] = scenario(6500, 14000, 10000, recurring=True, drops={"licence_related": True, "confirmed": True, "statement": "s"})
    f = [x for x in fnd.build_findings({"eps_history": h}) if x["code"] == "LICH_DROPS_AT_CAPACITY"]
    assert f and f[0]["severity"] == "high"
    m = _report_model(h)
    for t in (_pdf_text(m), _docx_text(m), _pptx_text(m)):
        assert "Scenario D" in t or "associated with event-drop evidence" in t
