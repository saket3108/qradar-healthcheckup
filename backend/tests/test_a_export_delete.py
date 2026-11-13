"""DELETE /api/reports/exports/{id}: removes the file and the record, is permission-checked, and retention cleanup."""
from datetime import timedelta
from pathlib import Path

from app.db.base import session_scope
from app.db.models import Export, utcnow
from app.reports.export import purge_expired_exports


def _make(client, headers, aid, fmt="pdf"):
    r = client.post(f"/api/assessments/{aid}/exports/{fmt}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _path(eid):
    with session_scope() as db:
        return Path(db.get(Export, eid).path)


def test_delete_removes_file_record_and_list_entry(client, admin_headers, completed_assessment):
    aid = completed_assessment
    eid = _make(client, admin_headers, aid)
    keep = _make(client, admin_headers, aid, "docx")
    p = _path(eid)
    assert p.exists()
    assert client.delete(f"/api/reports/exports/{eid}", headers=admin_headers).status_code == 204
    assert not p.exists()
    ids = [e["id"] for e in client.get(f"/api/assessments/{aid}/exports", headers=admin_headers).json()]
    assert eid not in ids and keep in ids                                            # only the chosen export goes
    assert client.get(f"/api/exports/{eid}/download", headers=admin_headers).status_code == 404
    with session_scope() as db:
        assert db.get(Export, eid) is None
    assert client.delete(f"/api/reports/exports/{eid}", headers=admin_headers).status_code == 404   # already gone
    client.delete(f"/api/reports/exports/{keep}", headers=admin_headers)


def test_delete_is_permission_checked_and_audited(client, admin_headers, role_headers, completed_assessment):
    eid = _make(client, admin_headers, completed_assessment)
    assert client.delete(f"/api/reports/exports/{eid}").status_code in (401, 403)
    assert client.delete(f"/api/reports/exports/{eid}", headers=role_headers["read_only"]).status_code == 403
    assert _path(eid).exists()                                                        # a refused delete changes nothing
    assert client.delete(f"/api/reports/exports/{eid}", headers=role_headers["manager"]).status_code == 204
    rows = client.get("/api/audit", headers=admin_headers).json()
    rows = rows["items"] if isinstance(rows, dict) else rows
    assert any(r.get("action") == "export_deleted" for r in rows)


def test_missing_file_does_not_block_record_cleanup(client, admin_headers, completed_assessment):
    eid = _make(client, admin_headers, completed_assessment)
    _path(eid).unlink()
    assert client.delete(f"/api/reports/exports/{eid}", headers=admin_headers).status_code == 204
    with session_scope() as db:
        assert db.get(Export, eid) is None


def test_failed_file_removal_keeps_the_record(client, admin_headers, completed_assessment, monkeypatch):
    eid = _make(client, admin_headers, completed_assessment)

    def boom(self, missing_ok=False):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "unlink", boom)
    r = client.delete(f"/api/reports/exports/{eid}", headers=admin_headers)
    monkeypatch.undo()
    assert r.status_code == 500 and "Permission denied" in r.json()["detail"]
    with session_scope() as db:
        assert db.get(Export, eid) is not None                                        # stays listed so the user can retry
    assert client.delete(f"/api/reports/exports/{eid}", headers=admin_headers).status_code == 204


def test_retention_purges_only_old_exports(client, admin_headers, completed_assessment):
    old, new = _make(client, admin_headers, completed_assessment), _make(client, admin_headers, completed_assessment, "docx")
    old_path, new_path = _path(old), _path(new)
    with session_scope() as db:
        db.get(Export, old).created_at = utcnow() - timedelta(days=45)
    with session_scope() as db:
        assert purge_expired_exports(db, 0) == 0                                      # 0 disables retention
    with session_scope() as db:
        assert purge_expired_exports(db, 30) >= 1
    assert not old_path.exists() and new_path.exists()
    with session_scope() as db:
        assert db.get(Export, old) is None and db.get(Export, new) is not None
    client.delete(f"/api/reports/exports/{new}", headers=admin_headers)
