"""Offense inventory by status from the PostgreSQL offense table export (DB_Text/offenses_by_active_count)."""
from __future__ import annotations

import io
import re
import tarfile
import zipfile

import pytest

from app.analysis import offense_inventory as inv
from app.analysis import offenses as off
from app.ingestion.classify import classify


def table(rows: list[tuple[int, object]], footer: bool = True) -> str:
    """psql aligned output of ``select count(*), active_code from offense group by active_code;``"""
    out = ["select count(*), active_code from offense group by active_code;", " count | active_code ", "-------+-------------"]
    out += [f" {n:>5} | {c:>11}" for n, c in rows]
    if footer:
        out.append(f"({len(rows)} rows)" if len(rows) != 1 else "(1 row)")
    return "\n".join(out) + "\n\n"


REF = table([(95, 1), (3, 2), (3, 3)])
PATH = "DB_Text/offenses_by_active_count.20261201.txt"


def _inv(files: dict[str, str]) -> dict:
    return inv.build_inventory(files)


def _view(i: dict | None, **kw) -> dict:
    return off.analyse_offenses(kw.get("notifs"), kw.get("supplied"), kw.get("log"), i)


# ------------------------------------------------------------------------------------------------ classification / parsing
def test_the_export_is_extracted_not_just_catalogued():
    assert classify("logs/DB_Text/offenses_by_active_count.20261201.txt") == "db_dump"
    assert classify("DB_Text/offenses_by_active_count.20261201.txt") == "db_dump"
    assert classify("DB_Text/other_thing.20261201.txt") == "other"


@pytest.mark.parametrize("text", [
    REF,
    "count|active_code\n95|1\n3|2\n3|3\n(3 rows)\n",                       # psql -A
    "count,active_code\n95,1\n3,2\n3,3\n",                                  # csv
    "count\tactive_code\n95\t1\n3\t2\n3\t3\n",                              # tsv
    "active_code,count\n1,95\n2,3\n3,3\n",                                  # column order follows the header
])
def test_parser_accepts_the_common_formats(text):
    assert inv.parse_status_counts(text)["counts"] == {"1": 95, "2": 3, "3": 3}


# ------------------------------------------------------------------------------------- 1. reference counts -> total 101
def test_reference_counts_and_utilization():
    i = _inv({PATH: REF})
    assert (i["active"], i["dormant"], i["inactive"], i["total"]) == (95, 3, 3, 101)
    assert i["snapshot_date"] == "2026-12-01" and i["state"] == "ok"
    o = _view(i)
    assert o["stats"] == {"total": 101, "active": 95, "inactive": 3, "dormant": 3}
    assert o["thresholds"]["active"]["utilization_pct"] == 3.8 and o["thresholds"]["total"]["utilization_pct"] == 0.101
    assert o["counts_source"]["type"] == "database" and o["source_label"] == "Source: PostgreSQL offense table"
    assert o["thresholds"]["active"]["limit"] == 2500 and o["thresholds"]["total"]["limit"] == 100_000
    assert o["reconciliation"]["ok"] is True and o["warnings"] == []
    text = " ".join(r["text"] for r in o["recommendations"])
    assert "3.8%" in text and "0.101%" in text
    assert "healthy" not in text.lower().replace("offense handling is healthy", "")     # below the limits is never "healthy" on its own


# ------------------------------------------------------------------------------------------- 2. confirmed zero inactive
def test_a_status_missing_from_a_complete_snapshot_is_a_confirmed_zero():
    i = _inv({PATH: table([(95, 1), (3, 2)])})
    assert i["inactive"] == 0 and i["total"] == 98
    o = _view(i)
    assert o["stats"]["inactive"] == 0 and o["stats"]["total"] == 98


def test_an_empty_console_table_is_a_confirmed_zero():
    i = _inv({PATH: table([], footer=False).replace("\n\n", "\n(0 rows)\n")})
    assert i["available"] and i["state"] == "empty" and (i["active"], i["dormant"], i["inactive"], i["total"]) == (0, 0, 0, 0)


# ------------------------------------------------------------------------------------------ 3. table missing -> N/A
@pytest.mark.parametrize("files", [
    {},
    {PATH: 'ERROR:  relation "offense" does not exist\nLINE 1: select count(*), active_code from offense group by active_code;\n'},
    {PATH: "select count(*), active_code from offense group by active_code;\n count | active_code \n-------+------\n   95 |  1\n(3 rows)\n"},   # truncated
    {PATH: "garbage"},
])
def test_missing_or_unreadable_table_never_invents_zero(files):
    i = _inv(files)
    assert i["available"] is False and i["inactive"] is None and i["total"] is None and i["reason"]
    o = _view(i)
    assert o["stats"] == {"total": None, "active": None, "inactive": None, "dormant": None}
    assert o["counts_source"] is None and o["source_label"] == "Offense Inventory: Not Available"
    assert o["thresholds"]["total"]["utilization_pct"] is None


def test_without_a_snapshot_the_magistrate_log_is_labelled_as_observed_and_inactive_stays_not_available():
    log = {"available": True, "files": ["var/log/qradar.log"], "samples": 10, "active": 97, "dormant": 2, "last_seen": "2026-12-01T10:00:00", "peak_active": 99}
    o = _view(_inv({}), log=log)
    assert o["counts_source"]["type"] == "magistrate_log" and o["source_label"] == "Source: Magistrate log observations"
    assert o["stats"]["inactive"] is None and o["stats"]["total"] is None
    assert o["thresholds"]["total"]["lower_bound"] == 99


# ------------------------------------------------------------------------------------------- 4. no double counting
def _tgz(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def test_duplicate_copies_are_never_added_up():
    i = _inv({PATH: REF, "logs_ep_20261201_abcd1234/" + PATH: REF, "other/" + PATH.replace("0261201", "0261130"): REF})
    assert i["total"] == 101 and len(i["ignored_duplicates"]) == 2 and i["conflicts"] == []
    assert i["file"] == PATH


def test_console_copy_wins_over_a_managed_host_replica_and_differences_are_flagged():
    other = table([(1, 1)])
    i = _inv({PATH: REF, "logs_ep_20261201_abcd1234/" + PATH: other})
    assert i["total"] == 101 and len(i["conflicts"]) == 1
    assert any("not added up" in w for w in _view(i)["warnings"])


def test_empty_managed_host_tables_do_not_confirm_a_zero_inventory():
    nested = "logs_ep_20261201_abcd1234/" + PATH
    i = _inv({nested: "select 1;\n count | active_code \n-------+------\n(0 rows)\n"})
    assert i["available"] is False and "managed-host" in i["reason"]
    i = _inv({nested: "select 1;\n count | active_code \n-------+------\n(0 rows)\n", "logs_con_20261201_abcd1234/" + PATH: REF})
    assert i["total"] == 101 and i["nested_only"] is True        # a console package wrapped in a folder is accepted, but flagged


def test_archive_scan_reads_nested_packages_once(tmp_path):
    ep = _tgz({"logs_ep_20261201_abcd1234/" + PATH: table([], footer=False).replace("\n\n", "\n(0 rows)\n").encode()})
    con = _tgz({"logs_con_20261201_abcd1234/" + PATH: REF.encode()})
    outer = tmp_path / "bundle.tar.gz"
    outer.write_bytes(_tgz({"logs_ep_20261201_abcd1234.tar.gz": ep, "logs_con_20261201_abcd1234.tar.gz": con, "readme.txt": b"x"}))
    r = inv.scan_archive(outer)
    assert (r["active"], r["dormant"], r["inactive"], r["total"]) == (95, 3, 3, 101)
    z = tmp_path / "bundle.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(PATH, REF)
    assert inv.scan_archive(z)["total"] == 101
    assert inv.scan_archive(tmp_path / "missing.tar.gz")["available"] is False


# ------------------------------------------------------------------------------------------ 5. unknown status codes
def test_unknown_status_codes_are_preserved_flagged_and_counted_in_the_total():
    i = _inv({PATH: table([(169, 1), (1387, 2), (127907, 3), (2, 0)])})
    assert i["total"] == 129465 and i["unknown_total"] == 2 and i["unknown_codes"] == [{"code": "0", "count": 2}]
    o = _view(i)
    assert o["stats"]["total"] == 129465 and o["thresholds"]["total"]["status"] == "critical"
    assert o["reconciliation"]["ok"] is False and o["reconciliation"]["difference"] == 2
    assert "code 0: 2" in o["warnings"][0] and o["counts_source"]["unknown_codes"] == [{"code": "0", "count": 2}]
    assert any(r["title"] == "Offenses with unknown status codes" for r in o["recommendations"])
    assert i["status_counts"]["0"] == 2
    assert inv.parse_status_counts(table([(4, "")]))["counts"] == {"NULL": 4}


# ---------------------------------------------------------------------------- 6. historical logs stay separate
def test_historical_magistrate_samples_never_mix_into_the_inventory():
    log = {"available": True, "files": ["var/log/qradar.log"], "samples": 86, "active": 97, "dormant": 2, "first_seen": "2026-11-01T00:00:00",
           "last_seen": "2026-12-01T10:00:00", "peak_active": 110, "peak_dormant": 9, "transitions": {"made_dormant": 5, "set_inactive": 1},
           "purge": {"runs": 3, "purged": 0, "retention_seconds": 2592000, "last_run": "2026-11-30T02:00:00"}}
    o = _view(_inv({PATH: REF}), log=log)
    assert o["stats"]["active"] == 95 and o["stats"]["dormant"] == 3          # not 97 / 2
    assert o["historical"]["active"] == 97 and o["historical"]["peak_active"] == 110 and "trend only" in o["historical"]["note"]
    assert o["activity"] == {"made_dormant": 5, "set_inactive": 1} and o["purge"]["runs"] == 3
    assert o["thresholds"]["total"].get("lower_bound") is None and o["missing"] == []


def test_consultant_counts_do_not_override_the_database_snapshot():
    o = _view(_inv({PATH: REF}), supplied={"total": 200, "active": 150, "inactive": 50, "dormant": 0})
    assert o["stats"]["total"] == 101 and o["counts_source"]["type"] == "database"
    assert any("consultant" in w for w in o["warnings"])


def test_limit_notifications_are_reported_as_processing_events_not_inventory():
    n = [{"id": "38750050", "occurrences": 3, "last_seen": "2026-11-20T00:00:00"}]
    o = _view(_inv({PATH: REF}), notifs=n)
    assert o["limit_notifications"][0]["metric"] == "active"
    assert any(r["title"] == "Offense limit notifications in the collected logs" for r in o["recommendations"])


# --------------------------------------------------------------- 7 + 8. existing assessment, GUI = PDF = DOCX = PPTX
@pytest.fixture(scope="module")
def ref_assessment(client, admin_headers, sample_bundle, tmp_path_factory):
    """The sample bundle plus a 95 / 3 / 3 offense table export, analysed through the real pipeline."""
    from app.pipeline import dispatch

    out = tmp_path_factory.mktemp("offbundle") / "reference.tar.gz"
    with tarfile.open(sample_bundle, "r:gz") as src, tarfile.open(out, "w:gz") as dst:
        for m in src:
            dst.addfile(m, src.extractfile(m) if m.isreg() else None)
        data = REF.encode()
        ti = tarfile.TarInfo(PATH)
        ti.size = len(data)
        dst.addfile(ti, io.BytesIO(data))
    with open(out, "rb") as fh:
        up = client.post("/api/uploads/direct", files={"file": ("reference.tar.gz", fh, "application/gzip")}, headers=admin_headers)
    assert up.status_code == 201, up.text
    r = client.post("/api/assessments", json={"upload_id": up.json()["upload_id"], "customer_name": "Offense Ref", "consultant_name": "QA"}, headers=admin_headers)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    dispatch.wait_idle(180)
    assert client.get(f"/api/assessments/{aid}", headers=admin_headers).json()["status"] in ("completed", "partial")
    return aid


def test_the_pipeline_stores_the_snapshot_and_the_api_serves_it(client, admin_headers, ref_assessment):
    o = client.get(f"/api/assessments/{ref_assessment}/offenses", headers=admin_headers).json()
    assert o["stats"] == {"total": 101, "active": 95, "inactive": 3, "dormant": 3}
    assert o["counts_source"]["type"] == "database" and o["source_label"] == "Source: PostgreSQL offense table"
    assert o["thresholds"]["active"]["utilization_pct"] == 3.8 and o["thresholds"]["total"]["utilization_pct"] == 0.101
    assert client.get(f"/api/assessments/{ref_assessment}/overview", headers=admin_headers).json()["offenses"]["stats"]["total"] == 101


def test_an_assessment_analysed_before_the_fix_is_corrected_from_its_original_upload(client, admin_headers, ref_assessment):
    """Simulate a pre-fix assessment (no stored inventory, export never extracted): it is re-read from the stored upload, no new upload."""
    from sqlalchemy import delete
    from app.core.config import get_settings
    from app.db.base import session_scope
    from app.db.models import AssessmentData

    for f in (get_settings().assessments_dir / ref_assessment / "extracted").rglob("offenses_by_active_count.*"):
        f.unlink()
    with session_scope() as db:
        db.execute(delete(AssessmentData).where(AssessmentData.assessment_id == ref_assessment, AssessmentData.key == "a_offense_inventory"))
    o = client.get(f"/api/assessments/{ref_assessment}/offenses", headers=admin_headers).json()
    assert o["stats"] == {"total": 101, "active": 95, "inactive": 3, "dormant": 3}
    with session_scope() as db:                                  # persisted: a second read does not need the upload any more
        assert db.query(AssessmentData).filter_by(assessment_id=ref_assessment, key="a_offense_inventory").count() == 1


def test_unrelated_assessments_keep_their_own_numbers(client, admin_headers, ref_assessment, completed_assessment):
    o = client.get(f"/api/assessments/{completed_assessment}/offenses", headers=admin_headers).json()
    assert o["stats"]["total"] != 101 and (o["counts_source"] or {}).get("type") != "database"


def test_gui_pdf_docx_and_pptx_show_the_same_numbers(client, admin_headers, ref_assessment):
    from app.db.base import session_scope
    from app.db.models import Assessment
    from app.reports import offenses_report
    from app.reports.docx_report import build_docx
    from app.reports.model import build_report_model
    from app.reports.pdf import build_pdf

    gui = client.get(f"/api/assessments/{ref_assessment}/offenses", headers=admin_headers).json()
    with session_scope() as db:
        model = build_report_model(db, db.get(Assessment, ref_assessment))
    assert model["offenses"]["stats"] == gui["stats"] and model["offenses"]["counts_source"] == gui["counts_source"]
    assert model["offenses"]["thresholds"] == gui["thresholds"]
    rows = dict(offenses_report.summary_rows(model["offenses"]))
    assert (rows["Total offenses"], rows["Active offenses"], rows["Inactive offenses"], rows["Dormant offenses"]) == ("101", "95", "3", "3")
    assert "PostgreSQL offense table" in rows["Data source"]
    assert [r[3] for r in offenses_report.threshold_rows(model["offenses"])] == ["3.8%", "0.101%"]

    def squash(t: str) -> str:
        return re.sub(r"\s+", " ", t)

    fitz = pytest.importorskip("pymupdf")
    for kind in ("detailed", "executive"):
        t = squash(" ".join(p.get_text() for p in fitz.open(stream=build_pdf(model, kind), filetype="pdf")))
        assert "PostgreSQL offense table" in t and "0.101%" in t and "3.8%" in t, kind
        assert re.search(r"Total offenses\s*101", t) and re.search(r"Active offenses\s*95", t), kind
    docx = pytest.importorskip("docx")
    d = docx.Document(io.BytesIO(build_docx(model)))
    dt = squash(" ".join(c.text for tb in d.tables for r in tb.rows for c in r.cells) + " " + " ".join(p.text for p in d.paragraphs))
    assert "PostgreSQL offense table" in dt and "0.101%" in dt and "3.8%" in dt
    assert re.search(r"Total offenses\s*101", dt) and re.search(r"Active offenses\s*95", dt)
    payload = offenses_report.pptx_payload(model["offenses"])
    assert (payload["total"], payload["active"], payload["inactive"], payload["dormant"]) == ("101", "95", "3", "3")
    assert [r[3] for r in payload["matrix"]] == ["3.8%", "0.101%"] and ["Data source", "PostgreSQL offense table (snapshot 2026-12-01)"] in payload["summary"]
    from app.reports.pptx_report import build_pptx
    try:
        deck = build_pptx(model)
    except Exception as e:           # node / pptxgenjs not available in this environment
        pytest.skip(f"PPTX generator unavailable: {e}")
    with zipfile.ZipFile(io.BytesIO(deck)) as z:
        xml = " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
    assert "0.101%" in xml and "PostgreSQL offense table" in xml
