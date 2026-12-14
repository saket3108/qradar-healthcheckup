"""Customer-facing row builders for the Infrastructure Assessment section (shared by PDF / DOCX / PPTX)."""
from __future__ import annotations

from typing import Any

from app.analysis.sizing import STATUS_LABEL, _fmt

# status label (lower case) -> hex colour; used by every export to colour the Status columns
STATUS_HEX = {"compliant": "24A148", "below recommendation": "B88400", "below ibm minimum": "DA1E28", "not determined": "6F7782"}


def _ibm(row: dict[str, Any], unit: str = "") -> str:
    return f"{_fmt(row['rec'])}{unit} (min {_fmt(row['min'])}{unit})"


def _act(row: dict[str, Any], unit: str = "") -> str:
    return "n/a" if row.get("actual") is None else f"{_fmt(row['actual'])}{unit}"


def has_data(s: dict[str, Any] | None) -> bool:
    return bool(s and s.get("available") and s.get("hosts"))


def platform_line(s: dict[str, Any]) -> str:
    """One sentence on where the hosts run, from each host's own record (never one value copied to every host)."""
    hs = s.get("hosts") or []
    known = [h for h in hs if h.get("platform") not in (None, "Unable to Determine")]
    plats = sorted({h["platform"] for h in known})
    hyps = sorted({h["hypervisor"] for h in hs if h.get("hypervisor") not in (None, "Unable to Determine", "Not Applicable")})
    if not plats:
        return "The platform (virtual or physical) and the hypervisor could not be determined from the collected files."
    scope = f" ({len(known)} of {len(hs)} hosts determined)" if len(known) < len(hs) else ""
    return f"Platform: {' and '.join(plats)}{scope}. Hypervisor: " + (", ".join(hyps) if hyps else "not named in the collected evidence") + (" (assessed per host)." if len(hs) > 1 else ".")


def hardware_line(s: dict[str, Any]) -> str:
    """Per-host CPU virtualization technology and hardware class (kept apart from Platform / Hypervisor)."""
    parts = [f"{h['hostname']}: {h.get('virtualization_technology') or 'Not Available in Bundle'}, {h.get('hardware_class') or 'Not Available in Bundle'}" for h in s.get("hosts") or []]
    return "; ".join(parts[:6]) + (f"; +{len(parts) - 6} more" if len(parts) > 6 else "")


PLATFORM_HEADER = ["Host", "Role", "Platform", "Hypervisor", "Virtualization", "Hardware Type", "Allocated CPU", "Allocated RAM"]


def platform_rows(s: dict[str, Any]) -> list[list[str]]:
    """Installed resources next to the host's virtualization platform; the IBM requirement comparison stays in the compliance matrix."""
    rows = []
    for h in s.get("hosts") or []:
        a = h.get("actual") or {}
        unit = {True: "vCPU", False: "cores"}.get(h.get("virtual"), "CPU")
        rows.append([str(h["hostname"]), h["role_name"], h.get("platform") or "Unable to Determine", h.get("hypervisor") or "Unable to Determine",
                     h.get("virtualization_technology") or "Not Available in Bundle", h.get("hardware_class") or "Not Available in Bundle",
                     f"{_fmt(a['cpu'])} {unit}" if a.get("cpu") is not None else "n/a", f"{_fmt(a['ram_gb'])} GB" if a.get("ram_gb") is not None else "n/a"])
    return rows


def intro_text(s: dict[str, Any]) -> str:
    v = s.get("version") or {}
    sm = s.get("summary") or {}
    return (f"Each of the {sm.get('hosts_total', 0)} managed host(s) was compared with IBM QRadar {v.get('ibm_table') or 'n/a'} sizing guidance "
            f"(detected version {v.get('detected') or 'unknown'}). {platform_line(s)} Source: {s.get('source')}.")


def summary_rows(s: dict[str, Any]) -> list[list[str]]:
    sm = s["summary"]

    def p(v):
        return "n/a" if v is None else f"{v:.0f}%"
    return [["Infrastructure health score", "n/a" if sm.get("health_score") is None else f"{sm['health_score']}/100 (grade {sm['grade']})"],
            ["Hosts compliant / below recommendation / below IBM minimum", f"{sm['compliant']} / {sm['below_recommendation']} / {sm['below_minimum']}"],
            ["CPU compliance (meets IBM recommendation)", f"{p(sm['cpu_pct'])} (meets minimum: {p(sm['cpu_min_pct'])})"],
            ["Memory compliance (meets IBM recommendation)", f"{p(sm['ram_pct'])} (meets minimum: {p(sm['ram_min_pct'])})"],
            ["Storage compliance (meets IBM guidance)", f"{p(sm['storage_pct'])}"],
            ["Performance correlations", str(sm["correlations"])]]


MATRIX_HEADER = ["Host", "Role", "CPU", "IBM CPU", "RAM (GB)", "IBM RAM", "Storage", "Status"]


def matrix_rows(s: dict[str, Any]) -> list[list[str]]:
    rows = []
    for h in s["hosts"]:
        st = h["storage"]
        stor = "n/a" if st["status"] == "unknown" else (f"{_fmt(st['actual'])} GB" if st.get("actual") is not None else "") + \
            (f" ({h['store']['use_pct']:.0f}% /store used)" if h.get("store") and h["store"].get("use_pct") is not None else "")
        rows.append([str(h["hostname"]), h["role_name"], _act(h["cpu"]), _ibm(h["cpu"]), _act(h["ram"]), _ibm(h["ram"], " GB"),
                     stor.strip() or STATUS_LABEL[st["status"]], h["status_label"]])
    return rows


def non_compliant(s: dict[str, Any]) -> list[dict[str, Any]]:
    return [h for h in s["hosts"] if h["status"] in ("below_recommendation", "below_minimum")]


def non_compliant_rows(s: dict[str, Any]) -> list[list[str]]:
    rows = []
    for h in non_compliant(s):
        gaps = [f"{label}: {STATUS_LABEL[h[m]['status']]}" for m, label in (("cpu", "CPU"), ("ram", "RAM"), ("storage", "Storage")) if h[m]["status"] in ("below_recommendation", "below_minimum")]
        rows.append([str(h["hostname"]), h["role_name"], "; ".join(gaps), h["tier"]["label"], h["status_label"]])
    return rows


def finding_blocks(s: dict[str, Any]) -> list[dict[str, Any]]:
    """One block per host/metric shortfall: Observation / Impact / Recommendation (+ correlation)."""
    out = []
    for h in non_compliant(s):
        for f in h["findings"]:
            out.append({"host": str(h["hostname"]), "metric": {"cpu": "CPU", "ram": "Memory", "storage": "Storage"}[f["metric"]], "severity": f["severity"],
                        "observation": f["observation"], "impact": f["impact"], "recommendation": f["recommendation"],
                        "correlation": (f"{f['correlation']} {f['evidence']}" if f.get("correlation") else None)})
    return out


def notes(s: dict[str, Any]) -> list[str]:
    return list(s.get("notes") or []) + list(s.get("assumptions") or [])


def _clip(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(",;:(") + "..."


def pptx_payload(s: dict[str, Any]) -> dict[str, Any]:
    sm = s["summary"]
    blocks = finding_blocks(s)
    return {"has_data": True, "intro": intro_text(s), "summary": summary_rows(s), "matrix": matrix_rows(s)[:9], "platform_line": platform_line(s), "hardware_line": hardware_line(s), "non_compliant": non_compliant_rows(s)[:6],
            "findings": [[b["host"], b["metric"], b["severity"], _clip(b["observation"], 150), _clip(b["impact"], 110), _clip(b["recommendation"][0] if b["recommendation"] else "", 150)] for b in blocks[:5]],
            "correlations": [f"{c['host']}: {c['text']} {c['evidence']}" for c in s.get("correlations", [])[:3]],
            "score": sm.get("health_score"), "notes": notes(s)[:3]}
