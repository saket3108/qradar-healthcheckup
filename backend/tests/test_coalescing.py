"""Event Coalescing assessment (log sources) and the global Critical / High findings roll-up used by every export."""
from __future__ import annotations

import io
import re
import zipfile

import pytest

from app.analysis import coalescing as co
from app.analysis import critical as crit
from app.analysis import findings as fnd
from app.analysis import kb
from app.analysis import logsources as la
from app.parsers.common import normalize_coalescing, to_bool
from app.reports import coalescing_report, docx_report, pdf, pptx_report
from tests.test_a_dbstats import _model


def src(name, eps, coalesce, status="enabled", **kw):
    return {"id": name, "name": name, "identifier": name, "type": "Linux OS", "type_name": "Linux OS", "category": None, "protocol": "Syslog", "protocol_group": "Syslog",
            "protocol_id": "0", "protocol_method": "x", "protocol_table": None, "protocol_source_file": None, "protocol_confidence": 100, "status": status, "enabled": status == "enabled",
            "eps": eps, "peak_eps": eps, "last_event": "2026-11-01T11:59:00+00:00", "host": "EC1", "coalescing_enabled": coalesce, "internal": False, "wincollect": False,
            "autodiscovered": None, "sending_ip": None, "target_host": None, "status_raw": status, **kw}


# ---- status / risk tiers ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [("t", True), ("f", False), (None, None), ("", None), ("maybe", None)])
def test_parser_flag_values(raw, expected):
    assert to_bool(raw) is expected


@pytest.mark.parametrize("eps,enabled,risk,sev", [
    (125, True, "Healthy", "healthy"),                 # case A: enabled is healthy at any EPS
    (2, False, "Informational", "info"),               # case B: low volume
    (5, False, "Medium", "medium"), (50, False, "Medium", "medium"),        # case C: moderate volume (5-50 inclusive), no storage evidence
    (50.1, False, "Medium", "medium"), (250, False, "Medium", "medium"),    # high volume WITHOUT storage pressure stays Medium
])
def test_risk_tiers(eps, enabled, risk, sev):
    a = co.assess(src("x", eps, enabled))
    assert (a["risk"], a["severity"]) == (risk, sev)


def test_unknown_when_setting_missing_and_never_assumed_disabled():
    a = co.assess(src("x", 500, None))
    assert a["coalescing_status"] == "Not Available" and a["risk"] == "Not Available" and not a["applies"]


def test_disabled_and_internal_sources_are_not_assessed():
    assert not co.assess(src("x", 500, False, status="disabled"))["applies"]
    assert not co.assess(src("x", 500, False, internal=True))["applies"]


def test_store_pressure_escalates_only_high_volume_and_critical_needs_independent_evidence():
    assert co.assess(src("x", 80, False), 85.0)["severity"] == "high"
    assert co.assess(src("x", 80, False), 91.0)["severity"] == "high"          # 91% alone is not critical
    assert co.assess(src("x", 80, False), 96.0)["severity"] == "critical"      # at / above the disk-sentry maximum
    assert co.assess(src("x", 80, False), 85.0, {"use_pct": 85.0, "trend": {"days_to_full": 3.0}})["severity"] == "critical"   # filling within days
    assert co.assess(src("x", 80, False), 85.0, {"use_pct": 85.0, "trend": {"days_to_full": 60.0}})["severity"] == "high"
    assert co.assess(src("x", 20, False), 85.0)["severity"] == "medium"        # moderate volume is never escalated by pressure
    assert co.assess(src("x", 2, False), 99.0)["severity"] == "info"
    assert co.assess(src("x", 80, False), 40.0)["severity"] == "medium"


# ---- aggregate -------------------------------------------------------------------------------------

ROWS = [src("Firewall01", 250, False), src("Linux01", 450, False), src("Proxy01", 70, False), src("Mid01", 20, False), src("Tiny01", 1, False),
        src("Ok01", 300, True), src("Ok02", 10, True), src("Mystery", 99, None)]


def test_counts_and_top_risk():
    c = co.analyse_coalescing(ROWS)
    assert (c["total"], c["enabled"], c["disabled"], c["not_available"]) == (8, 2, 5, 1)
    assert c["high_eps_disabled"] == 3 and c["medium_eps_disabled"] == 1 and c["low_eps_disabled"] == 1
    assert c["top_risk"] == []                                                 # no storage pressure: nothing is High / Critical
    assert [r["log_source"] for r in c["records"]] == ["Linux01", "Firewall01", "Proxy01", "Mid01"] and c["review_count"] == 4
    assert c["enabled"] + c["disabled"] + c["not_available"] == c["total"]


def test_ai_findings_and_executive_summary_wording():
    c = co.analyse_coalescing(ROWS)
    assert "5 log sources have event coalescing disabled." in c["ai_findings"] and "3 of these sources exceed 50 EPS." in c["ai_findings"]
    assert "5 log sources were identified with event coalescing disabled" in c["executive_summary"]


def test_all_enabled_is_healthy_and_silent():
    c = co.analyse_coalescing([src("a", 100, True), src("b", 9, True)])
    assert c["severity"] == "healthy" and c["top_risk"] == [] and c["executive_summary"] is None and c["disabled_active"] == 0


def test_no_data_means_unavailable():
    c = co.analyse_coalescing([src("a", 100, None)])
    assert c["available"] is False and c["not_available"] == 1


def test_storage_and_retention_correlation_need_pressure():
    assert co.analyse_coalescing(ROWS, 50.0)["storage_correlation"] is None and co.analyse_coalescing(ROWS, 50.0)["retention_correlation"] is None
    c = co.analyse_coalescing(ROWS, 85.0)
    assert "Storage utilization is elevated" in c["storage_correlation"] and "3 high-volume log sources have coalescing disabled" in c["storage_correlation"]
    assert "caused" not in c["storage_correlation"] and "operational requirements" in c["storage_correlation"]
    none_hi = co.analyse_coalescing([src("a", 20, False), src("b", 3, True)], 85.0)   # no high-EPS source: only a gentle storage-review pointer
    assert none_hi["storage_correlation"] is None and none_hi["retention_correlation"]


def test_storage_optimization_score_drops_with_unoptimised_volume():
    good = co.analyse_coalescing([src("a", 100, True)])["storage_optimization_score"]
    bad = co.analyse_coalescing([src("a", 100, False)])["storage_optimization_score"]
    assert good == 100 and bad < 50


def test_health_score_is_only_ever_lowered():
    hs = {"score": 100, "label": "All healthy", "basis": "0 critical"}
    out = co.apply_to_health(hs, co.analyse_coalescing(ROWS))
    assert out["score"] < 100 and out["coalescing_adjusted"] and "event coalescing" in out["basis"]
    assert co.apply_to_health(hs, co.analyse_coalescing([src("a", 100, True)])) == hs
    low = {"score": 50, "label": "Significant issues", "basis": "x"}
    assert co.apply_to_health(low, co.analyse_coalescing(ROWS))["score"] == 50


# ---- integration with the log source analysis ------------------------------------------------------------

def test_analyse_log_sources_exposes_column_cards_and_inventory():
    r = la.analyse_log_sources([dict(s) for s in ROWS], store_pct=91.0)
    assert r["coalescing"]["high_eps_disabled"] == 3
    inv = {s["name"]: s for s in r["sources"]}
    assert inv["Firewall01"]["coalescing_status"] == "Disabled" and inv["Ok01"]["coalescing_status"] == "Enabled" and inv["Mystery"]["coalescing_status"] == "Not Available"
    assert inv["Firewall01"]["coalescing_risk"] == "High"
    assert la.report_view(r, True)["inventory"][0]["coalescing_status"] in ("Enabled", "Disabled", "Not Available")


def test_log_source_finding_generated_with_evidence_and_severity():
    r = la.analyse_log_sources([dict(s) for s in ROWS], store_pct=96.0)
    f = [x for x in fnd.build_findings({"logsources": r}) if x["code"] == "LOGSOURCE_COALESCING_DISABLED"]
    assert len(f) == 1 and f[0]["severity"] == "critical" and f[0]["category"] == "logsources"          # severe /store pressure is independent evidence
    assert any(e["name"] == "Firewall01" and e["eps"] == 250 for e in f[0]["evidence"])
    r1 = la.analyse_log_sources([dict(s) for s in ROWS], store_pct=91.0)
    assert [x for x in fnd.build_findings({"logsources": r1}) if x["code"] == "LOGSOURCE_COALESCING_DISABLED"][0]["severity"] == "high"
    r2 = la.analyse_log_sources([dict(s) for s in ROWS])          # no storage evidence: Medium optimisation opportunity, never High
    assert [x for x in fnd.build_findings({"logsources": r2}) if x["code"] == "LOGSOURCE_COALESCING_DISABLED"][0]["severity"] == "medium"
    ok = la.analyse_log_sources([src("a", 100, True)])
    assert not [x for x in fnd.build_findings({"logsources": ok}) if x["code"] == "LOGSOURCE_COALESCING_DISABLED"]
    assert kb.BY_CODE["LOGSOURCE_COALESCING_DISABLED"].recommendation


def test_executive_summary_mentions_coalescing_and_lists_critical_findings():
    ls = la.analyse_log_sources([dict(s) for s in ROWS], store_pct=96.0)
    a = {"logsources": ls}
    fs = fnd.build_findings(a)
    s = fnd.executive_summary(a, {"score": 70, "risk_level": "Medium", "grade": "C", "maturity_level": "x",
                                   "severity_totals": {"critical": 1, "high": 1, "medium": 0, "low": 0}}, {"logsources": {"label": "Log Sources", "score": 60}}, fs)
    assert any(h.startswith("Event Coalescing:") for h in s["highlights"])
    assert any("event coalescing" in x.lower() for x in s["critical_findings"]) and s["critical_findings"][0].startswith("Critical")


# ---- critical findings roll-up ---------------------------------------------------------------------

def mk(code, cat, sev, title, obs="x", i=None):
    return {"id": i or title, "code": code, "category": cat, "severity": sev, "priority": "P1" if sev == "critical" else "P2", "title": title, "observation": obs,
            "impact": "imp", "business_impact": "biz", "recommendation": ["Do the thing."], "status": "open", "evidence": None}


def test_only_critical_and_high_are_included_and_ranked():
    fs = [mk("A", "performance", "low", "low"), mk("B", "licensing", "high", "h1"), mk("C", "deployment", "critical", "c1"), mk("D", "applications", "medium", "m"),
          mk("E", "notifications", "high", "h0"), mk("F", "x", "critical", "dismissed")]
    fs[-1]["status"] = "dismissed"
    out = crit.critical_findings(fs)
    assert [c["severity"] for c in out] == ["critical", "high", "high"] and [c["rank"] for c in out] == [1, 2, 3]
    assert {c["title"] for c in out} == {"c1", "h1", "h0"}


def test_store_utilisation_from_several_modules_is_one_finding():
    fs = [mk("DISK_CAPACITY", "performance", "critical", "Disk usage /store on EP1", "[EP1] /store 93%"), mk("SIZING_STORAGE", "infrastructure", "high", "Storage sizing: EP1", "/store small"),
          mk("NOTIF_BACKUP_PARTITION_FULL", "notifications", "high", "Backup partition", "/store/backup full"),
          mk("DISK_CAPACITY", "performance", "critical", "Disk usage /var/log", "[EP1] /var/log 99%")]
    out = crit.critical_findings(fs)
    store = [c for c in out if c["key"] == "store"]
    assert len(store) == 1 and store[0]["count"] == 3 and set(store[0]["modules"]) == {"Performance", "Infrastructure", "Notifications"}
    assert len(out) == 2                                     # /var/log is a different problem and stays separate


def test_exec_lines_actions_and_empty_case():
    out = crit.critical_findings([mk("A", "licensing", "critical", "Licence exceeded")])
    assert crit.executive_lines(out)[0].startswith("Critical: Licence exceeded")
    assert crit.remediation_actions(out)[0]["severity"] == "Critical"
    assert coalescing_report.counts_line([]) == "No critical or high-risk findings were identified."
    assert "1 critical and 0 high-risk" in coalescing_report.counts_line(out)


def test_clip_never_cuts_mid_word():
    t = coalescing_report.clip("alpha beta gamma delta epsilon", 14)
    assert t == "alpha beta..." and coalescing_report.clip("short", 50) == "short"


# ---- exports ---------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def model():
    ls = la.analyse_log_sources([dict(s) for s in ROWS], store_pct=96.0)
    fs = fnd.build_findings({"logsources": ls})
    for i, f in enumerate(fs):
        f["id"] = f"f{i}"
    fs += [dict(fnd.make_finding("DISK_CAPACITY", source="perf", severity="critical", observation="[EP1] /store is 91% used", title="Disk usage /store on EP1"), id="d1"),
           dict(fnd.make_finding("LIC_EXPIRING", source="licensing", severity="high", observation="Licence expires in 10 days.", category="licensing"), id="l1")]
    c = crit.critical_findings(fs)
    m = _model({})
    m.update(logsources={k: v for k, v in ls.items() if k != "sources"}, logsource_report=la.report_view(ls, True), coalescing=ls["coalescing"], findings=fs, critical_findings=c,
             critical_lines=crit.executive_lines(c), remediation_actions=crit.remediation_actions(c),
             summary={"headline": "Overall health 70/100", "paragraphs": ["p"], "highlights": ["h"], "critical_findings": crit.executive_lines(c)})
    m["config"]["sections"] = ["cover", "executive_summary", "logsources", "coalescing"]
    m["config"]["full_log_source_inventory"] = True
    return m


def _pdf_text(m):
    fitz = pytest.importorskip("pymupdf")
    return "\n".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(m), filetype="pdf"))


def test_pdf_critical_summary_first_and_coalescing_section(model):
    t = _pdf_text(model)
    first = t.index("Critical Findings Summary", t.index("Contents") + 10)
    assert first < t.index("Executive Summary", first) < t.index("Log Source Analysis", first)
    for n in ("Critical Findings Requiring Attention", "Event Coalescing Assessment", "Detailed Analysis of High and Critical Findings", "Coalescing enabled", "Findings (", "Recommendation", "Firewall01", "Linux01",
              "Evidence:", "Impact:", "Recommendation:", "License", "Storage Optimization Score", "Event repetition data not available"):
        assert n in t, n
    assert t.count("Store (/store) utilisation") >= 1


def test_pdf_shows_critical_findings_even_when_section_not_selected(model):
    m = {**model, "config": {**model["config"], "sections": ["cover"]}}
    assert "Critical Findings Summary" in _pdf_text(m) and "License" in _pdf_text(m)


def test_docx_contains_critical_summary_remediation_and_coalescing(model):
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(model)))
    t = re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode()).replace("&amp;", "&")
    for n in ("Critical Findings Summary", "Priority Remediation Actions", "Critical Findings Requiring Attention",
              "Event Coalescing Health Assessment", "Potential Impact", "Firewall01", "Coalescing"):
        assert n in t, n
    assert t.index("Critical Findings Summary") < t.index("Executive Summary")


def test_pptx_has_critical_findings_slide_after_cover_and_coalescing_slide(model):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(model)))
    names = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    text = [re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in names]
    assert "Legal notes and disclaimer" in text[1]        # slide 2 is the Legal Notes and Disclaimer; Critical Findings follow it
    assert "Critical Findings" in text[2] and "1 critical and 1 high-risk" in text[2] and "License" in text[2] and "Store (/store) utilisation" in text[2]
    assert "Log Sources, Performance" in text[2]           # coalescing evidence is merged into the one correlated storage finding
    assert any("Event Coalescing &amp; Storage Optimization" in t and "Firewall01" in t for t in text)
    assert next(i for i, t in enumerate(text) if "Executive Summary" in t) > 2


def test_pptx_lists_every_critical_finding_over_extra_slides():
    fs = [mk(f"C{i}", "licensing", "high", f"finding {i}") for i in range(14)]
    c = crit.critical_findings(fs)
    m = _model({})
    m.update(critical_findings=c, critical_lines=crit.executive_lines(c), remediation_actions=crit.remediation_actions(c))
    assert len(pptx_report.build_payload(m)["model"]["critical_findings"]) == 14             # nothing is cut from the payload
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(m)))
    names = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
    text = [re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in names]
    crit_slides = [t for t in text if "Critical Findings (" in t]
    assert len(crit_slides) == 2 and "1 of 2" in crit_slides[0] and "2 of 2" in crit_slides[1]
    joined = " ".join(crit_slides)
    assert all(f"finding {i}" in joined for i in range(14)) or all(c_["title"] in joined for c_ in c)
