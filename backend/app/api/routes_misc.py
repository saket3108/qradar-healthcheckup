from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, require
from app.api.schemas import AssistantIn
from app.assistant.engine import AssessmentContext, answer
from app.core.security import Perm
from app.db.base import get_db
from app.db.models import Assessment, ChatMessage, Export, Finding, User
from app.reports.model import get_data
from app.services import audit

router = APIRouter(prefix="/api", tags=["assistant", "exports"])


class ExportIn(BaseModel):
    report_type: str | None = None


def _ctx(db: Session, aid: str) -> AssessmentContext:
    a = db.get(Assessment, aid)
    if not a:
        raise HTTPException(404, "Assessment not found")
    if a.status not in ("completed", "partial"):
        raise HTTPException(409, "Assessment results not available yet")
    findings = [{"id": f.id, "code": f.code, "category": f.category, "severity": f.severity, "priority": f.priority, "title": f.title,
                 "observation": f.observation, "status": f.status} for f in db.scalars(select(Finding).where(Finding.assessment_id == aid))]
    return AssessmentContext(lambda k: get_data(db, aid, k), findings, {"id": a.id, "name": a.name})


@router.get("/assessments/{aid}/assistant")
def history(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ChatMessage).where(ChatMessage.assessment_id == aid, ChatMessage.user_id == user.id).order_by(ChatMessage.id))
    return [{"id": r.id, "role": r.role, "content": r.content, "meta": r.meta, "created_at": r.created_at} for r in rows]


@router.post("/assessments/{aid}/assistant")
def ask(aid: str, body: AssistantIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ctx = _ctx(db, aid)
    prev = [{"role": m.role, "content": m.content} for m in db.scalars(select(ChatMessage).where(ChatMessage.assessment_id == aid, ChatMessage.user_id == user.id).order_by(ChatMessage.id.desc()).limit(6))][::-1]
    res = answer(body.message, ctx, prev)
    db.add(ChatMessage(assessment_id=aid, user_id=user.id, role="user", content=body.message))
    db.add(ChatMessage(assessment_id=aid, user_id=user.id, role="assistant", content=res["answer"], meta={"intent": res["intent"], "references": res.get("references", [])}))
    db.commit()
    audit.record(db, "assistant_query", user.email, aid, detail={"intent": res["intent"]}, ip=client_ip(request))
    return {"answer": res["answer"], "intent": res["intent"], "references": res.get("references", [])}


@router.delete("/assessments/{aid}/assistant", status_code=204)
def clear_history(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    for m in db.scalars(select(ChatMessage).where(ChatMessage.assessment_id == aid, ChatMessage.user_id == user.id)):
        db.delete(m)
    db.commit()


# ------------------------------------------------------------------ exports
@router.post("/assessments/{aid}/exports/{fmt}")
def create_export(aid: str, fmt: str, request: Request, body: ExportIn | None = None, user: User = Depends(require(Perm.export)), db: Session = Depends(get_db)):
    from app.reports.export import REPORT_TYPES, generate

    if fmt not in ("pdf", "docx", "pptx"):
        raise HTTPException(400, "Format must be pdf, docx or pptx")
    report_type = body.report_type if body else None
    if report_type is not None and (fmt != "pdf" or report_type not in REPORT_TYPES):
        raise HTTPException(400, "report_type must be 'executive' or 'detailed' and applies to PDF only")
    a = db.get(Assessment, aid)
    if not a:
        raise HTTPException(404, "Assessment not found")
    if a.status not in ("completed", "partial"):
        raise HTTPException(409, "Assessment results not available yet")
    exp = generate(db, a, fmt, user.email, report_type)
    audit.record(db, "export_generated", user.email, aid, target=fmt, detail={"export_id": exp.id, "size": exp.size, "report_type": exp.report_type}, ip=client_ip(request))
    return {"id": exp.id, "format": fmt, "report_type": exp.report_type, "size": exp.size, "download": f"/api/exports/{exp.id}/download"}


@router.get("/assessments/{aid}/exports")
def list_exports(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Export).where(Export.assessment_id == aid).order_by(Export.created_at.desc()))
    return [{"id": e.id, "format": e.fmt, "report_type": e.report_type, "meta": e.meta, "size": e.size, "created_at": e.created_at, "created_by": e.created_by, "download": f"/api/exports/{e.id}/download"} for e in rows]


_MEDIA = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


@router.delete("/reports/exports/{eid}", status_code=204)
def delete_export(eid: str, request: Request, user: User = Depends(require(Perm.export)), db: Session = Depends(get_db)):
    """Remove an export: the file on disk first, then the database record.  If the file cannot be removed the record is kept,
    so the entry stays visible and the user can retry; a file that is already gone does not block cleanup of the record."""
    e = db.get(Export, eid)
    if not e:
        raise HTTPException(404, "Export not found")
    try:
        Path(e.path).unlink(missing_ok=True)
    except OSError as exc:
        raise HTTPException(500, f"Could not remove the export file: {exc.strerror or exc}") from exc
    aid, fmt = e.assessment_id, e.fmt
    db.delete(e)
    db.commit()
    audit.record(db, "export_deleted", user.email, aid, target=fmt, detail={"export_id": eid}, ip=client_ip(request))
    return Response(status_code=204)


@router.get("/exports/{eid}/download")
def download(eid: str, user: User = Depends(require(Perm.export)), db: Session = Depends(get_db)):
    e = db.get(Export, eid)
    if not e or not Path(e.path).exists():
        raise HTTPException(404, "Export not found")
    a = db.get(Assessment, e.assessment_id)
    cust = (a.customer_name or a.name or "report").replace(" ", "_")[:40]
    fname = f"QRadar_Health_Check_{cust}_{e.report_type.title()}.pdf" if e.fmt == "pdf" and e.report_type else f"QRadar-Health-Check-{cust}.{e.fmt}"
    return FileResponse(e.path, media_type=_MEDIA[e.fmt], filename=fname)
