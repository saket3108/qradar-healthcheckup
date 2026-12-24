"""Legal Notes and Disclaimer: one shared template, placed directly after the cover in the PDF, DOCX and PPTX exports."""
from __future__ import annotations

import html
import io
import json
import re
import zipfile

import pytest

from app.reports import docx_report, legal, pdf, pptx_report
from tests.test_a_dbstats import _model

TEMPLATE = json.loads(legal.TEMPLATE.read_text(encoding="utf-8"))
REFERENCE = [  # the supplied reference wording, kept here verbatim so an accidental edit of the template is caught
    "\u00a9 {year} International Business Machines Corporation (IBM). No part of this document may be reproduced or transmitted in any form without written permission from IBM.",
    "IBM\u2019s statements regarding its plans, directions, and intent are subject to change or withdrawal without notice and at IBM\u2019s sole discretion. Information regarding potential future products is intended to outline our general product direction and it should not be relied on in making a purchasing decision.",
    "The information mentioned regarding potential future products is not a commitment, promise, or legal obligation to deliver any material, code or functionality. Information about potential future products may not be incorporated into any contract. The development, release, and timing of any future features or functionality described for our products remains at IBM\u2019s sole discretion.",
    "References in this document to IBM products, programs, or services do not imply that IBM intends to make such products, programs or services available in all countries in which IBM operates or does business.",
    "It is the customer\u2019s responsibility to ensure its own compliance with legal requirements and to obtain advice of competent legal counsel as to the identification and interpretation of any relevant laws and regulatory requirements. IBM does not provide legal advice or represent or warrant that its services or products will ensure that the customer is in compliance with any law.",
]


def _m(generated="15 December 2026", **cfg):
    m = _model({})
    m["config"]["sections"] = ["cover", "executive_summary"]
    m["config"].update(cfg)
    m["assessment"]["generated"] = generated
    m["summary"] = {"headline": "Headline", "paragraphs": ["Body"], "highlights": []}
    return m


def _pdf_pages(m):
    fitz = pytest.importorskip("pymupdf")
    return [" ".join(p.get_text().split()) for p in fitz.open(stream=pdf.build_pdf(m), filetype="pdf")]


def _docx_xml(m):
    return zipfile.ZipFile(io.BytesIO(docx_report.build_docx(m))).read("word/document.xml").decode()


def _pptx_slides(m):
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(m)))
    names = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.search(r"(\d+)", n.split("/")[-1]).group(1)))
    return [html.unescape(" ".join(re.findall(r"<a:t>([^<]*)</a:t>", z.read(n).decode()))) for n in names]


def _norm(s):
    return " ".join(s.split())


def test_template_wording_is_preserved_verbatim():
    assert [p["text"] for p in TEMPLATE["paragraphs"]] == REFERENCE


def test_template_is_not_claimed_as_approved():
    r = legal.render("15 December 2026")
    assert not r["approved"] and r["approval_status"] == "pending_approval" and r["approval_label"] == "Approval required" and r["approved_by"] is None
    assert TEMPLATE["approval_status"] == "pending_approval" and TEMPLATE["approved_by"] is None


def test_copyright_year_follows_the_report_year_and_nothing_else_changes():
    r = legal.render("03 March 2031")
    assert r["paragraphs"][0].startswith("\u00a9 2031 International Business Machines Corporation")
    assert r["paragraphs"][1:] == REFERENCE[1:]
    assert legal.render("garbage")["year"] >= 2026


def test_pdf_page_two_is_the_legal_page_between_cover_and_the_rest():
    pages = _pdf_pages(_m())
    assert "Legal notes and disclaimer" in " ".join(pages[1].split()) or "Legal notes" in pages[1]
    assert "QRadar Health Check Assessment" in pages[0] and "Legal notes" not in pages[0]
    assert "Contents" in pages[2] and "Legal notes" not in pages[2].split("Contents", 1)[0]     # the contents list itself names the legal page
    for p in REFERENCE:
        assert _norm(p.replace("{year}", "2026")) in pages[1]
    assert pages[1].rstrip().endswith("2") or " 2 " in pages[1] + " "


def test_pdf_toc_lists_the_legal_page_and_pages_shift_by_one():
    pages = _pdf_pages(_m())
    assert re.search(r"Contents 2 Legal notes and disclaimer 3 Contents 4 Critical Findings Summary 5 Executive Summary", pages[2])      # legal page is page 2, the rest shifted
    exec_page = next(i for i, p in enumerate(pages) if p.startswith("QRadar Health Check Assessment | Acme") and "Executive Summary Headline" in p)
    assert exec_page >= 3


def test_docx_legal_text_follows_cover_is_native_text_and_complete():
    x = _docx_xml(_m())
    text = html.unescape(re.sub(r"<[^>]+>", " ", x)).replace("\u00a0", " ")
    t = _norm(text)
    assert t.index("QRadar Health Check Assessment") < t.index("Legal notes and disclaimer") < t.index("Contents") < t.index("Executive Summary")
    for p in REFERENCE:
        assert _norm(p.replace("{year}", "2026")) in t
    assert x.count("Legal notes and disclaimer") == 1


def test_docx_page_break_separates_cover_legal_and_contents():
    x = _docx_xml(_m())
    before, after = x.split("Legal notes and disclaimer")
    assert 'w:type="page"' in before and 'w:type="page"' in after.split("Contents")[0]


def test_pptx_slide_two_is_the_legal_slide():
    s = _pptx_slides(_m())
    assert "Overall health score" in s[0] and "Legal notes" not in s[0]
    assert "Legal notes and disclaimer" in s[1]
    for p in REFERENCE:
        assert _norm(p.replace("{year}", "2026")) in _norm(s[1])
    assert "Critical Findings" in s[2] and s[2].rstrip().endswith("3")
    assert sum("Legal notes and disclaimer" in x for x in s) == 1


FORBIDDEN = ("Template 0.1-reference", "0.1-reference", "IBM Legal approval is required", "has not been confirmed as approved IBM legal text", "supplied reference text")


def _all_text(m):
    """Every text-bearing part of every export: PDF pages and metadata (both report types), every DOCX / PPTX XML part (body, notes, properties)."""
    fitz = pytest.importorskip("pymupdf")
    out = {}
    for kind in ("detailed", "executive"):
        d = fitz.open(stream=pdf.build_pdf(m, kind), filetype="pdf")
        out[f"pdf-{kind}"] = " ".join(" ".join(p.get_text().split()) for p in d) + " " + json.dumps(d.metadata)
    for name, blob in (("docx", docx_report.build_docx(m)), ("pptx", pptx_report.build_pptx(m))):
        z = zipfile.ZipFile(io.BytesIO(blob))
        out[name] = html.unescape(" ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith((".xml", ".rels"))))
    return out


def test_no_internal_template_annotation_in_any_export_and_the_legal_text_is_intact():
    m = _m()
    for fmt, text in _all_text(m).items():
        for needle in FORBIDDEN:
            assert needle not in text, f"{fmt} contains {needle!r}"
    for p in REFERENCE:                                                     # the five legal paragraphs are still present and unchanged
        assert _norm(p.replace("{year}", "2026")) in _pdf_pages(m)[1]
        assert _norm(p.replace("{year}", "2026")) in _norm(_pptx_slides(m)[1])
        assert _norm(p.replace("{year}", "2026")) in _norm(html.unescape(re.sub(r"<[^>]+>", " ", _docx_xml(m))))
    assert "status_note" not in legal.render("15 December 2026")


def test_legal_slide_has_no_speaker_notes_annotation():
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(_m())))
    assert not any("0.1-reference" in z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith("ppt/notesSlides/"))


def test_copyright_year_in_exports():
    m = _m(generated="02 February 2029")
    assert "\u00a9 2029 International" in _pdf_pages(m)[1]
    assert "\u00a9 2029 International" in _pptx_slides(m)[1]
    assert "\u00a9 2029 International" in html.unescape(_docx_xml(m))


def test_include_legal_off_removes_the_page_everywhere_and_keeps_the_rest():
    m = _m(include_legal=False)
    assert all("Legal notes" not in p for p in _pdf_pages(m))
    assert "Legal notes and disclaimer" not in _docx_xml(m)
    s = _pptx_slides(m)
    assert all("Legal notes" not in x for x in s) and "Critical Findings" in s[1]


def test_existing_sections_still_present_with_the_legal_page():
    m = _m()
    pages = " ".join(_pdf_pages(m))
    for needle in ("Contents", "Critical Findings Summary", "Executive Summary"):
        assert needle in pages
    assert "Executive Summary" in _norm(html.unescape(re.sub(r"<[^>]+>", " ", _docx_xml(m))))
    assert any("Executive Summary" in x for x in _pptx_slides(m))
