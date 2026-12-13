"""Event Coalescing: sensordevice.coalesce_events -> Enabled / Disabled / Not Available, traced from every get_logs table format to the exports."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest

from app.analysis import coalescing as co
from app.analysis import logsources as la
from app.parsers import logsources as lp
from app.parsers.common import normalize_coalescing
from app.parsers.tables import iter_tables
from app.reports import coalescing_report, docx_report, pdf, pptx_report
from tests.test_a_dbstats import _model

TYPES = [{"id": "537", "devicetypename": "MicrosoftAzureMonitorAgent", "devicetypedescription": "Microsoft Azure Monitor Agent Linux"}]


def row(i, name, host, coalesce, **kw):
    return {"id": str(i), "devicename": name, "hostname": host, "deviceenabled": "t", "deployed": "t", "devicetypeid": "537", "coalesce_events": coalesce,
            "store_event_payload": "t", "eps60s": "0", **kw}


def parse(rows):
    ref = lp.build_ref({"sensordevicetype": TYPES})
    return lp.parse_log_sources(rows, ref=ref)


# ---- Boolean normalisation -------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected,label", [
    ("t", True, "Enabled"), ("f", False, "Disabled"), ("true", True, "Enabled"), ("false", False, "Disabled"), ("1", True, "Enabled"), ("0", False, "Disabled"),
    ("T", True, "Enabled"), (" F ", False, "Disabled"), (True, True, "Enabled"), (False, False, "Disabled"), (1, True, "Enabled"), (0, False, "Disabled"),
    (None, None, "Not Available"), ("", None, "Not Available"), ("\\N", None, "Not Available"), ("maybe", None, "Not Available"), ("NULL", None, "Not Available"),
])
def test_boolean_values_and_labels(raw, expected, label):
    assert normalize_coalescing(raw) is expected
    assert co.status_of({"coalescing_enabled": normalize_coalescing(raw)}) == label


def test_the_string_f_is_not_truthy():
    s = parse([row(1, "FW", "fw1", "f")])[0]
    assert s["coalescing_enabled"] is False and co.status_of(s) == "Disabled"
    assert not [x for x in parse([row(2, "X", "x", "f")]) if x["coalescing_enabled"]]


def test_missing_value_is_never_converted_to_false():
    s = parse([row(3, "Src", "h", None)])[0]
    assert s["coalescing_enabled"] is None and co.status_of(s) == "Not Available"
    assert co.assess(s | {"eps": 500})["risk"] == "Not Available"


# ---- the verified QRadar sample --------------------------------------------------------------------

def test_log_source_174_is_enabled():
    rows = [row(174, "Microsoft Azure Monitor Agent Linux @ macosx.apple.ibm.lab", "macosx.apple.ibm.lab", "t")]
    s = parse(rows)[0]
    assert (s["id"], s["name"], s["coalescing_enabled"]) == ("174", "Microsoft Azure Monitor Agent Linux @ macosx.apple.ibm.lab", True)
    res = la.analyse_log_sources(parse(rows))
    inv = res["sources"][0]
    assert inv["id"] == "174" and inv["coalescing_status"] == "Enabled" and inv["coalescing_enabled"] is True
    assert res["coalescing"]["enabled"] == 1 and res["coalescing"]["not_available"] == 0


# ---- ID mapping: never joined on name or hostname ---------------------------------------------------

def test_every_source_keeps_its_own_value_when_hostnames_and_names_are_shared():
    rows = [row(412, "Syslog @ 127.0.0.1", "127.0.0.1", "t"), row(64, "Syslog @ 127.0.0.1", "127.0.0.1", "f"),      # same name AND host, different ids
            row(3313, "Test-Protocolpush", "9.60.239.163", "t"), row(3315, "Test-Protocolpush", "9.60.239.163", "f")]
    by = {s["id"]: s["coalescing_enabled"] for s in parse(rows)}
    assert by == {"412": True, "64": False, "3313": True, "3315": False}


def test_each_unique_source_is_counted_once_and_counters_add_up():
    rows = [row(1, "A", "h", "t"), row(1, "A", "h", "t"), row(2, "B", "h", "f"), row(3, "C", "h", None), row(4, "D", "h", "false"), row(5, "E", "h", "1")]
    c = la.analyse_log_sources(parse(rows))["coalescing"]
    assert (c["total"], c["enabled"], c["disabled"], c["not_available"]) == (5, 2, 2, 1)
    assert c["enabled"] + c["disabled"] + c["not_available"] == c["total"]


# ---- every get_logs table format --------------------------------------------------------------------

EXPANDED = ("-[ RECORD 1 ]-------+------------------------------\nid                 | 174\ndevicename         | Microsoft Azure Monitor Agent Linux\n"
            "coalesce_events    | t\n-[ RECORD 2 ]-------+------------------------------\nid                 | 175\ndevicename         | Example FW\ncoalesce_events    | f\n")
PLAIN = " id  | devicename | coalesce_events \n-----+------------+-----------------\n 174 | Azure      | t\n 175 | FW         | f\n 176 | Other      | \n(3 rows)\n"
COPY = "COPY public.sensordevice (id, devicename, coalesce_events) FROM stdin;\n174\tAzure\tt\n175\tFW\tf\n176\tOther\t\\N\n\\.\n"
CSV = "id,devicename,coalesce_events\n174,Azure,t\n175,FW,false\n176,Other,\n"
INSERT = ("INSERT INTO sensordevice (id, devicename, coalesce_events) VALUES (174, 'Azure', true);\n"
          "INSERT INTO sensordevice (id, devicename, coalesce_events) VALUES (175, 'FW', false);\n")
REORDERED = " coalesce_events | id  | devicename \n-----------------+-----+------------\n f               | 175 | FW\n t               | 174 | Azure\n(2 rows)\n"


def _read(tmp_path: Path, name: str, text: str) -> list[dict]:
    p = tmp_path / name
    p.write_text(text)
    return [r for t, _, rows in iter_tables(p) if t.startswith("sensordevice") for r in rows]


@pytest.mark.parametrize("name,text,expected", [
    ("sensordevice.20261201.txt", PLAIN, {"174": True, "175": False, "176": None}),
    ("sensordevice.sql", COPY, {"174": True, "175": False, "176": None}),
    ("sensordevice.csv", CSV, {"174": True, "175": False, "176": None}),
    ("sensordevice_insert.sql", INSERT, {"174": True, "175": False}),
    ("sensordevice_reordered.txt", REORDERED, {"174": True, "175": False}),
])
def test_value_is_read_by_column_name_in_every_format(tmp_path, name, text, expected):
    got = {s["id"]: s["coalescing_enabled"] for s in parse(_read(tmp_path, name, text))}
    assert got == expected


def test_expanded_psql_records(tmp_path):
    rows = _read(tmp_path, "sensordevice.20261201.txt", EXPANDED)
    got = {s["id"]: s["coalescing_enabled"] for s in parse(rows)}
    assert got == {"174": True, "175": False}


def test_gzip_compressed_export(tmp_path):
    import gzip
    p = tmp_path / "sensordevice.csv.gz"
    p.write_bytes(gzip.compress(CSV.encode()))
    rows = [r for t, _, rs in iter_tables(p) for r in rs]
    assert {s["id"]: s["coalescing_enabled"] for s in parse(rows)} == {"174": True, "175": False, "176": None}


# ---- existing assessment refresh --------------------------------------------------------------------

def test_stored_assessment_without_status_is_refreshed_from_the_stored_raw_rows():
    """An assessment analysed before the fix has no coalescing_status; re-running the analysis over the stored raw rows fills it in."""
    raw = parse([row(174, "Azure @ h", "h", "t"), row(175, "FW @ h2", "h2", "f")])
    res = la.analyse_log_sources(raw)
    assert {s["id"]: s["coalescing_status"] for s in res["sources"]} == {"174": "Enabled", "175": "Disabled"}
    old = {k: v for k, v in res["sources"][0].items() if not k.startswith("coalescing")}
    assert "coalescing_status" not in old


def test_rows_stored_with_the_previous_key_still_resolve():
    assert co.status_of({"coalesce": True}) == "Enabled" and co.status_of({"coalesce": False}) == "Disabled" and co.status_of({"coalesce": None}) == "Not Available"
    assert co.status_of({}) == "Not Available"


# ---- recommendations --------------------------------------------------------------------------------

def src(name, eps, flag, **kw):
    return {"id": name, "name": name, "type": "Linux", "protocol": "Syslog", "status": "enabled", "eps": eps, "internal": False, "coalescing_enabled": flag, **kw}


def test_enabled_makes_no_savings_claim():
    a = co.assess(src("a", 500, True))
    assert a["message"] == "No configuration concern identified solely from the coalescing setting." and a["severity"] == "healthy"
    assert "saving" not in a["message"].lower() and "optimized" not in a["message"].lower()


def test_disabled_recommendation_is_conditional_and_never_critical():
    low = co.assess(src("a", 0.5, False))
    assert low["coalescing_status"] == "Disabled" and low["severity"] == "info" and low["case"] == "B"
    assert "Review whether individual event records are needed" in low["message"] and "limited" in low["message"]
    mod = co.assess(src("a", 10, False))
    assert mod["severity"] == "medium" and mod["case"] == "C"
    assert "If the source generates eligible repeated events" in mod["message"] and "may increase Ariel storage" in mod["message"]


def test_high_eps_without_coalescing_is_medium_unless_store_is_under_pressure():
    a = co.assess(src("Firewall01", 250, False))
    assert a["severity"] == "medium" and "high-volume log source" in a["message"]
    assert "licens" not in a["message"].lower() and "EPS consumption" not in a["message"]        # no licensing claim
    assert co.assess(src("Firewall01", 250, False), 60.0)["severity"] == "medium"
    d = co.assess(src("Firewall01", 250, False), 92.0)
    assert d["severity"] == "high" and d["case"] == "D" and "Potential event storage optimization opportunity" in d["message"]
    assert co.assess(src("Firewall01", 250, False), 96.0)["severity"] == "critical"            # only at the severe /store threshold


def test_storage_correlation_wording_and_no_causal_claim():
    c = co.analyse_coalescing([src(f"fw{i}", 100, False) for i in range(5)], 92.0)
    t = c["storage_correlation"]
    assert "Storage utilization is elevated" in t and "5 high-volume log sources have coalescing disabled" in t
    assert "Evaluate" not in t and "caused" not in t.lower() and "because" not in t.lower() and "operational requirements" in t
    assert co.analyse_coalescing([src("a", 100, False)], 50.0)["storage_correlation"] is None


def test_disabled_alone_never_raises_a_finding():
    from app.analysis import findings as fnd
    from tests.test_coalescing import src as full_src
    res = la.analyse_log_sources([full_src("a", 3, False), full_src("b", 2, False)])
    assert not [f for f in fnd.build_findings({"logsources": res}) if f["code"] == "LOGSOURCE_COALESCING_DISABLED"]


# ---- exports ----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def model():
    from app.analysis import critical as crit
    from app.analysis import findings as fnd
    from tests.test_coalescing import src as full_src
    rows = [full_src("Firewall01", 250, False), full_src("Proxy01", 20, False), full_src("Ok01", 90, True), full_src("NoData", 5, None)]
    ls = la.analyse_log_sources([dict(r) for r in rows], store_pct=96.0)
    fs = fnd.build_findings({"logsources": ls})
    for i, f in enumerate(fs):
        f["id"] = f"f{i}"
    c = crit.critical_findings(fs)
    m = _model({})
    m.update(logsources={k: v for k, v in ls.items() if k != "sources"}, logsource_report=la.report_view(ls, True), coalescing=ls["coalescing"], findings=fs, critical_findings=c,
             critical_lines=crit.executive_lines(c), remediation_actions=crit.remediation_actions(c),
             summary={"headline": "h", "paragraphs": ["p"], "highlights": ["x"], "critical_findings": crit.executive_lines(c)})
    m["config"]["sections"] = ["cover", "logsources", "coalescing"]
    m["config"]["full_log_source_inventory"] = True
    return m


def test_report_summary_rows_use_the_new_counters(model):
    co_ = model["logsource_report"]["coalescing"]
    h, v = coalescing_report.summary_rows(co_)
    assert h == ["Total Log Sources", "Coalescing Enabled", "Coalescing Disabled", "Not Available", "High EPS Sources Without Coalescing"]
    assert v[:4] == [4, 1, 2, 1] and v[1] + v[2] + v[3] == v[0]
    rows = coalescing_report.top_rows(co_)
    assert rows and rows[0][0] == "Firewall01" and rows[0][2] == "Disabled" and len(rows[0]) == 5 and "coalescing" in rows[0][4].lower()
    assert "NoData" not in [r[0] for r in rows] and "Ok01" not in [r[0] for r in rows]          # concise: only sources that carry a risk


def test_pdf_shows_status_recommendation_and_not_available(model):
    fitz = pytest.importorskip("pymupdf")
    t = " ".join(" ".join(p.get_text().split()) for p in fitz.open(stream=pdf.build_pdf(model), filetype="pdf"))
    for n in ("Event Coalescing Assessment", "Firewall01", "Disabled", "Recommendation", "Event repetition data not available"):
        assert n in t, n
    assert "Coalescing Unknown" not in t


def test_docx_shows_status_and_recommendation(model):
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(model)))
    t = re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode())
    for n in ("Event Coalescing Health Assessment", "Firewall01", "Disabled", "Recommendation"):
        assert n in t, n


def test_pptx_shows_status_and_recommendation(model):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(model)))
    text = [re.sub(r"<[^>]+>", " ", z.read(n).decode()) for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)]
    s = next(t for t in text if "Event Coalescing &amp; Storage Optimization" in t)
    for n in ("Firewall01", "Coalescing disabled", "recommendations"):
        assert n in s, n


def test_every_critical_and_high_finding_reaches_all_three_reports():
    from app.analysis import critical as crit
    from tests.test_coalescing import mk
    fs = [mk(f"C{i}", "licensing", "critical" if i % 2 else "high", f"Finding number {i:02d}") for i in range(23)]
    c = crit.critical_findings(fs)
    m = _model({})
    m.update(critical_findings=c, critical_lines=crit.executive_lines(c), remediation_actions=crit.remediation_actions(c))
    m["config"]["sections"] = ["cover"]
    titles = [x["title"] for x in c]
    assert len(titles) == 23
    fitz = pytest.importorskip("pymupdf")
    ptxt = " ".join(" ".join(p.get_text().split()) for p in fitz.open(stream=pdf.build_pdf(m), filetype="pdf"))
    dz = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(m)))
    dtxt = " ".join(re.sub(r"<[^>]+>", " ", dz.read("word/document.xml").decode()).split())
    pz = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(m)))
    xtxt = " ".join(" ".join(re.sub(r"<[^>]+>", " ", pz.read(n).decode()).split()) for n in pz.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
    for t in titles:
        assert t in ptxt and t in dtxt and t in xtxt, t
