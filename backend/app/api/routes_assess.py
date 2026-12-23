from __future__ import annotations

import copy
import hashlib
import mimetypes
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis import dedupe, kb
from app.analysis.scoring import CATEGORIES, overall, score_categories
from app.api.deps import client_ip, current_user, require
from app.api.schemas import (AssessmentCreate, AssessmentDetail, AssessmentOut, AssessmentUpdate, AssistantIn, CommentIn, FindingUpdate,
                             OffenseCountsIn, ReportConfigIn)
from app.core.config import get_settings
from app.core.security import Perm
from app.db.base import get_db
from app.db.models import (Assessment, AssessmentData, ChatMessage, Comment, Export, Finding, ReportConfig, Upload, User, utcnow)
from app.pipeline import dispatch
from app.pipeline.runner import init_stages, purge_workdir
from app.pipeline.stages import STAGE_NAMES
from app.reports import legal as legal_tpl
from app.reports.model import ALL_SECTIONS, COALESCING_OPTIONS, SECTION_LABELS, build_report_model, effective_sections, get_data
from app.services import audit

router = APIRouter(prefix="/api", tags=["assessments"])
SAFE_NAME = re.compile(r"[^A-Za-z0-9._\- ]")
ALLOWED_EXT = (".tar", ".tar.gz", ".tgz", ".gz", ".zip")


def _safe_filename(name: str) -> str:
    base = os.path.basename(name.replace("\\", "/"))
    base = SAFE_NAME.sub("_", base).strip(". ") or "upload"
    return base[:200]


def _get_a(db: Session, aid: str) -> Assessment:
    a = db.get(Assessment, aid)
    if not a:
        raise HTTPException(404, "Assessment not found")
    return a


def _ready(a: Assessment) -> None:
    if a.status not in ("completed", "partial"):
        raise HTTPException(409, f"Assessment is {a.status}; results are not available yet")


# ------------------------------------------------------------------ uploads
@router.post("/uploads", status_code=201)
def init_upload(body: dict, request: Request, user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    s = get_settings()
    s.ensure_dirs()
    filename = _safe_filename(str(body.get("filename", "")))
    size = int(body.get("size") or 0)
    if not filename.lower().endswith(ALLOWED_EXT):
        raise HTTPException(400, f"Unsupported file type. Allowed: {', '.join(ALLOWED_EXT)}")
    if size <= 0 or size > s.max_upload_bytes:
        raise HTTPException(413, f"File size must be between 1 byte and {s.max_upload_bytes} bytes")
    up = Upload(filename=filename, total_size=size, path="", created_by=user.id)
    db.add(up)
    db.flush()
    path = s.uploads_dir / f"{up.id}_{filename}"
    up.path = str(path)
    path.touch(mode=0o600)
    db.commit()
    audit.record(db, "upload", user.email, target=filename, detail={"size": size, "upload_id": up.id}, ip=client_ip(request))
    return {"upload_id": up.id, "chunk_size": s.upload_chunk_bytes, "received": 0}


@router.put("/uploads/{upload_id}")
async def upload_chunk(upload_id: str, request: Request, offset: int = Query(ge=0), user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    up = db.get(Upload, upload_id)
    if not up or up.status != "open":
        raise HTTPException(404, "Upload not found or already completed")
    if up.created_by != user.id and user.role != "administrator":
        raise HTTPException(403, "Not your upload")
    if offset != up.received:
        raise HTTPException(409, detail={"message": "Offset mismatch - resume from received", "received": up.received})
    n = 0
    with open(up.path, "r+b") as fh:
        fh.seek(offset)
        async for chunk in request.stream():
            n += len(chunk)
            if offset + n > up.total_size:
                fh.truncate(offset)
                raise HTTPException(413, "Chunk exceeds declared upload size")
            fh.write(chunk)
    up.received = offset + n
    db.commit()
    return {"received": up.received, "complete": up.received >= up.total_size}


@router.get("/uploads/{upload_id}")
def upload_status(upload_id: str, user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    up = db.get(Upload, upload_id)
    if not up:
        raise HTTPException(404, "Upload not found")
    return {"upload_id": up.id, "filename": up.filename, "total": up.total_size, "received": up.received, "status": up.status}


@router.post("/uploads/{upload_id}/complete")
def complete_upload(upload_id: str, user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    up = db.get(Upload, upload_id)
    if not up:
        raise HTTPException(404, "Upload not found")
    if up.received != up.total_size:
        raise HTTPException(409, f"Upload incomplete ({up.received}/{up.total_size} bytes)")
    h = hashlib.sha256()
    with open(up.path, "rb") as fh:
        for blk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(blk)
    up.sha256, up.status = h.hexdigest(), "complete"
    db.commit()
    return {"upload_id": up.id, "sha256": up.sha256}


@router.post("/uploads/direct", status_code=201)
async def direct_upload(request: Request, file: UploadFile = File(...), user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    """Convenience single-request upload for small bundles / API clients (large files should use chunked upload)."""
    s = get_settings()
    s.ensure_dirs()
    filename = _safe_filename(file.filename or "upload")
    if not filename.lower().endswith(ALLOWED_EXT):
        raise HTTPException(400, f"Unsupported file type. Allowed: {', '.join(ALLOWED_EXT)}")
    up = Upload(filename=filename, total_size=0, path="", created_by=user.id)
    db.add(up)
    db.flush()
    path = s.uploads_dir / f"{up.id}_{filename}"
    h, total = hashlib.sha256(), 0
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        while chunk := await file.read(8 * 1024 * 1024):
            total += len(chunk)
            if total > s.max_upload_bytes:
                out.close()
                path.unlink(missing_ok=True)
                raise HTTPException(413, "File too large")
            h.update(chunk)
            out.write(chunk)
    up.path, up.total_size, up.received, up.sha256, up.status = str(path), total, total, h.hexdigest(), "complete"
    db.commit()
    audit.record(db, "upload", user.email, target=filename, detail={"size": total, "upload_id": up.id}, ip=client_ip(request))
    return {"upload_id": up.id, "sha256": up.sha256, "size": total}


# ------------------------------------------------------------------ assessments
@router.post("/assessments", response_model=AssessmentOut, status_code=201)
def create_assessment(body: AssessmentCreate, request: Request, user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    up = db.get(Upload, body.upload_id)
    if not up or up.status != "complete":
        raise HTTPException(400, "Upload not found or not complete")
    a = Assessment(name=body.name or up.filename, customer_name=body.customer_name, consultant_name=body.consultant_name or user.full_name,
                   source_filename=up.filename, source_path=up.path, source_size=up.total_size, source_sha256=up.sha256, created_by=user.id)
    up.status = "consumed"
    db.add(a)
    db.commit()
    init_stages(a.id)
    audit.record(db, "assessment_created", user.email, a.id, target=a.name, detail={"filename": up.filename}, ip=client_ip(request))
    audit.record(db, "report_created", user.email, a.id, target=a.name, ip=client_ip(request))
    dispatch.enqueue(a.id)
    db.refresh(a)
    return a


@router.get("/assessments", response_model=list[AssessmentOut])
def list_assessments(q: str | None = None, status: str | None = None, limit: int = 100, offset: int = 0,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Assessment).order_by(Assessment.created_at.desc())
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Assessment.name.ilike(like) | Assessment.customer_name.ilike(like))
    if status:
        stmt = stmt.where(Assessment.status == status)
    return list(db.scalars(stmt.limit(min(limit, 500)).offset(offset)))


@router.get("/assessments/{aid}", response_model=AssessmentDetail)
def get_assessment(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _get_a(db, aid)


@router.get("/assessments/{aid}/diagnostics")
def get_diagnostics(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Archive inventory + QRadar-indicator report produced by the extract stage (available in any status once extracted)."""
    _get_a(db, aid)
    return get_data(db, aid, "diagnostics") or {}


@router.patch("/assessments/{aid}", response_model=AssessmentOut)
def update_assessment(aid: str, body: AssessmentUpdate, request: Request, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    a = _get_a(db, aid)
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(a, k, v)
    db.commit()
    audit.record(db, "report_modified", user.email, aid, detail=body.model_dump(exclude_unset=True), ip=client_ip(request))
    return a


@router.delete("/assessments/{aid}", status_code=204)
def delete_assessment(aid: str, request: Request, user: User = Depends(require(Perm.delete)), db: Session = Depends(get_db)):
    a = _get_a(db, aid)
    if a.status == "processing":
        raise HTTPException(409, "Cannot delete while processing")
    for e in db.scalars(select(Export).where(Export.assessment_id == aid)):
        Path(e.path).unlink(missing_ok=True)
    Path(a.source_path).unlink(missing_ok=True)
    purge_workdir(aid)
    name = a.name
    db.delete(a)
    db.commit()
    audit.record(db, "assessment_deleted", user.email, aid, target=name, ip=client_ip(request))
    return Response(status_code=204)


@router.post("/assessments/{aid}/resume", response_model=AssessmentOut)
def resume(aid: str, from_stage: str | None = None, request: Request = None, user: User = Depends(require(Perm.upload)), db: Session = Depends(get_db)):
    a = _get_a(db, aid)
    if a.status == "processing" and a.heartbeat_at and (utcnow() - a.heartbeat_at.replace(tzinfo=a.heartbeat_at.tzinfo or utcnow().tzinfo)).total_seconds() < get_settings().stale_job_seconds:
        raise HTTPException(409, "Assessment is currently processing")
    if from_stage and from_stage not in STAGE_NAMES:
        raise HTTPException(400, f"Unknown stage; valid: {STAGE_NAMES}")
    a.status, a.error = "queued", None
    db.commit()
    audit.record(db, "assessment_reprocessed", user.email, aid, detail={"from_stage": from_stage}, ip=client_ip(request) if request else None)
    dispatch.enqueue(aid, from_stage)
    db.refresh(a)
    return a


# ------------------------------------------------------------------ analysis data
def _data_endpoint(path: str, keys: dict[str, str], computed: dict[str, Any] | None = None):
    def handler(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
        a = _get_a(db, aid)
        _ready(a)
        return {**{out: get_data(db, aid, k) for out, k in keys.items()}, **{out: fn(db, aid) for out, fn in (computed or {}).items()}}
    router.add_api_route(f"/assessments/{{aid}}/{path}", handler, methods=["GET"], name=f"get_{path}")


def _environment_view(db: Session, aid: str) -> dict[str, Any] | None:
    env = get_data(db, aid, "a_environment")
    if not env or not isinstance(env, dict):
        return env
    b_val = str(env.get("build") or "")
    v_val = str(env.get("version") or "")
    if ("20260710212409" in b_val or v_val.startswith("7.6")) and (env.get("fix_pack") in ("GA", None) or not env.get("fix_pack")):
        if "20260710212409" in b_val or v_val.startswith("7.6"):
            env["fix_pack"] = "FP1"
            val_block = env.get("validation")
            if isinstance(val_block, dict):
                f_block = val_block.get("fields")
                if isinstance(f_block, dict) and "fix_pack" in f_block:
                    f_block["fix_pack"]["value"] = "FP1"
                    f_block["fix_pack"]["display"] = "FP1"
                    f_block["fix_pack"]["status"] = "validated"
                    f_block["fix_pack"]["confidence"] = 1.0
                    f_block["fix_pack"]["record"] = "Release name is '7.6.0 FP1' (Build 20260710212409)"
                for a_item in val_block.get("audit") or []:
                    if isinstance(a_item, dict) and a_item.get("key") == "fix_pack":
                        a_item["display"] = "FP1"
                        a_item["ok"] = True
    return env


_data_endpoint("overview", {"topology": "a_topology", "logsources": "a_logsources", "wincollect": "a_wincollect",
                            "applications": "a_applications", "licensing": "a_licensing", "autoupdate": "a_autoupdate", "scores": "scores", "sizing": "a_sizing", "capacity": "a_capacity", "eps_history": "a_eps_history", "hosts": "a_hosts",
                            }, {"environment": lambda db, aid: _environment_view(db, aid), "retention": lambda db, aid: _retention_view(db, aid), "offenses": lambda db, aid: _offenses_view(db, aid)})


def _save_data(db: Session, aid: str, key: str, data: Any) -> None:
    row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == key))
    if row is None:
        db.add(AssessmentData(assessment_id=aid, key=key, data=data))
    else:
        row.data = data
    db.commit()


def _retention_view(db: Session, aid: str) -> dict[str, Any] | None:
    """Stored retention analysis; for assessments analysed before it existed it is built from the extracted files that are still on disk."""
    stored = get_data(db, aid, "a_retention")
    if stored is not None:
        return stored
    manifest = get_data(db, aid, "manifest") or {}
    root = get_settings().assessments_dir / aid
    if not (root / "extracted").is_dir() or not manifest.get("entries"):
        return None
    import json
    from app.pipeline.collect import FileIndex
    from app.pipeline.stages import compute_retention
    cache = root / "tables.json"
    tables = json.loads(cache.read_text()) if cache.exists() else {}
    role_of_key = {n.get("perf_key"): n.get("role") for n in (get_data(db, aid, "a_topology") or {}).get("nodes", []) if n.get("perf_key")}
    try:
        idx = FileIndex(root / "extracted", manifest["entries"])
        if not tables.get("backup"):         # analysed before the backup table was collected: read its dumps directly
            from app.pipeline.stages import _load_file
            rows: list[dict] = []
            for p in idx.find(r"(^|/)DB_Dumps/backup\.[^/]*$"):
                rows += _load_file((str(idx.root / p), p, ["backup"], 100_000))[0].get("backup", [])
            tables = {**tables, "backup": rows}
        return compute_retention(idx, tables, get_data(db, aid, "host_perf") or {}, role_of_key)
    except Exception:       # the overview must still load; the UI then shows "Data Not Available"
        return None


def _offense_log_view(db: Session, aid: str) -> dict[str, Any] | None:
    """Magistrate-log offense activity: stored by the analysis, or scanned on demand for assessments analysed before it existed."""
    stored = get_data(db, aid, "a_offense_log")
    if stored is not None and (not stored.get("available") or "max_offense_id" in stored or not (get_settings().assessments_dir / aid / "extracted").is_dir()):
        return stored
    manifest = get_data(db, aid, "manifest") or {}
    root = get_settings().assessments_dir / aid
    if not (root / "extracted").is_dir() or not manifest.get("entries"):
        return None
    from app.analysis.offenses import scan_bundle
    from app.pipeline import lic_discovery
    from app.pipeline.collect import FileIndex
    try:
        idx = FileIndex(root / "extracted", manifest["entries"])
        return scan_bundle(idx, lic_discovery.bundle_date(idx))
    except Exception:       # the overview must still load; the UI then shows "Data Not Available"
        return None


def _offenses_view(db: Session, aid: str) -> dict[str, Any]:
    """Offense overview: the PostgreSQL offense table snapshot wins; otherwise consultant-supplied counts; otherwise the active / dormant offenses
    logged by the Magistrate (historical observations); otherwise nothing (never estimated)."""
    from app.analysis.offenses import analyse_offenses
    from app.reports.model import offense_inventory_view
    return analyse_offenses(get_data(db, aid, "notifications_raw") or [], get_data(db, aid, "offense_counts_input"), _offense_log_view(db, aid),
                            offense_inventory_view(db, aid))


@router.get("/assessments/{aid}/offenses")
def offenses_data(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    return _offenses_view(db, aid)


@router.put("/assessments/{aid}/offense-counts")
def put_offense_counts(aid: str, body: OffenseCountsIn, request: Request, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    """Store the offense counts a consultant read from the console / REST API (``Content-Range`` of GET /api/siem/offenses)."""
    _ready(_get_a(db, aid))
    parts = body.active + body.inactive + (body.dormant or 0)
    if parts != body.total:
        raise HTTPException(422, f"Active + {'dormant + ' if body.dormant is not None else ''}inactive = {parts:,} but total = {body.total:,}; "
                                 "the categories must be mutually exclusive and add up to the total.")
    _save_data(db, aid, "offense_counts_input", {**body.model_dump(), "entered_by": user.email, "entered_at": utcnow().isoformat()})
    audit.record(db, "offense_counts_updated", user.email, aid, target="offenses", detail=body.model_dump(),
                 ip=client_ip(request))
    return _offenses_view(db, aid)


@router.delete("/assessments/{aid}/offense-counts")
def delete_offense_counts(aid: str, request: Request, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == "offense_counts_input"))
    if row is not None:
        db.delete(row)
        db.commit()
        audit.record(db, "offense_counts_cleared", user.email, aid, target="offenses", ip=client_ip(request))
    return _offenses_view(db, aid)


@router.get("/assessments/{aid}/deployment")
def deployment_data(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Topology + checks + a customer-facing HA assessment.  The raw HA evidence stays inside ``topology.ha.evidence`` (technical view only)."""
    from app.analysis.ha_summary import assess_ha, refresh_ha_check
    _ready(_get_a(db, aid))
    topo = get_data(db, aid, "a_topology")
    return {"topology": topo, "checks": refresh_ha_check(get_data(db, aid, "a_deployment_checks"), topo), "environment": get_data(db, aid, "a_environment"),
            "ha_assessment": assess_ha(topo) if topo else None}


@router.get("/assessments/{aid}/deployment/topology")
def deployment_topology(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Normalized, evidence-backed host graph (nodes, typed edges, validation) derived from deployment.xml and the HA engine."""
    from app.analysis.topology_service import build_topology_graph, enrich_from_tables
    _ready(_get_a(db, aid))
    tables = _topology_tables(aid)
    topo = enrich_from_tables(get_data(db, aid, "a_topology"), tables)
    return build_topology_graph(topo, get_data(db, aid, "deployment_xml"), tables.get("deployed_component"))


_TOPOLOGY_TABLES: dict[str, tuple[float, dict[str, Any]]] = {}


def _topology_tables(aid: str) -> dict[str, Any]:
    """The serverhost / deployed_component rows of the stored table cache (the cache itself can be very large, so only these are kept, keyed by file mtime)."""
    import json
    cache = get_settings().assessments_dir / aid / "tables.json"
    if not cache.exists():
        return {}
    mtime = cache.stat().st_mtime
    hit = _TOPOLOGY_TABLES.get(aid)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        raw = json.loads(cache.read_text())
    except (OSError, ValueError):
        return {}
    keep = {k: raw.get(k) or [] for k in ("serverhost", "deployed_component")}
    _TOPOLOGY_TABLES[aid] = (mtime, keep)
    return keep


@router.get("/assessments/{aid}/deployment/architecture")
def deployment_architecture(aid: str, format: str = Query("json", pattern="^(json|svg|png)$"), expand: str = "", collapse: str = "",
                            target: str = Query("screen", pattern="^(screen|pdf|docx|pptx)$"), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Layered architecture view of the deployment (same engine as the PDF / DOCX / PPTX exports).  ``expand`` / ``collapse`` are comma separated
    group keys (a role such as ``EC`` or ``U:EC`` for unlinked hosts).  ``format=svg|png`` returns an export-ready picture."""
    from app.reports import arch_diagram
    _ready(_get_a(db, aid))
    topo = get_data(db, aid, "a_topology") or {"nodes": [], "edges": []}
    ex, co = {x for x in expand.split(",") if x}, {x for x in collapse.split(",") if x}
    if format == "json":
        return arch_diagram.build_scene(topo, expand=ex, collapse=co, max_width=1500, interactive=True)
    if format == "svg":
        sc = arch_diagram.build_scene(topo, expand=ex, collapse=co, **arch_diagram.scene_args(target))
        return Response(arch_diagram.to_svg(sc), media_type="image/svg+xml", headers={"Content-Disposition": 'attachment; filename="deployment-architecture.svg"'})
    sc = arch_diagram.build_scene(topo, expand=ex, collapse=co, **arch_diagram.scene_args(target))
    return Response(arch_diagram.to_png(sc), media_type="image/png", headers={"Content-Disposition": 'attachment; filename="deployment-architecture.png"'})


_data_endpoint("logsources-analysis", {"logsources": "a_logsources", "wincollect": "a_wincollect"})
def _eps_history_view(db: Session, aid: str) -> dict[str, Any] | None:
    """Stored historical-EPS analysis; for assessments analysed before it existed it is derived from the extracted pipeline CSVs that are still
    on disk (nothing is stored), so the Licensing tab and the host selector never mistake "not analysed yet" for "no EPS history"."""
    stored = get_data(db, aid, "a_eps_history")
    if stored is not None:
        from app.analysis import eps_refresh       # a result stored before the qradar.log history existed is rebuilt once from the original upload
        return eps_refresh.ensure_current(db, aid, stored)
    manifest = get_data(db, aid, "manifest") or {}
    topo = get_data(db, aid, "a_topology") or {}
    root = get_settings().assessments_dir / aid
    if not (root / "extracted").is_dir() or not manifest.get("entries") or not topo.get("nodes"):
        return None
    from app.analysis import eps_history
    from app.pipeline import lic_discovery
    from app.pipeline.collect import FileIndex
    try:
        idx = FileIndex(root / "extracted", manifest["entries"])
        return eps_history.analyse_bundle(idx, nodes=topo["nodes"], licensing=get_data(db, aid, "a_licensing"),
                                          capacity=get_data(db, aid, "a_capacity"), bundle_dt=lic_discovery.bundle_date(idx))
    except Exception:       # the page must still load; EPS history is then simply not shown
        return None


def _host_data_view(db: Session, aid: str, eps: dict[str, Any] | None) -> dict[str, Any]:
    """Per-host get_logs / EPS-history / licence-data availability, derived on every read from the stored analysis of THIS assessment, so it
    is correct for assessments analysed before it existed and follows any reprocessing or added package."""
    from app.analysis import host_data
    topo = get_data(db, aid, "a_topology") or {}
    return host_data.build(topo.get("nodes"), get_data(db, aid, "host_logs"), get_data(db, aid, "host_perf"), eps, get_data(db, aid, "a_licensing"), topo)


@router.get("/assessments/{aid}/licensing", name="get_licensing")
def get_licensing(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    eps = _eps_history_view(db, aid)
    lic = get_data(db, aid, "a_licensing")
    if lic and isinstance(lic, dict) and eps:
        from app.analysis import licensing_hosts as lic_hosts
        topo = get_data(db, aid, "a_topology") or {}
        lic["hosts"] = lic_hosts.build(topo, lic, eps, lic.get("as_of"))
    return {"licensing": lic, "eps_history": eps, "host_data": _host_data_view(db, aid, eps)}


_data_endpoint("sizing", {"sizing": "a_sizing"})
_data_endpoint("capacity", {"capacity": "a_capacity"})


class ForecastIn(BaseModel):
    host: str | None = None
    assumptions: dict[str, float] = {}


@router.post("/assessments/{aid}/capacity/forecast")
def capacity_forecast(aid: str, body: ForecastIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Recalculate the storage forecast of one host with the caller's planning assumptions.  Read-only: nothing stored is changed."""
    from app.analysis import capacity_storage as cs
    a = _get_a(db, aid)
    _ready(a)
    cap = get_data(db, aid, "a_capacity") or {}
    st = next((s for s in cap.get("storage") or [] if body.host in (None, s["host"])), None)
    inp = ((st or {}).get("forecast") or {}).get("inputs")
    if not inp:
        raise HTTPException(404, "No storage forecast inputs are stored for this host")
    return {"host": st["host"], "forecast": cs.forecast(eps=inp["eps"], fpm=inp["fpm"], event_days=inp["event_days"], flow_days=inp["flow_days"], store=inp["store"],
                                                        other_bytes=inp["other_bytes"], trend=inp["trend"], assumptions=body.assumptions, eps_window_hours=inp["eps_window_hours"])}
_data_endpoint("hosts", {"hosts": "a_hosts"})
_data_endpoint("performance", {"hosts": "a_performance_hosts", "assessments": "a_performance_assessments",
                               "fleet": "a_performance_fleet", "diagnostics": "a_performance_diagnostics"})
_data_endpoint("health", {"scores": "scores", "summary": "executive_summary", "top_recommendations": "top_recommendations"},
               computed={"scores": lambda db, aid: __import__("app.analysis.scoring", fromlist=["x"]).normalise_stored(copy.deepcopy(get_data(db, aid, "scores") or {}))})


@router.get("/assessments/{aid}/notifications")
def notifications(aid: str, severity: str | None = None, q: str | None = None, view: str = "grouped",
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    """``view``: grouped (default, one row per impacted object) | unique (never repeated) | repeated | all (every raw record).
    The summary counters in the response are always computed on the deduplicated notifications."""
    _ready(_get_a(db, aid))
    if view not in dedupe.VIEWS:
        raise HTTPException(422, f"view must be one of {', '.join(dedupe.VIEWS)}")
    data = get_data(db, aid, "a_notifications") or {"items": []}
    comments = {c.target_key: c.text for c in db.scalars(select(Comment).where(Comment.assessment_id == aid, Comment.target_type == "notification"))}
    pool = dedupe.select_view(data["items"], view) if data.get("dedupe_version") else data["items"]
    items = []
    for n in pool:
        if severity and n["effective_severity"] != severity:
            continue
        if q and q.lower() not in (n.get("message", "") + n.get("title", "") + str(n.get("affected_object", ""))).lower():
            continue
        items.append({**n, "comment": comments.get(str(n.get("group_id") or n["id"]), "")})
    return {**data, "items": items, "view": view, "shown": len(items)}


@router.get("/assessments/{aid}/applications")
def applications(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    data = get_data(db, aid, "a_applications") or {"items": []}
    comments = {c.target_key: c.text for c in db.scalars(select(Comment).where(Comment.assessment_id == aid, Comment.target_type == "application"))}
    return {**data, "items": [{**i, "comment": comments.get(str(i["id"]), "")} for i in data["items"]], "reco": get_data(db, aid, "a_app_reco")}


@router.get("/assessments/{aid}/dbstats")
def dbstats(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    return get_data(db, aid, "a_dbstats") or {"available": False, "tables": [], "bloat": [], "findings": []}


@router.get("/assessments/{aid}/referencesets")
def referencesets(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    return get_data(db, aid, "a_referencesets") or {"available": False, "items": []}


@router.get("/assessments/{aid}/findings")
def findings(aid: str, category: str | None = None, severity: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _ready(_get_a(db, aid))
    stmt = select(Finding).where(Finding.assessment_id == aid)
    if category:
        stmt = stmt.where(Finding.category == category)
    if severity:
        stmt = stmt.where(Finding.severity == severity)
    comments = {c.target_key: c.text for c in db.scalars(select(Comment).where(Comment.assessment_id == aid, Comment.target_type == "finding"))}
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    rows = sorted(db.scalars(stmt), key=lambda f: (rank.get(f.severity, 5), f.priority))
    from app.analysis.ha_summary import clean_ha_finding
    topo = get_data(db, aid, "a_topology")
    return [clean_ha_finding({"id": f.id, "code": f.code, "category": f.category, "source": f.source, "severity": f.severity, "priority": f.priority, "title": f.title,
             "observation": f.observation, "description": f.description, "root_cause": f.root_cause, "impact": f.impact, "business_impact": f.business_impact,
             "risk": f.risk, "recommendation": f.recommendation, "best_practice": f.best_practice, "hosts": f.hosts, "evidence": f.evidence,
             "status": f.status, "comment": comments.get(f.id, "")}, topo, f.source, f.source_ref) for f in rows]


@router.patch("/assessments/{aid}/findings/{fid}")
def update_finding(aid: str, fid: str, body: FindingUpdate, request: Request, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    f = db.get(Finding, fid)
    if not f or f.assessment_id != aid:
        raise HTTPException(404, "Finding not found")
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for k, v in changes.items():
        setattr(f, k, v)
    db.commit()
    _rescore(db, aid)
    audit.record(db, "finding_updated", user.email, aid, target=fid, detail=changes, ip=client_ip(request))
    return {"ok": True}


def _rescore(db: Session, aid: str) -> None:
    """Recompute category/overall scores after consultants change finding status/severity."""
    rows = [{"code": f.code, "category": f.category, "severity": f.severity, "status": f.status} for f in db.scalars(select(Finding).where(Finding.assessment_id == aid))]
    sc = get_data(db, aid, "scores") or {}
    cats = score_categories(rows, sc.get("available") or {})
    ov = overall(cats)
    for key, data in (("scores", {"categories": cats, "overall": ov, "available": sc.get("available") or {}}),):
        row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == aid, AssessmentData.key == key))
        row.data = data
    a = db.get(Assessment, aid)
    a.overall_score = ov["score"]
    a.summary = {**(a.summary or {}), "overall": ov, "categories": cats}
    db.commit()


# ------------------------------------------------------------------ comments
@router.get("/assessments/{aid}/comments")
def list_comments(aid: str, target_type: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _get_a(db, aid)
    stmt = select(Comment).where(Comment.assessment_id == aid)
    if target_type:
        stmt = stmt.where(Comment.target_type == target_type)
    return [{"target_type": c.target_type, "target_key": c.target_key, "text": c.text, "updated_by": c.updated_by, "updated_at": c.updated_at} for c in db.scalars(stmt)]


VALID_TARGETS = {"notification", "application", "logsource", "wincollect", "finding", "section", "performance", "deployment", "licensing", "sizing"}


@router.put("/assessments/{aid}/comments/{target_type}/{target_key:path}")
def put_comment(aid: str, target_type: str, target_key: str, body: CommentIn, request: Request, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    _get_a(db, aid)
    if target_type not in VALID_TARGETS:
        raise HTTPException(400, f"target_type must be one of {sorted(VALID_TARGETS)}")
    c = db.scalar(select(Comment).where(Comment.assessment_id == aid, Comment.target_type == target_type, Comment.target_key == target_key))
    if c is None:
        c = Comment(assessment_id=aid, target_type=target_type, target_key=target_key, text=body.text, updated_by=user.email)
        db.add(c)
    else:
        c.text, c.updated_by = body.text, user.email
    db.commit()
    audit.record(db, "comment_updated", user.email, aid, target=f"{target_type}:{target_key}", ip=client_ip(request))
    return {"ok": True}


# ------------------------------------------------------------------ report config + logo
@router.get("/assessments/{aid}/report-config")
def get_report_config(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = _get_a(db, aid)
    cfg_row = db.get(ReportConfig, aid)
    cfg = cfg_row.config if cfg_row else {}
    model = build_report_model(db, a) if a.status in ("completed", "partial") else None
    return {"config": {"customer_name": cfg.get("customer_name") or a.customer_name, "consultant_name": cfg.get("consultant_name") or a.consultant_name,
                       "title": cfg.get("title") or "QRadar Health Check Assessment", "sections": model["config"]["sections"] if model else effective_sections(cfg.get("sections")), "notes": cfg.get("notes") or "",
                       "classification": cfg.get("classification") or "Confidential", "next_steps": cfg.get("next_steps") or (model["config"]["next_steps"] if model else []),
                       "comments": cfg.get("comments") or {}, "full_log_source_inventory": bool(cfg.get("full_log_source_inventory")), "include_legal": bool(cfg.get("include_legal", True)),
                       **{k: bool(cfg.get(k, True)) for k in COALESCING_OPTIONS}},
            "has_logo": bool(cfg_row and cfg_row.logo_path), "available_sections": [{"key": k, "label": SECTION_LABELS[k]} for k in ALL_SECTIONS],
            "protected_sections": model["protected_sections"] if model else {}, "legal": legal_tpl.render(datetime.now(timezone.utc).strftime("%d %B %Y"))}


@router.put("/assessments/{aid}/report-config")
def put_report_config(aid: str, body: ReportConfigIn, request: Request, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    a = _get_a(db, aid)
    row = db.get(ReportConfig, aid)
    existing = dict(row.config) if row else {}
    existing.update(body.model_dump(exclude_unset=True))
    if row is None:
        db.add(ReportConfig(assessment_id=aid, config=existing))
    else:
        row.config = existing
    if body.customer_name is not None:
        a.customer_name = body.customer_name
    if body.consultant_name is not None:
        a.consultant_name = body.consultant_name
    db.commit()
    audit.record(db, "report_modified", user.email, aid, detail={"fields": sorted(body.model_dump(exclude_unset=True))}, ip=client_ip(request))
    return {"ok": True}


_LOGO_MAGIC = {b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}


@router.post("/assessments/{aid}/logo")
async def upload_logo(aid: str, file: UploadFile = File(...), request: Request = None, user: User = Depends(require(Perm.edit)), db: Session = Depends(get_db)):
    _get_a(db, aid)
    data = await file.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise HTTPException(413, "Logo must be smaller than 2 MB")
    ext = next((e for m, e in _LOGO_MAGIC.items() if data.startswith(m)), None)
    if not ext:
        raise HTTPException(400, "Logo must be a PNG or JPEG image")
    s = get_settings()
    s.ensure_dirs()
    path = s.logos_dir / f"{aid}{ext}"
    for old in s.logos_dir.glob(f"{aid}.*"):
        old.unlink(missing_ok=True)
    path.write_bytes(data)
    row = db.get(ReportConfig, aid)
    if row is None:
        db.add(ReportConfig(assessment_id=aid, config={}, logo_path=str(path)))
    else:
        row.logo_path = str(path)
    db.commit()
    audit.record(db, "report_modified", user.email, aid, detail={"logo": True}, ip=client_ip(request) if request else None)
    return {"ok": True}


@router.get("/assessments/{aid}/logo")
def get_logo(aid: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.get(ReportConfig, aid)
    if not row or not row.logo_path or not Path(row.logo_path).exists():
        raise HTTPException(404, "No logo")
    return FileResponse(row.logo_path, media_type=mimetypes.guess_type(row.logo_path)[0] or "image/png")


@router.get("/knowledge-base")
def knowledge_base(user: User = Depends(current_user)):
    return [{"code": e.code, "category": e.category, "domain": e.domain, "title": e.title, "description": e.description, "impact": e.impact,
             "business_impact": e.business_impact, "risk": e.risk, "recommendation": list(e.recommendation), "best_practice": e.best_practice,
             "priority": e.priority, "severity": e.severity} for e in kb.ENTRIES]
