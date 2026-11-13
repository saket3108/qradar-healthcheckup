from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Assessment, Export, utcnow
from app.reports.model import build_report_model


def generate(db: Session, a: Assessment, fmt: str, user_email: str | None) -> Export:
    model = build_report_model(db, a)
    if fmt == "pdf":
        from app.reports.pdf import build_pdf
        data = build_pdf(model)
    elif fmt == "docx":
        from app.reports.docx_report import build_docx
        data = build_docx(model)
    elif fmt == "pptx":
        from app.reports.pptx_report import build_pptx
        data = build_pptx(model)
    else:
        raise ValueError(fmt)
    s = get_settings()
    s.ensure_dirs()
    exp = Export(assessment_id=a.id, fmt=fmt, path="", size=len(data), created_by=user_email)
    db.add(exp)
    db.flush()
    path = s.exports_dir / f"{a.id}_{exp.id}.{fmt}"
    path.write_bytes(data)
    exp.path = str(path)
    db.commit()
    return exp


def purge_expired_exports(db: Session, days: int | None = None) -> int:
    """Delete exports (file and record) older than the retention period.  ``days`` defaults to QHC_EXPORT_RETENTION_DAYS; 0 disables."""
    days = get_settings().export_retention_days if days is None else days
    if days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=days)
    removed = 0
    for e in db.scalars(select(Export)):
        created = e.created_at if e.created_at.tzinfo else e.created_at.replace(tzinfo=cutoff.tzinfo)
        if created >= cutoff:
            continue
        try:
            Path(e.path).unlink(missing_ok=True)
        except OSError:
            logging.getLogger(__name__).warning("Could not remove expired export file %s; keeping the record", e.path)
            continue
        db.delete(e)
        removed += 1
    db.commit()
    return removed
