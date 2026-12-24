"""PPTX export: prepares slide-ready data + chart images and invokes the pptxgenjs generator."""
from __future__ import annotations

import base64
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.analysis import wincollect_discovery as wc_disc
from app.analysis.storage_reco import plain
from app.core.config import get_settings
from app.reports import app_reco_report
from app.reports import legal as legal_tpl
from app.reports import eps_report, capacity_report, app_rows, arch_diagram, charts, coalescing_report, deploy_lic, hosts_report, offenses_report, dbstats_report, perf_report, refset_report, sizing_report

GEN = Path(__file__).resolve().parents[2] / "pptx_gen" / "generate.js"


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _gb(v):
    return f"{v / 1024**3:.0f} GB" if v else "-"


def _plan(model: dict[str, Any]) -> dict[str, list[str]]:
    plan: dict[str, list[str]] = {"immediate": [], "short": [], "medium": []}
    for t in model["top_recommendations"]:
        action = plain(t["recommendation"][0]) if t["recommendation"] else t["title"]
        line = f"{t['title']}: {action}"[:210]
        key = "immediate" if t["severity"] == "critical" else "short" if t["severity"] == "high" else "medium"
        plan[key].append(line)
    return {k: v[:6] for k, v in plan.items()}


def _lic_rows(lic: dict[str, Any]) -> list[list[str]]:
    return deploy_lic.lic_usage_rows(lic)


def build_payload(model: dict[str, Any]) -> dict[str, Any]:
    a, cfg = model["assessment"], model["config"]
    S = model["scores"]
    cats, ov = S.get("categories") or {}, S.get("overall") or {}
    lic = model["licensing"] or {}
    ls, wc, apps = model["logsources"], model["wincollect"], model["applications"]
    images: dict[str, str] = {}
    if ov:
        images["gauge"] = _b64(charts.gauge(ov["score"], f"Grade {ov['grade']}"))
        images["donut"] = _b64(charts.severity_donut(ov.get("severity_totals", {})))
    if cats:
        images["category_bars"] = _b64(charts.category_bars(cats))
    arch_png = arch_diagram.architecture_png(model["topology"], "pptx")
    images["deployment"] = _b64(arch_png)
    from PIL import Image as _PI
    import io as _io
    aw, ah = _PI.open(_io.BytesIO(arch_png)).size
    if ls.get("protocols"):
        pr = ls["protocols"]
        images["protocols"] = _b64(charts.bar([p["name"] for p in pr], [p["count"] for p in pr], "Log sources by protocol", size=(6.2, 3.4)))
    if wc.get("versions") and wc.get("total"):
        images["wc_versions"] = _b64(charts.bar([v["version"] for v in wc["versions"]][:10], [v["count"] for v in wc["versions"]][:10], "Agent versions",
                                                color=charts.TEAL, horizontal=False, size=(6.2, 3.4)))
    co = coalescing_report.of(model)
    if coalescing_report.has_data(co):
        images["co_status"] = _b64(charts.coalescing_status_donut(co["enabled"], co["disabled"], co["not_available"], size=(3.4, 3.0)))
        lbl, vals, cols = coalescing_report.chart_data(co, 7)
        if lbl:
            images["co_top"] = _b64(charts.hbar(lbl, vals, cols, " EPS", size=(6.2, 3.0), fmt="{:,.0f}"))
    rs = model.get("referencesets") or {}
    if refset_report.has_data(rs):
        lbl, vals, risks = refset_report.chart_data(rs, 5)
        images["refset_chart"] = _b64(charts.refset_chart(lbl, vals, risks, size=(6.0, 3.0)))
    ds = model.get("dbstats") or {}
    if dbstats_report.has_data(ds):
        images["db_largest"] = _b64(charts.hbar([t["table"] for t in ds["top_tables"][:8]], [t["mb"] for t in ds["top_tables"][:8]], ["#4589ff"] * min(8, len(ds["top_tables"])), " MB", size=(6.0, 3.0)))
        tb = ds["top_bloated"][:8]
        images["db_bloat"] = _b64(charts.hbar([r["table"] for r in tb], [r["bloat_pct"] for r in tb], [charts.BLOAT_COLORS.get(r["rating"], "#4589ff") for r in tb], "%", size=(6.0, 3.0), fmt="{:.1f}"))
    picked = perf_report.pick_host(model)
    perf: dict[str, Any] = {"host": None, "verdict": perf_report.no_findings_text(model), "stats": [], "procs": [], "disks": [], "recos": [], "notes": []}
    if picked:
        pname, ph = picked
        rendered = perf_report.host_charts(ph, size=(6.2, 2.5))
        for key, slot in (("cpu", "perf_cpu"), ("memory", "perf_mem"), ("disk_io", "perf_disk"), ("network", "perf_net"), ("load", "perf_load")):
            if key in rendered:
                images[slot] = _b64(rendered[key])
        perf.update({"host": f"{pname}" + (f" ({ph['role']})" if ph.get("role") else ""), "verdict": perf_report.verdict_text(ph),
                     "stats": perf_report.summary_rows(ph)[:8], "procs": perf_report.proc_rows(ph.get("top_cpu") or []),
                     "disks": perf_report.disk_rows(ph, 8), "notes": perf_report.missing_notes(ph, rendered)})
    perf["recos"] = [f"{p['label']} ({p['host']}): {p['recommendation'][0]}"[:200] for p in perf_report.findings(model, 6) if p.get("recommendation")]
    if lic.get("has_data"):
        for k, nm in (("eps", "EPS"), ("fpm", "FPM")):
            m = lic.get(k) or {}
            if (m.get("usage") or {}).get("status") == "validated":          # no gauge unless the usage passed validation
                images[f"lic_{k}"] = _b64(charts.usage_gauge(m.get("consumption_pct"), f"{nm} of allocation"))
        if (lic.get("eps") or {}).get("series"):
            images["lic_chart"] = _b64(charts.licence_chart(lic["eps"]))
    ehm = eps_report.of(model)
    if eps_report.has_data(ehm):
        images["eps_chart"] = _b64(eps_report.chart_png(eps_report.view(ehm), (7.6, 3.3)))
    capm = capacity_report.of(model)
    if capacity_report.has_data(capm):
        images["cap_gauge"] = _b64(capacity_report.licence_png(capm))
        images["cap_hosts"] = _b64(capacity_report.host_eps_png(capm))
        images["cap_storage"] = _b64(capacity_report.storage_png(capm))
        tpng = capacity_report.trend_png(capm)
        if tpng:
            images["cap_trend"] = _b64(tpng)
    logo_b64 = None
    if cfg.get("logo_path") and Path(cfg["logo_path"]).exists():
        logo_b64 = "image/png;base64," + _b64(Path(cfg["logo_path"]).read_bytes())
    wv = wc_disc.report_view(wc)
    wc_slim = {k: wc.get(k) for k in ("total", "managed", "standalone", "disconnected", "outdated", "error", "connected")}
    wc_slim.update(coverage=wv["coverage"], coverage_label=wv["coverage_label"], narrative=wv["narrative"], log_sources=wv["log_sources"], agents=wv["agents"],
                   agent_header=wv["agent_header"], agent_rows=wv["agent_rows"][:10])
    for k in ("old_versions", "communication_problems", "config_issues", "deployment_problems"):
        wc_slim[k] = wc.get(k, [])
    perf_rows = [[p["host"], p["label"], p["severity"], p["finding"][:140]] for p in perf_report.findings(model, 10)]
    return {"model": {
        "title": cfg["title"], "customer": a["customer"], "consultant": a["consultant"], "generated": a["generated"], "classification": cfg["classification"],
        "version": deploy_lic.vtext(model, "version") if deploy_lic.vtext(model, "version") != deploy_lic.UNABLE else "", "sections": cfg["sections"], "comments": model["comments"], "overall": ov, "logo": logo_b64,
        "summary": {"headline": model["summary"].get("headline", ""), "paragraphs": model["summary"].get("paragraphs", []), "highlights": model["summary"].get("highlights", []),
                    "critical_findings": model.get("critical_lines", [])},
        "critical_findings": [{"rank": c["rank"], "indicator": c["indicator"], "title": c["title"], "modules": ", ".join(c["modules"]), "action": coalescing_report.clip(plain(c["recommendation"]), 150)}
                              for c in (model.get("critical_findings") or [])],
        "critical_total": len(model.get("critical_findings") or []), "critical_counts": coalescing_report.counts_line(model.get("critical_findings") or []),
        "environment": {"rows": deploy_lic.env_rows(model), "version": deploy_lic.vtext(model, "version"), "deployment_type": deploy_lic.vtext(model, "deployment_type"),
                        "hosts": deploy_lic.vtext(model, "detected_hosts"), "install_type": deploy_lic.state_text(model, "install_type"),
                        "platform": deploy_lic.state_text(model, "platform"), "hypervisor": deploy_lic.hypervisor_text(model), "virt": deploy_lic.virt_host_rows(model),
                        "virt_note": deploy_lic.virt_note(model) or "", "audit": deploy_lic.audit_rows(model)},
        "nodes": [{"hostname": n.get("hostname") or "", "role": n.get("role"), "cpu": n.get("cpu_cores"), "ram": _gb(n.get("memory_bytes")), "disk": _gb(n.get("disk_bytes"))} for n in model["topology"].get("nodes", [])],
        "deployment": {"image_ratio": aw / ah, "arch_summary": arch_diagram.architecture_summary(model["topology"]), "summary": deploy_lic.deployment_summary_rows(model["topology"]), "ha": deploy_lic.ha_assessment_rows(model["topology"]), "host_header": deploy_lic.host_table(model["topology"])[0],
                       "hosts": deploy_lic.host_table(model["topology"])[1],
                       "observations": deploy_lic.deployment_observations(model["topology"], model["deployment_checks"]),
                       "recommendations": deploy_lic.deployment_recommendations(model["topology"], model["deployment_checks"])},
        "notif": {"by_severity": model["notifications"].get("by_severity", {}), "total": model["notifications"].get("total", 0),
                  "hidden": model["notifications"].get("hidden_duplicates", 0),
                  "top": [{**r, "title": r["notification"]} for r in model["notifications"].get("export_rows", [])
                          if r["severity"].lower() in ("critical", "high", "medium")][:10]},
        "offenses": offenses_report.pptx_payload(model.get("offenses")) if offenses_report.has_data(model.get("offenses")) else {"has_data": False},
        "logsources": {**{k: ls.get(k) for k in ("total", "enabled", "disabled", "error", "silent_count", "total_eps", "top_eps", "healthy", "warning", "critical")},
                       "health_score": (ls.get("health_score") or {}).get("score"), "health_label": (ls.get("health_score") or {}).get("label"),
                       "critical_rows": [[i["name"], i["protocol"], i["issue"][:70], i["last_event"], i["recommendation"][:90]] for i in (model.get("logsource_report") or {}).get("top_problematic", [])[:8]],
                       "recommendations": (model.get("logsource_report") or {}).get("recommendations", [])[:4]
                       },
        "coalescing": coalescing_report.pptx_payload(co, coalescing_report.options(cfg)) if coalescing_report.has_data(co) else {"has_data": False},
        "wincollect": wc_slim,
        "applications": {k: apps.get(k) for k in ("total", "running", "stopped", "degraded", "error", "high_risk")},
        "legal": legal_tpl.of(model),
        "app_reco": app_reco_report.pptx_payload(model["app_reco"]) if app_reco_report.has_data(model.get("app_reco")) else {"has_data": False},
        "app_rows": app_rows.rows(apps.get("items", []), 12), "app_summary": app_rows.summary_lines(apps), "app_assessment": (apps.get("assessment") or [])[:4],
        "referencesets": refset_report.pptx_payload(rs) if refset_report.has_data(rs) else {"has_data": False},
        "dbstats": dbstats_report.pptx_payload(ds) if dbstats_report.has_data(ds) else {"has_data": False},
        "perf_rows": perf_rows, "perf": perf,
        "sizing": sizing_report.pptx_payload(model["sizing"]) if sizing_report.has_data(model.get("sizing")) else {"has_data": False},
        "capacity": capacity_report.pptx_payload(capm) if capacity_report.has_data(capm) else {"has_data": False},
        "eps": eps_report.pptx_payload(ehm) if eps_report.has_data(ehm) else {"has_data": False},
        "hosts": hosts_report.pptx_payload(model["hosts"]) if hosts_report.has_data(model.get("hosts")) else {"has_data": False},
        "licensing": {"has_data": bool(lic.get("has_data")), "eps_meter": deploy_lic.meter_text(lic.get("eps"), "EPS"), "fpm_meter": deploy_lic.meter_text(lic.get("fpm"), "FPM"), "rows": _lic_rows(lic), "host_rows": deploy_lic.lic_host_rows(lic, 10), "host_note": deploy_lic.lic_host_note(lic, 10), "summary": deploy_lic.lic_summary_rows(lic), "records": deploy_lic.lic_record_rows(lic), "calc": deploy_lic.lic_calc_rows(lic), "notes": deploy_lic.lic_validation_notes(lic),
                      "discovery": deploy_lic.lic_discovery_text(lic)},
        "recs": [{"rank": t["rank"], "title": t["title"], "severity": t["severity"], "priority": t["priority"], "action": (plain(t["recommendation"][0]) if t["recommendation"] else "")[:160]} for t in model["top_recommendations"]],
        "plan": _plan(model), "next_steps": cfg["next_steps"][:6]},
        "images": images}


def build_pptx(model: dict[str, Any]) -> bytes:
    payload = build_payload(model)
    with tempfile.TemporaryDirectory() as td:
        inp, out = Path(td) / "in.json", Path(td) / "out.pptx"
        inp.write_text(json.dumps(payload))
        r = subprocess.run([get_settings().node_bin, str(GEN), str(inp), str(out)], capture_output=True, text=True, timeout=180, cwd=GEN.parent)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(f"PPTX generation failed: {r.stderr[:800]}")
        return out.read_bytes()
