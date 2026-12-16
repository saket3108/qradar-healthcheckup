"""Single validated findings register shared by every report.

One entry per stored finding (id, category, severity, affected host, affected object, observation, evidence, recommendation, status).  All severity
counts in every report derive from this register.  The consolidated *issues* (``app.analysis.critical``) group register entries that share one
evidenced cause; every entry keeps a reference to its issue, and every issue keeps references to all of its entries - nothing is dropped.
"""
from __future__ import annotations

from typing import Any

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
ACTIVE = ("open", "accepted")
LOCALHOST = "localhost (127.0.0.1)"


def _clip(s: Any, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "\u2026"


def evidence_lines(ev: Any, limit: int = 4) -> list[str]:
    """Plain, customer-readable evidence lines from whatever shape the analysis stored."""
    out: list[str] = []
    items = ev if isinstance(ev, list) else [ev] if isinstance(ev, dict) else []
    for e in items:
        if isinstance(e, str):
            out.append(_clip(e, 220))
        elif isinstance(e, dict):
            if "count" in e and "category" in e:
                span = f" ({str(e.get('first', ''))[:10]} to {str(e.get('last', ''))[:10]})" if e.get("first") else ""
                out.append(f"{e['count']:,} {e['category']} error entries" + (f" on {e['host']}" if e.get("host") else "") + span)
            elif "message" in e:
                out.append(_clip(e["message"], 200) + (f" [{str(e['timestamp'])[:10]}]" if e.get("timestamp") else ""))
            elif "name" in e and "eps" in e:
                out.append(f"{e['name']}: {e['eps']:g} average EPS, coalescing {str(e.get('coalescing', 'n/a')).lower()}")
            else:
                out.append(_clip(", ".join(f"{k}: {v}" for k, v in list(e.items())[:4]), 200))
        if len(out) >= limit:
            break
    return out


def _object(f: dict[str, Any], meta: dict[str, Any], evid: list[str]) -> str:
    src, ref, ev = meta.get("source") or "", meta.get("source_ref") or "", meta.get("evidence")
    if src == "notification":
        return f"Notification #{ref}" if ref else "Notification"
    if src == "logsource":
        names = [str(x) for x in ev if isinstance(x, str)] if isinstance(ev, list) else []
        return (", ".join(names[:2]) + (f" (+{len(names) - 2} more)" if len(names) > 2 else "")) if names else (ref.split(":")[-1] + " log sources")
    if src == "host_logs" and isinstance(ev, dict) and ev.get("category"):
        return f"{ev['category']} log"
    if src == "application":
        return f["title"].split(":")[-1].strip() if ":" in f["title"] else ref or "Application"
    return _clip(ref or f["title"], 60)


def display_hosts(hosts: list[str], topo: dict[str, Any] | None) -> str:
    by_ip = {n.get("ip"): n.get("hostname") for n in (topo or {}).get("nodes", []) if n.get("ip") and n.get("hostname")}
    out = []
    for h in hosts or []:
        h = str(h)
        out.append(LOCALHOST if h in ("127.0.0.1", "localhost") else f"{by_ip[h]} ({h})" if h in by_ip else h)
    return ", ".join(dict.fromkeys(out))


def build(findings: list[dict[str, Any]], meta: dict[str, dict[str, Any]], critical: list[dict[str, Any]], topo: dict[str, Any] | None = None) -> dict[str, Any]:
    """``findings``: the model findings; ``meta``: id -> {source, source_ref, evidence}; ``critical``: ``critical_findings`` issues."""
    issue_of: dict[str, dict[str, Any]] = {}
    for c in critical:
        for fid in c.get("finding_ids", []):
            issue_of[fid] = c
    live = [f for f in findings if f.get("status") in ACTIVE or f.get("status") is None]
    live.sort(key=lambda f: (SEV_ORDER.get(f["severity"], 5), f.get("priority") or "P9", f["category"], f["title"]))
    entries = []
    for n, f in enumerate(live, 1):
        m = meta.get(f["id"], {})
        ev = evidence_lines(m.get("evidence"))
        recs = f.get("recommendation") or []
        rec = recs[0] if isinstance(recs, list) and recs else (recs if isinstance(recs, str) else "")
        iss = issue_of.get(f["id"])
        entries.append({"id": f"F-{n:03d}", "uid": f["id"], "code": f["code"], "category": f["category"], "severity": f["severity"], "priority": f.get("priority"),
                        "title": f["title"], "host": display_hosts(f.get("hosts") or [], topo) or "Not host-specific", "hosts": list(f.get("hosts") or []),
                        "object": _object(f, m, ev), "observation": f.get("observation") or "", "evidence": ev, "impact": f.get("impact") or "",
                        "recommendation": rec, "recommendations": list(recs) if isinstance(recs, list) else [], "status": f.get("status") or "open",
                        "issue": iss["rank"] if iss else None})
    counts = {k: sum(1 for e in entries if e["severity"] == k) for k in ("critical", "high", "medium", "low", "info")}
    counts["total"] = len(entries)
    by_uid = {e["uid"]: e for e in entries}
    issues = []
    for c in critical:
        members = [by_uid[u]["id"] for u in c.get("finding_ids", []) if u in by_uid]
        hosts = [h for u in c.get("finding_ids", []) if u in by_uid for h in by_uid[u]["hosts"]]
        issues.append({**c, "members": members, "host": display_hosts(list(dict.fromkeys(hosts)), topo) or "Not host-specific"})
    covered = {m for i in issues for m in i["members"]}
    unlinked = [e["id"] for e in entries if e["severity"] in ("critical", "high") and e["id"] not in covered]
    issue_counts = {"critical": sum(1 for i in issues if i["severity"] == "critical"), "high": sum(1 for i in issues if i["severity"] == "high"), "total": len(issues)}
    return {"entries": entries, "counts": counts, "issues": issues, "issue_counts": issue_counts, "unlinked": unlinked}


def reconciliation(reg: dict[str, Any]) -> str:
    """The one sentence every report uses so register counts and consolidated-issue counts are never presented as a contradiction."""
    c, ic = reg["counts"], reg["issue_counts"]
    n = c["critical"] + c["high"]
    if not n:
        return "No critical or high-risk findings were identified."
    base = f"{c['critical']} critical and {c['high']} high-risk finding(s) require attention"
    if ic["total"] == n:
        return base + "."
    return (f"{base}. Findings that share one evidenced cause are consolidated into {ic['total']} issue(s) "
            f"({ic['critical']} critical, {ic['high']} high); every finding remains listed in the findings register.")


def of(model: dict[str, Any]) -> dict[str, Any]:
    """The model's register; derived from its findings when a hand-built model (tests, tools) does not carry one."""
    reg = model.get("register")
    if reg is None:
        reg = build(model.get("findings") or [], {}, model.get("critical_findings") or [], model.get("topology"))
        model["register"] = reg
    return reg
