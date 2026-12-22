"""Deployment Architecture page shared by the Executive and the Detailed PDF.

Portrait body page, same margins / header / footer as every other page: environment summary on top, the diagram centred (aspect ratio kept) in the
middle, key observations and recommendations at the bottom.  Only relationships present in the deployment data are drawn; parser details never
reach the page.  Estates above ``CLUSTER_OVER`` hosts are drawn as role clusters and followed by a per-role detail table.
"""
from __future__ import annotations

import io
from typing import Any

from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, Image, KeepTogether, NextPageTemplate, PageBreak, Paragraph, Spacer

from app.reports import arch_diagram, deploy_lic, topo_diagram
from app.reports.pdf_design import INNER_W, esc, kpi_row, tbl

CLUSTER_OVER = 25
SMALL_MAX = 5
INTERNAL = ("Removed managed host record",)


def _target(n_hosts: int) -> str:
    return "pdf_portrait_small" if n_hosts <= SMALL_MAX else "pdf_portrait"


def diagram(topo: dict[str, Any]) -> Image:
    n = len(topo.get("nodes") or [])
    tg = _target(n)
    box = arch_diagram.TARGETS[tg][1]
    img = arch_diagram.fit_image(arch_diagram.architecture_png(topo, tg), box[0], box[1], Image)
    img.hAlign = "CENTER"
    return img


def observations(model: dict[str, Any], detailed: bool) -> list[str]:
    obs = deploy_lic.deployment_observations(model["topology"], model["deployment_checks"])
    return obs if detailed else [o for o in obs if not o.startswith(INTERNAL)]


def recommendations(model: dict[str, Any]) -> list[str]:
    topo = model["topology"]
    recs = list(deploy_lic.deployment_recommendations(topo, model["deployment_checks"]))
    ha = dict(deploy_lic.ha_assessment_rows(topo))
    if ha.get("Status") == "Not Configured" and ha.get("Recommendation") and ha["Recommendation"] not in recs:
        recs = [r for r in recs if not r.startswith("No deployment-related issues")] + [ha["Recommendation"]]
    return recs


def role_detail_rows(topo: dict[str, Any]) -> list[list[str]]:
    hdr, rows = deploy_lic.host_table(topo)
    want = [c for c in ("Hostname", "IP Address", "Role", "Version", "HA Status", "Health Status") if c in hdr]
    idx = [hdr.index(c) for c in want]
    return [want] + [[r[i] for i in idx] for r in sorted(rows, key=lambda r: (r[hdr.index("Role")] if "Role" in hdr else "", r[0]))]


def page(model: dict[str, Any], st: dict, *, detailed: bool = False, title: str = "Deployment Architecture", findings: bool = True) -> list[Any]:
    """Flowables of the whole deployment page (and the cluster detail pages for large estates).  The caller starts it on a fresh page.
    ``findings=False`` leaves out Key Observations / Recommendations so the caller can place them after the Technical Topology (see ``findings_block``)."""
    topo = model["topology"]
    if not topo.get("role_counts") and topo.get("nodes"):             # counts come from the parsed nodes when the topology carries no precomputed role counts
        topo = {**topo, "role_counts": arch_diagram.summary_counts(topo)}
    summ = deploy_lic.deployment_summary_rows(topo)
    story: list[Any] = [Paragraph(title, st["H1"]), Paragraph("Environment Summary", st["H2"]), kpi_row([(k, v, None) for k, v in summ], st), Spacer(1, 6)]
    if not (topo.get("nodes") or []):
        story.append(Paragraph("No deployment information was found in the collected data.", st["B"]))
        return story
    story += [Paragraph("Architecture diagram", st["H2"]), diagram(topo), Spacer(1, 4)]
    story.append(Paragraph("Arrows run from parent to child as declared in the deployment configuration; a number on an arrow aggregates host-level relationships. "
                           "No relationship is inferred.", st["Small"]))
    ha = dict(deploy_lic.ha_assessment_rows(topo))
    story.append(Paragraph(f"<b>High availability:</b> {esc(ha.get('Status', 'Not Available'))}. {esc(ha.get('Risk', ''))}", st["B"]))
    if findings:
        story += findings_block(model, st, detailed)
    return story


def findings_block(model: dict[str, Any], st: dict, detailed: bool) -> list[Any]:
    """Key Observations, Recommendations and (large estates) the per-role host table."""
    topo = model["topology"]
    if not (topo.get("nodes") or []):
        return []
    story: list[Any] = []
    obs, recs = observations(model, detailed), recommendations(model)
    for title, items in (("Key Observations", obs[:7]), ("Recommendations", recs[:4])):
        paras = [Paragraph(esc(x), st["Bullet"], bulletText="\u2022") for x in items]
        story.append(KeepTogether([Paragraph(title, st["H2"]), *paras[:1]]))          # a heading never sits alone at the foot of a page; the rest flows on
        story += paras[1:]
    if len(topo["nodes"]) > CLUSTER_OVER:
        story += [CondPageBreak(60 * mm), Paragraph("Deployment detail by role", st["H2"]),
                  Paragraph("Role clusters in the diagram are listed host by host below.", st["Small"]),
                  tbl(role_detail_rows(topo), [38 * mm, 30 * mm, 30 * mm, 28 * mm, 24 * mm, INNER_W - 150 * mm], st)]
    return story


def topology_section(model: dict[str, Any], st: dict) -> list[Any]:
    """Technical Deployment Topology: landscape page(s) with the diagram(s), then (portrait) the deployment counts and the validated relationships.
    Drawn from the same normalized graph as the Deployment page; always the full deployment, never a filtered view."""
    g = model.get("topology_graph") or {}
    plans = topo_diagram.plan(g, "pdf")
    if not plans:
        return []
    story: list[Any] = [NextPageTemplate("landscape"), PageBreak(), Paragraph("Technical Deployment Topology", st["H1"])]
    n = len(plans)
    for k, d in enumerate(plans):
        if k:
            story.append(PageBreak())
        if n > 1:
            story.append(Paragraph(esc(d["title"]).replace("Technical Deployment Topology - ", "").capitalize(), st["H3"]))
        pw, ph = d["placed"]
        im = Image(io.BytesIO(topo_diagram.png(d["scene"], pw)), width=pw, height=ph)
        im.hAlign = "CENTER"
        story += [im, Paragraph(f"{esc(d['title'])}. {esc(d['subtitle'])}".strip(), st["Small"])]
    notes = topo_diagram.diagram_notes(g)
    story += [NextPageTemplate("body"), PageBreak(), Paragraph("Deployment Counts", st["H2"]),
              tbl([["Item", "Count"]] + topo_diagram.summary_rows(model["topology"], g), [70 * mm, 30 * mm], st)]
    story += [Paragraph(esc(x), st["Small"]) for x in notes]
    story.append(Paragraph("Validated Relationships", st["H2"]))
    story.append(Paragraph("Only relationships declared in the deployment configuration and validated against the active hosts are described. "
                           "Data flows from the sending host to the receiving (parent) host.", st["Small"]))
    for title, lines in topo_diagram.relationship_sections(g):
        paras = [Paragraph(esc(x), st["Bullet"], bulletText="\u2022") for x in lines]
        story += [KeepTogether([Paragraph(title, st["H3"]), *paras[:1]]), *paras[1:]]
    return story
