"""One-off: store the offense inventory (PostgreSQL offense table export) for assessments analysed before DB_Text/offenses_by_active_count was extracted.

The inventory is read from each assessment's original upload - no new upload, no reprocessing, no other data is touched.  Cached values are replaced
with a fresh read; the GUI and every report read the stored result.  Run from backend/:  python ../tools/refresh_offense_inventory.py
"""
from pathlib import Path

from sqlalchemy import select

from app.analysis import offense_inventory as inv
from app.db.base import session_scope
from app.db.models import Assessment, AssessmentData

with session_scope() as db:
    for a in db.scalars(select(Assessment).where(Assessment.status.in_(("completed", "partial")))):
        if not (a.source_path and Path(a.source_path).is_file()):
            print(a.id, a.name, "-> original upload not found, skipped")
            continue
        res = inv.scan_archive(a.source_path)
        res["rescanned"] = True
        row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == a.id, AssessmentData.key == "a_offense_inventory"))
        if row is None:
            db.add(AssessmentData(assessment_id=a.id, key="a_offense_inventory", data=res))
        else:
            row.data = res
        print(a.id, a.name, "->", (f"{res['active']} active / {res['dormant']} dormant / {res['inactive']} inactive, total {res['total']}"
                                    f" ({res['snapshot_date']}, unknown codes {res['unknown_total']})") if res["available"] else f"not available: {res['reason']}")
