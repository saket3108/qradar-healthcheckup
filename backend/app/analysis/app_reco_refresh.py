"""Refresh of stored ``a_app_reco`` results so existing assessments pick up verified catalog identities and current recommendation wording.

The Applications tab, the reports and the AI assistant all read the *stored* ``a_app_reco`` document; changing the generator alone never alters an
assessment that was analysed earlier.  A stored result is stale when it was generated against a different ``verified_catalog.json`` revision, has no
catalog identity, or contains retired wording.  Stale results are regenerated from the assessment's own stored inputs (installed applications, content
inventory, log sources, flow sources, licensing, environment) - the customer's findings are not re-parsed or altered, ``a_applications`` is never touched,
and the first overwritten version is kept once under ``a_app_reco_audit`` for auditability.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import app_reco as reco_an
from app.analysis import verified_catalog as vcat
from app.core.config import get_settings
from app.db.models import Assessment, AssessmentData
from app.parsers import content_ext

log = logging.getLogger(__name__)
KEY, AUDIT = "a_app_reco", "a_app_reco_audit"


def is_stale(stored: Any) -> bool:
    if not isinstance(stored, dict) or not stored.get("available"):
        return False
    if stored.get("catalog_revision") != vcat.revision() or stored.get("engine") != reco_an.ENGINE:
        return True
    return any(reco_an.forbidden_in(json.dumps(i.get("recommendation") or [])) for i in stored.get("items", []))


def _row(db: Session, aid: str, key: str) -> AssessmentData | None:
    return db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == key))


def _data(db: Session, aid: str, key: str) -> Any:
    r = _row(db, aid, key)
    return r.data if r else None


def _tables(aid: str) -> dict[str, Any] | None:
    p = get_settings().assessments_dir / aid / "tables.json"
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except (OSError, ValueError):
        return None


def regenerate(db: Session, aid: str) -> dict[str, Any] | None:
    """Recompute the recommendations for one assessment from its stored inputs; ``None`` when those inputs are no longer on disk."""
    apps, env, lic = _data(db, aid, "a_applications"), _data(db, aid, "a_environment"), _data(db, aid, "a_licensing")
    t = _tables(aid)
    if apps is None or env is None or t is None:
        return None
    pk = content_ext.parse_content_packages(t.get("content_package", []), t.get("content_localization"), t.get("content_status"))
    return reco_an.analyse_app_reco(apps, pk, _data(db, aid, "logsources_raw") or [], t.get("flowsource", []), lic or {}, env)


def refresh(db: Session, aid: str) -> bool:
    """Regenerate and persist a stale stored result.  Returns True when the stored document was replaced."""
    row = _row(db, aid, KEY)
    if row is None or not is_stale(row.data):
        return False
    new = regenerate(db, aid)
    if new is None:
        log.warning("app reco refresh skipped for %s: stored inputs are no longer on disk", aid)
        return False
    if _row(db, aid, AUDIT) is None:      # keep the first original once; later refreshes never overwrite it
        db.add(AssessmentData(assessment_id=aid, key=AUDIT, data={
            "reason": "replaced by verified-catalog refresh", "catalog_revision": row.data.get("catalog_revision"),
            "items": [{k: i.get(k) for k in ("id", "name", "official_name", "type", "status", "priority", "recommendation")} for i in row.data.get("items", [])]}))
    row.data = new
    db.commit()
    log.info("app reco refreshed for %s: %d items, catalog revision %s", aid, len(new["items"]), vcat.revision())
    return True


def refresh_all(db: Session) -> list[str]:
    done = []
    for a in db.scalars(select(Assessment).where(Assessment.status == "completed")):
        try:
            if refresh(db, a.id):
                done.append(a.id)
        except Exception:     # noqa: BLE001 - one damaged assessment must never block start-up or the others
            db.rollback()
            log.exception("app reco refresh failed for %s", a.id)
    return done
