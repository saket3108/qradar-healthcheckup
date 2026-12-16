"""Deployment Architecture page shared by the Executive and the Detailed PDF.

Portrait body page, same margins / header / footer as every other page: environment summary on top, the diagram centred (aspect ratio kept) in the
middle, key observations and recommendations at the bottom.  Only relationships present in the deployment data are drawn; parser details never
reach the page.  Estates above ``CLUSTER_OVER`` hosts are drawn as role clusters and followed by a per-role detail table.
"""
from __future__ import annotations

from typing import Any

from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, Image, KeepTogether, Paragraph, Spacer

from app.reports import arch_diagram, deploy_lic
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


def page(model: dict[str, Any], st: dict, *, detailed: bool = False, title: str = "Deployment Architecture") -> list[Any]:
    """Flowables of the whole deployment page (and the cluster detail pages for large estates).  The caller starts it on a fresh page."""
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
