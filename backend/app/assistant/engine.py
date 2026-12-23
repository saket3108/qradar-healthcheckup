"""QRadar assistant – answers questions strictly from the uploaded assessment data.

Deterministic intent engine (always available, no external calls).  When ``QHC_LLM_BASE_URL`` is configured the
engine's grounded answer plus a compact data context is sent to an OpenAI-compatible endpoint to be rephrased/extended;
if the call fails the deterministic answer is returned, so the assistant never hard-fails.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.analysis import kb
from app.core.config import get_settings

log = logging.getLogger(__name__)
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

INTENTS: list[tuple[str, re.Pattern[str]]] = [
    ("why_score_low", re.compile(r"why.*(health|score).*(low|bad|poor|down|\d)|(low|poor|bad).*(health )?score|score.*(explain|breakdown|reason)|what.*(drag|lower|reduc).*score", re.I)),
    ("critical", re.compile(r"(show|list|what|give).*(critical|urgent|severe)|critical (findings|issues)|\bp1\b", re.I)),
    ("fix_first", re.compile(r"(fix|address|prioriti[sz]e|tackle|start).*first|top (priorit|recommend|action)|what should.*(customer|we|i).*(do|fix)|next steps?|priorit", re.I)),
    ("eps_high", re.compile(r"(why|what).*(eps|events? per second).*(high|spike|exceed|licen)|\beps\b.*(high|exceed|license|licence|usage|consum)|top eps|noisy", re.I)),
    ("explain_notification", re.compile(r"explain.*notif|notif.*(mean|explain|about)|what does.*notif|notification\s*#?\s*\d+", re.I)),
    ("hosts", re.compile(r"(which|what|worst|top|most).*(managed )?hosts?.*(problem|issue|unhealthy|critical|cause|causing|worst)|problematic hosts?|host (health|score)|managed host (health|analysis)|"
                         r"per[- ]host|host[- ]by[- ]host|\b(ep|ec|fp|dn|apphost)\d\b", re.I)),
    ("sizing", re.compile(r"siz(e|ing)|undersiz|vcpu|ibm (recommend|guidance|requirement|minimum)|compliance|below (the )?(ibm|recommend)|hardware (requirement|compliance)|infrastructure", re.I)),
    ("license", re.compile(r"licen[sc]e|fpm|forecast|capacity|growth", re.I)),
    ("dbstats", re.compile(r"postgres|psql|\bvacuum|reindex|table bloat|\bbloat|database size|db size|dead tuple|autovacuum|largest tables?", re.I)),
    ("wincollect", re.compile(r"wincollect|win collect|agents?", re.I)),
    ("logsources", re.compile(r"log ?sources?|dsm|parsing|silent|protocol", re.I)),
    ("applications", re.compile(r"\bapps?\b|applications?|container|docker|restart", re.I)),
    ("performance", re.compile(r"perform|cpu|memory|disk|swap|latency|await|sar|load|storage|network|slow", re.I)),
    ("deployment", re.compile(r"deploy|\bha\b|high availability|failover|topology|host|console|event processor|managed host", re.I)),
    ("environment", re.compile(r"version|fix ?pack|environment|appliance|hardware|build|overview|summary|about", re.I)),
]


class AssessmentContext:
    """Lazy accessor over stored assessment datasets."""

    def __init__(self, load, findings: list[dict[str, Any]], assessment: dict[str, Any]) -> None:
        self._load, self.findings, self.assessment = load, findings, assessment
        self._cache: dict[str, Any] = {}

    def get(self, key: str) -> Any:
        if key not in self._cache:
            self._cache[key] = self._load(key)
        return self._cache[key]


def answer(question: str, ctx: AssessmentContext, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    q = question.strip()
    intent = next((name for name, rx in INTENTS if rx.search(q)), "general")
    fn = _HANDLERS.get(intent, _general)
    res = fn(q, ctx)
    res["intent"] = intent
    s = get_settings()
    if s.llm_base_url and s.llm_api_key:
        try:
            res["answer"] = _llm_rewrite(q, res["answer"], ctx, history or [])
            res["llm"] = True
        except Exception as e:   # noqa: BLE001
            log.warning("LLM augmentation failed: %s", e)
            res["llm"] = False
    return res


def _fmt_f(f: dict[str, Any], n: int = 1) -> str:
    return f"{n}. **[{f['severity'].upper()} / {f['priority']}] {f['title']}** - {f['observation'][:240]}"


def _sorted_findings(ctx: AssessmentContext) -> list[dict[str, Any]]:
    return sorted([f for f in ctx.findings if f.get("status") not in ("dismissed", "resolved")], key=lambda f: (SEV_ORDER.get(f["severity"], 5), f["priority"]))


def _why_score_low(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    sc = ctx.get("scores") or {}
    ov, cats = sc.get("overall") or {}, sc.get("categories") or {}
    if not ov:
        return {"answer": "Scores are not available yet for this assessment.", "references": []}
    from app.analysis import scoring
    weakest = sorted(scoring.assessed_categories(cats), key=lambda c: c["score"])
    unassessed = [c["label"] for c in cats.values() if not scoring.is_assessed(c)]
    lines = [f"The overall health score is **{ov['score']}/100 (grade {ov['grade']}, {ov['risk_level']} risk, maturity: {ov['maturity_level']})**.",
             "", "Category scores (lowest first):"]
    for c in weakest:
        f = c["findings"]
        lines.append(f"- **{c['label']}: {c['score']}** - {f['critical']} critical, {f['high']} high, {f['medium']} medium, {f['low']} low findings")
    if unassessed:
        lines.append(f"- Not assessed (insufficient data, excluded from the overall score): {', '.join(unassessed)}")
    crit = ov["severity_totals"]["critical"]
    if crit:
        lines.append(f"\nBecause {crit} critical finding(s) exist, the overall score is capped below 90 regardless of other categories.")
    fs = [f for f in _sorted_findings(ctx) if weakest and f["category"] == weakest[0]["key"]][:3]
    if fs:
        lines.append(f"\nMain drivers in **{weakest[0]['label']}**:")
        lines += [_fmt_f(f, i + 1) for i, f in enumerate(fs)]
    return {"answer": "\n".join(lines), "references": [f["id"] for f in fs if "id" in f]}


def _critical(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    fs = [f for f in _sorted_findings(ctx) if f["severity"] == "critical"]
    if not fs:
        high = [f for f in _sorted_findings(ctx) if f["severity"] == "high"][:5]
        msg = "No **critical** findings were identified in this assessment."
        if high:
            msg += " The most severe remaining findings are:\n" + "\n".join(_fmt_f(f, i + 1) for i, f in enumerate(high))
        return {"answer": msg, "references": [f["id"] for f in high if "id" in f]}
    lines = [f"There are **{len(fs)} critical finding(s)**:"] + [_fmt_f(f, i + 1) for i, f in enumerate(fs[:12])]
    lines.append("\nAsk _\"Explain finding 1\"_ or _\"What should the customer fix first?\"_ for remediation detail.")
    return {"answer": "\n".join(lines), "references": [f["id"] for f in fs if "id" in f]}


def _fix_first(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    top = ctx.get("top_recommendations") or []
    if not top:
        return {"answer": "No recommendations were generated for this assessment.", "references": []}
    lines = ["Recommended order of remediation:"]
    for t in top[:5]:
        lines.append(f"\n**{t['rank']}. {t['title']}** ({t['severity']}, {t['priority']}, {t['count']} finding(s))")
        lines.append(f"   _Why:_ {t['impact']}")
        lines += [f"   - {r}" for r in t["recommendation"][:3]]
    return {"answer": "\n".join(lines), "references": [t["code"] for t in top[:5]]}


def _usage_sentence(m: dict[str, Any]) -> str:
    """Usage wording that never invents a value: a measured figure, or the reason none can be given."""
    u = m.get("usage") or {}
    if u.get("status") != "validated":
        return (u.get("text") or "Usage Data Not Available") + (f" ({u['reason']})" if u.get("reason") else "") + "."
    peak = f", peak **{m['peak']:.2f}** ({m['peak_pct']:.2f}%)" if m.get("peak") is not None and m.get("peak_pct") is not None else ", peak Not Available In Bundle"
    basis = "of the allocated capacity"
    out = f"Current **{m['current']:.2f}** ({m['consumption_pct']:.2f}% {basis}){peak}. Risk: **{m['risk']}**."
    rc = m.get("reconciliation") or {}
    if rc.get("status") in ("unconfirmed", "conflict") and rc.get("note"):
        out += " Note: " + rc["note"]
    if m.get("risk") == "low":
        out += " No additional EPS entitlement is currently indicated by the available measurements."
    elif m.get("risk") in ("high", "critical"):
        out += " Review the pool capacity, the allocation and whether additional entitlement is needed; confirm the peaks are recurring before any purchase."
    return out


def _lic_host(q: str, lic: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """The host a licensing question is about: a host named in the question, else the Console (the default host).  Second value: named explicitly."""
    hs = (lic.get("hosts") or {}).get("hosts") or []
    if not hs:
        return None, False
    named = [h for h in hs if h.get("hostname") and len(str(h["hostname"])) > 1 and re.search(r"(?<![\w.-])" + re.escape(str(h["hostname"])) + r"(?![\w.-])", q, re.I)]
    if named:
        return named[0], True
    return next((h for h in hs if h["host_id"] == (lic.get("hosts") or {}).get("default")), hs[0]), False


def _host_lines(h: dict[str, Any], lic: dict[str, Any]) -> list[str]:
    """Licensing answer for ONE host from that host's own allocation and measurements - never another host's, never a deployment total."""
    a, hist = h["allocation"], h.get("eps_history") or {}
    out = [f"**{h['hostname']}** ({h['role_label']}) - licensing risk **{'not assessed' if h['risk'] == 'unknown' else h['risk']}** (this host only)."]
    if a.get("status") == "validated":
        out.append(f"- Allocated to this host: **{a['eps']:,.0f} EPS / {a['fpm']:,.0f} FPM** (licence pool).")
    else:
        out.append("- Allocated EPS / FPM: **Not Available** - no licence pool allocation exists for this host.")
    for key, name in (("eps", "EPS"), ("fpm", "FPM")):
        u = h["usage"][key]
        if u.get("peak") is not None and u.get("peak_pct") is not None:
            out.append(f"- {name}: current {u['current']:,.1f}, peak {u['peak']:,.1f} ({u['peak_pct']:.2f}% of this host's allocation).")
    if hist.get("available"):
        out.append(f"- EPS history of this host ({hist.get('period') or hist.get('span_text')}): latest {hist['current']:,.1f}"
                   + (f" at {str(hist['latest_at']).replace('T', ' ')[:16]}" if hist.get("latest_at") else "") + f", average {hist['average']:,.1f}, peak {hist['peak']:,.1f}"
                   + (f" ({hist['peak_pct']:.2f}% of its allocation)" if hist.get("peak_pct") is not None else "") + ".")
        if hist.get("peak_burst") is not None or hist.get("max_reported") is not None:
            out.append("- Short bursts are reported separately from the sustained peak: "
                       + "; ".join(x for x in ((f"burst inside one 60-second window {hist['peak_burst']:,.1f} EPS" if hist.get("peak_burst") is not None else ""),
                                               (f"Max Seen {hist['max_reported']:,.1f} EPS (monitor lifetime maximum, period not stated)" if hist.get("max_reported") is not None else "")) if x) + ".")
        if hist.get("coverage"):
            out.append(f"- Data coverage **{hist['coverage']}**: {hist.get('coverage_text')}")
            if hist["coverage"] != "high":
                out.append("- This window is not representative of a longer period, so no licence purchase is recommended from it alone.")
        if hist.get("exceedance_seconds"):
            out.append(f"- Time above the current allocation: {hist['exceedance_seconds']:,.0f} s in the sampled history (unconfirmed against the entitlement at the time).")
    else:
        out.append("- EPS history: **Not Available** for this host; no other host's measurements are used in its place.")
    if h["risk"] in ("low", "unknown"):
        out.append("- No licence change is indicated for this host by the available measurements." if h["risk"] == "low" else "- Not enough host-specific data to assess a licence need.")
    elif h["risk"] in ("high", "critical"):
        out.append("- Review this host's allocation in License Pool Management; confirm the peaks recur before any purchase.")
    return out


def _host_summary(lic: dict[str, Any]) -> list[str]:
    hs = lic.get("hosts") or {}
    d = hs.get("deployment") or {}
    lines = [f"\n{d.get('hosts', 0)} current host(s), {d.get('hosts_with_allocation', 0)} with a pool allocation; highest host risk **{d.get('worst_risk', 'unknown')}** (risk is per host, not averaged)."]
    top = sorted(hs.get("hosts") or [], key=lambda h: -(({"critical": 3, "high": 2, "medium": 1, "low": 0}).get(h["risk"], -1)))[:5]
    lines += [f"- {h['hostname']} ({h['role_label']}): {h['allocation']['eps'] if h['allocation']['eps'] is not None else 'N/A'} EPS / {h['allocation']['fpm'] if h['allocation']['fpm'] is not None else 'N/A'} FPM, risk {h['risk']}" for h in top]
    return lines


def _eps(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    lic, ls = ctx.get("a_licensing") or {}, ctx.get("a_logsources") or {}
    lines = []
    e = lic.get("eps") or {}
    host, _ = _lic_host(q, lic)
    if host:
        lines += _host_lines(host, lic)
    elif e.get("capacity"):
        head = f"EPS allocated: **{e['allocated']:.0f}**" + (f" (total entitlement {e['licensed']:.0f})" if e.get("licensed") is not None else "")
        lines.append(head + ". " + _usage_sentence(e))
    elif e.get("licensed"):
        lines.append(f"EPS allocation: **Not Available** (no licence pool allocation was found; total entitlement {e['licensed']:.0f}). Utilisation cannot be calculated.")
        if e.get("forecast"):
            lines.append("Forecast: " + ", ".join(f"{f['months']}m → {f['pct']:.0f}%" for f in e["forecast"] if f.get("pct") is not None) + ".")
    if ls.get("top_eps"):
        tot = ls["total_eps"] or 1
        lines.append(f"\nTotal log-source EPS is **{ls['total_eps']:.0f}**. Top contributors:")
        for s in ls["top_eps"][:6]:
            lines.append(f"- {s['name']} ({s['type']}, {s['protocol']}): {s['eps']:.1f} EPS ({100 * s['eps'] / tot:.0f}%)")
        lines.append("\nTo reduce EPS: filter/route noisy low-value events, enable coalescing, and review the highest contributors above.")
    return {"answer": "\n".join(lines) or "No EPS or licence data was found in this bundle.", "references": ["LIC_EPS_EXCEEDED"]}


def _explain_notification(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    nd = ctx.get("a_notifications") or {"items": []}
    items = nd["items"]
    m = re.search(r"#?\s*(\d+)", q)
    pick = None
    if m:
        pick = next((i for i in items if str(i["id"]) == m.group(1) or any(mm["id"] == m.group(1) for mm in i.get("members", []))), None)
    if pick is None:
        words = [w for w in re.findall(r"[a-z]{4,}", q.lower()) if w not in ("explain", "this", "notification", "what", "does", "mean", "about", "that")]
        scored = sorted(items, key=lambda i: -sum(w in (i.get("message", "") + i.get("title", "")).lower() for w in words))
        if scored and words and sum(w in (scored[0].get("message", "") + scored[0].get("title", "")).lower() for w in words):
            pick = scored[0]
    if pick is None and items:
        pick = items[0]
    if pick is None:
        return {"answer": "No notifications were found in this assessment.", "references": []}
    n = pick
    lines = [f"**Notification {n['id']} - {n['title']}** ({n['effective_severity'].upper()}, {n['priority']})",
             f"> {n['message'][:400]}"]
    if n.get("occurrence_count", 1) > 1:
        lines.append(f"\n_Raised **{n['occurrence_count']} times** for the same object ({n.get('affected_object') or 'n/a'}); first seen {n.get('first_seen') or '-'}, "
                     f"last seen {n.get('last_seen') or '-'}. Treated as one issue._")
    lines += ["", f"**What it means:** {n['technical_explanation']}", f"**Likely root cause:** {n['root_cause']}",
             f"**Impact:** {n['impact']}", f"**Business impact:** {n['business_impact']}", "", "**Recommended actions:**"]
    lines += [f"- {r}" for r in n["recommendation"]]
    lines.append(f"\n**IBM best practice:** {n['best_practice']}")
    return {"answer": "\n".join(lines), "references": [n["id"]]}


def _license(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    lic = ctx.get("a_licensing") or {}
    if not lic.get("has_data"):
        disc = lic.get("discovery") or {}
        return {"answer": f"No licensing data was found in the bundle after scanning {disc.get('files_scanned', 0)} file(s) with every extraction method.", "references": []}
    host, named = _lic_host(q, lic)
    if host:
        lines = _host_lines(host, lic)
        lines += _host_summary(lic) if not named else []
        if host.get("license_status"):
            lines.append(f"- Licence status of this host: **{host['license_status']}**.")
        return {"answer": "\n".join(lines), "references": []}
    lines = [f"Overall licence utilisation risk: **{lic['utilisation_risk']}**."]
    for m in (lic.get("eps"), lic.get("fpm")):
        if m and m.get("capacity"):
            lines.append(f"- **{m['name']}**: " + (f"allocated {m['allocated']:.0f}" + (f", total entitlement {m['licensed']:.0f}" if m.get("licensed") is not None else "")) + f". {_usage_sentence(m)}"
                         + (f", trend {m['trend']['direction']} ({m['trend']['growth_pct_per_month']}%/month)" if m.get("trend") else ""))
    if lic.get("license_status"):
        lines.append(f"- Licence status: **{lic['license_status']}**.")
    if lic.get("perpetual"):
        lines.append("- Expiration: **Perpetual**.")
    elif lic.get("expiry_days") is not None:
        lines.append(f"- Licence expiry in **{lic['expiry_days']} days**.")
    af = lic.get("app_framework") or {}
    if af.get("licensed") is not None:
        lines.append(f"- App Framework: **{af['licensed']}** licensed app host(s), {af.get('installed_apps') or 0} installed app(s).")
    return {"answer": "\n".join(lines), "references": []}


def _hosts(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    h = ctx.get("a_hosts") or {}
    hosts = h.get("hosts") or []
    if not hosts:
        return {"answer": "No managed host could be identified in this bundle.", "references": []}
    sm = h["summary"]
    named = [x for x in hosts if re.search(r"(?<![\w.-])" + re.escape(str(x["hostname"])) + r"(?![\w.-])", q, re.I) and len(str(x["hostname"])) > 1]
    if named:
        lines = []
        for x in named:
            lines.append(f"**{x['hostname']}** ({x['role_name']}, {x['ip'] or 'no IP'}): health score **{x['score'] if x['score'] is not None else 'n/a'}/100**, status **{x['status']}**."
                         + (" No logs or performance data were collected from this host." if x["bundle"] == "not_collected" else ""))
            lines += [f"- {k.replace('_', ' ').title()}: {d['score'] if d['score'] is not None else 'not measured'} - {d['summary']}" for k, d in x["dimensions"].items()]
            lines += [f"- _Critical:_ {c['title']} - {c['detail']}" for c in x["critical_findings"]]
            lines += [f"- _Correlation:_ {c['conclusion']} ({c['evidence']})" for c in x["correlations"]]
            lines += [f"- _Recommendation:_ {r['recommendation']} Reason: {r['reason']}" for r in x["recommendations"][:4]]
        return {"answer": "\n".join(lines), "references": []}
    lines = [f"**{sm['total']}** managed host(s): {sm['healthy']} healthy, {sm['warning']} warning, {sm['critical']} critical, {sm['unknown']} not assessed."]
    for x in sm.get("top_problematic", []):
        lines.append(f"- **{x['hostname']}** ({x['role']}) score {x['score']}/100, {x['critical_findings']} critical finding(s): " + "; ".join(x["reasons"]))
    for c in h.get("correlations", [])[:4]:
        lines.append(f"- _Correlation ({c['host']}):_ {c['conclusion']} ({c['evidence']})")
    lines += [f"- {n}" for n in h.get("notes", [])[:2]]
    return {"answer": "\n".join(lines), "references": []}


def _sizing(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    z = ctx.get("a_sizing") or {}
    if not z.get("available"):
        return {"answer": "Infrastructure sizing could not be validated: the QRadar version or the host hardware inventory was not found in the bundle.", "references": []}
    sm, v = z["summary"], z["version"]
    lines = [f"Hosts were compared with IBM QRadar **{v['ibm_table']}** sizing guidance (detected {v['detected']}). Infrastructure health: **{sm['health_score']}/100**. "
             f"CPU compliance {sm['cpu_pct']:.0f}%, memory {sm['ram_pct']:.0f}%" + (f", storage {sm['storage_pct']:.0f}%." if sm.get("storage_pct") is not None else ".")]
    for h in z["hosts"]:
        lines.append(f"- {h['status_icon']} **{h['hostname']}** ({h['role_name']}): CPU {h['cpu']['actual']} vs IBM {h['cpu']['rec']} (min {h['cpu']['min']}), "
                     f"RAM {h['ram']['actual']} GB vs IBM {h['ram']['rec']} GB (min {h['ram']['min']}) - **{h['status_label']}**")
    for c in z.get("correlations", []):
        lines.append(f"- _Correlation ({c['host']}):_ {c['text']} {c['evidence']}")
    if not z.get("correlations") and sm["below_recommendation"] + sm["below_minimum"]:
        lines.append("- No measured CPU or memory pressure is linked to these shortfalls in the bundle; the allocation is below guidance but utilisation does not currently show a constraint.")
    return {"answer": "\n".join(lines), "references": []}


def _wincollect(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    w = ctx.get("a_wincollect") or {}
    if not w.get("total"):
        n = w.get("wincollect_log_sources") or 0
        if n:
            return {"answer": f"**{n}** WinCollect-related log source(s) were identified, but the bundle has no registered-agent inventory with runtime status, so WinCollect agent health is **Partially Assessed** (score N/A).", "references": []}
        return {"answer": "WinCollect is **Not Assessed**: no WinCollect log sources or agent information were found in this bundle.", "references": []}
    lines = [f"**{w['total']}** agents: {w['connected']} connected, {w['disconnected']} disconnected/silent, {w['error']} in error ({w['wincollect_log_sources']} WinCollect log sources)."]
    if w["versions"]:
        lines.append("Versions: " + ", ".join(f"{v['version']} ({v['count']})" for v in w["versions"][:6]))
    lines.append("\nRecommendations: " + " ".join(kb.BY_CODE["WINCOLLECT_COMM"].recommendation[:2]))
    return {"answer": "\n".join(lines), "references": ["WINCOLLECT_COMM"]}


def _logsources(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    l = ctx.get("a_logsources") or {}
    if not l.get("total"):
        return {"answer": "No log source data was found in this bundle.", "references": []}
    hs = (l.get("health_score") or {}).get("score")
    lines = [f"**{l['total']}** log sources: {l['healthy']} healthy, {l['warning']} warning, {l['critical']} critical ({l['disabled']} disabled, "
             f"{l['silent_count']} not reporting); log source health **{hs if hs is not None else 'n/a'}/100**; total {l['total_eps']:.0f} EPS."]
    terms = [w for w in re.findall(r"[a-z0-9_.@-]{3,}", q.lower()) if w not in _LS_STOP]
    if terms and l.get("sources"):
        from app.analysis.logsources import search_sources
        hits = search_sources(l["sources"], " ".join(terms))
        if hits:
            lines.append(f"\n{len(hits)} log source(s) match **{' '.join(terms)}**:")
            lines += [f"- {h['name']} - {h['protocol']} ({h['status']}, {h['severity']})" + (f": {h['issue']}" if h.get("issue") else "") for h in hits[:10]]
    if l.get("groups"):
        lines.append("\nRecommendations from the findings:")
        lines += [f"- {g['recommendation']}" for g in l["groups"][:6]]
    elif l["problematic"]:
        lines.append("\nProblematic sources:")
        lines += [f"- {p['name']} ({p['type']}): {'; '.join(p['reasons'])}" for p in l["problematic"][:8]]
    return {"answer": "\n".join(lines), "references": ["DSM_ERRORS"]}


_LS_STOP = {"log", "logs", "source", "sources", "what", "which", "show", "list", "the", "are", "how", "many", "have", "does", "about", "protocol", "protocols",
            "with", "for", "all", "any", "from", "that", "this", "dsm", "parsing", "silent"}


def _applications(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    a = ctx.get("a_applications") or {}
    reco = ctx.get("a_app_reco") or {}
    if not a.get("total") and not reco.get("available"):
        return {"answer": "No application or content extension data was found in this bundle.", "references": []}
    lines = []
    if a.get("total"):
        lines.append(f"**{a['total']}** installed application(s): {a.get('running', 0)} running, {a.get('stopped', 0)} stopped, {a.get('degraded', 0)} degraded, {a.get('error', 0)} error.")
        m = a.get("memory") or {}
        if m.get("total_mb") is not None:
            lines.append(f"Total allocated memory **{m['total_mb']:,} MB**" + (f"; largest **{m['largest']['name']}** ({m['largest']['memory_mb']:,} MB)." if m.get("largest") else "."))
        for i in a.get("items", [])[:8]:
            mem = f"{i['memory_mb']:,} MB" if i.get("memory_mb") is not None else "memory not reported"
            lines.append(f"- **{i['name']}** (ID {i.get('app_id') or '?'}) v{i.get('version') or 'not reported'} on {i.get('host') or 'host not reported'}: {i['status']}, {mem}"
                         + (f" - {i['observation']}" if i.get("issues") else ""))
    if reco.get("available") and reco.get("items"):
        rec_items = [i for i in reco["items"] if i.get("status") in ("Recommended", "Installed - Needs Attention", "Compatibility Review Required")]
        if rec_items:
            lines.append("\n**IBM Application Exchange Recommendations:**")
            for ri in rec_items[:6]:
                action = (ri.get("recommendation") or [""])[0]
                link = f" [View on IBM Application Exchange]({ri['app_exchange_url']})" if ri.get("app_exchange_url") and ri.get("verification_status") == "VERIFIED" else ""
                lines.append(f"- **{ri['name']}** ({ri['type']}) - Priority: {ri['priority']} - {action}{link}")
    return {"answer": "\n".join(lines), "references": []}


def _dbstats(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    d = ctx.get("a_dbstats") or {}
    if not d.get("available"):
        return {"answer": "No PostgreSQL statistics (q_db_size, q_table_size, q_table_bloat) were found in this bundle.", "references": []}
    s = d["summary"]
    lines = list(d["executive_summary"])
    for t in d["top_tables"][:5]:
        lines.append(f"- **{t['qualified']}**: {t['size_text']} ({t['pct_of_db']:.1f}% of the database)")
    if d["actions"]:
        lines.append("Suggested statements (not executed, review before running):")
        lines += [f"- `{a['statement']}` - {a['reason']}" for a in d["actions"][:5]]
    return {"answer": "\n".join(lines), "references": []}


def _performance(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    hosts = ctx.get("a_performance_hosts") or {}
    measured = [n for n, h in hosts.items() if (h.get("verdict") or {}).get("state") not in (None, "unavailable")]
    if not measured:
        return {"answer": "Performance assessment unavailable. Required source data not found.", "references": []}
    p = [x for x in (ctx.get("a_performance_assessments") or []) if x["severity"] not in ("ok", "info")]
    if not p:
        partial = [n for n in measured if hosts[n]["verdict"]["state"] == "partial"]
        if partial:
            return {"answer": f"No performance risks were found in the data that exists, but health cannot be confirmed for {', '.join(partial)}: "
                              "CPU or memory samples are missing.", "references": []}
        return {"answer": "No performance risks were identified in the measured system data.", "references": []}
    p.sort(key=lambda x: (SEV_ORDER.get(x["severity"], 5)))
    lines = [f"**{len(p)} performance finding(s)**:"]
    for x in p[:8]:
        lines.append(f"- **[{x['severity'].upper()}] {x['label']} ({x['host']})**: {x['finding']} _Cause:_ {x['root_cause']}")
    for c in (ctx.get("a_sizing") or {}).get("correlations", []):
        lines.append(f"- **Sizing correlation ({c['host']})**: {c['text']} {c['evidence']}")
    return {"answer": "\n".join(lines), "references": []}


def _deployment(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    from app.analysis.ha_summary import refresh_ha_check
    topo = ctx.get("a_topology") or {}
    checks = refresh_ha_check(ctx.get("a_deployment_checks"), topo)
    lines = [f"Deployment: **{len(topo.get('nodes', []))}** host(s) - " + ", ".join(f"{k}: {v}" for k, v in (topo.get("role_counts") or {}).items())]
    from app.reports import deploy_lic
    lines.append("Topology: " + deploy_lic.hierarchy_text(topo).replace("Deployment hierarchy", "hierarchy", 1))
    for d in (topo.get("hierarchy") or {}).get("diagnostics", []):
        if re.search(re.escape(str(d.get("hostname") or "\0")), q, re.I) and d.get("hostname"):
            lines.append(f"- **{d['hostname']}** ({d['role']}): parent {d['parent'] or ('none - root' if d['state'] == 'root' else 'not found (unlinked)')}; children "
                         f"{', '.join(c for c in d['children'] if c) or 'none'}; evidence: {d['source']} ({d['confidence']}%)")
    ha = topo.get("ha") or {}
    lines.append("HA: " + (f"{len(ha['pairs'])} pair(s) configured" if ha.get("pairs") else "**not configured**"))
    for u in topo.get("unknown") or []:
        lines.append(f"- Unclassified host **{u['hostname']}**: {u['reason']}")
    for c in checks:
        if c["status"] != "PASS":
            lines.append(f"- **{c['status']}** - {c['name']}: {c['detail']}")
    return {"answer": "\n".join(lines), "references": []}


def _environment(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    e = ctx.get("a_environment") or {}
    s = ctx.get("executive_summary") or {}
    lines = [f"QRadar **{e.get('version') or 'Unable To Validate'}**, {e.get('deployment_type') or 'deployment type Unable To Validate'}, "
             f"{e.get('detected_hosts') if e.get('detected_hosts') is not None else 'host count Unable To Validate'} host(s) "
             f"(Console count {e.get('console_count') if e.get('console_count') is not None else 'Unable To Validate'}). "
             f"Fix pack: {e.get('fix_pack') or 'Unable To Validate'}; build: {e.get('build') or 'Unable To Validate'}; "
             f"install type: {e.get('install_type') or 'Unable To Validate'}; platform: {e.get('platform') or 'Unable To Validate'}; "
             f"hypervisor: {e.get('hypervisor') or 'Unable to Determine'} (installation type, platform and hypervisor are separate facts)."]
    lines += s.get("paragraphs", [])
    return {"answer": "\n\n".join(lines), "references": []}


def _general(q: str, ctx: AssessmentContext) -> dict[str, Any]:
    # keyword search across findings as a fallback
    words = [w for w in re.findall(r"[a-z]{4,}", q.lower())]
    scored = sorted(ctx.findings, key=lambda f: -sum(w in (f["title"] + f["observation"]).lower() for w in words))
    hits = [f for f in scored if words and sum(w in (f["title"] + f["observation"]).lower() for w in words)][:5]
    if hits:
        return {"answer": "Related findings:\n" + "\n".join(_fmt_f(f, i + 1) for i, f in enumerate(hits)), "references": [f["id"] for f in hits if "id" in f]}
    sc = (ctx.get("scores") or {}).get("overall") or {}
    return {"answer": ("I answer questions about this uploaded assessment. Try: _Why is the health score low?_, _Show critical findings_, _Why is EPS high?_, "
                       "_What should the customer fix first?_, or _Explain notification 12_." + (f"\n\nCurrent overall score: **{sc.get('score')}/100**." if sc else "")), "references": []}


_HANDLERS = {"why_score_low": _why_score_low, "critical": _critical, "fix_first": _fix_first, "eps_high": _eps, "explain_notification": _explain_notification,
             "hosts": _hosts, "sizing": _sizing, "license": _license, "wincollect": _wincollect, "logsources": _logsources, "applications": _applications, "dbstats": _dbstats, "performance": _performance,
             "deployment": _deployment, "environment": _environment}


def _llm_rewrite(question: str, grounded: str, ctx: AssessmentContext, history: list[dict[str, str]]) -> str:
    s = get_settings()
    sc = (ctx.get("scores") or {}).get("overall")
    facts = {"overall": sc, "top_findings": [{k: f[k] for k in ("severity", "priority", "title", "observation")} for f in _sorted_findings(ctx)[:15]]}
    msgs = [{"role": "system", "content": "You are an IBM QRadar health-check expert. Answer ONLY from the supplied assessment facts. If the facts do not contain the answer, say so. Be concise and actionable; use markdown."},
            {"role": "system", "content": "ASSESSMENT FACTS:\n" + json.dumps(facts)[:12000]}]
    msgs += history[-6:]
    msgs.append({"role": "user", "content": f"Question: {question}\n\nDraft grounded answer:\n{grounded}\n\nImprove clarity without adding unsupported claims."})
    r = httpx.post(s.llm_base_url.rstrip("/") + "/chat/completions", headers={"Authorization": f"Bearer {s.llm_api_key}"},
                   json={"model": s.llm_model, "messages": msgs, "temperature": 0.2}, timeout=45)
    r.raise_for_status()
    return _keep_official_names(r.json()["choices"][0]["message"]["content"], grounded, ctx)


def _keep_official_names(rewritten: str, grounded: str, ctx: AssessmentContext) -> str:
    """The LLM may explain, never rename: every verified product name present in the grounded draft must survive the rewrite verbatim, otherwise the
    grounded (catalog-derived) text is used instead."""
    names = {i["name"] for i in (ctx.get("a_app_reco") or {}).get("items", []) if i.get("verification_status") == "VERIFIED" and i["name"] in grounded}
    return rewritten if all(n in rewritten for n in names) else grounded
