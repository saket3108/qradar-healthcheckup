"""Shared model for the "Application & Content Recommendations" section of the PDF, DOCX and PPTX reports.

All three formats read the same stored ``a_app_reco`` analysis, so they print the same statuses, priorities and wording as the Applications page.
The report never dumps the whole catalog: a concise table plus detailed entries for items that need attention, high-priority missing items and
high-value content.
"""
from __future__ import annotations

from typing import Any

PDF_TITLE = "QRadar Application Optimization Recommendations"
PPTX_TITLE = "Application & Content Optimization Opportunities"
DOCX_TITLE = "Application and Content Assessment"
SECTION = "Application & Content Recommendations"
HEADER = ["Application", "Current Status", "Recommendation", "Priority", "Business Benefit"]
DOCX_SUBSECTIONS = ["Current Application Landscape", "Operational Findings", "Recommended Applications", "Recommended Content Extensions", "Implementation Considerations", "Business Value"]
ACTIVE = ("Installed - Needs Attention", "Recommended", "Compatibility Review Required", "Optional")


def of(model: dict[str, Any]) -> dict[str, Any]:
    return model.get("app_reco") or {}


def has_data(r: dict[str, Any] | None) -> bool:
    return bool(r and r.get("available") and r.get("items"))


def _short(s: str, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "\u2026"


def label(i: dict[str, Any]) -> str:
    """Official name plus classification, e.g. ``IBM QRadar Security Threat Monitoring Content Extension (Content Extension)``; unverified items say so."""
    t = i.get("type") or ""
    return f"{i['name']} ({t})" if t and t.lower() not in i["name"].lower() else i["name"]


def table_rows(r: dict[str, Any], limit: int | None = None) -> list[list[str]]:
    """Concise table: only items with something to do, plus a count of the items already installed."""
    out = []
    for i in r["items"]:
        if i["status"] not in ACTIVE:
            continue
        out.append([label(i), i["status"], _short((i["recommendation"] or [""])[0], 230), i["priority"], _short(i["business_benefit"], 100)])
    return out[:limit] if limit else out


def installed_line(r: dict[str, Any]) -> str:
    names = [label(i) for i in r["items"] if i["status"] == "Already Installed"]
    return ("Already installed (no action needed): " + ", ".join(names) + ".") if names else ""


def not_applicable_line(r: dict[str, Any]) -> str:
    names = [label(i) for i in r["items"] if i["status"] == "Not Applicable"]
    return ("Not applicable based on available evidence: " + ", ".join(names) + ".") if names else ""


def summary_cards(r: dict[str, Any]) -> list[list[str]]:
    s = r["summary"]
    return [["Already Installed", "Installed - Needs Attention", "Recommended", "Optional", "Compatibility Review Required"],
            [s["already_installed"], s["needs_attention"], s["recommended"], s["optional"], s["compatibility_review"]]]


def detail_items(r: dict[str, Any]) -> list[dict[str, Any]]:
    """Errored apps, high-priority missing apps and high-value content get a full entry."""
    d = [i for i in r["items"] if i["status"] == "Installed - Needs Attention"]
    d += [i for i in r["items"] if i["status"] in ("Recommended", "Compatibility Review Required") and i["priority"] in ("High", "Medium") and i not in d]
    return d


def finding_lines(i: dict[str, Any]) -> list[tuple[str, str]]:
    """Observation / Current Status / Why It Matters / Prerequisites / Recommendation / Priority / Evidence / IBM Reference."""
    link = i.get("app_exchange_url") if i.get("verification_status") == "VERIFIED" else None
    return [("Official Name", i["name"] if i.get("verification_status") == "VERIFIED" else f"{i['name']} (unverified capability suggestion, no official catalog listing)"),
            ("Publisher", i["publisher"] if i.get("verification_status") == "VERIFIED" else "Not Verified"), ("Type", i["type"]), ("Observation", i["observation"]), ("Current Status", i["current_status"]), ("Why It Matters", i["why"]),
            ("Prerequisites", "; ".join(i.get("prerequisites") or []) or "None identified"), ("Recommendation", " ".join(i["recommendation"][:2])),
            ("Priority", i["priority"] if i["priority"] != "-" else "Not applicable"), ("Evidence", "; ".join(_short(e, 200) for e in i["evidence"][:4])),
            ("IBM Reference", i["ibm_reference"]), ("Catalog Link", link or "No verified catalog link")]


def privacy_line(r: dict[str, Any]) -> str:
    return r.get("privacy") or ""


def inventory_line(r: dict[str, Any]) -> str:
    inv = r.get("content_inventory") or {}
    if not inv.get("available"):
        return inv.get("status") or "Content Extension Installation Status: Unable to Verify"
    return f"{inv['installed_count']} content extension package(s) installed and {inv['removed_count']} previously removed (Extensions Management inventory)."


def plan_rows(r: dict[str, Any]) -> list[list[str]]:
    out = []
    for p in r.get("plan", []):
        label = "Operational fixes" if p["phase"] == 0 else f"Phase {p['phase']}: {p['name']}"
        todo = ", ".join(f"{x['name']} ({x['action']})" for x in p["items"]) or "Nothing to install"
        out.append([label, todo, p.get("note") or ""])
    return out


def business_value(r: dict[str, Any]) -> list[str]:
    out = []
    for i in r["items"]:
        if i["status"] in ("Recommended", "Installed - Needs Attention"):
            out.append(f"{label(i)}: {i['business_benefit']}")
    return out


def implementation_notes(r: dict[str, Any]) -> list[str]:
    out = ["Complete operational fixes before adding new applications: a failing app consumes application-pool memory and hides the real capacity headroom."]
    for p in r.get("plan", []):
        if p["phase"] and p["items"]:
            out.append(f"Phase {p['phase']} ({p['name']}): " + ", ".join(f"{x['name']} - {x['action'].lower()}" for x in p["items"]) + (f". {p['note']}" if p.get("note") else "."))
    out.append("Each new application needs free application-pool memory; confirm headroom on the App Host before installing.")
    out.append("Documentation references are public product names and versions only; no customer data was sent to an external service.")
    return out


def pptx_payload(r: dict[str, Any]) -> dict[str, Any]:
    s = r["summary"]
    groups = {k: [label(i) for i in r["items"] if i["status"] == st] for k, st in (("installed", "Already Installed"), ("attention", "Installed - Needs Attention"), ("recommended", "Recommended"), ("optional", "Optional"))}
    groups["review"] = [label(i) for i in r["items"] if i["status"] == "Compatibility Review Required"]
    detail = [{"name": label(i), "link": i.get("app_exchange_url") if i.get("verification_status") == "VERIFIED" else None, "status": i["status"], "priority": i["priority"], "observation": _short(i["observation"], 230), "recommendation": _short(" ".join(i["recommendation"][:2]), 330),
               "why": _short(i["why"], 200)} for i in detail_items(r)]
    return {"has_data": True, "summary": s, "groups": groups, "rows": table_rows(r), "detail": detail, "inventory": inventory_line(r), "plan": plan_rows(r),
            "title": PPTX_TITLE, "installed_line": installed_line(r), "na_line": not_applicable_line(r)}
