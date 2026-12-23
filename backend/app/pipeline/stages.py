"""Pipeline stage implementations.  Each stage reads/writes assessment datasets through a ``Ctx``."""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.analysis import dedupe
from app.analysis import deployment as dep_an
from app.analysis import findings as fnd
from app.analysis import licensing as lic_an
from app.analysis import app_reco as app_reco_an
from app.analysis import logsources as ls_an
from app.analysis import wincollect_discovery as wc_disc
from app.parsers import content_ext
from app.parsers import logsources as ls_parser
from app.analysis import notifications as notif_an
from app.analysis import performance as perf_an
from app.analysis import scoring
from app.analysis import sizing as sizing_an
from app.analysis import hosts as hosts_an
from app.analysis import offenses as offenses_an
from app.analysis import offense_inventory as offense_inventory_an
from app.analysis import dbstats as dbstats_an
from app.analysis import referencesets as refset_an
from app.analysis import retention as retention_an
from app.core.config import get_settings
from app.ingestion.detect import UNSUPPORTED_MESSAGE, build_diagnostics
from app.ingestion.safe_extract import SafeExtractor, sniff
from app.analysis import roles as roles_an
from app.parsers import domain
from app.parsers.common import to_int
from app.parsers.deployment import parse_deployment_xml
from app.parsers.tables import TableStore
from app.pipeline import lic_discovery
from app.analysis import validation as validation_an
from app.pipeline import usage as usage_mod
from app.parsers import hostlogs
from app.analysis import hypervisor as hv_an
from app.analysis import capacity as capacity_an
from app.analysis import eps_history, eps_pipeline
from app.analysis import licensing_hosts as lic_hosts
from app.analysis import storage_layout as storage_layout_an
from app.pipeline.collect import FileIndex, _resolve_identity, collect_deploy_files, collect_env_evidence, collect_misc, collect_performance, host_identity

log = logging.getLogger(__name__)

STAGES: list[tuple[str, str, float]] = [
    ("extract", "Extract archive", 0.30),
    ("deployment", "Parse deployment", 0.06),
    ("database", "Analyze database dumps", 0.20),
    ("performance", "Analyze performance metrics", 0.10),
    ("applications", "Analyze applications", 0.04),
    ("wincollect", "Analyze WinCollect", 0.04),
    ("notifications", "Analyze notifications", 0.05),
    ("licensing", "Analyze licensing & auto update", 0.04),
    ("findings", "Generate AI findings", 0.07),
    ("recommendations", "Generate recommendations & health score", 0.05),
    ("summary", "Generate executive summary", 0.05),
]
STAGE_NAMES = [s[0] for s in STAGES]


class Ctx:
    """Execution context: data store accessors + progress reporting."""

    def __init__(self, assessment_id: str, workdir: Path, source: Path, load: Callable[[str], Any], save: Callable[[str, Any], None],
                 progress: Callable[[float, str | None], None], warn: Callable[[str], None]) -> None:
        self.id, self.workdir, self.source = assessment_id, workdir, source
        self.load, self.save, self.progress, self.warn = load, save, progress, warn
        self.extract_dir = workdir / "extracted"
        self._idx: FileIndex | None = None

    def index(self) -> FileIndex:
        if self._idx is None:
            manifest = self.load("manifest") or {}
            self._idx = FileIndex(self.extract_dir, manifest.get("entries", []))
        return self._idx


# ---------------------------------------------------------------------------
def stage_extract(ctx: Ctx) -> str:
    if ctx.extract_dir.exists():
        shutil.rmtree(ctx.extract_dir)       # idempotent restart
    last = [0.0]

    def prog(members: int, seen: int) -> None:
        now = time.monotonic()
        if now - last[0] > 1.0:
            last[0] = now
            ctx.progress(min(0.95, members / (members + 5000)), f"{members} members scanned")

    archive_type = sniff(ctx.source)
    log.info("extract: archive=%s detected_type=%s extract_dir=%s", ctx.source.name, archive_type, ctx.extract_dir)
    res = SafeExtractor(ctx.extract_dir, get_settings(), progress=prog).extract(ctx.source)
    for w in res.warnings:
        ctx.warn(w)
    cats = Counter(e["category"] for e in res.manifest)
    diag = build_diagnostics(res.manifest, source_name=ctx.source.name, archive_type=archive_type, total_members=res.total_members,
                             bytes_seen=res.total_bytes_seen, security_events=len(res.security_events))
    ctx.save("diagnostics", diag)
    log.info("extract: total_members=%d extracted_files=%d categories=%s nested=%s", res.total_members, len(res.files),
             dict(cats), diag["nested_archives"])
    log.info("extract: first %d paths: %s", min(100, len(diag["sample_files"])), diag["sample_files"])
    for e in res.manifest[:500]:
        log.debug("extract candidate: %s category=%s extracted=%s size=%s", e["path"], e["category"], e.get("extracted"), e.get("size"))
    log.info("extract: indicators=%s layout=%s kind=%s", sorted(diag["indicators"]), diag["layout"], diag["detected_kind"])
    ctx.save("manifest", {"entries": [e for e in res.manifest if e.get("extracted")], "total_members": res.total_members,
                          "bytes_seen": res.total_bytes_seen, "bytes_extracted": res.total_bytes_extracted,
                          "categories": dict(cats), "security_events": res.security_events[:200],
                          "skipped": sum(1 for e in res.manifest if not e.get("extracted") and not e.get("nested"))})
    if res.security_events:
        ctx.warn(f"{len(res.security_events)} archive security event(s) recorded (links/duplicates skipped)")
    if not diag["supported"]:
        # not a hard failure: the runner stops analysis and shows the diagnostics / inventory instead
        ctx.warn(UNSUPPORTED_MESSAGE)
        return f"{UNSUPPORTED_MESSAGE} ({res.total_members} files, {diag['detected_kind']})"
    if diag["layout"] == "partial":
        ctx.warn("Partial or non-standard get_logs layout: only some QRadar artifacts were found; results may be incomplete")
    log.info("extract: parser selected = get_logs pipeline (%d analysable files)", len(res.files))
    return f"{len(res.files)} files extracted of {res.total_members}"


def stage_deployment(ctx: Ctx) -> str:
    idx = ctx.index()
    cands = [p for p in idx.by_cat.get("deployment", [])]
    dep: dict[str, Any] = {}
    best = None
    found: list[dict[str, Any]] = []
    for p in cands:
        try:
            parsed = parse_deployment_xml(idx.read(p, 128 * 1024 * 1024))
        except OSError:
            continue
        parsed["file"] = p
        found.append({"file": p, "hosts": len(parsed.get("hosts", []))})
        score = len(parsed.get("hosts", [])) + (1000 if "active" in p.lower() else 0) + (500 if "staging" not in p.lower() else 0)
        if best is None or score > best[0]:
            best = (score, parsed)
    if best:
        dep = {**best[1], "candidates": found}
    else:
        ctx.warn("deployment.xml not found")
    ctx.save("deployment_xml", dep)
    misc = collect_misc(idx)
    ctx.save("misc", misc)
    files = collect_deploy_files(idx)
    ctx.save("deploy_files", files)
    ev = collect_env_evidence(idx)
    ctx.save("env_evidence", ev)
    return f"{len(dep.get('hosts', []))} hosts in deployment.xml; {len(files['capabilities'])} capability file(s); {len(files['docker'])} app-framework listing(s)"


def _load_file(args: tuple[str, str, list[str], int]) -> tuple[dict[str, list], dict[str, list[str]], int]:
    path, rel, wanted, max_rows = args
    store = TableStore(wanted, max_rows)
    n = store.load(Path(path), rel)
    return store.tables, store.sources, n


def stage_database(ctx: Ctx) -> str:
    idx = ctx.index()
    s = get_settings()
    files = [p for p in idx.by_cat.get("db_dump", []) + idx.by_cat.get("application", []) + idx.by_cat.get("wincollect", []) +
             idx.by_cat.get("logsource", []) + idx.by_cat.get("autoupdate", []) if not p.lower().endswith((".xml", ".json", ".conf", ".properties", ".yaml", ".yml"))]
    files = sorted(set(files))
    store_tables: dict[str, list] = {}
    sources: dict[str, list[str]] = {}
    jobs = [(str(ctx.extract_dir / p), p, domain.WANTED_TABLES, s.max_rows_per_table) for p in files]
    total_bytes = sum((ctx.extract_dir / p).stat().st_size for p in files if (ctx.extract_dir / p).exists())
    results = []
    if len(jobs) > 1 and total_bytes > 32 * 1024 * 1024 and s.parse_workers > 1:
        try:
            with ProcessPoolExecutor(max_workers=s.parse_workers) as ex:
                for i, r in enumerate(ex.map(_load_file, jobs, chunksize=1)):
                    results.append(r)
                    ctx.progress((i + 1) / len(jobs), f"parsed {i + 1}/{len(jobs)} dump files")
        except Exception as e:   # pragma: no cover - fallback path
            log.warning("parallel parse failed (%s); falling back to serial", e)
            results = []
    if not results:
        for i, j in enumerate(jobs):
            results.append(_load_file(j))
            if i % 5 == 0:
                ctx.progress((i + 1) / max(len(jobs), 1), f"parsed {i + 1}/{len(jobs)} dump files")
    nested_rows: dict[str, list] = {}
    for tables, srcs, _ in results:
        for t, rows in tables.items():
            nested = t in domain.CONSOLE_AUTHORITATIVE and all(domain.is_nested_bundle(x) for x in srcs.get(t, [])) and bool(srcs.get(t))
            (nested_rows if nested else store_tables).setdefault(t, []).extend(rows)
        for t, sr in srcs.items():
            sources.setdefault(t, []).extend(sr)
    for t in domain.CONSOLE_AUTHORITATIVE:       # the same table is exported as DB_Dumps/*.sql and DB_Text/*.txt: keep each row once
        if t in store_tables:
            seen: set[str] = set()
            uniq = []
            for r in store_tables[t]:
                k = json.dumps(r, sort_keys=True, default=str)
                if k not in seen:
                    seen.add(k)
                    uniq.append(r)
            store_tables[t] = uniq
    for t, rows in nested_rows.items():          # a managed host's replica is used only when the Console has no copy of the table
        if not store_tables.get(t):
            store_tables[t] = rows
    # write compact raw cache for later stages
    raw = {t: rows[: s.max_rows_per_table] for t, rows in store_tables.items()}
    cache = ctx.workdir / "tables.json"
    cache.write_text(json.dumps(raw, default=str))
    ctx.save("table_index", {t: {"rows": len(r), "files": sources.get(t, [])[:5]} for t, r in raw.items()})
    if not raw:
        ctx.warn("No recognised QRadar database tables found in the bundle; table-driven sections will be empty")
    return f"{len(raw)} tables, {sum(len(r) for r in raw.values())} rows"


def _tables(ctx: Ctx) -> dict[str, list]:
    cache = ctx.workdir / "tables.json"
    return json.loads(cache.read_text()) if cache.exists() else {}


def _as_of(disc: dict[str, Any]) -> datetime | None:
    """Collection date of the bundle: licence expiry must be judged against when the data was captured."""
    try:
        return datetime.fromisoformat(disc["as_of"]) if disc.get("as_of") else None
    except (TypeError, ValueError):
        return None


def _first(tbls: dict[str, list], *names: str) -> list:
    for n in names:
        if tbls.get(n):
            return tbls[n]
    return []


def stage_performance(ctx: Ctx) -> str:
    idx = ctx.index()
    mh_rows = domain.parse_hosts(_first(_tables(ctx), "managedhost", "managed_host"))
    res = collect_performance(idx, mh_rows, lambda f, m: ctx.progress(f, m))
    hosts = res["hosts"]
    diag = res["inventory"]
    ctx.save("host_perf", hosts)
    ctx.save("perf_fleet", res["fleet"])
    ctx.save("perf_inventory", diag)
    alias: dict[str, str] = {}
    for key, p in hosts.items():
        ident = p.get("identity", {})
        for a in (key, ident.get("ip"), ident.get("hostname"), ident.get("managed_host_id")):
            if a:
                alias[str(a).strip().lower()] = key
    ctx.save("_perf_alias", alias)
    n_roots = len(hosts)

    def _identity(root: str, files: list[str]) -> dict[str, Any]:
        return _resolve_identity(root, host_identity(idx, root or None, files), mh_rows, max(n_roots, 1))

    ref = lic_discovery.bundle_date(idx)
    host_logs = hostlogs.collect_host_logs(idx, list(hosts), _identity, ref)
    ctx.save("host_logs", host_logs)
    log.info("host logs: %s", {k: (v["levels"], sorted(v["categories"])) for k, v in host_logs.items()})
    log.info("performance: files=%d sar=%d/%d cpu=%d mem=%d disk=%d net=%d proc=%d found=%d parsed=%d rejected=%d hosts=%d",
             diag["performance_files_found"], diag["sar_files_parsed"], diag["sar_files_found"], diag["cpu_records"], diag["memory_records"],
             diag["disk_records"], diag["network_records"], diag["process_records"], diag["records_found"], diag["records_parsed"],
             diag["records_rejected"], len(hosts))
    if not diag["performance_files_found"]:
        ctx.warn(perf_an.UNAVAILABLE_MESSAGE)
    elif not any(p.get("has_metrics") for p in hosts.values()):
        ctx.warn(f"{diag['performance_files_found']} performance file(s) found but no time-series metrics could be parsed")
    if diag.get("sar_binary_unparsed"):
        ctx.warn(f"{diag['sar_binary_unparsed']} binary sysstat (sa) file(s) found; convert with `sar -f` to text to include them")
    return (f"{len(hosts)} host(s); {len(host_logs)} with logs; {diag['performance_files_found']} performance files; "
            f"{diag['cpu_records']} CPU / {diag['memory_records']} memory / {diag['disk_records']} disk / {diag['network_records']} network samples")


def stage_applications(ctx: Ctx) -> str:
    t = _tables(ctx)
    dfiles = ctx.load("deploy_files") or {}                 # key written by stage_deployment (this stage used to read the non-existent "dfiles")
    qapp_data = dfiles.get("qappmanager") or []
    mh_rows = _first(t, "managedhost", "managed_host")
    apps = domain.parse_applications(_first(t, "installed_application"), _first(t, "installed_application_instance"), qapp_data, mh_rows, dfiles.get("docker") or [])
    ctx.save("applications_raw", apps)
    for a in apps:
        log.info("applications: %s | id=%s | version=%s [%s] | memory=%s MB [%s] | host=%s [%s]", a["name"], a["app_id"], a.get("version"), a.get("version_source"),
                 a.get("memory_mb"), a.get("memory_source"), a.get("host"), a.get("host_source"))
        if a.get("version") is None:
            ctx.warn(f"application {a['name']} ({a['app_id']}): version not found in installed_application manifest/image or qappmanager")
        if a.get("memory_mb") is None:
            ctx.warn(f"application {a['name']} ({a['app_id']}): no memory value in installed_application_instance or qappmanager")
    return f"{len(apps)} application records"


def stage_wincollect(ctx: Ctx) -> str:
    t = _tables(ctx)
    legacy = _first(t, "wincollect_agent", "wincollect_agents", "wincollect")
    ale_rows = t.get("ale_client") or []
    ale = {"table_present": "ale_client" in t, "source": None, "excluded": {}}
    if legacy:
        agents = domain.parse_wincollect(legacy)
        ale["source"] = "wincollect agent export"
    else:
        parsed = domain.parse_ale_clients(ale_rows, t.get("ale_sensor_device_mapping"), t.get("ale_destination"))
        agents, ale["excluded"], ale["source"] = parsed["agents"], parsed["excluded"], "ale_client" if parsed["agents"] else None
    ctx.save("wincollect_raw", agents)
    ctx.save("wincollect_ale", ale)
    return f"{len(agents)} agents (ale_client rows: {len(ale_rows)}, excluded: {ale['excluded']})"


def stage_notifications(ctx: Ctx) -> str:
    t = _tables(ctx)
    tindex = ctx.load("table_index") or {}
    rows = _first(t, "notification_view", "notification")
    table_name = next((n for n in ("notification_view", "notification") if t.get(n)), None)
    notifs = domain.parse_notifications(rows)
    sources: dict[str, Any] = {
        "table": table_name, "table_rows": len(rows), "table_files": (tindex.get(table_name or "", {}) or {}).get("files", []),
        "table_notifications": len(notifs), "log_fallback_used": False, "log_files": [],
    }
    log.info("notifications: %d table rows from %s -> %d distinct notifications", len(rows), table_name or "<none>", len(notifs))
    if not notifs:
        # Fallback: the same notifications are written to qradar.log / qradar.error as [NOT:nnnnnnnnnn] lines.
        idx = ctx.index()
        cands = [p for p in idx.find(r"(^|/)var/log/qradar\.(error|log)(\.gz)?$") or idx.find(r"(^|/)qradar\.(error|log)$")]
        log_rows: list[dict[str, Any]] = []
        for p in cands[:6]:
            try:
                got = domain.notification_rows_from_log(idx.read(p, 64 * 1024 * 1024), p)
            except OSError as e:
                log.warning("notifications: cannot read %s: %s", p, e)
                continue
            sources["log_files"].append({"file": p, "notifications": len(got)})
            log_rows += got
        notifs = domain.parse_notifications(log_rows)
        if notifs:
            sources["log_fallback_used"] = True
            ctx.warn(f"notification_view table was empty/absent; {len(notifs)} notifications reconstructed from qradar.log/qradar.error")
        log.info("notifications: log fallback scanned %d files -> %d notifications", len(cands), len(notifs))
    # Corroboration for the deduplication service: which hosts qradar.log raised each notification for
    evidence: dict[str, dict[str, Any]] = {}
    try:
        idx = ctx.index()
        for p in (idx.find(r"(^|/)var/log/qradar\.(error|log)(\.gz)?$") or idx.find(r"(^|/)qradar\.(error|log)$"))[:6]:
            try:
                domain.notification_log_evidence(idx.read(p, 64 * 1024 * 1024), evidence)
            except OSError as e:
                log.warning("notifications: cannot read %s for dedupe evidence: %s", p, e)
    except Exception as e:  # noqa: BLE001 - evidence is optional
        log.warning("notifications: log evidence unavailable: %s", e)
    ctx.save("notification_log_evidence", evidence)
    ctx.save("notifications_raw", notifs)
    sev = Counter(n["severity"] for n in notifs)
    cats = Counter(n.get("low_level_category") or "-" for n in notifs)
    sources["by_severity"] = dict(sev)
    sources["by_low_level_category"] = dict(cats)
    sources["distinct"] = len(notifs)
    sources["occurrences"] = sum(n.get("occurrences", 1) for n in notifs)
    ctx.save("notification_sources", sources)
    log.info("notifications: discovered=%d occurrences=%d errors(high+critical)=%d warnings(medium+low)=%d info=%d categories=%s",
             len(notifs), sources["occurrences"], sev.get("high", 0) + sev.get("critical", 0),
             sev.get("medium", 0) + sev.get("low", 0), sev.get("info", 0), dict(cats))
    for n in notifs:
        log.debug("notification raw: id=%s sev=%s(%s) code=%s hosts=%s ts=%s msg=%s", n["id"], n["severity"], n["severity_source"],
                  n.get("qradar_code"), n.get("hosts"), n.get("timestamp"), (n.get("raw") or "")[:300])
    ref = ls_parser.build_ref(t, {k: v.get("files", []) for k, v in tindex.items()})
    ls = ls_parser.parse_log_sources(t.get("sensordevice", []), ref=ref)
    unknown = [x for x in ls if x["protocol"] == ls_parser.UNKNOWN]
    log.info("log sources: %d parsed, %d with unresolved protocol; sensorprotocol=%d sensorprotocolconfig=%d sensordevicetype=%d",
             len(ls), len(unknown), len(ref.protocols), len(ref.configs), len(ref.types))
    if ls and not ref.has_relations:
        ctx.warn("Log sources were found but the protocol / device-type tables (sensorprotocol, sensordevicetype) are missing from the bundle; protocols cannot be resolved")
    ctx.save("logsources_raw", ls)
    if not notifs:
        looked = [f["path"] for f in ctx.index().files if "notification" in f["path"].lower()]
        ctx.warn("No notifications found: notification_view table is absent/empty and no [NOT:] lines were found in qradar.log/qradar.error"
                 + (f" (notification-named files seen: {looked[:3]})" if looked else ""))
    return f"{len(notifs)} notifications, {len(ls)} log sources"


def stage_licensing(ctx: Ctx) -> str:
    t = _tables(ctx)
    idx = ctx.index()
    mh_rows = domain.parse_hosts(_first(t, "managedhost", "managed_host"))
    key_rows = t.get("license_key", []) + t.get("licensekey", [])
    disc = lic_discovery.discover(idx, key_rows, t.get("license_history", []), t.get("license_pool_allocation", []), t.get("serverhost", []),
                                  mh_rows, ctx.load("deployment_xml") or {})
    lic_rows = []
    for n in ("license", "licensepool", "license_pool", "host_license", "license_usage"):
        lic_rows += t.get(n, [])
    lic = domain.parse_licenses(lic_rows)
    eps_h = domain.parse_usage_history(_first(t, "eps_history", "eps_usage", "device_eps"), "eps")
    fpm_h = domain.parse_usage_history(_first(t, "fpm_history"), "fpm")
    au_text = ""
    for p in idx.by_cat.get("autoupdate", [])[:8]:
        try:
            au_text += idx.read(p, 2 * 1024 * 1024) + "\n"
        except OSError:
            pass
    au = domain.parse_autoupdate(_first(t, "auto_update_history", "autoupdate", "auto_update"), au_text)
    ctx.save("licensing_raw", {"license": lic, "eps_history": eps_h, "fpm_history": fpm_h})
    ctx.save("licensing_discovery", disc)
    usage = usage_mod.collect_usage(idx, [r["flow_limit"] for r in disc.get("records", []) if r.get("flow_limit")])
    ctx.save("usage_raw", usage)
    for k in ("eps", "fpm"):
        log.info("licensing usage: %s %s", k, (f"current={usage[k]['current']:.3f} peak={usage[k]['peak']:.3f} from {usage[k]['files']}" if usage[k] else "not found in bundle"))
    ctx.save("autoupdate", au)
    d = disc["discovery"]
    log.info("licensing: scanned=%d files, %d with references, records=%d, method=%s, confidence=%s", d["files_scanned"],
             d["files_with_references"], len(disc["records"]), d["selected_method"], d["parser_confidence"])
    if not disc["records"] and not d["values_found"] and not disc["pool"]:
        ctx.warn(f"No licensing data found: {d['files_scanned']} files scanned, {d['files_with_references']} mention licensing; every extraction method failed")
    return f"{len(disc['records'])} licence(s) via {d['selected_method'] or 'no method'} (confidence {d['parser_confidence']}); {d['files_with_references']} files reference licensing"


def compute_retention(idx: FileIndex, tables: dict[str, list], host_perf: dict, role_of_key: dict) -> dict[str, Any]:
    """Data-retention overview from the extracted bundle.  Also used on demand for assessments analysed before this feature existed.
    (The offense overview is computed on request from the stored notifications and the consultant-supplied counts, which live under
    their own key so a re-run never overwrites them.)"""
    pk = next((k for k in host_perf if role_of_key.get(k) == "Console"), None) or next((k for k in host_perf if sizing_an._store(host_perf[k])), None)
    store = sizing_an._store(host_perf[pk]) if pk else None
    bd = lic_discovery.bundle_date(idx)
    return retention_an.analyse_retention(
        nva=[(p, idx.read(p, 2 * 1024 * 1024)) for p in idx.find(retention_an.NVA_PATH)[:8]],
        backup_xml=[(p, idx.read(p, 512 * 1024)) for p in idx.find(retention_an.BACKUP_XML_PATH)[:8]],
        backup_rows=tables.get("backup"), store=store, as_of=bd.date() if bd else None)


def stage_findings(ctx: Ctx) -> str:
    """Run all analysers and generate findings."""
    t = _tables(ctx)
    idx = ctx.index()
    dep = ctx.load("deployment_xml") or {}
    misc = ctx.load("misc") or {}
    host_perf = ctx.load("host_perf") or {}
    alias_map = ctx.load("_perf_alias") or {}
    perf_by_alias: dict[str, dict] = {}
    for a, key in alias_map.items():
        perf_by_alias[a] = host_perf.get(key) or {}
    mh_rows = domain.parse_hosts(_first(t, "managedhost", "managed_host"))
    notifs = ctx.load("notifications_raw") or []
    logsrc = ctx.load("logsources_raw") or []

    # Deduplicate notifications on their impacted object, validated against the rest of the bundle
    dctx = dedupe.DedupeContext.build(
        dep=dep, managed_hosts=mh_rows, host_perf=host_perf, log_sources=logsrc, applications=ctx.load("applications_raw") or [],
        autoupdate=ctx.load("autoupdate") or {}, log_evidence=ctx.load("notification_log_evidence") or {})
    notif_res = notif_an.analyse_notifications(notifs, dctx)
    log.info("notifications: %d raw -> %d unique (%d repeated groups, %d hidden duplicates)", notif_res["raw_total"], notif_res["total"],
             notif_res["repeated_groups"], notif_res["hidden_duplicates"])

    notif_hosts = Counter()
    for n in notif_res["items"]:                       # unique groups, not raw occurrences
        if n.get("status") not in ("closed",):
            notif_hosts[n.get("host")] += 1
            notif_hosts[n.get("host_ip")] += 1
    eps_by_host: dict[str, float] = {}
    for s in logsrc:
        if s.get("host"):
            eps_by_host[s["host"]] = eps_by_host.get(s["host"], 0.0) + s["eps"]

    dfiles = ctx.load("deploy_files") or {}
    res = roles_an.resolve_roles(dep, mh_rows, t, dfiles)
    ha_ev = roles_an.ha_evidence(dep, res, mh_rows, t, dfiles)
    topo = dep_an.build_topology(dep, res, perf_by_alias, eps_by_host, notif_hosts, ha_ev, t.get("deployed_component"))
    ver = roles_an.resolve_version(res, dep, dfiles, misc.get("version"))
    topo["version"] = ver
    for n in topo["nodes"]:
        log.info("deployment: host=%s role=%s confidence=%s sources=%s", n["hostname"], n["role"], n["role_confidence"], n["role_sources"])
    for x in res["excluded"]:
        log.info("deployment: excluded host=%s reason=%s", x["hostname"] or x["id"], x["reason"])
    checks = dep_an.validate_deployment(dep, topo, mh_rows, misc)

    stores = [s for s in (sizing_an._store(p) for p in host_perf.values() if isinstance(p, dict)) if s and s.get("use_pct") is not None]
    fullest = max(stores, key=lambda s: s["use_pct"]) if stores else None
    role_of_key = {n.get("perf_key"): n.get("role") for n in topo["nodes"] if n.get("perf_key")}
    retention = compute_retention(idx, t, host_perf, role_of_key)
    # reference time = newest last-seen in the table (the bundle date stamp is end-of-day); the fullest /store and the configured retention feed the coalescing assessment
    ls_res = ls_an.analyse_log_sources(logsrc, store_pct=fullest["use_pct"] if fullest else None, store=fullest, retention=retention)
    assessed_by_id = {r["id"]: r for r in ls_res.get("sources", [])}
    wc_res = wc_disc.build(ctx.load("wincollect_raw") or [], [{**x, **{k: v for k, v in assessed_by_id.get(x["id"], {}).items() if k in ("health", "issue", "severity", "age_hours")}} for x in logsrc], ctx.load("wincollect_ale") or {})
    app_res = ls_an.analyse_applications(ctx.load("applications_raw") or [], host_roles={n["hostname"]: n["role"] for n in topo["nodes"] if n.get("hostname")})

    perf_assess: list[dict] = []
    perf_hosts: dict[str, Any] = {}
    for key, p in host_perf.items():
        ident = p.get("identity", {})
        name = ident.get("hostname") or ident.get("ip") or key
        items = perf_an.assess_host(name, p)
        perf_assess += items
        perf_hosts[name] = perf_an.host_payload(name, p, role_of_key.get(key), items)
    perf_fleet = perf_an.fleet_payload(ctx.load("perf_fleet"), perf_hosts) if len(perf_hosts) > 1 else None
    perf_diag = ctx.load("perf_inventory") or {}

    # current EPS/FPM: sum of host values else sum of log sources
    cur_eps = sum(n["eps"] for n in topo["nodes"] if n.get("eps")) or ls_res["total_eps"] or None
    cur_fpm = sum(n["fpm"] for n in topo["nodes"] if n.get("fpm")) or None
    lr = ctx.load("licensing_raw") or {}
    ldisc = ctx.load("licensing_discovery") or {}
    usage = ctx.load("usage_raw") or {}
    n_other = max(0, len(topo["nodes"]) - 1)
    for k in ("eps", "fpm"):
        if usage.get(k):                       # say exactly which hosts the measured rate describes
            usage[k] = {**usage[k], "scope": "pipeline files of the host that produced this bundle"
                        + (f"; the other {n_other} managed host(s) have no pipeline data in this bundle, so the figure may understate deployment-wide usage" if n_other else "")}
    lic_res = lic_an.analyse_licensing(lr.get("license", {}), lr.get("eps_history", []), lr.get("fpm_history", []), cur_eps, cur_fpm,
                                       now=_as_of(ldisc), discovery=ldisc, usage=usage)
    apps_raw = ctx.load("applications_raw") or []
    app_hosts = [{**n, "app_count": None} for n in topo["nodes"] if n["role"] == "App Host"]
    dmem = next((to_int(r.get("appdefault")) for r in t.get("guiappframework_docker_config", []) if str(r.get("resource")) == "memory"), None)
    alloc_mb = sum(to_int(r.get("memory")) or 0 for r in t.get("installed_application_instance", [])) or None
    lic_res["app_framework"] = {**lic_an.app_framework(app_hosts, lic_res.get("licenses", []), apps_raw, alloc_mb, dmem),
                                "licensed_text": lic_res["app_framework"].get("licensed")}

    # environment: every field is validated against its source before it can be shown, exported or scored
    ov = validation_an.build_overview_validation(topo=topo, dep=dep, mh_rows=mh_rows, ver=ver, evidence=ctx.load("env_evidence") or {},
                                                 dfiles=dfiles, lic=lic_res)
    F = ov["fields"]
    by_host = {h["host_id"]: h for h in ov["virtualization"]["hosts"]}
    for n in topo["nodes"]:                                        # each host carries its own platform / hypervisor record
        if n.get("id") in by_host:
            n["virtualization"] = hv_an.node_view(by_host[n["id"]])
    version = F["version"]["value"]
    n_hosts = ov["hosts"]["detected"]
    for f in ov["audit"]:
        log.info("overview validation: %-18s %s (confidence %.2f) source=%s", f["label"], "OK" if f["ok"] else "UNABLE", f["confidence"], f["source"])
    env = {
        **validation_an.environment_view(F),
        "version_source": F["version"].get("source") or ver["source"], "version_consistent": ver["consistent"], "version_candidates": ver["candidates"],
        "hosts": n_hosts or None, "console": ov["hosts"]["console_hostname"] if F["console_count"]["value"] == 1 else None,
        "console_count": F["console_count"]["value"],
        "source_files": ctx.load("manifest").get("bytes_extracted") if ctx.load("manifest") else None,
        "supported_line": bool(version and re.match(r"7\.[4-9]\.", version)) if version else None,
        "validation": ov,
    }

    au = ctx.load("autoupdate") or {}
    sizing = sizing_an.analyse_sizing(topo, env, perf_hosts, lic_res)
    for h in sizing["hosts"]:
        log.info("sizing: host=%s role=%s cpu=%s ram=%s storage=%s -> %s", h["hostname"], h["role"], h["cpu"]["status"], h["ram"]["status"], h["storage"]["status"], h["status"])
    host_an = hosts_an.analyse_hosts(topo=topo, perf_hosts=perf_hosts, host_logs=ctx.load("host_logs") or {}, notifications=notif_res,
                                     applications_raw=app_res.get("items", []), licensing=lic_res, sizing=sizing, checks=checks, mh_rows=mh_rows)
    for h in host_an["hosts"]:
        log.info("host health: host=%s role=%s score=%s status=%s weakest=%s", h["hostname"], h["role"], h["score"], h["status"], h["weakest"])
    analysis = {
        "hosts": host_an, "sizing": sizing, "environment": env, "topology": topo, "deployment_checks": checks, "notifications": notif_res, "logsources": ls_res,
        "wincollect": wc_res, "applications": app_res, "performance_assessments": perf_assess, "performance_hosts": perf_hosts,
        "performance_fleet": perf_fleet, "performance_diagnostics": perf_diag,
        "licensing": lic_res, "autoupdate": au, "deployment_xml_summary": {k: dep.get(k) for k in ("file", "valid_xml", "root_tag", "version")},
    }
    ref_rows = _first(t, "reference_data", "reference_set", "reference_table")
    ref_res = refset_an.analyse_referencesets(ref_rows, host_logs=ctx.load("host_logs") or {}, notifications=notif_res, applications=app_res)
    analysis["referencesets"] = ref_res
    bd = lic_discovery.bundle_date(idx)
    analysis["dbstats"] = dbstats_an.analyse_dbstats(t.get("q_db_size"), t.get("q_table_size"), t.get("q_table_bloat"), as_of=bd)
    analysis["retention"] = retention
    analysis["offense_log"] = offenses_an.scan_bundle(idx, lic_discovery.bundle_date(idx))
    analysis["offense_inventory"] = offense_inventory_an.scan_bundle(idx)
    analysis["capacity"] = capacity_an.analyse(
        topology=topo, hosts=host_an, sizing=sizing, licensing=lic_res, logsources=ls_res, retention=retention, notifications=notif_res, perf_hosts=perf_hosts,
        pipeline=eps_pipeline.collect(idx, topo["nodes"], bd), layouts=storage_layout_an.by_host(topo["nodes"], ctx.load("env_evidence") or {}))
    for f in analysis["capacity"]["findings"]:
        log.info("capacity: %s host=%s severity=%s", f["code"], f["host"], f["severity"])
    analysis["app_reco"] = app_reco_an.analyse_app_reco(
        app_res, content_ext.parse_content_packages(t.get("content_package", []), t.get("content_localization"), t.get("content_status")),
        logsrc, t.get("flowsource", []), lic_res, env)
    for r in analysis["app_reco"]["items"]:
        log.info("app reco: %-34s %-30s priority=%s score=%s", r["name"], r["status"], r["priority"], r.get("score"))
    analysis["eps_history"] = eps_history.analyse_bundle(idx, nodes=topo["nodes"], licensing=lic_res, capacity=analysis["capacity"], bundle_dt=bd)
    for v in analysis["eps_history"]["views"]:
        log.info("eps history: %s source=%s average=%s peak=%s samples=%s span=%s coverage=%s scenario=%s", v["host"], v.get("source_kind"), v["average"], v.get("peak_observed"), v["samples"],
                 v["observation"]["span_text"], (v.get("coverage") or {}).get("label"), v["assessment"]["scenario"])
    # host-wise licensing: the host selector's data, built from the same topology / pool / EPS-history views the other tabs use
    lic_res["hosts"] = lic_hosts.build(topo, lic_res, analysis["eps_history"], lic_res.get("as_of"))
    for h in lic_res["hosts"]["hosts"]:
        log.info("licensing host: %s role=%s allocated eps=%s fpm=%s history=%s risk=%s", h["hostname"], h["role"], h["allocation"]["eps"], h["allocation"]["fpm"], h["coverage"]["eps_history"], h["risk"])
    # persist
    for k, v in analysis.items():
        ctx.save(f"a_{k}", v)
    fs = fnd.build_findings(analysis)
    ctx.save("_findings", fs)
    return f"{len(fs)} findings"


def stage_recommendations(ctx: Ctx) -> str:
    fs = ctx.load("_findings") or []
    analysis = {k: ctx.load(f"a_{k}") for k in ("environment", "topology", "logsources", "wincollect", "applications", "licensing", "sizing", "hosts")}
    lic_a = analysis["licensing"] or {}
    available = {
        "deployment": bool((analysis["topology"] or {}).get("nodes")),
        "notifications": bool((ctx.load("notifications_raw") or [])),
        "logsources": bool((analysis["logsources"] or {}).get("total")),
        "applications": bool((analysis["applications"] or {}).get("total")),
        "performance": bool(ctx.load("host_perf")),
        "licensing": bool(lic_a.get("has_data") and lic_a.get("licensed_validated")),
        "wincollect": (analysis["wincollect"] or {}).get("coverage") == "assessed",
        "infrastructure": bool((analysis["sizing"] or {}).get("available")),
    }
    partial = {"wincollect"} if (analysis["wincollect"] or {}).get("coverage") == "partial" else set()
    cats = scoring.score_categories(fs, available, partial)
    ov = scoring.overall(cats)
    ctx.save("scores", {"categories": cats, "overall": ov, "available": available})
    ctx.save("top_recommendations", fnd.top_recommendations(fs, 10))
    return f"overall {ov['score']}"


def stage_summary(ctx: Ctx) -> str:
    keys = ("environment", "topology", "logsources", "wincollect", "applications", "licensing", "sizing", "hosts", "dbstats")
    analysis = {k: ctx.load(f"a_{k}") for k in keys}
    sc = ctx.load("scores")
    fs = ctx.load("_findings") or []
    summary = fnd.executive_summary(analysis, sc["overall"], sc["categories"], fs)
    ctx.save("executive_summary", summary)
    return summary["headline"]


STAGE_FUNCS: dict[str, Callable[[Ctx], str]] = {
    "extract": stage_extract, "deployment": stage_deployment, "database": stage_database, "performance": stage_performance,
    "applications": stage_applications, "wincollect": stage_wincollect, "notifications": stage_notifications,
    "licensing": stage_licensing, "findings": stage_findings, "recommendations": stage_recommendations, "summary": stage_summary,
}
