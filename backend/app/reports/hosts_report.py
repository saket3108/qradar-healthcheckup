"""Customer-facing row builders for the Managed Host Health Assessment section (shared by PDF / DOCX / PPTX)."""
from __future__ import annotations

from typing import Any

from app.analysis.hosts import DIM_LABEL, DIMENSIONS

STATUS_LABEL = {"healthy": "Healthy", "warning": "Warning", "critical": "Critical", "unknown": "Not assessed"}
# lower-case label -> hex colour; used by every export to colour the Status columns
STATUS_HEX = {"healthy": "24A148", "warning": "B88400", "critical": "DA1E28", "not assessed": "6F7782", "not measured": "6F7782", "info": "6F7782"}
SYMBOL = {"healthy": "\u2714", "warning": "\u26A0", "critical": "\u2716", "unknown": "?"}
OVERVIEW_HEADER = ["Host", "Role", "Score", "Status", "CPU", "Disk (/store)", "Notif.", "Crit.", "Warn."]


def has_data(s: dict[str, Any] | None) -> bool:
    return bool(s and s.get("available") and s.get("hosts"))


def _clip(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;:(") + "..."


def status_label(h: dict[str, Any]) -> str:
    return STATUS_LABEL[h["status"]]


def cpu_text(h: dict[str, Any]) -> str:
    c = h.get("cpu_data") or {}
    if not c.get("measured"):
        return "not measured"
    return f"avg {c['avg']:.0f}% / p95 {'n/a' if c.get('p95') is None else format(c['p95'], '.0f') + '%'} / peak {c['peak']:.0f}%"


def disk_text(h: dict[str, Any]) -> str:
    rows = h.get("storage_rows") or []
    if not rows:
        return "not measured"
    st = next((r for r in rows if r["mount"] == "/store"), None)
    r = st or max(rows, key=lambda x: x["use_pct"])
    return f"{r['mount']} {r['use_pct']:.0f}%"


def notif_text(h: dict[str, Any]) -> str:
    n = h.get("notifications") or []
    return str(sum(int(x.get("count") or 1) for x in n)) if n else "0"


def intro_text(s: dict[str, Any]) -> str:
    sm = s.get("summary") or {}
    return (f"The environment was assessed as a whole and host by host. {sm.get('total', 0)} managed host(s) were discovered; "
            f"logs and performance data were collected from {sm.get('collected', 0)} of them. Each host is scored over nine dimensions "
            "(CPU, memory, storage, deployment, notifications, applications, high availability, licence and services); a dimension that "
            "was not measured is excluded from the score and never assumed healthy.")


def summary_rows(s: dict[str, Any]) -> list[list[str]]:
    sm = s["summary"]
    return [["Total managed hosts", str(sm["total"])], ["Healthy", str(sm["healthy"])], ["Warning", str(sm["warning"])], ["Critical", str(sm["critical"])],
            ["Not assessed (no host data)", str(sm["unknown"])], ["Average host score", "n/a" if sm.get("average_score") is None else f"{sm['average_score']}/100"]]


def overview_rows(s: dict[str, Any]) -> list[list[str]]:
    return [[str(h["hostname"]), h["role_name"] or "-", "n/a" if h["score"] is None else str(h["score"]), status_label(h), cpu_text(h), disk_text(h),
             notif_text(h), str(len(h["critical_findings"])), str(len(h["warnings"]))] for h in s["hosts"]]


def critical_host_rows(s: dict[str, Any]) -> list[list[str]]:
    """Critical Host Summary: one row per critical host listing the reasons it is critical."""
    rows = []
    for h in s["hosts"]:
        if h["status"] != "critical":
            continue
        titles = [c["title"] for c in h["critical_findings"]]
        rows.append([str(h["hostname"]), h["role_name"] or "-", str(h["score"]), "; ".join(titles[:4]) or (h["reasons"][0] if h["reasons"] else "-")])
    return rows


def dimension_rows(h: dict[str, Any]) -> list[list[str]]:
    out = []
    for k in DIMENSIONS:
        d = h["dimensions"][k]
        out.append([DIM_LABEL[k], "n/a" if d["score"] is None else str(d["score"]), "not measured" if d["score"] is None and d["status"] == "unknown" else
                    ("not applicable" if d["score"] is None else STATUS_LABEL.get(d["status"], d["status"])), _clip(d["summary"], 260)])
    return out


def storage_rows(h: dict[str, Any]) -> list[list[str]]:
    return [[r["mount"], f"{r['use_pct']:.0f}%", f"{r['free_gb']:.1f} GB", STATUS_LABEL.get(r["status"], r["status"].title())] for r in h.get("storage_rows") or [] if r.get("key")]


def service_rows(h: dict[str, Any]) -> list[list[str]]:
    return [[r["service"], r["state"].replace("_", " "), str(r["restarts"]), str(r["errors"]), r["status"].title() if r["status"] != "n/a" else "n/a",
             r["reason"] or "-"] for r in h.get("service_rows") or [] if r["expected"] or r["state"] != "not_observed"]


def log_rows(h: dict[str, Any]) -> list[list[str]]:
    return [[c["label"], str(c["count"]), str(c.get("first") or "-")[:16].replace("T", " "), str(c.get("last") or "-")[:16].replace("T", " "), c["severity"].upper()]
            for c in h.get("log_findings") or []]


def eps_text(h: dict[str, Any]) -> str | None:
    e = h.get("eps")
    if not e:
        return None
    f = lambda v: "n/a" if v is None else f"{v:,.1f}"  # noqa: E731
    return f"EPS current {f(e.get('current'))}, average {f(e.get('average'))}, peak {f(e.get('peak'))} (source: {e.get('source')})"


def identity_text(h: dict[str, Any]) -> str:
    bits = [("IP", h.get("ip")), ("Host ID", h.get("host_id")), ("Managed host ID", h.get("managed_host_id")), ("Version", h.get("version")),
            ("Appliance", h.get("appliance_type")), ("Platform", h.get("platform")), ("Hypervisor", h.get("hypervisor")),
            ("Hardware Type", h.get("hardware_class")), ("Virtualization", h.get("virtualization_technology"))]
    txt = " | ".join(f"{k} {v}" for k, v in bits if v)
    if h.get("bundle") == "not_collected":
        txt += " | No logs or performance data were collected from this host."
    return txt


def recommendation_rows(h: dict[str, Any]) -> list[list[str]]:
    return [[r["host"], r["recommendation"], r["reason"]] for r in h.get("recommendations") or []]


def timeline_rows(h: dict[str, Any]) -> list[list[str]]:
    return [[str(t["ts"])[:16].replace("T", " "), t["event"]] for t in h.get("timeline") or []]


def host_blocks(s: dict[str, Any]) -> list[dict[str, Any]]:
    """Host-by-host narrative blocks, worst hosts first (the order of s['hosts'])."""
    out = []
    for h in s["hosts"]:
        out.append({"host": str(h["hostname"]), "title": f"{h['hostname']} - {h['role_name']}", "status": status_label(h), "score": h["score"], "identity": identity_text(h),
                    "dimensions": dimension_rows(h), "storage": storage_rows(h), "services": service_rows(h), "logs": log_rows(h), "eps": eps_text(h),
                    "critical": [f"{c['title']}: {c['detail']}" for c in h["critical_findings"]], "warnings": [f"{w['title']}: {w['detail']}" for w in h["warnings"]],
                    "recommendations": recommendation_rows(h), "timeline": timeline_rows(h),
                    "correlations": [f"{c['conclusion']} Evidence: {c['evidence']}" for c in h.get("correlations") or []],
                    "applications": [f"{a['name']} - {a.get('status') or 'unknown'}" for a in h.get("applications") or []]})
    return out


def all_recommendations(s: dict[str, Any]) -> list[list[str]]:
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    rows = [r for h in s["hosts"] for r in h.get("recommendations") or []]
    rows.sort(key=lambda r: rank.get(r.get("severity"), 4))
    return [[r["host"], r["recommendation"], r["reason"]] for r in rows]


def notes(s: dict[str, Any]) -> list[str]:
    return list(s.get("notes") or [])


def pptx_payload(s: dict[str, Any]) -> dict[str, Any]:
    sm = s["summary"]
    tiles = [{"host": str(h["hostname"]), "role": h["role_name"] or "", "status": h["status"], "symbol": SYMBOL[h["status"]], "score": h["score"]} for h in s["hosts"]][:12]
    recs = all_recommendations(s)
    return {"has_data": True, "intro": intro_text(s), "summary": summary_rows(s), "tiles": tiles,
            "matrix": [[r[0], r[1], r[2], r[3], r[4], r[5], r[6]] for r in overview_rows(s)][:10],
            "critical": [[r[0], r[1], r[2], _clip(r[3], 170)] for r in critical_host_rows(s)][:6],
            "recommendations": [[r[0], _clip(r[1], 150), _clip(r[2], 120)] for r in recs[:6]],
            "correlations": [f"{h['hostname']}: {c['conclusion']}" for h in s["hosts"] for c in h.get("correlations") or []][:3],
            "counts": {"total": sm["total"], "healthy": sm["healthy"], "warning": sm["warning"], "critical": sm["critical"], "unknown": sm["unknown"]},
            "notes": notes(s)[:2]}
